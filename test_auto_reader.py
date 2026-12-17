"""Replay a Codex stdio turn without running Codex or accessing a network."""
import asyncio
import json
from pathlib import Path
import unittest
from unittest.mock import AsyncMock, Mock, patch

from auto_reader import read


def event(method, **params):
    return {"method": method, "params": {"threadId": "thread", "turnId": "turn", **params}}


def request(id, **args):
    return dict(event("item/tool/call", tool="review_video", arguments=args), id=id)


def fake_server(*steps):
    proc = Mock(returncode=None, stdout=asyncio.StreamReader(), wait=AsyncMock(), communicate=AsyncMock())
    proc.stdin.drain = AsyncMock()
    for msg in [
        {"id": 1, "result": {}},
        {"id": 2, "result": {"thread": {"id": "thread"}, "approvalPolicy": "never",
                              "sandbox": {"type": "readOnly", "networkAccess": False}}},
        {"id": 3, "result": {"turn": {"id": "turn"}}},
        event("thread/tokenUsage/updated", tokenUsage={"total": {"inputTokens": 120}}),
        event("item/completed", item={"type": "agentMessage", "text": "初步判断", "phase": "commentary"}),
        *steps,
        event("item/completed", item={"type": "agentMessage", "text": "最终结论", "phase": "final_answer"}),
        event("turn/completed", turn={"id": "turn", "status": "completed"}),
        event("thread/tokenUsage/updated", tokenUsage={"total": {
            "inputTokens": 240, "cachedInputTokens": 80, "outputTokens": 15}}),
    ]:
        proc.stdout.feed_data(json.dumps(msg).encode() + b"\n")
    proc.stdout.feed_eof()
    def exited():
        proc.returncode = 0
        return proc.returncode
    proc.wait.side_effect = exited
    return proc


class TestAutoReader(unittest.IsolatedAsyncioTestCase):
    async def run_reader(self, inspect, *steps, flags=()):
        proc = fake_server(*steps)
        command = ["codex", "exec", "--json", "--disable", "plugins",
                   "-c", "mcp_servers.example.enabled=false", *flags]
        with patch("asyncio.create_subprocess_exec", return_value=proc) as launch:
            answer, usage = await read(command, "问题", b"main", inspect)
        self.assertEqual(answer, "最终结论")
        self.assertEqual(usage, {"input_tokens": 240, "cached_input_tokens": 80, "output_tokens": 15})
        self.assertFalse(Path(launch.call_args.kwargs["cwd"]).exists())
        self.assertIn("mcp_servers.example.enabled=false", launch.call_args.args)
        self.assertNotIn("exec", launch.call_args.args)
        self.assertIn("model_verbosity=low", launch.call_args.args)
        for tool in ("image_generation", "view_image", "tool_suggest", "sleep_tool"):
            self.assertIn(f"features.{tool}=false", launch.call_args.args)
        if flags:
            self.assertIn('model_reasoning_effort="medium"', launch.call_args.args)
        proc.stdin.close.assert_called_once()
        messages = [json.loads(c.args[0]) for c in proc.stdin.write.call_args_list]
        self.assertEqual(messages[2]["params"]["model"], "demo" if flags else None)
        self.assertTrue(messages[2]["params"]["ephemeral"])
        self.assertEqual(messages[2]["params"]["environments"], [])
        self.assertEqual(len(messages[2]["params"]["dynamicTools"]), int(inspect is not None))
        if inspect is not None:
            self.assertEqual(messages[2]["params"]["dynamicTools"][0]["name"], "review_video")
        self.assertEqual(messages[3]["params"]["input"][1]["url"], "data:image/jpeg;base64,bWFpbg==")
        return messages[4:]

    async def test_direct_answer_does_not_fetch_more(self):
        self.assertEqual(await self.run_reader(None), [])
        inspect = AsyncMock()
        self.assertEqual(await self.run_reader(inspect), [])
        inspect.assert_not_called()

    async def test_send_only_new_images_and_bound_repeated_requests(self):
        inspect = AsyncMock(return_value=("新证据", b"extra"))
        focus = dict(times=[2], crop=[0, 0, 1, 1])
        steps = await self.run_reader(inspect, request(4, whole=True), request(5, **focus),
                                      {"id": 4, "result": {"turnId": "turn"}}, request(6, **focus),
                                      request(7, whole=True), {"id": 5, "result": {"turnId": "turn"}},
                                      request(8, whole=True),
                                      flags=["-m", "demo", "-c", 'model_reasoning_effort="medium"'])
        results = [step["result"] for step in steps if "result" in step]
        self.assertEqual([r["success"] for r in results], [False, True, False, True, False])
        self.assertEqual([c.args[0] for c in inspect.await_args_list], [focus, {"whole": True}])
        self.assertIn("新证据", results[1]["contentItems"][0]["text"])
        self.assertNotIn("base64", str(results))
        for pos in [1, 4]:
            self.assertEqual(steps[pos]["method"], "turn/steer")
            self.assertEqual(steps[pos]["params"], {"threadId": "thread", "expectedTurnId": "turn",
                              "input": [{"type": "image", "url": "data:image/jpeg;base64,ZXh0cmE="}]})

    async def test_failed_review_does_not_echo_source_or_expand(self):
        inspect = AsyncMock(side_effect=RuntimeError("private media url"))
        results = await self.run_reader(inspect, request(4, times=[7]), request(5, whole=True))
        inspect.assert_awaited_once()
        self.assertNotIn("private", str(results))
        self.assertFalse(any(r["result"]["success"] for r in results))

    async def test_mismatched_turn_rejects_attachment_and_closes_process(self):
        proc = fake_server(request(10, times=[2]), {"id": 4, "result": {"turnId": "wrong"}})
        with patch("asyncio.create_subprocess_exec", return_value=proc), self.assertRaisesRegex(RuntimeError, "补充画面"):
            await read(["codex"], "问题", b"main", AsyncMock(return_value=("文字", b"detail")))
        proc.stdin.close.assert_called_once()
        proc.kill.assert_called_once()
        proc.communicate.assert_awaited_once()
        self.assertNotIn('"success": true', str(proc.stdin.write.call_args_list))

    async def test_unrelated_request_stops_the_reader(self):
        msg = request(4, times=[1])
        msg["params"]["threadId"] = "another"
        proc = fake_server(msg)
        inspect = AsyncMock()
        with patch("asyncio.create_subprocess_exec", return_value=proc), self.assertRaisesRegex(RuntimeError, "拒绝"):
            await read(["codex"], "问题", b"main", inspect)
        proc.kill.assert_called_once()
        inspect.assert_not_called()
