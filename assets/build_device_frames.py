#!/usr/bin/env python3
"""将 assets/moku/ 下的透明底 GIF 预处理为松果 CAM 板端轻量 PNG 序列帧。

默认把哑光线条 Moku 合成到暖纸底 (#FAF6EE)，既避免 IPS 暗屏漏光和镜面反光，
也保持角色暖炭灰 (#2F3238) 与深墨描边 (#18191C) 的清爽对比度。

用法：
    python3 assets/build_device_frames.py
    python3 assets/build_device_frames.py --size 240 --bg '#141720' --out device/app/frames
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from PIL import Image, ImageSequence

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SRC = REPO_ROOT / "assets" / "moku"
DEFAULT_OUT = REPO_ROOT / "device" / "app" / "frames"
DEFAULT_ICON = REPO_ROOT / "device" / "app" / "icon.png"


def parse_hex_color(value: str) -> tuple[int, int, int]:
    s = value.strip().lstrip("#")
    if len(s) != 6:
        raise ValueError(f"Expected 6-digit hex color, got {value!r}")
    return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))


def convert_gif(
    gif_path: Path,
    out_dir: Path,
    size: int,
    bg_rgb: tuple[int, int, int],
    max_frames: int,
) -> dict:
    mood = gif_path.stem.removeprefix("moku_")
    mood_dir = out_dir / mood
    mood_dir.mkdir(parents=True, exist_ok=True)
    # 清理旧帧，避免帧数减少后残留
    for old in mood_dir.glob("*.png"):
        old.unlink()

    frames_meta = []
    with Image.open(gif_path) as im:
        raw_frames = []
        durations = []
        for frame in ImageSequence.Iterator(im):
            rgba = frame.convert("RGBA")
            dur_ms = int(frame.info.get("duration") or im.info.get("duration") or 110)
            raw_frames.append(rgba)
            durations.append(max(40, dur_ms))

    if max_frames > 0 and len(raw_frames) > max_frames:
        step = len(raw_frames) / max_frames
        picked = [int(i * step) for i in range(max_frames)]
        raw_frames = [raw_frames[i] for i in picked]
        durations = [durations[i] for i in picked]

    for idx, (rgba, dur_ms) in enumerate(zip(raw_frames, durations)):
        if rgba.size != (size, size):
            rgba = rgba.resize((size, size), Image.Resampling.LANCZOS)
        canvas = Image.new("RGBA", (size, size), (*bg_rgb, 255))
        composed = Image.alpha_composite(canvas, rgba).convert("RGB")
        fname = f"{idx:02d}.png"
        composed.save(mood_dir / fname, format="PNG", optimize=True)
        frames_meta.append({"file": f"{mood}/{fname}", "duration_ms": dur_ms})

    return {"mood": mood, "size": size, "count": len(frames_meta), "frames": frames_meta}


def export_icon(
    gif_path: Path,
    icon_path: Path,
    size: int,
    bg_rgb: tuple[int, int, int],
) -> None:
    icon_path.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(gif_path) as im:
        frame0 = next(ImageSequence.Iterator(im)).convert("RGBA")
        if frame0.size != (size, size):
            frame0 = frame0.resize((size, size), Image.Resampling.LANCZOS)
        canvas = Image.new("RGBA", (size, size), (*bg_rgb, 255))
        composed = Image.alpha_composite(canvas, frame0).convert("RGB")
        composed.save(icon_path, format="PNG", optimize=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Export Moku GIFs to device PNG frame sequences.")
    parser.add_argument("--src", type=Path, default=DEFAULT_SRC, help="Source GIF directory")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="Output frames directory")
    parser.add_argument("--size", type=int, default=260, help="Square frame size in pixels (default: 260)")
    parser.add_argument("--bg", type=str, default="#FAF6EE", help="Background hex color (default: #FAF6EE)")
    parser.add_argument("--max-frames", type=int, default=0, help="Optional frame cap per mood (0 = keep all)")
    parser.add_argument(
        "--icon",
        type=str,
        default=str(DEFAULT_ICON),
        help="Output launcher icon PNG path (empty string to skip)",
    )
    parser.add_argument("--icon-size", type=int, default=128, help="Launcher icon square size (default: 128)")
    args = parser.parse_args()

    bg_rgb = parse_hex_color(args.bg)
    gif_files = sorted(args.src.glob("moku_*.gif"))
    if not gif_files:
        raise SystemExit(f"No moku_*.gif found in {args.src}")

    args.out.mkdir(parents=True, exist_ok=True)
    manifest = {"background": f"#{bg_rgb[0]:02X}{bg_rgb[1]:02X}{bg_rgb[2]:02X}", "size": args.size, "moods": {}}
    total_frames = 0
    for gif in gif_files:
        entry = convert_gif(gif, args.out, args.size, bg_rgb, args.max_frames)
        manifest["moods"][entry["mood"]] = entry
        total_frames += entry["count"]
        print(f"[OK] {entry['mood']:8s} -> {entry['count']:2d} frames ({args.size}x{args.size})")

    manifest_path = args.out / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    if args.icon:
        icon_src = args.src / "moku_happy.gif"
        if not icon_src.exists():
            icon_src = gif_files[0]
        icon_path = Path(args.icon)
        export_icon(icon_src, icon_path, args.icon_size, bg_rgb)
        print(f"[OK] icon     -> {icon_path} ({args.icon_size}x{args.icon_size}, from {icon_src.name})")

    print(f"\nDone: {len(gif_files)} moods, {total_frames} PNG frames -> {args.out}")


if __name__ == "__main__":
    main()
