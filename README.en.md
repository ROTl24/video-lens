# VideoLens

[简体中文](README.md) · **English** · [Download v0.3.0](https://github.com/ROTl24/video-lens/releases/download/v0.3.0/VideoLens-v0.3.0.zip)

**A better way for AI to watch videos.** Give Codex a public video URL or a local file path. VideoLens reads online videos in segments and scans the clip locally for keystrokes, subtitles and scene changes.

**[Install](#install-with-an-agent)** · [Platforms](#v030-tests-across-eight-platforms) · [Benchmarks](#douyin-three-ways-to-ask-about-the-same-clip) · [Compare](#how-videolens-compares)

## With and without VideoLens

![Two Codex sessions get the same four questions. Without VideoLens, one downloads the page, switches to a browser, closes a login prompt and takes 60 screenshots, finishing in 116.1 s. With VideoLens, the other scans 900 frames, rechecks 3 and finishes in 41.5 s. Both answer all four correctly.](docs/demo.gif)

Left: without VideoLens. Right: with it. Across two Douyin clips, with six runs per setup, the average was **118.98 s** without (46/48 correct) and **31.85 s** with it (48/48 correct).

[Download the full video](docs/demo.mp4?raw=true) (Chinese, 62 s, with sound, 5.1 MB) · [How we tested (Chinese)](docs/演示视频实测.md)

## What does one screenshot per second miss?

![A blurred sentence at 12.000 s is legible at 11.833 s. Between the 9 s and 10 s screenshots, Ctrl+A appears at 9.250 s and Backspace at 9.650 s.](docs/comparison.en.png)

- **Two keystrokes.** At 9 seconds, the paragraph is still there. At 10 seconds, it’s gone. The frames in between show `Ctrl+A` followed by `Backspace`.
- **The last few words.** The transition blurs the text at 12 seconds. Just **0.167 seconds earlier**, it reads “…and optimize performance while you’re at it.”

<details>
<summary>Full sentence and frame selection method</summary>

> Use Blender to make an immersive, realistic 3D escape short from a first-person perspective, and optimize performance while you’re at it.

Original: 用 Blender 做一个第一人称沉浸式 3D 写实逃亡短片，顺便优化一下性能。

In this [15-second test (Chinese)](docs/实测记录.md), we compared **15 screenshots** taken one second apart with **900 frames** scanned locally by VideoLens. Both crops show the same text at the same scale. Only the timing changed.

</details>

## Install with an agent

Copy this block into an agent that can run commands on your Windows PC. It handles the download and setup. [Manual setup](#manual-setup)

```text
Install VideoLens v0.3.0 on Windows. Download this ZIP and extract it to a permanent folder:
https://github.com/ROTl24/video-lens/releases/download/v0.3.0/VideoLens-v0.3.0.zip
Follow INSTALL.md in the ZIP. Check uv and Codex CLI, set up Fast Mode,
and register the douyin-lens MCP server. Verify that all 9 tools are listed,
including video_inspect. Tell me where you installed it and how to start it.
```

### Start Fast Mode

Open PowerShell in the installation folder and run:

```powershell
uv run --frozen python watch.py
```

The prompts are in Chinese:

1. Paste a video URL or local path, press Enter, then ask your question. The default preview covers the first **15 seconds**.
2. Ask another question to reuse the same frames. Each question starts a new conversation, so include the time, action or text you want to check.
3. Press Enter at an empty question prompt to switch videos, or at an empty URL prompt to exit.

Fast Mode sends Codex a grid of selected frames, timestamps and recognized text. To inspect other frames, zoom in or hear the audio, use the [MCP tools](#features).

## v0.3.0: Tests across eight platforms

We tested the first 15 seconds of one public video per platform. All eight previews worked without a full download. **Bilibili and YouTube each needed less than 3% of the selected track.**

| Platform | Frames | Read | Time (s) |
| :--- | ---: | ---: | ---: |
| Douyin | 900 | 17.72% | 5.64 |
| Bilibili | 450 | **2.35%** | 3.35 |
| YouTube | 900 | **2.38%** | 11.74 |
| TED | 360 | 3.41% | 6.42 |
| Streamable | 450 | 24.13% | 5.43 |
| Wikimedia | 375 | 8.97% | 3.49 |
| Archive.org | 360 | 3.50% | 4.64 |
| PeerTube | 360 | 17.57% | 11.83 |

“Read” is the percentage of the selected track fetched, in bytes. Time runs from request to preview, **excluding the model’s answer**.

- **Audio and coverage:** The Bilibili and YouTube tracks had no audio. We tested PeerTube on Framatube only.
- **Failed samples:** TikTok returned HTTP 403. Xiaohongshu (RedNote) offered no usable video track. Vimeo required a login, and Xigua Video required cookies.

<details>
<summary>Three verified answers and token counts</summary>

Token counts show **uncached input / output**.

| Source | Verified details | Tokens |
| --- | --- | ---: |
| Bilibili | At 1.568 s, the presenter introduces “Closer.” An apple, the Statue of Liberty and a globe illustrate “language,” “culture” and “world,” respectively. | 13,429 / 176 |
| YouTube | The blue title is visible at 0.333 s, pink clouds and trees at 9 s, and grass at 13 s. | 9,246 / 98 |
| Wikimedia Commons | At 0.647 s, a wide shot shows 00:40 on the countdown. At 14.167 s, a close-up shows the rocket’s tip and a countdown of 00:26. | 9,572 / 340 |

</details>

<details>
<summary>Three direct video URLs (HTTPS) and one local file</summary>

| Source | Interval (frames) | Read | Time |
| --- | --- | ---: | ---: |
| Blender MP4 | 0–15 s (360) | 29.55% | 4.40 s |
| NASA MP4 | 0–3 s (90) | 1.60% | 3.47 s |
| MDN WebM | 0–1 s (30) | 37.50% | 1.80 s |
| Local MP4 | 0–15 s (885) | Local file | 5.01 s |

The first 8 seconds of the NASA clip hit the default byte limit. The first 3 seconds worked. We tested only the first second of the roughly 5-second MDN clip.

</details>

[Full results (Chinese)](docs/多平台实测.md) · [Formats and limits (Chinese)](docs/MCP.md#视频来源)

## Douyin: three ways to ask about the same clip

With just a link and no MCP server, Codex opened the page and captured frames in all 10 runs. Compared with that approach, Fast Mode saved **92.88 seconds** per answer on average and used **46.9% fewer uncached input tokens**.

This **v0.2.0** benchmark used one model to review the first 15 seconds of five videos, twice per video. Neither the link-only nor the full-file runs used MCP.

| Metric | Link only | Full file | Fast Mode |
| :--- | ---: | ---: | ---: |
| Content score | 77/80 | 80/80 | 80/80 |
| Time to answer (s) | 108.51 | 56.50 | **15.63** |
| Uncached input tokens | 17,379 | 15,109 | **9,235** |
| Total tokens | 206,454 | 119,692 | **13,712** |

Scores cover 80 content checks per method. Time runs from link to answer, including tool calls and retries. Times and token counts are averages per run.

### Two subtitles, 0.2 seconds apart

We asked for the last two distinct subtitles in the first 15 seconds, in order. Both link-only runs stopped at “This isn’t science fiction.” With the full file or Fast Mode, Codex caught the next line both times.

| Original at 14.750 s | Original at 14.950 s |
| :---: | :---: |
| ![Chinese subtitle: This isn’t science fiction.](docs/c-14.750.png) | ![Chinese subtitle: It’s a verdict written by the laws of physics.](docs/c-14.950.png) |
| “This isn’t science fiction.” | “It’s a verdict written by the laws of physics.” |

<details>
<summary>Time, uncached input and exceptions for each video</summary>

Each cell shows **elapsed time / uncached input tokens**, averaged over two runs.

| Video and duration | Link only | Full file | Fast Mode |
| :--- | ---: | ---: | ---: |
| Pets · 18 s | 95.21 s / 16,720 | 41.43 s / 12,743 | 16.74 s / 7,927 |
| Cooking · 51 s | 164.88 s / 18,276 | 59.05 s / 13,509 | 18.94 s / 8,866 |
| News · 3 min 55 s | 92.60 s / 16,060 | 56.73 s / 10,531 | 13.25 s / 8,922 |
| Calligraphy · 5 min 26 s | 102.28 s / 17,415 | 55.26 s / 27,915 | 13.83 s / 8,737 |
| Science · 8 min 09 s | 87.56 s / 18,422 | 70.06 s / 10,848 | 15.36 s / 11,725 |

- **Cooking tutorial:** Both the full-file and Fast Mode runs got the order right: soybean paste, then white sugar. The full-file answer cited 14 seconds. Fast Mode located the subtitle at **14.864 seconds**.
- **Compared with a link alone:** Fast Mode was faster and used fewer uncached input tokens on all five videos.
- **Compared with the full file:** Fast Mode saved **40.88 seconds** and used **38.9% fewer uncached input tokens** on average. The science clip was the only exception for uncached input (+8.1%). One run had no input cache hits.

</details>

<details>
<summary>Test conditions, scoring and raw results</summary>

- **Link only:** We ran these tests the next day. The browser may have buffered the video.
- **Full file:** Each run downloaded the entire video. Codex chose its own frames without a fixed sampling interval. Even excluding the download, this method averaged 47.59 seconds.
- **Fast Mode:** With explicit permission, VideoLens read about 98% of the 18-second clip. The other four used the default limit.
- **Scoring:** The checks covered content, not timestamp accuracy. Uncached input excludes cache hits. Total tokens include all input and output.

[Method and missed details (Chinese)](docs/快速模式实测.md) · [Questions and scoring criteria](docs/multi-video.json)

Answers and usage: [Link only](docs/link-comparison.json) · [Full file and Fast Mode](docs/quick-comparison.json)

</details>

## Features

| Feature | What you get |
| --- | --- |
| ✅ Fast preview | A timestamped frame grid and text hints in one call |
| ✅ Precise frame extraction | Frames at specific timestamps and crops of selected regions |
| ✅ Storyboards | Scene boundaries and representative frames |
| ✅ Change detection | Timestamps for brief visual changes |
| ✅ Cross-frame OCR | Chinese and English text recognition with duplicate lines merged |
| ✅ Motion tracking | Estimates of image translation, zoom and rotation |
| ✅ Original audio | Audio from a selected interval with the original channels preserved |

Each scan covers up to **16 seconds**. VideoLens requests byte ranges for online videos and stops by default if a server ignores them. [MCP tools and limits (Chinese)](docs/MCP.md)

## How VideoLens compares

| Project | Best for | How it reads the video |
| --- | --- | --- |
| **VideoLens** | Brief keystrokes and on-screen text | Scan every frame in a remote segment or local clip. Revisit any timestamp. |
| [douyin-video-read](https://github.com/52Siriyue/douyin-video-read/blob/8e046b1912b8db35970f7f23dc185a3db4112329/SKILL.md) | Douyin chapters and subtitles | Play in a browser. Capture every 1.5 s by default. |
| [video-insight](https://github.com/yunzhi-chu/video-insight/blob/48f9dbb8443a4e729b1b621837ee0b16ac79a2bc/README.md) | Notes from speech and visuals | Download the full video. Select by scene or time. |
| [video-extract-mcp](https://github.com/yanlingLabs/video-extract-mcp/blob/32d1861aaebcee4ccdfa2a459b2990e3d30d04c0/README.md) | Batch subtitle and keyframe extraction | Read segments or full files. Detect scene and text changes. |
| [Douyin Video Frame OCR](https://github.com/714508354/douyin-video-frame-ocr-skill/blob/5fc0252f76cb73f0f4b6515770fa8e1b020b6d6e/README.md) | Turning text cards into documents | Open a local file. Capture once per second by default. |
| [douyin-mcp-server](https://github.com/yzfly/douyin-mcp-server/blob/b0bb8b1fbe4f514bf28099b1471928ebb3716ad2/README.md) | Douyin speech transcription | Download the full video. Use only the audio track. |

<details>
<summary>Comparison sources and limits</summary>

- **VideoLens** reads at most 45% of the selected track or 32 MiB per session by default, whichever is smaller. This network limit does not apply to local files. VideoLens measures shifts, zoom and rotation in the image and can extract existing audio. It does not transcribe speech.

- **douyin-video-read** has a [configurable capture interval](https://github.com/52Siriyue/douyin-video-read/blob/8e046b1912b8db35970f7f23dc185a3db4112329/scripts/capture_frames.py#L180-L229). At the default interval, the capture after 9 seconds is at 10.5 seconds, skipping both keystrokes in the opening example.

- **video-insight** supports Douyin, Bilibili and YouTube. Even for a short interval, it [downloads the video before extracting frames](https://github.com/yunzhi-chu/video-insight/blob/48f9dbb8443a4e729b1b621837ee0b16ac79a2bc/scripts/watch.py#L186-L265) on the first run. OCR is optional.

- **video-extract-mcp** supports transcription and timestamp-based frame extraction. Some failed partial reads [trigger a full download attempt](https://github.com/yanlingLabs/video-extract-mcp/blob/32d1861aaebcee4ccdfa2a459b2990e3d30d04c0/src/resolve/ytdlp.ts#L559-L578). Douyin is not among its listed test platforms.

- **Douyin Video Frame OCR** needs a separate downloader for Douyin links. The [frame interval is configurable](https://github.com/714508354/douyin-video-frame-ocr-skill/blob/5fc0252f76cb73f0f4b6515770fa8e1b020b6d6e/video-frame-ocr/scripts/video_frame_ocr.py#L38-L56). It removes duplicate text and exports Markdown or JSON.

- **douyin-mcp-server** requires [an API key for speech recognition](https://github.com/yzfly/douyin-mcp-server/blob/b0bb8b1fbe4f514bf28099b1471928ebb3716ad2/douyin_mcp_server/server.py#L241-L286). The repository is archived.

</details>

## Manual setup

On Windows, install `uv` and sign in to Codex CLI. Extract the [v0.3.0 ZIP](https://github.com/ROTl24/video-lens/releases/download/v0.3.0/VideoLens-v0.3.0.zip) to a permanent folder. Open PowerShell in the folder containing `pyproject.toml` and run:

```powershell
uv sync --frozen --python 3.13
```

Run `uv run --frozen python watch.py` to start Fast Mode. Use `--start` and `--end` to select an interval in seconds. Questions use your current Codex account and model.

<details>
<summary>Register the MCP server for frame-by-frame inspection</summary>

Check for an existing registration first:

```powershell
codex mcp get douyin-lens
```

The name `douyin-lens` stays the same across platforms. If it already points to this folder and is enabled, skip the next command. If it points elsewhere, confirm before replacing it. **Only if there is no registration**, run:

```powershell
codex mcp add douyin-lens -- "$PWD\.venv\Scripts\python.exe" "$PWD\server.py"
```

Verify that Codex can list all 9 tools, including `video_inspect`, without opening a video:

```powershell
uv run --frozen python verify_live.py --registered --list-tools
```

Start a new Codex conversation. For local files, give the agent an absolute path on the machine running the server. To upgrade in place, update the files in the same folder, repeat the sync and verification steps, then open a new conversation.

</details>

<details>
<summary>If the server requires a full download</summary>

Only if you agree to read the entire video, run `uv run --frozen python watch.py "VIDEO_URL" --allow-full` with the specific URL. The server must report a file size of 32 MiB or less. VideoLens keeps the file in memory.

</details>

[Install with an agent](#install-with-an-agent) · [Installation guide (Chinese)](INSTALL.md) · [MCP tools and limits (Chinese)](docs/MCP.md)

Community: [LINUX DO](https://linux.do/) · License: [MIT](LICENSE)
