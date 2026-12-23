"""Exercise Auto from MCP metadata to the CLI reader without network or model calls."""
import argparse
import asyncio
from contextlib import nullcontext, redirect_stdout
from io import StringIO
import json
import re
from unittest import TestCase
from unittest.mock import AsyncMock, patch

import httpx

from lens import Lens
import server
from source import Ranges, Unavailable
from test_lens import MEDIA, fixture, transport
import watch


class TestAuto(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.movie = fixture(cuts=True)

    def setUp(self):
        self.calls = []
        source = transport(self.movie, self.calls)
        self.enterContext(patch.object(server, "Lens", side_effect=lambda link, **kw:
                          Lens(link, transport=source, **kw)))
        self.addCleanup(self.cleanup)

    def cleanup(self):
        for session in list(server.active):
            server.video_close(session)

    def inspect(self, **kwargs):
        raw, image = server.video_inspect(MEDIA, mode="auto", ocr=False, **kwargs)
        self.assertTrue(image.data.startswith(b"\xff\xd8"))
        return json.loads(raw)

    def test_explicit_interval_is_not_expanded(self):
        view = self.inspect(start=1, end=1.5)
        self.assertTrue(view["closed"])
        self.assertTrue(all(1 <= t < 1.5 for t in view["times"]))
        self.assertNotIn("session", view)

    def test_legacy_modes_cannot_request_authorized_review(self):
        for mode in ("fast", "deep", "full"):
            with self.assertRaises(Unavailable):
                server.video_inspect(MEDIA, mode=mode, whole=True)
            with self.assertRaises(Unavailable):
                server.video_inspect(MEDIA, mode=mode, crop=[0, 0, 1, 1])
        self.assertEqual(self.calls, [])

    def test_sparse_reuses_cache_only_and_requires_a_matching_session(self):
        with self.assertRaises(Unavailable):
            self.inspect(focus=[3])
        plan = self.inspect()
        self.assertEqual(plan["coverage"], "samples")
        self.assertFalse(plan["can_scan"])
        self.assertFalse(plan["closed"])
        self.assertGreater(max(plan["times"]), .75 * plan["end"])
        with self.assertRaises(Unavailable):
            self.inspect(whole=True)
        with self.assertRaises(Unavailable):
            self.inspect(focus=[3], allow_full=True)
        with self.assertRaises(Unavailable):
            self.inspect(focus=[3], crop=[.5, .1, .3, .9])
        with self.assertRaises(Unavailable):
            server.video_inspect(MEDIA + "?other", mode="auto", focus=[3])
        crop = [.1, .2, .8, .75]
        detail = self.inspect(focus=[.5], crop=crop)
        self.assertEqual(detail["crop"], crop)
        self.assertIn(.5, detail["times"])
        self.assertLessEqual(detail["media_bytes"], plan["byte_limit"])
        before = list(self.calls)
        self.inspect(focus=[.5], crop=crop)
        self.assertEqual(self.calls, before)
        self.assertTrue(server.video_close(plan["session"])["closed"])

    def test_explicit_review_reads_missing_blocks_not_a_new_copy(self):
        plan = self.inspect(allow_full=True)
        self.assertTrue(plan["can_scan"])
        self.assertLess(plan["media_bytes"], len(self.movie))
        before = len(self.calls)
        detail = self.inspect(focus=[3.2])
        self.assertGreater(detail["media_bytes"], plan["media_bytes"])
        self.assertLess(len(self.calls) - before, 8)
        result = self.inspect(whole=True)
        self.assertEqual(result["coverage"], "scan")
        self.assertEqual(result["media_bytes"], len(self.movie))
        self.assertEqual(result["count"], 240)
        server.video_close(plan["session"])

    def run_watch(self, reader):
        args = argparse.Namespace(link=MEDIA, mode="auto", start=0, end=None,
                                  question="哪个步骤变了", json=True, allow_full=False)
        output = StringIO()
        with patch("overview.timeline_text", return_value=([], None)), patch("watch.reader_command", return_value=["reader"]), \
                patch("auto_reader.launch", return_value=nullcontext()), \
                patch("auto_reader.read", side_effect=reader), redirect_stdout(output):
            asyncio.run(watch.watch(args))
        self.assertFalse(server.active)
        return {k: v for line in output.getvalue().splitlines() for k, v in json.loads(line).items()}

    def test_caption_times_match_grid_without_inventing_extra_events(self):
        hints = {"1.234567": ["第一行", "第二行\n9.000s"], "4.0": ["小字"]}
        text = watch._caption_evidence({"ocr_hints": hints})
        self.assertEqual(text.splitlines(), ['1.235s ["第一行","第二行\\n9.000s"]', '4.000s ["小字"]'])

    def test_direct_answer_stops_without_focus(self):
        async def direct(command, prompt, sheet, inspect):
            self.assertIn("哪个步骤变了", prompt)
            self.assertNotIn(MEDIA, prompt)
            return "确认", {"input_tokens": 17}
        report = self.run_watch(direct)
        self.assertNotIn("focus", report)
        self.assertEqual(report["usage"]["input_tokens"], 17)
        self.assertEqual(report["close"]["media_bytes"], report["preview"]["media_bytes"])

    def test_question_and_full_evidence_reach_the_reader_once(self):
        data = dict(start=0, end=18.5, suggested_focus_count=2, can_scan=False,
                    ocr_hints={"0.25": ["A", "B"], "11.125": ["B", "C"]})
        reader = AsyncMock(return_value=("ok", {"input_tokens": 14}))
        question = "按原格式详细描述变化"
        asyncio.run(watch.auto_answer(reader, data, b"exact-sheet", question, None, MEDIA,
                                      emit=None))
        reader.assert_awaited_once()
        prompt, sheet, inspect = reader.await_args.args
        self.assertEqual(sheet, b"exact-sheet")
        self.assertEqual(prompt.count(question), 1)
        self.assertEqual(prompt.count('0.250s ["A","B"]\n11.125s ["B","C"]'), 1)
        self.assertNotIn(MEDIA, prompt)
        with self.assertRaisesRegex(RuntimeError, "扩读"):
            asyncio.run(inspect({"whole": True}))
        with self.assertRaisesRegex(RuntimeError, "焦点数量"):
            asyncio.run(inspect({"times": [1, 2, 3]}))

    def test_incremental_review_and_cumulative_usage(self):
        async def review(command, prompt, sheet, inspect):
            with self.assertRaises(RuntimeError):
                await inspect({"whole": True})
            text, detail = await inspect({"times": [.5]})
            self.assertNotEqual(sheet, detail)
            self.assertIn("补充", text)
            return "核对完毕", {"input_tokens": 120, "cached_input_tokens": 35}
        report = self.run_watch(review)
        self.assertEqual(report["focus"]["requested"], [.5])
        self.assertEqual(report["close"]["media_bytes"], report["focus"]["media_bytes"])
        self.assertEqual(report["usage"], {"input_tokens": 120, "cached_input_tokens": 35})

    def test_reader_failure_closes_auto_session(self):
        with self.assertRaises(BaseExceptionGroup) as error:
            self.run_watch(RuntimeError("reader failed"))
        self.assertIsNotNone(error.exception.subgroup(RuntimeError))
        self.assertFalse(server.active)

    def test_reader_setup_failure_closes_a_completed_preview(self):
        args = argparse.Namespace(link=MEDIA, mode="auto", start=0, end=None,
                                  question="画面", json=False, allow_full=False)
        with patch("watch.reader_command", side_effect=RuntimeError("missing CLI")), \
                patch("overview.timeline_text", return_value=([], None)), self.assertRaises(BaseExceptionGroup):
            asyncio.run(watch.watch(args))
        self.assertTrue(self.calls)
        self.assertFalse(server.active)

    def test_large_front_index_is_fetched_without_one_request_per_block(self):
        length = 300 * 1024
        header = (32).to_bytes(4, "big") + b"ftyp" + bytes(24) + length.to_bytes(4, "big") + b"moov"
        movie = header + bytes(8 * 1024**2)
        with httpx.Client(transport=transport(movie, self.calls)) as client:
            source = Ranges(client, MEDIA, prefix=True)
            source.prepare_samples()
            source.seek(32 + length - 1)
            self.assertEqual(source.read(1), b"\x00")
            self.assertEqual(len(self.calls), 3)  # Length probe, prefix, index remainder.
            self.assertEqual(self.calls[2][0], self.calls[1][1] + 1)
            self.assertEqual(source.used, self.calls[-1][1] + 1)
            self.assertLess(source.used, length + 128 * 1024)
            source.close()

    def test_index_is_found_across_a_block_edge(self):
        # A 28-byte ftyp puts the next box header across the end of the 32-byte probe.
        moov = (1000).to_bytes(4, "big") + b"moov" + bytes(992)
        rest = b"".join((900_000).to_bytes(4, "big") + b"moof" + bytes(899_992) for _ in range(9))
        movie = (28).to_bytes(4, "big") + b"ftyp" + bytes(20) + moov + rest
        with httpx.Client(transport=transport(movie, self.calls)) as client:
            source = Ranges(client, MEDIA, prefix=True)
            source.prepare_samples()
            self.assertEqual(len(self.calls), 2)  # Length probe and prefix. No walk along the fragments.
            source.close()

    def test_tail_index_is_fetched_in_one_request(self):
        length = 900 * 1024
        for wide in (False, True):
            size = 8 * 1024**2
            media = ((1).to_bytes(4, "big") + b"mdat" + size.to_bytes(8, "big") if wide
                     else size.to_bytes(4, "big") + b"mdat" + bytes(8)) + bytes(size - 16)
            index = length.to_bytes(4, "big") + b"moov" + bytes(length - 8)
            movie = (32).to_bytes(4, "big") + b"ftyp" + bytes(24) + media + index
            self.calls.clear()
            with self.subTest(wide=wide), httpx.Client(transport=transport(movie, self.calls)) as client:
                source = Ranges(client, MEDIA, prefix=True)
                source.prepare_samples()
                source.seek(len(movie) - length)
                self.assertEqual(source.read(8), index[:8])
                source.seek(len(movie) - 1)
                self.assertEqual(source.read(1), b"\x00")
                self.assertEqual(len(self.calls), 4)  # Length probe, prefix, box header, index remainder.
                source.close()

    def test_index_prefetch_never_reads_a_cached_block_twice(self):
        with httpx.Client(transport=transport(self.movie, self.calls)) as client:
            source = Ranges(client, MEDIA, prefix=True)
            source.prepare_samples()
            step = source.block_size
            initial = source.used
            # The metadata prefix can span several small cache blocks.
            last = max(b for b in source.blocks if b < source.total // 2)  # Not the tail index.
            requests = [(last + i * step, step) for i in (0, 2, 3, 2, 6, 8)]
            source.prefetch(requests)
            first = list(self.calls)
            source.prefetch(requests)
            self.assertEqual(self.calls, first)
            self.assertEqual(source.used, sum(end - start + 1 for start, end in first))
            self.assertEqual(source.used, initial + 4 * step)
            self.assertEqual(source.requests, len(first))
            self.assertLessEqual(source.used, source.limit)
            for start, block in source.blocks.items():
                self.assertEqual(block, self.movie[start:start + len(block)])

    def test_changed_media_stops_before_the_next_wave(self):
        def changed(req):
            start, end = map(int, re.fullmatch(r"bytes=(\d+)-(\d+)", req.headers["range"]).groups())
            self.calls.append(start)
            tag = '"new"' if start == changed_offset else '"original"'
            return httpx.Response(206, headers={"content-range": f"bytes {start}-{end}/{len(self.movie)}",
                                  "etag": tag}, stream=httpx.ByteStream(self.movie[start:end+1]))
        changed_offset = None
        with httpx.Client(transport=httpx.MockTransport(changed)) as client:
            source = Ranges(client, MEDIA, prefix=True)
            source.prepare_samples()
            block_size = source.block_size
            initial = source.used
            last = max(b for b in source.blocks if b < source.total // 2)  # Not the tail index.
            changed_offset = last + 2 * block_size
            with self.assertRaisesRegex(Unavailable, "版本改变"):
                source.prefetch([(last + i * block_size, 1) for i in (2, 4, 6, 8)])
            self.assertNotIn(last + 8 * block_size, self.calls)
            self.assertEqual(source.used, initial + 2 * block_size)
