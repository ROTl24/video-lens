"""Offline media contract tests. Does not call Douyin or use any local credentials."""
from io import BytesIO
import json
from fractions import Fraction
from pathlib import Path
import re
import unittest
from unittest.mock import patch

import av
import cv2
import httpx
import numpy as np
from PIL import Image

from analysis import merge_lines, recognize, track, trajectory
from lens import Lens
from overview import overview, panel_times, text_strips
from source import Ranges, Unavailable, resolve, share_url

SHORT = "https://v.douyin.com/example/"
MEDIA = "https://v5.douyinvod.com/test.mp4"


def fixture(*, cuts=False, fragmented=False):
    # A variable frame rate, a visible single-frame flash, and no audio.
    contents = BytesIO()
    options = {"movflags": "frag_keyframe+empty_moov+default_base_moof"} if fragmented else {}
    with av.open(contents, mode="w", format="mp4", options=options) as mux:
        video = mux.add_stream("mpeg4", rate=30)
        video.cctx.width, video.cctx.height = 320, 180
        video.cctx.pix_fmt = "yuv420p"
        video.codec_context.gop_size = 12
        rng = np.random.default_rng(13)
        for i in range(240):
            array = rng.integers(0, 255, size=(180, 320, 3), dtype=np.uint8)
            if cuts and i < 60:
                array[:] = 30 if i < 30 else 210
            if i == 23:
                array[:] = 255
            frame = av.VideoFrame.from_ndarray(array, format="rgb24")
            frame.pts = i if i < 30 else i + 2
            frame.time_base = Fraction(1, 30)
            mux.mux(video.encode(frame))
        mux.mux(video.encode())
    return contents.getvalue()


def transport(blob, calls, item_id="1234"):
    def handle(request):
        if request.url.host == "v.douyin.com" or request.url.path == "/share/video/5678/":
            return httpx.Response(302, headers={"location": "https://www.iesdouyin.com/share/video/1234/"})
        if request.url.host == "www.iesdouyin.com":
            item = dict(aweme_id=item_id, author={"nickname": "demo"}, desc="test",
                        video=dict(play_addr={"url_list":[MEDIA]}, duration=8000))
            data = dict(loaderData=dict(page={"videoInfoRes":{"item_list":[item]}}))
            return httpx.Response(200, text="window._ROUTER_DATA = " + json.dumps(data))
        assert str(request.url) == MEDIA
        left, right = map(int, re.fullmatch(r"bytes=(\d+)-(\d+)", request.headers["range"]).groups())
        calls.append((left, right))
        return httpx.Response(206, headers={"content-range": f"bytes {left}-{right}/{len(blob)}"},
                              stream=httpx.ByteStream(blob[left:right+1]))
    return httpx.MockTransport(handle)


