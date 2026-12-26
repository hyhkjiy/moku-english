#!/usr/bin/env python3
"""Python ctypes wrapper and organic animation/touch controller for native 3D Liquid Moku."""
from __future__ import annotations

import ctypes
import math
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
MOKU3D_DIR = SCRIPT_DIR / "moku3d"

# Enum values matching moku_rig.h MokuState
ST_IDLE = 0
ST_HAPPY = 1
ST_LISTENING = 2
ST_WORKING = 3
ST_ANGRY = 4
ST_DIZZY = 5
ST_SLEEPY = 6
ST_SLEEPING = 7
ST_WAKING = 8

FX_NONE = 0
FX_CONFETTI = 1
FX_BLUSH = 2
FX_BOW = 3
FX_VIDEO_CALL = 4
FX_SPEAKING = 5
FX_CRY = 6
FX_CONFUSED = 7
FX_HINT = 8
FX_CURIOUS = 9
FX_MELT = 10
FX_HUG = 11
FX_FLAME_UP = 12
FX_PETTING = 13
FX_OK_NOD = 14

FLAG_HOLD_TABLET = 1

# Default front-facing angle matching StickS3Moku3D
FRONT_YAW = 0.21
FRONT_PITCH = 0.28
# Sideways angle facing right toward the held tablet during Omni video calls
OMNI_YAW = -0.52
OMNI_PITCH = 0.24

# Mood mapping: app mood -> (3d_state, mood_fx, is_one_shot, duration_s)
MOOD_TO_3D: dict[str, tuple[int, int, bool, float]] = {
    "happy":     (ST_HAPPY,     FX_NONE,     True,  3.2),
    "cheer":     (ST_HAPPY,     FX_CONFETTI, True,  3.6),
    "flame_up":  (ST_HAPPY,     FX_FLAME_UP, True,  3.8),
    "angry":     (ST_ANGRY,     FX_NONE,     True,  4.5),
    "blush":     (ST_HAPPY,     FX_BLUSH,    True,  3.2),
    "hug":       (ST_HAPPY,     FX_HUG,      True,  3.2),
    "ok":        (ST_IDLE,      FX_OK_NOD,   True,  2.2),
    "sorry":     (ST_IDLE,      FX_HINT,     True,  3.4),
    "confused":  (ST_IDLE,      FX_CONFUSED, True,  3.4),
    "dizzy":     (ST_DIZZY,     FX_NONE,     True,  3.0),
    "cry":       (ST_SLEEPY,    FX_CRY,      True,  3.4),
    "thanks":    (ST_HAPPY,     FX_BOW,      True,  3.2),
    "curious":   (ST_IDLE,      FX_CURIOUS,  True,  3.2),
    "working":   (ST_WORKING,   FX_NONE,     False, 0.0),
    "speaking":  (ST_IDLE,      FX_SPEAKING, False, 0.0),
    "listening": (ST_LISTENING, FX_NONE,     False, 0.0),
    "sleepy":    (ST_SLEEPY,    FX_NONE,     False, 0.0),
    "melt":      (ST_SLEEPING,  FX_MELT,     False, 0.0),
}

STATE_SPECS: list[dict[str, Any]] = [
    {"id": ST_IDLE,      "key": "idle",      "label": "Idle 待机",     "desc": "呼吸起伏与眨眼"},
    {"id": ST_HAPPY,     "key": "happy",     "label": "Happy 开心",    "desc": "举手连续弹跳与小碎步"},
    {"id": ST_LISTENING, "key": "listening", "label": "Listening 聆听", "desc": "右耳拉长变雷达耳 + 声波圈"},
    {"id": ST_WORKING,   "key": "working",   "label": "Working 敲键盘", "desc": "召出全息键盘记笔记/伴写"},
    {"id": ST_ANGRY,     "key": "angry",     "label": "Angry 生气",    "desc": "红火跺脚震拳 + 粒子爆开"},
    {"id": ST_DIZZY,     "key": "dizzy",     "label": "Dizzy 晕眩",    "desc": "头顶旋转青橙星环"},
    {"id": ST_SLEEPY,    "key": "sleepy",    "label": "Sleepy 犯困",   "desc": "垂耳前倾揉眼"},
    {"id": ST_SLEEPING,  "key": "sleeping",  "label": "Sleeping 熟睡", "desc": "压扁成团飘出 Z 字"},
    {"id": ST_WAKING,    "key": "waking",    "label": "Waking 醒来",   "desc": "弹起举手伸懒腰"},
]

