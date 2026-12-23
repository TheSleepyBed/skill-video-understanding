#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""video-understanding v4 — 小模型一键档位版。

只需选档位:  python vu.py <video> --preset auto|preview|fast|quality|long
切分/抽帧/拼接参数全部由本脚本按档位+视频元数据自动推导。
看完图后执行输出里的 cleanup 命令销毁 cache。

高级覆盖参数见 --help(小模型不要用)。
依赖: ffmpeg/ffprobe, numpy, Pillow。
"""
from __future__ import annotations
import argparse, hashlib, importlib.util, json, math, os, re, shlex, shutil, subprocess, sys, tempfile, time
from urllib.parse import unquote, urlparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

# ---------------------------------------------------------------- 档位表
# interval: 分析采样间隔下限(秒); budget: 分析帧预算(间隔=max(interval, 时长/budget))
# max_frames: 最多关键帧; per_sheet: 每张总览图格数; max_sheets: 总览图张数上限
# width: 单帧宽; analyze_w: 分析缩略宽; quality: JPEG 质量
PRESETS = {
    # 预览档: 最少图, 只看大概
    "preview": dict(mode="keyframe", interval=2.0,  budget=60,  max_frames=12, per_sheet=12,
                    max_sheets=1, width=640,  analyze_w=96,  quality=82),
    # 快速档: 日常默认量级
    "fast":    dict(mode="keyframe", interval=0.5,  budget=300, max_frames=32, per_sheet=16,
                    max_sheets=2, width=854,  analyze_w=128, quality=85),
    # 质量细节档: 帧多、图大, 读小字
    "quality": dict(mode="full", interval=0.25, budget=1200, max_frames=96, per_sheet=16,
                    max_sheets=6, width=1280, analyze_w=160, quality=90),
    # 长视频档: 采样稀、覆盖全片
    "long":    dict(mode="keyframe", interval=1.0,  budget=600, max_frames=64, per_sheet=16,
                    max_sheets=4, width=960,  analyze_w=128, quality=85),
}
CACHE_TTL_H = 24
_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def _which(name):
    p = shutil.which(name)
    if p:
        return p
    for c in (rf"C:\ffmpeg\bin\{name}.exe", f"/usr/local/bin/{name}",
              "/opt/homebrew/bin/" + name):
        if Path(c).exists():
            return c
    raise RuntimeError(f"找不到 {name}, 请安装 ffmpeg 并加入 PATH")


def _find(name):
    try:
        return _which(name)
    except RuntimeError:
        return None


def preflight():
    """启动依赖检查: 缺什么明确列什么, 小模型不用猜。"""
    missing = [n for n in ("ffmpeg", "ffprobe") if not _find(n)]
    for mod, label in (("numpy", "numpy"), ("PIL", "Pillow")):
        if importlib.util.find_spec(mod) is None:
            missing.append(label)
    return missing


class ProcTimeout(RuntimeError):
    pass


def run_cmd(cmd, timeout, **kw):
    try:
        return subprocess.run(cmd, timeout=timeout, creationflags=_NO_WINDOW, **kw)
    except subprocess.TimeoutExpired:
        raise ProcTimeout(f"{Path(cmd[0]).name} 超时({timeout:.0f}s), 已终止")


def resolve_video(raw: str):
    """文件不存在时自动纠正常见路径错误。返回 (Path|None, corrected_bool, hint)。"""
    tried = []
    def cand(x):
        x = (x or "").strip()
        if x and x not in tried:
            tried.append(x)
    cand(raw)
    t = (raw or "").strip().strip('"').strip("'").strip()
    cand(t)
    if t.lower().startswith("file://"):
        cand(unquote(urlparse(t).path))
    cand(os.path.expandvars(os.path.expanduser(t)))
    cand(t.replace("\\", "/"))
    m = re.match(r"^([A-Za-z]):[\\/](.*)$", t)          # Windows 盘符
    if m and os.name != "nt":
        cand(f"/mnt/{m.group(1).lower()}/{m.group(2).replace(chr(92), '/')}")  # WSL
    m2 = re.match(r"^/([A-Za-z])/(.*)$", t)              # /c/... 形式
    if m2 and os.name == "nt":
        cand(f"{m2.group(1).upper()}:/{m2.group(2)}")
    for c in list(tried):
        cand(str(Path(c).expanduser().resolve()))        # 相对->绝对
    for c in tried:
        if Path(c).is_file():
            return Path(c), c != raw, ""
    hint = "文件不存在(已自动尝试去引号/空格、斜杠互换、相对转绝对"
    hint += ", Windows 盘符路径在当前系统无法直接用)" if re.match(r"^[A-Za-z]:", t) and os.name != "nt" else ")"
    return None, False, hint + "; 原样使用附件给出的路径, 不要改写文件名"


def cache_root() -> Path:
    return Path(tempfile.gettempdir()) / "video-understanding-cache"


def sweep_expired():
    """孤儿 cache 兜底: 删超过 TTL 的 job 目录。"""
    root = cache_root()
    if not root.exists():
        return
    cutoff = time.time() - CACHE_TTL_H * 3600
    for d in root.iterdir():
        try:
            if d.is_dir() and d.stat().st_mtime < cutoff:
                shutil.rmtree(d, ignore_errors=True)
        except OSError:
            pass


def do_cleanup(job_id: str) -> int:
    if not re.fullmatch(r"[A-Za-z0-9_-]{4,64}", job_id or ""):
        print(json.dumps({"ok": False, "error": "bad job_id"})); return 2
    d = cache_root() / job_id
    existed = d.exists()
    shutil.rmtree(d, ignore_errors=True)
    print(json.dumps({"ok": True, "cleaned": job_id, "existed": existed}))
    return 0


# ---------------------------------------------------------------- 元数据
def probe(path: Path) -> dict:
    cmd = [_which("ffprobe"), "-v", "error", "-select_streams", "v:0",
           "-show_entries", "stream=width,height,avg_frame_rate,r_frame_rate,duration,codec_name",
           "-show_entries", "stream_side_data=rotation",
           "-show_entries", "format=duration", "-of", "json", str(path)]
    r = run_cmd(cmd, timeout=30, capture_output=True)
    if r.returncode != 0:
        raise RuntimeError("ffprobe 失败: " + r.stderr.decode("utf-8", "replace")[:300])
    data = json.loads(r.stdout or b"{}")
    st = (data.get("streams") or [{}])[0]
    if not st:
        raise RuntimeError("文件里没有视频流")
    w, h = int(st.get("width") or 0), int(st.get("height") or 0)
    for sd in st.get("side_data_list") or []:
        if abs(int(float(sd.get("rotation") or 0))) % 180 == 90:
            w, h = h, w
    def rate(v):
        try:
            n, d = str(v).split("/"); return float(n) / float(d) if float(d) else 0.0
        except Exception:
            return 0.0
    fps = rate(st.get("avg_frame_rate")) or rate(st.get("r_frame_rate"))
    dur = float(st.get("duration") or (data.get("format") or {}).get("duration") or 0)
    return dict(width=w, height=h, fps=fps, duration=dur, codec=st.get("codec_name"))


def pick_preset(name: str, duration: float) -> str:
    if name != "auto":
        return name
    # auto 永不进全解码 quality(耗时不单调); quality 只由显式选档触发
    return "long" if duration > 90 else "fast"


# ---------------------------------------------------------------- 单遍解码

def keyframe_times(path: Path, duration: float = 0):
    """ffprobe packet 扫描(不解码)拿关键帧时间戳, 毫秒级。"""
    cmd = [_which("ffprobe"), "-v", "error", "-select_streams", "v:0",
           "-show_entries", "packet=pts_time,flags", "-of", "csv=p=0", str(path)]
    r = run_cmd(cmd, timeout=min(300, max(30, duration * 0.2)), capture_output=True, text=True)
    times = []
    for line in r.stdout.splitlines():
        parts = line.split(",")
        if len(parts) >= 2 and "K" in parts[1]:
            try: times.append(float(parts[0]))
            except ValueError: pass
    return sorted(times)


def thin_keyframes(kf, budget):
    """解码前均匀抽稀关键帧(保留首尾), 候选数硬顶 budget。
    返回 (抽稀后时间列表, select 表达式或 None)。"""
    if len(kf) <= budget:
        return kf, None
    stride = math.ceil((len(kf) - 1) / max(1, budget - 1))
    idx = list(range(0, len(kf), stride))
    if idx[-1] != len(kf) - 1:
        idx.append(len(kf) - 1)
    assert len(idx) <= budget
    expr = f"not(mod(n\\,{stride}))+eq(n\\,{len(kf) - 1})"
    return [kf[i] for i in idx], expr



def combined_pass(video: Path, info: dict, cfg: dict, interval: float,
                  kf_times, dump_dir: Path, kf_select=None):
    """单遍解码同时产出: 灰度分析小图(管道) + 候选帧 JPEG(落盘)。
    kf_times 非空: -skip_frame nokey 只解关键帧(长视频秒出);
    否则 fps 降采样全解码。返回 (scores, times, [候选jpg路径])。"""
    import numpy as np
    aw = min(cfg["analyze_w"], info["width"] or cfg["analyze_w"]); aw -= aw % 2
    ah = max(2, int(round((info["height"] or aw) * aw / (info["width"] or aw)))); ah -= ah % 2
    w = min(cfg["width"], info["width"] or cfg["width"])
    q = max(2, round((100 - cfg["quality"]) / 10))
    dump_dir.mkdir(parents=True, exist_ok=True)
    if kf_times and kf_select:
        pre = f"select='{kf_select}',"
    elif not kf_times:
        pre = f"fps=1/{interval:.4f},"
    else:
        pre = ""
    fc = (f"[0:v]{pre}split=2[a][b];"
          f"[a]scale={aw}:{ah}:flags=fast_bilinear,format=gray[x];"
          f"[b]scale={w}:-2:flags=fast_bilinear[y]")
    cmd = [_which("ffmpeg"), "-v", "error", "-nostdin", "-threads", "0"]
    if kf_times:
        cmd += ["-skip_frame", "nokey"]
    cmd += ["-i", str(video), "-filter_complex", fc,
            "-map", "[x]", "-fps_mode", "passthrough", "-f", "rawvideo", "-",
            "-map", "[y]", "-fps_mode", "passthrough", "-q:v", str(q),
            "-f", "image2", str(dump_dir / "c%05d.jpg")]
    dur = info["duration"] or 60
    timeout = min(1800, max(60, dur * 0.5)) if kf_times else min(3600, max(120, dur * 2))
    r = run_cmd(cmd, timeout=timeout, capture_output=True)
    if r.returncode != 0:
        raise RuntimeError("ffmpeg 处理失败: " + r.stderr.decode("utf-8", "replace")[:300])
    jpgs = sorted(dump_dir.glob("c*.jpg"))
    n_gray = len(r.stdout) // (aw * ah)
    n = min(n_gray, len(jpgs))
    if n == 0:
        raise RuntimeError("没解出任何帧")
    jpgs = jpgs[:n]
    if kf_times:
        times = list(kf_times[:n])
        if len(times) < n:  # 计数对不齐时按时长均匀兜底
            times += [info["duration"] * i / n for i in range(len(times), n)]
    else:
        times = [i * interval for i in range(n)]
    frames = np.frombuffer(r.stdout[: n * aw * ah], dtype=np.uint8).reshape(n, ah, aw)
    if n == 1:
        return np.zeros(0, dtype=np.float32), times, jpgs
    d = np.abs(frames[1:].astype(np.int16) - frames[:-1].astype(np.int16))
    global_mae = d.mean(axis=(1, 2)) / 255.0
    bh, bw = ah // 8, aw // 8
    if bh >= 2 and bw >= 2:
        blocks = d[:, : bh * 8, : bw * 8].reshape(n - 1, 8, bh, 8, bw).mean(axis=(2, 4))
        scores = np.maximum(global_mae, blocks.max(axis=(1, 2)) / 255.0).astype(np.float32)
    else:
        scores = global_mae.astype(np.float32)
    return scores, times, jpgs


def select(scores, times, cfg, duration, threshold=0.0):
    """变化结束后取稳定帧; 持续变化时定期补帧; 超上限按重要性抽稀。"""
    import numpy as np
    n = len(times)
    if n <= 2:
        return list(range(n))
    if threshold > 0:
        thr = threshold
    else:
        noise = float(np.median(scores)) if len(scores) else 0.0
        thr = min(max(noise * 4.0, 0.008), 0.080)
    dts = [times[i + 1] - times[i] for i in range(n - 1) if times[i + 1] > times[i]]
    dt = sorted(dts)[len(dts) // 2] if dts else 1.0
    min_gap = max(1, round(0.3 / max(dt, 1e-6)))
    motion_gap = max(2, round(1.5 / max(dt, 1e-6)))
    sel, in_change, change_start = [0], False, 0
    for i, s in enumerate(scores, start=1):
        if s > thr:
            if not in_change:
                in_change, change_start = True, i
            if i - change_start >= motion_gap and i - sel[-1] >= min_gap:
                sel.append(i); change_start = i
        elif in_change:
            if i - sel[-1] >= min_gap:
                sel.append(i)
            in_change = False
    if sel[-1] != n - 1 and (in_change or True):
        if n - 1 - sel[-1] >= 1:
            sel.append(n - 1)
    cap = min(cfg["max_frames"], cfg["per_sheet"] * cfg["max_sheets"])
    if len(sel) > cap:
        # 时间桶+重要性: 全片分 cap-2 个时间桶, 每桶取变化最大者, 保覆盖不扎堆
        inner, span = sel[1:-1], max(times[-1] - times[0], 1e-6)
        buckets = {}
        for i in inner:
            b = min(cap - 3, int((times[i] - times[0]) / span * (cap - 2))) if cap > 2 else 0
            if b not in buckets or scores[i - 1] > scores[buckets[b] - 1]:
                buckets[b] = i
        picked = sorted(buckets.values())
        if len(picked) < cap - 2:  # 空桶多时按分数补齐
            rest = sorted((i for i in inner if i not in picked),
                          key=lambda i: -float(scores[i - 1]))
            picked = sorted(picked + rest[: cap - 2 - len(picked)])
        sel = [sel[0]] + picked + [sel[-1]]
    return sel




# ---------------------------------------------------------------- 总览图
def build_sheets(frames, out_dir: Path, cfg):
    """frames: [(t, Path)] -> sheets: [(Path, t0, t1)]。PIL 批量拼, 每格带时间标。"""
    from PIL import Image, ImageDraw
    per = cfg["per_sheet"]
    sheets = []
    for si in range(0, len(frames), per):
        chunk = frames[si: si + per]
        imgs = [Image.open(f).convert("RGB") for _, f in chunk]
        cols = 3 if len(chunk) > 4 else (2 if len(chunk) > 1 else 1)
        if len(chunk) > 12:
            cols = 4
        label_h = 22
        # 竖屏高度约束: sheet 太高会被视觉模型整体缩放糊掉, 增列压高
        while cols < 6:
            cw = 1560 // cols
            ch = int(cw * imgs[0].height / imgs[0].width)
            if math.ceil(len(chunk) / cols) * (ch + label_h) <= 2600 or 1560 // (cols + 1) < 280:
                break
            cols += 1
        cell_w = 1560 // cols
        cell_h = int(cell_w * imgs[0].height / imgs[0].width)
        rows = math.ceil(len(chunk) / cols)
        sheet = Image.new("RGB", (cols * cell_w, rows * (cell_h + label_h)), (24, 24, 24))
        dr = ImageDraw.Draw(sheet)
        for k, ((t, _), im) in enumerate(zip(chunk, imgs)):
            x, y = (k % cols) * cell_w, (k // cols) * (cell_h + label_h)
            sheet.paste(im.resize((cell_w, cell_h), Image.LANCZOS), (x, y))
            dr.text((x + 6, y + cell_h + 4), f"#{si+k+1} {int(t//60)}:{t%60:05.2f}",
                    fill=(255, 255, 120))
            im.close()
        dest = out_dir / f"sheet_{len(sheets)+1:02d}.jpg"
        sheet.save(dest, quality=max(88, cfg.get("quality", 88)))
        sheets.append((dest, chunk[0][0], chunk[-1][0]))
    return sheets


# ---------------------------------------------------------------- 主流程
def run(raw_path: str, preset_name: str, overrides: dict) -> dict:
    sweep_expired()
    missing = preflight()
    if missing:
        return {"ok": False, "error_type": "missing_dependencies",
                "missing_dependencies": missing,
                "hint": "先装缺失依赖(ffmpeg 入 PATH; pip install numpy Pillow)再重试"}
    video, corrected, hint = resolve_video(raw_path)
    if video is None:
        return {"ok": False, "error_type": "file_not_found",
                "error": f"文件不存在: {raw_path}", "hint": hint}
    info = probe(video)
    preset = pick_preset(preset_name, info["duration"])
    cfg = dict(PRESETS[preset])
    cfg.update({k: v for k, v in overrides.items() if v})
    interval = overrides.get("interval") or max(
        cfg["interval"], info["duration"] / cfg["budget"] if info["duration"] else cfg["interval"])
    if info["fps"]:
        interval = max(interval, 1.0 / info["fps"])

    job_id = hashlib.sha1(f"{video.resolve()}|{time.time()}".encode()).hexdigest()[:12]
    job = cache_root() / job_id
    (job / "frames").mkdir(parents=True, exist_ok=True)
    kf, kf_select = [], None
    if cfg.get("mode") == "keyframe" and video.suffix.lower() != ".gif" \
            and not overrides.get("interval"):
        kf = keyframe_times(video, info["duration"])
        if len(kf) < cfg["max_frames"]:
            kf = []  # 关键帧太少: 退回全解码采样, 保证覆盖
        else:
            kf, kf_select = thin_keyframes(kf, cfg["budget"])  # 候选硬顶
    scores, times, cand_jpgs = combined_pass(
        video, info, cfg, interval, kf, job / "cand", kf_select)
    sel = select(scores, times, cfg, info["duration"],
                 threshold=overrides.get("threshold") or 0.0)
    frames = []
    for k, i in enumerate(sel):
        dest = job / "frames" / f"f{k+1:03d}_{times[i]:.1f}s.jpg"
        shutil.move(str(cand_jpgs[i]), str(dest))
        frames.append((times[i], dest))
    shutil.rmtree(job / "cand", ignore_errors=True)
    sheets = build_sheets(frames, job, cfg)

    argv = [sys.executable, str(Path(__file__).resolve()), "--cleanup", job_id]
    cleanup_cmd = (subprocess.list2cmdline(argv) if os.name == "nt"
                   else shlex.join(argv))
    manifest = {
        "ok": True, "preset": preset,
        "sheets": [{"path": str(p), "t": f"{a:.1f}-{b:.1f}s"} for p, a, b in sheets],
        "frames_dir": str(job / "frames"), "frame_count": len(frames),
        "next": "按 sheets 顺序读图; 细节不清读 frames_dir 单帧; 看完执行 cleanup",
        "cleanup": cleanup_cmd,
    }
    if corrected:
        manifest["corrected_path"] = str(video)
    (job / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    return manifest


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="视频->关键帧总览图(小模型只需 --preset 选档)",
        epilog="高级覆盖(小模型勿用): --interval --threshold --max-frames --width")
    ap.add_argument("video", nargs="?", help="视频/GIF 路径")
    ap.add_argument("--preset", default="auto",
                    choices=["auto", "preview", "fast", "quality", "long"],
                    help="档位: auto自动/preview预览/fast快速/quality质量细节/long长视频")
    ap.add_argument("--cleanup", metavar="JOB_ID", help="销毁指定 job 的 cache 后退出")
    ap.add_argument("--interval", type=float, help=argparse.SUPPRESS)
    ap.add_argument("--threshold", type=float, help=argparse.SUPPRESS)
    ap.add_argument("--max-frames", type=int, help=argparse.SUPPRESS)
    ap.add_argument("--width", type=int, help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    if a.cleanup:
        return do_cleanup(a.cleanup)
    if not a.video:
        ap.print_usage(); return 2
    def clamp(v, lo, hi):
        return None if v is None else min(hi, max(lo, v))
    overrides = {"interval": clamp(a.interval, 0.05, 60),
                 "threshold": clamp(a.threshold, 0.0001, 0.5),
                 "max_frames": clamp(a.max_frames, 1, 512),
                 "width": clamp(a.width, 160, 3840)}
    try:
        result = run(a.video, a.preset, overrides)
    except ProcTimeout as e:
        result = {"ok": False, "error_type": "timeout", "error": str(e),
                  "hint": "换 preview/fast 档重试; 仍超时多半文件损坏或编码异常"}
    except Exception as e:
        result = {"ok": False, "error": str(e),
                  "hint": "确认 ffmpeg 在 PATH、numpy/Pillow 已装; 路径原样传"}
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
