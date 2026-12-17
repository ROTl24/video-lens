# VideoLens 效果演示 · 规格

GOAL：看完知道两件事：没装 MCP 也能答，但慢而且会漏；装了就一次调用拿到画面。
OUTPUT：HyperFrames，1920×1080，30 fps，62 秒，无旁白，音乐加动作音效。
LOOK：沿用首页对照图。浅底 #EEF1F5，没装 #D9E0E8 配 #152638，装了 #007964 配 #68F1CE，片头条 #142333。
      中文 Noto Sans SC 400–800，命令和数字 Cascadia Mono。要读的文字不小于 28 px，分屏后的提问卡只用来认出是同一组题。
MOTION：到位 power4.out，换场 power2.inOut，离场 power2.in；计时器和进度条线性。

| 场景 | 秒 | 看到什么 | 怎么接下一场 |
| --- | --- | --- | --- |
| hook | 0–7.2 | 先给结论：平均 119 秒对 32 秒。两栏拉开，原速播放原片 9.0–10.0 秒，问「按了什么键」 | 画面缩进提问卡 |
| race | 7.2–31.2 | 同样 4 道题分成两份，只差 VideoLens 开关；回放第 1 轮日志，步骤逐条留在屏幕上，左边 116.1 秒，右边 41.5 秒 | 两个大数字并排 |
| subtitle | 31.2–46.7 | 先看三轮答案，再讲第 3 轮为什么漏：14.83 秒换字幕，没装的最后一张图在 14.72 秒 | 字幕条收成坐标轴 |
| stats | 46.7–55.5 | 12 次实测逐点画出，先看耗时，再看 Token | 绿点铺满画面 |
| end | 55.5–62.0 | 名称、仓库地址、安装方式 | |

数据来源：`../docs/demo-comparison.json`。回放固定用第 1 轮，不挑最好的一次。两边都在跑时 6 倍速，右边答完后 12 倍速，画面上会标明。
BANNED：暗色空背景、发光粒子、卡片三连、虚构界面、「没装就看不懂」这类实测不支持的说法。

## 素材

`assets/` 不入库，克隆仓库后不能直接重新渲染。

| 文件 | 来源 |
| --- | --- |
| keys.mp4、keys-first.jpg、keys-last.jpg | 录屏原片 9.0–10.0 秒，已打码 |
| subtitle.mp4、c-first.jpg、c-last.jpg、c-14.95.jpg | 科普特效原片 13.9–15.0 秒，已打码 |
| login.jpg、shots.jpg、keys.jpg | 没装、录屏第 1 轮，Codex 自己截的图，已打码 |
| c-14.72.jpg | 没装、科普特效第 3 轮的最后一张截图 |
| sheet.png | 装了、录屏第 1 轮，`video_inspect` 返回的预览图，已打码 |
| fonts/ | Noto Sans SC、Cascadia Mono，只保留画面用到的字；改文案后要重新裁剪 |
| sfx/bgm.mp3、sfx/shutter.mp3 | Mixkit 免费授权，配乐是 Lily J「House Vibez」 |
| sfx/ 其余音效 | HyperFrames 的 media-use 音效包 |

## 首页用的文件

GitHub 的 README 不显示仓库里的 MP4，所以首页放动图，完整视频给下载链接。重新渲染后在 `demo/` 里更新这两个文件：

```bash
# 完整视频，1080p
ffmpeg -y -i renders/videolens-demo.mp4 -c:v libx264 -preset veryslow -crf 23 -pix_fmt yuv420p -color_primaries bt709 -color_trc bt709 -colorspace bt709 -c:a aac -b:a 128k -movflags +faststart ../docs/demo.mp4
# 动图：0–3 秒的结论，接 10.95–30.9 秒的对比段，速度不变
ffmpeg -y -i renders/videolens-demo.mp4 -filter_complex "[0:v]select='between(t,0,3.0)+between(t,10.95,30.9)',setpts=N/30/TB,fps=12,scale=in_color_matrix=bt709:in_range=tv:w=1280:h=-1:flags=lanczos,format=rgb24,split[a][b];[a]palettegen=max_colors=160:stats_mode=full[p];[b][p]paletteuse=dither=none:diff_mode=rectangle" ../docs/demo.gif
```
