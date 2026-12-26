#!/usr/bin/env python3
"""Unit tests for apply_config.py, DeviceServerClient outbox sync, and O5Runner."""
from __future__ import annotations

import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
APP_DIR = REPO_ROOT / "device" / "app"
HARNESS_DIR = REPO_ROOT / "device" / "harness"
SERVER_DIR = REPO_ROOT / "server"

for p in (APP_DIR, HARNESS_DIR, SERVER_DIR):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from app import MokuServer
from apply_config import (
    apply_speed_to_prompt as apply_cfg_speed,
    build_config,
    compute_aec_profile as apply_compute_aec_profile,
    map_ui_volume_to_o5 as apply_map_ui_volume,
    read_system_volume as apply_read_sys_vol,
    read_system_volume_scale as apply_read_sys_scale,
)
from o5_runner import (
    DEFAULT_ALSA_BASE_RX_DIG_GAIN,
    DEFAULT_ALSA_MAX_ANA_GAIN,
    DEFAULT_ALSA_MAX_GAIN,
    MAX_O5_OUTPUT_VOLUME,
    O5Runner,
    apply_camera_mode_to_prompt,
    apply_card_practice_to_prompt,
    apply_speed_to_prompt as runner_cfg_speed,
    compute_aec_profile as runner_compute_aec_profile,
    find_o5_harness_dir,
    map_ui_volume_to_alsa,
    map_ui_volume_to_o5 as runner_map_ui_volume,
    read_system_volume as runner_read_sys_vol,
    read_system_volume_scale as runner_read_sys_scale,
    write_system_volume,
)
from server_client import DeviceServerClient
from state import MokuState


class TestApplyConfig(unittest.TestCase):
    def test_merge_preserves_credentials_and_sets_tools(self) -> None:
        base = {
            "version": 1,
            "foreground": {"endpoint": "wss://base", "apiKey": "", "autoStartSession": False, "taskPrompt": ""},
            "audio": {"outputVolume": 14},
            "video": {"enabled": True},
            "log": {"file": "", "level": "info"},
            "tools": {"custom": {"http": [], "mcp": []}},
        }
        inherit = {
            "foreground": {"endpoint": "wss://custom.example", "apiKey": "sk-test-123", "voice": "builtin:v1"},
            "network": {"mode": "wifi"},
        }
        tools = json.loads((HARNESS_DIR / "tools.template.json").read_text(encoding="utf-8"))
        prompt = (HARNESS_DIR / "task_prompt.txt").read_text(encoding="utf-8")

        merged = build_config(
            base_cfg=base,
            task_prompt=prompt,
            tools=tools,
            inherit_cfg=inherit,
            volume=0,
            mode="audio",
            bridge_url="http://127.0.0.1:18790",
            camera_feeder_path="/maixapp/apps/moku_english/harness/moku_camera_feeder.py",
        )
        # Base dict untouched
        self.assertEqual(base["foreground"]["apiKey"], "")
        self.assertEqual(base["tools"]["custom"]["http"], [])
        # Merged values correct
        self.assertEqual(merged["foreground"]["apiKey"], "sk-test-123")
        self.assertEqual(merged["foreground"]["endpoint"], "wss://custom.example")
        self.assertTrue(merged["foreground"]["autoStartSession"])
        self.assertEqual(merged["audio"]["outputVolume"], 0)
        self.assertEqual(
            merged["device"]["cameraFeederPath"],
            "/maixapp/apps/moku_english/harness/moku_camera_feeder.py",
        )
        self.assertTrue(merged["audio"]["echoCancel"])
        self.assertTrue(merged["audio"]["micGateWhilePlaying"])
        self.assertEqual(merged["audio"]["gateTailMs"], 350)
        self.assertTrue(merged["audio"]["residualEchoGuard"])
        self.assertEqual(merged["audio"]["micDuckWhilePlaying"], 0.35)
        self.assertTrue(merged["audio"]["echoTrace"])
        self.assertEqual(merged["log"]["level"], "debug")
        self.assertFalse(merged["video"]["enabled"])
        self.assertEqual(merged["video"]["width"], 320)
        self.assertEqual(merged["video"]["height"], 240)
        self.assertEqual(merged["video"]["jpegQuality"], 38)
        self.assertEqual(len(merged["tools"]["custom"]["http"]), 9)
        self.assertEqual(merged["tools"]["custom"]["http"][0]["url"], "http://127.0.0.1:18790/tools/set_moku_mood")
        tool_names = [t["name"] for t in merged["tools"]["custom"]["http"]]
        self.assertIn("save_vocab_card", tool_names)
        self.assertIn("archive_flashcard", tool_names)
        self.assertIn("get_recent_chats", tool_names)
        self.assertIn("look_at_camera", tool_names)
        self.assertIn("set_voice_settings", tool_names)
        look_tool = next(t for t in merged["tools"]["custom"]["http"] if t["name"] == "look_at_camera")
        self.assertEqual(look_tool["timeoutSeconds"], 15)


