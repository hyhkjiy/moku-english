#!/usr/bin/env python3
"""Unit tests for Moku English M1 device assets, state, and local HTTP bridge."""
from __future__ import annotations

import json
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
APP_DIR = REPO_ROOT / "device" / "app"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from bridge import MAX_TOOL_RESPONSE_BYTES, MokuBridgeServer
from state import MokuState, VALID_MOODS
from vision_snapshot import VisionSnapshotService


class TestDeviceAssets(unittest.TestCase):
    def test_frames_and_icon_generated(self) -> None:
        frames_dir = APP_DIR / "frames"
        manifest_path = frames_dir / "manifest.json"
        icon_path = APP_DIR / "icon.png"

        self.assertTrue(manifest_path.exists(), "manifest.json missing")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(manifest.get("background"), "#FAF6EE")
        self.assertEqual(manifest.get("size"), 260)

        moods = manifest.get("moods", {})
        for mood in VALID_MOODS:
            self.assertIn(mood, moods)
            entries = moods[mood]["frames"]
            self.assertGreater(len(entries), 0)
            for entry in entries:
                p = frames_dir / entry["file"]
                self.assertTrue(p.exists(), f"missing frame {p}")
            # Verify first frame geometry and mode
            with Image.open(frames_dir / entries[0]["file"]) as im:
                self.assertEqual(im.size, (260, 260))
                self.assertEqual(im.mode, "RGB")

        self.assertTrue(icon_path.exists(), "icon.png missing")
        with Image.open(icon_path) as icon:
            self.assertEqual(icon.size, (128, 128))
            self.assertEqual(icon.mode, "RGB")


class TestMokuState(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self._tmp.name)
        self.state = MokuState(data_dir=self.data_dir)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_mood_validation_and_idle_alias(self) -> None:
        res = self.state.set_mood("idle", "Standing by")
        self.assertEqual(res["mood"], "ok")
        self.assertEqual(res["phrase"], "Standing by")

        with self.assertRaises(ValueError):
            self.state.set_mood("nonexistent_mood")

    def test_timed_mood_revert(self) -> None:
        self.state.set_mood("happy", "Base phrase")
        now = time.monotonic()
        self.state.set_mood("cheer", "Temp cheer", duration_s=0.5)
        self.assertEqual(self.state.snapshot()["mood"], "cheer")
        self.state.tick(now + 0.1)
        self.assertEqual(self.state.snapshot()["mood"], "cheer")
        self.state.tick(now + 0.6)
        snap = self.state.snapshot()
        self.assertEqual(snap["mood"], "happy")
        self.assertEqual(snap["phrase"], "Base phrase")

    def test_flashcards_and_persistence(self) -> None:
        first = self.state.current_flashcard()
        nxt = self.state.next_flashcard()
        self.assertNotEqual(first["id"], nxt["id"])

        res = self.state.master_current_flashcard()
        self.assertTrue(res["ok"])
        self.assertEqual(res["mastered_id"], nxt["id"])
        self.assertEqual(res["mood"], "cheer")
        self.assertEqual(res["mode"], "desk")

        reloaded = MokuState(data_dir=self.data_dir)
        snap = reloaded.snapshot()
        self.assertEqual(snap["mastered_count"], 1)

    def test_mission_tip_and_finish_session(self) -> None:
        mission = self.state.get_today_mission()
        self.assertTrue(mission["ok"])
        self.assertLessEqual(len(mission["review_cards"]), 2)

        tip = self.state.log_english_tip("I very like coffee.", "I'm really into coffee.", "very 不修饰动词")
        self.assertTrue(tip["ok"])
        self.assertEqual(tip["mood"], "sorry")
        self.assertTrue((self.data_dir / "tips.jsonl").exists())

        done1 = self.state.finish_session("Practiced coffee chat", mode="audio")
        self.assertEqual(done1["streak_days"], 1)
        self.assertEqual(done1["mood"], "thanks")
        done2 = self.state.finish_session("Second round", mode="omni")
        # Same calendar day should not double-increment streak
        self.assertEqual(done2["streak_days"], 1)
        self.assertEqual(done2["sessions_count"], 2)
        self.assertTrue((self.data_dir / "sessions.jsonl").exists())

    def test_volume_speed_and_controls_state(self) -> None:
        self.assertEqual(self.state.set_volume(80)["volume"], 80)
        self.assertEqual(self.state.step_volume(30)["volume"], 100)
        self.assertEqual(self.state.toggle_mute()["volume"], 0)
        self.assertEqual(self.state.toggle_mute()["volume"], 100)

        self.assertFalse(self.state.snapshot()["controls_open"])
        self.state.open_controls()
        self.assertTrue(self.state.snapshot()["controls_open"])
        self.state.close_controls()
        self.assertFalse(self.state.snapshot()["controls_open"])

        self.state.enter_session("audio")
        res = self.state.set_speed("slow")
        self.assertEqual(res["speed"], "slow")
        self.assertTrue(res["speed_dirty_in_session"])

        reloaded = MokuState(data_dir=self.data_dir)
        self.assertEqual(reloaded.snapshot()["volume"], 100)
        self.assertEqual(reloaded.snapshot()["speed"], "slow")

        with self.assertRaises(ValueError):
            self.state.set_speed("turbo")


