# skill-video-understanding

[English](README.md) | **简体中文**

把视频/GIF 压成几张多模态模型读得清的关键帧总览图: 只保留画面真正变了的帧,
切成可读 sheets, 保留单帧查细节。工具本身不识别内容, 理解由视觉模型完成。

> **小模型只需读 [SKILL.md](SKILL.md)(48 行), 不要读本 README。**
> 本文件给人看: 原理、档位、性能、cache 流程。高级参数见
> [references/advanced.md](references/advanced.md)。

## 用法(一条命令, 只选档位)

```bash
python scripts/vu.py "视频.mp4" --preset auto     # 自动按时长选档(默认)
python scripts/vu.py "视频.mp4" --preset preview  # 预览档: 最快最少图
python scripts/vu.py "视频.mp4" --preset fast     # 快速档: 短视频日常
python scripts/vu.py "视频.mp4" --preset quality  # 质量细节档: 帧多图大读小字
python scripts/vu.py "视频.mp4" --preset long     # 长视频档: 长片全覆盖
```

切分/抽帧/拼接参数全部由脚本按档位+视频元数据(时长/分辨率/fps)自动推导,
零调参。输出一行 JSON: `sheets`(图路径+时间范围)、`frames_dir`(单帧)、
`next`(下一步)、`cleanup`(收尾指令)。

## cache 销毁流程

产物在系统临时目录 `video-understanding-cache/<job_id>/`。模型看完图、
写完报告后执行输出里的 `cleanup` 命令(`vu.py --cleanup <job_id>`)销毁;
每次运行还会自动清超过 24 小时的孤儿 cache 兜底。

## 原理(为什么快)

- **单遍解码**: 一条 ffmpeg filter_complex 同时产出灰度分析小图和候选帧
  JPEG, 不再像旧版分析一遍+导出一遍全解码两次。
- **关键帧模式**(preview/fast/long 且关键帧够多): ffprobe packet 扫描
  (不解码)拿关键帧时间戳, `ffmpeg -skip_frame nokey` 只解关键帧——
  15 分钟视频只解 ~87 帧, 秒出。关键帧太少时自动退回全解码采样。
- **质量档**: fps 降采样全解码(间隔按时长/预算推导), 变化检测最细。
- 变化检测: 相邻候选帧差异(全局+8x8 局部块最大值, 抓字幕等小变化),
  自适应阈值=中位噪声x4 夹 [0.008,0.080]; 变化结束取稳定帧, 持续变化
  定期补帧, 超上限按差异分数抽稀保留首尾。
- 总览图 1560px 宽、每图最多 16 格(预览 12 格 1 张), 每格带序号+时间标;
  单帧保留在 frames_dir 查细节。

## 实测性能(合成 854x480@24 testsrc2, 本机 4 核受限 1.5 CPU)

旧版 v3 默认 vs 新版各档(秒):

| 视频 | 旧版 | preview | fast | quality | long |
|---|---|---|---|---|---|
| 30s | 3.1 | 0.92 | 1.28 | 1.44 | 1.09 |
| 3min | 11.5 | 0.71 | 3.86 | 6.01 | 4.19 |
| 15min | 47.6 | 1.41 | 1.73 | 15.67 | 2.08 |

15 分钟 preview/fast/long 约 23-34 倍; quality 档需全解码约 3 倍。
达不到 100 倍: 瓶颈是全解码本身(quality)与短视频固定开销; 关键帧模式
已把长视频压到 1-2 秒量级。注: 旧版默认出帧更多(15min 出 200 帧/
4 图), 新版按档位控制帧数(12-96 帧), 倍数含帧数差异。

## 依赖

ffmpeg/ffprobe(PATH)、Python 3.10+、numpy、Pillow。无 GPU 假设。

## 兼容

`scripts/run_video.py` 为旧入口转发 shim(只保留路径+--preset)。
旧版 extract_keyframes.py 与其参数体系已移除, 见 references/advanced.md。

License: 见 LICENSE。
