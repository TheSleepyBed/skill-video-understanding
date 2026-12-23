# skill-video-understanding

**English** | [简体中文](README.zh-CN.md)

A skill that lets small vision models "watch" a video: it compresses a
video/GIF into a few readable keyframe contact sheets — only frames
where the picture actually changed — plus individual frames for detail.
The tool does no recognition itself; understanding is the vision
model's job.

> **Small models only read [SKILL.md](SKILL.md) (~50 lines), not this
> README.** This file is for humans: how it works, presets,
> performance, cache lifecycle. Advanced parameters live in
> [references/advanced.md](references/advanced.md).

## Usage (one command, pick a preset)

```bash
python scripts/vu.py "video.mp4" --preset auto     # auto by duration (default)
python scripts/vu.py "video.mp4" --preset preview  # fastest, fewest frames
python scripts/vu.py "video.mp4" --preset fast     # everyday short videos
python scripts/vu.py "video.mp4" --preset quality  # more/bigger frames, small text
python scripts/vu.py "video.mp4" --preset long     # full coverage for long videos
```

All splitting / extraction / stitching parameters are derived by the
script from the preset and the video metadata (duration, resolution,
fps) — zero tuning. Output is one line of JSON: `sheets` (image paths
+ time ranges), `frames_dir` (individual frames), `next`, and a
`cleanup` command. `auto` routes ≤90s to fast and >90s to long, never
auto-entering quality; choose `quality` explicitly for
subtitles/popups/small text.

## Cache lifecycle

Artifacts go to the system temp dir `video-understanding-cache/<job_id>/`.
After reading the sheets and writing its report, the model runs the
`cleanup` command from the output (`vu.py --cleanup <job_id>`) to
destroy the cache. Every run also sweeps orphan cache older than 24h.

## How it works (why it's fast)

- **Single-pass decode**: one ffmpeg `filter_complex` produces both
  grayscale analysis thumbnails and candidate-frame JPEGs, instead of
  decoding twice (analyze, then export) like the old version.
- **Keyframe mode** (preview/fast/long when keyframes are plentiful):
  ffprobe packet scan (no decode) gets keyframe timestamps, then
  `ffmpeg -skip_frame nokey` decodes only keyframes — a 15-minute
  video decodes ~87 frames, done in seconds. Falls back to full-decode
  sampling when keyframes are too sparse.
- **Quality preset**: fps-downsampled full decode (interval derived
  from duration/budget), finest change detection.
- Change detection: adjacent-candidate difference (global + 8×8 local
  block max, catches small changes like subtitles), adaptive
  threshold = median noise ×4 clamped to [0.008, 0.080]; stable frame
  after each change, periodic frames during continuous change,
  score-based thinning over budget keeping first/last.
- Contact sheets are 1560px wide, up to 16 cells each (preview: 12
  cells, 1 sheet), each cell labeled with index + timestamp;
  individual frames stay in `frames_dir` for detail checks.

## Measured performance (synthetic 854×480@24 testsrc2, 4-core / 1.5 CPU)

Old v3 default vs new presets (seconds):

| Video | Old | preview | fast | quality | long |
|---|---|---|---|---|---|
| 30s | 3.1 | 0.92 | 1.28 | 1.44 | 1.09 |
| 3min | 11.5 | 0.71 | 3.86 | 6.01 | 4.19 |
| 15min | 47.6 | 1.41 | 1.73 | 15.67 | 2.08 |

15-minute preview/fast/long are ~23–34× faster; quality needs full
decode, ~3×. Not 100×: the bottleneck is full decode itself (quality)
and fixed overhead on short videos; keyframe mode already brings long
videos to the 1–2 second range. Note the old default emitted more
frames (200 frames / 4 sheets at 15min) vs preset budgets now
(12–96 frames), so the ratio includes frame-count differences.

## Requirements

ffmpeg/ffprobe (on PATH), Python 3.10+, numpy, Pillow. No GPU assumed.

## Compatibility

`scripts/run_video.py` is a legacy entry shim (path + `--preset` only).
The old `extract_keyframes.py` and its parameter system are removed;
see [references/advanced.md](references/advanced.md).

## License

GPL-3.0, see [LICENSE](LICENSE).
