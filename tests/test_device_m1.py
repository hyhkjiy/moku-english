#!/usr/bin/env python3
"""Unit tests for Moku English M1 device assets, state, and local HTTP bridge."""
from __future__ import annotations

import datetime as dt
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
        total = first["total"]
        peek_prev = self.state.peek_flashcard(-1)
        peek_next = self.state.peek_flashcard(1)
        self.assertEqual(self.state.current_flashcard()["id"], first["id"])
        self.assertEqual(peek_prev["index"], total)
        self.assertEqual(peek_next["index"], 2)

        prev = self.state.prev_flashcard()
        self.assertEqual(prev["id"], peek_prev["id"])
        self.assertEqual(prev["index"], total)

        back_to_first = self.state.next_flashcard()
        self.assertEqual(back_to_first["id"], first["id"])

        nxt = self.state.next_flashcard()
        self.assertNotEqual(first["id"], nxt["id"])
        self.assertEqual(nxt["id"], peek_next["id"])

        self.state.set_mode("flashcard")
        res = self.state.master_current_flashcard()
        self.assertTrue(res["ok"])
        self.assertEqual(res["mastered_id"], nxt["id"])
        self.assertEqual(res["mood"], "cheer")
        # Still has unmastered cards -> stay in flashcard flow instead of kicking back to desk
        self.assertFalse(res["all_mastered"])
        self.assertEqual(res["mode"], "flashcard")

        # Mastering every remaining card returns to desk with flame burst
        burst_before = res["flame_burst_seq"]
        while res["pending_count"] > 0:
            res = self.state.master_current_flashcard()
        self.assertTrue(res["all_mastered"])
        self.assertEqual(res["mode"], "desk")
        self.assertEqual(res["flame_burst_seq"], burst_before + 1)

        reloaded = MokuState(data_dir=self.data_dir)
        snap = reloaded.snapshot()
        self.assertEqual(snap["mastered_count"], total)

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

    def test_true_streak_total_days_and_flame_decay(self) -> None:
        tz = dt.timezone(dt.timedelta(hours=8))
        # Brand new state: flame_status = new, streak = 0
        s0 = self.state.snapshot(now_dt=dt.datetime(2026, 12, 20, 10, 0, tzinfo=tz))
        self.assertEqual(s0["flame_status"], "new")
        self.assertEqual(s0["streak_days"], 0)
        self.assertEqual(s0["total_practice_days"], 0)

        # Day 1 practice -> streak 1, total 1, lit
        t1 = dt.datetime(2026, 12, 20, 20, 0, tzinfo=tz)
        r1 = self.state.finish_session("Day 1", mode="audio", now_dt=t1)
        self.assertEqual(r1["streak_days"], 1)
        self.assertEqual(r1["total_practice_days"], 1)
        self.assertEqual(self.state.snapshot(now_dt=t1 + dt.timedelta(hours=6))["flame_status"], "lit")

        # Day 2 consecutive -> streak 2, total 2
        t2 = dt.datetime(2026, 12, 21, 20, 0, tzinfo=tz)
        r2 = self.state.finish_session("Day 2", mode="audio", now_dt=t2)
        self.assertEqual(r2["streak_days"], 2)
        self.assertEqual(r2["total_practice_days"], 2)

        # 25h later -> dim (sleepy), still on day+1 so streak still active
        s_dim = self.state.snapshot(now_dt=t2 + dt.timedelta(hours=25))
        self.assertEqual(s_dim["flame_status"], "dim")
        self.assertEqual(s_dim["streak_days"], 2)

        # 50h later (day+2 gap) -> melting & effective streak drops to 0 while total_practice_days stays 2
        t_gap = t2 + dt.timedelta(hours=50)
        s_melt = self.state.snapshot(now_dt=t_gap)
        self.assertEqual(s_melt["flame_status"], "melting")
        self.assertEqual(s_melt["streak_days"], 0)
        self.assertEqual(s_melt["total_practice_days"], 2)

        # Practice after gap -> streak resets to 1, total_practice_days becomes 3, flame lit again
        r3 = self.state.finish_session("Back after break", mode="audio", now_dt=t_gap)
        self.assertEqual(r3["streak_days"], 1)
        self.assertEqual(r3["total_practice_days"], 3)
        self.assertEqual(self.state.snapshot(now_dt=t_gap + dt.timedelta(minutes=5))["flame_status"], "lit")

    def test_user_quote_captured_into_session_chat_turns(self) -> None:
        self.state.begin_session_log("audio")
        self.state.record_chat_turn("moku", "What did you do this morning?", gap_s=1.2)
        self.state.log_english_tip("I open the computer", "I turn on the computer", "电器开关用 turn on")
        self.state.save_vocab_card("pick-me-up", "提神饮品", context="I need a pick-me-up today", kind="vocab")
        res = self.state.query_recent_chat_logs(days=7, limit=10)
        speakers = [e["speaker"] for e in res["entries"]]
        self.assertIn("user_quote", speakers)
        self.assertTrue(any("I open the computer" in e["text"] for e in res["entries"]))

    def test_speed_revert_clears_dirty_and_pill_star(self) -> None:
        import main as dev_main

        self.state.set_speed("normal")
        self.state.enter_session("audio")
        self.assertFalse(self.state.snapshot()["speed_dirty_in_session"])
        self.assertFalse(dev_main.MokuDeviceApp._pill_label(None, self.state.snapshot()).endswith("*"))

        # Change normal -> slow marks dirty and adds '*' on pill
        self.state.set_speed("slow", source="ui")
        snap_dirty = self.state.snapshot()
        self.assertTrue(snap_dirty["speed_dirty_in_session"])
        self.assertTrue(snap_dirty["pending_speed_sync"])
        self.assertTrue(dev_main.MokuDeviceApp._pill_label(None, snap_dirty).endswith("*"))

        # Reverting slow -> normal before any tool call clears dirty and removes '*'
        self.state.set_speed("normal", source="ui")
        snap_clean = self.state.snapshot()
        self.assertFalse(snap_clean["speed_dirty_in_session"])
        self.assertFalse(snap_clean["pending_speed_sync"])
        self.assertFalse(dev_main.MokuDeviceApp._pill_label(None, snap_clean).endswith("*"))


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
        next_id = body["card"]["id"]

        code, body, _ = self._post("/control", {"action": "prev_card"})
        self.assertEqual(code, 200)
        self.assertIn("card", body)
        self.assertNotEqual(body["card"]["id"], next_id)

        code, body, _ = self._post("/control", {"action": "master_card"})
        self.assertEqual(code, 200)
        self.assertEqual(body["mode"], "flashcard")
        self.assertFalse(body["all_mastered"])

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
                calls_before_pin = len(seen_calls)
                code, p_res, _ = post("/control", {"action": "snap_camera"})
                self.assertEqual(code, 200)
                self.assertTrue(p_res["ok"])
                self.assertTrue(p_res["prefetching"])
                self.assertTrue(pinned_jpg.is_file())
                latest_jpg.write_bytes(b"\xff\xd8\xff\xe0NEWERLIVE\xff\xd9")

                # Wait briefly so background prefetch finishes (optional; look_at_camera also waits)
                deadline = time.monotonic() + 2.0
                while time.monotonic() < deadline and len(seen_calls) == calls_before_pin:
                    time.sleep(0.02)

                # look_at_camera consumes pinned frame's cached prefetch with ZERO duplicate vision API call
                code, body2, n2 = post("/tools/look_at_camera", {})
                self.assertEqual(code, 200)
                self.assertEqual(body2["source"], "pinned")
                self.assertTrue(body2["cached"])
                self.assertEqual(len(seen_calls), calls_before_pin + 1)
                self.assertEqual(seen_calls[-1][0], live_bytes)
                self.assertFalse(pinned_jpg.exists())
                self.assertLessEqual(n2, MAX_TOOL_RESPONSE_BYTES)

                # Health reports latest jpg info and last AI snap metadata
                with urllib.request.urlopen(f"{base}/health", timeout=3) as resp:
                    health = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(health["cam_latest_jpg_live"])
                self.assertEqual(health["cam_snap_source"], "ai")
                self.assertGreaterEqual(health["cam_snap_seq"], 3)

                # Fine-grained focus ("label text") bypasses generic prefetch cache and re-describes the SAME pinned JPEG
                pinned_bytes_2 = b"\xff\xd8\xff\xe0BOTTLELABELJPEG\xff\xd9"
                latest_jpg.write_bytes(pinned_bytes_2)
                calls_before_pin2 = len(seen_calls)
                code, p_res2, _ = post("/control", {"action": "snap_camera"})
                self.assertEqual(code, 200)
                deadline = time.monotonic() + 2.0
                while time.monotonic() < deadline and len(seen_calls) == calls_before_pin2:
                    time.sleep(0.02)
                code, body3, _ = post("/tools/look_at_camera", {"focus": "label text"})
                self.assertEqual(code, 200)
                self.assertEqual(body3["source"], "pinned")
                self.assertFalse(body3["cached"])
                self.assertTrue(body3["focus_bypass"])
                self.assertEqual(len(seen_calls), calls_before_pin2 + 2)
                self.assertEqual(seen_calls[-1][0], pinned_bytes_2)
                self.assertIn("label text", seen_calls[-1][1])
            finally:
                server.stop()

    def test_camera_frame_quality_and_session_metrics_ledger(self) -> None:
        harness_dir = REPO_ROOT / "device" / "harness"
        if str(harness_dir) not in sys.path:
            sys.path.insert(0, str(harness_dir))
        from moku_camera_feeder import check_frame_quality
        from vision_snapshot import focus_requires_fresh_describe

        # Focus classifier: generic object reuses cache; fine detail bypasses cache
        self.assertFalse(focus_requires_fresh_describe(""))
        self.assertFalse(focus_requires_fresh_describe("the mug"))
        self.assertTrue(focus_requires_fresh_describe("label text"))
        self.assertTrue(focus_requires_fresh_describe("read the brand logo"))
        self.assertTrue(focus_requires_fresh_describe("包装上的文字"))

        # Frame quality guard: rejects pitch-black flat frame & random TV static; accepts normal gradient scene
        w, h = 200, 150
        black_flat = bytes(w * h * 3)
        ok_b, reason_b = check_frame_quality(black_flat, w, h)
        self.assertFalse(ok_b)
        self.assertEqual(reason_b, "dark_flat")

        # Deterministic high-frequency static (alternating 0/255 across adjacent pixels)
        static_buf = bytearray(w * h * 3)
        for idx in range(0, len(static_buf), 6):
            static_buf[idx : idx + 3] = b"\x00\xff\x00"
            static_buf[idx + 3 : idx + 6] = b"\xff\x00\xff"
        ok_s, reason_s = check_frame_quality(bytes(static_buf), w, h)
        self.assertFalse(ok_s)
        self.assertEqual(reason_s, "static_noise")

        # Smooth natural gradient frame -> ok
        grad_buf = bytearray(w * h * 3)
        for y in range(h):
            val = 40 + (y * 160) // h
            row_start = y * w * 3
            for x in range(w):
                p = row_start + x * 3
                grad_buf[p] = min(255, val + (x * 40) // w)
                grad_buf[p + 1] = val
                grad_buf[p + 2] = max(0, val - 15)
        ok_g, reason_g = check_frame_quality(bytes(grad_buf), w, h)
        self.assertTrue(ok_g)
        self.assertEqual(reason_g, "ok")

        # Session metrics accumulation & push_finish_session forwarding
        captured_push: list[dict] = []

        class StubClient:
            configured = True
            server_url = "http://stub"
            auth_error = False

            def outbox_count(self) -> int:
                return 0

            def push_vocab_card(self, *args, **kwargs):
                return {"ok": True}

            def push_finish_session(self, summary, mode="audio", missed_cards=None, session_key="", metrics=None):
                captured_push.append(
                    {"summary": summary, "mode": mode, "session_key": session_key, "metrics": metrics}
                )
                return {"ok": True, "streak_days": 1, "total_practice_days": 1}

        with tempfile.TemporaryDirectory() as tmp:
            state = MokuState(data_dir=Path(tmp), server_client=StubClient())
            state.enter_session("omni")
            state.begin_session_log("omni")
            state.record_chat_turn("moku", "Hold something up!", gap_s=1.0, interrupted=False)
            state.record_chat_turn("moku", "Oh nice ceramic mug!", gap_s=2.0, interrupted=True)
            state.record_vision_call(ok=True, model="MiniCPM-V-4.7-35B-A3B", elapsed_ms=420, cached=True)
            state.record_vision_call(ok=True, model="MiniCPM-V-4.7-1B", elapsed_ms=680, cached=False)
            state.record_vision_call(ok=False, model="", elapsed_ms=0, cached=False)
            state.save_vocab_card("ceramic", "陶瓷的", "Nice ceramic mug!", kind="vocab")
            fin = state.finish_session("Showed my coffee mug", mode="omni")
            self.assertTrue(fin["ok"])
            self.assertEqual(len(captured_push), 1)
            m = captured_push[0]["metrics"]
            self.assertEqual(m["turns_count"], 2)
            self.assertEqual(m["interrupted_count"], 1)
            self.assertEqual(m["cards_captured"], 1)
            self.assertEqual(m["vision_calls"], 3)
            self.assertEqual(m["vision_ok"], 2)
            self.assertEqual(m["vision_cache_hits"], 1)
            self.assertEqual(m["vision_avg_ms"], 550)
            self.assertEqual(m["vision_models"], {"MiniCPM-V-4.7-35B-A3B": 1, "MiniCPM-V-4.7-1B": 1})


class TestVoiceSettingsAndPacePiggyback(unittest.TestCase):
    def test_set_voice_settings_tool_and_stub_runner(self) -> None:
        class StubRunner:
            def __init__(self) -> None:
                self.volumes: list[int] = []
                self.speeds: list[str] = []

            def is_running(self) -> bool:
                return True

            def apply_live_volume(self, volume: int) -> None:
                self.volumes.append(int(volume))

            def apply_speed(self, speed: str) -> None:
                self.speeds.append(str(speed))

        with tempfile.TemporaryDirectory() as tmp:
            state = MokuState(data_dir=Path(tmp))
            state.set_volume(50)
            state.enter_session("audio")
            runner = StubRunner()
            server = MokuBridgeServer(state, host="127.0.0.1", port=0, o5_runner=runner, quiet=True)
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
                # Missing args -> 400
                code, bad, _ = post("/tools/set_voice_settings", {})
                self.assertEqual(code, 400)
                self.assertFalse(bad["ok"])

                # Invalid volume_action -> 400
                code, bad2, _ = post("/tools/set_voice_settings", {"volume_action": "explode"})
                self.assertEqual(code, 400)
                self.assertFalse(bad2["ok"])

                # Invalid speed -> 400
                code, bad3, _ = post("/tools/set_voice_settings", {"speed": "turbo"})
                self.assertEqual(code, 400)
                self.assertFalse(bad3["ok"])

                # Volume up (+20): 50 -> 70
                code, res, n = post("/tools/set_voice_settings", {"volume_action": "up"})
                self.assertEqual(code, 200)
                self.assertTrue(res["applied_live"])
                self.assertEqual(res["volume"], 70)
                self.assertFalse(res["muted"])
                self.assertLessEqual(n, MAX_TOOL_RESPONSE_BYTES)

                # Set exact volume to 25 then turn down -> floor at 10 (does not mute)
                code, res, _ = post("/tools/set_voice_settings", {"volume": 25})
                self.assertEqual(code, 200)
                self.assertEqual(res["volume"], 25)
                code, res, _ = post("/tools/set_voice_settings", {"volume_action": "down"})
                self.assertEqual(code, 200)
                self.assertEqual(res["volume"], 10)
                self.assertFalse(res["muted"])

                # Mute & unmute restores previous nonzero volume (10)
                code, res, _ = post("/tools/set_voice_settings", {"volume_action": "mute"})
                self.assertEqual(code, 200)
                self.assertEqual(res["volume"], 0)
                self.assertTrue(res["muted"])
                code, res, _ = post("/tools/set_voice_settings", {"volume_action": "unmute"})
                self.assertEqual(code, 200)
                self.assertEqual(res["volume"], 10)
                self.assertFalse(res["muted"])

                # Combined exact volume + speed via voice clears dirty flag and does NOT queue piggyback
                code, res, n = post("/tools/set_voice_settings", {"volume": 65, "speed": "slow"})
                self.assertEqual(code, 200)
                self.assertEqual(res["volume"], 65)
                self.assertEqual(res["speed"], "slow")
                self.assertIn("SLOW (0.8x)", res["instruction"])
                self.assertFalse(state.snapshot()["speed_dirty_in_session"])
                self.assertFalse(state.snapshot()["pending_speed_sync"])
                self.assertLessEqual(n, MAX_TOOL_RESPONSE_BYTES)

                # Speed aliases: faster -> fast, medium -> normal
                code, res, _ = post("/tools/set_voice_settings", {"speed": "faster"})
                self.assertEqual(code, 200)
                self.assertEqual(res["speed"], "fast")
                self.assertIn("FAST (1.2x)", res["instruction"])

                self.assertEqual(runner.volumes, [70, 25, 10, 0, 10, 65])
                self.assertEqual(runner.speeds, ["slow", "fast"])

                # UI speed change during session queues one-shot piggyback on next tool call
                code, ui_spd, _ = post("/control", {"action": "set_speed", "speed": "normal"})
                self.assertEqual(code, 200)
                self.assertTrue(ui_spd["speed_dirty_in_session"])
                self.assertTrue(ui_spd["pending_speed_sync"])

                code, mood_res, n = post("/tools/set_moku_mood", {"mood": "happy", "phrase": "Got it!"})
                self.assertEqual(code, 200)
                self.assertIn("pace_update", mood_res)
                self.assertIn("NORMAL (1.0x)", mood_res["pace_update"])
                self.assertFalse(state.snapshot()["pending_speed_sync"])
                self.assertFalse(state.snapshot()["speed_dirty_in_session"])
                self.assertLessEqual(n, MAX_TOOL_RESPONSE_BYTES)

                # Following tool call carries no pace_update
                code, mood_res2, _ = post("/tools/set_moku_mood", {"mood": "cheer", "phrase": "Nice!"})
                self.assertEqual(code, 200)
                self.assertNotIn("pace_update", mood_res2)
            finally:
                server.stop()


class TestFlashcardSwipeAndHitbox(unittest.TestCase):
    def test_flashcard_card_body_no_longer_starts_chat(self) -> None:
        import main as dev_main

        dummy = object()
        hit = dev_main.MokuDeviceApp._hit_button

        cx, cy, cw, ch = dev_main.RECT_CARD_BOX
        for px, py in (
            (cx + 10, cy + 10),
            (cx + cw // 2, cy + ch // 2),
            (cx + cw - 10, cy + ch - 10),
        ):
            self.assertIsNone(hit(dummy, px, py, "flashcard"))

        # Top-bar Archive button hits cleanly without colliding with Back
        def center(rect: tuple[int, int, int, int]) -> tuple[int, int]:
            rx, ry, rw, rh = rect
            return (rx + rw // 2, ry + rh // 2)

        self.assertEqual(hit(dummy, *center(dev_main.RECT_BTN_ARCHIVE), "flashcard"), "archive")
        self.assertEqual(hit(dummy, *center(dev_main.RECT_BTN_CHAT_CARD), "flashcard"), "chat_card")
        self.assertEqual(hit(dummy, *center(dev_main.RECT_BTN_MASTER), "flashcard"), "master")
        self.assertEqual(hit(dummy, *center(dev_main.RECT_BTN_NEXT), "flashcard"), "next")
        self.assertEqual(hit(dummy, *center(dev_main.RECT_BACK), "flashcard"), "back")

    def test_archive_flashcard_via_ui_control_and_voice_tool(self) -> None:
        archived_sync_calls: list[tuple[str, bool]] = []

        class StubClient:
            configured = True
            server_url = "http://stub"
            auth_error = False

            def outbox_count(self) -> int:
                return 0

            def push_vocab_card(self, *args, **kwargs):
                return {"ok": True}

            def mark_archived(self, card_id: str, archived: bool = True):
                archived_sync_calls.append((card_id, bool(archived)))
                return {"ok": True}

        with tempfile.TemporaryDirectory() as tmp:
            state = MokuState(data_dir=Path(tmp), server_client=StubClient())
            saved = state.save_vocab_card("pick-me-up", "提神饮品", "Coffee is a great pick-me-up.", kind="vocab")
            card_id = saved["card_id"]
            state.save_vocab_card("decaf", "低因咖啡", "Try decaf after dinner.", kind="vocab")
            initial_total = state.snapshot()["cards_total"]

            server = MokuBridgeServer(state, host="127.0.0.1", port=0, quiet=True)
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
                # 1) Voice archive with empty term and no practice_card -> 400 honest prompt
                code, bad, _ = post("/tools/archive_flashcard", {})
                self.assertEqual(code, 400)
                self.assertFalse(bad["ok"])

                # 2) Voice archive by term removes card from active deck & persists
                code, res, n = post("/tools/archive_flashcard", {"term": "pick-me-up"})
                self.assertEqual(code, 200)
                self.assertTrue(res["ok"])
                self.assertEqual(res["card_id"], card_id)
                self.assertEqual(res["remaining_cards"], initial_total - 1)
                self.assertEqual(res["archived_count"], 1)
                self.assertLessEqual(n, MAX_TOOL_RESPONSE_BYTES)

                # 3) Voice unarchive restores the card cleanly
                code, unres, _ = post("/tools/archive_flashcard", {"term": "pick-me-up", "action": "unarchive"})
                self.assertEqual(code, 200)
                self.assertFalse(unres["archived"])
                self.assertEqual(unres["remaining_cards"], initial_total)

                # 4) Voice archive without term during [CARD_PRACTICE] targets active practice_card
                state.set_practice_card({"id": card_id, "term": "pick-me-up", "meaning_zh": "提神饮品"})
                code, pres, _ = post("/tools/archive_flashcard", {})
                self.assertEqual(code, 200)
                self.assertEqual(pres["card_id"], card_id)
                self.assertIsNone(state.snapshot()["practice_card"])

                # 5) UI /control archive_card archives current flashcard
                cur_before = state.current_flashcard()["id"]
                code, cres, _ = post("/control", {"action": "archive_card"})
                self.assertEqual(code, 200)
                self.assertEqual(cres["card_id"], cur_before)
                self.assertEqual(cres["archived_count"], 2)

                # Reload from disk preserves archived_ids
                reloaded = MokuState(data_dir=Path(tmp))
                self.assertEqual(reloaded.snapshot()["archived_count"], 2)
                self.assertEqual(reloaded.snapshot()["cards_total"], initial_total - 2)
            finally:
                server.stop()

    def test_card_swipe_controller_gestures_and_spring(self) -> None:
        import main as dev_main

        stride = dev_main.CARD_STRIDE
        ctrl = dev_main.CardSwipeController(stride=stride)

        # Tap without drag -> step 0
        ctrl.on_down(300, 200, 0.0, can_swipe=True)
        ctrl.on_move(302, 201, 0.04)
        self.assertEqual(ctrl.on_up(0.08), 0)
        self.assertEqual(ctrl.offset_x, 0.0)

        # Slow drag left past threshold -> +1 with +stride continuity & settle to 0
        ctrl.on_down(400, 200, 1.0, can_swipe=True)
        for i in range(1, 6):
            ctrl.on_move(400 - i * 30, 200, 1.0 + i * 0.08)
        drag_offset = ctrl.offset_x
        self.assertLess(drag_offset, -100.0)
        step = ctrl.on_up(1.42)
        self.assertEqual(step, 1)
        self.assertAlmostEqual(ctrl.offset_x, drag_offset + stride, places=3)
        for k in range(1, 45):
            ctrl.tick(1.42 + k * 0.025)
        self.assertEqual(ctrl.offset_x, 0.0)
        self.assertEqual(ctrl.vel_x, 0.0)

        # Slow drag right past threshold -> -1 with -stride continuity & settle to 0
        ctrl.on_down(200, 200, 3.0, can_swipe=True)
        for i in range(1, 6):
            ctrl.on_move(200 + i * 30, 200, 3.0 + i * 0.08)
        drag_offset = ctrl.offset_x
        self.assertGreater(drag_offset, 100.0)
        step = ctrl.on_up(3.42)
        self.assertEqual(step, -1)
        self.assertAlmostEqual(ctrl.offset_x, drag_offset - stride, places=3)
        for k in range(1, 45):
            ctrl.tick(3.42 + k * 0.025)
        self.assertEqual(ctrl.offset_x, 0.0)

        # Fast flick left (short distance < threshold, high velocity) -> +1
        ctrl.on_down(360, 200, 5.0, can_swipe=True)
        ctrl.on_move(340, 200, 5.02)
        ctrl.on_move(310, 200, 5.04)
        self.assertEqual(ctrl.on_up(5.05), 1)
        ctrl.reset()

        # Fast flick right -> -1
        ctrl.on_down(240, 200, 6.0, can_swipe=True)
        ctrl.on_move(260, 200, 6.02)
        ctrl.on_move(290, 200, 6.04)
        self.assertEqual(ctrl.on_up(6.05), -1)
        ctrl.reset()

        # Short slow drag -> 0 and snap back
        ctrl.on_down(300, 200, 7.0, can_swipe=True)
        ctrl.on_move(270, 200, 7.20)
        ctrl.on_move(250, 200, 7.40)
        self.assertEqual(ctrl.on_up(7.50), 0)
        for k in range(1, 40):
            ctrl.tick(7.50 + k * 0.025)
        self.assertEqual(ctrl.offset_x, 0.0)

        # Single-card rubber-band clamp <= 64px, step 0, snap back
        ctrl.on_down(400, 200, 9.0, can_swipe=False)
        ctrl.on_move(390, 200, 9.05)
        ctrl.on_move(0, 200, 9.20)
        self.assertLessEqual(abs(ctrl.offset_x), 64.0)
        self.assertGreater(abs(ctrl.offset_x), 0.0)
        self.assertEqual(ctrl.on_up(9.25), 0)
        for k in range(1, 40):
            ctrl.tick(9.25 + k * 0.025)
        self.assertEqual(ctrl.offset_x, 0.0)

        # Mid-flight grab preserves offset with zero jump
        ctrl.animate_step(1, 10.0)
        self.assertAlmostEqual(ctrl.offset_x, stride, places=3)
        ctrl.tick(10.05)
        mid_offset = ctrl.offset_x
        self.assertGreater(mid_offset, 10.0)
        ctrl.on_down(300, 200, 10.06, can_swipe=True)
        ctrl.on_move(300, 200, 10.07)
        self.assertAlmostEqual(ctrl.offset_x, mid_offset, places=3)
        self.assertEqual(ctrl.on_up(10.08), -1)
        ctrl.reset()

        # animate_step(+1) settles smoothly to 0.0
        ctrl.animate_step(1, 12.0)
        self.assertTrue(ctrl.is_animating())
        self.assertAlmostEqual(ctrl.offset_x, stride, places=3)
        for k in range(1, 50):
            ctrl.tick(12.0 + k * 0.025)
        self.assertEqual(ctrl.offset_x, 0.0)
        self.assertFalse(ctrl.is_animating())

    def test_backlight_controller_and_desk_bubble_hitbox(self) -> None:
        import main as dev_main

        dummy = object()
        hit = dev_main.MokuDeviceApp._hit_button
        bx, by, bw, bh = dev_main.RECT_BUBBLE
        self.assertEqual(hit(dummy, bx + bw // 2, by + bh // 2, "desk"), "open_ambient_card")
        cx, cy, cw, ch = dev_main.RECT_BTN_CARD
        self.assertEqual(hit(dummy, cx + cw // 2, cy + ch // 2, "desk"), "open_card")

        with tempfile.TemporaryDirectory() as tmp:
            bl_dir = Path(tmp) / "panel0"
            bl_dir.mkdir(parents=True)
            b_file = bl_dir / "brightness"
            m_file = bl_dir / "max_brightness"
            b_file.write_text("100", encoding="utf-8")
            m_file.write_text("100", encoding="utf-8")

            ctl = dev_main.BacklightController(backlight_root=Path(tmp), dim_after_s=10.0, dim_ratio=0.2)
            self.assertTrue(ctl.available)
            self.assertFalse(ctl.update(sleeping=True, now=100.0))
            self.assertFalse(ctl.update(sleeping=True, now=109.0))
            self.assertEqual(b_file.read_text(encoding="utf-8").strip(), "100")

            # After 10s continuous sleeping -> dims to 20
            self.assertTrue(ctl.update(sleeping=True, now=110.5))
            self.assertTrue(ctl.dimmed)
            self.assertEqual(b_file.read_text(encoding="utf-8").strip(), "20")

            # Wake / touch -> restores original brightness 100
            self.assertFalse(ctl.update(sleeping=False, now=112.0))
            self.assertFalse(ctl.dimmed)
            self.assertEqual(b_file.read_text(encoding="utf-8").strip(), "100")

    def test_auto_finish_session_and_srs_ambient_and_vision_busy(self) -> None:
        import datetime as dt
        from vision_snapshot import VisionSnapshotService

        pushed: list[dict] = []

        class StubClient:
            configured = True
            server_url = "http://stub"
            auth_error = False

            def outbox_count(self) -> int:
                return 0

            def push_vocab_card(self, *args, **kwargs):
                return {"ok": True}

            def mark_mastered(self, *args, **kwargs):
                return {"ok": True}

            def push_finish_session(self, summary, mode="audio", missed_cards=None, session_key="", metrics=None):
                pushed.append({"summary": summary, "mode": mode, "metrics": metrics})
                return {"ok": True, "streak_days": 1, "total_practice_days": 1}

        with tempfile.TemporaryDirectory() as tmp:
            state = MokuState(data_dir=Path(tmp), server_client=StubClient())

            # 1) Too short & <2 turns & 0 cards -> skipped (returns None)
            state.enter_session("audio")
            state.begin_session_log("audio")
            state.record_chat_turn("moku", "Hi!")
            skip_res = state.auto_finish_session_if_needed("audio", min_turns=2, min_duration_s=20.0)
            self.assertIsNone(skip_res)
            self.assertEqual(len(pushed), 0)

            # 2) >=2 turns triggers auto-finish once, and second call is idempotent
            state.record_chat_turn("moku", "How was your morning?")
            ok_res = state.auto_finish_session_if_needed("audio", min_turns=2, min_duration_s=20.0)
            self.assertIsNotNone(ok_res)
            self.assertTrue(ok_res["ok"])
            self.assertEqual(len(pushed), 1)
            self.assertEqual(pushed[0]["metrics"]["turns_count"], 2)
            dup_res = state.auto_finish_session_if_needed("audio", min_turns=2, min_duration_s=20.0)
            self.assertIsNone(dup_res)
            self.assertEqual(len(pushed), 1)

            # 3) 3-stage SRS (+1d -> +3d -> +7d -> graduated), ambient card pick & focus
            saved = state.save_vocab_card("unwind", "放松一下", "I like to unwind with tea.", kind="vocab")
            cid = saved["card_id"]
            self.assertIsNotNone(state.focus_flashcard(cid))
            self.assertEqual(state.current_flashcard()["id"], cid)

            d0 = dt.date(2026, 12, 26)
            r1 = state.master_current_flashcard(today=d0)
            self.assertEqual(r1["review_stage"], 1)
            self.assertEqual(r1["interval_days"], 1)
            self.assertEqual(r1["next_review_at"], "2026-12-27")
            self.assertFalse(r1["graduated"])

            # Still hidden from due ambient cards on d0, resurfaces on d0 + 1d
            amb_d0 = state.pick_ambient_card(0, today=d0)
            self.assertTrue(amb_d0 is None or amb_d0["id"] != cid)
            d1 = dt.date(2026, 12, 27)
            state.focus_flashcard(cid, today=d1)
            r2 = state.master_current_flashcard(today=d1)
            self.assertEqual(r2["review_stage"], 2)
            self.assertEqual(r2["interval_days"], 3)
            self.assertEqual(r2["next_review_at"], "2026-12-30")

            d2 = dt.date(2026, 12, 30)
            state.focus_flashcard(cid, today=d2)
            r3 = state.master_current_flashcard(today=d2)
            self.assertEqual(r3["review_stage"], 3)
            self.assertEqual(r3["interval_days"], 7)
            self.assertEqual(r3["next_review_at"], "2027-01-06")

            d3 = dt.date(2027, 1, 6)
            state.focus_flashcard(cid, today=d3)
            r4 = state.master_current_flashcard(today=d3)
            self.assertEqual(r4["review_stage"], 4)
            self.assertTrue(r4["graduated"])
            self.assertEqual(r4["next_review_at"], "")

            # 4) VisionSnapshotService on_busy_change toggles state.vision_busy cleanly
            busy_trace: list[bool] = []
            def _on_busy(flag: bool) -> None:
                busy_trace.append(flag)
                state.set_vision_busy(flag)

            snap_file = Path(tmp) / "snap.jpg"
            snap_file.write_bytes(b"\xff\xd8\xff" + b"\x00" * 512 + b"\xff\xd9")
            svc = VisionSnapshotService(
                latest_jpg_path=snap_file,
                pinned_jpg_path=Path(tmp) / "pinned.jpg",
                describe_fn=lambda jpg, prompt: ("A desk mug.", "MiniCPM-V-4.7-35B-A3B"),
                on_busy_change=_on_busy,
            )
            res_v = svc.look_at_camera(focus="mug", session_mode="omni")
            self.assertTrue(res_v["ok"])
            self.assertEqual(busy_trace, [True, False])
            self.assertFalse(state.snapshot()["vision_busy"])


if __name__ == "__main__":
    unittest.main()
