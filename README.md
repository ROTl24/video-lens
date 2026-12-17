# 视频放大镜 · VideoLens

**简体中文** · [English](README.en.md)

更好的AI看视频工具

把**公开视频链接或本地文件路径**发给 AI，问它哪一秒换了字幕、按了什么键。快速模式只把关键画面、时间和识字线索交给 Codex，网络视频默认分段读取。

[让 Agent 安装](#让-agent-安装) · [下载 v0.3.0](https://github.com/ROTl24/video-lens/releases/download/v0.3.0/VideoLens-v0.3.0.zip) · [手动安装](INSTALL.md) · [实测报告](docs/多平台实测.md)

## v0.3.0 多平台实测

**看前 15 秒，B 站和 YouTube 样本的读取量都不到 3%。** 以下 8 个平台各测一条公开视频，全部生成了带时间戳的画面拼图，没有下载整片。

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

读取占比按所选轨道的字节数计算。耗时从发起请求算到生成预览，**不含模型回答**。B 站和 YouTube 样本只取到了视频轨，没有音轨。PeerTube 仅测试了 Framatube 站点。

<details>
<summary>快速模式答出了什么？查看 3 次问答和 Token 用量</summary>

| 来源 | 对照画面核实的回答 | 未缓存输入 | 输出 |
| --- | --- | ---: | ---: |
| B 站 | 1.568 秒介绍《Closer》，随后用苹果、自由女神像和地球仪分别表现 language、culture、world | 13,429 | 176 |
| YouTube | 0.333 秒是蓝色片名，9 秒出现粉色云朵和树木，13 秒可见草地 | 9,246 | 98 |
| Wikimedia Commons | 0.647 秒远景倒计时 00:40，14.167 秒火箭顶部特写 00:26 | 9,572 | 340 |

</details>

<details>
<summary>✅ 3 条 HTTPS 视频直链和 1 个本地文件也通过了预览测试</summary>

| 来源 | 检查区间 | 扫描帧数 | 读取比例 | 预览耗时 |
| --- | --- | ---: | ---: | ---: |
| Blender MP4 | 0–15 秒 | 360 | 29.55% | 4.40 秒 |
| NASA MP4 | 0–3 秒 | 90 | 1.60% | 3.47 秒 |
| MDN WebM | 0–1 秒 | 30 | 37.50% | 1.80 秒 |
| 本地 MP4 | 0–15 秒 | 885 | 本机读取 | 5.01 秒 |

NASA 样本首次看 8 秒触及默认字节上限，改看前 3 秒后成功。MDN 样本全长约 5 秒，只测了 1 秒。

</details>

**未跑通的样本**：TikTok 返回 403，小红书没有可用视频轨，Vimeo 和西瓜视频要求登录或提供 Cookie。[完整实测记录](docs/多平台实测.md) · [支持的格式与限制](docs/MCP.md#视频来源)

## 让 Agent 安装

点击代码块右上角复制，把整段发给能操作你电脑的 Agent。无需手动下载。

```text
请在 Windows 上安装视频放大镜 v0.3.0。下载安装包并解压到固定目录：
https://github.com/ROTl24/video-lens/releases/download/v0.3.0/VideoLens-v0.3.0.zip
按包内 INSTALL.md 检查 uv 和 Codex CLI，配置快速模式并注册 douyin-lens MCP。
确认能列出包括 video_inspect 在内的 9 个工具，告诉我安装位置和启动命令。
```

**启动快速模式**：在项目目录运行，粘贴链接或文件路径后提问。同一段视频可以连续问。

```powershell
uv run --frozen python watch.py
```

默认看前 15 秒。快速模式不会自行补帧。要放大局部、测运动或听原声，用[常规 MCP](docs/MCP.md)。

## 抖音实测：三种方式差多少？

**不用 MCP，只发抖音链接，Codex 也能看。** 10 次实测，它都自己打开网页、截取画面。换成 VideoLens 快速模式，平均少等 **92.88 秒**，未缓存输入 Token 少 **46.9%**。

v0.2.0 对照：同一模型看 5 条视频的前 15 秒，每条测两轮。前两组不用 MCP。每组共 80 个评分点，耗时和 Token 均为单次平均值。

| 实测 | 发链接 | 传整片 | 快速模式 |
| :--- | ---: | ---: | ---: |
| 内容得分 | 77/80 | 80/80 | 80/80 |
| 耗时 (秒) | 108.51 | 56.50 | **15.63** |
| 未缓存 | 17,379 | 15,109 | **9,235** |
| 总 Token | 206,454 | 119,692 | **13,712** |

**差 0.2 秒，会漏掉什么？** 科普片有一问：「只看前 15 秒，最后先后出现的两条不同字幕原文是什么？按顺序写出。」只发链接时，Codex 两次都把「这不是科幻」当成最后一句。传整片和快速模式两轮都读到了下一句：

| 原片 14.750 秒 | 原片 14.950 秒 |
| :---: | :---: |
| ![这不是科幻](docs/c-14.750.png) | ![是物理定律写的判决书](docs/c-14.950.png) |

<details>
<summary>展开看 5 条视频的耗时和未缓存输入 Token</summary>

每格为两轮平均的 **耗时 / 未缓存输入 Token**。

| 视频 | 只发链接 | 传整片 | 快速模式 |
| :--- | ---: | ---: | ---: |
| 萌宠 · 18 秒 | 95.21 秒 / 16,720 | 41.43 秒 / 12,743 | 16.74 秒 / 7,927 |
| 做菜 · 51 秒 | 164.88 秒 / 18,276 | 59.05 秒 / 13,509 | 18.94 秒 / 8,866 |
| 新闻 · 3 分 55 秒 | 92.60 秒 / 16,060 | 56.73 秒 / 10,531 | 13.25 秒 / 8,922 |
| 书法 · 5 分 26 秒 | 102.28 秒 / 17,415 | 55.26 秒 / 27,915 | 13.83 秒 / 8,737 |
| 科普 · 8 分 09 秒 | 87.56 秒 / 18,422 | 70.06 秒 / 10,848 | 15.36 秒 / 11,725 |

**做菜教程里，调碗汁先放什么？** 整片组和快速模式都答出「先黄豆酱，后白糖」。整片组标在 14 秒，快速模式定位到字幕可见的 **14.864 秒**。

和只发链接比，快速模式在这 5 条上都更快、未缓存输入都更少。和传整片比，平均少等 **40.88 秒**，未缓存输入少 **38.9%**。唯一多用未缓存输入的是科普片（+8.1%），其中一轮没命中缓存。

只发链接组在次日补测，浏览器可能缓冲视频。整片组每次重新下载，再由 Codex 自行选帧；去掉下载时间，平均仍需 47.59 秒。快速模式经授权读取了 18 秒短片的约 98%，其余 4 条使用默认上限。

从链接到答案计时，包含工具调用和重试。内容评分不考核时间误差。「未缓存」只计未命中缓存的输入 Token；总 Token 包含全部输入和输出。

</details>

[测试方法与失分原因](docs/快速模式实测.md) · [原题和评分点](docs/multi-video.json) · 逐次回答和用量：[只发链接](docs/link-comparison.json) / [传整片与快速模式](docs/quick-comparison.json)

## 同类项目对比

| 项目 | 最适合做什么 | 怎么读取视频 | 怎么选画面 |
| --- | --- | --- | --- |
| **VideoLens** | **看清闪过的按键和文字** | **网络分段读取或直接读本地文件** | **逐帧找变化，按时间回看** |
| [douyin-video-read](https://github.com/52Siriyue/douyin-video-read/blob/8e046b1912b8db35970f7f23dc185a3db4112329/SKILL.md) | 整理抖音章节和画面字幕 | 浏览器加载抖音视频 | 默认每 1.5 秒截一张 |
| [video-insight](https://github.com/yunzhi-chu/video-insight/blob/48f9dbb8443a4e729b1b621837ee0b16ac79a2bc/README.md) | 结合语音和画面做笔记 | 先下载整片 | 按场景选帧或指定时间 |
| [video-extract-mcp](https://github.com/yanlingLabs/video-extract-mcp/blob/32d1861aaebcee4ccdfa2a459b2990e3d30d04c0/README.md) | 批量提取字幕和关键帧 | 按来源下载片段或整片 | 按场景和文字变化选帧 |
| [Douyin Video Frame OCR](https://github.com/714508354/douyin-video-frame-ocr-skill/blob/5fc0252f76cb73f0f4b6515770fa8e1b020b6d6e/README.md) | 把文字卡片转成文档 | 读取本地视频 | 默认每秒截一张 |
| [douyin-mcp-server](https://github.com/yzfly/douyin-mcp-server/blob/b0bb8b1fbe4f514bf28099b1471928ebb3716ad2/README.md) | 把抖音口播转成文字 | 先下载整片 | 只处理音轨 |

VideoLens [单次最多扫描 16 秒](docs/MCP.md)。网络视频不支持分段时默认停止，只有得到明确授权后，才可把不超过 32 MiB 的整片读入内存。

<details>
<summary>查看对比依据和使用限制</summary>

- **VideoLens**：网络视频默认每次会话最多读取所选轨道的 45%，且不超过 32 MiB；本地文件不受网络额度限制。可测量画面平移、缩放和旋转，能提取已有音轨，不做语音转写。
- **douyin-video-read**：[截图间隔可调](https://github.com/52Siriyue/douyin-video-read/blob/8e046b1912b8db35970f7f23dc185a3db4112329/scripts/capture_frames.py#L180-L229)。按默认间隔推算，9 秒之后下一张是 10.5 秒，正好跳过下图两个按键出现的时刻。
- **video-insight**：支持抖音、B 站和 YouTube。即使只看一段，首次取画面时也会[先下载视频，再按时间段取帧](https://github.com/yunzhi-chu/video-insight/blob/48f9dbb8443a4e729b1b621837ee0b16ac79a2bc/scripts/watch.py#L186-L265)。可开启画面文字识别。
- **video-extract-mcp**：支持语音转写和定点取帧。部分分段请求失败时会[尝试下载整片](https://github.com/yanlingLabs/video-extract-mcp/blob/32d1861aaebcee4ccdfa2a459b2990e3d30d04c0/src/resolve/ytdlp.ts#L559-L578)。项目列出的实测平台不含抖音。
- **Douyin Video Frame OCR**：处理抖音链接需另接下载工具。[抽帧间隔可调](https://github.com/714508354/douyin-video-frame-ocr-skill/blob/5fc0252f76cb73f0f4b6515770fa8e1b020b6d6e/video-frame-ocr/scripts/video_frame_ocr.py#L38-L56)，识别结果去重后可导出 Markdown 和 JSON。
- **douyin-mcp-server**：[语音识别需要 API 密钥](https://github.com/yzfly/douyin-mcp-server/blob/b0bb8b1fbe4f514bf28099b1471928ebb3716ad2/douyin_mcp_server/server.py#L241-L286)，仓库已归档。

</details>

## 选帧对比：每秒截一张，会漏掉什么？

> 最后输入的那句话是什么？之前那段长文是怎么删的？

![同一句话的两次取帧：12 秒时句尾模糊，11.833 秒时能读出「顺便优化一下性能」。时间轴显示 9.250 秒全选，9.650 秒删除。](docs/comparison.png)

- **固定每秒截一张**：只看到长文消失，没截到按键。新句子到第 12 秒已经模糊。
- **用 VideoLens 逐帧定位**：看清了 `Ctrl+A` 全选、`Backspace` 删除。往前找 **0.167 秒**，句尾也能读清。

**跨帧核对出的完整原文：**

> 用 Blender 做一个第一人称沉浸式 3D 写实逃亡短片，顺便优化一下性能。

这张图[对比的是两种选帧方式](docs/实测记录.md)：前 15 秒取 **15 张整秒截图**，或扫描 **900 帧**的变化。上面的文件组由 Codex 自己选帧，不限每秒一张。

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

[手动安装](INSTALL.md) · [工具与限制](docs/MCP.md)
