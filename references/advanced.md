# 高级参数(小模型不要读、不要用)

主路径只需 `--preset auto|preview|fast|quality|long`。以下覆盖参数仅供人调试,
会覆盖档位推导值: `--interval 秒`(分析采样间隔) `--threshold 0~1`(变化阈值,
0=自适应) `--max-frames N` `--width px`(单帧宽)。

## 档位推导逻辑(scripts/vu.py PRESETS)
分析间隔 = max(档位下限, 时长/分析帧预算); 单遍解码: 一条 filter_complex 同时产灰度分析小图+候选帧JPEG。
preview/fast/long 在关键帧数>=最多帧时走关键帧模式(ffprobe packet扫描+
-skip_frame nokey 只解关键帧), 否则 fps 降采样全解码; quality 恒全解码。
numpy 向量算相邻差异(全局+8x8局部块最大值), 自适应阈值=中位噪声x4
夹 [0.008,0.080]; 变化结束取稳定帧, 持续变化定期补帧, 超上限按差异
分数抽稀保留首尾。总览图 PIL 拼 1560px 宽, 每格带 #序号 时间标。

| 档位 | 间隔下限 | 分析预算 | 最多帧 | 每图格 | 最多图 | 单帧宽 |
|---|---|---|---|---|---|---|
| preview 预览 | 2s | 60 | 12 | 12 | 1 | 640 |
| fast 快速 | 0.5s | 300 | 32 | 16 | 2 | 854 |
| quality 质量细节 | 0.25s | 1200 | 96 | 16 | 6 | 1280 |
| long 长视频 | 1s | 600 | 64 | 16 | 4 | 960 |

auto: <=90s fast, >90s long(永不自动 quality, 读小字须显式选)。
关键帧模式候选数硬顶档位 budget(解码前均匀抽稀保留首尾)。

## cache
输出在系统临时目录 video-understanding-cache/<job_id>/(sheets+frames+
manifest.json)。模型看完执行输出的 cleanup 命令销毁; 每次运行自动清
超过24h的孤儿 cache 兜底。
