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

PREVIEW_W = 200
PREVIEW_H = 150
PREVIEW_INTERVAL_S = 0.125
SNAP_INTERVAL_S = 0.6
DEFAULT_WARMUP_FRAMES = 6
MAX_CONSECUTIVE_BAD_SNAPS = 8
PREVIEW_PATH = Path(os.environ.get("MOKU_CAM_PREVIEW_PATH", "/tmp/moku_cam_preview.rgb"))
PREVIEW_TMP = PREVIEW_PATH.with_name(PREVIEW_PATH.name + ".tmp")
CAM_LATEST_JPG_PATH = Path(os.environ.get("MOKU_CAM_LATEST_JPG_PATH", "/tmp/moku_cam_latest.jpg"))
SNAP_TMP = CAM_LATEST_JPG_PATH.with_name(CAM_LATEST_JPG_PATH.name + ".tmp")


def check_frame_quality(rgb_bytes: bytes, width: int = PREVIEW_W, height: int = PREVIEW_H) -> tuple[bool, str]:
    """Lightweight quality check on RGB888 bytes to reject uninitialized dark buffers or digital TV static."""
    w = int(width)
    h = int(height)
    expected = w * h * 3
    if not rgb_bytes or w < 4 or h < 4 or len(rgb_bytes) < expected:
        return (False, "invalid_size")

    # Sample an evenly spaced grid of horizontal pixel pairs (~240 pairs, <0.5ms on ARM64)
    rows = 12
    cols = 20
    row_step = max(1, h // rows)
    col_step = max(1, (w - 1) // cols)

    total_luma = 0.0
    min_luma = 255
    max_luma = 0
    total_adj_diff = 0.0
    samples = 0

    for ry in range(row_step // 2, h, row_step):
        row_base = ry * w * 3
        for cx in range(0, w - 1, col_step):
            idx = row_base + cx * 3
            r0 = rgb_bytes[idx]
            g0 = rgb_bytes[idx + 1]
            b0 = rgb_bytes[idx + 2]
            r1 = rgb_bytes[idx + 3]
            g1 = rgb_bytes[idx + 4]
            b1 = rgb_bytes[idx + 5]
            luma = (77 * r0 + 150 * g0 + 29 * b0) >> 8
            total_luma += luma
            if luma < min_luma:
                min_luma = luma
            if luma > max_luma:
                max_luma = luma
            total_adj_diff += (abs(r0 - r1) + abs(g0 - g1) + abs(b0 - b1)) / 3.0
            samples += 1

    if samples == 0:
        return (False, "no_samples")

    mean_luma = total_luma / samples
    luma_range = max_luma - min_luma
    avg_adj_diff = total_adj_diff / samples

    if max_luma < 8 or (mean_luma < 12.0 and luma_range < 4):
        return (False, "dark_flat")
    if avg_adj_diff > 68.0:
        return (False, "static_noise")
    return (True, "ok")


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
    # Redirect C-layer native stdout logs to /dev/null BEFORE importing maix
    pipe_fd = os.dup(1)
    devnull_fd = os.open("/dev/null", os.O_WRONLY)
    os.dup2(devnull_fd, 1)
    os.close(devnull_fd)

    from maix import camera, image  # noqa: E402
    from maix._maix.camera import AeMode  # noqa: E402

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
    warmup_frames = max(
        0,
        min(20, _parse_int_flag(args, "--warmup-frames", int(os.environ.get("MOKU_CAM_WARMUP_FRAMES", str(DEFAULT_WARMUP_FRAMES))))),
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

    out = None if preview_only else os.fdopen(pipe_fd, "wb", buffering=0)
    if preview_only:
        try:
            os.close(pipe_fd)
        except OSError:
            pass

    print(
        f"[moku_camera_feeder] started {w}x{h} fps={fps} preview_only={preview_only} "
        f"snap={snap_w}x{snap_h} q={snap_quality} warmup={warmup_frames}",
        file=sys.stderr,
        flush=True,
    )

    # Discard initial cold-start frames so AE/AWB converges before exposing AI snapshots
    warmed = 0
    warm_deadline = time.monotonic() + 2.0
    while not stop_flag and warmed < warmup_frames and time.monotonic() < warm_deadline:
        wimg = cam.read(block=False)
        if wimg is None:
            time.sleep(0.02)
            continue
        warmed += 1
    if warmup_frames > 0:
        print(f"[moku_camera_feeder] skipped {warmed} warmup frames", file=sys.stderr, flush=True)

    n = 0
    t0 = time.monotonic()
    last_preview_at = 0.0
    last_snap_at = 0.0
    bad_snap_streak = 0
    snap_skipped_total = 0
    next_tick = time.monotonic()

    def _maybe_write_preview_and_snap(img, now: float) -> None:
        nonlocal last_preview_at, last_snap_at, bad_snap_streak, snap_skipped_total
        raw_thumb: bytes | None = None
        if now - last_preview_at >= PREVIEW_INTERVAL_S:
            last_preview_at = now
            try:
                thumb = img.resize(PREVIEW_W, PREVIEW_H, image.Fit.FIT_COVER)
                raw_thumb = thumb.to_bytes()
                if len(raw_thumb) == PREVIEW_W * PREVIEW_H * 3:
                    PREVIEW_TMP.write_bytes(raw_thumb)
                    os.replace(PREVIEW_TMP, PREVIEW_PATH)
            except Exception:
                raw_thumb = None
        if now - last_snap_at >= SNAP_INTERVAL_S:
            last_snap_at = now
            try:
                if raw_thumb is None:
                    raw_thumb = img.resize(PREVIEW_W, PREVIEW_H, image.Fit.FIT_COVER).to_bytes()
                ok_q, reason_q = check_frame_quality(raw_thumb, PREVIEW_W, PREVIEW_H)
                if not ok_q:
                    bad_snap_streak += 1
                    snap_skipped_total += 1
                    if bad_snap_streak == 1 or bad_snap_streak % 5 == 0:
                        print(
                            f"[moku_camera_feeder] skipped bad snapshot frame ({reason_q}, streak={bad_snap_streak})",
                            file=sys.stderr,
                            flush=True,
                        )
                    # Allow fallback write only if lens is genuinely covered in dark room for long, never for static noise
                    if reason_q == "static_noise" or bad_snap_streak < MAX_CONSECUTIVE_BAD_SNAPS:
                        return
                else:
                    bad_snap_streak = 0
                snap_img = img.resize(snap_w, snap_h, image.Fit.FIT_COVER)
                raw_jpg = snap_img.to_jpeg(quality=snap_quality).to_bytes()
                if len(raw_jpg) >= 4 and raw_jpg.startswith(b"\xff\xd8") and raw_jpg.endswith(b"\xff\xd9"):
                    SNAP_TMP.write_bytes(raw_jpg)
                    os.replace(SNAP_TMP, CAM_LATEST_JPG_PATH)
            except Exception:
                pass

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
                _maybe_write_preview_and_snap(img, now)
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
            _maybe_write_preview_and_snap(img, time.monotonic())
    except (BrokenPipeError, KeyboardInterrupt):
        pass
    finally:
        dt = time.monotonic() - t0
        print(
            f"[moku_camera_feeder] {n} frames in {dt:.1f}s ({n / dt if dt > 0 else 0:.1f}fps, skipped_bad_snaps={snap_skipped_total})",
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
