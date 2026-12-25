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


if __name__ == "__main__":
    unittest.main()