class TestLens(unittest.TestCase):
    def test_inspect_owns_only_its_own_session(self):
        import server
        calls = []
        mock = transport(fixture(cuts=True), calls)
        with patch.object(server, "Lens", lambda link, **kw: Lens(link, transport=mock, **kw)):
            result, picture = server.video_inspect(SHORT, 0, 1.8, ocr=False)
            data = json.loads(result)
            self.assertTrue(data["closed"])
            self.assertFalse(server.active)
            self.assertEqual(data["count"], 52)
            self.assertEqual(data["ocr_hints"], {})
            self.assertEqual(data["times"], sorted(set(data["times"])))
            self.assertTrue(all(0 <= t < 1.8 for t in data["times"]))
            self.assertLess(data["media_bytes"], data["byte_limit"])
            self.assertEqual(picture.to_image_content().mimeType, "image/jpeg")
            with self.assertRaisesRegex(Unavailable, "字节上限"):
                server.video_inspect(SHORT, ocr=False)
            self.assertFalse(server.active)
            data, _ = server.video_inspect(SHORT, ocr=False, allow_full=True)
            self.assertTrue(json.loads(data)["expanded"])
            self.assertFalse(server.active)
            sid = server.video_open(SHORT)["session"]
            self.addCleanup(server.video_close, sid)
            with self.assertRaisesRegex(Unavailable, "已有会话"):
                server.video_inspect(SHORT, ocr=False, allow_full=True)
            server.video_scan(sid, 0, 1.8)
            count = len(calls)
            repeat, _ = server.video_inspect(SHORT, 0, 1.8, ocr=False)
            self.assertFalse(json.loads(repeat)["closed"])
            self.assertEqual(len(calls), count)
            self.assertEqual(server.video_open(SHORT)["session"], sid)

    def test_kept_preview_reuses_bytes_and_render_and_releases_on_error(self):
        import server
        calls = []
        mock = transport(fixture(cuts=True), calls)
        with patch.object(server, "Lens", lambda link, **kw: Lens(link, transport=mock, **kw)):
            expanded, _ = server.video_inspect(SHORT, keep_open=True, allow_full=True, ocr=False)
            info = json.loads(expanded)
            self.assertTrue(info["expanded"] and info["closed"])
            self.assertEqual(info["close_reason"], "allow_full")
            self.assertNotIn("session", info)
            self.assertFalse(server.active)
            with self.assertRaisesRegex(Unavailable, "字节上限"):
                server.video_inspect(SHORT, keep_open=True, ocr=False)
            self.assertFalse(server.active)
            meta, picture = server.video_inspect(SHORT, 0, 1.8, ocr=False, keep_open=True)
            data = json.loads(meta)
            self.assertFalse(data["closed"])
            sid = data["session"]
            lens = server.current(sid)
            with self.assertRaisesRegex(Unavailable, "已有会话"):
                server.video_inspect(SHORT, keep_open=True, allow_full=True)
            self.assertIs(server.current(sid), lens)
            self.assertIsNone(lens.source.stream)
            n = len(calls)
            with patch.object(lens, "scan", side_effect=AssertionError("unexpected re-scan")):
                _, again = server.video_inspect(SHORT, 0, 1.8, ocr=False)
                self.assertEqual(again.data, picture.data)
            frames, _ = server.video_frames(sid, [0.4])
            self.assertEqual(json.loads(frames)["new_bytes"], 0)
            self.assertEqual(len(calls), n)
            with patch("lens.overview", return_value=({"times": [], "ocr_hints": {}}, b"x")) as render:
                lens.inspect(0, 1.8, ocr=True)
                lens.inspect(0, 1.6, ocr=True)
                self.assertEqual(render.call_count, 2)
            server.video_close(sid)
            self.assertFalse(lens.source.blocks)
            self.assertIsNone(lens.preview)

    def test_panel_budget_and_transient(self):
        scenes = [dict(kind="start", start=0, frame=0.5),
                  dict(kind="jump", start=1.5, frame=3.0)]
        scan = dict(start=0, end=4, scenes=scenes, changes=[dict(time=1.5, change=40)])
        times = panel_times(scan)
        self.assertTrue(any(1.5 <= t < 1.8 for t in times))
        self.assertTrue(any(1.2 < t < 1.5 for t in times))
        scan["scenes"] = [dict(frame=i/10) for i in range(40)]
        times = panel_times(scan)
        self.assertEqual(len(times), 15)
        self.assertEqual((times[0], times[-1]), (0, 3.9))

    def test_overview_reads_sparse_text_once(self):
        image = cv2.imdecode(np.frombuffer((Path(__file__).parent / "docs" /
            "m13.3.png").read_bytes(), np.uint8), cv2.IMREAD_COLOR)
        data, jpeg = overview([(1.0, image), (1.5, image)], ocr=True)
        self.assertEqual(data["times"], [1, 1.5])
        self.assertIn("好，我会自动清理你看不到的东西。", data["ocr_hints"][1])
        self.assertNotIn(1.5, data["ocr_hints"])
        self.assertEqual(Image.open(BytesIO(jpeg)).format, "JPEG")

    def test_suppress_minor_peaks_without_losing_cuts(self):
        scan = dict(start=0, end=8, scenes=[
            dict(kind="start", start=0, frame=0.4), dict(kind="jump", start=3, frame=4.5)],
            changes=[dict(time=1, change=8), dict(time=6, change=80)])
        times = panel_times(scan)
        self.assertEqual(times, [0.4, 2.85, 3.15, 4.5, 5.85, 6.15])
        scan["changes"] = []
        self.assertEqual(panel_times(scan), times[:4])

    def test_brightness_peak_is_a_preview_candidate(self):
        v = Lens(SHORT, transport=transport(fixture(cuts=True), []))
        self.addCleanup(v.close)
        scan = v.scan(0, 1.5)
        self.assertAlmostEqual(scan["highlight"], 23/30)
        self.assertIn(scan["highlight"], panel_times(scan))
        self.assertNotIn("highlight", v.scan(0, 0.6))

    def test_slow_dissolve_not_hidden_by_early_title(self):
        scan = dict(start=0, end=15, scenes=[dict(kind="start", frame=1.0)], changes=[])
        title = np.tile(np.arange(32, dtype=np.uint8) * 7, (18, 1))
        quiet = [(i, title) for i in range(15)]
        self.assertEqual(panel_times(scan, quiet), [1.0])
        anchors = quiet[:6] + [(i, cv2.addWeighted(title, (14-i)/8, 255-title, (i-6)/8, 0))
                               for i in range(6, 15)]
        self.assertIn(14, panel_times(scan, anchors))

    def test_close_ocr_variants_show_both_crops_once(self):
        frame = np.zeros((180, 320, 3), np.uint8)
        light, dark = np.full((40, 180, 3), 230, np.uint8), np.full((40, 180, 3), 70, np.uint8)
        samples = [(1, frame), (2, frame), (3, frame)]
        with patch("overview.text_strips", side_effect=[[dark, light], [light, dark], [dark]]), \
                patch("overview.engine") as engine:
            variants = ["字幕第一行内容", "字幕弟一行内容", "字幕第壹行内容"]
            readings = ["抖音号：demo", variants[0], "抖音号:demo", *variants[1:]]
            engine.return_value.text_rec.return_value = [(s, 0.99) for s in readings], None
            data, jpeg = overview(samples, ocr=True)
        self.assertEqual(data["ocr_hints"], {i: [s] for i, s in enumerate(variants, 1)})
        sheet = np.asarray(Image.open(BytesIO(jpeg)))
        _, plain = overview(samples, ocr=False)
        self.assertEqual(len(sheet), Image.open(BytesIO(plain)).height + 72)
        self.assertGreater(sheet[-30, 30].mean(), 220)
        self.assertLess(abs(sheet[-30, sheet.shape[1]//2+30].mean() - 70), 5)

    def test_preview_pixel_budget_preserves_frame_times(self):
        for h, w in [(720, 1280), (1280, 720)]:
            image = np.zeros((h, w, 3), dtype=np.uint8)
            data, jpeg = overview(((t, image) for t in range(15)), ocr=False, count=15)
            self.assertEqual(data["times"], list(range(15)))
            sheet = Image.open(BytesIO(jpeg))
            self.assertLessEqual(sheet.width * sheet.height, 1_000_000)

    def test_subtitle_and_vertical_writing_outrank_corner_label(self):
        image = np.zeros((720, 1280, 3), dtype=np.uint8)
        boxes = [[[x, y], [x+w, y], [x+w, y+h], [x, y+h]]
                 for x, y, w, h in [(10, 12, 120, 30), (230, 300, 180, 16), (540, 5, 25, 110)]]
        with patch("overview.engine") as engine:
            reader = engine.return_value
            reader.return_value = boxes, None
            text_strips(image)
            source, picks = reader.get_crop_img_list.call_args.args
            self.assertIs(source, image)
            np.testing.assert_array_equal(picks[np.argsort(picks[:, 0, 0])], np.array(boxes[1:]) * 2)

    def test_jump_not_flash_and_replay(self):
        v = Lens(SHORT, transport=transport(fixture(cuts=True), []))
        self.addCleanup(v.close)
        report = v.scan(0, 2)
        self.assertIs(v.scan(0, 2), report)
        first, second = report["scenes"]
        self.assertEqual([first["kind"], second["kind"]], ["start", "jump"])
        self.assertAlmostEqual(first["end"], 32/30)
        self.assertEqual(first["end"], second["start"])
        self.assertNotAlmostEqual(first["frame"], 23/30)
        frame, _ = v.frames([second["start"]])[0]
        self.assertEqual(frame["time"], second["start"])
        self.assertEqual(v.motion(0, 1, 0.1)["tracked"], 0)
        self.assertEqual(v.scan(1.2, 1.8)["scenes"][0]["start"], 1.2)
        with self.assertRaises(Unavailable):
            v.motion(0, 5, 0.016)

    def test_optical_flow(self):
        texture = np.random.default_rng(5).integers(0, 256, (360, 640), dtype=np.uint8)
        image = cv2.GaussianBlur(texture, (5, 5), 1)
        transform = cv2.getRotationMatrix2D((320, 180), -1.5, 1.025)
        transform[:, 2] += (6.4, -7.2)
        moved = cv2.warpAffine(image, transform, (640, 360))
        again = cv2.warpAffine(moved, transform, (640, 360))
        path = trajectory(enumerate([image, moved, again, np.zeros_like(image), image, image]))
        fit = path["trace"][0]["fit"]
        self.assertAlmostEqual(fit["dx_pct"], 1, delta=0.1)
        self.assertAlmostEqual(fit["dy_pct"], -2, delta=0.1)
        self.assertAlmostEqual(fit["scale"], 1.025, delta=0.002)
        self.assertAlmostEqual(fit["degrees"], 1.5, delta=0.1)
        first, second = path["spans"]
        self.assertEqual((first["end"], second["start"]), (2, 4))
        self.assertAlmostEqual(first["scale"], 1.025**2, delta=0.003)
        self.assertAlmostEqual(first["degrees"], 3, delta=0.2)
        self.assertEqual(second["scale"], 1)
        image[60:] = image[:, 90:] = 0
        self.assertIsNone(track(image, image))  # A corner logo is insufficient.

    def test_ocr_merge_and_time(self):
        lines = merge_lines({
            2.0: [dict(text="GPT-6.3 Astra", score=0.96)],
            1.0: [dict(text="GPT-6.2 Astra", score=0.97), dict(text="GPT-6.3Astra", score=0.91)],
        })
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[1]["best_at"], 2.0)
        self.assertEqual(lines[1]["seen"], [1.0, 2.0])
        v = Lens(SHORT, transport=transport(fixture(), []))
        self.addCleanup(v.close)
        with patch("lens.recognize", return_value=[dict(text="OK", score=1)]) as reader:
            line = v.ocr([0.74, 0.75, 0.74])["lines"][0]
            self.assertEqual(len(line["seen"]), 1)
            self.assertAlmostEqual(line["best_at"], 23/30)
            v.ocr([0.74])
            reader.assert_called_once()
            v.ocr([0.74], crop=[0, 0, 0.8, 1])
            self.assertEqual(reader.call_count, 2)
        v.close()
        self.assertFalse(v.text_cache)

    def test_ocr_local_model(self):
        frame = Path(__file__).with_name("docs") / "m13.3.png"
        lines = recognize(frame.read_bytes())
        self.assertIn("好，我会自动清理你看不到的东西。", [line["text"] for line in lines])

    def test_session_reuses_same_link_and_closes(self):
        import server
        calls = []
        mock = transport(fixture(), calls)
        with patch.object(server, "Lens", lambda link, **kw: Lens(link, transport=mock, **kw)):
            s = server.video_open(f"抖音 [{SHORT}]({SHORT})")
            sid = s["session"]
            self.assertEqual(server.video_open(SHORT)["session"], sid)
            self.assertEqual(server.video_close(sid)["range_requests"], len(calls))
            with self.assertRaisesRegex(Unavailable, "已关闭"):
                server.video_frames(sid, [0])

    def test_parser(self):
        self.assertEqual(share_url(f"抖音 [{SHORT}]({SHORT})"), SHORT)
        with self.assertRaises(Unavailable):
            share_url(SHORT + " https://v.douyin.com/other/")
        with httpx.Client(transport=transport(b"", [], item_id="1235")) as client:
            with self.assertRaisesRegex(Unavailable, "作品编号"):
                resolve(client, SHORT)
            with self.assertRaisesRegex(Unavailable, "跳转后的作品"):
                resolve(client, share_url("https://www.douyin.com/video/5678"))

    def test_refuse_unranged_and_wrong_interval_without_reading_body(self):
        class NeverRead(httpx.SyncByteStream):
            def __iter__(self):
                raise AssertionError("must not read the body")
        for status in (200, 206):
            def reply(request):
                return httpx.Response(status, headers={"Content-Range":"bytes 5-36/4000"}, stream=NeverRead())
            with httpx.Client(transport=httpx.MockTransport(reply)) as c:
                with self.assertRaises(Unavailable):
                    Ranges(c, MEDIA)

    def test_refresh_cached_route_only_with_matching_version(self):
        entry = "https://aweme.snssdk.com/play"
        fresh = "https://v7.douyinvod.com/video"
        for tag, replacement in [('"v1"', '"v1"'), ('"v1"', '"v2"'), (None, None)]:
            requests = []

            def reply(request):
                url = str(request.url)
                requests.append(url)
                if url == entry:
                    target = MEDIA if len(requests) == 1 else fresh
                    return httpx.Response(302, headers={"location": target})
                if url == MEDIA and len(requests) > 2:
                    return httpx.Response(302, headers={"location": "https://outside.example/test"})
                self.assertIn(url, (MEDIA, fresh))
                headers = {"content-range": request.headers["range"].replace("=", " ") + "/10000"}
                if tag:
                    headers["etag"] = tag if url == MEDIA else replacement
                if url == fresh:
                    self.assertEqual(request.headers["range"], "bytes=32-4127")
                    self.assertEqual(request.headers["if-range"], tag)
                return httpx.Response(206, headers=headers, stream=httpx.ByteStream(
                    bytes(32 if url == MEDIA else 4096)))

            with httpx.Client(transport=httpx.MockTransport(reply)) as client:
                f = Ranges(client, entry)
                f.seek(32)
                if tag and tag == replacement:
                    self.assertEqual(f.read(1), bytes(1))
                    self.assertEqual((f.url, f.used), (fresh, 4128))
                else:
                    self.assertEqual(f.read(1), b"")
                    self.assertIsInstance(f.failure, Unavailable)
                    self.assertEqual(f.used, 32)
                self.assertEqual(requests, [entry, MEDIA, MEDIA] + ([entry, fresh] if tag else []))

    def test_probe_never_follows_offsite_redirect(self):
        entry = "https://aweme.snssdk.com/play"
        calls = []

        def reply(request):
            calls.append(str(request.url))
            self.assertEqual(str(request.url), entry)
            self.assertEqual(request.headers["range"], "bytes=0-31")
            return httpx.Response(302, headers={"location": "https://outside.example/test"})

        with httpx.Client(transport=httpx.MockTransport(reply)) as client:
            with self.assertRaisesRegex(Unavailable, "不支持的地址"):
                Ranges(client, entry)
            self.assertEqual(calls, [entry, entry])

    def test_probe_allows_zjcdn_media_redirect(self):
        entry = "https://aweme.snssdk.com/play"
        cdn = "https://v5-dy-ov-experiment.zjcdn.com/video.mp4"
        calls = []

        def reply(request):
            url = str(request.url)
            calls.append(url)
            self.assertEqual(request.headers["range"], "bytes=0-31")
            if url == entry:
                return httpx.Response(302, headers={"location": cdn})
            self.assertEqual(url, cdn)
            return httpx.Response(206, headers={"content-range": "bytes 0-31/10000"},
                                  stream=httpx.ByteStream(bytes(32)))

        with httpx.Client(transport=httpx.MockTransport(reply)) as client:
            f = Ranges(client, entry)
            self.assertEqual((f.url, f.total, f.used), (cdn, 10000, 32))
            self.assertEqual(calls, [entry, cdn])
            f.close()

    def test_byte_limit_and_reuse(self):
        calls = []
        with httpx.Client(transport=transport(bytes(150000), calls)) as c:
            f = Ranges(c, MEDIA)
            while f.read(20000):
                pass
            self.assertIn("字节上限", str(f.failure))
            self.assertLessEqual(f.used, 150000 * 0.45)
            self.assertEqual(sum(b-a+1 for a,b in calls), f.used)
            requests = len(calls)
            f.failure = None
            f.seek(80)
            self.assertEqual(f.read(42), bytes(42))
            self.assertEqual(requests, len(calls))

    def test_prefix_is_lazy_replayable_and_version_checked_on_seek(self):
        requests, closed = [], []

        class Body(httpx.SyncByteStream):
            def __iter__(self):
                yield b"x" * 65536
                yield b"y" * 65536
                raise AssertionError("must not read ahead to the byte limit")

            def close(self):
                closed.append(True)

        def reply(request):
            left, right = map(int, request.headers["range"][6:].split("-"))
            requests.append((left, right))
            if left:
                self.assertEqual(request.headers["if-range"], '"original"')
            headers = {"content-range": f"bytes {left}-{right}/4000000",
                       "etag": '"original"' if left <= 32 else '"different"'}
            return httpx.Response(206, headers=headers,
                                  stream=httpx.ByteStream(bytes(32)) if left == 0 else Body())

        with httpx.Client(transport=httpx.MockTransport(reply)) as client:
            f = Ranges(client, MEDIA, prefix=True)
            f.seek(32)
            self.assertEqual(f.read(65536), b"x" * 65536)
            self.assertEqual(f.read(1), b"y")
            f.seek(42)
            self.assertEqual(f.read(1), b"x")
            self.assertEqual(requests, [(0, 31), (32, 1799999)])
            self.assertEqual(f.used, 32 + 2 * 65536)
            f.seek(f.total - 8)
            self.assertEqual(f.read(8), b"")
            self.assertIn("媒体版本改变", str(f.failure))
            self.assertEqual(len(closed), 2)
            f.close()

    def test_prefix_budget_is_not_eof_or_unbounded_consent(self):
        blob = bytes(2_000_000)
        for cap in (32 + 65536, 32 + 65536 + 7):
            calls = []
            with patch("source.MAX_BYTES", cap), httpx.Client(transport=transport(blob, calls)) as c:
                f = Ranges(c, MEDIA, prefix=True, allow_full=True)
                while f.read(32768):
                    pass
                self.assertEqual(f.used, cap)
                self.assertEqual(calls, [(0, 31), (32, cap - 1)])
                self.assertIn("字节上限", str(f.failure))
                f.close()

    def test_prefix_rejects_truncated_response(self):
        def reply(request):
            interval = request.headers["range"].replace("=", " ")
            return httpx.Response(206, headers={"content-range": interval + "/4000000"},
                                  stream=httpx.ByteStream(bytes(32)))

        with httpx.Client(transport=httpx.MockTransport(reply)) as c:
            f = Ranges(c, MEDIA, prefix=True)
            f.seek(32)
            self.assertEqual(f.read(8), b"")
            self.assertIn("传输不完整", str(f.failure))
            f.close()

    def test_seek_and_timeline(self):
        blob = fixture()
        calls = []
        v = Lens(SHORT, transport=transport(blob, calls))
        self.addCleanup(v.close)
        scan = v.scan(0, 1.5)
        self.assertEqual(scan["count"], 43)
        self.assertEqual(scan["max_step"], 3 * scan["min_step"])
        frames = v.frames([1.01, 0.74, 0.74], width=320)
        self.assertEqual(frames[1], frames[2])
        self.assertEqual(frames[1][0]["request"], 0.74)
        self.assertAlmostEqual(frames[1][0]["time"], 23/30)
        self.assertAlmostEqual(frames[0][0]["time"], 32/30)
        self.assertGreater(np.asarray(Image.open(BytesIO(frames[1][1]))).mean(), 240)
        # Independent sequential reference with no seeking.
        with av.open(BytesIO(blob)) as whole:
            ref = next(f for f in whole.decode(video=0) if f.time >= 1.01)
            encoded = BytesIO()
            ref.to_image().save(encoded, "JPEG", quality=94, subsampling=0)
            self.assertEqual(frames[0][1], encoded.getvalue())
        previous = len(calls)
        self.assertEqual(v.frames([1.01], width=320)[0], frames[0])
        self.assertEqual(len(calls), previous)
        self.assertLess(v.source.used, v.source.total * 0.45)
        with self.assertRaisesRegex(Unavailable, "音轨"):
            v.audio(0,1)
        with self.assertRaises(Unavailable):
            v.frames([1], crop=[0,0,0,1])
        with self.assertRaisesRegex(Unavailable, "字节上限"):
            v.scan(0, 7.9)
        self.assertLessEqual(v.source.used, v.source.limit)


if __name__ == "__main__":
    unittest.main()
