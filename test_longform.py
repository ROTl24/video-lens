"""Offline end-to-end checks for long timelines and question-directed reinspection."""
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import av
import numpy as np
from PIL import Image

from lens import Lens
import server
from source import Unavailable
from test_lens import MEDIA, fixture, transport


class TestLongform(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.link = str(Path(tmp.name, "timeline.mp4"))
        # Three 8-second shots. A single yellow frame at 20s tests precise focus.
        rng = np.random.default_rng(7)
        with av.open(cls.link, "w") as mux:
            video = mux.add_stream("mpeg4", rate=10)
            video.cctx.width, video.cctx.height = 160, 96
            video.cctx.pix_fmt = "yuv420p"
            video.cctx.gop_size = 10
            for i in range(240):
                pixels = np.zeros((96, 160, 3), np.uint8)
                pixels[:, :, i // 80] = 255
                if i == 200:
                    pixels[:] = (255, 255, 0)
                # Enough moving texture for a meaningful Range budget.
                pixels[-24:] = rng.integers(0, 256, size=(24, 160, 3), dtype=np.uint8)
                frame = av.VideoFrame.from_ndarray(pixels, format="rgb24")
                frame.pts = i
                mux.mux(video.encode(frame))
            mux.mux(video.encode())
        cls.movie = Path(cls.link).read_bytes()

    def assert_shots(self, picture, *colors):
        sheet = np.asarray(Image.open(BytesIO(picture.data)))
        for color in colors:
            matching = (np.abs(sheet - color) < 30).all(axis=2)
            self.assertGreater(matching.sum(), 1000, f"Missing RGB shot {color}")

    def test_auto_finds_and_merges_evidence_before_the_agent_answers(self):
        for link, coverage in [(self.link, "scan"), (MEDIA, "samples")]:
            calls = []
            media = transport(self.movie, calls)
            results = []
            with self.subTest(coverage=coverage), patch.object(
                    server, "Lens", lambda url, **kw: Lens(url, transport=media, **kw)):
                for question in ("这个视频讲了什么", "反推这个视频的提示词", "描述文字和运动方向"):
                    calls.clear()
                    raw, image = server.video_inspect(link, question=question, ocr=False)
                    data = json.loads(raw)
                    closed = server.video_close(data["session"])
                    self.assertEqual(data["coverage"], coverage)
                    self.assertEqual(data["times"], sorted(set(data["times"])))
                    self.assertEqual(data["end"], 24)
                    self.assert_shots(image, (255, 0, 0), (0, 255, 0), (0, 0, 255))
                    self.assertTrue(data["windows"])
                    for w in data["windows"]:
                        self.assertGreater(w["count"], 1)
                        self.assertLessEqual(w["end"] - w["start"], 16)
                        self.assertTrue(any(w["start"] <= t < w["end"] for t in data["times"]))
                    edges = [0, *data["times"], data["end"]]
                    gap = max(zip(edges, edges[1:]), key=lambda pair: pair[1] - pair[0])
                    self.assertEqual(data["largest_tile_gap"], list(gap))
                    self.assertEqual(closed["media_bytes"], sum(b - a + 1 for a, b in calls))
                    self.assertLessEqual(closed["media_bytes"], len(self.movie) * .45)
                    results.append((data["times"], data["windows"], image.data))
                self.assertEqual(results[0], results[1])
                self.assertEqual(results[1], results[2])

    def test_fast_stops_at_15_but_full_shows_all_three_shots(self):
        fast, _ = server.video_inspect(self.link, ocr=False)
        self.assertEqual(json.loads(fast)["end"], 15)
        raw, picture = server.video_inspect(self.link, mode="full", ocr=False)
        data = json.loads(raw)
        self.assertEqual((data["coverage"], data["start"], data["end"]), ("scan", 0, 24))
        self.assertEqual(data["times"], sorted(set(data["times"])))
        self.assertEqual({int(t // 8) for t in data["times"]}, {0, 1, 2})
        self.assertEqual(data["ocr_hints"], {})
        self.assertTrue(data["closed"])
        self.assertFalse(server.active)
        self.assert_shots(picture, (255, 0, 0), (0, 255, 0), (0, 0, 255))

    def test_deep_reads_after_15s_and_reuses_authorized_bytes(self):
        calls = []
        media = transport(self.movie, calls)
        with patch.object(server, "Lens", lambda link, **kw: Lens(link, transport=media, **kw)):
            raw, _ = server.video_inspect(MEDIA, mode="deep", allow_full=True, ocr=False)
            plan = json.loads(raw)
            sid = plan["session"]
            try:
                self.assertEqual((plan["coverage"], plan["closed"]), ("scan", False))
                self.assertTrue(plan["expanded"])
                before = len(calls)
                raw, picture = server.video_inspect(MEDIA, mode="deep", focus=[20, 3], ocr=False)
                detail = json.loads(raw)
                self.assertEqual(detail["coverage"], "focus")
                self.assertEqual(detail["times"], sorted(set(detail["times"])))
                for t in (3, 20):
                    self.assertIn(t, detail["times"])
                    self.assertTrue(any(w["start"] <= t < w["end"] for w in detail["windows"]))
                self.assertTrue(all(w["end"] - w["start"] <= 16 for w in detail["windows"]))
                self.assertEqual(detail["media_bytes"], plan["media_bytes"])
                self.assertEqual(len(calls), before)
                self.assert_shots(picture, (255, 255, 0))
            finally:
                server.video_close(sid)
        self.assertFalse(server.active)

    def test_authorized_fragmented_movie_streams_once_before_indexing(self):
        calls = []
        movie = fixture(fragmented=True)
        media = transport(movie, calls)
        with patch.object(server, "Lens", lambda link, **kw: Lens(link, transport=media, **kw)):
            raw, _ = server.video_inspect(MEDIA, mode="full", allow_full=True, ocr=False)
        data = json.loads(raw)
        self.assertEqual(data["count"], 240)
        self.assertEqual(calls, [(0, 31), (32, len(movie) - 1)])

    def test_remote_survey_does_not_assume_full_read_permission(self):
        media = transport(self.movie, [])
        with patch.object(server, "Lens", lambda link, **kw: Lens(link, transport=media, **kw)):
            raw, _ = server.video_inspect(MEDIA, mode="full", ocr=False)
        data = json.loads(raw)
        self.assertEqual(data["coverage"], "keyframes")
        self.assertGreater(max(data["times"]), 16)
        self.assertLessEqual(data["media_bytes"], len(self.movie) * 45 // 100)
        self.assertFalse(data["expanded"])
        self.assertFalse(server.active)

    def test_sparse_focus_reuses_budget_and_closes_response(self):
        calls = []
        media = transport(self.movie, calls)
        with patch.object(server, "Lens", lambda link, **kw: Lens(link, transport=media, **kw)):
            raw, _ = server.video_inspect(MEDIA, mode="deep", ocr=False)
            plan = json.loads(raw)
            sid = plan["session"]
            try:
                self.assertEqual(plan["coverage"], "keyframes")
                self.assertIn(plan["suggested_focus_count"], [1, 2])
                source = server.current(sid).source
                before = len(calls)
                raw, _ = server.video_inspect(MEDIA, mode="deep", focus=[20], ocr=False)
                detail = json.loads(raw)
                self.assertIn(20, detail["times"])
                self.assertLessEqual(detail["media_bytes"], len(self.movie) * 45 // 100)
                self.assertGreater(detail["media_bytes"], plan["media_bytes"])
                self.assertLess(len(calls) - before, 5)
                self.assertIsNone(source.stream)
                self.assertFalse(source.sequential)
            finally:
                server.video_close(sid)

    def test_deep_planning_error_releases_its_session_but_not_a_callers(self):
        with patch.object(server, "survey", side_effect=Unavailable("failed survey")):
            with self.assertRaisesRegex(Unavailable, "failed survey"):
                server.video_inspect(self.link, mode="deep")
            self.assertFalse(server.active)
            sid = server.video_open(self.link)["session"]
            try:
                with self.assertRaisesRegex(Unavailable, "failed survey"):
                    server.video_inspect(self.link, mode="deep")
                self.assertIn(sid, server.active)
            finally:
                server.video_close(sid)

    def test_reject_conflicting_intervals_and_invalid_focus_without_leaking_session(self):
        for options in (dict(mode="full", start=1), dict(mode="deep", end=2),
                        dict(mode="fast", focus=[1]), dict(mode="full", focus=[1])):
            with self.subTest(options=options), self.assertRaises(Unavailable):
                server.video_inspect(self.link, ocr=False, **options)
        for focus in ([], [0, 1, 2, 3, 4], [-1], [24], [float("nan")], [float("inf")]):
            with self.subTest(focus=focus):
                with self.assertRaises(Unavailable):
                    server.video_inspect(self.link, mode="deep", focus=focus, ocr=False)
                self.assertFalse(server.active)
