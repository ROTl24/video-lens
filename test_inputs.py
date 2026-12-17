"""Verify source routing, byte limits and replay without accessing the network."""
from base64 import b64decode
from io import BytesIO
import json
from pathlib import Path
import socket
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import av
import httpx

from inputs import PublicTransport, input_key
from lens import Lens
import server
from source import MAX_BYTES, Ranges, Unavailable
from test_lens import MEDIA, SHORT, fixture, transport

URL = "https://cdn.example/video.mp4?signature=secret"


class NoRead(httpx.SyncByteStream):
    def __iter__(self):
        raise AssertionError("unexpected access to a response body")


class TestSources(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.movie = fixture(cuts=True)

    def test_link_or_file_not_search(self):
        self.assertEqual(input_key(f"标题 [{URL}]({URL})"), URL)
        self.assertEqual(input_key("分享 " + SHORT + "?foo=1"), SHORT)
        self.assertEqual(input_key("https://site.example/a_(b).webm"), "https://site.example/a_(b).webm")
        for invalid in (URL+" "+SHORT, "普通文字", "http://example.org/a.mp4", "file:///tmp/a.mov",
                        "https://example.com:4000/test.mp4", "https://user:pwd@example.org/a.mp4",
                        r"\\server\share\test.mp4", "input.mp4:foo.mov", "index.m3u8"):
            with self.subTest(value=invalid), self.assertRaises(Unavailable):
                input_key(invalid)

    def test_local_session_and_exact_frame_without_network(self):
        with TemporaryDirectory() as tmp, patch("httpx.Client", side_effect=AssertionError("network")):
            path = Path(tmp, "测试 文件.MP4")
            path.write_bytes(self.movie)
            data, _ = server.video_inspect(f'"{path}"', keep_open=True, ocr=False)
            summary = json.loads(data)
            sid = summary["session"]
            try:
                self.assertEqual((summary["platform"], summary["media_bytes"]), ("local", 0))
                self.assertEqual(summary["count"], 240)
                self.assertEqual(server.video_open(str(path))["session"], sid)
                with self.assertRaisesRegex(Unavailable, "其他会话"):
                    server.video_open(URL)
                frames, jpeg = server.video_frames(sid, [1.01], width=320)
                with av.open(BytesIO(self.movie)) as ref:
                    expected = next(f for f in ref.decode(video=0) if f.time >= 1.01)
                    buf = BytesIO()
                    expected.to_image().save(buf, "JPEG", quality=94, subsampling=0)
                    self.assertEqual(b64decode(jpeg.to_image_content().data), buf.getvalue())
                self.assertEqual(json.loads(frames)["new_bytes"], 0)
            finally:
                closed = server.video_close(sid)
            self.assertEqual(closed["track_bytes"], len(self.movie))
            self.assertFalse(server.active)

    def test_broken_input_never_opens_playlist(self):
        with TemporaryDirectory() as tmp, patch("lens.av.open") as decode:
            path = Path(tmp, "playlist.mp4")
            with self.assertRaisesRegex(Unavailable, "不存在"):
                server.video_open(str(path))
            path.write_bytes(b"#EXTM3U\n#EXTINF:1\nhttps://example.org/x.ts")
            with self.assertRaisesRegex(Unavailable, "容器"):
                server.video_open(str(path))
            decode.assert_not_called()
            self.assertFalse(server.active)

    def test_same_decoding_for_direct_and_platform(self):
        seen = []
        mock = transport(self.movie, seen)
        def respond(req):
            self.assertEqual(str(req.url), URL)
            self.assertNotIn("iesdouyin", req.headers.get("Referer", ""))
            return mock.handle_request(httpx.Request(req.method, MEDIA, headers=req.headers))

        via = httpx.MockTransport(respond)
        with patch.object(server, "Lens", lambda link, **kw: Lens(link, transport=via, **kw)):
            direct, image = server.video_inspect(URL, 0, 1.8, ocr=False)
            self.assertNotIn("secret", direct)
            info = json.loads(direct)
            self.assertEqual(info["platform"], "direct")
            self.assertEqual(info["count"], 52)
            self.assertGreater(info["range_requests"], 1)
            self.assertLess(info["fraction"], .45)
            page = "https://www.bilibili.com/video/BV1234567890"
            meta = dict(id="a", title="demo", author="", page_duration=8., platform="BiliBili")
            with patch("platforms.extract", return_value=(meta, URL, {})) as extractor:
                result, other = server.video_inspect(page, 0, 1.8, ocr=False)
                extractor.assert_called_once_with(page)
                self.assertEqual(json.loads(result)["platform"], "BiliBili")
                self.assertEqual(image.data, other.data)

    def test_fragmented_mp4_keeps_preview_times_and_can_seek_afterwards(self):
        movie = fixture(fragmented=True)
        meta = dict(id="abc", author="", title="", platform="Streamable", page_duration=8.)
        with patch("platforms.extract", return_value=(meta, MEDIA, {})):
            lens = Lens("https://streamable.com/abc", transport=transport(movie, []), prefix=True)
        self.addCleanup(lens.close)
        self.assertTrue(lens.defer_index)
        data, _ = lens.inspect(0, 1.8, ocr=False)
        self.assertEqual((data["count"], lens.stop), (52, 8.))
        before = lens.source.used
        picked = lens.frames([0.74], width=320)[0][0]
        self.assertAlmostEqual(picked["time"], 23 / 30)
        self.assertEqual(lens.source.used, before)

    def test_full_fallback_needs_explicit_consent_and_does_not_repeat(self):
        for status in (200, 416):
            requests = []
            def reply(req):
                requests.append(req.headers.get("range"))
                if status == 416 and "range" in req.headers:
                    return httpx.Response(416, headers={"content-type": "text/plain"}, stream=NoRead())
                return httpx.Response(200, headers={"content-length": str(len(self.movie))},
                                      stream=NoRead() if len(requests) == 1 else httpx.ByteStream(self.movie))
            via = httpx.MockTransport(reply)
            with patch.object(server, "Lens", lambda link, **kw: Lens(link, transport=via, **kw)):
                with self.assertRaisesRegex(Unavailable, "征得用户同意"):
                    server.video_inspect(URL, ocr=False)
                self.assertEqual(requests, ["bytes=0-31"])
                report, _ = server.video_inspect(URL, allow_full=True, ocr=False, keep_open=True)
                info = json.loads(report)
                self.assertTrue(info["closed"] and info["expanded"])
                self.assertEqual((info["read_mode"], info["count"], info["fraction"]), ("full", 240, 1))
                self.assertEqual(requests, ["bytes=0-31"]*2 + ([None] if status == 416 else []))
                self.assertFalse(server.active)

    def test_authorization_not_enough_for_oversize_unknown_or_html(self):
        for headers in ({"content-length": str(MAX_BYTES+1)}, {}, {"content-type": "text/html"}):
            via = httpx.MockTransport(lambda _: httpx.Response(200, headers=headers, stream=NoRead()))
            with self.assertRaises(Unavailable):
                Lens(URL, transport=via, allow_full=True)

    def test_resume_prefix_after_tail_index(self):
        block = 65536
        size = 100 * block + 32
        calls = []
        with httpx.Client(transport=transport(bytes(size), calls)) as c:
            reader = Ranges(c, MEDIA, prefix=True)
            self.addCleanup(reader.close)
            for pos in (32, size - 50, 32 + block, 32 + 2 * block, 32 + 3 * block):
                reader.seek(pos)
                self.assertEqual(reader.read(1), b"\0")
            self.assertEqual(len(calls), 4)  # probe, prefix, tail, resumed prefix
            self.assertEqual(reader.used, 32 + 5 * block)
            self.assertEqual(calls[-1], (32 + block, reader.limit - block - 1))

    def test_authorization_does_not_replace_an_existing_partial_track(self):
        def reply(req):
            if req.headers["Range"] == "bytes=0-31":
                return httpx.Response(206, headers={"content-range": "bytes 0-31/8192"},
                                      stream=httpx.ByteStream(bytes(32)))
            return httpx.Response(200, headers={"content-length": "8192"}, stream=NoRead())
        with httpx.Client(transport=httpx.MockTransport(reply)) as c:
            reader = Ranges(c, URL, domains=None, headers={}, allow_full=True)
            reader.seek(32)
            self.assertEqual(reader.read(4), b"")
            self.assertIsInstance(reader.failure, Unavailable)
            self.assertEqual(reader.used, 32)

    def test_public_ip_pinning_and_private_redirect_rejection(self):
        def records(host, port, **kw):
            ip = "93.184.216.34" if host == "cdn.example" else "127.0.0.1"
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))]
        def dispatch(req):
            self.assertEqual(req.url.host, "93.184.216.34")
            self.assertEqual(req.headers["Host"], "cdn.example")
            self.assertEqual(req.extensions["sni_hostname"], "cdn.example")
            return httpx.Response(302, headers={"location": "https://other.example/x.mp4"})
        with patch("socket.getaddrinfo", side_effect=records), \
                patch("httpx.HTTPTransport.handle_request", side_effect=dispatch) as call, \
                self.assertRaisesRegex(Unavailable, "公网"):
            Lens(URL, transport=PublicTransport())
        call.assert_called_once()
