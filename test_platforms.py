"""Exercise the real yt-dlp boundary using only mocked HTTP responses."""
from functools import partial
import json
from unittest import TestCase
from unittest.mock import patch

import httpx
from yt_dlp.utils import DownloadError, ExtractorError

from platforms import _Pages, extract, is_platform
from source import Unavailable


def metadata(handler):
    return patch("platforms.httpx.Client", partial(httpx.Client, transport=httpx.MockTransport(handler)))


class PlatformTests(TestCase):
    def test_streamable_page_never_requests_media(self):
        calls = []

        def api(request):
            calls.append(str(request.url))
            return httpx.Response(200, json={
                "status": 2, "title": "Single", "duration": 42.25,
                "files": {"mp4": {"url": "https://cdn.example/test.mp4?key=secret", "height": 720}},
            })

        with metadata(api):
            info, url, headers = extract("https://streamable.com/abc")
        self.assertEqual(calls, ["https://ajax.streamable.com/videos/abc"])
        self.assertEqual(info, dict(id="abc", title="Single", author="", platform="Streamable", page_duration=42.25))
        self.assertEqual(url, "https://cdn.example/test.mp4?key=secret")
        self.assertEqual(set(headers), {"User-Agent"})

    def test_short_link_routes_to_only_one_extractor(self):
        def short(request):
            return httpx.Response(302, headers={"location": "https://m.bilibili.com/video/BVexample?p=2"})

        info = dict(id="BVexample_p2", formats=[
            dict(url="https://cdn.example/track.m4s", vcodec="none", ext="m4a"),
            dict(url="https://cdn.example/movie.m4s", acodec="none", ext="mp4"),
        ])
        with metadata(short), patch.object(_Pages, "extract_info", return_value=info) as collect:
            self.assertTrue(is_platform("B23.TV"))
            self.assertEqual(extract("https://b23.tv/example")[1], "https://cdn.example/movie.m4s")
            collect.assert_called_once_with("https://www.bilibili.com/video/BVexample?p=2",
                                            download=False, process=False)

    def test_bilibili_prefers_muxed_track_and_falls_back_to_dash(self):
        node = "https://node.mcdn.bilivideo.cn:8082/1-30064.m4s?sig=a"
        silent = "https://upos.bilivideo.com/1-30064.m4s?sig=c"
        muxed = "https://upos.bilivideo.com/1-192.mp4?sig=b"
        page = dict(videoData=dict(bvid="BV1GJ411x7h7", aid=1, cid=2, title="Demo", pages=[dict(cid=2)]))
        dash = dict(quality=64, timelength=9000, support_formats=[dict(quality=64, new_description="720P")],
                    dash=dict(audio=[dict(id=30280, baseUrl="https://node.example/a.m4s", mimeType="audio/mp4",
                                          codecs="mp4a.40.2")],
                              video=[dict(id=64, baseUrl=node, mimeType="video/mp4", codecs="avc1.64001F",
                                          width=1280, height=720)]))
        part = dict(url=muxed, length=9000, size=4096)
        ok = lambda data: httpx.Response(200, json=dict(code=0, data=data))
        for name, html5, expected in [
            ("muxed", ok(dict(quality=64, durl=[part])), muxed),
            ("denied", httpx.Response(412), silent),
            ("error code", httpx.Response(200, json=dict(code=-404, message="no")), silent),
            ("no address", ok(dict(quality=64)), silent),
            ("split parts", ok(dict(quality=64, durl=[part, part])), silent),
            ("edge node only", ok({}), node),
        ]:
            asked = []
            backups = [node.replace("8082", "4483")] + ([silent] if expected != node else [])
            dash["dash"]["video"][0].update(baseUrl=node, backupUrl=backups)
            dash["dash"]["audio"][0]["backupUrl"] = ["https://node.example:4483/a.m4s", "https://main.example/a.m4s"]

            def site(request):
                self.assertIn(request.url.host, ("www.bilibili.com", "api.bilibili.com"))
                if request.url.host == "www.bilibili.com":
                    return httpx.Response(200, html=f"<script>window.__INITIAL_STATE__={json.dumps(page)};</script>")
                if request.url.path.endswith("/nav"):
                    return ok(dict(wbi_img=dict(img_url="https://i.example/" + "a" * 32 + ".png",
                                                sub_url="https://i.example/" + "b" * 32 + ".png")))
                if request.url.path.endswith("/playurl"):
                    asked.append(request.url.params.get("platform"))
                    return html5 if asked[-1] == "html5" else ok(dash)
                return ok({})

            with self.subTest(name), metadata(site):
                info, url, headers = extract("https://www.bilibili.com/video/BV1GJ411x7h7")
                self.assertEqual(url, expected)
                self.assertEqual((info["id"], info["platform"], info["page_duration"]), ("BV1GJ411x7h7", "BiliBili", 9))
                self.assertEqual(headers["Referer"], "https://www.bilibili.com/")
                self.assertEqual(asked, [None, "html5"])
                sound, sound_headers = info["_voice"]
                self.assertEqual(sound, "https://main.example/a.m4s")
                self.assertEqual(sound_headers["Referer"], "https://www.bilibili.com/")

    def test_bot_check_is_named_and_not_retried(self):
        asked = []

        def refuse(self, *args, **kwargs):
            asked.append(1)
            raise ExtractorError("Sign in to confirm you’re not a bot. Use --cookies", expected=True)
        with patch.object(_Pages, "page", refuse), self.assertRaisesRegex(Unavailable, "机器人.*链接本身没有问题"):
            extract("https://www.youtube.com/watch?v=aircAruvnKk")
        self.assertEqual(len(asked), 1)

    def test_metadata_retries_dropped_connections_only(self):
        for failures, passes in [(2, True), (3, False)]:
            calls = []

            def api(request):
                calls.append(1)
                if len(calls) <= failures:
                    raise httpx.ConnectTimeout("slow", request=request)
                return httpx.Response(200, json={"status": 2, "title": "Single", "files": {
                    "mp4": {"url": "https://cdn.example/test.mp4", "height": 720}}})
            with self.subTest(failures=failures), metadata(api):
                if passes:
                    self.assertEqual(extract("https://streamable.com/abc")[1], "https://cdn.example/test.mp4")
                else:
                    self.assertRaises(Unavailable, extract, "https://streamable.com/abc")
                self.assertEqual(len(calls), 3)

    def test_playlist_and_unknown_hosts_never_trigger_generic_extraction(self):
        with patch("httpx.Client.send") as send:
            for url in ["https://www.youtube.com/playlist?list=foo", "https://youtube.com.evil.test/watch",
                        "https://user@vimeo.com/123"]:
                with self.subTest(url=url), self.assertRaises(Unavailable):
                    extract(url)
            send.assert_not_called()

    def test_redirects_cannot_leave_the_platform(self):
        for url in ("https://b23.tv/example", "https://streamable.com/abc"):
            calls = []

            def redirect(request):
                calls.append(request.url.host)
                return httpx.Response(302, headers={"location": "https://private.test/video"})

            with self.subTest(url=url), metadata(redirect), self.assertRaises(Unavailable):
                extract(url)
            self.assertEqual(len(calls), 1)

    def test_no_media_body_in_metadata_reader(self):
        class Unreadable(httpx.SyncByteStream):
            def __iter__(self):
                raise AssertionError("media should not be consumed")

        with metadata(lambda _: httpx.Response(200, headers={"content-type": "video/mp4"}, stream=Unreadable())):
            with self.assertRaises(Unavailable):
                extract("https://streamable.com/example")

    def test_prefer_muxed_720_and_limit_headers(self):
        info = dict(id="test", formats=[
            dict(url="https://cdn.example/only-video.mp4", height=720, acodec="none"),
            dict(url="https://cdn.example/small.webm", height=360),
            dict(url="https://cdn.example/large.mp4", height=2160),
            dict(url="https://cdn.example/test.webm", height=720, acodec="opus",
                 http_headers={"User-Agent": "media", "Cookie": "secret"}),
        ], http_headers={"Authorization": "secret", "Referer": "https://vimeo.com/id?q=secret"})
        with patch.object(_Pages, "extract_info", return_value=info):
            _, url, headers = extract("https://vimeo.com/123")
        self.assertEqual(url, "https://cdn.example/test.webm")
        self.assertEqual(headers, {"User-Agent": "media", "Referer": "https://vimeo.com/"})

    def test_reject_unsupported_tracks_and_content(self):
        single = dict(url="https://cdn.example/track.mp4", id="123")
        for override in [dict(_type="playlist"), dict(_type="url"), dict(live_status="is_live"),
                         dict(has_drm=True), dict(availability="private"), dict(vcodec="none"),
                         dict(protocol="m3u8_native"), dict(url="https://cdn.example/track.M3U8", ext="mp4"),
                         dict(fragments=[dict(path="part")]), dict(url="http://cdn.example/insecure.mp4")]:
            with self.subTest(override=override), patch.object(_Pages, "extract_info", return_value=single | override):
                with self.assertRaises(Unavailable):
                    extract("https://vimeo.com/123")

    def test_errors_do_not_expose_signed_urls(self):
        with patch.object(_Pages, "extract_info", side_effect=DownloadError("https://cdn.example/?sig=secret")):
            with self.assertRaises(Unavailable) as error:
                extract("https://vimeo.com/123")
            self.assertNotIn("secret", str(error.exception))
