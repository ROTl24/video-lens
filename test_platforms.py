"""Exercise the real yt-dlp boundary using only mocked HTTP responses."""
from functools import partial
from unittest import TestCase
from unittest.mock import patch

import httpx
from yt_dlp.utils import DownloadError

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

    def test_playlist_and_unknown_hosts_never_trigger_generic_extraction(self):
        with patch("httpx.Client.send") as send:
            for url in ["https://www.youtube.com/playlist?list=foo", "https://youtube.com.evil.test/watch",
                        "https://www.bilibili.com:444/video/test", "https://user@vimeo.com/123"]:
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