class TestDeviceServerSync(unittest.TestCase):
    def test_online_sync_and_offline_outbox_flush(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dev_data = root / "dev"
            srv_data = root / "srv_data"
            vault = root / "vault"

            # Queue offline write first (pointing to closed port)
            offline_client = DeviceServerClient(data_dir=dev_data, server_url="http://127.0.0.1:1", timeout=0.4)
            state = MokuState(data_dir=dev_data, server_client=offline_client)
            res = state.log_english_tip("I very like tea", "I'm really into tea", "very 不修饰动词")
            self.assertTrue(res["ok"])
            self.assertFalse(res["synced"])
            self.assertTrue((dev_data / "outbox.jsonl").is_file())

            # Now start real ephemeral MokuServer and flush
            srv = MokuServer(host="127.0.0.1", port=0, data_dir=srv_data, vault_dir=vault, quiet=True)
            srv.start()
            try:
                url = f"http://{srv.address[0]}:{srv.address[1]}"
                offline_client.server_url = url
                self.assertTrue(state.sync_from_server())
                self.assertFalse((dev_data / "outbox.jsonl").exists())

                reviews = srv.store.list_reviews()
                natives = [t["native_way"] for t in reviews["tips"]]
                self.assertIn("I'm really into tea", natives)

                done = state.finish_session("Synced session test", mode="omni")
                self.assertTrue(done["synced"])
                self.assertEqual(srv.store.list_reviews()["sessions_count"], 1)
            finally:
                srv.stop()

    def test_outbox_dead_letter_401_auth_and_non_overwrite_merge(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dev_data = root / "dev"
            srv_data = root / "srv_data"
            vault = root / "vault"

            srv = MokuServer(host="127.0.0.1", port=0, data_dir=srv_data, vault_dir=vault, auth_token="secret-tok", quiet=True)
            srv.start()
            try:
                url = f"http://{srv.address[0]}:{srv.address[1]}"

                # 1) Wrong token -> 401 sets sync_status='auth_error' and preserves queued entry
                bad_client = DeviceServerClient(data_dir=dev_data, server_url=url, auth_token="wrong-tok", timeout=1.0)
                state = MokuState(data_dir=dev_data, server_client=bad_client)
                state.log_english_tip("I very like tea", "I'm really into tea", "very 不修饰动词")
                self.assertEqual(state.snapshot()["sync_status"], "auth_error")
                self.assertEqual(state.snapshot()["outbox_pending"], 1)

                # 2) Inject a corrupt line and a permanent 400 payload ahead of the valid queued item
                existing_raw = (dev_data / "outbox.jsonl").read_text(encoding="utf-8").strip()
                poison_lines = [
                    "{not valid json",
                    json.dumps({"path": "/api/tips", "payload": {"user_said": "", "native_way": ""}}),
                    existing_raw,
                ]
                (dev_data / "outbox.jsonl").write_text("\n".join(poison_lines) + "\n", encoding="utf-8")

                # Fix token -> corrupt & 400 move to outbox_dead.jsonl without blocking the valid 3rd item
                bad_client.auth_token = "secret-tok"
                ok = state.sync_from_server()
                self.assertTrue(ok)
                self.assertEqual(bad_client.outbox_count(), 0)
                self.assertEqual(bad_client.dead_outbox_count(), 2)
                self.assertEqual(state.snapshot()["sync_status"], "synced")
                natives = [t["native_way"] for t in srv.store.list_reviews()["tips"]]
                self.assertIn("I'm really into tea", natives)

                # 3) Anti-overwrite merge when outbox still has pending items: local unsynced card must NOT be wiped
                class _PartialOutboxClient(DeviceServerClient):
                    def flush_outbox_detailed(self) -> dict:
                        return {"flushed": 0, "remaining": 1, "dead": 0, "auth_error": False, "error": "temporary"}

                    def outbox_count(self) -> int:
                        return 1

                p_client = _PartialOutboxClient(data_dir=dev_data, server_url=url, auth_token="secret-tok", timeout=1.0)
                state2 = MokuState(data_dir=dev_data, server_client=p_client)
                # Add a brand-new local card while server doesn't have it yet
                state2._custom_cards.insert(
                    0,
                    {
                        "id": "local_unsynced_1",
                        "kind": "vocab",
                        "chinglish": "unsynced context",
                        "native": "unsynced idiom",
                        "tip": "未同步词条",
                    },
                )
                state2._mastered_ids.add("card_02")
                # Sync pulls remote cards/mission, but because remaining_outbox=1 it must keep local card & mastered
                synced = state2.sync_from_server()
                self.assertFalse(synced)
                snap2 = state2.snapshot()
                self.assertEqual(snap2["sync_status"], "pending")
                self.assertEqual(snap2["outbox_pending"], 1)
                card_natives = [c["native"] for c in state2._custom_cards]
                self.assertIn("unsynced idiom", card_natives)
                self.assertIn("card_02", state2._mastered_ids)
            finally:
                srv.stop()


class TestO5Runner(unittest.TestCase):
    def test_find_executable_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bad = root / "1.1.14"
            good = root / "1.1.12"
            bad.mkdir()
            good.mkdir()
            (bad / "o5-harness-rs").write_text("#!/bin/sh\n", encoding="utf-8")
            (bad / "o5-harness-rs").chmod(0o644)
            (good / "o5-harness-rs").write_text("#!/bin/sh\n", encoding="utf-8")
            (good / "o5-harness-rs").chmod(0o755)
            found = find_o5_harness_dir([bad, good])
            self.assertEqual(found, good)

    def test_read_system_volume_and_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg1 = root / "configs1"
            cfg1.write_text(
                "maix_audio_output_volume=76\n"
                "maix_volume_speaker_volume=77\n"
                "maix_audio_output_volume_scale=0.3\n",
                encoding="utf-8",
            )
            self.assertEqual(apply_read_sys_vol(cfg1), 76)
            self.assertEqual(runner_read_sys_vol(cfg1), 76)
            self.assertAlmostEqual(apply_read_sys_scale(cfg1), 0.3)
            self.assertAlmostEqual(runner_read_sys_scale(cfg1), 0.3)

            cfg2 = root / "configs2"
            cfg2.write_text("maix_volume_speaker_volume=88\n", encoding="utf-8")
            self.assertEqual(apply_read_sys_vol(cfg2), 88)

            cfg3 = root / "configs3"
            cfg3.write_text("maix_audio_output_volume=150\nmaix_audio_output_volume_scale=1.5\n", encoding="utf-8")
            self.assertEqual(apply_read_sys_vol(cfg3), 100)
            self.assertAlmostEqual(apply_read_sys_scale(cfg3), 0.3)

            self.assertEqual(apply_read_sys_vol(root / "missing", fallback=65), 65)
            self.assertAlmostEqual(apply_read_sys_scale(root / "missing"), 0.3)

        for map_fn in (apply_map_ui_volume, runner_map_ui_volume):
            self.assertEqual(map_fn(0, scale=0.3), 0)
            self.assertEqual(map_fn(30, scale=0.3), 10)
            self.assertEqual(map_fn(50, scale=0.3), 15)
            self.assertEqual(map_fn(60, scale=0.3), 18)
            self.assertEqual(map_fn(76, scale=0.3), 23)
            self.assertEqual(map_fn(100, scale=0.3), 30)
            self.assertEqual(map_fn(100, scale=0.8), 36)

    def test_compute_aec_profile_follows_volume(self) -> None:
        expected = {
            0: (0.35, 350, 0),
            10: (0.45, 300, 0),
            40: (0.45, 300, 0),
            60: (0.35, 367, 0),
            76: (0.27, 430, 4),
            100: (0.15, 550, 10),
        }
        for vol, (duck, tail_ms, rx_trim) in expected.items():
            p_apply = apply_compute_aec_profile(vol)
            p_runner = runner_compute_aec_profile(vol)
            self.assertEqual(p_apply, p_runner)
            self.assertEqual(p_runner["mic_duck_while_playing"], duck)
            self.assertEqual(p_runner["gate_tail_ms"], tail_ms)
            self.assertEqual(p_runner["rx_dig_trim_steps"], rx_trim)

    def test_write_system_volume_and_idempotent_speed_prompt(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = root / "configs"
            cfg.write_text(
                "maix_language_locale=zh\n"
                "maix_audio_output_volume=76\n"
                "maix_volume_speaker_volume=77\n",
                encoding="utf-8",
            )
            self.assertTrue(write_system_volume(50, cfg))
            txt = cfg.read_text(encoding="utf-8")
            self.assertIn("maix_language_locale=zh", txt)
            self.assertIn("maix_audio_output_volume=50", txt)
            self.assertIn("maix_volume_speaker_volume=50", txt)

        p1 = apply_cfg_speed("You are Moku.", "slow")
        self.assertIn("SLOW (0.8x)", p1)
        p2 = runner_cfg_speed(p1, "fast")
        self.assertEqual(p2.count("[SPEAKING_PACE]"), 1)
        self.assertNotIn("SLOW (0.8x)", p2)
        self.assertIn("FAST (1.2x)", p2)

    def test_start_syncs_default_config_volume_but_preserves_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sys_cfg = root / "boot_configs"
            sys_cfg.write_text(
                "maix_audio_output_volume=76\n"
                "maix_audio_output_volume_scale=0.3\n",
                encoding="utf-8",
            )

            default_cfg = root / "default.json"
            default_cfg.write_text(json.dumps({"audio": {"outputVolume": 14}}), encoding="utf-8")

            override_cfg = root / "silent.json"
            override_cfg.write_text(json.dumps({"audio": {"outputVolume": 0}}), encoding="utf-8")

            mock_script = root / "mock_o5_vol.py"
            mock_script.write_text("import signal, sys, time\nsignal.signal(signal.SIGTERM, lambda *_: sys.exit(0))\nwhile True: time.sleep(0.1)\n", encoding="utf-8")

            state = MokuState(data_dir=root / "state")
            runner = O5Runner(
                state=state,
                default_config=default_cfg,
                default_log=root / "o5.log",
                command_override=[sys.executable, str(mock_script)],
                follow_system_volume=True,
                system_configs_path=sys_cfg,
            )
            self.assertEqual(runner.status()["system_volume"], 76)
            self.assertEqual(runner.status()["o5_output_volume"], 23)
            self.assertEqual(runner.status()["aec_profile"], runner_compute_aec_profile(76))

            # Explicit override keeps outputVolume=0 untouched
            res1 = runner.start(mode="audio", config_path=override_cfg)
            self.assertTrue(res1["ok"])
            runner.stop()
            self.assertEqual(json.loads(override_cfg.read_text(encoding="utf-8"))["audio"]["outputVolume"], 0)

            # Default launch maps UI volume (76 * 0.3 = 23) and couples AEC profile to volume
            res2 = runner.start(mode="audio")
            self.assertTrue(res2["ok"])
            runner.stop()
            synced_cfg = json.loads(default_cfg.read_text(encoding="utf-8"))
            synced_audio = synced_cfg["audio"]
            aec76 = runner_compute_aec_profile(76)
            self.assertEqual(synced_audio["outputVolume"], 23)
            self.assertTrue(synced_audio["echoCancel"])
            self.assertTrue(synced_audio["micGateWhilePlaying"])
            self.assertEqual(synced_audio["gateTailMs"], aec76["gate_tail_ms"])
            self.assertTrue(synced_audio["residualEchoGuard"])
            self.assertEqual(synced_audio["micDuckWhilePlaying"], aec76["mic_duck_while_playing"])
            self.assertTrue(synced_audio["echoTrace"])
            self.assertEqual(synced_cfg["log"]["level"], "debug")

    def test_start_ready_transition_and_stop(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mock_script = root / "mock_o5.py"
            mock_script.write_text(
                "import signal, sys, time\n"
                "from pathlib import Path\n"
                "log_path = Path(sys.argv[sys.argv.index('--log-file') + 1])\n"
                "signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))\n"
                "time.sleep(0.35)\n"
                "log_path.write_text('info: session.created ok\\n23:44:55 INFO o5.main: [口播回合]  Hey! No Chinese! Try saying that in English with me.\\n', encoding='utf-8')\n"
                "while True: time.sleep(0.1)\n",
                encoding="utf-8",
            )
            state = MokuState(data_dir=root / "state")
            runner = O5Runner(
                state=state,
                default_config=root / "cfg.json",
                default_log=root / "o5.log",
                command_override=[sys.executable, str(mock_script)],
                almost_ready_s=10.0,
            )
            started = runner.start(mode="audio")
            self.assertTrue(started["ok"])
            self.assertTrue(runner.is_running())
            self.assertEqual(state.snapshot()["mood"], "sleepy")
            self.assertEqual(state.snapshot()["session_phase"], "connecting")

            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline:
                if state.snapshot()["session_phase"] == "active" and state.snapshot()["spoken_text"]:
                    break
                time.sleep(0.1)

            snap = state.snapshot()
            self.assertEqual(snap["session_phase"], "active")
            self.assertEqual(snap["mood"], "hug")
            self.assertEqual(snap["spoken_text"], "Hey! No Chinese! Try saying that in English with me.")

            stopped = runner.stop()
            self.assertTrue(stopped["ok"])
            self.assertTrue(stopped["stopped"])
            self.assertFalse(runner.is_running())
            self.assertEqual(state.snapshot()["mode"], "desk")

    def test_card_practice_prompt_and_chat_log_archive(self) -> None:
        base_prompt = "You are Moku."
        card = {
            "kind": "vocab",
            "term": "pick-me-up",
            "meaning_zh": "提神饮品",
            "context": "Coffee sounds like a great pick-me-up.",
            "excerpt": ["Coffee sounds like a great pick-me-up."],
        }
        injected = apply_card_practice_to_prompt(base_prompt, card)
        self.assertIn("[CARD_PRACTICE]", injected)
        self.assertIn("pick-me-up", injected)
        self.assertIn("提神饮品", injected)
        # Re-applying replaces idempotently
        injected2 = apply_card_practice_to_prompt(
            injected,
            {
                "kind": "vocab",
                "term": "cozy vibe",
                "meaning_zh": "温馨惬意的氛围",
                "context": "It definitely keeps the cozy vibe.",
                "excerpt": ["It definitely keeps the cozy vibe."],
            },
        )
        self.assertEqual(injected2.count("[CARD_PRACTICE]"), 1)
        self.assertNotIn("pick-me-up", injected2)
        self.assertIn("cozy vibe", injected2)
        # Stripping removes block cleanly
        stripped = apply_card_practice_to_prompt(injected2, None)
        self.assertNotIn("[CARD_PRACTICE]", stripped)
        self.assertEqual(stripped, base_prompt)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            srv_data = root / "srv_data"
            vault = root / "vault"
            dev_data = root / "dev_data"
            cfg = root / "o5.json"
            cfg.write_text(json.dumps({"foreground": {"taskPrompt": "You are Moku."}, "audio": {"outputVolume": 0}}), encoding="utf-8")

            mock_script = root / "mock_o5_log.py"
            mock_script.write_text(
                "import signal, sys, time\n"
                "from pathlib import Path\n"
                "log_path = Path(sys.argv[sys.argv.index('--log-file') + 1])\n"
                "signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))\n"
                "time.sleep(0.2)\n"
                "log_path.write_text('info: session.created ok\\n00:01:02 INFO o5.main: [口播回合] Coffee sounds like a great pick-me-up.\\n', encoding='utf-8')\n"
                "while True: time.sleep(0.1)\n",
                encoding="utf-8",
            )

            srv = MokuServer(host="127.0.0.1", port=0, data_dir=srv_data, vault_dir=vault, quiet=True)
            srv.start()
            try:
                url = f"http://{srv.address[0]}:{srv.address[1]}"
                client = DeviceServerClient(data_dir=dev_data, server_url=url, timeout=2.0)
                state = MokuState(data_dir=dev_data, server_client=client)
                runner = O5Runner(
                    state=state,
                    default_config=cfg,
                    default_log=root / "o5.log",
                    command_override=[sys.executable, str(mock_script)],
                    follow_system_volume=False,
                )
                # Launch from card -> injects [CARD_PRACTICE]
                self.assertTrue(runner.start(mode="audio", practice_card=card)["ok"])
                prompt_with_card = json.loads(cfg.read_text(encoding="utf-8"))["foreground"]["taskPrompt"]
                self.assertIn("[CARD_PRACTICE]", prompt_with_card)
                self.assertIn("pick-me-up", prompt_with_card)

                deadline = time.monotonic() + 2.5
                while time.monotonic() < deadline:
                    if state.snapshot()["spoken_text"]:
                        break
                    time.sleep(0.1)
                runner.stop()

                # Wait briefly for async chat log sync thread
                deadline = time.monotonic() + 2.5
                synced_logs = []
                while time.monotonic() < deadline:
                    synced_logs = srv.store.query_chat_logs(days=7, limit=5, query="pick-me-up")
                    if synced_logs:
                        break
                    time.sleep(0.1)
                self.assertTrue(synced_logs, "Expected chat log to sync to server")
                self.assertIn("pick-me-up", synced_logs[0]["turns"][0]["text"])

                # Normal launch clears [CARD_PRACTICE]
                self.assertTrue(runner.start(mode="audio", practice_card=None)["ok"])
                prompt_plain = json.loads(cfg.read_text(encoding="utf-8"))["foreground"]["taskPrompt"]
                self.assertNotIn("[CARD_PRACTICE]", prompt_plain)
                runner.stop()
            finally:
                srv.stop()

    def test_omni_runs_audio_only_with_preview_only_camera_subprocess(self) -> None:
        base = "You are Moku."
        with_cam = apply_camera_mode_to_prompt(base, camera_enabled=True)
        self.assertIn("[CAMERA_SNAPSHOT_MODE]", with_cam)
        self.assertIn("look_at_camera", with_cam)
        # Idempotent re-apply
        with_cam2 = apply_camera_mode_to_prompt(with_cam, camera_enabled=True)
        self.assertEqual(with_cam2.count("[CAMERA_SNAPSHOT_MODE]"), 1)
        # Clean strip when disabled
        stripped = apply_camera_mode_to_prompt(with_cam2, camera_enabled=False)
        self.assertNotIn("[CAMERA_SNAPSHOT_MODE]", stripped)
        self.assertEqual(stripped, base)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = root / "o5.json"
            cfg.write_text(
                json.dumps(
                    {
                        "foreground": {"mode": "omni", "taskPrompt": base},
                        "audio": {"outputVolume": 0},
                        "video": {"enabled": True, "width": 512, "height": 384, "jpegQuality": 60},
                    }
                ),
                encoding="utf-8",
            )
            o5_args_file = root / "o5_args.json"
            cam_args_file = root / "cam_args.json"
            mock_o5 = root / "mock_o5_args.py"
            mock_o5.write_text(
                "import json, signal, sys, time\n"
                "from pathlib import Path\n"
                f"Path({str(o5_args_file)!r}).write_text(json.dumps(sys.argv[1:]), encoding='utf-8')\n"
                "signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))\n"
                "while True: time.sleep(0.1)\n",
                encoding="utf-8",
            )
            mock_cam = root / "mock_cam_args.py"
            mock_cam.write_text(
                "import json, signal, sys, time\n"
                "from pathlib import Path\n"
                f"Path({str(cam_args_file)!r}).write_text(json.dumps(sys.argv[1:]), encoding='utf-8')\n"
                "signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))\n"
                "while True: time.sleep(0.1)\n",
                encoding="utf-8",
            )

            class StubVision:
                def __init__(self) -> None:
                    self.prewarms = 0
                    self.cleanups = 0

                def prewarm(self) -> None:
                    self.prewarms += 1

                def cleanup_files(self) -> None:
                    self.cleanups += 1

            vision_stub = StubVision()
            state = MokuState(data_dir=root / "state")
            runner = O5Runner(
                state=state,
                default_config=cfg,
                default_log=root / "o5.log",
                command_override=[sys.executable, str(mock_o5)],
                camera_preview_cmd_override=[sys.executable, str(mock_cam)],
                follow_system_volume=False,
                vision_service=vision_stub,
            )
            res = runner.start(mode="omni")
            self.assertTrue(res["ok"])
            self.assertEqual(res["mode"], "omni")
            self.assertEqual(res["o5_mode"], "audio")
            self.assertTrue(res["cam_preview_running"])
            self.assertTrue(runner.status()["cam_preview_running"])
            self.assertEqual(vision_stub.prewarms, 1)

            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline and not (o5_args_file.exists() and cam_args_file.exists()):
                time.sleep(0.05)

            o5_args = json.loads(o5_args_file.read_text(encoding="utf-8"))
            cam_args = json.loads(cam_args_file.read_text(encoding="utf-8"))
            self.assertIn("--mode", o5_args)
            self.assertEqual(o5_args[o5_args.index("--mode") + 1], "audio")
            self.assertIn("--preview-only", cam_args)
            self.assertEqual(cam_args[cam_args.index("--snap-width") + 1], "320")
            self.assertEqual(cam_args[cam_args.index("--snap-height") + 1], "240")
            self.assertEqual(cam_args[cam_args.index("--snap-quality") + 1], "38")

            synced = json.loads(cfg.read_text(encoding="utf-8"))
            self.assertFalse(synced["video"]["enabled"])
            self.assertEqual(synced["foreground"]["mode"], "audio")
            self.assertIn("[CAMERA_SNAPSHOT_MODE]", synced["foreground"]["taskPrompt"])

            runner.stop()
            self.assertFalse(runner.is_running())
            self.assertFalse(runner.status()["cam_preview_running"])
            self.assertGreaterEqual(vision_stub.cleanups, 1)

            # Starting plain audio mode must strip [CAMERA_SNAPSHOT_MODE] and NOT launch camera preview or prewarm
            prewarms_before_audio = vision_stub.prewarms
            res_audio = runner.start(mode="audio")
            self.assertTrue(res_audio["ok"])
            self.assertFalse(res_audio["cam_preview_running"])
            self.assertFalse(runner.status()["cam_preview_running"])
            self.assertEqual(vision_stub.prewarms, prewarms_before_audio)
            synced_audio = json.loads(cfg.read_text(encoding="utf-8"))
            self.assertNotIn("[CAMERA_SNAPSHOT_MODE]", synced_audio["foreground"]["taskPrompt"])
            runner.stop()

    def test_map_ui_volume_to_alsa_curve(self) -> None:
        self.assertEqual(DEFAULT_ALSA_MAX_GAIN, 40)
        m0 = map_ui_volume_to_alsa(0)
        self.assertTrue(m0["mute"])
        self.assertEqual(m0["ana_gain"], 0)
        self.assertEqual(m0["dig_gain"], 0)
        self.assertEqual(m0["rx_dig_gain"], DEFAULT_ALSA_BASE_RX_DIG_GAIN)

        prev_score = -1
        prev_rx = DEFAULT_ALSA_BASE_RX_DIG_GAIN
        for v in (10, 20, 40, 60, 80, 100):
            cur = map_ui_volume_to_alsa(v)
            self.assertFalse(cur["mute"])
            self.assertGreaterEqual(cur["ana_gain"], 0)
            self.assertLessEqual(cur["ana_gain"], DEFAULT_ALSA_MAX_ANA_GAIN)
            self.assertGreaterEqual(cur["dig_gain"], 0)
            self.assertLessEqual(cur["dig_gain"], DEFAULT_ALSA_MAX_GAIN)
            self.assertLessEqual(cur["rx_dig_gain"], prev_rx)
            score = cur["ana_gain"] * 0.37 + cur["dig_gain"] * 0.50
            self.assertGreater(score, prev_score)
            prev_score = score
            prev_rx = cur["rx_dig_gain"]

        m100 = map_ui_volume_to_alsa(100)
        self.assertEqual(m100["ana_gain"], DEFAULT_ALSA_MAX_ANA_GAIN)
        self.assertEqual(m100["dig_gain"], 40)
        self.assertEqual(m100["rx_dig_gain"], 5)

    def test_live_alsa_volume_up_down_mute_restore_and_override_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sys_cfg = root / "boot_configs"
            sys_cfg.write_text("maix_audio_output_volume=0\nmaix_audio_output_volume_scale=0.3\n", encoding="utf-8")
            default_cfg = root / "default.json"
            default_cfg.write_text(json.dumps({"foreground": {"taskPrompt": "You are Moku."}, "audio": {"outputVolume": 0}}), encoding="utf-8")
            override_cfg = root / "silent.json"
            override_cfg.write_text(json.dumps({"audio": {"outputVolume": 0}}), encoding="utf-8")
            mock_script = root / "mock_o5_alsa.py"
            mock_script.write_text(
                "import signal, sys, time\n"
                "signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))\n"
                "while True: time.sleep(0.1)\n",
                encoding="utf-8",
            )

            state = MokuState(data_dir=root / "state")
            runner = O5Runner(
                state=state,
                default_config=default_cfg,
                default_log=root / "o5.log",
                command_override=[sys.executable, str(mock_script)],
                follow_system_volume=True,
                system_configs_path=sys_cfg,
                enable_alsa_live=True,
            )

            mixer_state = {
                "TX LEFT DIG GAIN": 15,
                "TX RIGHT DIG GAIN": 15,
                "TX LEFT ANA GAIN": 49,
                "TX RIGHT ANA GAIN": 49,
                "RX LEFT DIG GAIN": 15,
                "RX RIGHT DIG GAIN": 15,
                "DAC MUTE": "off",
            }
            calls: list[list[str]] = []

            def fake_amixer(args: list[str], capture: bool = False) -> str:
                calls.append(list(args))
                if capture and args[0] == "cget":
                    ctrl = args[1].split("=", 1)[1]
                    return f"  : values={mixer_state[ctrl]}\n"
                if args[:2] == ["-q", "cset"]:
                    ctrl = args[2].split("=", 1)[1]
                    raw_val = args[3]
                    mixer_state[ctrl] = raw_val if ctrl == "DAC MUTE" else int(raw_val)
                return ""

            runner._run_amixer = fake_amixer  # type: ignore[method-assign]

            # 1) Explicit override config must NOT touch ALSA or overwrite outputVolume=0
            res_ov = runner.start(mode="audio", config_path=override_cfg)
            self.assertTrue(res_ov["ok"])
            self.assertEqual(calls, [])
            runner.stop()
            self.assertEqual(json.loads(override_cfg.read_text(encoding="utf-8"))["audio"]["outputVolume"], 0)

            # 2) Starting muted (0%) keeps digital carrier outputVolume=36 and sets DAC MUTE=on
            res = runner.start(mode="audio")
            self.assertTrue(res["ok"])
            self.assertEqual(json.loads(default_cfg.read_text(encoding="utf-8"))["audio"]["outputVolume"], MAX_O5_OUTPUT_VOLUME)
            self.assertEqual(mixer_state["DAC MUTE"], "on")
            self.assertEqual(mixer_state["TX LEFT ANA GAIN"], 0)
            self.assertEqual(mixer_state["TX LEFT DIG GAIN"], 0)
            self.assertEqual(mixer_state["RX LEFT DIG GAIN"], 15)

            # 3) Raise live to 60% -> unmutes and raises ANA gain
            runner.apply_live_volume(60)
            self.assertEqual(mixer_state["DAC MUTE"], "off")
            mid_ana = mixer_state["TX LEFT ANA GAIN"]
            mid_dig = mixer_state["TX LEFT DIG GAIN"]
            self.assertGreater(mid_ana, 0)
            self.assertEqual(mixer_state["RX LEFT DIG GAIN"], 15)
            self.assertEqual(json.loads(default_cfg.read_text(encoding="utf-8"))["audio"]["outputVolume"], MAX_O5_OUTPUT_VOLUME)

            # 4) Raise further to 100% -> exceeds boot TX DIG GAIN=15 ceiling, trims RX DIG GAIN, tightens AEC config
            runner.apply_live_volume(100)
            self.assertGreaterEqual(mixer_state["TX LEFT ANA GAIN"], mid_ana)
            self.assertGreaterEqual(mixer_state["TX LEFT DIG GAIN"], mid_dig)
            self.assertEqual(mixer_state["TX LEFT ANA GAIN"], DEFAULT_ALSA_MAX_ANA_GAIN)
            self.assertEqual(mixer_state["TX LEFT DIG GAIN"], 40)
            self.assertEqual(mixer_state["RX LEFT DIG GAIN"], 5)
            self.assertEqual(mixer_state["RX RIGHT DIG GAIN"], 5)
            audio100 = json.loads(default_cfg.read_text(encoding="utf-8"))["audio"]
            self.assertEqual(audio100["outputVolume"], 36)
            self.assertEqual(audio100["micDuckWhilePlaying"], 0.15)
            self.assertEqual(audio100["gateTailMs"], 550)

            # 5) Lower live to 25% -> reduces ANA/DIG gain, restores RX DIG GAIN, relaxes AEC config
            runner.apply_live_volume(25)
            self.assertLess(mixer_state["TX LEFT ANA GAIN"], DEFAULT_ALSA_MAX_ANA_GAIN)
            self.assertEqual(mixer_state["TX LEFT DIG GAIN"], 0)
            self.assertEqual(mixer_state["RX LEFT DIG GAIN"], 15)
            self.assertEqual(mixer_state["RX RIGHT DIG GAIN"], 15)
            audio25 = json.loads(default_cfg.read_text(encoding="utf-8"))["audio"]
            self.assertEqual(audio25["micDuckWhilePlaying"], 0.45)
            self.assertEqual(audio25["gateTailMs"], 300)

            # 6) Stop restores original baseline
            runner.stop()
            self.assertEqual(mixer_state["DAC MUTE"], "off")
            self.assertEqual(mixer_state["TX LEFT ANA GAIN"], 49)
            self.assertEqual(mixer_state["TX LEFT DIG GAIN"], 15)
            self.assertEqual(mixer_state["RX LEFT DIG GAIN"], 15)
            self.assertEqual(mixer_state["RX RIGHT DIG GAIN"], 15)

    def test_stop_auto_finishes_and_connect_timeout_recovers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = root / "cfg.json"
            cfg.write_text(json.dumps({"foreground": {"taskPrompt": "You are Moku."}}), encoding="utf-8")

            # A) Manual stop after >=2 turns auto-finishes session with metrics
            ready_mock = root / "ready_mock.py"
            ready_mock.write_text(
                "import signal, sys, time\n"
                "signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))\n"
                "print('[event] state=ready', flush=True)\n"
                "while True: time.sleep(0.1)\n",
                encoding="utf-8",
            )
            state_a = MokuState(data_dir=root / "state_a")
            runner_a = O5Runner(
                state=state_a,
                default_config=cfg,
                default_log=root / "a.log",
                command_override=[sys.executable, str(ready_mock)],
                enable_alsa_live=False,
            )
            self.assertTrue(runner_a.start(mode="audio")["ok"])
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline and state_a.snapshot()["session_phase"] != "active":
                time.sleep(0.05)
            state_a.record_chat_turn("moku", "Hey there!")
            state_a.record_chat_turn("moku", "Tell me about your coffee.")
            stop_res = runner_a.stop()
            self.assertTrue(stop_res["ok"])
            self.assertTrue(stop_res["auto_finished"])
            self.assertGreaterEqual(state_a.snapshot()["streak_days"], 1)

            # B) Hung connecting process triggers connect_timeout_s cleanup & error message
            hang_mock = root / "hang_mock.py"
            hang_mock.write_text(
                "import signal, sys, time\n"
                "signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))\n"
                "while True: time.sleep(0.1)\n",
                encoding="utf-8",
            )
            state_b = MokuState(data_dir=root / "state_b")
            runner_b = O5Runner(
                state=state_b,
                default_config=cfg,
                default_log=root / "b.log",
                command_override=[sys.executable, str(hang_mock)],
                enable_alsa_live=False,
                connect_timeout_s=0.35,
            )
            self.assertTrue(runner_b.start(mode="audio")["ok"])
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline and state_b.snapshot()["mode"] == "session":
                time.sleep(0.05)
            snap_b = state_b.snapshot()
            self.assertEqual(snap_b["mode"], "desk")
            self.assertIn("连接超时", snap_b["phrase"])
            self.assertFalse(runner_b.is_running())


if __name__ == "__main__":
    unittest.main()