class TestMokuBridgeServer(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.state = MokuState(data_dir=Path(self._tmp.name))
        self.server = MokuBridgeServer(self.state, host="127.0.0.1", port=0, quiet=True)
        self.server.start()
        host, port = self.server.address
        self.base = f"http://{host}:{port}"

    def tearDown(self) -> None:
        self.server.stop()
        self._tmp.cleanup()

    def _get(self, path: str) -> tuple[int, dict, int]:
        with urllib.request.urlopen(f"{self.base}{path}", timeout=3) as resp:
            raw = resp.read()
            return resp.status, json.loads(raw.decode("utf-8")), len(raw)

    def _post(self, path: str, payload: dict) -> tuple[int, dict, int]:
        req = urllib.request.Request(
            f"{self.base}{path}",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=3) as resp:
                raw = resp.read()
                return resp.status, json.loads(raw.decode("utf-8")), len(raw)
        except urllib.error.HTTPError as err:
            raw = err.read()
            return err.code, json.loads(raw.decode("utf-8")), len(raw)

    def test_health_and_state(self) -> None:
        code, body, _ = self._get("/health")
        self.assertEqual(code, 200)
        self.assertTrue(body["ok"])
        code2, snap, _ = self._get("/state")
        self.assertEqual(code2, 200)
        self.assertIn("mood", snap)

    def test_set_moku_mood_plain_wrapped_and_invalid(self) -> None:
        code, body, n = self._post("/tools/set_moku_mood", {"mood": "cheer", "phrase": "Nailed it!"})
        self.assertEqual(code, 200)
        self.assertEqual(body["mood"], "cheer")
        self.assertEqual(body["phrase"], "Nailed it!")
        self.assertLessEqual(n, MAX_TOOL_RESPONSE_BYTES)

        code, body, n = self._post(
            "/tools/set_moku_mood",
            {"arguments": {"mood": "angry", "phrase": "No Chinese!"}},
        )
        self.assertEqual(code, 200)
        self.assertEqual(body["mood"], "angry")
        self.assertLessEqual(n, MAX_TOOL_RESPONSE_BYTES)

        code, body, _ = self._post("/tools/set_moku_mood", {"mood": "super_weird"})
        self.assertEqual(code, 400)
        self.assertFalse(body["ok"])
        self.assertIn("valid_moods", body)

    def test_other_tools_and_control(self) -> None:
        code, body, n = self._post("/tools/get_today_mission", {})
        self.assertEqual(code, 200)
        self.assertTrue(body["ok"])
        self.assertLessEqual(n, MAX_TOOL_RESPONSE_BYTES)

        code, body, n = self._post(
            "/tools/log_english_tip",
            {"user_said": "Open the light", "native_way": "Turn on the light", "reason": "电器开关用 turn on"},
        )
        self.assertEqual(code, 200)
        self.assertTrue(body["ok"])
        self.assertLessEqual(n, MAX_TOOL_RESPONSE_BYTES)

        code, body, n = self._post("/tools/finish_session", {"summary": "Great 3-min chat", "mode": "omni"})
        self.assertEqual(code, 200)
        self.assertEqual(body["streak_days"], 1)
        self.assertLessEqual(n, MAX_TOOL_RESPONSE_BYTES)

        code, body, _ = self._post("/control", {"action": "open_flashcard"})
        self.assertEqual(code, 200)
        self.assertEqual(body["mode"], "flashcard")

        code, body, _ = self._post("/control", {"action": "next_card"})
        self.assertEqual(code, 200)
        self.assertIn("card", body)

        code, body, _ = self._post("/control", {"action": "master_card"})
        self.assertEqual(code, 200)
        self.assertEqual(body["mode"], "desk")

        code, body, _ = self._post("/control", {"action": "cycle_mood"})
        self.assertEqual(code, 200)
        self.assertIn(body["mood"], VALID_MOODS)

        code, body, _ = self._post("/control", {"action": "open_controls"})
        self.assertEqual(code, 200)
        self.assertTrue(body["controls_open"])

        code, body, _ = self._post("/control", {"action": "set_volume", "volume": 60})
        self.assertEqual(code, 200)
        self.assertEqual(body["volume"], 60)

        code, body, _ = self._post("/control", {"action": "set_speed", "speed": "fast"})
        self.assertEqual(code, 200)
        self.assertEqual(body["speed"], "fast")

        code, health, _ = self._get("/health")
        self.assertEqual(code, 200)
        self.assertEqual(health["volume"], 60)
        self.assertEqual(health["speed"], "fast")
        self.assertTrue(health["controls_open"])

        code, body, _ = self._post("/control", {"action": "close_controls"})
        self.assertEqual(code, 200)
        self.assertFalse(body["controls_open"])

    def test_vocab_card_capture_fx_chat_logs_and_practice_card(self) -> None:
        # Record a turn in date-archived local chat_logs
        self.state.begin_session_log("audio")
        self.state.record_chat_turn("moku", "Coffee sounds like a great pick-me-up.", gap_s=1.5)
        self.state.record_chat_turn("moku", "Maybe try switching to decaf after dinner?", gap_s=7.2)

        # Save vocab card via tool endpoint -> triggers cartoon capture seq WITHOUT changing mood
        mood_before = self.state.snapshot()["mood"]
        code, vres, n = self._post(
            "/tools/save_vocab_card",
            {
                "term": "pick-me-up",
                "meaning_zh": "提神饮品",
                "context": "Coffee sounds like a great pick-me-up.",
                "kind": "vocab",
            },
        )
        self.assertEqual(code, 200)
        self.assertTrue(vres["ok"])
        self.assertGreaterEqual(vres["card_capture_seq"], 1)
        self.assertLessEqual(n, MAX_TOOL_RESPONSE_BYTES)
        self.assertEqual(self.state.snapshot()["mood"], mood_before)

        # Verify card is first in deck with kind='vocab'
        top = self.state.current_flashcard()
        self.assertEqual(top["kind"], "vocab")
        self.assertEqual(top["term"], "pick-me-up")
        self.assertEqual(top["meaning_zh"], "提神饮品")

        # Dedupe same unmastered vocab card
        code2, vres2, _ = self._post(
            "/tools/save_vocab_card",
            {"term": "Pick-Me-Up", "meaning_zh": "提神的饮品"},
        )
        self.assertEqual(code2, 200)
        self.assertEqual(vres2["card_id"], vres["card_id"])

        # Query archived chat logs via tool + GET endpoint
        code, cres, n = self._post("/tools/get_recent_chats", {"query": "decaf", "days": 7, "limit": 4})
        self.assertEqual(code, 200)
        self.assertEqual(cres["count"], 1)
        self.assertIn("decaf", cres["entries"][0]["text"])
        self.assertLessEqual(n, MAX_TOOL_RESPONSE_BYTES)

        code, gres, _ = self._get("/chat_logs?q=coffee")
        self.assertEqual(code, 200)
        self.assertGreaterEqual(gres["count"], 1)

        # Practice card populates get_today_mission and includes recent excerpt
        self.state.set_practice_card(top)
        code, mission, n = self._post("/tools/get_today_mission", {})
        self.assertEqual(code, 200)
        self.assertEqual(mission["practice_card"]["term"], "pick-me-up")
        self.assertTrue(mission["practice_card"]["excerpt"])
        self.assertLessEqual(n, MAX_TOOL_RESPONSE_BYTES)

        # Trigger capture FX via /control
        seq_prev = self.state.snapshot()["card_capture_seq"]
        code, fxres, _ = self._post("/control", {"action": "trigger_capture_fx", "term": "cozy vibe"})
        self.assertEqual(code, 200)
        self.assertEqual(fxres["card_capture_seq"], seq_prev + 1)

        # Check chat_logs file exists with 0o600 permissions
        log_files = list((self.state.chat_logs_dir).glob("*.jsonl"))
        self.assertEqual(len(log_files), 1)
        self.assertEqual(log_files[0].stat().st_mode & 0o777, 0o600)

        # finish_session accepts missed_cards
        code, fin, _ = self._post(
            "/tools/finish_session",
            {
                "summary": "Coffee practice",
                "mode": "audio",
                "missed_cards": [{"term": "cozy vibe", "meaning_zh": "温馨氛围", "kind": "vocab"}],
            },
        )
        self.assertEqual(code, 200)
        self.assertEqual(fin["missed_saved"], 1)

    def test_extended_3d_moods_and_motion_controls(self) -> None:
        # Extended 3D moods are accepted by set_moku_mood
        for ext_mood in ("confused", "curious", "dizzy", "flame_up", "listening", "speaking", "working"):
            code, res, n = self._post("/tools/set_moku_mood", {"mood": ext_mood, "phrase": f"Test {ext_mood}"})
            self.assertEqual(code, 200)
            self.assertEqual(res["mood"], ext_mood)
            self.assertLessEqual(n, MAX_TOOL_RESPONSE_BYTES)

        # save_vocab_card triggers brief working_active without changing mood
        self.state.set_mood("happy", "Stay happy")
        code, _, _ = self._post(
            "/tools/save_vocab_card",
            {"term": "wind down", "meaning_zh": "放松休息", "kind": "vocab"},
        )
        self.assertEqual(code, 200)
        snap = self.state.snapshot()
        self.assertEqual(snap["mood"], "happy")
        self.assertTrue(snap["working_active"])

        # Bridge motion controls increment sequences / toggle flags
        c1, r1, _ = self._post("/control", {"action": "pet"})
        c2, r2, _ = self._post("/control", {"action": "shake"})
        c3, r3, _ = self._post("/control", {"action": "flame_burst"})
        c4, r4, _ = self._post("/control", {"action": "set_speaking", "active": True, "duration_s": 2.0})
        c5, r5, _ = self._post("/control", {"action": "set_working", "duration_s": 2.0})
        self.assertEqual((c1, c2, c3, c4, c5), (200, 200, 200, 200, 200))
        self.assertGreaterEqual(r1["pet_seq"], 1)
        self.assertGreaterEqual(r2["shake_seq"], 1)
        self.assertGreaterEqual(r3["flame_burst_seq"], 1)
        self.assertTrue(r4["speaking_active"])
        self.assertTrue(r5["working_active"])


class TestVisionSnapshotBridge(unittest.TestCase):
    def test_look_at_camera_and_pinned_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            latest_jpg = root / "latest.jpg"
            pinned_jpg = root / "pinned.jpg"
            live_bytes = b"\xff\xd8\xff\xe0LIVEJPEGDATA\xff\xd9"
            latest_jpg.write_bytes(live_bytes)

            seen_calls: list[tuple[bytes, str]] = []

            def fake_describe(raw: bytes, prompt: str) -> tuple[str, str]:
                seen_calls.append((raw, prompt))
                return ("A ceramic red coffee mug sits beside a compact mechanical keyboard.", "mock-vision-v1")

            vision = VisionSnapshotService(
                latest_jpg_path=latest_jpg,
                pinned_jpg_path=pinned_jpg,
                describe_fn=fake_describe,
                snap_width=320,
                snap_height=240,
                snap_quality=38,
            )
            state = MokuState(data_dir=root / "state")
            server = MokuBridgeServer(state, host="127.0.0.1", port=0, vision_service=vision, quiet=True)
            server.start()
            base = f"http://{server.address[0]}:{server.address[1]}"

            def post(path: str, payload: dict) -> tuple[int, dict, int]:
                req = urllib.request.Request(
                    f"{base}{path}",
                    data=json.dumps(payload).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                try:
                    with urllib.request.urlopen(req, timeout=3) as resp:
                        raw = resp.read()
                        return resp.status, json.loads(raw.decode("utf-8")), len(raw)
                except urllib.error.HTTPError as err:
                    raw = err.read()
                    return err.code, json.loads(raw.decode("utf-8")), len(raw)

            try:
                # Audio mode rejects look_at_camera
                state.enter_session("audio")
                code, err_body, n = post("/tools/look_at_camera", {"focus": "mug"})
                self.assertEqual(code, 400)
                self.assertFalse(err_body["ok"])
                self.assertLessEqual(n, MAX_TOOL_RESPONSE_BYTES)

                # Switch to omni -> live snapshot works
                state.enter_session("omni")
                code, body, n = post("/tools/look_at_camera", {"focus": "the mug"})
                self.assertEqual(code, 200)
                self.assertTrue(body["ok"])
                self.assertEqual(body["source"], "live")
                self.assertEqual(body["resolution"], "320x240")
                self.assertEqual(body["quality"], 38)
                self.assertEqual(body["model"], "mock-vision-v1")
                self.assertLessEqual(n, MAX_TOOL_RESPONSE_BYTES)
                self.assertEqual(seen_calls[-1][0], live_bytes)
                self.assertIn("the mug", seen_calls[-1][1])

                # Pin snapshot manually via /control snap_camera, then overwrite live file
                code, p_res, _ = post("/control", {"action": "snap_camera"})
                self.assertEqual(code, 200)
                self.assertTrue(p_res["ok"])
                self.assertTrue(pinned_jpg.is_file())
                latest_jpg.write_bytes(b"\xff\xd8\xff\xe0NEWERLIVE\xff\xd9")

                # look_at_camera consumes pinned frame first
                code, body2, n2 = post("/tools/look_at_camera", {})
                self.assertEqual(code, 200)
                self.assertEqual(body2["source"], "pinned")
                self.assertEqual(seen_calls[-1][0], live_bytes)
                self.assertFalse(pinned_jpg.exists())
                self.assertLessEqual(n2, MAX_TOOL_RESPONSE_BYTES)

                # Health reports latest jpg info and last AI snap metadata
                with urllib.request.urlopen(f"{base}/health", timeout=3) as resp:
                    health = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(health["cam_latest_jpg_live"])
                self.assertEqual(health["cam_snap_source"], "ai")
                self.assertGreaterEqual(health["cam_snap_seq"], 3)
            finally:
                server.stop()


if __name__ == "__main__":
    unittest.main()
