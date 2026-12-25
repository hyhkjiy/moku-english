#!/usr/bin/env python3
"""Unit tests for native 3D Liquid Moku engine and organic touch controller."""
from __future__ import annotations

import sys
import time
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
APP_DIR = REPO_ROOT / "device" / "app"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from moku3d_view import (
    FRONT_PITCH,
    FRONT_YAW,
    FX_BLUSH,
    FX_BOW,
    FX_CONFETTI,
    FX_NONE,
    FX_VIDEO_CALL,
    IDLE_TO_SLEEPY_S,
    Moku3DController,
    Moku3DParams,
    Moku3DRenderer,
    OMNI_YAW,
    SLEEPY_TO_SLEEPING_S,
    ST_ANGRY,
    ST_HAPPY,
    ST_IDLE,
    ST_LISTENING,
    ST_SLEEPING,
    ST_SLEEPY,
    ST_WAKING,
    ensure_library,
)


class TestMoku3DEngine(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.lib_path = ensure_library()
        assert cls.lib_path is not None, "Failed to compile native moku3d library"
        cls.renderer = Moku3DRenderer(300, 260, lib_path=cls.lib_path)

    def test_all_states_and_fx_render_valid_rgb888(self) -> None:
        expected_len = 300 * 260 * 3
        cases = [(st, FX_NONE) for st in range(9)] + [
            (ST_HAPPY, FX_CONFETTI),
            (ST_HAPPY, FX_BLUSH),
            (ST_HAPPY, FX_BOW),
        ]
        for st, fx in cases:
            self.renderer.reset()
            params = Moku3DParams(
                state=st,
                mood_fx=fx,
                time_s=0.45,
                state_age_s=0.45,
                dt_s=0.04,
                yaw=FRONT_YAW,
                pitch=FRONT_PITCH,
                shear=0.0,
                voice_level=0.6 if st == ST_LISTENING else 0.0,
                poke_impulse=0.0,
            )
            t0 = time.monotonic()
            raw = self.renderer.render_bytes(params)
            elapsed_ms = (time.monotonic() - t0) * 1000.0
            self.assertEqual(len(raw), expected_len)
            # Top-left corner must be warm paper #FAF6EE
            self.assertEqual(tuple(raw[0:3]), (250, 246, 238))
            # Center region should contain rendered dark Moku pixels (not blank paper)
            mid_idx = (160 * 300 + 150) * 3
            self.assertNotEqual(tuple(raw[mid_idx : mid_idx + 3]), (250, 246, 238))
            self.assertLess(elapsed_ms, 50.0)

    def test_yaw_rotation_changes_pixels(self) -> None:
        self.renderer.reset()
        p_front = Moku3DParams(ST_IDLE, FX_NONE, 0.2, 0.2, 0.04, 0.0, 0.25, 0.0, 0.0, 0.0)
        raw_front = self.renderer.render_bytes(p_front)
        self.renderer.reset()
        p_side = Moku3DParams(ST_IDLE, FX_NONE, 0.2, 0.2, 0.04, 1.57, 0.25, 0.0, 0.0, 0.0)
        raw_side = self.renderer.render_bytes(p_side)
        self.assertNotEqual(raw_front, raw_side)

    def test_controller_drag_poke_angry_and_idle_sleep(self) -> None:
        ctrl = Moku3DController(300, 260, lib_path=self.lib_path)
        self.assertTrue(ctrl.available)
        t0 = 100.0
        ctrl._last_render_at = t0
        ctrl._last_interact_at = t0
        snap = {"mood": "happy", "mode": "desk", "mood_updated_at": 1.0}

        # Initial desk state
        p = ctrl.build_params(snap, now=t0)
        self.assertEqual(p.state, ST_IDLE)

        # Drag right rotates yaw negatively (Moku's face follows finger right!) & injects jelly shear
        yaw0 = ctrl.yaw
        ctrl.on_drag(40.0, -10.0, now=t0 + 0.04)
        self.assertLess(ctrl.yaw, yaw0)
        p_drag = ctrl.build_params(snap, now=t0 + 0.08)
        self.assertNotEqual(p_drag.shear, 0.0)
        ctrl.on_release(now=t0 + 0.12)

        # Four rapid pokes trigger angry reaction
        self.assertEqual(ctrl.on_poke(now=t0 + 0.2), "happy")
        self.assertEqual(ctrl.on_poke(now=t0 + 0.4), "blush")
        self.assertEqual(ctrl.on_poke(now=t0 + 0.6), "happy")
        self.assertEqual(ctrl.on_poke(now=t0 + 0.8), "angry")
        p_angry = ctrl.build_params(snap, now=t0 + 0.85)
        self.assertEqual(p_angry.state, ST_ANGRY)

        # Untouched idle progression -> sleepy -> sleeping -> poke wakes
        t_sleepy = t0 + 0.8 + IDLE_TO_SLEEPY_S + 0.5
        ctrl._override_until = 0.0
        self.assertEqual(ctrl.build_params(snap, now=t_sleepy).state, ST_SLEEPY)
        t_asleep = t0 + 0.8 + IDLE_TO_SLEEPY_S + SLEEPY_TO_SLEEPING_S + 0.5
        self.assertEqual(ctrl.build_params(snap, now=t_asleep).state, ST_SLEEPING)
        self.assertEqual(ctrl.on_poke(now=t_asleep + 0.5), "waking")
        self.assertEqual(ctrl.build_params(snap, now=t_asleep + 0.6).state, ST_WAKING)

        # Active session defaults to Listening with voice level
        sess_snap = {"mood": "hug", "mode": "session", "session_phase": "active", "mood_updated_at": 2.0}
        ctrl.build_params(sess_snap, now=t_asleep + 1.0, voice_level=0.8)  # triggers hug one-shot
        p_after = ctrl.build_params(sess_snap, now=t_asleep + 4.5, voice_level=0.8)
        self.assertEqual(p_after.state, ST_LISTENING)
        self.assertGreater(p_after.voice_level, 0.05)

    def test_smooth_state_transition_and_dynamic_viewport(self) -> None:
        self.renderer.reset()
        # Warm up Idle state
        for i in range(10):
            p_idle = Moku3DParams(ST_IDLE, FX_NONE, i * 0.04, i * 0.04, 0.04, FRONT_YAW, FRONT_PITCH, 0.0, 0.0, 0.0)
            self.renderer.render_bytes(p_idle, width=300, height=208)

        # Switch to Angry and confirm gradual blend (frame 1 != frame 6 != frame 25)
        f1 = self.renderer.render_bytes(
            Moku3DParams(ST_ANGRY, FX_NONE, 0.44, 0.04, 0.04, FRONT_YAW, FRONT_PITCH, 0.0, 0.0, 0.0),
            width=300, height=208,
        )
        for k in range(5):
            t = 0.48 + k * 0.04
            f6 = self.renderer.render_bytes(
                Moku3DParams(ST_ANGRY, FX_NONE, t, t - 0.40, 0.04, FRONT_YAW, FRONT_PITCH, 0.0, 0.0, 0.0),
                width=300, height=208,
            )
        for k in range(20):
            t = 0.68 + k * 0.04
            f25 = self.renderer.render_bytes(
                Moku3DParams(ST_ANGRY, FX_NONE, t, t - 0.40, 0.04, FRONT_YAW, FRONT_PITCH, 0.0, 0.0, 0.0),
                width=300, height=208,
            )
        self.assertEqual(len(f1), 300 * 208 * 3)
        self.assertNotEqual(f1, f6)
        self.assertNotEqual(f6, f25)

    def test_omni_video_call_sideways_pose(self) -> None:
        ctrl = Moku3DController(300, 260, lib_path=self.lib_path)
        t0 = 200.0
        ctrl._last_render_at = t0
        omni_snap = {
            "mood": "hug",
            "mode": "session",
            "session_mode": "omni",
            "session_phase": "active",
            "mood_updated_at": 1.0,
        }
        p_omni = ctrl.build_params(omni_snap, now=t0 + 0.04, voice_level=0.4)
        self.assertEqual(p_omni.mood_fx, FX_VIDEO_CALL)
        for k in range(15):
            p_omni = ctrl.build_params(omni_snap, now=t0 + 0.08 + k * 0.04, voice_level=0.4)
        self.assertLess(p_omni.yaw, -0.1)
        self.assertLess(OMNI_YAW, 0.0)
        buf = self.renderer.render_bytes(p_omni, width=260, height=208)
        self.assertEqual(len(buf), 260 * 208 * 3)


if __name__ == "__main__":
    unittest.main()
