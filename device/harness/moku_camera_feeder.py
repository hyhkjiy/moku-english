#!/usr/bin/env python3
"""MaixCAM2 camera feeder with local live RGB888 preview and compressed JPEG snapshot buffer.

Default stdout stream matches the stock feeder_camera.py protocol verbatim:
    stdout: [u32 LE len][len bytes RGB888 w*h*3]

When invoked with --preview-only, stdout streaming is disabled so no continuous
video stream is sent to AI; only local tmpfs artifacts are maintained:
    - 200x150 RGB888 preview (/tmp/moku_cam_preview.rgb, ~8 FPS) for on-screen display
    - Compressed JPEG snapshot (/tmp/moku_cam_latest.jpg, default 320x240 q=38, ~2 Hz)
      for on-demand key-moment capture via look_at_camera.
"""
from __future__ import annotations

import os
import signal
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
SNAP_INTERVAL_S = 0.6
PREVIEW_PATH = Path(os.environ.get("MOKU_CAM_PREVIEW_PATH", "/tmp/moku_cam_preview.rgb"))
PREVIEW_TMP = PREVIEW_PATH.with_name(PREVIEW_PATH.name + ".tmp")
CAM_LATEST_JPG_PATH = Path(os.environ.get("MOKU_CAM_LATEST_JPG_PATH", "/tmp/moku_cam_latest.jpg"))
SNAP_TMP = CAM_LATEST_JPG_PATH.with_name(CAM_LATEST_JPG_PATH.name + ".tmp")


def _cleanup_preview() -> None:
    for p in (PREVIEW_TMP, PREVIEW_PATH, SNAP_TMP, CAM_LATEST_JPG_PATH):
        try:
            p.unlink(missing_ok=True)
        except OSError:
            pass


def _parse_int_flag(args: list[str], flag: str, default: int) -> int:
    if flag in args:
        idx = args.index(flag)
        if idx + 1 < len(args):
            try:
                return int(args[idx + 1])
            except ValueError:
                pass
    return default


def main() -> int:
    args = sys.argv[1:]
    w, h = 512, 384
    if len(args) >= 2 and args[0].isdigit() and args[1].isdigit():
        w, h = int(args[0]), int(args[1])
        args = args[2:]
    fps = _parse_int_flag(args, "--fps", 15)
    hmirror = "--hmirror" in args
    vflip = "--vflip" in args
    preview_only = "--preview-only" in args
    snap_w = max(128, min(640, _parse_int_flag(args, "--snap-width", int(os.environ.get("MOKU_SNAP_WIDTH", "320")))))
    snap_h = max(96, min(480, _parse_int_flag(args, "--snap-height", int(os.environ.get("MOKU_SNAP_HEIGHT", "240")))))
    snap_quality = max(
        20,
        min(70, _parse_int_flag(args, "--snap-quality", int(os.environ.get("MOKU_SNAP_QUALITY", "38")))),
    )

    stop_flag = False

    def _handle_stop(_signum=None, _frame=None) -> None:
        nonlocal stop_flag
        stop_flag = True

    signal.signal(signal.SIGTERM, _handle_stop)
    signal.signal(signal.SIGINT, _handle_stop)

    cam = camera.Camera(w, h, image.Format.FMT_RGB888)
    cam.set_fps(fps)
    cam.exp_mode(AeMode.Auto)
    if hmirror:
        cam.hmirror(1)
    if vflip:
        cam.vflip(1)

    out = None if preview_only else os.fdopen(PIPE, "wb", buffering=0)
    if preview_only:
        try:
            os.close(PIPE)
        except OSError:
            pass

    print(
        f"[moku_camera_feeder] started {w}x{h} fps={fps} preview_only={preview_only} "
        f"snap={snap_w}x{snap_h} q={snap_quality}",
        file=sys.stderr,
        flush=True,
    )

    n = 0
    t0 = time.monotonic()
    last_preview_at = 0.0
    last_snap_at = 0.0
    next_tick = time.monotonic()
    try:
        while not stop_flag:
            if preview_only:
                img = cam.read(block=False)
                # Drain up to 2 queued frames so preview stays fresh without spinning CPU at 40+ fps
                for _ in range(2):
                    newer = cam.read(block=False)
                    if newer is None:
                        break
                    img = newer
                if img is None:
                    time.sleep(0.025)
                    continue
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
                if now - last_snap_at >= SNAP_INTERVAL_S:
                    last_snap_at = now
                    try:
                        snap_img = img.resize(snap_w, snap_h, image.Fit.FIT_COVER)
                        raw_jpg = snap_img.to_jpeg(quality=snap_quality).to_bytes()
                        if len(raw_jpg) >= 4 and raw_jpg.startswith(b"\xff\xd8") and raw_jpg.endswith(b"\xff\xd9"):
                            SNAP_TMP.write_bytes(raw_jpg)
                            os.replace(SNAP_TMP, CAM_LATEST_JPG_PATH)
                    except Exception:
                        pass
                next_tick = max(now, next_tick + PREVIEW_INTERVAL_S)
                sleep_s = max(0.01, min(PREVIEW_INTERVAL_S, next_tick - time.monotonic()))
                time.sleep(sleep_s)
                continue

            img = cam.read(block=False)
            if img is None:
                time.sleep(0.005)
                continue
            if out is not None:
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
            if now - last_snap_at >= SNAP_INTERVAL_S:
                last_snap_at = now
                try:
                    snap_img = img.resize(snap_w, snap_h, image.Fit.FIT_COVER)
                    raw_jpg = snap_img.to_jpeg(quality=snap_quality).to_bytes()
                    if len(raw_jpg) >= 4 and raw_jpg.startswith(b"\xff\xd8") and raw_jpg.endswith(b"\xff\xd9"):
                        SNAP_TMP.write_bytes(raw_jpg)
                        os.replace(SNAP_TMP, CAM_LATEST_JPG_PATH)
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
        if out is not None:
            try:
                out.close()
            except Exception:
                pass
        try:
            cam.close()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
