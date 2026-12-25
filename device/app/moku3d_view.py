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

# Default front-facing angle matching StickS3Moku3D
FRONT_YAW = 0.21
FRONT_PITCH = 0.28
# Sideways angle facing right toward the held tablet during Omni video calls
OMNI_YAW = -0.52
OMNI_PITCH = 0.24

# Mood mapping: app mood -> (3d_state, mood_fx, is_one_shot, duration_s)
MOOD_TO_3D: dict[str, tuple[int, int, bool, float]] = {
    "happy":  (ST_HAPPY,    FX_NONE,     True,  3.2),
    "cheer":  (ST_HAPPY,    FX_CONFETTI, True,  3.6),
    "angry":  (ST_ANGRY,    FX_NONE,     True,  4.5),
    "blush":  (ST_HAPPY,    FX_BLUSH,    True,  3.2),
    "hug":    (ST_WAKING,   FX_BLUSH,    True,  3.0),
    "sorry":  (ST_DIZZY,    FX_NONE,     True,  3.0),
    "cry":    (ST_SLEEPY,   FX_NONE,     True,  3.0),
    "thanks": (ST_HAPPY,    FX_BOW,      True,  3.2),
    "ok":     (ST_WAKING,   FX_NONE,     True,  2.0),
    "sleepy": (ST_SLEEPY,   FX_NONE,     False, 0.0),
    "melt":   (ST_SLEEPING, FX_NONE,     False, 0.0),
}

IDLE_TO_SLEEPY_S = 45.0
SLEEPY_TO_SLEEPING_S = 2.2
WAKING_DURATION_S = 1.25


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
    ]


def _default_lib_name() -> str:
    return "libmoku3d.dylib" if sys.platform == "darwin" else "libmoku3d.so"


