# 视频放大镜 · VideoLens

**简体中文** · [English](README.en.md) · [下载 v0.3.0](https://github.com/ROTl24/video-lens/releases/download/v0.3.0/VideoLens-v0.3.0.zip)

**更好的AI看视频工具**。给 Codex 一条公开视频链接或一个本地文件路径，就能查字幕、看按键、找转场。网络视频默认分段读取。

**[让 Agent 安装](#让-agent-安装)** · [平台实测](#v030-多平台实测) · [性能对比](#抖音实测三种方式差多少) · [同类项目](#同类项目对比)

## 每秒截一张，会漏掉什么？

![同一句话的两次取帧：12 秒时句尾模糊，11.833 秒时能读出「顺便优化一下性能」。时间轴显示 9.250 秒全选，9.650 秒删除。](docs/comparison.png)

- **两次按键**：第 9 秒还有一段长文，第 10 秒输入框已空。逐帧回看，能看到 `Ctrl+A` 全选，再按 `Backspace` 删除。
- **一句话的结尾**：第 12 秒已经转场。往前找 **0.167 秒**，就能读清「顺便优化一下性能」。

<details>
<summary>查看完整原文和选帧方法</summary>

> 用 Blender 做一个第一人称沉浸式 3D 写实逃亡短片，顺便优化一下性能。

同一段 15 秒录屏，[每秒截图](docs/实测记录.md)取了 **15 张**整秒画面，VideoLens 在本地扫描了 **900 帧**。图中两处句尾按相同比例放大，只改变了取帧时间。

</details>

## 让 Agent 安装

点击右上角复制，把整段发给能操作电脑的 Agent。它会自动下载并安装。[手动安装](INSTALL.md)

```text
请在 Windows 上安装视频放大镜 v0.3.0。下载安装包并解压到固定目录：
https://github.com/ROTl24/video-lens/releases/download/v0.3.0/VideoLens-v0.3.0.zip
按包内 INSTALL.md 检查 uv 和 Codex CLI，配置快速模式并注册 douyin-lens MCP。
确认能列出包括 video_inspect 在内的 9 个工具，告诉我安装位置和启动命令。
```

### 启动快速模式

在安装目录打开 PowerShell，运行：

```powershell
uv run --frozen python watch.py
```

1. 粘贴视频链接或本地路径，按回车，再输入问题。默认看前 **15 秒**。
2. 继续提问会复用同一组画面，但不会带上上次对话。每次都写清要核对的时间、动作或文字。
3. 在提问时直接回车可换视频，在输入链接时直接回车可退出。

快速模式把关键画面、时间戳和识别出的文字交给 Codex，不会自动补帧。需要回看其他帧、放大局部或听原声时，改用 [MCP 工具](docs/MCP.md)。

## v0.3.0 多平台实测

8 个平台各测一条公开视频，都能分段读取前 15 秒并生成预览。**B 站和 YouTube 两条样本的读取量都不到 3%**。

| 平台 | 帧数 | 读取占比 | 耗时 (秒) |
| :--- | ---: | ---: | ---: |
| 抖音 | 900 | 17.72% | 5.64 |
| B 站 | 450 | **2.35%** | 3.35 |
| YouTube | 900 | **2.38%** | 11.74 |
| TED | 360 | 3.41% | 6.42 |
| Streamable | 450 | 24.13% | 5.43 |
| Wikimedia | 375 | 8.97% | 3.49 |
| Archive.org | 360 | 3.50% | 4.64 |
| PeerTube | 360 | 17.57% | 11.83 |

帧数是本机扫描的画面数，读取占比按所选轨道的字节数计算。耗时从发起请求算到生成预览，**不含模型回答**。

- **音轨与站点**：B 站和 YouTube 样本只有画面，没有音轨。PeerTube 只测了 Framatube。
- **未跑通的样本**：TikTok 返回 403，小红书没有可用视频轨，Vimeo 需要登录，西瓜视频需要 Cookie。

<details>
<summary>3 次快速模式问答与 Token 用量</summary>

Token 一栏为**未缓存输入 / 输出**。

| 来源 | 对照画面核实的回答 | Token |
| --- | --- | ---: |
| B 站 | 1.568 秒介绍《Closer》，随后用苹果、自由女神像和地球仪分别表现 language、culture、world | 13,429 / 176 |
| YouTube | 0.333 秒是蓝色片名，9 秒出现粉色云朵和树木，13 秒可见草地 | 9,246 / 98 |
| Wikimedia Commons | 0.647 秒远景倒计时 00:40，14.167 秒火箭顶部特写 00:26 | 9,572 / 340 |

</details>

<details>
<summary>3 条 HTTPS 视频直链和 1 个本地文件的预览结果</summary>

| 来源 | 区间（帧数） | 读取占比 | 耗时 |
| --- | --- | ---: | ---: |
| Blender MP4 | 0–15 秒 (360) | 29.55% | 4.40 秒 |
| NASA MP4 | 0–3 秒 (90) | 1.60% | 3.47 秒 |
| MDN WebM | 0–1 秒 (30) | 37.50% | 1.80 秒 |
| 本地 MP4 | 0–15 秒 (885) | 本机读取 | 5.01 秒 |

NASA 样本首次看 8 秒触及默认字节上限，改看前 3 秒后成功。MDN 样本全长约 5 秒，只测了 1 秒。

</details>

[完整实测记录](docs/多平台实测.md) · [支持的格式与限制](docs/MCP.md#视频来源)

## 抖音实测：三种方式差多少？

只发链接，不装 MCP，Codex 在 10 次测试中都能自己打开网页、截取画面。相比之下，快速模式平均少等 **92.88 秒**，未缓存输入 Token 少 **46.9%**。

这是 **v0.2.0** 的对照测试。用同一个模型看 5 条视频的前 15 秒，每条测两轮。「只发链接」和「下载整片给 Agent」两组都没用 MCP。

| 指标 | 发链接 | 传整片 | 快速模式 |
| :--- | ---: | ---: | ---: |
| 内容得分 | 77/80 | 80/80 | 80/80 |
| 耗时 (秒) | 108.51 | 56.50 | **15.63** |
| 未缓存 | 17,379 | 15,109 | **9,235** |
| 总 Token | 206,454 | 119,692 | **13,712** |

每组共 80 个内容评分点。耗时和 Token 为单次平均值。耗时包含工具调用和重试，「未缓存」指未命中缓存的输入 Token。

### 相差 0.2 秒的两句字幕

要求按顺序写出前 15 秒的最后两句字幕。只发链接时，Codex 两次都把「这不是科幻」当成最后一句。下载整片和快速模式两轮都看到了下一句。

| 原片 14.750 秒 | 原片 14.950 秒 |
| :---: | :---: |
| ![这不是科幻](docs/c-14.750.png) | ![是物理定律写的判决书](docs/c-14.950.png) |

<details>
<summary>5 条视频逐条对比：耗时、未缓存输入和例外</summary>

每格为两轮平均的 **耗时 / 未缓存输入 Token**。

| 视频 | 只发链接 | 传整片 | 快速模式 |
| :--- | ---: | ---: | ---: |
| 萌宠 · 18 秒 | 95.21 秒 / 16,720 | 41.43 秒 / 12,743 | 16.74 秒 / 7,927 |
| 做菜 · 51 秒 | 164.88 秒 / 18,276 | 59.05 秒 / 13,509 | 18.94 秒 / 8,866 |
| 新闻 · 3 分 55 秒 | 92.60 秒 / 16,060 | 56.73 秒 / 10,531 | 13.25 秒 / 8,922 |
| 书法 · 5 分 26 秒 | 102.28 秒 / 17,415 | 55.26 秒 / 27,915 | 13.83 秒 / 8,737 |
| 科普 · 8 分 09 秒 | 87.56 秒 / 18,422 | 70.06 秒 / 10,848 | 15.36 秒 / 11,725 |

- **做菜教程**：整片组和快速模式都答对了「先黄豆酱，后白糖」。整片组标在 14 秒，快速模式定位到字幕可见的 **14.864 秒**。
- **与只发链接相比**：5 条视频用快速模式都更快，未缓存输入都更少。
- **与下载整片相比**：快速模式平均少等 **40.88 秒**，未缓存输入少 **38.9%**。只有科普片多用 **8.1%** 的未缓存输入，其中一轮没命中缓存。

</details>

<details>
<summary>测试方法、评分和原始记录</summary>

- **只发链接**：次日补测，浏览器可能缓冲视频。
- **下载整片**：每次都重新下载，再由 Codex 自己选帧，不限每秒一张。扣除下载时间，平均仍需 47.59 秒。
- **快速模式**：经授权读取了 18 秒短片的约 98%，其余 4 条使用默认上限。
- **统计口径**：内容评分不考核时间误差。未缓存输入只计未命中缓存的输入 Token，总 Token 包含全部输入和输出。

[测试方法与失分原因](docs/快速模式实测.md) · [原题和评分点](docs/multi-video.json)

逐次回答和用量：[只发链接](docs/link-comparison.json) · [下载整片与快速模式](docs/quick-comparison.json)

</details>

## 功能清单

| 功能 | 能做什么 |
| --- | --- |
| ✅ 快速预览 | 一次调用返回带时间戳的关键画面拼图和文字线索 |
| ✅ 精准取帧 | 按时间点截图，裁剪局部画面 |
| ✅ 自动分镜 | 划分画面段落，选出代表帧 |
| ✅ 变化检测 | 定位一闪而过的画面变化 |
| ✅ 跨帧识字 | 识别中英文，合并重复文字 |
| ✅ 运动追踪 | 测量平移、缩放和旋转 |
| ✅ 原声提取 | 截取指定时段，保留原始声道 |

每次最多扫描 **16 秒**。网络视频默认按需分段读取，不支持分段时会停止。只有得到明确授权，才会把不超过 32 MiB 的整片读入内存。[查看工具与限制](docs/MCP.md)。

## 同类项目对比

| 项目 | 适合场景 | 读取和选帧方式 |
| --- | --- | --- |
| **VideoLens** | 捕捉短暂按键和文字 | 网络分段或本地读取，逐帧找变化，按时间回看 |
| [douyin-video-read](https://github.com/52Siriyue/douyin-video-read/blob/8e046b1912b8db35970f7f23dc185a3db4112329/SKILL.md) | 整理抖音章节和画面字幕 | 浏览器播放，默认每 1.5 秒截一张 |
| [video-insight](https://github.com/yunzhi-chu/video-insight/blob/48f9dbb8443a4e729b1b621837ee0b16ac79a2bc/README.md) | 结合语音和画面做笔记 | 先下载整片，按场景或时间点选帧 |
| [video-extract-mcp](https://github.com/yanlingLabs/video-extract-mcp/blob/32d1861aaebcee4ccdfa2a459b2990e3d30d04c0/README.md) | 批量提取字幕和关键帧 | 按来源取片段或整片，按场景和文字变化选帧 |
| [Douyin Video Frame OCR](https://github.com/714508354/douyin-video-frame-ocr-skill/blob/5fc0252f76cb73f0f4b6515770fa8e1b020b6d6e/README.md) | 把文字卡片转成文档 | 读取本地文件，默认每秒截一张 |
| [douyin-mcp-server](https://github.com/yzfly/douyin-mcp-server/blob/b0bb8b1fbe4f514bf28099b1471928ebb3716ad2/README.md) | 把抖音口播转成文字 | 先下载整片，只处理音轨 |

<details>
<summary>查看对比依据和使用限制</summary>

- **VideoLens**：网络视频默认每次会话最多读取所选轨道的 45%，且不超过 32 MiB；本地文件不受网络额度限制。可测量画面平移、缩放和旋转，能提取已有音轨，不做语音转写。

- **douyin-video-read**：[截图间隔可调](https://github.com/52Siriyue/douyin-video-read/blob/8e046b1912b8db35970f7f23dc185a3db4112329/scripts/capture_frames.py#L180-L229)。按默认间隔推算，9 秒之后下一张是 10.5 秒，正好跳过开头对比图中的两次按键。

- **video-insight**：支持抖音、B 站和 YouTube。即使只看一段，首次取画面时也会[先下载视频，再按时间段取帧](https://github.com/yunzhi-chu/video-insight/blob/48f9dbb8443a4e729b1b621837ee0b16ac79a2bc/scripts/watch.py#L186-L265)。可开启画面文字识别。

- **video-extract-mcp**：支持语音转写和定点取帧。部分分段请求失败时会[尝试下载整片](https://github.com/yanlingLabs/video-extract-mcp/blob/32d1861aaebcee4ccdfa2a459b2990e3d30d04c0/src/resolve/ytdlp.ts#L559-L578)。项目列出的实测平台不含抖音。

- **Douyin Video Frame OCR**：处理抖音链接需另接下载工具。[抽帧间隔可调](https://github.com/714508354/douyin-video-frame-ocr-skill/blob/5fc0252f76cb73f0f4b6515770fa8e1b020b6d6e/video-frame-ocr/scripts/video_frame_ocr.py#L38-L56)，识别结果去重后可导出 Markdown 和 JSON。

- **douyin-mcp-server**：[语音识别需要 API 密钥](https://github.com/yzfly/douyin-mcp-server/blob/b0bb8b1fbe4f514bf28099b1471928ebb3716ad2/douyin_mcp_server/server.py#L241-L286)，仓库已归档。

</details>

[让 Agent 安装](#让-agent-安装) · [手动安装](INSTALL.md) · [工具与限制](docs/MCP.md)

友情链接：[LINUX DO](https://linux.do/) · 开源协议：[MIT](LICENSE)
