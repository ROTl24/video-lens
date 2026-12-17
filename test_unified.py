"""One question entry point, including short scans and timeline follow-ups."""
from argparse import Namespace
import asyncio
from contextlib import nullcontext, redirect_stdout
from io import StringIO
import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import AsyncMock, patch

import cv2
import numpy as np

from adaptive import _bursts, _complement, _different, _windows
from intent import clip_for
from lens import Lens
from overview import merge_labels, overview, timeline_text
import server
from source import Unavailable
from test_lens import MEDIA, fixture, transport
import watch


class TestIntent(TestCase):
    def test_known_clip_or_timestamp(self):
        for q, expected in [
            ("开头的这段动画是怎么做到的？", (0, 15, None)),
            ("前15秒的最后两句字幕是什么？", (0, 15, None)),
            ("前 3.5 秒出现什么字？", (0, 3.5, None)),
            ("第38秒按了什么键？", (36, 40, 38)),
            ("前5s的片头用了什么效果？", (0, 5, None)),
            ("Which button at 1:04?", (62, 66, 64)),
            ("第 8 秒至第 13 秒有什么变化？", (8, 13, None)),
            ("8.2–9.3秒有几次转场？", (8.2, 9.3, None)),
            ("What changes at 0.6 seconds?", (0, 2.6, .6)),
            ("Read the first 9 seconds.", (0, 9, None)),
        ]:
            with self.subTest(question=q):
                self.assertEqual(clip_for(q), expected)

    def test_mixed_or_uncertain_questions_keep_timeline(self):
        for q in ("第3秒和第38秒有什么不同？", "分析开头、中间和结尾", "开头和最后对比",
                  "看完整条视频，开场是什么？", "前30秒说了什么", "前3秒和最后有什么变化",
                  "第38秒以后", "从0到37秒", "What changes between the opening and the end?",
                  "谁按下了按钮？", "第12秒和片尾分别看到了什么？"):
            with self.subTest(question=q):
                self.assertIsNone(clip_for(q))

    def test_bursts_do_not_require_keywords(self):
        keys = [(t, t * 100, 20) for t in range(0, 20, 4)]
        entries = [SimpleNamespace(timestamp=i / 10, is_keyframe=False,
                                   size=45 if 6.5 <= i / 10 < 8 else 10) for i in range(200)]
        stream = SimpleNamespace(time_base=1, index_entries=entries)
        self.assertEqual(set(_bursts(keys, stream)), {1})
        for e in entries:
            e.size = 10
        self.assertEqual(_bursts(keys, stream), {})

    def test_limit_expensive_runs_without_leaving_a_long_gap(self):
        # The first interval can stop a second early. Doing the same in the
        # second one would miss the last five seconds before the next sample.
        step = 256 * 1024
        entries = [SimpleNamespace(timestamp=t, pos=32 + t * step, size=step,
                                   is_keyframe=t in (0, 4, 12)) for t in range(13)]
        stream = SimpleNamespace(time_base=1, index_entries=entries)
        keys = [(e.timestamp, e.pos, e.size) for e in entries if e.is_keyframe]
        samples = {i: (t, np.full((36, 64, 3), i * 100, np.uint8))
                   for i, (t, _, _) in enumerate(keys)}
        packets = []
        source = SimpleNamespace(total=64 * step, limit=28 * step, used=0,
                                 block_size=32768, prefetch=packets.extend)
        lens = SimpleNamespace(format="mp4", source=source, stop=12.5, origin=0)
        self.assertEqual(_windows(lens, samples, keys, stream), [(0, 3), (4, 12)])
        # The truncated run admits two blocks for decode lookahead; the
        # following run already has its final keyframe in the sample cache.
        self.assertEqual(sorted(packets), [(32, 3 * step + 2 * source.block_size),
                                           (32 + 4 * step, 8 * step)])
        packets.clear()
        source.used = source.limit - step
        self.assertEqual(_windows(lens, samples, keys, stream), [])
        self.assertEqual(packets, [])