def ensure_library(moku3d_dir: Path = MOKU3D_DIR) -> Path | None:
    """Locate or compile the native 3D renderer shared library."""
    src = moku3d_dir / "moku3d_engine.cpp"
    rig = moku3d_dir / "moku_rig.h"
    lib_path = moku3d_dir / _default_lib_name()
    if lib_path.is_file() and src.is_file() and rig.is_file():
        lib_mtime = lib_path.stat().st_mtime
        if lib_mtime >= src.stat().st_mtime and lib_mtime >= rig.stat().st_mtime:
            return lib_path
    if lib_path.is_file() and not src.is_file():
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
    """High-level organic animation, touch drag/poke physics, and mood mapping."""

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

        # One-shot impulses & reactions
        self._pending_poke = 0.0
        self._poke_times: list[float] = []
        self._override_state: int | None = None
        self._override_fx = FX_NONE
        self._override_until = 0.0

        # Mood transition tracking
        self._last_mood_key = ""
        self._last_mood_ts = 0.0
        self._last_state = ST_IDLE
        self._state_started_at = now
        self._cur_voice = 0.0

    @property
    def available(self) -> bool:
        return self.renderer is not None

    def note_activity(self, now: float | None = None) -> None:
        self._last_interact_at = time.monotonic() if now is None else now

    def on_drag(self, dx: float, dy: float, now: float | None = None) -> None:
        t = time.monotonic() if now is None else now
        self._dragging = True
        self._last_interact_at = t
        # Drag right turns Moku's face right (1:1 with finger); drag down tilts slightly
        self.yaw -= dx * 0.016
        self.pitch = max(-0.22, min(0.95, self.pitch + dy * 0.011))
        self._target_yaw = self.yaw
        self._target_pitch = self.pitch
        self._shear_vel += max(-18.0, min(18.0, dx * 0.42))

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

    def _choose_state(self, snap: dict[str, Any], now: float) -> tuple[int, int]:
        mood = str(snap.get("mood") or "happy").lower()
        mood_ts = float(snap.get("mood_updated_at") or 0.0)
        mode = str(snap.get("mode") or "desk")
        phase = str(snap.get("session_phase") or "")

        # React when backend/tool updates mood (even if same mood name repeated)
        if mood != self._last_mood_key or abs(mood_ts - self._last_mood_ts) > 1e-4:
            is_first = (self._last_mood_key == "")
            self._last_mood_key = mood
            self._last_mood_ts = mood_ts
            if not is_first:
                self._last_interact_at = now
                if mood in ("cheer", "happy"):
                    self._pending_poke = min(self._pending_poke, -2.4)
                elif mood == "angry":
                    self._pending_poke = min(self._pending_poke, -3.2)
                    self._shear_vel += 10.0
                st, fx, is_one_shot, dur_s = MOOD_TO_3D.get(mood, (ST_IDLE, FX_NONE, False, 0.0))
                if is_one_shot:
                    self._override_state = st
                    self._override_fx = fx
                    self._override_until = now + dur_s
                elif self._last_state in (ST_SLEEPY, ST_SLEEPING) and mood not in ("sleepy", "melt"):
                    self._override_state = ST_WAKING
                    self._override_fx = FX_NONE
                    self._override_until = now + WAKING_DURATION_S

        # Active temporary reaction (poke / wake / one-shot tool emotion)
        if self._override_state is not None and now < self._override_until:
            return (self._override_state, self._override_fx)
        self._override_state = None
        self._override_fx = FX_NONE

        # Conversation session base state
        if mode == "session":
            if phase == "connecting":
                if mood == "happy":
                    return (ST_WAKING, FX_NONE)
                return (ST_SLEEPY, FX_NONE)
            if str(snap.get("session_mode") or "") == "omni":
                return (ST_LISTENING, FX_VIDEO_CALL)
            return (ST_LISTENING, FX_NONE)

        # Desk mode: check persistent mood first
        if mood == "melt":
            return (ST_SLEEPING, FX_NONE)
        if mood == "sleepy":
            return (ST_SLEEPY, FX_NONE)

        # Automatic organic sleep when left untouched on desk
        idle_s = max(0.0, now - self._last_interact_at)
        if idle_s >= IDLE_TO_SLEEPY_S + SLEEPY_TO_SLEEPING_S:
            return (ST_SLEEPING, FX_NONE)
        if idle_s >= IDLE_TO_SLEEPY_S:
            return (ST_SLEEPY, FX_NONE)

        # Gentle desk ambient state
        st, fx, is_one_shot, _ = MOOD_TO_3D.get(mood, (ST_IDLE, FX_NONE, False, 0.0))
        if is_one_shot:
            return (ST_IDLE, FX_NONE)
        return (st, fx)

    def build_params(self, snap: dict[str, Any], now: float | None = None, voice_level: float = 0.0) -> Moku3DParams:
        t = time.monotonic() if now is None else now
        dt = max(0.001, min(0.06, t - self._last_render_at))
        self._last_render_at = t

        st, fx = self._choose_state(snap, t)
        if st != self._last_state:
            self._last_state = st
            self._state_started_at = t

        # Smooth jelly shear spring-damper
        self._shear_vel += (-self.shear * 110.0 - self._shear_vel * 11.0) * dt
        self.shear = max(-6.5, min(6.5, self.shear + self._shear_vel * dt))

        # Smooth return to front (or sideways Omni tablet) view + organic idle look-around
        is_omni_session = (str(snap.get("mode") or "") == "session" and str(snap.get("session_mode") or "") == "omni")
        rest_yaw = OMNI_YAW if is_omni_session else FRONT_YAW
        rest_pitch = OMNI_PITCH if is_omni_session else FRONT_PITCH
        if not self._dragging:
            self._target_yaw = rest_yaw
            self._target_pitch = rest_pitch
            wander_yaw = 0.0
            wander_pitch = 0.0
            if st in (ST_IDLE, ST_LISTENING):
                amp = 0.10 if is_omni_session else 0.20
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
