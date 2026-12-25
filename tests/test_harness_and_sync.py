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
    map_ui_volume_to_o5 as apply_map_ui_volume,
    read_system_volume as apply_read_sys_vol,
    read_system_volume_scale as apply_read_sys_scale,
)
from o5_runner import (
    O5Runner,
    apply_speed_to_prompt as runner_cfg_speed,
    find_o5_harness_dir,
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
        self.assertTrue(merged["audio"]["residualEchoGuard"])
        self.assertEqual(merged["audio"]["micDuckWhilePlaying"], 0.35)
        self.assertFalse(merged["audio"]["micGateWhilePlaying"])
        self.assertFalse(merged["video"]["enabled"])
        self.assertEqual(len(merged["tools"]["custom"]["http"]), 4)
        self.assertEqual(merged["tools"]["custom"]["http"][0]["url"], "http://127.0.0.1:18790/tools/set_moku_mood")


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
            self.assertEqual(map_fn(50, scale=0.3), 15)
            self.assertEqual(map_fn(76, scale=0.3), 23)
            self.assertEqual(map_fn(100, scale=0.3), 30)
            self.assertEqual(map_fn(100, scale=0.8), 30)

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

            # Explicit override keeps outputVolume=0 untouched
            res1 = runner.start(mode="audio", config_path=override_cfg)
            self.assertTrue(res1["ok"])
            runner.stop()
            self.assertEqual(json.loads(override_cfg.read_text(encoding="utf-8"))["audio"]["outputVolume"], 0)

            # Default launch maps UI volume (76 * 0.3 = 23) and enables echo guards
            res2 = runner.start(mode="audio")
            self.assertTrue(res2["ok"])
            runner.stop()
            synced_audio = json.loads(default_cfg.read_text(encoding="utf-8"))["audio"]
            self.assertEqual(synced_audio["outputVolume"], 23)
            self.assertTrue(synced_audio["echoCancel"])
            self.assertTrue(synced_audio["residualEchoGuard"])
            self.assertEqual(synced_audio["micDuckWhilePlaying"], 0.35)
            self.assertFalse(synced_audio["micGateWhilePlaying"])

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


if __name__ == "__main__":
    unittest.main()