class TestEvidence(TestCase):
    def test_spare_slot_recovers_a_brief_state_not_a_repeat_at_the_midpoint(self):
        base = np.full((180, 320, 3), 22, np.uint8)
        marked = base.copy()
        marked[70:95, 65:112] = 250
        candidates = {.1: base, .2: marked, 1.: base + 2, 1.9: base + 4}
        chosen = _complement(candidates, [.1, 1.9], {0: base, 2: base}, 3)
        self.assertEqual(list(chosen), [.1, .2, 1.9])
        self.assertIs(chosen[.2], marked)

    def test_repeated_action_keeps_the_return_to_baseline(self):
        off = np.full((180, 320, 3), 30, np.uint8)
        on = off.copy()
        on[75:87, 100:112] = 220
        edges = {0: off, 1.5: off}
        candidates = {.067: off, .3: on, .6: off, .867: on, 1.267: off}
        chosen = _complement(candidates, [.867], edges, 3)
        selected = _different(sorted((edges | chosen).items()))
        self.assertEqual([t for t, _ in selected], [0, .3, .6, .867, 1.5])

    def test_small_local_change_survives_without_keeping_noise(self):
        base = np.zeros((432, 768, 3), np.uint8)
        changed = base.copy()
        changed[60:68, 90:98] = 255
        grain = base.copy()
        grain[64, 94] = 255
        result = _different([(0, base), (.1, grain), (.2, changed), (.3, base)])
        self.assertEqual([t for t, _ in result], [0, .2, .3])

    def test_dense_lines_share_one_original_crop_and_one_detection_pass(self):
        image = np.zeros((360, 640, 3), np.uint8)
        image[96:177, 70:510] = 210
        boxes = [[[80, y], [500, y], [500, y+16], [80, y+16]]
                 for y in (100, 120, 140, 160, 320)]
        with patch("overview.engine") as engine:
            reader = engine.return_value
            reader.side_effect = [(boxes[:2], None), (boxes, None)]
            reader.get_crop_img_list.return_value = [image[:10], image[:10]]
            reader.text_rec.return_value = [("x", .98)] * 4, None
            labels, zoom = timeline_text([(1., image), (2., image)])
            self.assertEqual(reader.call_count, 2)
            reader.text_rec.assert_called_once()
            self.assertEqual(len(labels), 4)
        _, time, crop = zoom
        self.assertEqual(time, 2.)
        self.assertTrue(np.shares_memory(crop, image))
        self.assertEqual(crop.shape[:2], (85, 429))  # the isolated fifth line isn't in the crop

    def test_zoom_shares_grid_budget_and_never_replaces_a_timestamp(self):
        for h, w in [(540, 960), (960, 540)]:
            with self.subTest(size=(h, w)):
                frames = [(i, np.full((h, w, 3), 40 + 5 * i, np.uint8)) for i in range(33)]
                zoom = (120., 2, np.full((300, 480, 3), 255, np.uint8))
                data, raw = overview(iter(frames), ocr=True, count=len(frames), pixels=1_000_000,
                                     recognized=({}, {}), zoom=zoom)
                sheet = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_GRAYSCALE)
                self.assertEqual(data["times"], list(range(33)))
                self.assertLess(sheet.size, 1_300_000)
                self.assertGreater((sheet > 248).sum(), 60_000)
                for i in range(len(frames)):
                    self.assertGreater((sheet == 40 + 5 * i).sum(), 10_000)

    def test_merge_keeps_first_text_small_changes_and_endpoints(self):
        base = np.zeros((36, 64, 3), np.uint8)
        flash = base.copy()
        flash[8:12, 8:12] = 255
        # The later sample completed OCR before the earlier refined frame.
        labels = [(.3, "AB", "A B", base), (.2, "AB", "AB", base)]
        hints, lines = merge_labels(labels)
        samples = [(0, base), (.1, base + 4), (.2, base), (.3, base),
                   (.4, flash), (.5, flash)]
        selected = _different(samples, protected=hints)
        with patch("overview.text_strips", side_effect=AssertionError("repeated OCR")):
            data, _ = overview(selected, count=len(selected), ocr=True, recognized=(hints, lines))
        self.assertEqual(data["times"], [0, .2, .4, .5])
        self.assertEqual(data["ocr_hints"], {.2: ["AB"]})