FX_SPECS: list[dict[str, Any]] = [
    {"id": FX_NONE,       "key": "none",       "label": "无特效"},
    {"id": FX_CONFETTI,   "key": "confetti",   "label": "撒花 Confetti"},
    {"id": FX_BLUSH,      "key": "blush",      "label": "脸红 Blush"},
    {"id": FX_BOW,        "key": "bow",        "label": "鞠躬 Bow"},
    {"id": FX_VIDEO_CALL, "key": "video_call", "label": "举平板 Video"},
    {"id": FX_SPEAKING,   "key": "speaking",   "label": "开口说话 Speak"},
    {"id": FX_CRY,        "key": "cry",        "label": "落泪 Cry"},
    {"id": FX_CONFUSED,   "key": "confused",   "label": "疑惑 ? Confused"},
    {"id": FX_HINT,       "key": "hint",       "label": "灵感灯泡 Hint"},
    {"id": FX_CURIOUS,    "key": "curious",    "label": "好奇 ! Curious"},
    {"id": FX_MELT,       "key": "melt",       "label": "融化 Melt"},
    {"id": FX_HUG,        "key": "hug",        "label": "抱抱爱心 Hug"},
    {"id": FX_FLAME_UP,   "key": "flame_up",   "label": "魂火燃爆 FlameUp"},
    {"id": FX_PETTING,    "key": "petting",    "label": "撸头呼噜 Petting"},
    {"id": FX_OK_NOD,     "key": "ok_nod",     "label": "点头确认 OkNod"},
]

MOOD_SPECS: list[dict[str, Any]] = [
    {"mood": "happy",     "label": "开心",   "group": "core",     "phrase": "Nice! Tell me more"},
    {"mood": "cheer",     "label": "撒花",   "group": "core",     "phrase": "Nailed it! +1 Flame"},
    {"mood": "flame_up",  "label": "魂火燃爆", "group": "extended", "phrase": "Streak UP! Keep blazing!"},
    {"mood": "ok",        "label": "点头确认", "group": "core",     "phrase": "Got it! Well said"},
    {"mood": "blush",     "label": "害羞脸红", "group": "core",     "phrase": "Aww, thanks!"},
    {"mood": "hug",       "label": "张臂抱抱", "group": "core",     "phrase": "Hey! Ready to chat?"},
    {"mood": "sorry",     "label": "纠错提示", "group": "core",     "phrase": 'Try: "I\'m swamped"'},
    {"mood": "confused",  "label": "疑惑问号", "group": "extended", "phrase": "Wait, say that again?"},
    {"mood": "curious",   "label": "好奇打量", "group": "extended", "phrase": "Ooh! What's that?"},
    {"mood": "speaking",  "label": "开口说话", "group": "extended", "phrase": "Coffee sounds great today!"},
    {"mood": "listening", "label": "聆听声波", "group": "extended", "phrase": "I'm all ears!"},
    {"mood": "working",   "label": "敲键记笔记", "group": "extended", "phrase": "Taking notes..."},
    {"mood": "angry",     "label": "红火生气", "group": "core",     "phrase": "No Chinese! Try EN!"},
    {"mood": "dizzy",     "label": "头晕星环", "group": "extended", "phrase": "Whoa, too fast!"},
    {"mood": "cry",       "label": "委屈落泪", "group": "core",     "phrase": "Oops, try again?"},
    {"mood": "thanks",    "label": "鞠躬致谢", "group": "core",     "phrase": "Great talk today!"},
    {"mood": "sleepy",    "label": "犯困揉眼", "group": "core",     "phrase": "Waking up..."},
    {"mood": "melt",      "label": "濒灭融化", "group": "core",     "phrase": "Feed me English!"},
]

IDLE_TO_SLEEPY_S = 45.0
SLEEPY_TO_SLEEPING_S = 2.2
WAKING_DURATION_S = 1.25

IDLE_FIDGET_START_S = 12.0
IDLE_FIDGET_PERIOD_S = 14.0
IDLE_FIDGET_DUR_S = 2.8
IDLE_FIDGET_SEQ: tuple[tuple[int, int], ...] = (
    (ST_IDLE,    FX_CURIOUS),
    (ST_WORKING, FX_NONE),
    (ST_HAPPY,   FX_NONE),
    (ST_IDLE,    FX_OK_NOD),
)


