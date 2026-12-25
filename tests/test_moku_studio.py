#!/usr/bin/env python3
"""Unit tests for tools/moku_studio.py local Web live-preview server."""
from __future__ import annotations

import io
import json
import sys
import unittest
import urllib.request
from pathlib import Path

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = REPO_ROOT / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from moku_studio import MokuStudioServer


class TestMokuStudio(unittest.TestCase):
    def setUp(self) -> None:
        self.studio = MokuStudioServer(host="127.0.0.1", port=0, quiet=True)
        self.studio.start()
        host, port = self.studio.address
        self.base = f"http://{host}:{port}"

    def tearDown(self) -> None:
        self.studio.stop()

    def _get(self, path: str) -> tuple[int, bytes, str]:
        with urllib.request.urlopen(f"{self.base}{path}", timeout=5) as resp:
            return resp.status, resp.read(), resp.headers.get("Content-Type", "")

    def _post(self, path: str, payload: dict) -> tuple[int, dict]:
        req = urllib.request.Request(
            f"{self.base}{path}",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))

    def test_pages_catalog_and_frames(self) -> None:
        code, html, ctype = self._get("/")
        self.assertEqual(code, 200)
        self.assertIn("text/html", ctype)
        self.assertIn(b"Moku 3D Studio", html)

        code, cat_raw, _ = self._get("/api/catalog")
        self.assertEqual(code, 200)
        cat = json.loads(cat_raw.decode("utf-8"))
        self.assertEqual(len(cat["states"]), 9)
        self.assertEqual(len(cat["fx"]), 15)
        self.assertEqual(len(cat["moods"]), 18)

        code, stage_png, ctype = self._get("/frame.png")
        self.assertEqual(code, 200)
        self.assertIn("image/png", ctype)
        with Image.open(io.BytesIO(stage_png)) as im:
            self.assertEqual(im.size, (300, 260))

        code, dev_png, ctype = self._get("/frame.png?view=device")
        self.assertEqual(code, 200)
        self.assertIn("image/png", ctype)
        with Image.open(io.BytesIO(dev_png)) as im:
            self.assertEqual(im.size, (640, 480))

    def test_controls_and_pointer(self) -> None:
        for mood in ("speaking", "working", "cry", "confused", "curious", "hug", "melt", "flame_up", "ok"):
            code, st = self._post("/api/control", {"action": "mood", "mood": mood})
            self.assertEqual(code, 200)
            self.assertEqual(st["mood"], mood)

        code, st = self._post("/api/control", {"action": "scene", "scene": "omni_curious"})
        self.assertEqual(code, 200)
        self.assertEqual(st["session_mode"], "omni")
        self.assertTrue(st["locked"])

        code, st = self._post("/api/control", {"action": "raw", "state": 3, "mood_fx": 0, "hold_tablet": False})
        self.assertEqual(code, 200)
        self.assertEqual(st["state"], 3)
        self.assertTrue(st["raw_override"])

        code, st = self._post("/api/control", {"action": "raw", "state": None, "mood_fx": None})
        self.assertEqual(code, 200)
        self.assertFalse(st["raw_override"])

        code, st = self._post("/api/control", {"action": "pet"})
        self.assertEqual(code, 200)
        self.assertEqual(st["last_event"], "pet:petting")

        code, st = self._post("/api/control", {"action": "shake"})
        self.assertEqual(code, 200)
        self.assertEqual(st["state"], 5)

        code, st = self._post("/api/pointer", {"event": "poke"})
        self.assertEqual(code, 200)
        self.assertIn("gesture", st)

        code, st = self._post("/api/pointer", {"event": "drag", "dx": 18, "dy": -4})
        self.assertEqual(code, 200)
        code, st = self._post("/api/pointer", {"event": "release"})
        self.assertEqual(code, 200)


if __name__ == "__main__":
    unittest.main()
