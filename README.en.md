# VideoLens

[简体中文](README.md) · **English**

A better way for AI to watch videos.

Give Codex a **public video URL or a local file path** and ask which keys someone pressed or when a subtitle changed. VideoLens scans the clip locally. Fast Mode sends Codex a grid of selected frames, timestamps and on-screen text. For online videos, VideoLens requests byte ranges by default.

[Install with an agent](#install-with-an-agent) · [Download v0.3.0](https://github.com/ROTl24/video-lens/releases/download/v0.3.0/VideoLens-v0.3.0.zip) · [Manual setup](#manual-setup) · [Test report (Chinese)](docs/多平台实测.md)

## v0.3.0: Tests across eight platforms

**To preview the first 15 seconds, VideoLens read less than 3% of each sample on Bilibili and YouTube.** We tested one public video per platform. All eight produced timestamped previews without downloading the entire video.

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

“Frames” counts every frame scanned. “Read” is the percentage of the selected media track read, by bytes. Time runs from the request to the finished preview, **excluding the model’s answer**. The Bilibili and YouTube tracks had no audio. We tested PeerTube on Framatube only.

<details>
<summary>What did Fast Mode catch? Three answers checked against the frames, with token counts</summary>

| Source | Verified details | Uncached input | Output |
| --- | --- | ---: | ---: |
| Bilibili | At 1.568 s, the presenter introduces “Closer.” An apple, the Statue of Liberty and a globe illustrate “language,” “culture” and “world,” respectively. | 13,429 | 176 |
| YouTube | The blue title is visible at 0.333 s, pink clouds and trees at 9 s, and grass at 13 s. | 9,246 | 98 |
| Wikimedia Commons | At 0.647 s, a wide shot shows 00:40 on the countdown. At 14.167 s, a close-up shows the rocket’s tip and a countdown of 00:26. | 9,572 | 340 |

</details>

<details>
<summary>✅ Three direct HTTPS video URLs and one local file also produced previews</summary>

| Source | Interval | Frames | Read | Preview time |
| --- | --- | ---: | ---: | ---: |
| Blender MP4 | 0–15 s | 360 | 29.55% | 4.40 s |
| NASA MP4 | 0–3 s | 90 | 1.60% | 3.47 s |
| MDN WebM | 0–1 s | 30 | 37.50% | 1.80 s |
| Local MP4 | 0–15 s | 885 | Local file | 5.01 s |

The first 8 seconds of the NASA clip hit the default byte limit. The first 3 seconds worked. We tested only the first second of the roughly 5-second MDN clip.

</details>

**Samples that didn’t work:** TikTok returned HTTP 403. Xiaohongshu (RedNote) offered no usable video track. Vimeo required a login, and Xigua Video required cookies. [Full results (Chinese)](docs/多平台实测.md) · [Formats and limits (Chinese)](docs/MCP.md#视频来源)

## Install with an agent

Use the copy button in the top-right corner of this block. Paste the whole prompt into an agent that can run commands on your PC. The agent handles the download.

```text
Install VideoLens v0.3.0 on Windows. Download this ZIP and extract it to a permanent folder:
https://github.com/ROTl24/video-lens/releases/download/v0.3.0/VideoLens-v0.3.0.zip
Follow INSTALL.md in the ZIP. Check uv and Codex CLI, set up Fast Mode,
and register the douyin-lens MCP server. Verify that all 9 tools are listed,
including video_inspect. Tell me where you installed it and how to start it.
```

**Start Fast Mode** from the project folder:

```powershell
uv run --frozen python watch.py
```

The prompts are in Chinese. Paste a URL or file path at the first prompt, then enter your question. Press Enter on an empty question to switch videos, or on an empty video prompt to exit.

Fast Mode previews the first 15 seconds by default. Follow-up questions reuse the same frames but **not the previous conversation**. Include the relevant time, text or action in each question. To inspect another frame, zoom in, measure motion or hear the audio, use the [MCP tools](#features).

## Manual setup

On Windows, install `uv` and sign in to Codex CLI. Extract the [v0.3.0 ZIP](https://github.com/ROTl24/video-lens/releases/download/v0.3.0/VideoLens-v0.3.0.zip) to a permanent folder. Open PowerShell in the folder containing `pyproject.toml` and run:

```powershell
uv sync --frozen --python 3.13
```

You can now start Fast Mode with the command above. For a different interval, pass `--start` and `--end` in seconds. Each scan covers up to 16 seconds. Questions use your current Codex account and model.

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

## Douyin: three ways to ask about the same clip

**Codex could watch a Douyin link without an MCP server.** In all 10 runs, it opened a web page and captured frames on its own. Compared with that approach, Fast Mode saved **92.88 seconds** per answer on average and used **46.9% fewer uncached input tokens**.

This earlier **v0.2.0** benchmark used the same model for the first 15 seconds of five videos, twice per video. The first two methods used no MCP server. Scores total 80 content checks per method. Time and token counts are averages per run.

| Metric | Link only | Full file | Fast Mode |
| :--- | ---: | ---: | ---: |
| Content score | 77/80 | 80/80 | 80/80 |
| Time (s) | 108.51 | 56.50 | **15.63** |
| Uncached input tokens | 17,379 | 15,109 | **9,235** |
| Total tokens | 206,454 | 119,692 | **13,712** |

**What can change in 0.2 seconds?** We asked for the last two distinct subtitle lines in the first 15 seconds of a science video, in order. In both link-only runs, Codex reported “This isn’t science fiction” as the final line. Both the full-file and Fast Mode runs caught the next line each time.

| Original at 14.750 s | Original at 14.950 s |
| :---: | :---: |
| ![Chinese subtitle: This isn’t science fiction.](docs/c-14.750.png) | ![Chinese subtitle: It’s a verdict written by the laws of physics.](docs/c-14.950.png) |
| “This isn’t science fiction.” | “It’s a verdict written by the laws of physics.” |

<details>
<summary>Time and uncached input tokens for each of the five videos</summary>

Each cell shows **elapsed time / uncached input tokens**, averaged over two runs.

| Video and duration | Link only | Full file | Fast Mode |
| :--- | ---: | ---: | ---: |
| Pets · 18 s | 95.21 s / 16,720 | 41.43 s / 12,743 | 16.74 s / 7,927 |
| Cooking · 51 s | 164.88 s / 18,276 | 59.05 s / 13,509 | 18.94 s / 8,866 |
| News · 3 min 55 s | 92.60 s / 16,060 | 56.73 s / 10,531 | 13.25 s / 8,922 |
| Calligraphy · 5 min 26 s | 102.28 s / 17,415 | 55.26 s / 27,915 | 13.83 s / 8,737 |
| Science · 8 min 09 s | 87.56 s / 18,422 | 70.06 s / 10,848 | 15.36 s / 11,725 |

**Which ingredient went into the sauce first?** Both the full-file and Fast Mode answers got the order right: soybean paste, then white sugar. The full-file answer cited 14 seconds. Fast Mode identified a frame where the subtitle was visible at **14.864 seconds**.

Fast Mode was faster and used fewer uncached input tokens than the link-only method on all five videos. Compared with the full file, it saved **40.88 seconds** and **38.9%** of uncached input tokens on average. The science clip was the only one where Fast Mode used more uncached input tokens (+8.1%). One run had no input cache hits.

The link-only runs took place the next day. The browser may have buffered video. Each full-file run downloaded the entire video before Codex selected its own frames. Even excluding the download, that method averaged 47.59 seconds. With explicit permission, Fast Mode read about 98% of the 18-second clip. The other four used the default limit.

Timing covers the entire process from link to answer, including tool calls and retries. Scoring covered content, not timestamp accuracy. Uncached input excludes cache hits. Total tokens include all input and output.

</details>

[Method and missed details (Chinese)](docs/快速模式实测.md) · [Questions and scoring criteria](docs/multi-video.json) · Answers and usage: [Link only](docs/link-comparison.json) / [Full file and Fast Mode](docs/quick-comparison.json)

## How VideoLens compares

| Project | Best for | Video access | Frame selection |
| --- | --- | --- | --- |
| **VideoLens** | **Brief keystrokes and on-screen text** | **Remote byte ranges or local files** | **Scans every frame in the interval and lets you revisit timestamps** |
| [douyin-video-read](https://github.com/52Siriyue/douyin-video-read/blob/8e046b1912b8db35970f7f23dc185a3db4112329/SKILL.md) | Douyin chapters and subtitles | Browser playback | Every 1.5 seconds by default |
| [video-insight](https://github.com/yunzhi-chu/video-insight/blob/48f9dbb8443a4e729b1b621837ee0b16ac79a2bc/README.md) | Notes from speech and visuals | Downloads the full video first | Scenes or specified timestamps |
| [video-extract-mcp](https://github.com/yanlingLabs/video-extract-mcp/blob/32d1861aaebcee4ccdfa2a459b2990e3d30d04c0/README.md) | Batch subtitle and keyframe extraction | Segments or full files, depending on the source | Scene and text changes |
| [Douyin Video Frame OCR](https://github.com/714508354/douyin-video-frame-ocr-skill/blob/5fc0252f76cb73f0f4b6515770fa8e1b020b6d6e/README.md) | Turning text cards into documents | Local files | Every second by default |
| [douyin-mcp-server](https://github.com/yzfly/douyin-mcp-server/blob/b0bb8b1fbe4f514bf28099b1471928ebb3716ad2/README.md) | Douyin speech transcription | Downloads the full video first | Audio only |

VideoLens scans [up to 16 seconds per call](docs/MCP.md). If a server ignores range requests, VideoLens stops by default. Only if you approve reading the entire file, run `uv run --frozen python watch.py "VIDEO_URL" --allow-full` with the specific URL. For this fallback, the server must report a file size of 32 MiB or less. VideoLens keeps the file in memory.

<details>
<summary>Comparison sources and limits</summary>

- **VideoLens** reads at most 45% of the selected track or 32 MiB per session by default, whichever is smaller. This network limit does not apply to local files. VideoLens measures shifts, zoom and rotation in the image and can extract existing audio. It does not transcribe speech.
- **douyin-video-read** has a [configurable capture interval](https://github.com/52Siriyue/douyin-video-read/blob/8e046b1912b8db35970f7f23dc185a3db4112329/scripts/capture_frames.py#L180-L229). At the default interval, the capture after 9 seconds is at 10.5 seconds, skipping both keystrokes shown below.
- **video-insight** supports Douyin, Bilibili and YouTube. Even for a short interval, it [downloads the video before extracting frames](https://github.com/yunzhi-chu/video-insight/blob/48f9dbb8443a4e729b1b621837ee0b16ac79a2bc/scripts/watch.py#L186-L265) on the first run. OCR is optional.
- **video-extract-mcp** supports transcription and timestamp-based frame extraction. Some failed partial reads [trigger a full download attempt](https://github.com/yanlingLabs/video-extract-mcp/blob/32d1861aaebcee4ccdfa2a459b2990e3d30d04c0/src/resolve/ytdlp.ts#L559-L578). Douyin is not among its listed test platforms.
- **Douyin Video Frame OCR** needs a separate downloader for Douyin links. The [frame interval is configurable](https://github.com/714508354/douyin-video-frame-ocr-skill/blob/5fc0252f76cb73f0f4b6515770fa8e1b020b6d6e/video-frame-ocr/scripts/video_frame_ocr.py#L38-L56). It removes duplicate text and exports Markdown or JSON.
- **douyin-mcp-server** requires [an API key for speech recognition](https://github.com/yzfly/douyin-mcp-server/blob/b0bb8b1fbe4f514bf28099b1471928ebb3716ad2/douyin_mcp_server/server.py#L241-L286). The repository is archived.

</details>

## What does one screenshot per second miss?

> What was the last sentence typed, and how did the user delete the previous paragraph?

![At 12 seconds the end of the sentence is blurred. At 11.833 seconds it is legible. The timeline shows Select All at 9.250 seconds and Backspace at 9.650 seconds.](docs/comparison.png)

- **One screenshot per second:** The paragraph disappears between screenshots. Neither keypress is visible, and the last words are blurry by 12 seconds.
- **VideoLens:** The user pressed `Ctrl+A` at 9.250 seconds and `Backspace` at 9.650 seconds. Looking back **0.167 seconds** from the 12-second mark reveals the missing words.

**The complete sentence, checked across frames:**

> 用 Blender 做一个第一人称沉浸式 3D 写实逃亡短片，顺便优化一下性能。

In English: “Use Blender to make an immersive, realistic 3D escape short from a first-person perspective, and optimize performance while you’re at it.”

This [frame selection test (Chinese)](docs/实测记录.md) compares **15 screenshots at whole seconds** with scanning **900 frames** for changes in the first 15 seconds. In the full-file benchmark above, Codex chose its own frames without a fixed sampling interval.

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

[Manual setup](#manual-setup) · [Installation guide (Chinese)](INSTALL.md) · [MCP tools and limits (Chinese)](docs/MCP.md)