def streak_flame_scale(streak_days: int, flame_status: str = "lit") -> float:
    """Map consecutive practice streak days and decay status to soul-flame height multiplier."""
    status = str(flame_status or "").strip().lower()
    if status == "melting":
        return 0.55
    if status == "dim":
        return 0.72
    days = max(0, int(streak_days or 0))
    if days <= 0:
        return 0.85
    if days <= 2:
        return 1.0
    if days <= 6:
        return 1.14
    return 1.26


class Moku3DParams(ctypes.Structure):
    _fields_ = [
        ("state", ctypes.c_int),
        ("mood_fx", ctypes.c_int),
        ("time_s", ctypes.c_float),
        ("state_age_s", ctypes.c_float),
        ("dt_s", ctypes.c_float),
        ("yaw", ctypes.c_float),
        ("pitch", ctypes.c_float),
        ("shear", ctypes.c_float),
        ("voice_level", ctypes.c_float),
        ("poke_impulse", ctypes.c_float),
        ("flame_scale", ctypes.c_float),
        ("flags", ctypes.c_int),
    ]


def _default_lib_name() -> str:
    return "libmoku3d.dylib" if sys.platform == "darwin" else "libmoku3d.so"


def ensure_library(moku3d_dir: Path = MOKU3D_DIR, force: bool = False) -> Path | None:
    """Locate or compile the native 3D renderer shared library."""
    src = moku3d_dir / "moku3d_engine.cpp"
    rig = moku3d_dir / "moku_rig.h"
    lib_path = moku3d_dir / _default_lib_name()
    if not force and lib_path.is_file() and src.is_file() and rig.is_file():
        lib_mtime = lib_path.stat().st_mtime
        if lib_mtime >= src.stat().st_mtime and lib_mtime >= rig.stat().st_mtime:
            return lib_path
    if not force and lib_path.is_file() and not src.is_file():
        return lib_path
    if not src.is_file() or not rig.is_file():
        return None
    cmd = ["g++", "-O3", "-std=c++17", "-shared", "-fPIC", str(src), "-o", str(lib_path), "-lm"]
    try:
        subprocess.run(cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
        return lib_path if lib_path.is_file() else None
    except Exception:
        return None


class Moku3DRenderer:
    """Thin zero-alloc ctypes binding around libmoku3d supporting dynamic sizes up to max_w x max_h."""

    def __init__(self, width: int = 300, height: int = 260, lib_path: Path | None = None) -> None:
        self.width = int(width)
        self.height = int(height)
        resolved = lib_path if lib_path is not None else ensure_library()
        if resolved is None or not Path(resolved).is_file():
            raise RuntimeError("Native moku3d library unavailable")
        self.lib_path = Path(resolved)
        self._lib = ctypes.CDLL(str(self.lib_path))
        self._lib.moku3d_reset.argtypes = []
        self._lib.moku3d_reset.restype = None
        self._lib.moku3d_render_rgb888.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.POINTER(Moku3DParams),
        ]
        self._lib.moku3d_render_rgb888.restype = None
        self._buf = ctypes.create_string_buffer(self.width * self.height * 3)
        self._lib.moku3d_reset()

    def reset(self) -> None:
        self._lib.moku3d_reset()

    def render_raw(self, params: Moku3DParams, width: int | None = None, height: int | None = None) -> ctypes.Array:
        rw = self.width if width is None else min(self.width, int(width))
        rh = self.height if height is None else min(self.height, int(height))
        self._lib.moku3d_render_rgb888(self._buf, rw, rh, ctypes.byref(params))
        return self._buf

    def render_bytes(self, params: Moku3DParams, width: int | None = None, height: int | None = None) -> bytes:
        rw = self.width if width is None else min(self.width, int(width))
        rh = self.height if height is None else min(self.height, int(height))
        self.render_raw(params, rw, rh)
        return self._buf.raw[: rw * rh * 3]


