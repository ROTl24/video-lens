# 安装视频放大镜

适用于 Windows 和 Codex。准备好 `uv` 和 Codex CLI，在项目根目录打开 PowerShell。

## 1. 准备环境

```powershell
uv sync --frozen --python 3.13
```

## 2. 选一个入口

**只看一段，直接问画面。** 登录 Codex CLI 后，在项目目录启动快速模式，不需要先登记 MCP：

```powershell
uv run --frozen python watch.py
```

粘贴公开作品页、含一条链接的分享文案、HTTPS 视频直链，或输入本地视频路径。回车后输入问题。同一条视频可以连续问，问题处直接回车换视频，链接处回车退出。每次提问独立回答，请把要核对的时间、文字或动作写在当次问题里。

也可直接传入链接和问题，默认看前 15 秒。用 `--start` 和 `--end` 选取最多 16 秒。加 `--json` 逐行输出读取统计、回答和 Token 用量。

```powershell
uv run --frozen python watch.py "公开作品页或视频直链" "依次写出画面中的字幕和出现时间" --json
uv run --frozen python watch.py "D:\视频\录屏.mp4" "这一段按了什么键？" --start 8 --end 13
```

快速模式会将本地生成的预览图和文字线索交给 Codex，使用当前登录和模型，消耗模型用量。它不自动补帧。只有你同意指定链接可读取整片时才加 `--allow-full`：如果服务器不支持分段，它会将长度已知、不超过 32 MiB 的视频读入内存。本地文件无需此参数。

**需要精准取帧、追踪动作或听原声。** 继续登记 MCP，让 Codex 自己选择工具。

升级时在原目录重新运行第 1 步，确认登记路径后新开 Codex 对话。服务仍叫 `douyin-lens`，原有指令和 9 个工具名不变。给 Agent 本地文件时请使用 MCP 所在机器上的绝对路径。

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

输出应包含以下 9 个工具。已经安装旧版且路径不变，更新文件后新开 Codex 对话即可。

| 用途 | 工具 |
| --- | --- |
| 一次看完短片段 | `video_inspect` |
| 打开和关闭视频 | `video_open`、`video_close` |
| 逐帧扫描和分镜 | `video_scan`、`video_scenes` |
| 取帧和文字识别 | `video_frames`、`video_ocr` |
| 运动追踪和提取原声 | `video_motion`、`video_audio` |

## 其他客户端与卸载

- 其他 MCP 客户端选择 `stdio`，命令填 `.venv\Scripts\python.exe` 的绝对路径，参数填 `server.py` 的绝对路径。
- 从 Codex 取消登记：`codex mcp remove douyin-lens`。

[返回首页](README.md) · [工具与限制](docs/MCP.md)
