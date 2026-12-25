#!/usr/bin/env python3
"""Local Python Web Studio for live-previewing and debugging 3D Liquid Moku states & motions.

Zero heavy dependencies: Python stdlib + Pillow + native libmoku3d.
Usage:
    python3 tools/moku_studio.py --host 127.0.0.1 --port 18799
"""
from __future__ import annotations

import argparse
import io
import json
import math
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from PIL import Image, ImageDraw, ImageFont

REPO_ROOT = Path(__file__).resolve().parent.parent
APP_DIR = REPO_ROOT / "device" / "app"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from moku3d_view import (
    FLAG_HOLD_TABLET,
    FRONT_PITCH,
    FRONT_YAW,
    FX_CURIOUS,
    FX_SPECS,
    FX_VIDEO_CALL,
    IDLE_TO_SLEEPY_S,
    MOKU3D_DIR,
    MOOD_SPECS,
    MOOD_TO_3D,
    OMNI_PITCH,
    OMNI_YAW,
    STATE_SPECS,
    ST_IDLE,
    ST_LISTENING,
    ST_WORKING,
    _default_lib_name,
    ensure_library,
)
from state import DEFAULT_MOOD_PHRASES, normalize_mood

STAGE_W, STAGE_H = 300, 260
DEV_W, DEV_H = 640, 480

BG_PAPER = (250, 246, 238)
SURFACE = (242, 235, 223)
CARD = (255, 253, 248)
BORDER = (216, 206, 192)
INK = (24, 25, 28)
MUTED = (108, 104, 98)
CHARCOAL = (47, 50, 56)
FLAME = (226, 98, 54)
FLAME_SOFT = (249, 230, 223)
SAGE = (54, 148, 102)
DANGER = (194, 72, 68)
GOLD = (242, 184, 64)
WHITE = (255, 253, 249)

SCENE_PRESETS: list[dict[str, Any]] = [
    {"id": "desk",         "label": "工位 Desk",        "desc": "静音待机，12s 后穿插微动作，45s 入睡"},
    {"id": "audio_listen", "label": "Audio 聆听中",     "desc": "右耳拉长变雷达耳 + 青色声波圈"},
    {"id": "audio_speak",  "label": "Audio 说话中",     "desc": "自动波形驱动嘴型开合 + 手势点头"},
    {"id": "omni_live",    "label": "Omni 视频看物",    "desc": "侧身朝右托住实时镜头平板"},
    {"id": "omni_curious", "label": "Omni 凑近打量",    "desc": "举平板时探身好奇 + 感叹号"},
    {"id": "working_note", "label": "全息键盘记笔记",   "desc": "召出 HoloKbd 交替敲击"},
    {"id": "melt_48h",     "label": "48h 魂火濒灭",     "desc": "液态融化软塌 + 胸口魂火微弱闪烁"},
    {"id": "connecting",   "label": "建连起床过渡",     "desc": "Sleepy 揉眼 -> 醒来伸懒腰"},
]

_FONT_CACHE: dict[int, ImageFont.ImageFont | ImageFont.FreeTypeFont] = {}


def _load_font(size: int) -> ImageFont.ImageFont | ImageFont.FreeTypeFont:
    if size in _FONT_CACHE:
        return _FONT_CACHE[size]
    candidates = [
        "/System/Library/Fonts/PingFang.ttc",
        "/System/Library/Fonts/STHeiti Medium.ttc",
        "/System/Library/Fonts/Hiragino Sans GB.ttc",
        "/System/Library/Fonts/Helvetica.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/maixapp/share/font/SourceHanSansCN-Regular.otf",
    ]
    for path in candidates:
        if Path(path).is_file():
            try:
                f = ImageFont.truetype(path, size=size)
                _FONT_CACHE[size] = f
                return f
            except Exception:
                continue
    f = ImageFont.load_default()
    _FONT_CACHE[size] = f
    return f


def _draw_center(draw: ImageDraw.ImageDraw, cx: int, y: int, text: str, fill: tuple[int, int, int], size: int) -> None:
    font = _load_font(size)
    bbox = draw.textbbox((0, 0), text, font=font)
    tw = bbox[2] - bbox[0]
    draw.text((cx - tw / 2, y), text, fill=fill, font=font)