class Moku3DController:
    """High-level organic animation, touch drag/pet/shake/poke physics, and mood mapping."""

    def __init__(self, width: int = 300, height: int = 260, lib_path: Path | None = None) -> None:
        self.width = int(width)
        self.height = int(height)
        self.renderer: Moku3DRenderer | None = None
        try:
            self.renderer = Moku3DRenderer(width, height, lib_path=lib_path)
        except Exception:
            self.renderer = None

        now = time.monotonic()
        self._start_at = now
        self._last_render_at = now
        self._last_interact_at = now

        # Orientation & jelly shear
        self.yaw = FRONT_YAW
        self.pitch = FRONT_PITCH
        self._target_yaw = FRONT_YAW
        self._target_pitch = FRONT_PITCH
        self.shear = 0.0
        self._shear_vel = 0.0
        self._dragging = False
        self._drag_history: list[tuple[float, float]] = []

        # One-shot impulses & reactions
        self._pending_poke = 0.0
        self._poke_times: list[float] = []
        self._override_state: int | None = None
        self._override_fx = FX_NONE
        self._override_until = 0.0
        self._fidget_idx = 0

        # Debug override (for local Web studio raw matrix inspection)
        self._debug_state: int | None = None
        self._debug_fx: int | None = None
        self._debug_flags: int | None = None
        self._lock_state = False

        # Mood & burst transition tracking
        self._last_mood_key = ""
        self._last_mood_ts = 0.0
        self._last_flame_burst_seq = 0
        self._last_state = ST_IDLE
        self._last_fx = FX_NONE
        self._last_flags = 0
        self._last_flame_scale = 1.0
        self._state_started_at = now
        self._cur_voice = 0.0

    @property
    def available(self) -> bool:
        return self.renderer is not None

    def reload_library(self, lib_path: Path) -> None:
        """Swap in a freshly compiled native library."""
        self.renderer = Moku3DRenderer(self.width, self.height, lib_path=lib_path)

    def note_activity(self, now: float | None = None) -> None:
        self._last_interact_at = time.monotonic() if now is None else now

    def set_debug_override(
        self,
        state: int | None = None,
        fx: int | None = None,
        flags: int | None = None,
        lock: bool | None = None,
    ) -> None:
        self._debug_state = state
        self._debug_fx = fx
        self._debug_flags = flags
        if lock is not None:
            self._lock_state = bool(lock)
        if state is not None or fx is not None:
            self._override_state = None
            self._override_fx = FX_NONE
            self._override_until = 0.0

    def set_lock(self, locked: bool) -> None:
        self._lock_state = bool(locked)

    def debug_status(self) -> dict[str, Any]:
        return {
            "state": self._last_state,
            "mood_fx": self._last_fx,
            "flags": self._last_flags,
            "flame_scale": round(self._last_flame_scale, 3),
            "yaw": round(self.yaw, 3),
            "pitch": round(self.pitch, 3),
            "shear": round(self.shear, 3),
            "voice_level": round(self._cur_voice, 3),
            "locked": self._lock_state,
            "raw_override": self._debug_state is not None or self._debug_fx is not None,
        }

    def on_pet(self, now: float | None = None) -> str:
        t = time.monotonic() if now is None else now
        self._last_interact_at = t
        self._drag_history.clear()
        self._pending_poke = min(self._pending_poke, -1.6)
        self._override_state = ST_HAPPY
        self._override_fx = FX_PETTING
        self._override_until = t + 2.6
        return "petting"

    def on_shake(self, now: float | None = None) -> str:
        t = time.monotonic() if now is None else now
        self._last_interact_at = t
        self._drag_history.clear()
        self._pending_poke = min(self._pending_poke, -3.2)
        self._shear_vel += 14.0
        self._override_state = ST_DIZZY
        self._override_fx = FX_NONE
        self._override_until = t + 2.8
        return "dizzy"

    def trigger_fidget(self, now: float | None = None) -> str:
        t = time.monotonic() if now is None else now
        self._last_interact_at = t
        st, fx = IDLE_FIDGET_SEQ[self._fidget_idx % len(IDLE_FIDGET_SEQ)]
        self._fidget_idx += 1
        self._override_state = st
        self._override_fx = fx
        self._override_until = t + IDLE_FIDGET_DUR_S
        return f"fidget:{st}:{fx}"

    def on_drag(self, dx: float, dy: float, now: float | None = None) -> str | None:
        t = time.monotonic() if now is None else now
        self._dragging = True
        self._last_interact_at = t
        # Drag right turns Moku's face right (1:1 with finger); drag down tilts slightly
        self.yaw -= dx * 0.016
        self.pitch = max(-0.22, min(0.95, self.pitch + dy * 0.011))
        self._target_yaw = self.yaw
        self._target_pitch = self.pitch
        self._shear_vel += max(-18.0, min(18.0, dx * 0.42))

        # Track horizontal reversals inside a 1.1s sliding window for petting vs shake-dizzy
        if abs(dx) >= 1.5:
            self._drag_history.append((t, float(dx)))
            self._drag_history = [(ts, vx) for ts, vx in self._drag_history if t - ts <= 1.1]
            flips = 0
            prev_sign = 0
            total_abs_dx = 0.0
            for _, vx in self._drag_history:
                total_abs_dx += abs(vx)
                sign = 1 if vx > 0 else -1
                if prev_sign != 0 and sign != prev_sign:
                    flips += 1
                prev_sign = sign
            if flips >= 2 and total_abs_dx >= 34.0:
                avg_abs_dx = total_abs_dx / len(self._drag_history)
                span_s = max(0.08, self._drag_history[-1][0] - self._drag_history[0][0])
                speed_px_s = total_abs_dx / span_s
                if total_abs_dx >= 85.0 and (avg_abs_dx >= 18.0 or speed_px_s >= 260.0):
                    return self.on_shake(t)
                if avg_abs_dx < 18.0 and speed_px_s < 260.0:
                    return self.on_pet(t)
        return None

    def on_release(self, now: float | None = None) -> None:
        t = time.monotonic() if now is None else now
        self._dragging = False
        self._last_interact_at = t
        # Gently spring back toward the closest front-facing yaw multiple
        delta = math.atan2(math.sin(self.yaw - FRONT_YAW), math.cos(self.yaw - FRONT_YAW))
        self.yaw = FRONT_YAW + delta
        self._target_yaw = FRONT_YAW
        self._target_pitch = FRONT_PITCH

    def on_poke(self, now: float | None = None) -> str:
        t = time.monotonic() if now is None else now
        was_sleeping = self._last_state in (ST_SLEEPY, ST_SLEEPING)
        self._last_interact_at = t
        self._pending_poke = -4.2
        self._shear_vel += 9.5 if (len(self._poke_times) % 2 == 0) else -9.5

        self._poke_times = [pt for pt in self._poke_times if t - pt <= 3.0]
        self._poke_times.append(t)

        if was_sleeping:
            self._override_state = ST_WAKING
            self._override_fx = FX_NONE
            self._override_until = t + WAKING_DURATION_S
            return "waking"
        if len(self._poke_times) >= 4:
            self._poke_times.clear()
            self._override_state = ST_ANGRY
            self._override_fx = FX_NONE
            self._override_until = t + 2.4
            return "angry"
        if len(self._poke_times) % 2 == 0:
            self._override_state = ST_HAPPY
            self._override_fx = FX_BLUSH
            self._override_until = t + 1.5
            return "blush"
        self._override_state = ST_HAPPY
        self._override_fx = FX_NONE
        self._override_until = t + 1.2
        return "happy"

    def _choose_state(self, snap: dict[str, Any], now: float) -> tuple[int, int, int]:
        is_omni_session = (str(snap.get("mode") or "") == "session" and str(snap.get("session_mode") or "") == "omni")
        phase = str(snap.get("session_phase") or "")
        omni_flag = FLAG_HOLD_TABLET if (is_omni_session and phase == "active") else 0

        # Raw debug override from local Web Studio takes top priority
        if self._debug_state is not None or self._debug_fx is not None:
            st = ST_IDLE if self._debug_state is None else int(self._debug_state)
            fx = FX_NONE if self._debug_fx is None else int(self._debug_fx)
            fl = omni_flag if self._debug_flags is None else int(self._debug_flags)
            return (st, fx, fl)

        mood = str(snap.get("mood") or "happy").lower()
        mood_ts = float(snap.get("mood_updated_at") or 0.0)
        mode = str(snap.get("mode") or "desk")

        # React to streak / all-cards-mastered flame burst signal
        burst_seq = int(snap.get("flame_burst_seq") or 0)
        if burst_seq != self._last_flame_burst_seq:
            is_first_burst = (self._last_flame_burst_seq == 0 and burst_seq == 0)
            self._last_flame_burst_seq = burst_seq
            if not is_first_burst and burst_seq > 0:
                self._last_interact_at = now
                self._pending_poke = min(self._pending_poke, -2.6)
                self._override_state = ST_HAPPY
                self._override_fx = FX_FLAME_UP
                self._override_until = now + 3.5

        # React when backend/tool updates mood (even if same mood name repeated)
        if mood != self._last_mood_key or abs(mood_ts - self._last_mood_ts) > 1e-4:
            is_first = (self._last_mood_key == "")
            self._last_mood_key = mood
            self._last_mood_ts = mood_ts
            if not is_first:
                self._last_interact_at = now
                if mood in ("cheer", "happy", "flame_up"):
                    self._pending_poke = min(self._pending_poke, -2.4)
                elif mood == "angry":
                    self._pending_poke = min(self._pending_poke, -3.2)
                    self._shear_vel += 10.0
                st, fx, is_one_shot, dur_s = MOOD_TO_3D.get(mood, (ST_IDLE, FX_NONE, False, 0.0))
                if is_one_shot and not self._lock_state:
                    self._override_state = st
                    self._override_fx = fx
                    self._override_until = now + dur_s
                elif self._last_state in (ST_SLEEPY, ST_SLEEPING) and mood not in ("sleepy", "melt") and not self._lock_state:
                    self._override_state = ST_WAKING
                    self._override_fx = FX_NONE
                    self._override_until = now + WAKING_DURATION_S
                elif not is_one_shot:
                    self._override_state = None
                    self._override_fx = FX_NONE
                    self._override_until = 0.0

        # Active temporary reaction (poke / pet / shake / wake / fidget / one-shot tool emotion)
        if self._override_state is not None:
            if self._lock_state or now < self._override_until:
                return (self._override_state, self._override_fx, omni_flag)
            self._override_state = None
            self._override_fx = FX_NONE

        # Locked preview mode holds current mapped mood indefinitely
        if self._lock_state:
            st, fx, _, _ = MOOD_TO_3D.get(mood, (ST_IDLE, FX_NONE, False, 0.0))
            return (st, fx, omni_flag)

        # Conversation session base state
        if mode == "session":
            if phase == "connecting":
                if mood == "happy":
                    return (ST_WAKING, FX_NONE, 0)
                return (ST_SLEEPY, FX_NONE, 0)
            if snap.get("working_active"):
                return (ST_WORKING, FX_NONE, omni_flag)
            if snap.get("speaking_active"):
                return (ST_IDLE, FX_SPEAKING, omni_flag)
            if snap.get("vision_busy"):
                return (ST_IDLE, FX_CURIOUS, omni_flag)
            if is_omni_session:
                return (ST_LISTENING, FX_VIDEO_CALL, FLAG_HOLD_TABLET)
            return (ST_LISTENING, FX_NONE, 0)

        # Desk mode: brief note-taking trigger (e.g., saving vocab card)
        if snap.get("working_active"):
            return (ST_WORKING, FX_NONE, 0)

        # Desk mode: check persistent mood first
        st, fx, is_one_shot, _ = MOOD_TO_3D.get(mood, (ST_IDLE, FX_NONE, False, 0.0))
        if not is_one_shot and mood in ("melt", "sleepy", "working", "listening", "speaking"):
            return (st, fx, 0)

        # Desk mode: 24h dim (sleepy) / 48h melting (melt) soul-flame decay when idle
        flame_status = str(snap.get("flame_status") or "").strip().lower()
        idle_s = max(0.0, now - self._last_interact_at)
        if flame_status == "melting":
            return (ST_SLEEPING, FX_MELT, 0)
        if flame_status == "dim":
            if idle_s >= IDLE_TO_SLEEPY_S + SLEEPY_TO_SLEEPING_S:
                return (ST_SLEEPING, FX_NONE, 0)
            return (ST_SLEEPY, FX_NONE, 0)

        # Automatic organic sleep when left untouched on desk
        if idle_s >= IDLE_TO_SLEEPY_S + SLEEPY_TO_SLEEPING_S:
            return (ST_SLEEPING, FX_NONE, 0)
        if idle_s >= IDLE_TO_SLEEPY_S:
            return (ST_SLEEPY, FX_NONE, 0)

        # Periodic ambient desk fidgets between 12s and 45s (does NOT reset _last_interact_at)
        if idle_s >= IDLE_FIDGET_START_S:
            offset = idle_s - IDLE_FIDGET_START_S
            cycle_idx = int(offset // IDLE_FIDGET_PERIOD_S)
            in_cycle = offset % IDLE_FIDGET_PERIOD_S
            if in_cycle < IDLE_FIDGET_DUR_S:
                fst, ffx = IDLE_FIDGET_SEQ[cycle_idx % len(IDLE_FIDGET_SEQ)]
                return (fst, ffx, 0)

        return (ST_IDLE, FX_NONE, 0)

    def build_params(self, snap: dict[str, Any], now: float | None = None, voice_level: float = 0.0) -> Moku3DParams:
        t = time.monotonic() if now is None else now
        dt = max(0.001, min(0.06, t - self._last_render_at))
        self._last_render_at = t

        st, fx, flags = self._choose_state(snap, t)
        if st != self._last_state:
            self._last_state = st
            self._state_started_at = t
        self._last_fx = fx
        self._last_flags = flags

        # Streak-based soul flame height multiplier (optional direct override via snap['flame_scale'])
        explicit_fs = snap.get("flame_scale")
        flame_status = str(snap.get("flame_status") or "lit")
        if explicit_fs is not None:
            try:
                fs = float(explicit_fs)
                flame_scale = max(0.4, min(1.7, fs)) if fs > 0.05 else 1.0
            except (TypeError, ValueError):
                flame_scale = streak_flame_scale(int(snap.get("streak_days") or 0), flame_status=flame_status)
        else:
            flame_scale = streak_flame_scale(int(snap.get("streak_days") or 0), flame_status=flame_status)
        self._last_flame_scale = flame_scale

        # Smooth jelly shear spring-damper
        self._shear_vel += (-self.shear * 110.0 - self._shear_vel * 11.0) * dt
        self.shear = max(-6.5, min(6.5, self.shear + self._shear_vel * dt))

        # Smooth return to front (or sideways Omni tablet) view + organic idle look-around
        hold_tablet = (fx == FX_VIDEO_CALL) or bool(flags & FLAG_HOLD_TABLET)
        rest_yaw = OMNI_YAW if hold_tablet else FRONT_YAW
        rest_pitch = OMNI_PITCH if hold_tablet else FRONT_PITCH
        if not self._dragging:
            self._target_yaw = rest_yaw
            self._target_pitch = rest_pitch
            wander_yaw = 0.0
            wander_pitch = 0.0
            if st in (ST_IDLE, ST_LISTENING) and fx not in (FX_CONFUSED, FX_BOW, FX_CURIOUS):
                amp = 0.10 if hold_tablet else 0.20
                wander_yaw = amp * math.sin(t * 0.65) + 0.05 * math.sin(t * 1.43)
                wander_pitch = 0.04 * math.sin(t * 0.92)
            elif st == ST_WORKING:
                wander_yaw = 0.08 * math.sin(t * 1.1)
            k = min(1.0, dt * 4.2)
            self.yaw += (self._target_yaw + wander_yaw - self.yaw) * k
            self.pitch += (self._target_pitch + wander_pitch - self.pitch) * k

        # Smooth audio voice energy
        target_v = max(0.0, min(1.0, float(voice_level)))
        vk = min(1.0, dt * (10.0 if target_v > self._cur_voice else 4.0))
        self._cur_voice += (target_v - self._cur_voice) * vk

        poke = self._pending_poke
        self._pending_poke = 0.0

        return Moku3DParams(
            state=st,
            mood_fx=fx,
            time_s=t - self._start_at,
            state_age_s=t - self._state_started_at,
            dt_s=dt,
            yaw=self.yaw,
            pitch=self.pitch,
            shear=self.shear,
            voice_level=self._cur_voice,
            poke_impulse=poke,
            flame_scale=flame_scale,
            flags=flags,
        )

    def render_maix_image(
        self,
        image_mod: Any,
        snap: dict[str, Any],
        now: float | None = None,
        voice_level: float = 0.0,
        width: int | None = None,
        height: int | None = None,
    ):
        if self.renderer is None:
            return None
        rw = self.width if width is None else min(self.width, int(width))
        rh = self.height if height is None else min(self.height, int(height))
        params = self.build_params(snap, now=now, voice_level=voice_level)
        raw = self.renderer.render_bytes(params, width=rw, height=rh)
        return image_mod.from_bytes(rw, rh, image_mod.Format.FMT_RGB888, raw)
