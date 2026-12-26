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
    FLAG_HOLD_TABLET,
    FRONT_PITCH,
    FRONT_YAW,
    FX_BLUSH,
    FX_BOW,
    FX_CONFETTI,
    FX_CONFUSED,
    FX_CRY,
    FX_CURIOUS,
    FX_FLAME_UP,
    FX_HINT,
    FX_HUG,
    FX_MELT,
    FX_NONE,
    FX_OK_NOD,
    FX_PETTING,
    FX_SPEAKING,
    FX_VIDEO_CALL,
    IDLE_FIDGET_START_S,
    IDLE_TO_SLEEPY_S,
    Moku3DController,
    Moku3DParams,
    Moku3DRenderer,
    OMNI_YAW,
    SLEEPY_TO_SLEEPING_S,
    ST_ANGRY,
    ST_DIZZY,
    ST_HAPPY,
    ST_IDLE,
    ST_LISTENING,
    ST_SLEEPING,
    ST_SLEEPY,
    ST_WAKING,
    ST_WORKING,
    ensure_library,
    streak_flame_scale,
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

    def _render_settled(self, state: int, fx: int, voice: float = 0.0, flame_scale: float = 1.0, flags: int = 0) -> bytes:
        self.renderer.reset()
        out = b""
        for i in range(22):
            t = 0.04 + i * 0.04
            p = Moku3DParams(state, fx, t, t, 0.04, FRONT_YAW, FRONT_PITCH, 0.0, voice, 0.0, flame_scale, flags)
            out = self.renderer.render_bytes(p)
        return out

    def test_all_15_fx_and_visual_distinctness(self) -> None:
        expected_len = 300 * 260 * 3
        for fx in range(15):
            st = ST_SLEEPING if fx == FX_MELT else (ST_SLEEPY if fx == FX_CRY else ST_IDLE)
            raw = self._render_settled(st, fx, voice=0.75 if fx == FX_SPEAKING else 0.0)
            self.assertEqual(len(raw), expected_len)
            self.assertEqual(tuple(raw[0:3]), (250, 246, 238))

        self.assertNotEqual(self._render_settled(ST_SLEEPY, FX_CRY), self._render_settled(ST_SLEEPY, FX_NONE))
        self.assertNotEqual(self._render_settled(ST_SLEEPING, FX_MELT), self._render_settled(ST_SLEEPING, FX_NONE))
        self.assertNotEqual(self._render_settled(ST_IDLE, FX_SPEAKING, voice=0.85), self._render_settled(ST_LISTENING, FX_NONE, voice=0.85))
        self.assertNotEqual(self._render_settled(ST_HAPPY, FX_HUG), self._render_settled(ST_IDLE, FX_OK_NOD))
        self.assertNotEqual(self._render_settled(ST_IDLE, FX_CONFUSED), self._render_settled(ST_DIZZY, FX_NONE))
        self.assertNotEqual(self._render_settled(ST_HAPPY, FX_FLAME_UP), self._render_settled(ST_HAPPY, FX_NONE))
        self.assertNotEqual(self._render_settled(ST_WORKING, FX_NONE), self._render_settled(ST_IDLE, FX_NONE))
        self.assertNotEqual(self._render_settled(ST_IDLE, FX_HINT), self._render_settled(ST_IDLE, FX_CURIOUS))
        self.assertNotEqual(self._render_settled(ST_HAPPY, FX_PETTING), self._render_settled(ST_HAPPY, FX_BLUSH))

    def test_flame_scale_streak_changes_pixels(self) -> None:
        self.assertLess(streak_flame_scale(0), streak_flame_scale(2))
        self.assertLess(streak_flame_scale(2), streak_flame_scale(5))
        self.assertLess(streak_flame_scale(5), streak_flame_scale(10))
        low = self._render_settled(ST_IDLE, FX_NONE, flame_scale=0.6)
        high = self._render_settled(ST_IDLE, FX_NONE, flame_scale=1.6)
        self.assertNotEqual(low, high)

    def test_pet_shake_session_states_and_idle_fidgets(self) -> None:
        ctrl = Moku3DController(300, 260, lib_path=self.lib_path)
        t0 = 300.0
        ctrl._last_render_at = t0
        ctrl._last_interact_at = t0
        desk_snap = {"mood": "happy", "mode": "desk", "mood_updated_at": 1.0, "streak_days": 7}

        # Gentle back-and-forth drag triggers petting
        res = None
        for i, dx in enumerate((10, 10, -10, -10, 10, 10)):
            r = ctrl.on_drag(dx, 0, now=t0 + i * 0.12)
            if r:
                res = r
        self.assertEqual(res, "petting")
        p_pet = ctrl.build_params(desk_snap, now=t0 + 0.8)
        self.assertEqual(p_pet.mood_fx, FX_PETTING)
        self.assertAlmostEqual(p_pet.flame_scale, 1.26, places=2)
        ctrl.on_release(now=t0 + 0.9)

        # Rapid wide drag reversals trigger shake -> dizzy
        ctrl._override_until = 0.0
        res_shake = None
        for i, dx in enumerate((30, 30, -30, -30, 30, 30)):
            r = ctrl.on_drag(dx, 0, now=t0 + 2.0 + i * 0.05)
            if r:
                res_shake = r
        self.assertEqual(res_shake, "dizzy")
        self.assertEqual(ctrl.build_params(desk_snap, now=t0 + 2.4).state, ST_DIZZY)
        ctrl.on_release(now=t0 + 2.5)

        # Idle fidget fires between 12s and 45s without blocking sleep at 45s
        ctrl._override_state = None
        ctrl._override_until = 0.0
        ctrl._last_interact_at = t0 + 10.0
        p_fidget = ctrl.build_params(desk_snap, now=t0 + 10.0 + IDLE_FIDGET_START_S + 0.5)
        self.assertNotEqual((p_fidget.state, p_fidget.mood_fx), (ST_IDLE, FX_NONE))
        p_sleep = ctrl.build_params(desk_snap, now=t0 + 10.0 + IDLE_TO_SLEEPY_S + 0.5)
        self.assertEqual(p_sleep.state, ST_SLEEPY)

        # Active session switches between listening / speaking / working cleanly & preserves Omni tablet flag
        omni_snap = {"mood": "hug", "mode": "session", "session_mode": "omni", "session_phase": "active", "mood_updated_at": 1.0}
        ctrl._last_mood_key = "hug"
        ctrl._last_mood_ts = 1.0
        ctrl._override_state = None
        p_spk = ctrl.build_params({**omni_snap, "speaking_active": True}, now=t0 + 80.0, voice_level=0.7)
        self.assertEqual(p_spk.mood_fx, FX_SPEAKING)
        self.assertTrue(p_spk.flags & FLAG_HOLD_TABLET)
        p_wrk = ctrl.build_params({**omni_snap, "working_active": True}, now=t0 + 80.5)
        self.assertEqual(p_wrk.state, ST_WORKING)
        self.assertTrue(p_wrk.flags & FLAG_HOLD_TABLET)
        p_vis = ctrl.build_params({**omni_snap, "vision_busy": True}, now=t0 + 81.0)
        self.assertEqual(p_vis.state, ST_IDLE)
        self.assertEqual(p_vis.mood_fx, FX_CURIOUS)
        self.assertTrue(p_vis.flags & FLAG_HOLD_TABLET)

    def test_flame_decay_dim_melting_and_poke_wake(self) -> None:
        self.assertLess(streak_flame_scale(0, "melting"), streak_flame_scale(0, "dim"))
        self.assertLess(streak_flame_scale(0, "dim"), streak_flame_scale(0, "lit"))

        ctrl = Moku3DController(300, 260, lib_path=self.lib_path)
        t0 = 500.0
        ctrl._last_render_at = t0
        ctrl._last_interact_at = t0

        dim_snap = {"mood": "happy", "mode": "desk", "mood_updated_at": 1.0, "streak_days": 2, "flame_status": "dim"}
        p_dim = ctrl.build_params(dim_snap, now=t0 + 1.0)
        self.assertEqual(p_dim.state, ST_SLEEPY)
        self.assertAlmostEqual(p_dim.flame_scale, 0.72, places=2)

        melt_snap = {"mood": "happy", "mode": "desk", "mood_updated_at": 1.0, "streak_days": 0, "flame_status": "melting"}
        p_melt = ctrl.build_params(melt_snap, now=t0 + 2.0)
        self.assertEqual(p_melt.state, ST_SLEEPING)
        self.assertEqual(p_melt.mood_fx, FX_MELT)
        self.assertAlmostEqual(p_melt.flame_scale, 0.55, places=2)

        # Poking immediately wakes Moku out of melting
        self.assertEqual(ctrl.on_poke(now=t0 + 2.5), "waking")
        p_wake = ctrl.build_params(melt_snap, now=t0 + 2.6)
        self.assertEqual(p_wake.state, ST_WAKING)


if __name__ == "__main__":
    unittest.main()