def _draw_btn(
    draw: ImageDraw.ImageDraw,
    rect: tuple[int, int, int, int],
    label: str,
    fill: tuple[int, int, int],
    fg: tuple[int, int, int],
    border: tuple[int, int, int] | None = None,
    size: int = 18,
) -> None:
    x, y, w, h = rect
    draw.rectangle((x, y, x + w, y + h), fill=fill, outline=border, width=2 if border else 0)
    font = _load_font(size)
    bbox = draw.textbbox((0, 0), label, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    draw.text((x + (w - tw) / 2, y + (h - th) / 2 - 2), label, fill=fg, font=font)


class MokuStudioSession:
    """Thread-safe rendering & interactive control engine for the local Web preview."""

    def __init__(self, moku3d_dir: Path = MOKU3D_DIR) -> None:
        from moku3d_view import Moku3DController

        self.moku3d_dir = Path(moku3d_dir)
        self._lock = threading.RLock()
        self._hot_dir = Path(tempfile.mkdtemp(prefix="moku_studio_hot_"))
        self._hot_seq = 0
        self._stop_event = threading.Event()

        lib_path = ensure_library(self.moku3d_dir)
        if lib_path is None:
            raise RuntimeError(f"Failed to locate/compile libmoku3d in {self.moku3d_dir}")
        self.ctrl = Moku3DController(STAGE_W, STAGE_H, lib_path=lib_path)
        self._active_lib = str(lib_path)
        self._compile_status = {"ok": True, "lib": str(lib_path), "elapsed_ms": 0.0, "error": ""}

        # Simulated device snapshot state
        self._mood = "happy"
        self._phrase = DEFAULT_MOOD_PHRASES["happy"]
        self._mood_updated_at = time.time()
        self._mode = "desk"
        self._session_mode = ""
        self._session_phase = ""
        self._speaking_active = False
        self._working_active = False
        self._streak_days = 3
        self._flame_burst_seq = 0
        self._voice_manual = 0.0
        self._auto_voice = False
        self._auto_rotate = False
        self._locked = False
        self._scene_id = "desk"
        self._manual_yaw: float | None = None
        self._manual_pitch: float | None = None
        self._capture_anim_start = -10.0
        self._last_event = "ready"
        self._fps = 0.0
        self._last_render_mono = time.monotonic()

        # Latest encoded buffers
        self._stage_rgb = bytes(STAGE_W * STAGE_H * 3)
        self._stage_jpeg = b""
        self._stage_png = b""
        self._device_jpeg = b""
        self._device_png = b""
        self._cond = threading.Condition(self._lock)
        self._frame_seq = 0
        self._device_needed_until = 0.0

        # Render an initial frame synchronously so GET /frame.png works immediately
        with self._lock:
            self._render_one_locked(time.monotonic(), render_device=True)
        self._thread = threading.Thread(target=self._loop, name="moku-studio-render", daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._stop_event.set()
        self._thread.join(timeout=2.0)
        try:
            shutil.rmtree(self._hot_dir, ignore_errors=True)
        except OSError:
            pass

    def _build_snap_locked(self, now: float) -> tuple[dict[str, Any], float]:
        if self._auto_voice:
            v = 0.25 + 0.75 * abs(math.sin(now * 4.2)) * (0.65 + 0.35 * math.sin(now * 9.7))
        else:
            v = self._voice_manual
        snap = {
            "mood": self._mood,
            "phrase": self._phrase,
            "mood_updated_at": self._mood_updated_at,
            "mode": self._mode,
            "session_mode": self._session_mode,
            "session_phase": self._session_phase,
            "speaking_active": self._speaking_active,
            "working_active": self._working_active,
            "streak_days": self._streak_days,
            "flame_burst_seq": self._flame_burst_seq,
            "voice_level": v,
        }
        return snap, v

    def _draw_sparkle(self, draw: ImageDraw.ImageDraw, cx: int, cy: int, r: int, col: tuple[int, int, int]) -> None:
        if r <= 1:
            return
        draw.line((cx - r, cy, cx + r, cy), fill=col, width=2)
        draw.line((cx, cy - r, cx, cy + r), fill=col, width=2)

    def _draw_capture_fx(self, draw: ImageDraw.ImageDraw, now: float) -> None:
        duration_s = 2.2
        elapsed = now - self._capture_anim_start
        if elapsed < 0.0 or elapsed >= duration_s:
            return
        base_x, base_y, base_w, base_h = 48, 86, 98, 66
        if elapsed < 0.45:
            u = elapsed / 0.45
            scale = 0.25 + 0.87 * math.sin(min(1.0, u * 1.15) * math.pi * 0.5)
            if u > 0.72:
                scale = 1.12 - 0.12 * ((u - 0.72) / 0.28)
            cx = base_x + base_w // 2
            cy = base_y + base_h // 2 + int((1.0 - u) * 18)
            sr = int(4 + 6 * math.sin(u * math.pi))
        elif elapsed < 1.45:
            u = (elapsed - 0.45) / 1.0
            scale = 1.0 + 0.03 * math.sin(u * math.pi * 2.0)
            cx = base_x + base_w // 2
            cy = base_y + base_h // 2 + int(5.0 * math.sin(u * math.pi * 2.5))
            sr = int(5 + 3 * abs(math.sin(u * math.pi * 3.0)))
        else:
            u = (elapsed - 1.45) / 0.75
            ease = u * u
            scale = max(0.22, 1.0 - 0.78 * ease)
            cx = int((base_x + base_w // 2) * (1.0 - ease) + 28 * ease)
            cy = int((base_y + base_h // 2) * (1.0 - ease) + 52 * ease - 22 * math.sin(u * math.pi))
            sr = int(6 * (1.0 - u))

        if elapsed >= 2.08:
            return
        w = max(24, int(base_w * scale))
        h = max(18, int(base_h * scale))
        x = max(8, cx - w // 2)
        y = max(46, cy - h // 2)
        sh = max(2, int(4 * scale))
        draw.rectangle((x + sh, y + sh, x + sh + w, y + sh + h), fill=BORDER)
        draw.rectangle((x, y, x + w, y + h), fill=CARD, outline=INK, width=2)
        rib_h = max(5, int(14 * scale))
        draw.rectangle((x + 2, y + 2, x + w - 2, y + 2 + rib_h), fill=FLAME)
        if scale >= 0.55:
            ex = int(14 * scale)
            ey = y + rib_h + int(16 * scale)
            er = max(2, int(3 * scale))
            draw.ellipse((cx - ex - er, ey - er, cx - ex + er, ey + er), fill=INK)
            draw.ellipse((cx + ex - er, ey - er, cx + ex + er, ey + er), fill=INK)
            sy = ey + int(8 * scale)
            draw.line((cx - 6, sy, cx, sy + 3, cx + 6, sy), fill=INK, width=2)
            _draw_btn(draw, (x + w - 26, max(44, y - 10), 34, 19), "+1", FLAME, WHITE, INK, size=12)
        self._draw_sparkle(draw, x - 10, y + 6, sr, GOLD)
        self._draw_sparkle(draw, x + w + 12, y + h - 10, max(2, sr - 1), FLAME)

    def _compose_device_frame_locked(self, stage_im: Image.Image, now: float, is_omni: bool) -> Image.Image:
        canvas = Image.new("RGB", (DEV_W, DEV_H), BG_PAPER)
        draw = ImageDraw.Draw(canvas)
        f16 = _load_font(16)
        f15 = _load_font(15)

        if self._mode == "session":
            dot_col = DANGER if (is_omni and self._session_phase == "active" and int(now * 2.5) % 2 == 0) else (
                SAGE if self._session_phase == "active" else FLAME
            )
            draw.ellipse((17, 16, 31, 30), fill=dot_col)
            if self._session_phase == "active":
                title = "Omni 视频通话  01:24" if is_omni else "Audio 对话中  01:24"
            else:
                title = "Omni 视频连接中..." if is_omni else "Audio 连接中..."
            draw.text((38, 12), title, fill=INK, font=f16)
            _draw_btn(draw, (452, 6, 164, 34), "76% · 正常", SURFACE, INK, BORDER, size=14)

            if is_omni:
                crop = stage_im.resize((240, 208), Image.Resampling.BILINEAR)
                canvas.paste(crop, (72, 44))
                # Simulated tablet mockup on right
                tx, ty, tw, th = 304, 56, 232, 182
                draw.rectangle((tx + 6, ty + 6, tx + 6 + tw, ty + 6 + th), fill=BORDER)
                draw.rectangle((tx, ty, tx + tw, ty + th), fill=CHARCOAL, outline=INK, width=3)
                draw.ellipse((tx + tw // 2 - 3, ty + 5, tx + tw // 2 + 3, ty + 11), fill=MUTED)
                vx, vy, vw, vh = 320, 72, 200, 150
                draw.rectangle((vx, vy, vx + vw, vy + vh), fill=(42, 46, 56))
                # Stylized mug prop inside simulated preview
                draw.rounded_rectangle((vx + 72, vy + 58, vx + 124, vy + 120), radius=8, fill=(238, 226, 206), outline=INK, width=2)
                draw.arc((vx + 116, vy + 72, vx + 142, vy + 104), start=-90, end=90, fill=(238, 226, 206), width=5)
                draw.rectangle((vx + 6, vy + 6, vx + 60, vy + 24), fill=INK)
                draw.ellipse((vx + 11, vy + 11, vx + 19, vy + 19), fill=DANGER)
                draw.text((vx + 23, vy + 7), "LIVE", fill=WHITE, font=_load_font(12))
            else:
                crop = stage_im.resize((300, 208), Image.Resampling.BILINEAR)
                canvas.paste(crop, (170, 44))

            # Subtitle bubble
            draw.rectangle((20, 256, 620, 388), fill=SURFACE, outline=BORDER, width=2)
            _draw_center(draw, 320, 308, self._phrase or "I'm all ears!", INK, 21)

            hint = "镜头已开启 · 举起物体给 Moku 看" if is_omni else "拖转/撸头/猛晃 Moku · 说中文会生气"
            draw.text((24, 420), hint, fill=MUTED, font=f15)
            _draw_btn(draw, (360, 396, 256, 68), "结束对话", DANGER, WHITE, size=22)
        else:
            dot_col = SAGE
            draw.ellipse((17, 16, 31, 30), fill=dot_col)
            draw.text((38, 12), f"Moku · {self._mood}   连胜 {self._streak_days}天", fill=INK, font=f16)
            _draw_btn(draw, (388, 6, 164, 34), "76% · 正常", SURFACE, INK, BORDER, size=14)
            _draw_btn(draw, (560, 6, 68, 34), "退出", SURFACE, DANGER, BORDER, size=15)

            canvas.paste(stage_im, (170, 46))
            draw.rectangle((24, 314, 616, 382), fill=SURFACE, outline=BORDER, width=2)
            _draw_center(draw, 320, 334, self._phrase or "Tap for a quick flashcard", INK, 22)

            _draw_btn(draw, (24, 396, 186, 68), "闲聊 Audio", CHARCOAL, WHITE, size=19)
            _draw_btn(draw, (227, 396, 186, 68), "看物 Omni", CHARCOAL, WHITE, size=19)
            _draw_btn(draw, (430, 396, 186, 68), "闪卡 (4)", FLAME, WHITE, size=19)

        self._draw_capture_fx(draw, now)
        return canvas

    def _render_one_locked(self, now: float, render_device: bool = False) -> None:
        snap, voice = self._build_snap_locked(now)
        if self._auto_rotate and not self.ctrl._dragging:
            self.ctrl.yaw = (self.ctrl.yaw + 0.045) % (2.0 * math.pi)
            self.ctrl._dragging = True
            params = self.ctrl.build_params(snap, now=now, voice_level=voice)
            self.ctrl._dragging = False
        elif self._manual_yaw is not None and not self.ctrl._dragging:
            self.ctrl.yaw = self._manual_yaw
            if self._manual_pitch is not None:
                self.ctrl.pitch = self._manual_pitch
            self.ctrl._dragging = True
            params = self.ctrl.build_params(snap, now=now, voice_level=voice)
            self.ctrl._dragging = False
        else:
            params = self.ctrl.build_params(snap, now=now, voice_level=voice)

        is_omni = (params.mood_fx == FX_VIDEO_CALL) or bool(params.flags & FLAG_HOLD_TABLET)
        if self.ctrl.renderer is None:
            return
        raw = self.ctrl.renderer.render_bytes(params, width=STAGE_W, height=STAGE_H)
        self._stage_rgb = raw
        stage_im = Image.frombytes("RGB", (STAGE_W, STAGE_H), raw)

        jbuf = io.BytesIO()
        stage_im.save(jbuf, format="JPEG", quality=88)
        self._stage_jpeg = jbuf.getvalue()

        pbuf = io.BytesIO()
        stage_im.save(pbuf, format="PNG")
        self._stage_png = pbuf.getvalue()

        if render_device or now < self._device_needed_until:
            dev_im = self._compose_device_frame_locked(stage_im, now, is_omni)
            dj = io.BytesIO()
            dev_im.save(dj, format="JPEG", quality=86)
            self._device_jpeg = dj.getvalue()
            dp = io.BytesIO()
            dev_im.save(dp, format="PNG")
            self._device_png = dp.getvalue()

        dt = max(0.001, now - self._last_render_mono)
        self._last_render_mono = now
        inst_fps = 1.0 / dt
        self._fps = inst_fps if self._fps <= 0 else (self._fps * 0.85 + inst_fps * 0.15)
        self._frame_seq += 1
        self._cond.notify_all()

    def _loop(self) -> None:
        target_dt = 1.0 / 24.0
        while not self._stop_event.is_set():
            t0 = time.monotonic()
            with self._lock:
                self._render_one_locked(t0)
            sleep_s = target_dt - (time.monotonic() - t0)
            if sleep_s > 0.002:
                self._stop_event.wait(sleep_s)

    def get_frame_png(self, view: str = "stage") -> bytes:
        with self._lock:
            if view == "device":
                self._device_needed_until = time.monotonic() + 4.0
                if not self._device_png:
                    self._render_one_locked(time.monotonic(), render_device=True)
                return self._device_png
            return self._stage_png

    def wait_next_jpeg(self, last_seq: int, view: str = "stage", timeout: float = 0.5) -> tuple[int, bytes]:
        with self._cond:
            if view == "device":
                self._device_needed_until = time.monotonic() + 2.5
            if self._frame_seq == last_seq:
                self._cond.wait(timeout=timeout)
            data = self._device_jpeg if (view == "device" and self._device_jpeg) else self._stage_jpeg
            return (self._frame_seq, data)

    def catalog(self) -> dict[str, Any]:
        return {
            "ok": True,
            "states": STATE_SPECS,
            "fx": FX_SPECS,
            "moods": MOOD_SPECS,
            "scenes": SCENE_PRESETS,
        }

    def state_payload(self) -> dict[str, Any]:
        with self._lock:
            st = self.ctrl.debug_status()
            return {
                "ok": True,
                "mood": self._mood,
                "phrase": self._phrase,
                "scene_id": self._scene_id,
                "mode": self._mode,
                "session_mode": self._session_mode,
                "session_phase": self._session_phase,
                "speaking_active": self._speaking_active,
                "working_active": self._working_active,
                "streak_days": self._streak_days,
                "auto_voice": self._auto_voice,
                "auto_rotate": self._auto_rotate,
                "voice_manual": round(self._voice_manual, 2),
                "manual_yaw": round(self._manual_yaw, 3) if self._manual_yaw is not None else None,
                "manual_pitch": round(self._manual_pitch, 3) if self._manual_pitch is not None else None,
                "fps": round(self._fps, 1),
                "last_event": self._last_event,
                "compile": self._compile_status,
                **st,
            }

    def apply_control(self, body: dict[str, Any]) -> dict[str, Any]:
        now = time.monotonic()
        with self._lock:
            action = str(body.get("action") or "").strip().lower()

            if action == "mood":
                mood = normalize_mood(str(body.get("mood") or "happy"))
                self.ctrl.set_debug_override(state=None, fx=None, flags=None)
                self.ctrl._override_state = None
                self.ctrl._override_fx = 0
                self.ctrl._override_until = 0.0
                self._mood = mood
                self._phrase = str(body.get("phrase") or DEFAULT_MOOD_PHRASES.get(mood, mood))
                self._mood_updated_at = time.time()
                self._speaking_active = (mood == "speaking")
                self._working_active = (mood == "working")
                self._last_event = f"mood:{mood}"

            elif action == "raw":
                st = body.get("state")
                fx = body.get("mood_fx")
                hold_tab = bool(body.get("hold_tablet", False))
                if st is None and fx is None:
                    self.ctrl.set_debug_override(state=None, fx=None, flags=None)
                    self._last_event = "raw:clear"
                else:
                    st_i = int(st) if st is not None else self.ctrl._last_state
                    fx_i = int(fx) if fx is not None else 0
                    fl_i = FLAG_HOLD_TABLET if hold_tab else 0
                    self.ctrl.set_debug_override(state=st_i, fx=fx_i, flags=fl_i)
                    self._locked = True
                    self.ctrl.set_lock(True)
                    self._last_event = f"raw:{st_i}:{fx_i}"

            elif action == "scene":
                sid = str(body.get("scene") or "desk")
                self._scene_id = sid
                self.ctrl.set_debug_override(state=None, fx=None, flags=None)
                self._manual_yaw = None
                self._manual_pitch = None
                self._speaking_active = False
                self._working_active = False
                self._auto_voice = False
                if sid == "desk":
                    self._mode = "desk"
                    self._session_mode = ""
                    self._session_phase = ""
                    self._mood = "happy"
                    self._phrase = "Tap for a quick flashcard"
                    self._locked = False
                    self.ctrl.set_lock(False)
                    self.ctrl.note_activity(now)
                elif sid == "audio_listen":
                    self._mode = "session"
                    self._session_mode = "audio"
                    self._session_phase = "active"
                    self._mood = "listening"
                    self._phrase = "I'm all ears! Tell me about your day."
                    self._locked = False
                    self.ctrl.set_lock(False)
                elif sid == "audio_speak":
                    self._mode = "session"
                    self._session_mode = "audio"
                    self._session_phase = "active"
                    self._mood = "speaking"
                    self._speaking_active = True
                    self._auto_voice = True
                    self._phrase = "Coffee sounds like a great pick-me-up!"
                    self._locked = False
                    self.ctrl.set_lock(False)
                elif sid == "omni_live":
                    self._mode = "session"
                    self._session_mode = "omni"
                    self._session_phase = "active"
                    self._mood = "listening"
                    self._phrase = "Hold up anything on your desk!"
                    self._locked = False
                    self.ctrl.set_lock(False)
                elif sid == "omni_curious":
                    self._mode = "session"
                    self._session_mode = "omni"
                    self._session_phase = "active"
                    self._mood = "curious"
                    self._phrase = "Ooh! Is that a mechanical keyboard?"
                    self._locked = True
                    self.ctrl.set_lock(True)
                elif sid == "working_note":
                    self._mode = "session"
                    self._session_mode = "audio"
                    self._session_phase = "active"
                    self._mood = "working"
                    self._working_active = True
                    self._phrase = "Saving 'pick-me-up' to your deck..."
                    self._locked = False
                    self.ctrl.set_lock(False)
                elif sid == "melt_48h":
                    self._mode = "desk"
                    self._session_mode = ""
                    self._session_phase = ""
                    self._mood = "melt"
                    self._phrase = "Feed me English!"
                    self._locked = True
                    self.ctrl.set_lock(True)
                elif sid == "connecting":
                    self._mode = "session"
                    self._session_mode = "audio"
                    self._session_phase = "connecting"
                    self._mood = "sleepy"
                    self._phrase = "Waking up... (Audio)"
                    self._locked = False
                    self.ctrl.set_lock(False)
                self._mood_updated_at = time.time()
                self._last_event = f"scene:{sid}"

            elif action == "lock":
                self._locked = bool(body.get("locked", not self._locked))
                self.ctrl.set_lock(self._locked)
                self._last_event = f"lock:{self._locked}"

            elif action == "set_params":
                if "voice_level" in body:
                    self._voice_manual = max(0.0, min(1.0, float(body["voice_level"])))
                if "auto_voice" in body:
                    self._auto_voice = bool(body["auto_voice"])
                if "auto_rotate" in body:
                    self._auto_rotate = bool(body["auto_rotate"])
                if "streak_days" in body:
                    self._streak_days = max(0, min(365, int(body["streak_days"])))
                if "yaw" in body:
                    self._manual_yaw = None if body["yaw"] is None else float(body["yaw"])
                if "pitch" in body:
                    self._manual_pitch = None if body["pitch"] is None else float(body["pitch"])
                self._last_event = "params"

            elif action == "reset_view":
                self._manual_yaw = None
                self._manual_pitch = None
                self._auto_rotate = False
                is_omni = (self._mode == "session" and self._session_mode == "omni")
                self.ctrl.yaw = OMNI_YAW if is_omni else FRONT_YAW
                self.ctrl.pitch = OMNI_PITCH if is_omni else FRONT_PITCH
                self._last_event = "reset_view"

            elif action == "poke":
                self.ctrl.set_debug_override(state=None, fx=None, flags=None)
                res = self.ctrl.on_poke(now)
                self._last_event = f"poke:{res}"

            elif action == "poke4":
                self.ctrl.set_debug_override(state=None, fx=None, flags=None)
                res = ""
                for i in range(4):
                    res = self.ctrl.on_poke(now + i * 0.15)
                self._last_event = f"poke4:{res}"

            elif action == "pet":
                self.ctrl.set_debug_override(state=None, fx=None, flags=None)
                res = self.ctrl.on_pet(now)
                self._last_event = f"pet:{res}"

            elif action == "shake":
                self.ctrl.set_debug_override(state=None, fx=None, flags=None)
                res = self.ctrl.on_shake(now)
                self._last_event = f"shake:{res}"

            elif action == "flame_burst":
                self.ctrl.set_debug_override(state=None, fx=None, flags=None)
                self._flame_burst_seq += 1
                self._last_event = f"flame_burst:{self._flame_burst_seq}"

            elif action == "fidget":
                self.ctrl.set_debug_override(state=None, fx=None, flags=None)
                res = self.ctrl.trigger_fidget(now)
                self._last_event = res

            elif action == "capture_fx":
                self._capture_anim_start = now
                if hasattr(self.ctrl, "_shear_vel"):
                    self.ctrl._shear_vel += 4.5
                self._last_event = "capture_fx"

            elif action == "fast_sleep":
                self.ctrl.set_debug_override(state=None, fx=None, flags=None)
                self._mode = "desk"
                self._locked = False
                self.ctrl.set_lock(False)
                self._mood = "happy"
                self.ctrl._override_state = None
                self.ctrl._override_until = 0.0
                self.ctrl._last_interact_at = now - (IDLE_TO_SLEEPY_S + 0.2)
                self._last_event = "fast_sleep"

            else:
                raise ValueError(f"Unknown action: {action!r}")

            self._render_one_locked(now, render_device=(time.monotonic() < self._device_needed_until))
        return self.state_payload()

    def apply_pointer(self, body: dict[str, Any]) -> dict[str, Any]:
        ev = str(body.get("event") or "").strip().lower()
        now = time.monotonic()
        with self._lock:
            result: str | None = None
            if ev == "drag":
                dx = float(body.get("dx") or 0.0)
                dy = float(body.get("dy") or 0.0)
                self._manual_yaw = None
                self._manual_pitch = None
                self._auto_rotate = False
                result = self.ctrl.on_drag(dx, dy, now)
                if result:
                    self._last_event = f"drag_gesture:{result}"
            elif ev == "release":
                self.ctrl.on_release(now)
            elif ev == "poke":
                self.ctrl.set_debug_override(state=None, fx=None, flags=None)
                result = self.ctrl.on_poke(now)
                self._last_event = f"poke:{result}"
            else:
                raise ValueError(f"Unknown pointer event: {ev!r}")
            self._render_one_locked(now)
            payload = self.state_payload()
            payload["gesture"] = result
            return payload

    def recompile(self) -> dict[str, Any]:
        src = self.moku3d_dir / "moku3d_engine.cpp"
        out_lib = self.moku3d_dir / _default_lib_name()
        t0 = time.monotonic()
        cmd = ["g++", "-O3", "-std=c++17", "-shared", "-fPIC", str(src), "-o", str(out_lib), "-lm"]
        try:
            proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=60)
        except Exception as exc:
            status = {"ok": False, "lib": str(out_lib), "elapsed_ms": 0.0, "error": str(exc)}
            with self._lock:
                self._compile_status = status
            return status

        elapsed_ms = round((time.monotonic() - t0) * 1000.0, 1)
        if proc.returncode != 0:
            status = {
                "ok": False,
                "lib": str(out_lib),
                "elapsed_ms": elapsed_ms,
                "error": (proc.stderr or proc.stdout or "compile failed")[-1200:],
            }
            with self._lock:
                self._compile_status = status
            return status

        with self._lock:
            self._hot_seq += 1
            hot_lib = self._hot_dir / f"libmoku3d_hot_{self._hot_seq}{out_lib.suffix}"
            shutil.copy2(out_lib, hot_lib)
            self.ctrl.reload_library(hot_lib)
            self._active_lib = str(hot_lib)
            self._last_event = f"recompile_ok:{self._hot_seq}"
            self._compile_status = {"ok": True, "lib": str(out_lib), "elapsed_ms": elapsed_ms, "error": ""}
            self._render_one_locked(time.monotonic(), render_device=True)
            return dict(self._compile_status)


def _render_studio_html() -> str:
    return """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Moku 3D Studio — 本地状态预览调试</title>
<style>
  :root {
    --bg: #FAF6EE;
    --surface: #F2EBDF;
    --card: #FFFDF8;
    --border: #D8CEC0;
    --ink: #18191C;
    --muted: #6C6862;
    --charcoal: #2F3238;
    --flame: #E26236;
    --flame-soft: #F9E6DF;
    --sage: #369466;
    --sage-soft: #E1F2EA;
    --danger: #C24844;
    --radius: 12px;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Noto Sans CJK SC", sans-serif;
    background: var(--bg);
    color: var(--ink);
    line-height: 1.45;
  }
  .wrap { max-width: 1220px; margin: 0 auto; padding: 18px 20px 44px; }
  header {
    display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between;
    gap: 12px; padding-bottom: 14px; border-bottom: 1px solid var(--border);
  }
  .brand { display: flex; align-items: center; gap: 10px; }
  .dot { width: 11px; height: 11px; border-radius: 999px; background: var(--flame); display: inline-block; }
  h1 { margin: 0; font-size: 20px; letter-spacing: -0.02em; }
  .sub { font-size: 12.5px; color: var(--muted); }
  .header-actions { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
  .grid {
    display: grid; grid-template-columns: minmax(340px, 470px) 1fr; gap: 16px; margin-top: 16px;
    align-items: start;
  }
  @media (max-width: 920px) { .grid { grid-template-columns: 1fr; } }
  .card {
    background: var(--card); border: 1px solid var(--border); border-radius: var(--radius);
    padding: 14px 16px; margin-bottom: 14px;
  }
  .card h2 {
    margin: 0 0 10px; font-size: 13.5px; font-weight: 700; color: var(--ink);
    display: flex; align-items: center; justify-content: space-between; gap: 8px;
  }
  .card h2 span.hint { font-size: 11.5px; font-weight: 500; color: var(--muted); }
  .viewport-box {
    background: var(--bg); border: 2px solid var(--ink); border-radius: 10px;
    overflow: hidden; position: relative; user-select: none; touch-action: none; cursor: grab;
    display: flex; align-items: center; justify-content: center;
  }
  .viewport-box:active { cursor: grabbing; }
  .viewport-box img { display: block; width: 100%; height: auto; pointer-events: none; image-rendering: pixelated; }
  .seg { display: inline-flex; background: var(--surface); border: 1px solid var(--border); border-radius: 8px; padding: 2px; gap: 2px; }
  .seg button {
    border: none; background: transparent; color: var(--muted); padding: 5px 11px;
    border-radius: 6px; font-size: 12.5px; font-weight: 600; cursor: pointer;
  }
  .seg button.active { background: var(--ink); color: #FFFDF9; }
  .telemetry {
    display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px; margin-top: 10px;
    font-size: 11.5px; font-variant-numeric: tabular-nums;
  }
  .tel { background: var(--surface); border: 1px solid var(--border); border-radius: 8px; padding: 6px 8px; }
  .tel .k { color: var(--muted); font-size: 10.5px; }
  .tel .v { font-weight: 700; font-size: 12.5px; margin-top: 1px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .btn-grid { display: flex; flex-wrap: wrap; gap: 7px; }
  .btn {
    border: 1px solid var(--border); background: var(--surface); color: var(--ink);
    padding: 7px 11px; border-radius: 8px; cursor: pointer; font-size: 12.5px; font-weight: 600;
    transition: background 0.12s, transform 0.08s;
  }
  .btn:hover { background: #EAE0CF; }
  .btn:active { transform: translateY(1px); }
  .btn.active { background: var(--ink); color: #FFFDF9; border-color: var(--ink); }
  .btn.primary { background: var(--flame); color: #fff; border-color: var(--flame); }
  .btn.primary:hover { background: #CA5228; }
  .btn.sage { background: var(--sage); color: #fff; border-color: var(--sage); }
  .btn.danger { background: var(--danger); color: #fff; border-color: var(--danger); }
  .btn.ext { border-color: #DF9E84; background: var(--flame-soft); color: #9C3A18; }
  .btn.ext.active { background: var(--flame); color: #fff; border-color: var(--flame); }
  .mood-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(106px, 1fr)); gap: 7px; }
  .mood-btn { text-align: left; padding: 7px 9px; display: flex; flex-direction: column; gap: 1px; }
  .mood-btn .m-key { font-size: 10.5px; opacity: 0.7; font-family: ui-monospace, monospace; }
  .mood-btn .m-lbl { font-size: 12.5px; font-weight: 700; }
  .sliders { display: grid; grid-template-columns: 1fr 1fr; gap: 12px 16px; }
  @media (max-width: 600px) { .sliders { grid-template-columns: 1fr; } }
  .sl-row label {
    display: flex; justify-content: space-between; font-size: 12px; font-weight: 600; margin-bottom: 3px;
  }
  .sl-row label span.val { color: var(--flame); font-variant-numeric: tabular-nums; font-family: ui-monospace, monospace; }
  input[type="range"] { width: 100%; accent-color: var(--flame); }
  .checks { display: flex; flex-wrap: wrap; gap: 12px; margin-top: 10px; font-size: 12.5px; font-weight: 600; }
  .checks label { display: inline-flex; align-items: center; gap: 5px; cursor: pointer; }
  .raw-row { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; }
  select {
    border: 1px solid var(--border); background: var(--card); color: var(--ink);
    padding: 7px 10px; border-radius: 8px; font-size: 12.5px; font-weight: 600; min-width: 170px;
  }
  .shortcuts { font-size: 11.5px; color: var(--muted); margin-top: 8px; }
  kbd {
    background: var(--surface); border: 1px solid var(--border); border-radius: 4px;
    padding: 1px 5px; font-size: 11px; font-family: ui-monospace, monospace;
  }
  .toast {
    position: fixed; bottom: 18px; right: 18px; background: var(--ink); color: #fff;
    padding: 9px 14px; border-radius: 9px; font-size: 12.5px; opacity: 0; pointer-events: none;
    transition: opacity 0.18s; max-width: 420px;
  }
  .toast.show { opacity: 1; }
  .err-box {
    margin-top: 8px; padding: 8px 10px; border-radius: 8px; background: #FBEAEA;
    border: 1px solid #E6A9A7; color: #8B2622; font-size: 11.5px; font-family: ui-monospace, monospace;
    white-space: pre-wrap; display: none;
  }
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div class="brand">
      <span class="dot"></span>
      <div>
        <h1>Moku 3D Studio</h1>
        <div class="sub">本地 Python Web 实时预览 · 原生 C++ 体素软渲染引擎调试台</div>
      </div>
    </div>
    <div class="header-actions">
      <div class="seg" id="viewSeg">
        <button data-view="stage" class="active">3D 舞台 300×260</button>
        <button data-view="device">松果 CAM 模拟屏 640×480</button>
      </div>
      <button class="btn" id="lockBtn" title="锁定当前形态不自动回退">🔓 未锁定</button>
      <button class="btn primary" id="recompileBtn">⟳ 热重编译 C++</button>
    </div>
  </header>

  <div class="grid">
    <div>
      <div class="card">
        <h2>
          实时画面
          <span class="hint">拖拽 360° 旋转 · 轻来回搓撸头 · 猛晃致晕 · 单击戳戳</span>
        </h2>
        <div class="viewport-box" id="viewport">
          <img id="streamImg" src="/stream.mjpeg?view=stage" alt="Moku 3D live preview">
        </div>
        <div class="telemetry">
          <div class="tel"><div class="k">State</div><div class="v" id="telState">-</div></div>
          <div class="tel"><div class="k">Mood FX</div><div class="v" id="telFx">-</div></div>
          <div class="tel"><div class="k">Flame / FPS</div><div class="v" id="telFlame">-</div></div>
          <div class="tel"><div class="k">Last Event</div><div class="v" id="telEvt">-</div></div>
        </div>
        <div class="shortcuts">
          快捷键：<kbd>Space</kbd> 锁定/解锁 · <kbd>P</kbd> 戳一下 · <kbd>S</kbd> 自动语音波形 · <kbd>R</kbd> 重置视角 · <kbd>L</kbd> 切换视图
        </div>
        <div class="err-box" id="compileErr"></div>
      </div>

      <div class="card">
        <h2>触控与动作触发 <span class="hint">直接注入引擎物理事件</span></h2>
        <div class="btn-grid">
          <button class="btn" onclick="ctrl({action:'poke'})">👆 戳一下</button>
          <button class="btn danger" onclick="ctrl({action:'poke4'})">💢 4连戳激怒</button>
          <button class="btn ext" onclick="ctrl({action:'pet'})">💗 撸头呼噜</button>
          <button class="btn" onclick="ctrl({action:'shake'})">💫 猛晃致晕</button>
          <button class="btn primary" onclick="ctrl({action:'flame_burst'})">🔥 魂火爆发</button>
          <button class="btn" onclick="ctrl({action:'fidget'})">🎲 触发微动作</button>
          <button class="btn sage" onclick="ctrl({action:'capture_fx'})">✨ 生词收录动效</button>
          <button class="btn" onclick="ctrl({action:'fast_sleep'})">🌙 快进 45s 入睡</button>
        </div>
      </div>
    </div>

    <div>
      <div class="card">
        <h2>业务场景预设 <span class="hint">一键切换工位 / Audio / Omni / 濒灭</span></h2>
        <div class="btn-grid" id="sceneGrid"></div>
      </div>

      <div class="card">
        <h2>全部 18 种情绪预览 <span class="hint">橙底为本次扩展 3D 形态</span></h2>
        <div class="mood-grid" id="moodGrid"></div>
      </div>

      <div class="card">
        <h2>实时物理与视角参数</h2>
        <div class="sliders">
          <div class="sl-row">
            <label>音量能量 voice_level <span class="val" id="valVoice">0.00</span></label>
            <input type="range" id="slVoice" min="0" max="100" value="0">
          </div>
          <div class="sl-row">
            <label>魂火连胜 streak_days <span class="val" id="valStreak">3 天</span></label>
            <input type="range" id="slStreak" min="0" max="14" value="3">
          </div>
          <div class="sl-row">
            <label>水平视角 yaw <span class="val" id="valYaw">auto</span></label>
            <input type="range" id="slYaw" min="-180" max="180" value="12">
          </div>
          <div class="sl-row">
            <label>俯仰角 pitch <span class="val" id="valPitch">auto</span></label>
            <input type="range" id="slPitch" min="-12" max="54" value="16">
          </div>
        </div>
        <div class="checks">
          <label><input type="checkbox" id="chkAutoVoice"> 自动语音波形</label>
          <label><input type="checkbox" id="chkAutoRotate"> 360° 自动缓转</label>
          <button class="btn" style="padding:4px 10px;font-size:12px" onclick="resetView()">重置正面视角</button>
        </div>
      </div>

      <div class="card">
        <h2>底层 Raw 状态矩阵直控 <span class="hint">9 MokuState × 15 mood_fx 自由组合</span></h2>
        <div class="raw-row">
          <select id="rawState"></select>
          <select id="rawFx"></select>
          <label style="display:inline-flex;align-items:center;gap:5px;font-size:12.5px;font-weight:600;cursor:pointer">
            <input type="checkbox" id="rawTablet"> 托举平板
          </label>
          <button class="btn primary" onclick="applyRaw()">应用 Raw 组合</button>
          <button class="btn" onclick="clearRaw()">清除覆写</button>
        </div>
      </div>
    </div>
  </div>
</div>
<div class="toast" id="toast"></div>

<script>
let catalog = null;
let curView = 'stage';
let curLocked = false;
let toastTimer = null;

function toast(msg) {
  const el = document.getElementById('toast');
  el.textContent = msg;
  el.classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove('show'), 2200);
}

async function api(path, body) {
  const opt = body === undefined ? {} : {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  };
  const resp = await fetch(path, opt);
  const data = await resp.json();
  if (!resp.ok && data.error) toast(data.error);
  return data;
}

function updateUI(st) {
  if (!st || !catalog) return;
  const stObj = catalog.states.find(x => x.id === st.state);
  const fxObj = catalog.fx.find(x => x.id === st.mood_fx);
  document.getElementById('telState').textContent = stObj ? `${stObj.id}:${stObj.key}` : st.state;
  document.getElementById('telFx').textContent = fxObj ? `${fxObj.id}:${fxObj.key}` : st.mood_fx;
  document.getElementById('telFlame').textContent = `${st.flame_scale}x · ${st.fps}fps`;
  document.getElementById('telEvt').textContent = st.last_event || '-';

  curLocked = !!st.locked;
  const lb = document.getElementById('lockBtn');
  lb.textContent = curLocked ? '🔒 已锁定' : '🔓 未锁定';
  lb.classList.toggle('active', curLocked);

  document.getElementById('chkAutoVoice').checked = !!st.auto_voice;
  document.getElementById('chkAutoRotate').checked = !!st.auto_rotate;
  document.getElementById('valVoice').textContent = Number(st.voice_level || 0).toFixed(2);
  document.getElementById('valStreak').textContent = `${st.streak_days} 天`;
  if (st.manual_yaw !== null && st.manual_yaw !== undefined) {
    document.getElementById('valYaw').textContent = `${Math.round(st.manual_yaw * 180 / Math.PI)}°`;
  } else {
    document.getElementById('valYaw').textContent = `auto (${Math.round((st.yaw || 0) * 180 / Math.PI)}°)`;
  }
  if (st.manual_pitch !== null && st.manual_pitch !== undefined) {
    document.getElementById('valPitch').textContent = `${Math.round(st.manual_pitch * 180 / Math.PI)}°`;
  } else {
    document.getElementById('valPitch').textContent = `auto (${Math.round((st.pitch || 0) * 180 / Math.PI)}°)`;
  }

  document.querySelectorAll('#moodGrid button').forEach(b => {
    b.classList.toggle('active', !st.raw_override && b.dataset.mood === st.mood);
  });
  document.querySelectorAll('#sceneGrid button').forEach(b => {
    b.classList.toggle('active', !st.raw_override && b.dataset.scene === st.scene_id);
  });
  const ce = document.getElementById('compileErr');
  if (st.compile && !st.compile.ok && st.compile.error) {
    ce.style.display = 'block';
    ce.textContent = st.compile.error;
  } else {
    ce.style.display = 'none';
  }
}

async function ctrl(payload) {
  const st = await api('/api/control', payload);
  updateUI(st);
}

function setView(v) {
  curView = v;
  document.querySelectorAll('#viewSeg button').forEach(b => b.classList.toggle('active', b.dataset.view === v));
  document.getElementById('streamImg').src = `/stream.mjpeg?view=${v}&t=${Date.now()}`;
}

function applyRaw() {
  const state = Number(document.getElementById('rawState').value);
  const mood_fx = Number(document.getElementById('rawFx').value);
  const hold_tablet = document.getElementById('rawTablet').checked;
  ctrl({ action: 'raw', state, mood_fx, hold_tablet });
}

function clearRaw() {
  ctrl({ action: 'raw', state: null, mood_fx: null });
}

function resetView() {
  ctrl({ action: 'reset_view' });
  document.getElementById('slYaw').value = 12;
  document.getElementById('slPitch').value = 16;
}

async function init() {
  catalog = await api('/api/catalog');

  const sg = document.getElementById('sceneGrid');
  catalog.scenes.forEach(sc => {
    const b = document.createElement('button');
    b.className = 'btn';
    b.dataset.scene = sc.id;
    b.title = sc.desc;
    b.textContent = sc.label;
    b.onclick = () => ctrl({ action: 'scene', scene: sc.id });
    sg.appendChild(b);
  });

  const mg = document.getElementById('moodGrid');
  catalog.moods.forEach(m => {
    const b = document.createElement('button');
    b.className = 'btn mood-btn' + (m.group === 'extended' ? ' ext' : '');
    b.dataset.mood = m.mood;
    b.innerHTML = `<span class="m-lbl">${m.label}</span><span class="m-key">${m.mood}</span>`;
    b.onclick = () => ctrl({ action: 'mood', mood: m.mood, phrase: m.phrase });
    mg.appendChild(b);
  });

  const rs = document.getElementById('rawState');
  catalog.states.forEach(s => {
    const o = document.createElement('option');
    o.value = s.id;
    o.textContent = `${s.id} · ${s.label}`;
    rs.appendChild(o);
  });
  const rf = document.getElementById('rawFx');
  catalog.fx.forEach(f => {
    const o = document.createElement('option');
    o.value = f.id;
    o.textContent = `${f.id} · ${f.label}`;
    rf.appendChild(o);
  });

  document.querySelectorAll('#viewSeg button').forEach(b => {
    b.onclick = () => setView(b.dataset.view);
  });
  document.getElementById('lockBtn').onclick = () => ctrl({ action: 'lock', locked: !curLocked });
  document.getElementById('recompileBtn').onclick = async () => {
    toast('正在重编译 C++ 引擎...');
    const res = await api('/api/recompile', {});
    if (res.ok) toast(`编译并热重载完成 (${res.elapsed_ms}ms)`);
    else toast('编译失败，请查看错误信息');
    updateUI(await api('/api/state'));
  };

  document.getElementById('slVoice').oninput = e => ctrl({ action: 'set_params', voice_level: e.target.value / 100 });
  document.getElementById('slStreak').oninput = e => ctrl({ action: 'set_params', streak_days: Number(e.target.value) });
  document.getElementById('slYaw').oninput = e => ctrl({ action: 'set_params', yaw: e.target.value * Math.PI / 180, auto_rotate: false });
  document.getElementById('slPitch').oninput = e => ctrl({ action: 'set_params', pitch: e.target.value * Math.PI / 180 });
  document.getElementById('chkAutoVoice').onchange = e => ctrl({ action: 'set_params', auto_voice: e.target.checked });
  document.getElementById('chkAutoRotate').onchange = e => ctrl({ action: 'set_params', auto_rotate: e.target.checked });

  // Pointer drag / pet / shake / poke directly on live canvas
  const vp = document.getElementById('viewport');
  let down = false, moved = 0, lx = 0, ly = 0;
  vp.addEventListener('pointerdown', e => {
    vp.setPointerCapture(e.pointerId);
    down = true; moved = 0; lx = e.clientX; ly = e.clientY;
  });
  vp.addEventListener('pointermove', e => {
    if (!down) return;
    const dx = e.clientX - lx, dy = e.clientY - ly;
    lx = e.clientX; ly = e.clientY;
    moved += Math.hypot(dx, dy);
    if (Math.hypot(dx, dy) >= 1) {
      api('/api/pointer', { event: 'drag', dx, dy }).then(d => {
        if (d.gesture) toast(d.gesture === 'petting' ? '💗 触发撸头呼噜' : '💫 触发猛晃致晕');
      });
    }
  });
  const endDrag = () => {
    if (!down) return;
    down = false;
    if (moved <= 6) {
      api('/api/pointer', { event: 'poke' }).then(updateUI);
    } else {
      api('/api/pointer', { event: 'release' }).then(updateUI);
    }
  };
  vp.addEventListener('pointerup', endDrag);
  vp.addEventListener('pointercancel', endDrag);

  window.addEventListener('keydown', e => {
    if (['INPUT', 'SELECT', 'TEXTAREA'].includes(e.target.tagName)) return;
    if (e.code === 'Space') { e.preventDefault(); ctrl({ action: 'lock', locked: !curLocked }); }
    else if (e.key === 'p' || e.key === 'P') ctrl({ action: 'poke' });
    else if (e.key === 's' || e.key === 'S') ctrl({ action: 'set_params', auto_voice: !document.getElementById('chkAutoVoice').checked });
    else if (e.key === 'r' || e.key === 'R') resetView();
    else if (e.key === 'l' || e.key === 'L') setView(curView === 'stage' ? 'device' : 'stage');
  });

  updateUI(await api('/api/state'));
  setInterval(async () => updateUI(await api('/api/state')), 600);
}
init();
</script>
</body>
</html>
"""


class _ReusableThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def _make_handler(session: MokuStudioSession, quiet: bool):
    class StudioHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args: Any) -> None:
            if not quiet:
                sys.stderr.write(f"[studio] {fmt % args}\n")

        def _send_bytes(self, status: int, data: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(data)

        def _send_json(self, status: int, payload: dict[str, Any]) -> None:
            self._send_bytes(
                status,
                json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                "application/json; charset=utf-8",
            )

        def _read_json(self) -> dict[str, Any]:
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                raise ValueError("Invalid Content-Length")
            if length == 0:
                return {}
            raw = self.rfile.read(min(length, 65536))
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("Expected JSON object")
            return data

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path.rstrip("/") or "/"
            qs = parse_qs(parsed.query)
            view = str(qs.get("view", ["stage"])[0] or "stage").lower()
            if view not in ("stage", "device"):
                view = "stage"

            if path == "/":
                self._send_bytes(200, _render_studio_html().encode("utf-8"), "text/html; charset=utf-8")
                return
            if path == "/api/catalog":
                self._send_json(200, session.catalog())
                return
            if path == "/api/state":
                self._send_json(200, session.state_payload())
                return
            if path == "/frame.png":
                self._send_bytes(200, session.get_frame_png(view=view), "image/png")
                return
            if path == "/stream.mjpeg":
                boundary = b"mokuframe"
                self.send_response(200)
                self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=mokuframe")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "close")
                self.end_headers()
                last_seq = -1
                try:
                    while True:
                        seq, jpeg = session.wait_next_jpeg(last_seq, view=view, timeout=0.6)
                        if not jpeg:
                            continue
                        last_seq = seq
                        part = (
                            b"--" + boundary + b"\r\n"
                            + b"Content-Type: image/jpeg\r\n"
                            + f"Content-Length: {len(jpeg)}\r\n\r\n".encode("ascii")
                            + jpeg + b"\r\n"
                        )
                        self.wfile.write(part)
                        self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    return
            self._send_json(404, {"ok": False, "error": f"Unknown path: {path}"})

        def do_POST(self) -> None:
            path = urlparse(self.path).path.rstrip("/") or "/"
            try:
                body = self._read_json()
            except Exception as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
                return
            try:
                if path == "/api/control":
                    self._send_json(200, session.apply_control(body))
                    return
                if path == "/api/pointer":
                    self._send_json(200, session.apply_pointer(body))
                    return
                if path == "/api/recompile":
                    res = session.recompile()
                    self._send_json(200 if res.get("ok") else 500, res)
                    return
            except ValueError as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
                return
            self._send_json(404, {"ok": False, "error": f"Unknown path: {path}"})

    return StudioHandler


class MokuStudioServer:
    """Reusable HTTP server wrapper around MokuStudioSession."""

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 18799,
        quiet: bool = True,
        moku3d_dir: Path = MOKU3D_DIR,
    ) -> None:
        self.host = host
        self.port = int(port)
        self.quiet = quiet
        self.session = MokuStudioSession(moku3d_dir=moku3d_dir)
        self._server: _ReusableThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def address(self) -> tuple[str, int]:
        if self._server is None:
            return (self.host, self.port)
        h, p = self._server.server_address[:2]
        return (str(h), int(p))

    def start(self) -> None:
        if self._server is not None:
            return
        handler = _make_handler(self.session, self.quiet)
        self._server = _ReusableThreadingHTTPServer((self.host, self.port), handler)
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            kwargs={"poll_interval": 0.2},
            name="moku-studio-http",
            daemon=True,
        )
        self._thread.start()
        time.sleep(0.02)

    def stop(self) -> None:
        srv = self._server
        th = self._thread
        self._server = None
        self._thread = None
        if srv is not None:
            try:
                srv.shutdown()
            except Exception:
                pass
            try:
                srv.server_close()
            except Exception:
                pass
        if th is not None:
            th.join(timeout=2.0)
        self.session.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Moku 3D Studio — local live preview & debug web server.")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=18799, help="Bind port (default: 18799)")
    parser.add_argument("--open", action="store_true", help="Open browser automatically")
    parser.add_argument("--verbose", action="store_true", help="Log HTTP requests to stderr")
    args = parser.parse_args()

    studio = MokuStudioServer(host=args.host, port=args.port, quiet=not args.verbose)
    studio.start()
    host, port = studio.address
    url = f"http://{host}:{port}"
    print(f"Moku 3D Studio running at {url}  (Ctrl+C to stop)", flush=True)
    if args.open:
        webbrowser.open(url)
    try:
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        studio.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
