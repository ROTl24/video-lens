"""End-to-end public-link smoke test through the actual MCP stdio transport."""
import argparse
import asyncio
from base64 import b64decode
from io import BytesIO
import json
from pathlib import Path
import shutil
import subprocess
import sys
from time import perf_counter
import wave

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

# The timing and OCR assertions below refer to a specific recording, not an arbitrary video.
fixture = Path(__file__).with_name(".videolens-test.json")
source = json.loads(fixture.read_text(encoding="utf-8-sig")) if fixture.is_file() else {}
LINK = source.get("link")
WORK_ID = source.get("work_id")


async def verify(registered=False, *, list_tools=False):
    if not list_tools and not (LINK and WORK_ID):
        raise SystemExit("完整回归需要原始录屏的 .videolens-test.json。检查安装请用 --list-tools。")
    entry = Path(__file__).resolve().with_name("server.py")
    service = StdioServerParameters(command=sys.executable, args=[str(entry)])
    if registered:
        config = json.loads(subprocess.check_output(
            [shutil.which("codex") or "codex", "mcp", "get", "douyin-lens", "--json"]))
        launch = config["transport"]
        if not config["enabled"] or launch["type"] != "stdio" or launch["args"] != [str(entry)]:
            raise RuntimeError("Codex 未启用此项目的 stdio 服务。")
        service = StdioServerParameters(command=launch["command"], args=launch["args"])
    results, images = {"launch": "codex mcp get" if registered else "local"}, {}
    async with stdio_client(service) as pipes, ClientSession(*pipes) as client:
        await client.initialize()
        results["tools"] = sorted(tool.name for tool in (await client.list_tools()).tools)
        if list_tools:
            return results, images

        async def call(tool, **args):
            start = perf_counter()
            result = await client.call_tool("video_" + tool, args)
            if result.isError:
                raise RuntimeError(result.content[0].text)
            data = json.loads(result.content[0].text)
            data["elapsed_ms"] = round(1000 * (perf_counter() - start))
            return data, result.content[1:]

        info, _ = await call("open", link=LINK)
        session = info.pop("session")
        results["open"] = info
        try:
            assert info["id"] == WORK_ID
            scan, _ = await call("scan", session=session, start=0, end=15)
            results["scan"] = scan
            assert scan["min_step"] > 0 and scan["count"] > 0
            storyboard, _ = await call("scenes", session=session, start=0, end=15)
            panels = storyboard["scenes"]
            assert panels[0]["start"] == 0 and panels[-1]["end"] == 15
            assert all(a["end"] == b["start"] for a, b in zip(panels, panels[1:]))
            assert all(p["start"] <= p["frame"] < p["end"] for p in panels)
            assert any(p["kind"] == "jump" and abs(p["start"] - 9.5) < 0.05 for p in panels)
            results["storyboard"] = storyboard
            preview, sheets = await call("inspect", link=LINK, start=0, end=15)
            assert preview["id"] == WORK_ID and not preview["closed"]
            assert preview["count"] == scan["count"] and preview["media_bytes"] == scan["media_bytes"]
            assert len(sheets) == 1 and sheets[0].type == "image"
            times = preview["times"]
            assert times == sorted(set(times)) and len(times) <= 15
            for left, right in [(8.55, 8.8), (9.15, 9.4), (9.5, 9.7), (11.8, 11.87), (13.23, 13.35)]:
                assert any(left <= t <= right for t in times), (left, right, times)
            # Don't put unredacted preview text or images in the report.
            results["inspect"] = {k: v for k, v in preview.items() if k not in ("ocr_hints", "id")}
            for name, times in [
                ("intro", [0.3, 0.74, 1.8, 4.8, 5.9, 7.15, 8.7, 9.25, 9.65]),
                ("ending", [11.83, 11.95, 13.3, 13.73333, 13.75, 14.9]),
                ("repeat", [9.25]),
            ]:
                data, frames = await call("frames", session=session, times=times)
                assert len(frames) == len(times)
                for t, item, block in zip(times, data["frames"], frames, strict=True):
                    assert block.type == "image" and item["time"] + 1e-9 >= t
                    img = b64decode(block.data)
                    if t in images:
                        assert images[t] == img and data["new_bytes"] == 0
                    images[t] = img
                results[name] = data
            # Seek from a keyframe instead of reusing the JPEG from the earlier sequential pass.
            data, frames = await call("frames", session=session, times=[9.25], crop=[0, 0, 1, 1])
            assert b64decode(frames[0].data) == images[9.25]
            results["seek"] = data
            for name, times, crop, target, hits in [
                ("keys", [9.23, 9.65], [0.35, 0.75, 0.68, 1], "Backspace", 1),
                ("prompt", [11.8, 11.83, 11.86], [0.02, 0.38, 0.96, 0.62],
                 "用Blender做一个第一人称沉浸式3D写实逃亡短片，顺便优化一下性能。", 3),
                ("reply", [13.23, 13.28, 13.3], [0.08, 0.37, 0.87, 0.78],
                 "好，我会自动清理你看不到的东西。", 2),
            ]:
                data, _ = await call("ocr", session=session, times=times, crop=crop)
                assert any("".join(line["text"].split()) == target and len(line["seen"]) >= hits
                           for line in data["lines"]), name
                results[name] = data
            motion, _ = await call("motion", session=session, start=13.65, end=13.86)
            zoom = [p["fit"] for p in motion["trace"] if 13.73 < p["start"] < 13.8]
            assert len(zoom) >= 3 and all(f and f["scale"] > 1 and f["dy_pct"] < 0 for f in zoom)
            span = motion["spans"][-1]
            assert span["start"] > motion["start"] and span["scale"] > 1.05 and span["dy_pct"] < 0
            results["motion"] = motion
            audio, blocks = await call("audio", session=session, start=6.5, end=14.5)
            with wave.open(BytesIO(b64decode(blocks[0].data))) as wav:
                assert wav.getnframes() == 8 * wav.getframerate()
                assert wav.getnchannels() == audio["channels"]
            results["audio"] = audio
        finally:
            closed, _ = await call("close", session=session)
            results["close"] = closed
            assert closed["closed"] and closed["media_bytes"] <= closed["byte_limit"] < closed["track_bytes"]
        assert closed["media_bytes"] == scan["media_bytes"], "分析阶段新增媒体请求"
    return results, images


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--registered", action="store_true", help="使用本机 Codex 已登记的启动命令")
    parser.add_argument("--list-tools", action="store_true", help="仅列出 MCP 工具，不访问视频来源")
    args = parser.parse_args()
    report, _ = asyncio.run(verify(args.registered, list_tools=args.list_tools))
    print(json.dumps(report, ensure_ascii=False, indent=2))