class TestQuestion(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.movie = fixture(cuts=True)

    def setUp(self):
        self.calls = []
        http = transport(self.movie, self.calls)
        self.enterContext(patch.object(server, "Lens", side_effect=lambda link, **kw:
                                      Lens(link, transport=http, **kw)))
        self.addCleanup(self.release)

    def release(self):
        for sid in list(server.active):
            server.video_close(sid)

    def test_exact_time_includes_real_flash_frame(self):
        result, _ = server.video_inspect(MEDIA, question="第0.76秒画面是什么？", ocr=False)
        data = json.loads(result)
        self.assertTrue(data["closed"])
        self.assertEqual((data["start"], data["end"]), (0, 2.76))
        self.assertIn(0.766666666, data["times"])
        self.assertNotIn("suggested_focus_count", data)
        self.assertFalse(server.active)

    def test_explicit_window_wins_and_invalid_point_releases_session(self):
        result, _ = server.video_inspect(MEDIA, start=.1, end=1.2, question="请看完整条视频", ocr=False)
        data = json.loads(result)
        self.assertTrue(all(.1 <= t < 1.2 for t in data["times"]))
        with self.assertRaisesRegex(Unavailable, "超出视频时长"):
            server.video_inspect(MEDIA, question="第99秒是什么？", ocr=False)
        self.assertFalse(server.active)

    def test_one_public_schema_and_no_mode_for_reinspection(self):
        tools = asyncio.run(server.mcp.list_tools())
        schema = next(t.inputSchema for t in tools if t.name == "video_inspect")
        self.assertIn("question", schema["properties"])
        self.assertNotIn("mode", schema["properties"])
        raw, _ = server.video_inspect(MEDIA, question="开头和片尾有什么变化？", ocr=False)
        data = json.loads(raw)
        self.assertEqual(data["coverage"], "samples")
        raw, _ = server.video_inspect(MEDIA, focus=[.5], ocr=False)
        detail = json.loads(raw)
        self.assertEqual(detail["coverage"], "focus")
        self.assertLessEqual(detail["media_bytes"], data["byte_limit"])
        server.video_close(data["session"])

    def test_prepared_reader_gets_only_the_asked_clip(self):
        args = Namespace(link=MEDIA, mode="auto", start=0, end=None, question="看前1秒",
                         json=True, allow_full=False)
        reader = AsyncMock(return_value=("确认", {"input_tokens": 12}))
        out = StringIO()
        with patch("watch.reader_command", return_value=["reader"]), \
                patch("auto_reader.launch", return_value=nullcontext(reader)), \
                patch("overview.text_strips", return_value=[]), redirect_stdout(out):
            asyncio.run(watch.watch(args))
        prompt, jpeg, review = reader.await_args.args
        self.assertNotIn(MEDIA, prompt)
        self.assertIn("[0,1.0)", prompt)
        self.assertTrue(jpeg.startswith(b"\xff\xd8"))
        self.assertIsNone(review)
        data = json.loads(out.getvalue().splitlines()[0])["preview"]
        self.assertEqual((data["coverage"], data["count"]), ("clip", 30))
        self.assertFalse(server.active)

    def test_no_model_turn_or_leaked_process_if_preview_fails(self):
        args = Namespace(link=MEDIA, mode="auto", start=0, end=None, question="第99秒",
                         json=True, allow_full=False)
        reader = AsyncMock()
        launch = AsyncMock()
        launch.__aenter__.return_value = reader
        with patch("watch.reader_command", return_value=["reader"]), \
                patch("auto_reader.launch", return_value=launch), self.assertRaises(BaseExceptionGroup):
            asyncio.run(watch.watch(args))
        launch.__aexit__.assert_awaited_once()
        reader.assert_not_awaited()
        self.assertFalse(server.active)
