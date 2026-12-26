#!/usr/bin/env python3
"""Moku English fullscreen player, O5 Harness controller, and local status bridge for MaixCAM2."""
from __future__ import annotations

import gc
import json
import math
import os
import signal
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
from collections import OrderedDict
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from bridge import MokuBridgeServer
from moku3d_view import Moku3DController, ST_SLEEPING
from o5_runner import O5Runner, read_system_volume
from server_client import DeviceServerClient
from state import MokuState, SPEED_DESCS, SPEED_LABELS, SPEED_TAGS, VALID_MOODS
from vision_snapshot import VisionSnapshotService

W, H = 640, 480
SPRITE_SIZE = 260
SPRITE_X = (W - SPRITE_SIZE) // 2  # 190
SPRITE_Y = 46

STAGE_W, STAGE_H = 300, 260
STAGE_X = (W - STAGE_W) // 2  # 170
STAGE_Y = 46
RECT_STAGE = (120, 46, 400, 266)

SESSION_STAGE_W, SESSION_STAGE_H = 300, 208
SESSION_STAGE_X = (W - SESSION_STAGE_W) // 2  # 170
SESSION_STAGE_Y = 44
RECT_SESSION_STAGE = (120, 44, 400, 208)
RECT_SESSION_BUBBLE = (20, 256, 600, 132)

# Omni video-call layout: sideways 3D Moku on left holding a sleek tablet with live camera feed
OMNI_STAGE_W, OMNI_STAGE_H = 240, 208
OMNI_STAGE_X, OMNI_STAGE_Y = 72, 44
RECT_OMNI_STAGE = (56, 44, 240, 208)
RECT_TABLET = (304, 56, 232, 182)
CAM_VIEW_X, CAM_VIEW_Y, CAM_VIEW_W, CAM_VIEW_H = 320, 72, 200, 150
CAM_PREVIEW_PATH = Path(os.environ.get("MOKU_CAM_PREVIEW_PATH", "/tmp/moku_cam_preview.rgb"))
CAM_PREVIEW_BYTES = CAM_VIEW_W * CAM_VIEW_H * 3
AMBIENT_CARD_INTERVAL_S = float(os.environ.get("MOKU_AMBIENT_CARD_S", "480"))
AMBIENT_CARD_INITIAL_DELAY_S = float(os.environ.get("MOKU_AMBIENT_INITIAL_S", "8"))
BACKLIGHT_DIM_AFTER_S = float(os.environ.get("MOKU_DIM_AFTER_S", "300"))

FONT_PATH = "/maixapp/share/font/SourceHanSansCN-Regular.otf"
BUSY_FILE = Path("/maixapp/modelbest/run/busy")
FRAMES_DIR = SCRIPT_DIR / "frames"
MANIFEST_PATH = FRAMES_DIR / "manifest.json"
DEFAULT_DATA_DIR = Path(os.environ.get("MOKU_DATA_DIR", "/root/.config/moku_english"))

# Hit regions (x, y, w, h)
RECT_EXIT = (560, 6, 68, 34)
RECT_BACK = (548, 6, 80, 34)
RECT_BTN_ARCHIVE = (452, 6, 86, 34)
RECT_CTRL_PILL_DESK = (388, 6, 164, 34)
RECT_CTRL_PILL_SESSION = (452, 6, 164, 34)
RECT_SPRITE = (SPRITE_X, SPRITE_Y, SPRITE_SIZE, SPRITE_SIZE)
RECT_BUBBLE = (24, 314, 592, 68)
RECT_BTN_AUDIO = (24, 396, 186, 68)
RECT_BTN_OMNI = (227, 396, 186, 68)
RECT_BTN_CARD = (430, 396, 186, 68)
RECT_CARD_BOX = (24, 54, 592, 328)
CARD_GAP = 14
CARD_STRIDE = RECT_CARD_BOX[2] + CARD_GAP  # 606
RECT_BTN_CHAT_CARD = (24, 396, 214, 68)
RECT_BTN_MASTER = (250, 396, 178, 68)
RECT_BTN_NEXT = (440, 396, 176, 68)
RECT_BTN_STOP_SESSION = (360, 396, 256, 68)
# Quick Controls overlay hit regions
RECT_VOL_MINUS = (46, 106, 84, 68)
RECT_VOL_PLUS = (510, 106, 84, 68)
RECT_SPD_SLOW = (46, 252, 174, 68)
RECT_SPD_NORMAL = (234, 252, 174, 68)
RECT_SPD_FAST = (422, 252, 174, 68)
RECT_CTRL_LEFT = (24, 396, 200, 68)
RECT_CTRL_DONE = (240, 396, 376, 68)

MOOD_LABELS_ZH = {
    "happy": "开心",
    "cheer": "欢呼",
    "flame_up": "燃起来",
    "ok": "淡定",
    "blush": "害羞",
    "hug": "抱抱",
    "sorry": "纠错中",
    "confused": "疑惑",
    "curious": "好奇",
    "dizzy": "头晕",
    "cry": "委屈",
    "angry": "生气",
    "working": "记笔记",
    "speaking": "说话中",
    "listening": "聆听中",
    "thanks": "致谢",
    "sleepy": "犯困",
    "melt": "融化中",
}


def in_rect(x: int, y: int, rect: tuple[int, int, int, int]) -> bool:
    rx, ry, rw, rh = rect
    return rx <= x <= rx + rw and ry <= y <= ry + rh


def write_busy() -> None:
    try:
        BUSY_FILE.parent.mkdir(parents=True, exist_ok=True)
        BUSY_FILE.write_text(str(os.getpid()), encoding="utf-8")
    except OSError:
        pass


def clear_busy() -> None:
    try:
        if BUSY_FILE.exists() and BUSY_FILE.read_text(encoding="utf-8").strip() == str(os.getpid()):
            BUSY_FILE.unlink()
    except OSError:
        pass


def escape_launcher_cgroup() -> None:
    """Move out of launcher.service cgroup so o5-harness-rs won't kill launcher_daemon under us."""
    try:
        cgroup_path = Path("/proc/self/cgroup")
        if not cgroup_path.is_file():
            return
        if "launcher.service" not in cgroup_path.read_text(encoding="utf-8"):
            return
        Path("/sys/fs/cgroup/cgroup.procs").write_text(str(os.getpid()), encoding="utf-8")
    except OSError:
        return
    try:
        os.setsid()
    except OSError:
        pass


