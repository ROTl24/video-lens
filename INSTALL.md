# 安装视频放大镜

适用于 Windows 和 Codex。准备好 `uv` 和 Codex CLI，在项目根目录打开 PowerShell。

## 1. 准备环境

```powershell
uv sync --frozen --python 3.13
```

**可选：下载语音模型。** 用来听懂没有字幕的视频，只需一次。模型 239 MB，来自 ModelScope，存到 `~/.cache/video-lens`，识别在本机完成。不下载也能看画面和平台字幕。

```powershell
uv run --frozen python speech.py
```

## 2. 直接提问

**默认使用 Auto。** 在解压后含 `watch.py` 的目录启动，不需要先登记 MCP。需要登录 Codex CLI，支持 app-server 动态工具与同轮图片输入（实测 0.177.4）。

```powershell
uv run --frozen python watch.py
```

粘贴单条公开作品页、分享文案、HTTPS 视频直链，或输入本地视频路径。第一问留空会概括视频。后续问题复用这组画面，不带上次问答；想换取景范围或换视频，在追问时按回车重新输入。链接留空退出。

也可以一条命令直接问。只传视频路径默认概括全片，问具体时刻会优先逐帧看附近画面。

```powershell
uv run --frozen python watch.py "D:\视频\录屏.mp4" "这个视频讲了什么？" --json
uv run --frozen python watch.py "D:\视频\录屏.mp4" "第 38 秒按了什么键？"
uv run --frozen python watch.py "D:\视频\录屏.mp4" "读出字幕" --start 8 --end 13
```

- **限定范围**：`--start`、`--end` 优先于自然语言，片段最多 16 秒。
- **查看证据**：`--json` 中，`preview.windows` 列出全片概览时自动逐帧检查的片段，`preview.times` 是合并后拼图的实际时间戳，`preview.speech` 说明语音来自字幕还是本机识别。
- **查看用量**：`--json` 同时输出补看记录、回答和累计 Token。看整次读取量用 `close.media_bytes`，B 站等单独的音频轨另计在 `close.audio_bytes`；短片段自动关闭时用 `preview.media_bytes`。
- **读取权限**：默认分段。只有用户明确授权读取指定整片时才加 `--allow-full`，仍不超过 32 MiB。本地文件不需要此参数。[查看 MCP 调用和限制](docs/MCP.md)
- **数据去向**：本地处理画面，声音只在本机识别，将拼图、时间戳、文字线索、语音文字和问题交给当前登录的 Codex，消耗模型用量。

**需要精准取帧、追踪动作或听原声。** 继续登记 MCP，让 Codex 自己选择工具。

升级时在原目录重新运行第 1 步，确认登记路径后新开 Codex 对话。服务仍叫 `douyin-lens`，原有 9 个工具名不变，v0.6.0 新增 `video_transcript`。给 Agent 本地文件时请使用 MCP 所在机器上的绝对路径。

先检查是否已经登记：

```powershell
codex mcp get douyin-lens
```

- 如果已启用且路径指向本项目，直接进入第 3 步。
- 如果同名服务指向其他目录，先向用户确认是否替换。
- 如果未找到 `douyin-lens`，运行以下命令：

```powershell
codex mcp add douyin-lens -- "$PWD\.venv\Scripts\python.exe" "$PWD\server.py"
```

登记使用绝对路径。移动项目后，在新目录重新同步环境并更新登记。

## 3. 检查工具清单

按 Codex 登记的路径启动服务，查询工具清单，不访问抖音：

```powershell
uv run --frozen python verify_live.py --registered --list-tools
```

输出应包含以下 10 个工具。已经安装旧版且路径不变，更新文件后新开 Codex 对话即可。

| 用途 | 工具 |
| --- | --- |
| 按问题查看片段、全片或补看细节 | `video_inspect` |
| 读字幕或转写语音 | `video_transcript` |
| 打开和关闭视频 | `video_open`、`video_close` |
| 逐帧扫描和分镜 | `video_scan`、`video_scenes` |
| 取帧和文字识别 | `video_frames`、`video_ocr` |
| 运动追踪和提取原声 | `video_motion`、`video_audio` |

## 其他客户端与卸载

- 其他 MCP 客户端选择 `stdio`，命令填 `.venv\Scripts\python.exe` 的绝对路径，参数填 `server.py` 的绝对路径。
- 从 Codex 取消登记：`codex mcp remove douyin-lens`。

[返回首页](README.md) · [工具与限制](docs/MCP.md)
