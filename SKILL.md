---
name: video-understanding
description: Extract keyframes from a video or GIF, read them with a vision model, and report the video's visual content. Trigger whenever a video or GIF is present (attachment, @reference, or local path), even if the user did not ask for analysis. Covers "what is this video", "describe/summarize this video", "what text is on screen". Audio transcription is out of scope.
metadata:
  version: "4.0.0"
---

# video-understanding

视频/GIF 出现时使用。只看画面和屏幕文字，不转写音频，不改源视频。
不要读 README，不要调参数——只选一个档位，跑一条命令。

## 选档位（四选一，不确定就 auto）

| 档位 | 用途 |
|---|---|
| `--preset auto` | 自动按时长选（默认，推荐） |
| `--preset preview` | 预览档：最快最少图，只看大概 |
| `--preset fast` | 快速档：短视频日常 |
| `--preset quality` | 质量细节档：帧多图大，读小字/细节（auto 不会选它） |
| `--preset long` | 长视频档：长片全覆盖 |

## 跑（一条命令）

```bash
python "<skill_dir>/scripts/vu.py" "<视频路径>" --preset auto
```

- 路径原样用附件给的，不要改写；Windows 用正斜杠加引号。
- 要读字幕/弹窗/小字必须显式 `--preset quality`；preview/fast/long 可能漏短暂文字。
- 工具超时设 ≥600 秒（长视频）；脚本内部有超时，超时会返回 JSON 错误。
- 输出一行 JSON：`sheets`（总览图路径+时间范围）、`frames_dir`（单帧）、
  `cleanup`（收尾指令）。`ok:false` 时报告 `error`+`hint` 后停止。

## 读图

1. 按 `sheets` 顺序读每一张，不要只读第一张。
2. 文字/细节不清时，读 `frames_dir` 里对应时间的单帧。
3. 全部看完、写完报告后，**必须执行输出里的 `cleanup` 命令**销毁 cache。

## 报告（用户语言）

```text
## Summary    一两句话：这是什么视频，意图是什么
## Visuals    按时间顺序：场景、主体与动作、镜头、光线色彩、氛围
## On-screen text  逐字读出所有可辨认文字；没有写 "No on-screen text"
## Message    画面和文字合起来传达了什么
```

不写时间戳/帧号/分辨率/时长等技术细节。很短的视频可只写一段。
