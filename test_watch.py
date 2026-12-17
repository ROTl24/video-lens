"""Exercise the in-process MCP client without a live URL or a model call."""
import argparse
import asyncio
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from lens import Lens
import server
from test_lens import SHORT, fixture, transport
import watch


class TestWatch(unittest.TestCase):
    def test_deep_question_uses_two_images_and_counts_both_turns(self):
        args = argparse.Namespace(link=SHORT, mode="deep", start=0, end=None,
                                  question="最后有什么变化？", json=True, allow_full=True)
        source = transport(fixture(cuts=True), [])
        turns = []

        def read(command, prompt, sheet, *, detail=None, schema=None):
            self.assertNotIn(SHORT, prompt)
            self.assertIn(args.question, prompt)
            self.assertIn("--disable", command)
            self.assertTrue(sheet.startswith(b"\xff\xd8"))
            turns.append(sheet)
            if schema:
                self.assertIsNone(detail)
                yield "answer", '{"times":[6.2]}'
                yield "usage", dict(input_tokens=150, cached_input_tokens=70, output_tokens=20)
            else:
                self.assertTrue(detail.startswith(b"\xff\xd8"))
                yield "answer", "已确认"
                yield "usage", dict(input_tokens=220, cached_input_tokens=10, output_tokens=100)

        output = StringIO()
        with patch.object(server, "Lens", side_effect=lambda link, **kw: Lens(
                link, transport=source, **kw)), patch("overview.text_strips", return_value=[]), \
                patch("watch.reader_command", return_value=["reader"]), \
                patch("watch._read", side_effect=read), redirect_stdout(output):
            asyncio.run(watch.watch(args))
        self.assertEqual(len(turns), 2)
        self.assertEqual(turns[0], turns[1])
        result = {}
        for line in output.getvalue().splitlines():
            result.update(json.loads(line))
        self.assertEqual(result["answer"], "已确认")
        self.assertEqual(result["usage"], dict(input_tokens=370, cached_input_tokens=80, output_tokens=120))
        self.assertTrue(any(abs(t - 6.2) < .04 for t in result["focus"]["times"]))
        self.assertEqual(result["preview"]["media_bytes"], result["focus"]["media_bytes"])
        self.assertFalse(server.active)

    def test_planner_failure_releases_session(self):
        args = argparse.Namespace(link=SHORT, mode="deep", start=0, end=None,
                                  question="哪里？", json=False, allow_full=True)
        source = transport(fixture(), [])
        with patch.object(server, "Lens", side_effect=lambda link, **kw: Lens(
                link, transport=source, **kw)), patch("overview.text_strips", return_value=[]), \
                patch("watch.reader_command", return_value=["reader"]), \
                patch("watch.locate", side_effect=RuntimeError("plan failed")), redirect_stdout(StringIO()):
            with self.assertRaises(BaseExceptionGroup) as failure:
                asyncio.run(watch.watch(args))
        self.assertIsNotNone(failure.exception.subgroup(RuntimeError))
        self.assertFalse(server.active)

    def test_focus_replays_a_rounded_label_at_original_pts(self):
        stamp = 7.066666666
        events = [("answer", '{"times":[7.067,4.25]}'), ("usage", {})]
        data = dict(times=[stamp], ocr_hints={}, end=8)
        with patch("watch._read", return_value=events):
            times, _ = watch.locate([], data, b"", "动作")
        self.assertEqual(times, [stamp, 4.25])

    def test_followups_reuse_one_preview(self):
        calls = []
        source = transport(fixture(cuts=True), calls)
        args = argparse.Namespace(link=SHORT, start=0, end=1.8, question=None,
                                  json=False, allow_full=False)
        with patch.object(server, "Lens", side_effect=lambda link, **kw: Lens(
                link, transport=source, **kw)) as opened, \
                patch("overview.text_strips", return_value=[]), \
                patch("watch.reader_command", return_value=["reader"]), \
                patch("watch.ask", return_value=[]) as ask, \
                patch("builtins.input", side_effect=["开头呢？", "然后呢？", ""]):
            asyncio.run(watch.watch(args))
        opened.assert_called_once()
        self.assertFalse(server.active)
        first, second = [call.args for call in ask.call_args_list]
        self.assertEqual(first[1]["count"], 52)
        self.assertIs(first[2], second[2])
        self.assertEqual([first[3], second[3]], ["开头呢？", "然后呢？"])

    def test_command_is_scoped_to_reader(self):
        services = [{"name": "other-mcp", "enabled": True}, {"name": "off", "enabled": False}]
        with patch("watch.shutil.which", return_value="codex"), \
                patch("watch.subprocess.check_output", return_value=json.dumps(services)) as listing:
            command = watch.reader_command()
        self.assertIn("plugins", listing.call_args.args[0])
        self.assertIn("skills.include_instructions=false", command)
        self.assertIn("read-only", command)
        self.assertIn("mcp_servers.other-mcp.enabled=false", command)
        self.assertNotIn("mcp_servers.off.enabled=false", command)

    def test_switch_video_reuses_reader_but_not_evidence(self):
        args = argparse.Namespace(link=None, start=0, end=None, question=None,
                                  json=False, allow_full=False)
        answers = [SHORT, "第一条", "", SHORT + "?other", "第二条", "", ""]
        with patch("watch.preview", side_effect=[({}, b"first"), ({}, b"second")]) as preview, \
                patch("watch.reader_command", return_value=["reader"]) as command, \
                patch("watch.ask", return_value=[]) as ask, patch("builtins.input", side_effect=answers):
            asyncio.run(watch.watch(args))
        command.assert_called_once()
        self.assertEqual([c.args[2] for c in ask.call_args_list], [b"first", b"second"])
        self.assertIs(preview.call_args_list[0].args[0], preview.call_args_list[1].args[0])

    def test_no_answer_is_an_error_and_temp_preview_is_removed(self):
        with patch("watch.subprocess.Popen", wraps=watch.subprocess.Popen) as proc:
            with self.assertRaisesRegex(RuntimeError, "未完成"):
                list(watch.ask([sys.executable, "-c", "import sys;sys.stdin.buffer.read()"],
                               dict(start=0, end=2, ocr_hints={}), b"jpeg", "what?"))
        self.assertFalse(Path(proc.call_args.kwargs["cwd"]).exists())

    def test_only_preview_and_question_reach_reader(self):
        script = """
import json, sys
from pathlib import Path
assert Path('preview.jpg').read_bytes() == b'jpeg'
text = sys.stdin.buffer.read().decode('utf8')
print(json.dumps(dict(type='item.completed', item=dict(type='agent_message', text=text))))
print(json.dumps(dict(type='turn.completed', usage=dict(output_tokens=12))))
"""
        data = dict(start=0, end=2, id="private-id", ocr_hints={"1.234567": ["中文"]})
        with patch("watch.subprocess.Popen", wraps=watch.subprocess.Popen) as proc:
            events = dict(watch.ask([sys.executable, "-c", script], data, b"jpeg", "问题 & |"))
        self.assertIn("问题 & |", events["answer"])
        self.assertIn("1.235", events["answer"])
        self.assertIn("中文", events["answer"])
        self.assertNotIn("private-id", events["answer"])
        self.assertEqual(events["usage"]["output_tokens"], 12)
        self.assertFalse(Path(proc.call_args.kwargs["cwd"]).exists())
