#!/usr/bin/env python3
"""兼容旧入口: 转发到 vu.py(小模型一键档位版)。旧参数 --check 等已移除,
只保留: run_video.py <video> [--preset auto|preview|fast|quality|long]"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from vu import main
if __name__ == "__main__":
    raise SystemExit(main())