def ensure_launcher_running() -> None:
    """Best-effort restore launcher.service on clean exit if it is no longer running."""
    if sys.platform != "linux":
        return
    try:
        res = subprocess.run(["pgrep", "-x", "launcher_daemon"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if res.returncode == 0:
            return
        subprocess.Popen(
            ["systemctl", "start", "launcher.service"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError:
        pass


def _init_colors(image_mod) -> dict[str, Any]:
    rgb = image_mod.Color.from_rgb
    return {
        "bg": rgb(250, 246, 238),             # #FAF6EE warm paper
        "surface": rgb(242, 235, 223),        # #F2EBDF
        "surface_press": rgb(228, 217, 200),  # #E4D9C8
        "card": rgb(255, 253, 248),           # #FFFDF8
        "border": rgb(216, 206, 192),         # #D8CEC0
        "ink": rgb(24, 25, 28),               # #18191C
        "muted": rgb(108, 104, 98),           # #6C6862
        "charcoal": rgb(47, 50, 56),          # #2F3238
        "charcoal_press": rgb(28, 30, 34),
        "flame": rgb(226, 98, 54),            # #E26236
        "flame_press": rgb(196, 78, 38),
        "flame_soft": rgb(249, 230, 223),     # #F9E6DF
        "gold": rgb(242, 184, 64),            # #F2B840 cute cartoon sparkle
        "sage": rgb(54, 148, 102),            # #369466
        "sage_press": rgb(40, 118, 80),
        "danger": rgb(194, 72, 68),           # #C24844
        "danger_press": rgb(156, 52, 48),
        "white": rgb(255, 253, 249),
    }


def _text_size(image_mod, text: str, scale: float) -> tuple[int, int]:
    if not text:
        return (0, int(28 * scale))
    sz = image_mod.string_size(text, scale=scale)
    return (int(sz[0]), int(sz[1]))


def _wrap_text(image_mod, text: str, max_width: int, scale: float, max_lines: int = 2) -> list[str]:
    text = (text or "").strip()
    if not text:
        return []
    if _text_size(image_mod, text, scale)[0] <= max_width:
        return [text]

    lines: list[str] = []
    words = text.split(" ")
    if len(words) > 1:
        cur = ""
        for word in words:
            cand = f"{cur} {word}".strip() if cur else word
            if _text_size(image_mod, cand, scale)[0] <= max_width:
                cur = cand
            else:
                if cur:
                    lines.append(cur)
                    cur = word
                else:
                    chunk = ""
                    for ch in word:
                        if _text_size(image_mod, chunk + ch, scale)[0] <= max_width:
                            chunk += ch
                        else:
                            if chunk:
                                lines.append(chunk)
                            chunk = ch
                    cur = chunk
                if len(lines) >= max_lines:
                    break
        if cur and len(lines) < max_lines:
            lines.append(cur)
    else:
        cur = ""
        for ch in text:
            if _text_size(image_mod, cur + ch, scale)[0] <= max_width:
                cur += ch
            else:
                if cur:
                    lines.append(cur)
                    if len(lines) >= max_lines:
                        cur = ""
                        break
                cur = ch
        if cur and len(lines) < max_lines:
            lines.append(cur)

    if len(lines) > max_lines:
        lines = lines[:max_lines]
    if lines and _text_size(image_mod, lines[-1], scale)[0] > max_width:
        s = lines[-1]
        while len(s) > 1 and _text_size(image_mod, s + "...", scale)[0] > max_width:
            s = s[:-1]
        lines[-1] = s.rstrip() + "..."
    return lines


def _wrap_text_all(image_mod, text: str, max_width: int, scale: float) -> list[str]:
    """Wrap text across as many lines as needed without truncating any words."""
    text = (text or "").strip()
    if not text:
        return []
    if _text_size(image_mod, text, scale)[0] <= max_width:
        return [text]

    lines: list[str] = []
    words = text.split(" ")
    if len(words) > 1:
        cur = ""
        for word in words:
            cand = f"{cur} {word}".strip() if cur else word
            if _text_size(image_mod, cand, scale)[0] <= max_width:
                cur = cand
            else:
                if cur:
                    lines.append(cur)
                if _text_size(image_mod, word, scale)[0] <= max_width:
                    cur = word
                else:
                    chunk = ""
                    for ch in word:
                        if _text_size(image_mod, chunk + ch, scale)[0] <= max_width:
                            chunk += ch
                        else:
                            if chunk:
                                lines.append(chunk)
                            chunk = ch
                    cur = chunk
        if cur:
            lines.append(cur)
    else:
        cur = ""
        for ch in text:
            if _text_size(image_mod, cur + ch, scale)[0] <= max_width:
                cur += ch
            else:
                if cur:
                    lines.append(cur)
                cur = ch
        if cur:
            lines.append(cur)
    return lines


def _draw_centered_text(canvas, image_mod, cx: int, y: int, text: str, color, scale: float) -> int:
    tw, th = _text_size(image_mod, text, scale)
    tx = int(cx - tw / 2)
    canvas.draw_string(tx, int(y), text, color, scale=scale, wrap=False)
    return th


def _draw_box(canvas, rect: tuple[int, int, int, int], fill, border=None, border_w: int = 2) -> None:
    x, y, w, h = rect
    canvas.draw_rect(x, y, w, h, fill, thickness=-1)
    if border is not None:
        canvas.draw_rect(x, y, w, h, border, thickness=border_w)


def _format_elapsed(seconds: float) -> str:
    sec = max(0, int(seconds))
    return f"{sec // 60:02d}:{sec % 60:02d}"


class FrameCache:
    """LRU cache for decoded MaixPy RGB888 PNG frame sequences."""

    def __init__(self, frames_dir: Path, image_mod, max_moods: int = 4) -> None:
        self.frames_dir = frames_dir
        self.image_mod = image_mod
        self.max_moods = max(1, int(max_moods))
        manifest_path = frames_dir / "manifest.json"
        if not manifest_path.exists():
            raise FileNotFoundError(f"Missing frames manifest: {manifest_path}")
        self.manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.moods_meta: dict[str, Any] = self.manifest.get("moods", {})
        self._cache: OrderedDict[str, list[tuple[Any, int]]] = OrderedDict()

    FALLBACK_MOOD_MAP = {
        "confused": "sorry",
        "curious": "happy",
        "dizzy": "sorry",
        "flame_up": "cheer",
        "listening": "ok",
        "speaking": "happy",
        "working": "ok",
    }

    def get_frames(self, mood: str) -> list[tuple[Any, int]]:
        mapped = self.FALLBACK_MOOD_MAP.get(mood, mood)
        key = mapped if mapped in self.moods_meta else ("happy" if "happy" in self.moods_meta else next(iter(self.moods_meta)))
        if key in self._cache:
            self._cache.move_to_end(key)
            return self._cache[key]

        meta = self.moods_meta[key]
        fmt_rgb = self.image_mod.Format.FMT_RGB888
        loaded: list[tuple[Any, int]] = []
        for entry in meta.get("frames", []):
            fpath = self.frames_dir / entry["file"]
            dur_ms = max(40, int(entry.get("duration_ms") or 180))
            img = self.image_mod.load(str(fpath), fmt_rgb)
            if img is None:
                raise RuntimeError(f"Failed to load frame: {fpath}")
            if img.format() != fmt_rgb:
                img = img.to_format(fmt_rgb)
            loaded.append((img, dur_ms))

        if not loaded:
            raise RuntimeError(f"No frames loaded for mood: {key}")

        self._cache[key] = loaded
        evicted = False
        while len(self._cache) > self.max_moods:
            self._cache.popitem(last=False)
            evicted = True
        if evicted:
            gc.collect()
        return loaded


class CardSwipeController:
    """Pure-Python horizontal drag/flick physics for swipeable flashcards."""

    def __init__(
        self,
        stride: int = CARD_STRIDE,
        dist_threshold: float = 90.0,
        vel_threshold: float = 380.0,
        min_flick_dist: float = 24.0,
        deadzone_px: float = 6.0,
        omega: float = 18.0,
    ) -> None:
        self.stride = float(stride)
        self.dist_threshold = float(dist_threshold)
        self.vel_threshold = float(vel_threshold)
        self.min_flick_dist = float(min_flick_dist)
        self.deadzone_px = float(deadzone_px)
        self.omega = float(omega)

        self.offset_x = 0.0
        self.vel_x = 0.0
        self.dragging = False
        self._can_swipe = True
        self._locked = False
        self._start_x = 0
        self._base_offset = 0.0
        self._lock_x = 0
        self._last_x = 0
        self._samples: list[tuple[float, int]] = []
        self._last_tick_at: float | None = None

    def reset(self) -> None:
        self.offset_x = 0.0
        self.vel_x = 0.0
        self.dragging = False
        self._can_swipe = True
        self._locked = False
        self._start_x = 0
        self._base_offset = 0.0
        self._lock_x = 0
        self._last_x = 0
        self._samples.clear()
        self._last_tick_at = None

    def on_down(self, x: int, y: int, now: float, can_swipe: bool = True) -> None:
        xi = int(x)
        self.dragging = True
        self._can_swipe = bool(can_swipe)
        self._start_x = xi
        self._last_x = xi
        self._base_offset = self.offset_x
        self.vel_x = 0.0
        self._samples = [(now, xi)]
        self._last_tick_at = now
        if abs(self.offset_x) > 1.5:
            self._locked = True
            self._lock_x = xi
        else:
            self._locked = False
            self._lock_x = xi

    def on_move(self, x: int, y: int, now: float) -> None:
        if not self.dragging:
            return
        xi = int(x)
        self._last_x = xi
        self._samples.append((now, xi))
        cutoff = now - 0.14
        trimmed = [s for s in self._samples if s[0] >= cutoff]
        if len(trimmed) < 2 and len(self._samples) >= 2:
            trimmed = self._samples[-2:]
        self._samples = trimmed[-8:]

        if not self._locked:
            if abs(xi - self._start_x) < self.deadzone_px:
                return
            self._locked = True
            self._lock_x = xi

        if self._can_swipe:
            limit = max(24.0, self.stride - 24.0)
            self.offset_x = max(-limit, min(limit, self._base_offset + (xi - self._lock_x)))
        else:
            self.offset_x = max(-64.0, min(64.0, (xi - self._lock_x) * 0.25))

    def on_up(self, now: float) -> int:
        if not self.dragging:
            return 0
        vx = 0.0
        if len(self._samples) >= 2:
            t_last, x_last = self._samples[-1]
            t_ref, x_ref = self._samples[0]
            for ts, xs in self._samples:
                if t_last - ts <= 0.12:
                    t_ref, x_ref = ts, xs
                    break
            dt = t_last - t_ref
            if dt >= 0.008:
                vx = max(-2200.0, min(2200.0, (x_last - x_ref) / dt))

        total_dx = self._last_x - self._start_x
        step = 0
        if self._can_swipe and (
            self.offset_x <= -self.dist_threshold
            or (vx <= -self.vel_threshold and total_dx <= -self.min_flick_dist)
        ):
            step = 1
            self.offset_x += self.stride
            self.vel_x = min(0.0, vx)
        elif self._can_swipe and (
            self.offset_x >= self.dist_threshold
            or (vx >= self.vel_threshold and total_dx >= self.min_flick_dist)
        ):
            step = -1
            self.offset_x -= self.stride
            self.vel_x = max(0.0, vx)
        else:
            self.vel_x = vx * 0.35

        self.dragging = False
        self._locked = False
        self._last_tick_at = now
        self._samples.clear()
        return step

    def animate_step(self, step: int, now: float) -> None:
        s = 1 if step > 0 else (-1 if step < 0 else 0)
        if s == 0:
            return
        self.dragging = False
        self._locked = False
        self._samples.clear()
        self.offset_x = max(-self.stride, min(self.stride, self.offset_x + s * self.stride))
        self.vel_x = -s * 320.0
        self._last_tick_at = now

    def tick(self, now: float) -> float:
        if self.dragging:
            self._last_tick_at = now
            return self.offset_x
        if abs(self.offset_x) < 1.5 and abs(self.vel_x) < 25.0:
            self.offset_x = 0.0
            self.vel_x = 0.0
            self._last_tick_at = now
            return 0.0
        if self._last_tick_at is None:
            dt = 0.016
        else:
            dt = max(0.004, min(0.08, now - self._last_tick_at))
        self._last_tick_at = now
        omega = self.omega
        e = math.exp(-omega * dt)
        c1 = self.offset_x
        c2 = self.vel_x + omega * c1
        self.offset_x = (c1 + c2 * dt) * e
        self.vel_x = (c2 - omega * (c1 + c2 * dt)) * e
        if abs(self.offset_x) < 1.5 and abs(self.vel_x) < 25.0:
            self.offset_x = 0.0
            self.vel_x = 0.0
        return self.offset_x

    def is_animating(self) -> bool:
        return bool(self.dragging or abs(self.offset_x) >= 1.5 or abs(self.vel_x) >= 25.0)


class BacklightController:
    """Safe sysfs LCD backlight auto-dimmer during extended desk sleep; no-op if unavailable."""

    def __init__(
        self,
        backlight_root: Path | None = None,
        dim_after_s: float = BACKLIGHT_DIM_AFTER_S,
        dim_ratio: float = 0.2,
    ) -> None:
        self._dim_after_s = max(5.0, float(dim_after_s))
        self._dim_ratio = max(0.05, min(0.8, float(dim_ratio)))
        self._brightness_path: Path | None = None
        self._max_brightness: int | None = None
        self._orig_brightness: int | None = None
        self._sleep_since: float | None = None
        self.dimmed = False

        root = backlight_root if backlight_root is not None else Path("/sys/class/backlight")
        if root.is_dir():
            for entry in sorted(root.iterdir()):
                b_path = entry / "brightness"
                m_path = entry / "max_brightness"
                if b_path.is_file() and m_path.is_file():
                    try:
                        mx = int(m_path.read_text(encoding="utf-8").strip())
                        _ = int(b_path.read_text(encoding="utf-8").strip())
                        if mx > 0:
                            self._brightness_path = b_path
                            self._max_brightness = mx
                            break
                    except (OSError, ValueError):
                        continue

    @property
    def available(self) -> bool:
        return self._brightness_path is not None

    def update(self, sleeping: bool, now: float) -> bool:
        if not self.available:
            return False
        if not sleeping:
            self._sleep_since = None
            if self.dimmed:
                self.restore()
            return False
        if self._sleep_since is None:
            self._sleep_since = now
            return self.dimmed
        if not self.dimmed and (now - self._sleep_since) >= self._dim_after_s:
            try:
                cur = int(self._brightness_path.read_text(encoding="utf-8").strip())
                if cur > 1:
                    self._orig_brightness = cur
                    target = max(1, min(cur - 1, int(round(cur * self._dim_ratio))))
                    self._brightness_path.write_text(str(target), encoding="utf-8")
                    self.dimmed = True
            except (OSError, ValueError):
                pass
        return self.dimmed

    def restore(self) -> None:
        self._sleep_since = None
        if self.dimmed and self._brightness_path is not None and self._orig_brightness is not None:
            try:
                self._brightness_path.write_text(str(self._orig_brightness), encoding="utf-8")
            except OSError:
                pass
        self.dimmed = False


class MokuDeviceApp:
    def __init__(self) -> None:
        from maix import app, display, image, touchscreen

        self.app = app
        self.display = display
        self.image = image
        self.touchscreen = touchscreen

        if Path(FONT_PATH).exists():
            image.load_font("zh", FONT_PATH, size=28)
            image.set_default_font("zh")
        self.c = _init_colors(image)

        self.server_client = DeviceServerClient(data_dir=DEFAULT_DATA_DIR)
        init_vol = read_system_volume() if Path("/boot/configs").is_file() else None
        self.state = MokuState(
            data_dir=DEFAULT_DATA_DIR,
            server_client=self.server_client,
            initial_volume=init_vol,
        )
        self.vision_service = VisionSnapshotService(on_busy_change=self.state.set_vision_busy)
        self.o5_runner = O5Runner(
            state=self.state,
            default_config=Path(self.server_client.o5_config_path),
            default_log=DEFAULT_DATA_DIR / "o5_harness.log",
            vision_service=self.vision_service,
        )
        self.bridge = MokuBridgeServer(
            self.state,
            o5_runner=self.o5_runner,
            vision_service=self.vision_service,
            quiet=True,
        )
        self.moku3d = Moku3DController(STAGE_W, STAGE_H)
        if self.moku3d.available:
            self.frames = None
            self.state.set_renderer("moku3d")
            print(f"[moku] 3D liquid engine ready ({STAGE_W}x{STAGE_H})", flush=True)
        else:
            self.frames = FrameCache(FRAMES_DIR, image, max_moods=4)
            self.state.set_renderer("frames")
            print("[moku] fallback to PNG FrameCache", flush=True)

        self.disp = display.Display(W, H, image.Format.FMT_RGB888)
        self.ts = touchscreen.TouchScreen()
        self.canvas = image.Image(W, H, image.Format.FMT_RGB888)

        self._stop_requested = False
        self._stop_event = threading.Event()
        self._sync_wakeup = threading.Event()
        self._prev_mode = "desk"
        self._was_pressed = False
        self._press_pos = (0, 0)
        self._pressed_btn: str | None = None
        self._stage_touch = False
        self._stage_moved = 0.0
        self._stage_last = (0, 0)
        self._last_poke_seq = 0
        self._last_pet_seq = 0
        self._last_shake_seq = 0
        self._last_subtitle_key = ""
        self._subtitle_page = 0
        self._subtitle_page_at = 0.0
        self._subtitle_pages = 1
        self._cam_preview_img = None
        self._cam_preview_mtime_ns = 0
        self._last_capture_seq = 0
        self._capture_anim_start = -10.0
        self._capture_anim_term = ""
        self._last_cam_snap_seq = 0
        self._cam_snap_flash_at = -10.0
        self._cam_snap_badge_text = ""
        self._cam_snap_badge_kind = ""

        self._cur_mood = ""
        self._frame_idx = 0
        self._frame_next_at = 0.0
        self._card_swipe = CardSwipeController(stride=CARD_STRIDE)
        self._card_img_cache: OrderedDict[tuple[Any, ...], Any] = OrderedDict()
        self._card_toast_text = ""
        self._card_toast_until = 0.0
        self._backlight = BacklightController(dim_after_s=BACKLIGHT_DIM_AFTER_S)
        self._ambient_card_id = ""
        self._ambient_card_step = 0
        self._ambient_card_rotated_at = 0.0
        self._ambient_desk_since = time.monotonic()

    def _request_stop(self, _signum=None, _frame=None) -> None:
        self._stop_requested = True
        self._stop_event.set()
        self._sync_wakeup.set()

    def _sync_loop(self) -> None:
        """Background sync worker with exponential backoff; skips full sync during active voice sessions."""
        backoff_s = 15.0
        first_run = True
        while not self._stop_event.is_set():
            if not first_run:
                woke = self._sync_wakeup.wait(timeout=wait_s)
                self._sync_wakeup.clear()
                if self._stop_event.is_set():
                    break
                if woke:
                    backoff_s = 15.0
            first_run = False
            snap_pre = self.state.snapshot()
            if snap_pre.get("mode") == "session":
                wait_s = 15.0
                continue
            try:
                self.state.sync_from_server()
            except Exception:
                pass
            snap_post = self.state.snapshot()
            status = str(snap_post.get("sync_status") or "local_only")
            if status == "local_only":
                wait_s = 300.0
                backoff_s = 15.0
            elif status == "synced" and int(snap_post.get("outbox_pending") or 0) == 0:
                wait_s = 300.0
                backoff_s = 15.0
            else:
                wait_s = backoff_s
                backoff_s = min(120.0, backoff_s * 2.0)

    def _hit_button(
        self,
        x: int,
        y: int,
        mode: str,
        controls_open: bool = False,
        session_mode: str = "",
    ) -> str | None:
        if controls_open:
            if in_rect(x, y, RECT_BACK) or in_rect(x, y, RECT_CTRL_DONE):
                return "ctrl_close"
            if in_rect(x, y, RECT_VOL_MINUS):
                return "vol_minus"
            if in_rect(x, y, RECT_VOL_PLUS):
                return "vol_plus"
            if in_rect(x, y, RECT_SPD_SLOW):
                return "spd_slow"
            if in_rect(x, y, RECT_SPD_NORMAL):
                return "spd_normal"
            if in_rect(x, y, RECT_SPD_FAST):
                return "spd_fast"
            if in_rect(x, y, RECT_CTRL_LEFT):
                return "ctrl_left"
            return None
        if mode == "session":
            if in_rect(x, y, RECT_CTRL_PILL_SESSION):
                return "open_controls"
            if in_rect(x, y, RECT_BTN_STOP_SESSION):
                return "stop_session"
            if session_mode == "omni" and in_rect(x, y, RECT_TABLET):
                return "snap_camera"
            if in_rect(x, y, RECT_SESSION_BUBBLE) and self._subtitle_pages > 1:
                return "next_subtitle_page"
            return None
        if mode == "flashcard":
            if in_rect(x, y, RECT_BACK):
                return "back"
            if in_rect(x, y, RECT_BTN_ARCHIVE):
                return "archive"
            if in_rect(x, y, RECT_BTN_CHAT_CARD):
                return "chat_card"
            if in_rect(x, y, RECT_BTN_MASTER):
                return "master"
            if in_rect(x, y, RECT_BTN_NEXT):
                return "next"
            return None

        if in_rect(x, y, RECT_EXIT):
            return "exit"
        if in_rect(x, y, RECT_CTRL_PILL_DESK):
            return "open_controls"
        if in_rect(x, y, RECT_BTN_AUDIO):
            return "audio"
        if in_rect(x, y, RECT_BTN_OMNI):
            return "omni"
        if in_rect(x, y, RECT_BTN_CARD):
            return "open_card"
        if in_rect(x, y, RECT_BUBBLE):
            return "open_ambient_card"
        return None

    def _handle_button_release(self, btn: str | None) -> bool:
        if btn is None:
            return False
        if btn == "exit":
            return True
        if btn == "open_controls":
            self.state.open_controls()
        elif btn == "ctrl_close":
            self.state.close_controls()
        elif btn == "vol_minus":
            res = self.state.step_volume(-10)
            self.o5_runner.apply_live_volume(res["volume"])
        elif btn == "vol_plus":
            res = self.state.step_volume(10)
            self.o5_runner.apply_live_volume(res["volume"])
        elif btn in ("spd_slow", "spd_normal", "spd_fast"):
            spd = btn.split("_", 1)[1]
            self.state.set_speed(spd)
            self.o5_runner.apply_speed(spd)
        elif btn == "ctrl_left":
            snap = self.state.snapshot()
            if snap["mode"] == "session" and snap.get("speed_dirty_in_session"):
                self.state.close_controls()
                threading.Thread(target=self.o5_runner.restart_current_session, daemon=True).start()
            else:
                res = self.state.toggle_mute()
                self.o5_runner.apply_live_volume(res["volume"])
        elif btn == "back":
            self._card_swipe.reset()
            self.state.set_mode("desk")
        elif btn == "open_card":
            self._card_swipe.reset()
            self.state.set_mode("flashcard")
        elif btn == "open_ambient_card":
            self._card_swipe.reset()
            if self._ambient_card_id:
                self.state.focus_flashcard(self._ambient_card_id)
            self.state.set_mode("flashcard")
        elif btn == "next":
            card = self.state.next_flashcard()
            if int(card.get("total") or 0) > 1:
                self._card_swipe.animate_step(1, time.monotonic())
        elif btn == "master":
            res = self.state.master_current_flashcard()
            if res.get("all_mastered"):
                self._card_swipe.reset()
                self._card_toast_text = ""
                self._card_toast_until = 0.0
            else:
                now_m = time.monotonic()
                self._card_swipe.animate_step(1, now_m)
                rem = int(res.get("pending_count") or 0)
                if res.get("graduated"):
                    self._card_toast_text = f"彻底掌握！剩余 {rem} 张"
                elif int(res.get("interval_days") or 0) > 0:
                    self._card_toast_text = f"记住了！{int(res['interval_days'])}天后复查 · 剩余 {rem} 张"
                else:
                    self._card_toast_text = f"已记住！剩余 {rem} 张"
                self._card_toast_until = now_m + 1.8
        elif btn == "archive":
            res = self.state.archive_current_flashcard()
            if res.get("ok"):
                if res.get("deck_empty"):
                    self._card_swipe.reset()
                    self._card_toast_text = ""
                    self._card_toast_until = 0.0
                else:
                    now_m = time.monotonic()
                    self._card_swipe.animate_step(1, now_m)
                    rem = int(res.get("remaining_cards") or 0)
                    self._card_toast_text = f"已归档 · 剩余 {rem} 张"
                    self._card_toast_until = now_m + 1.8
        elif btn == "chat_card":
            self._card_swipe.reset()
            card = self.state.current_flashcard()
            if card.get("id"):
                self.o5_runner.start(mode="audio", practice_card=card)
        elif btn == "audio":
            self.o5_runner.start(mode="audio", practice_card=None)
        elif btn == "omni":
            self.o5_runner.start(mode="omni", practice_card=None)
        elif btn == "stop_session":
            self.o5_runner.stop()
        elif btn == "snap_camera":
            res = self.vision_service.pin_current_snapshot()
            if res.get("ok"):
                self.state.record_camera_snap(source="user", bytes_len=int(res.get("bytes") or 0))
                self.moku3d.note_activity()
        elif btn == "next_subtitle_page":
            self._subtitle_page = (self._subtitle_page + 1) % max(1, self._subtitle_pages)
            self._subtitle_page_at = time.monotonic()
        return False

    def _advance_sprite(self, mood: str, now: float):
        seq = self.frames.get_frames(mood)
        if mood != self._cur_mood:
            self._cur_mood = mood
            self._frame_idx = 0
            _, dur_ms = seq[0]
            self._frame_next_at = now + dur_ms / 1000.0
        elif now >= self._frame_next_at:
            self._frame_idx = (self._frame_idx + 1) % len(seq)
            _, dur_ms = seq[self._frame_idx]
            self._frame_next_at = now + dur_ms / 1000.0
        if self._frame_idx >= len(seq):
            self._frame_idx = 0
        return seq[self._frame_idx][0]

    def _draw_button(self, rect: tuple[int, int, int, int], label: str, fill, fg, border=None, scale: float = 0.72) -> None:
        _draw_box(self.canvas, rect, fill, border=border, border_w=2)
        x, y, w, h = rect
        _, th = _text_size(self.image, label, scale)
        ty = y + (h - th) // 2 - 2
        _draw_centered_text(self.canvas, self.image, x + w // 2, ty, label, fg, scale)

    def _draw_bubble(self, phrase: str, pressed: bool = False) -> None:
        c = self.c
        canvas = self.canvas
        fill = c["surface_press"] if pressed else c["surface"]
        _draw_box(canvas, RECT_BUBBLE, fill, border=c["border"], border_w=2)
        bx, by, bw, bh = RECT_BUBBLE
        max_tw = bw - 36
        chosen_scale = 0.56
        chosen_lines: list[str] = []
        for sc in (0.86, 0.72, 0.62, 0.56):
            lines = _wrap_text_all(self.image, phrase, max_tw, sc)
            lh = int(28 * sc) + 3
            if len(lines) * lh <= bh - 12:
                chosen_scale = sc
                chosen_lines = lines
                break
        if not chosen_lines:
            chosen_lines = _wrap_text_all(self.image, phrase, max_tw, 0.56)[:2]
        line_h = int(28 * chosen_scale) + 3
        total_h = len(chosen_lines) * line_h - 3
        yy = by + (bh - total_h) // 2 - 2
        for line in chosen_lines:
            _draw_centered_text(canvas, self.image, bx + bw // 2, yy, line, c["ink"], chosen_scale)
            yy += line_h

    def _draw_session_subtitle(self, text: str, now: float) -> None:
        c = self.c
        canvas = self.canvas
        rect = RECT_SESSION_BUBBLE
        _draw_box(canvas, rect, c["surface"], border=c["border"], border_w=2)
        bx, by, bw, bh = rect
        max_tw = bw - 36
        max_th = bh - 18
        display_text = (text or "").strip()

        if display_text != self._last_subtitle_key:
            self._last_subtitle_key = display_text
            self._subtitle_page = 0
            self._subtitle_page_at = now

        # Choose the largest readable scale where ALL lines fit without truncation
        chosen_scale = 0.56
        chosen_lines: list[str] = []
        fits = False
        for sc in (0.80, 0.68, 0.58, 0.54):
            lines = _wrap_text_all(self.image, display_text, max_tw, sc)
            lh = int(28 * sc) + 5
            if len(lines) * lh <= max_th:
                chosen_scale = sc
                chosen_lines = lines
                fits = True
                break

        if fits:
            self._subtitle_pages = 1
            page_lines = chosen_lines
            line_h = int(28 * chosen_scale) + 5
        else:
            chosen_scale = 0.56
            all_lines = _wrap_text_all(self.image, display_text, max_tw, chosen_scale)
            line_h = int(28 * chosen_scale) + 5
            per_page = max(1, max_th // line_h)
            pages = max(1, (len(all_lines) + per_page - 1) // per_page)
            self._subtitle_pages = pages
            if now - self._subtitle_page_at >= 3.2:
                self._subtitle_page = (self._subtitle_page + 1) % pages
                self._subtitle_page_at = now
            pidx = self._subtitle_page % pages
            page_lines = all_lines[pidx * per_page : (pidx + 1) * per_page]

        total_h = len(page_lines) * line_h - 5
        yy = by + (bh - total_h) // 2 - 2
        for line in page_lines:
            _draw_centered_text(canvas, self.image, bx + bw // 2, yy, line, c["ink"], chosen_scale)
            yy += line_h

        if self._subtitle_pages > 1:
            ind = f"{(self._subtitle_page % self._subtitle_pages) + 1}/{self._subtitle_pages}"
            iw, _ = _text_size(self.image, ind, 0.46)
            canvas.draw_string(bx + bw - iw - 12, by + bh - 20, ind, c["muted"], scale=0.46, wrap=False)

    def _pill_label(self, snap: dict[str, Any]) -> str:
        vol = int(snap.get("volume", 76))
        vol_txt = "静音" if vol == 0 else f"{vol}%"
        spd_lbl = snap.get("speed_label") or "正常"
        suffix = "*" if (snap.get("mode") == "session" and snap.get("speed_dirty_in_session")) else ""
        return f"{vol_txt} · {spd_lbl}{suffix}"

    def _draw_moku_stage(
        self,
        snap: dict[str, Any],
        now: float,
        stage_x: int = STAGE_X,
        stage_y: int = STAGE_Y,
        stage_w: int = STAGE_W,
        stage_h: int = STAGE_H,
    ) -> None:
        if self.moku3d.available:
            stage_img = self.moku3d.render_maix_image(
                self.image,
                snap,
                now=now,
                voice_level=float(snap.get("voice_level") or 0.0),
                width=stage_w,
                height=stage_h,
            )
            if stage_img is not None:
                self.canvas.draw_image(stage_x, stage_y, stage_img)
                return
        if self.frames is not None:
            sprite = self._advance_sprite(snap["mood"], now)
            self.canvas.draw_image(SPRITE_X, SPRITE_Y, sprite)

    def _render_desk(self, snap: dict[str, Any], now: float) -> None:
        c = self.c
        canvas = self.canvas
        canvas.draw_rect(0, 0, W, H, c["bg"], thickness=-1)

        # Top bar (5-state honest sync indicator)
        sync_status = str(snap.get("sync_status") or ("synced" if snap.get("server_synced") else "offline"))
        outbox_pending = int(snap.get("outbox_pending") or 0)
        if sync_status == "synced":
            dot_color = c["sage"]
            sync_tag = ""
        elif sync_status == "auth_error":
            dot_color = c["danger"]
            sync_tag = " · Token错"
        elif sync_status == "pending":
            dot_color = c["flame"]
            sync_tag = f" · 待同步{outbox_pending}"
        elif sync_status == "offline":
            dot_color = c["flame"]
            sync_tag = " · 离线"
        else:
            dot_color = c["muted"]
            sync_tag = ""
        canvas.draw_circle(24, 23, 7, dot_color, thickness=-1)
        mood = snap["mood"]
        fstatus = str(snap.get("flame_status") or "new")
        if fstatus == "melting":
            mood_zh = "融化中"
        elif fstatus == "dim" and mood in ("happy", "ok"):
            mood_zh = "犯困"
        else:
            mood_zh = MOOD_LABELS_ZH.get(mood, "在线")
        streak = snap["streak_days"]
        pending = snap["pending_count"]
        header_left = f"Moku · {mood_zh}  连胜{streak}天{sync_tag}"
        canvas.draw_string(38, 12, header_left, c["ink"], scale=0.58 if sync_tag else 0.60, wrap=False)

        pill_fill = c["surface_press"] if self._pressed_btn == "open_controls" else c["surface"]
        self._draw_button(RECT_CTRL_PILL_DESK, self._pill_label(snap), pill_fill, c["ink"], border=c["border"], scale=0.54)

        exit_fill = c["charcoal_press"] if self._pressed_btn == "exit" else c["surface"]
        self._draw_button(RECT_EXIT, "退出", exit_fill, c["danger"], border=c["border"], scale=0.56)

        # 3D Liquid Moku (or fallback PNG sprite)
        self._draw_moku_stage(snap, now)

        # Phrase bubble (reflect 24h/48h flame decay or silent 0dB ambient due-card breathing)
        desk_phrase = snap["phrase"] or ""
        if desk_phrase == "Tap for a quick flashcard":
            if fstatus == "melting":
                desk_phrase = "Feed me English!"
                self._ambient_card_id = ""
            elif fstatus == "dim":
                desk_phrase = "Miss our chat..."
                self._ambient_card_id = ""
            elif (now - self._ambient_desk_since) >= AMBIENT_CARD_INITIAL_DELAY_S:
                if self._ambient_card_rotated_at <= 0.0:
                    self._ambient_card_rotated_at = now
                elif AMBIENT_CARD_INTERVAL_S > 0 and (now - self._ambient_card_rotated_at) >= AMBIENT_CARD_INTERVAL_S:
                    self._ambient_card_step += 1
                    self._ambient_card_rotated_at = now
                ambient = self.state.pick_ambient_card(self._ambient_card_step)
                if ambient is not None:
                    self._ambient_card_id = str(ambient.get("id") or "")
                    term = str(ambient.get("term") or ambient.get("native") or "").strip()
                    zh = str(ambient.get("meaning_zh") or ambient.get("tip") or "").strip()
                    if len(zh) > 22:
                        zh = zh[:21].rstrip() + "…"
                    desk_phrase = f"{term} · {zh}" if (term and zh) else (term or desk_phrase)
                else:
                    self._ambient_card_id = ""
            else:
                self._ambient_card_id = ""
        else:
            self._ambient_card_id = ""
        self._draw_bubble(desk_phrase, pressed=(self._pressed_btn == "open_ambient_card"))

        # Bottom action buttons
        audio_fill = c["charcoal_press"] if self._pressed_btn == "audio" else c["charcoal"]
        omni_fill = c["charcoal_press"] if self._pressed_btn == "omni" else c["charcoal"]
        card_fill = c["flame_press"] if self._pressed_btn == "open_card" else c["flame"]

        self._draw_button(RECT_BTN_AUDIO, "语伴闲聊", audio_fill, c["white"], scale=0.72)
        self._draw_button(RECT_BTN_OMNI, "拍物开聊", omni_fill, c["white"], scale=0.72)
        self._draw_button(RECT_BTN_CARD, f"闪卡 ({pending})", card_fill, c["white"], scale=0.72)
        self._draw_card_capture_fx(now)

    def _load_cam_preview(self):
        try:
            if not CAM_PREVIEW_PATH.is_file():
                self._cam_preview_img = None
                self._cam_preview_mtime_ns = 0
                return None
            st = CAM_PREVIEW_PATH.stat()
            if st.st_size != CAM_PREVIEW_BYTES or (time.time() - st.st_mtime) > 3.0:
                return self._cam_preview_img if (time.time() - st.st_mtime) <= 3.0 else None
            if st.st_mtime_ns != self._cam_preview_mtime_ns or self._cam_preview_img is None:
                raw = CAM_PREVIEW_PATH.read_bytes()
                if len(raw) == CAM_PREVIEW_BYTES:
                    self._cam_preview_img = self.image.from_bytes(
                        CAM_VIEW_W,
                        CAM_VIEW_H,
                        self.image.Format.FMT_RGB888,
                        raw,
                    )
                    self._cam_preview_mtime_ns = st.st_mtime_ns
            return self._cam_preview_img
        except Exception:
            return None

    def _draw_omni_tablet(self, snap: dict[str, Any], now: float) -> None:
        c = self.c
        canvas = self.canvas
        tx, ty, tw, th = RECT_TABLET
        phase = snap.get("session_phase") or "connecting"
        voice = float(snap.get("voice_level") or 0.0)

        # Soft drop shadow on warm paper
        canvas.draw_rect(tx + 6, ty + 6, tw, th, c["border"], thickness=-1)

        # Outer tablet body with subtle active border pulse when speaking
        frame_border = c["sage"] if (phase == "active" and voice > 0.45) else c["ink"]
        _draw_box(canvas, RECT_TABLET, c["charcoal"], border=frame_border, border_w=3)
        # Tiny front webcam lens dot on top bezel
        canvas.draw_circle(tx + tw // 2, ty + 8, 3, c["muted"], thickness=-1)

        # Detect newly captured snapshot (user tap or AI look_at_camera)
        cur_snap_seq = int(snap.get("cam_snap_seq") or 0)
        if cur_snap_seq != self._last_cam_snap_seq:
            self._last_cam_snap_seq = cur_snap_seq
            src = str(snap.get("cam_snap_source") or "")
            nbytes = int(snap.get("cam_snap_bytes") or 0)
            if src in ("ai", "user"):
                kb = max(1, (nbytes + 512) // 1024) if nbytes > 0 else 0
                self._cam_snap_flash_at = now
                self._cam_snap_badge_kind = src
                prefix = "AI" if src == "ai" else "SNAP"
                self._cam_snap_badge_text = f"{prefix} {kb}KB" if kb > 0 else prefix

        snap_elapsed = now - self._cam_snap_flash_at
        show_snap_badge = (0.0 <= snap_elapsed < 3.5) and bool(self._cam_snap_badge_text)
        vision_busy = bool(snap.get("vision_busy"))

        # Inner live camera viewport
        cam_img = self._load_cam_preview()
        if cam_img is not None:
            canvas.draw_image(CAM_VIEW_X, CAM_VIEW_Y, cam_img)
            if 0.0 <= snap_elapsed < 0.25:
                canvas.draw_rect(CAM_VIEW_X, CAM_VIEW_Y, CAM_VIEW_W, CAM_VIEW_H, c["white"], thickness=3)
            elif vision_busy:
                canvas.draw_rect(CAM_VIEW_X, CAM_VIEW_Y, CAM_VIEW_W, CAM_VIEW_H, c["flame"], thickness=2)
            if vision_busy:
                dots = "." * (1 + (int(now * 3) % 3))
                busy_txt = f"识别中{dots}"
                tw_b, _ = _text_size(self.image, busy_txt, 0.44)
                bw_b = max(68, tw_b + 14)
                canvas.draw_rect(CAM_VIEW_X + 6, CAM_VIEW_Y + 6, bw_b, 18, c["flame"], thickness=-1)
                canvas.draw_string(CAM_VIEW_X + 13, CAM_VIEW_Y + 7, busy_txt, c["white"], scale=0.44, wrap=False)
            elif show_snap_badge:
                badge_bg = c["sage"] if self._cam_snap_badge_kind == "ai" else c["flame"]
                tw_b, _ = _text_size(self.image, self._cam_snap_badge_text, 0.44)
                bw_b = max(58, tw_b + 14)
                canvas.draw_rect(CAM_VIEW_X + 6, CAM_VIEW_Y + 6, bw_b, 18, badge_bg, thickness=-1)
                canvas.draw_string(CAM_VIEW_X + 13, CAM_VIEW_Y + 7, self._cam_snap_badge_text, c["white"], scale=0.44, wrap=False)
            else:
                # Idle local preview badge (no continuous AI streaming)
                canvas.draw_rect(CAM_VIEW_X + 6, CAM_VIEW_Y + 6, 86, 18, c["charcoal"], thickness=-1)
                canvas.draw_circle(CAM_VIEW_X + 15, CAM_VIEW_Y + 15, 4, c["sage"], thickness=-1)
                canvas.draw_string(CAM_VIEW_X + 23, CAM_VIEW_Y + 7, "CAM · TAP", c["white"], scale=0.42, wrap=False)
        else:
            slate = self.image.Color.from_rgb(36, 40, 48)
            _draw_box(canvas, (CAM_VIEW_X, CAM_VIEW_Y, CAM_VIEW_W, CAM_VIEW_H), slate, border=c["ink"], border_w=1)
            ring_r = 14 + int(3 * (1 + (int(now * 4) % 2)))
            canvas.draw_circle(CAM_VIEW_X + CAM_VIEW_W // 2, CAM_VIEW_Y + 58, ring_r, c["flame"], thickness=2)
            _draw_centered_text(canvas, self.image, CAM_VIEW_X + CAM_VIEW_W // 2, CAM_VIEW_Y + 90, "识别中..." if vision_busy else "镜头启动中...", c["white"], 0.56)
            _draw_centered_text(canvas, self.image, CAM_VIEW_X + CAM_VIEW_W // 2, CAM_VIEW_Y + 114, "Analyzing snapshot" if vision_busy else "Camera ready soon", c["muted"], 0.44)

    def _draw_sparkle(self, cx: int, cy: int, r: int, color, core_color=None) -> None:
        if r <= 1:
            return
        canvas = self.canvas
        x0, y0 = int(cx), int(cy)
        canvas.draw_line(x0 - r, y0, x0 + r, y0, color, thickness=2)
        canvas.draw_line(x0, y0 - r, x0, y0 + r, color, thickness=2)
        if core_color is not None and r >= 4:
            canvas.draw_circle(x0, y0, max(1, r // 3), core_color, thickness=-1)

    def _draw_card_capture_fx(self, now: float) -> None:
        """Cute cartoon pop-and-tuck animation when Moku captures a vocab/stuck card."""
        duration_s = 2.2
        elapsed = now - self._capture_anim_start
        if elapsed < 0.0 or elapsed >= duration_s:
            return
        c = self.c
        canvas = self.canvas

        # Base resting spot in upper-left safe zone (clear of Moku, Omni tablet, and subtitles)
        base_x, base_y = 48, 86
        base_w, base_h = 98, 66

        if elapsed < 0.45:
            # Phase 1: playful spring overshoot pop-in
            u = elapsed / 0.45
            scale = 0.25 + 0.87 * math.sin(min(1.0, u * 1.15) * math.pi * 0.5)
            if u > 0.72:
                scale = 1.12 - 0.12 * ((u - 0.72) / 0.28)
            cx = base_x + base_w // 2
            cy = base_y + base_h // 2 + int((1.0 - u) * 18)
            sparkle_r = int(4 + 6 * math.sin(u * math.pi))
        elif elapsed < 1.45:
            # Phase 2: gentle cartoon bobbing hold
            u = (elapsed - 0.45) / 1.0
            scale = 1.0 + 0.03 * math.sin(u * math.pi * 2.0)
            cx = base_x + base_w // 2
            cy = base_y + base_h // 2 + int(5.0 * math.sin(u * math.pi * 2.5))
            sparkle_r = int(5 + 3 * abs(math.sin(u * math.pi * 3.0)))
        else:
            # Phase 3: arc upward-left and tuck away with starburst puff
            u = (elapsed - 1.45) / 0.75
            ease = u * u
            scale = max(0.22, 1.0 - 0.78 * ease)
            cx = int((base_x + base_w // 2) * (1.0 - ease) + 28 * ease)
            cy = int((base_y + base_h // 2) * (1.0 - ease) + 52 * ease - 22 * math.sin(u * math.pi))
            sparkle_r = int(6 * (1.0 - u))

        # Final starburst puff after card tucks into corner
        if elapsed >= 1.95:
            pu = (elapsed - 1.95) / 0.25
            pr = int(6 + 16 * pu)
            dot_r = max(1, int(4 * (1.0 - pu)))
            for dx, dy, col in ((-pr, -4, c["gold"]), (pr, -6, c["flame"]), (-6, pr, c["flame"]), (8, pr - 2, c["gold"])):
                canvas.draw_circle(28 + dx, 52 + dy, dot_r, col, thickness=-1)
            if elapsed >= 2.08:
                return

        w = max(24, int(base_w * scale))
        h = max(18, int(base_h * scale))
        x = max(8, cx - w // 2)
        y = max(46, cy - h // 2)

        # Offset drop shadow + cream cartoon card body + deep ink outline
        sh = max(2, int(4 * scale))
        canvas.draw_rect(x + sh, y + sh, w, h, c["border"], thickness=-1)
        _draw_box(canvas, (x, y, w, h), c["card"], border=c["ink"], border_w=2)

        # Flame-orange top ribbon bar
        rib_h = max(5, int(14 * scale))
        canvas.draw_rect(x + 2, y + 2, max(1, w - 4), rib_h, c["flame"], thickness=-1)

        # Cute mini face on the card (eyes + happy smile) when large enough
        if scale >= 0.55:
            ex_off = int(14 * scale)
            ey = y + rib_h + int(16 * scale)
            eye_r = max(2, int(3 * scale))
            canvas.draw_circle(cx - ex_off, ey, eye_r, c["ink"], thickness=-1)
            canvas.draw_circle(cx + ex_off, ey, eye_r, c["ink"], thickness=-1)
            # Rosy blush dots
            bl_r = max(1, int(2 * scale))
            canvas.draw_circle(cx - ex_off - int(8 * scale), ey + int(5 * scale), bl_r, c["flame_soft"], thickness=-1)
            canvas.draw_circle(cx + ex_off + int(8 * scale), ey + int(5 * scale), bl_r, c["flame_soft"], thickness=-1)
            # Tiny smiling line
            sy = ey + int(8 * scale)
            canvas.draw_line(cx - int(6 * scale), sy, cx, sy + int(3 * scale), c["ink"], thickness=2)
            canvas.draw_line(cx, sy + int(3 * scale), cx + int(6 * scale), sy, c["ink"], thickness=2)
            # Decorative mini text line at bottom of card
            ly = y + h - int(11 * scale)
            lw = int(w * 0.52)
            canvas.draw_line(cx - lw // 2, ly, cx + lw // 2, ly, c["border"], thickness=2)

            # Floating cartoon "+1" badge on upper-right corner of the card
            bx, by, bw, bh = x + w - 26, max(44, y - 10), 34, 19
            _draw_box(canvas, (bx, by, bw, bh), c["flame"], border=c["ink"], border_w=2)
            canvas.draw_string(bx + 6, by + 2, "+1", c["white"], scale=0.46, wrap=False)

        # Twinkling 4-point cartoon sparkles around the card
        if sparkle_r > 2:
            self._draw_sparkle(x - 10, y + 6, sparkle_r, c["gold"], c["white"])
            self._draw_sparkle(x + w + 12, y + h - 10, max(2, sparkle_r - 1), c["flame"], c["gold"])
            self._draw_sparkle(x + 12, y + h + 10, max(2, sparkle_r - 2), c["gold"], None)
            self._draw_sparkle(x + w + 6, y - 8, max(2, sparkle_r - 2), c["gold"], None)

    def _render_session(self, snap: dict[str, Any], now: float) -> None:
        c = self.c
        canvas = self.canvas
        canvas.draw_rect(0, 0, W, H, c["bg"], thickness=-1)

        smode = snap.get("session_mode") or "audio"
        is_omni = (smode == "omni")
        phase = snap.get("session_phase") or "connecting"
        elapsed = _format_elapsed(snap.get("session_elapsed_s") or 0.0)
        if is_omni and phase == "active":
            dot_color = c["danger"] if (int(now * 2.5) % 2 == 0) else c["flame"]
        else:
            dot_color = c["sage"] if phase == "active" else c["flame"]
        canvas.draw_circle(24, 23, 7, dot_color, thickness=-1)

        practice_card = snap.get("practice_card")
        if isinstance(practice_card, dict) and practice_card.get("term"):
            pt = str(practice_card.get("term") or "")
            short_pt = pt if len(pt) <= 14 else pt[:12].rstrip() + "…"
            mode_label = f"词卡复盘 · {short_pt}" if phase == "active" else f"连接词卡 · {short_pt}"
        elif phase == "active":
            mode_label = "拍物开聊" if is_omni else "语伴对话中"
        else:
            mode_label = "拍物连接中..." if is_omni else "语伴连接中..."
        canvas.draw_string(38, 12, f"{mode_label}  {elapsed}", c["ink"], scale=0.60, wrap=False)

        pill_fill = c["surface_press"] if self._pressed_btn == "open_controls" else c["surface"]
        self._draw_button(RECT_CTRL_PILL_SESSION, self._pill_label(snap), pill_fill, c["ink"], border=c["border"], scale=0.54)

        if is_omni:
            # Sideways 3D Moku on the left holding the live-camera tablet on the right
            self._draw_moku_stage(
                snap,
                now,
                stage_x=OMNI_STAGE_X,
                stage_y=OMNI_STAGE_Y,
                stage_w=OMNI_STAGE_W,
                stage_h=OMNI_STAGE_H,
            )
            self._draw_omni_tablet(snap, now)
        else:
            # Centered 3D Liquid Moku for Audio mode
            self._draw_moku_stage(
                snap,
                now,
                stage_x=SESSION_STAGE_X,
                stage_y=SESSION_STAGE_Y,
                stage_w=SESSION_STAGE_W,
                stage_h=SESSION_STAGE_H,
            )

        # Full-text speech subtitle card (auto-scales & auto-pages; never truncates)
        subtitle = snap.get("spoken_text") or snap.get("phrase") or ""
        self._draw_session_subtitle(subtitle, now)

        # Bottom hint + prominent Stop button
        if phase == "active":
            if isinstance(practice_card, dict) and practice_card.get("term"):
                hint = "正在复盘上次情境 · 拖转/戳戳 Moku"
            else:
                hint = "点画面截帧 · 开口让 Moku 看" if is_omni else "拖转/戳戳 Moku · 说中文会生气"
        else:
            hint = "正在连接 MiniCPM-o 5..."
        canvas.draw_string(24, 420, hint, c["muted"], scale=0.52 if is_omni else 0.60, wrap=False)

        stop_fill = c["danger_press"] if self._pressed_btn == "stop_session" else c["danger"]
        self._draw_button(RECT_BTN_STOP_SESSION, "结束对话", stop_fill, c["white"], scale=0.80)

        # Cute cartoon capture FX overlay (NO extra button — 100% voice-driven)
        self._draw_card_capture_fx(now)

    def _render_controls(self, snap: dict[str, Any]) -> None:
        c = self.c
        canvas = self.canvas
        canvas.draw_rect(0, 0, W, H, c["bg"], thickness=-1)

        in_session = snap.get("mode") == "session"
        vol = int(snap.get("volume", 76))
        speed = str(snap.get("speed") or "normal")
        dirty = bool(snap.get("speed_dirty_in_session"))

        canvas.draw_circle(24, 23, 7, c["flame"], thickness=-1)
        canvas.draw_string(38, 12, "声音与语速", c["ink"], scale=0.64, wrap=False)

        back_fill = c["surface_press"] if self._pressed_btn == "ctrl_close" else c["surface"]
        self._draw_button(RECT_BACK, "返回", back_fill, c["ink"], border=c["border"], scale=0.58)

        # Card body
        cx, cy, cw, ch = RECT_CARD_BOX
        center_x = cx + cw // 2
        _draw_box(canvas, RECT_CARD_BOX, c["card"], border=c["border"], border_w=2)

        # Volume section
        canvas.draw_string(cx + 24, cy + 16, "音量", c["ink"], scale=0.64, wrap=False)
        vol_hint = "通话中实时生效 · 英文语音可调" if in_session else "双向同步系统音量"
        vhw, _ = _text_size(self.image, vol_hint, 0.52)
        canvas.draw_string(cx + cw - vhw - 24, cy + 20, vol_hint, c["muted"], scale=0.52, wrap=False)

        minus_fill = c["surface_press"] if self._pressed_btn == "vol_minus" else c["surface"]
        plus_fill = c["surface_press"] if self._pressed_btn == "vol_plus" else c["surface"]
        self._draw_button(RECT_VOL_MINUS, "-", minus_fill, c["ink"], border=c["border"], scale=1.15)
        self._draw_button(RECT_VOL_PLUS, "+", plus_fill, c["ink"], border=c["border"], scale=1.15)

        vol_txt = "静音" if vol == 0 else f"{vol}%"
        vol_col = c["danger"] if vol == 0 else c["ink"]
        _draw_centered_text(canvas, self.image, center_x, cy + 56, vol_txt, vol_col, 1.05)

        # 5-segment volume bar
        thresholds = (20, 40, 60, 80, 95)
        seg_w, seg_h, seg_gap = 58, 12, 10
        bar_total = len(thresholds) * seg_w + (len(thresholds) - 1) * seg_gap
        bar_x0 = center_x - bar_total // 2
        bar_y = cy + 104
        for idx, th in enumerate(thresholds):
            sx = bar_x0 + idx * (seg_w + seg_gap)
            seg_color = c["flame"] if vol >= th else c["surface"]
            _draw_box(canvas, (sx, bar_y, seg_w, seg_h), seg_color, border=c["border"], border_w=1)

        # Divider
        div_y = cy + 146
        canvas.draw_line(cx + 24, div_y, cx + cw - 24, div_y, c["border"], thickness=2)

        # Speed section
        canvas.draw_string(cx + 24, div_y + 14, "语速", c["ink"], scale=0.64, wrap=False)
        if in_session and dirty:
            spd_hint = '待同步 · 英文说 "Speak slower" 立即生效'
        elif in_session:
            spd_hint = '已同步 · 英文说 "Speak slower" 可直调'
        else:
            spd_hint = "开聊时自动注入人设节奏"
        shw, _ = _text_size(self.image, spd_hint, 0.50)
        canvas.draw_string(cx + cw - shw - 24, div_y + 18, spd_hint, c["flame"] if (in_session and dirty) else c["muted"], scale=0.50, wrap=False)

        for key, rect in (("slow", RECT_SPD_SLOW), ("normal", RECT_SPD_NORMAL), ("fast", RECT_SPD_FAST)):
            selected = (key == speed)
            pressed = (self._pressed_btn == f"spd_{key}")
            if selected:
                fill = c["charcoal_press"] if pressed else c["charcoal"]
                fg = c["white"]
                brd = None
            else:
                fill = c["surface_press"] if pressed else c["surface"]
                fg = c["ink"]
                brd = c["border"]
            label = f"{SPEED_LABELS[key]} {SPEED_TAGS[key]}"
            self._draw_button(rect, label, fill, fg, border=brd, scale=0.68)

        desc = SPEED_DESCS.get(speed, "")
        if in_session and dirty:
            desc = "待同步：下次互动自动带入，或点左下重连立即生效"
        _draw_centered_text(canvas, self.image, center_x, cy + 282, desc, c["muted"], 0.56)

        # Bottom action buttons
        if in_session and dirty:
            left_fill = c["flame_press"] if self._pressed_btn == "ctrl_left" else c["flame"]
            self._draw_button(RECT_CTRL_LEFT, "重连生效", left_fill, c["white"], scale=0.74)
        else:
            mute_lbl = "恢复音量" if vol == 0 else "一键静音"
            left_fill = c["surface_press"] if self._pressed_btn == "ctrl_left" else c["surface"]
            self._draw_button(RECT_CTRL_LEFT, mute_lbl, left_fill, c["ink"], border=c["border"], scale=0.72)

        done_lbl = "返回对话" if in_session else "完成"
        done_fill = c["charcoal_press"] if self._pressed_btn == "ctrl_close" else c["charcoal"]
        self._draw_button(RECT_CTRL_DONE, done_lbl, done_fill, c["white"], scale=0.78)

    def _render_card_surface(self, card: dict[str, Any]):
        _, _, cw, ch = RECT_CARD_BOX
        key = (
            card.get("id"),
            card.get("kind"),
            card.get("term"),
            card.get("meaning_zh"),
            card.get("context"),
            card.get("chinglish"),
            card.get("native"),
            card.get("tip"),
            bool(card.get("mastered")),
            int(card.get("review_stage") or 0),
            str(card.get("next_review_at") or ""),
            bool(card.get("is_due", True)),
            int(card.get("total") or 0),
        )
        if key in self._card_img_cache:
            self._card_img_cache.move_to_end(key)
            return self._card_img_cache[key]

        c = self.c
        surf = self.image.Image(cw, ch, self.image.Format.FMT_RGB888)
        center_x = cw // 2
        _draw_box(surf, (0, 0, cw, ch), c["card"], border=c["border"], border_w=2)

        kind = str(card.get("kind") or "chinglish")
        if kind in ("vocab", "stuck"):
            badge_txt = "最近聊天生词" if kind == "vocab" else "上次卡壳表达"
            badge_col = c["flame"] if kind == "vocab" else c["charcoal"]
            _draw_box(surf, (center_x - 84, 16, 168, 28), c["flame_soft"] if kind == "vocab" else c["surface"], border=badge_col, border_w=1)
            _draw_centered_text(surf, self.image, center_x, 20, badge_txt, badge_col, 0.54)

            term_text = str(card.get("term") or card.get("native") or "")
            t_scale = 1.18
            if _text_size(self.image, term_text, t_scale)[0] > cw - 52:
                t_scale = 0.98
            if _text_size(self.image, term_text, t_scale)[0] > cw - 52:
                t_scale = 0.84
            t_lines = _wrap_text(self.image, term_text, cw - 52, t_scale, max_lines=2)
            ty = 68 if len(t_lines) == 1 else 54
            for line in t_lines:
                _draw_centered_text(surf, self.image, center_x, ty, line, c["ink"], t_scale)
                ty += int(30 * t_scale) + 8

            zh_text = str(card.get("meaning_zh") or card.get("tip") or "")
            zh_lines = _wrap_text(self.image, zh_text, cw - 56, 0.78, max_lines=2)
            zy = 132 if len(t_lines) == 1 else 138
            for line in zh_lines:
                _draw_centered_text(surf, self.image, center_x, zy, line, c["flame"], 0.78)
                zy += 28

            div_y = 196
            surf.draw_line(42, div_y, cw - 42, div_y, c["border"], thickness=2)

            _draw_centered_text(surf, self.image, center_x, div_y + 12, "上次聊天情境", c["muted"], 0.50)
            ctx_text = str(card.get("context") or card.get("chinglish") or "")
            ctx_quoted = f"“{ctx_text}”" if ctx_text and not ctx_text.startswith(("“", '"')) else ctx_text
            ctx_lines = _wrap_text(self.image, ctx_quoted, cw - 56, 0.62, max_lines=2)
            qy = div_y + 38
            for line in ctx_lines:
                _draw_centered_text(surf, self.image, center_x, qy, line, c["ink"], 0.62)
                qy += 23
        else:
            _draw_centered_text(surf, self.image, center_x, 18, "少说中式表达 (Chinglish)", c["muted"], 0.56)
            ch_lines = _wrap_text(self.image, card["chinglish"], cw - 52, 0.78, max_lines=2)
            yy = 52
            for line in ch_lines:
                _draw_centered_text(surf, self.image, center_x, yy, line, c["muted"], 0.78)
                yy += 28

            div_y = 122
            surf.draw_line(42, div_y, cw - 42, div_y, c["border"], thickness=2)

            _draw_centered_text(surf, self.image, center_x, div_y + 14, "地道说法 (Native)", c["flame"], 0.58)
            native_text = card["native"]
            n_scale = 1.06
            if _text_size(self.image, native_text, n_scale)[0] > cw - 48:
                n_scale = 0.92
            n_lines = _wrap_text(self.image, native_text, cw - 48, n_scale, max_lines=2)
            ny = div_y + 52 if len(n_lines) == 1 else div_y + 42
            for line in n_lines:
                _draw_centered_text(surf, self.image, center_x, ny, line, c["ink"], n_scale)
                ny += int(30 * n_scale) + 8

            tip_lines = _wrap_text(self.image, card["tip"], cw - 60, 0.64, max_lines=2)
            ty = ch - 52 - len(tip_lines) * 23
            for line in tip_lines:
                _draw_centered_text(surf, self.image, center_x, ty, line, c["muted"], 0.64)
                ty += 23

        r_stage = int(card.get("review_stage") or 0)
        next_rev = str(card.get("next_review_at") or "")
        is_due = bool(card.get("is_due", True))
        if next_rev and not is_due:
            hint = f"巩固中 ({r_stage}/3) · {next_rev} 复查"
        elif r_stage > 0 and is_due:
            hint = f"复习第 {r_stage}/3 轮 · ◂ 左右滑动切换 ▸" if int(card.get("total") or 0) > 1 else f"复习第 {r_stage}/3 轮 · 点「聊这个」练习"
        else:
            hint = "◂ 左右滑动切换卡片 ▸" if int(card.get("total") or 0) > 1 else "点下方「聊这个」和 Moku 练习"
        _draw_centered_text(surf, self.image, center_x, ch - 28, hint, c["muted"], 0.48)

        self._card_img_cache[key] = surf
        while len(self._card_img_cache) > 4:
            self._card_img_cache.popitem(last=False)
        return surf

    def _blit_card_clipped(self, card_img, draw_x: int, draw_y: int) -> None:
        _, _, cw, ch = RECT_CARD_BOX
        vis_x0 = max(0, draw_x)
        vis_x1 = min(W, draw_x + cw)
        if vis_x1 <= vis_x0:
            return
        src_x = vis_x0 - draw_x
        src_w = vis_x1 - vis_x0
        if src_x == 0 and src_w == cw:
            self.canvas.draw_image(vis_x0, draw_y, card_img)
        else:
            self.canvas.draw_image(vis_x0, draw_y, card_img.crop(src_x, 0, src_w, ch))

    def _render_flashcard(self, snap: dict[str, Any], now: float | None = None) -> None:
        c = self.c
        canvas = self.canvas
        canvas.draw_rect(0, 0, W, H, c["bg"], thickness=-1)

        card = self.state.current_flashcard()
        total = int(card.get("total") or 0)
        canvas.draw_circle(24, 23, 7, c["flame"], thickness=-1)
        header = f"闪卡 {card['index']}/{total}   已掌握 {card['mastered_count']}"
        canvas.draw_string(38, 12, header, c["ink"], scale=0.60, wrap=False)

        if total > 0:
            arch_fill = c["surface_press"] if self._pressed_btn == "archive" else c["surface"]
            self._draw_button(RECT_BTN_ARCHIVE, "归档", arch_fill, c["muted"], border=c["border"], scale=0.56)

        back_fill = c["surface_press"] if self._pressed_btn == "back" else c["surface"]
        self._draw_button(RECT_BACK, "返回", back_fill, c["ink"], border=c["border"], scale=0.58)

        cx, cy, cw, ch = RECT_CARD_BOX
        cur_now = time.monotonic() if now is None else now
        offset_x = int(round(self._card_swipe.tick(cur_now)))

        if total == 0:
            _draw_box(canvas, RECT_CARD_BOX, c["card"], border=c["border"], border_w=2)
            _draw_centered_text(canvas, self.image, cx + cw // 2, cy + 122, "当前闪卡已全部归档", c["ink"], 0.84)
            _draw_centered_text(canvas, self.image, cx + cw // 2, cy + 174, "和 Moku 聊几句就会自动收集新词卡", c["muted"], 0.58)
        else:
            if total > 1:
                left_x = cx + offset_x - CARD_STRIDE
                if left_x + cw > 0 and left_x < W:
                    self._blit_card_clipped(self._render_card_surface(self.state.peek_flashcard(-1)), left_x, cy)
                right_x = cx + offset_x + CARD_STRIDE
                if right_x + cw > 0 and right_x < W:
                    self._blit_card_clipped(self._render_card_surface(self.state.peek_flashcard(1)), right_x, cy)

            cur_x = cx + offset_x
            if cur_x + cw > 0 and cur_x < W:
                self._blit_card_clipped(self._render_card_surface(card), cur_x, cy)

        if self._card_toast_text and cur_now < self._card_toast_until:
            tw_t, _ = _text_size(self.image, self._card_toast_text, 0.56)
            bw_t = min(W - 40, max(168, tw_t + 32))
            bx_t = (W - bw_t) // 2
            toast_bg = c["charcoal"] if self._card_toast_text.startswith("已归档") else c["sage"]
            _draw_box(canvas, (bx_t, cy + 12, bw_t, 34), toast_bg, border=c["ink"], border_w=2)
            _draw_centered_text(canvas, self.image, W // 2, cy + 18, self._card_toast_text, c["white"], 0.56)

        chat_fill = c["flame_press"] if self._pressed_btn == "chat_card" else c["flame"]
        master_fill = c["sage_press"] if self._pressed_btn == "master" else c["sage"]
        next_fill = c["surface_press"] if self._pressed_btn == "next" else c["surface"]
        self._draw_button(RECT_BTN_CHAT_CARD, "聊这个", chat_fill, c["white"], scale=0.78)
        self._draw_button(RECT_BTN_MASTER, "记住了", master_fill, c["white"], scale=0.76)
        self._draw_button(RECT_BTN_NEXT, "下一张", next_fill, c["ink"], border=c["border"], scale=0.76)

    def run(self) -> int:
        escape_launcher_cgroup()
        signal.signal(signal.SIGTERM, self._request_stop)
        signal.signal(signal.SIGINT, self._request_stop)
        write_busy()
        self.bridge.start()
        print(f"[moku] bridge listening on http://{self.bridge.address[0]}:{self.bridge.address[1]}", flush=True)

        # Non-blocking background sync worker with exponential backoff
        if self.server_client.configured:
            threading.Thread(target=self._sync_loop, name="moku-sync", daemon=True).start()

        target_dt = 0.040  # ~25 FPS ceiling for smooth 3D liquid Moku
        fps_win_start = time.monotonic()
        fps_win_frames = 0

        try:
            while not self._stop_requested and not self.app.need_exit():
                t0 = time.monotonic()
                self.state.tick(t0)

                x, y, pressed = self.ts.read()
                snap_cur = self.state.snapshot()
                cur_poke_seq = int(snap_cur.get("poke_seq") or 0)
                if cur_poke_seq != self._last_poke_seq:
                    self._last_poke_seq = cur_poke_seq
                    self.moku3d.on_poke(t0)

                cur_pet_seq = int(snap_cur.get("pet_seq") or 0)
                if cur_pet_seq != self._last_pet_seq:
                    self._last_pet_seq = cur_pet_seq
                    self.moku3d.on_pet(t0)

                cur_shake_seq = int(snap_cur.get("shake_seq") or 0)
                if cur_shake_seq != self._last_shake_seq:
                    self._last_shake_seq = cur_shake_seq
                    self.moku3d.on_shake(t0)

                cur_cap_seq = int(snap_cur.get("card_capture_seq") or 0)
                if cur_cap_seq != self._last_capture_seq:
                    self._last_capture_seq = cur_cap_seq
                    self._capture_anim_start = t0
                    self._capture_anim_term = str(snap_cur.get("card_capture_term") or "")
                    self.moku3d.note_activity(t0)
                    if hasattr(self.moku3d, "_shear_vel"):
                        self.moku3d._shear_vel += 4.5

                mode_cur = snap_cur["mode"]
                if self._prev_mode == "session" and mode_cur != "session":
                    self._sync_wakeup.set()
                if mode_cur == "desk" and self._prev_mode != "desk":
                    self._ambient_desk_since = t0
                    self._ambient_card_rotated_at = 0.0
                self._prev_mode = mode_cur
                ctrl_open = bool(snap_cur.get("controls_open", False))
                on_stage_view = (not ctrl_open) and (mode_cur in ("desk", "session"))
                on_flashcard_view = (not ctrl_open) and (mode_cur == "flashcard")
                if not on_flashcard_view and (
                    self._card_swipe.dragging
                    or self._card_swipe.offset_x != 0.0
                    or self._card_swipe.vel_x != 0.0
                ):
                    self._card_swipe.reset()
                if mode_cur == "session":
                    stage_rect = RECT_OMNI_STAGE if snap_cur.get("session_mode") == "omni" else RECT_SESSION_STAGE
                else:
                    stage_rect = RECT_STAGE

                state_mutated = False
                if pressed:
                    self._backlight.restore()
                    if not self._was_pressed:
                        self._was_pressed = True
                        self._press_pos = (x, y)
                        btn = self._hit_button(
                            x,
                            y,
                            mode_cur,
                            ctrl_open,
                            session_mode=str(snap_cur.get("session_mode") or ""),
                        )
                        if btn is not None:
                            self._pressed_btn = btn
                            self._stage_touch = False
                        elif on_stage_view and in_rect(x, y, stage_rect):
                            self._pressed_btn = None
                            self._stage_touch = True
                            self._stage_moved = 0.0
                            self._stage_last = (x, y)
                        elif on_flashcard_view and in_rect(x, y, RECT_CARD_BOX):
                            self._pressed_btn = None
                            self._stage_touch = False
                            self._card_swipe.on_down(
                                x,
                                y,
                                t0,
                                can_swipe=(int(snap_cur.get("cards_total") or 0) > 1),
                            )
                        else:
                            self._pressed_btn = None
                            self._stage_touch = False
                    elif self._stage_touch:
                        dx = x - self._stage_last[0]
                        dy = y - self._stage_last[1]
                        self._stage_last = (x, y)
                        self._stage_moved += (dx * dx + dy * dy) ** 0.5
                        if self._stage_moved > 14.0:
                            self.moku3d.on_drag(dx, dy, t0)
                    elif self._card_swipe.dragging:
                        self._card_swipe.on_move(x, y, t0)
                elif self._was_pressed:
                    self._was_pressed = False
                    if self._stage_touch:
                        self._stage_touch = False
                        if self._stage_moved <= 14.0:
                            self.moku3d.on_poke(t0)
                        else:
                            self.moku3d.on_release(t0)
                    elif self._card_swipe.dragging:
                        step = self._card_swipe.on_up(t0)
                        if step > 0:
                            self.state.next_flashcard()
                            self.moku3d.note_activity(t0)
                            state_mutated = True
                        elif step < 0:
                            self.state.prev_flashcard()
                            self.moku3d.note_activity(t0)
                            state_mutated = True
                    else:
                        btn = self._pressed_btn
                        self._pressed_btn = None
                        if btn is not None:
                            self.moku3d.note_activity(t0)
                            if self._handle_button_release(btn):
                                break
                            state_mutated = True

                snap = self.state.snapshot() if state_mutated else snap_cur
                if snap.get("controls_open"):
                    self._render_controls(snap)
                elif snap["mode"] == "flashcard":
                    self._render_flashcard(snap, t0)
                elif snap["mode"] == "session":
                    self._render_session(snap, t0)
                else:
                    self._render_desk(snap, t0)

                self.disp.show(self.canvas, self.image.Fit.FIT_CONTAIN)

                fps_win_frames += 1
                now = time.monotonic()
                elapsed_win = now - fps_win_start
                if elapsed_win >= 1.0:
                    self.state.record_frame_fps(fps_win_frames / elapsed_win)
                    fps_win_start = now
                    fps_win_frames = 0

                is_desk_sleeping = (
                    snap.get("mode") == "desk"
                    and not snap.get("controls_open")
                    and not pressed
                    and self.moku3d.available
                    and self.moku3d._last_state == ST_SLEEPING
                )
                self._backlight.update(sleeping=is_desk_sleeping, now=now)

                if snap.get("mode") == "session":
                    frame_dt = 0.075 if snap.get("session_mode") == "omni" else 0.055
                elif snap.get("controls_open") and not pressed:
                    # Static settings overlay: drop to ~8 FPS to cut idle CPU heat
                    frame_dt = 0.125
                elif (
                    snap.get("mode") == "flashcard"
                    and not pressed
                    and not self._card_swipe.is_animating()
                    and not (self._card_toast_text and now < self._card_toast_until)
                ):
                    # Static flashcard page when idle: ~8 FPS
                    frame_dt = 0.125
                elif is_desk_sleeping:
                    # Drop to ~8 FPS while sleeping/melting on desk to cut idle CPU heat
                    frame_dt = 0.125
                else:
                    frame_dt = target_dt
                sleep_s = frame_dt - (now - t0)
                if sleep_s > 0.002:
                    time.sleep(sleep_s)
            return 0
        except Exception:
            traceback.print_exc()
            return 1
        finally:
            self._backlight.restore()
            self._stop_event.set()
            self._sync_wakeup.set()
            self.o5_runner.stop()
            self.bridge.stop()
            clear_busy()
            ensure_launcher_running()
            print("[moku] exited cleanly", flush=True)


def run_selfcheck() -> int:
    """Headless self-check: validates frames, font, O5 binary discovery, and HTTP bridge."""
    ok = True
    print("=== MOKU ENGLISH MVP SELFCHECK ===")

    if not MANIFEST_PATH.exists():
        print(f"[FAIL] missing manifest: {MANIFEST_PATH}")
        return 1
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    moods = manifest.get("moods", {})
    missing_moods = [m for m in VALID_MOODS if m not in moods]
    missing_files = 0
    total_files = 0
    for mood in VALID_MOODS:
        for entry in moods.get(mood, {}).get("frames", []):
            total_files += 1
            if not (FRAMES_DIR / entry["file"]).exists():
                missing_files += 1
    if missing_moods or missing_files or total_files == 0:
        print(f"[FAIL] frames missing_moods={missing_moods} missing_files={missing_files} total={total_files}")
        ok = False
    else:
        print(f"[PASS] frames: {len(VALID_MOODS)} moods, {total_files} PNG files verified")

    font_ok = Path(FONT_PATH).exists()
    print(f"[{'PASS' if font_ok else 'WARN'}] font ({FONT_PATH}): {font_ok}")

    ctrl = Moku3DController(STAGE_W, STAGE_H)
    if ctrl.available and ctrl.renderer is not None:
        t0 = time.monotonic()
        params = ctrl.build_params({"mood": "happy", "mode": "desk", "mood_updated_at": 1.0}, now=t0)
        buf = ctrl.renderer.render_bytes(params)
        dt_ms = (time.monotonic() - t0) * 1000.0
        ok3d = len(buf) == STAGE_W * STAGE_H * 3
        print(f"[{'PASS' if ok3d else 'FAIL'}] moku3d native engine: {STAGE_W}x{STAGE_H} RGB888 in {dt_ms:.1f}ms")
        if not ok3d:
            ok = False
    else:
        print("[WARN] moku3d native engine unavailable; will fall back to PNG FrameCache")

    from o5_runner import find_o5_harness_dir
    hdir = find_o5_harness_dir()
    print(f"[{'PASS' if hdir else 'WARN'}] o5-harness-rs executable dir: {hdir}")

    state = MokuState()
    bridge = MokuBridgeServer(state, host="127.0.0.1", port=0, quiet=True)
    bridge.start()
    try:
        base = f"http://{bridge.address[0]}:{bridge.address[1]}"
        with urllib.request.urlopen(f"{base}/health", timeout=3) as resp:
            health = json.loads(resp.read().decode("utf-8"))
        assert health.get("ok") is True

        req = urllib.request.Request(
            f"{base}/tools/set_moku_mood",
            data=json.dumps({"mood": "cheer", "phrase": "Selfcheck OK!"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=3) as resp:
            res = json.loads(resp.read().decode("utf-8"))
        assert res.get("ok") is True and res.get("mood") == "cheer"
        print(f"[PASS] bridge round-trip: {res}")
    except Exception as exc:
        print(f"[FAIL] bridge round-trip: {exc}")
        ok = False
    finally:
        bridge.stop()

    return 0 if ok else 1


if __name__ == "__main__":
    if "--selfcheck" in sys.argv:
        sys.exit(run_selfcheck())
    sys.exit(MokuDeviceApp().run())
