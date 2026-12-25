#!/usr/bin/env python3
"""MaixCAM2 O5 Harness camera feeder with lightweight live RGB888 preview tee.

Primary stdout stream matches the stock feeder_camera.py protocol verbatim:
    stdout: [u32 LE len][len bytes RGB888 w*h*3]

Side-channel preview tee (for Moku's video-call tablet on screen):
    Every ~0.125s (~8 FPS), writes an atomic 200x150 RGB888 snapshot (90,000 bytes)
    to tmpfs /tmp/moku_cam_preview.rgb so moku_english/main.py can show the live
    rear-camera feed inside Moku's tablet without opening maix.camera twice.
"""
from __future__ import annotations

import os
import struct
import sys
import time
from pathlib import Path

# Redirect C-layer native stdout logs to /dev/null BEFORE importing maix
PIPE = os.dup(1)
os.dup2(os.open("/dev/null", os.O_WRONLY), 1)

from maix import camera, image  # noqa: E402
from maix._maix.camera import AeMode  # noqa: E402

PREVIEW_W = 200
PREVIEW_H = 150
PREVIEW_INTERVAL_S = 0.125
PREVIEW_PATH = Path(os.environ.get("MOKU_CAM_PREVIEW_PATH", "/tmp/moku_cam_preview.rgb"))
PREVIEW_TMP = PREVIEW_PATH.with_name(PREVIEW_PATH.name + ".tmp")


def _cleanup_preview() -> None:
    for p in (PREVIEW_TMP, PREVIEW_PATH):
        try:
            p.unlink(missing_ok=True)
        except OSError:
            pass


def main() -> int:
    args = sys.argv[1:]
    w, h = 512, 384
    if len(args) >= 2 and args[0].isdigit():
        w, h = int(args[0]), int(args[1])
        args = args[2:]
    fps = 30
    if "--fps" in args:
        idx = args.index("--fps")
        if idx + 1 < len(args):
            fps = int(args[idx + 1])
    hmirror = "--hmirror" in args
    vflip = "--vflip" in args

    cam = camera.Camera(w, h, image.Format.FMT_RGB888)
    cam.set_fps(fps)
    cam.exp_mode(AeMode.Auto)
    if hmirror:
        cam.hmirror(1)
    if vflip:
        cam.vflip(1)

    out = os.fdopen(PIPE, "wb", buffering=0)
    n = 0
    t0 = time.monotonic()
    last_preview_at = 0.0
    try:
        while True:
            img = cam.read(block=False)
            if img is None:
                time.sleep(0.005)
                continue
            data = img.to_bytes()
            out.write(struct.pack("<I", len(data)))
            out.write(data)
            out.flush()
            n += 1

            now = time.monotonic()
            if now - last_preview_at >= PREVIEW_INTERVAL_S:
                last_preview_at = now
                try:
                    thumb = img.resize(PREVIEW_W, PREVIEW_H, image.Fit.FIT_COVER)
                    raw_thumb = thumb.to_bytes()
                    if len(raw_thumb) == PREVIEW_W * PREVIEW_H * 3:
                        PREVIEW_TMP.write_bytes(raw_thumb)
                        os.replace(PREVIEW_TMP, PREVIEW_PATH)
                except Exception:
                    pass
    except (BrokenPipeError, KeyboardInterrupt):
        pass
    finally:
        dt = time.monotonic() - t0
        print(
            f"[moku_camera_feeder] {n} frames in {dt:.1f}s ({n / dt if dt > 0 else 0:.1f}fps)",
            file=sys.stderr,
            flush=True,
        )
        _cleanup_preview()
        try:
            cam.close()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
