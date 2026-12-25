#!/usr/bin/env python3
"""On-demand compressed camera snapshot & ModelBest Vision client for Moku English.

Reuses the board's read-only map_demos.config / map_demos.vision modules (never
modifying /maixapp/modelbest/) with strict TLS verification pinned to the system CA
bundle when Python's default openssl cert.pem path is absent on MaixCAM2.
"""
from __future__ import annotations

import os
import ssl
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any, Callable

from o5_runner import find_o5_harness_dir

CAM_PREVIEW_PATH = Path(os.environ.get("MOKU_CAM_PREVIEW_PATH", "/tmp/moku_cam_preview.rgb"))
CAM_LATEST_JPG_PATH = Path(os.environ.get("MOKU_CAM_LATEST_JPG_PATH", "/tmp/moku_cam_latest.jpg"))
CAM_PINNED_JPG_PATH = Path(os.environ.get("MOKU_CAM_PINNED_JPG_PATH", "/tmp/moku_cam_pinned.jpg"))
SNAP_WIDTH = int(os.environ.get("MOKU_SNAP_WIDTH", "320"))
SNAP_HEIGHT = int(os.environ.get("MOKU_SNAP_HEIGHT", "240"))
SNAP_QUALITY = max(20, min(70, int(os.environ.get("MOKU_SNAP_QUALITY", "38"))))
PRIMARY_VISION_MODEL = os.environ.get("MOKU_VISION_MODEL", "MiniCPM-V-4.7-35B-A3B")
FALLBACK_VISION_MODEL = "MiniCPM-V-4.7-1B"

PINNED_MAX_AGE_S = 15.0
LIVE_MAX_AGE_S = 4.0
MAX_SNAP_BYTES = 128 * 1024
SYSTEM_CA_FILE = "/etc/ssl/certs/ca-certificates.crt"

_BASE_PROMPT = (
    "You are the eyes of Moku, a friendly English-speaking desk pet. "
    "Describe what is shown in this compressed camera snapshot in 1-2 short, vivid English sentences "
    "(under 45 words): name the main object(s), colors, notable details, or visible text."
)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _build_strict_opener(timeout_cap_s: float = 9.0) -> Callable[..., Any]:
    cafile = SYSTEM_CA_FILE if Path(SYSTEM_CA_FILE).is_file() else None
    ctx = ssl.create_default_context(cafile=cafile)
    opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=ctx), _NoRedirect)

    def _open(request, timeout: float = 9.0):
        return opener.open(request, timeout=min(float(timeout), timeout_cap_s))

    return _open


def _is_valid_jpeg(raw: bytes) -> bool:
    return (
        isinstance(raw, bytes)
        and 4 <= len(raw) <= MAX_SNAP_BYTES
        and raw.startswith(b"\xff\xd8")
        and raw.endswith(b"\xff\xd9")
    )


def _describe_via_map_demos(
    jpeg_bytes: bytes,
    prompt: str,
    harness_dir: Path | None = None,
) -> tuple[str, str]:
    hdir = harness_dir or find_o5_harness_dir()
    if hdir is None:
        raise RuntimeError("map_demos unavailable (no executable o5-harness-rs dir found)")
    hdir_str = str(hdir)
    if hdir_str not in sys.path:
        sys.path.insert(0, hdir_str)
    from map_demos import config, vision  # type: ignore[import-not-found]

    creds = config.credentials()
    opener = _build_strict_opener(timeout_cap_s=9.0)
    models = [PRIMARY_VISION_MODEL]
    if FALLBACK_VISION_MODEL not in models:
        models.append(FALLBACK_VISION_MODEL)

    last_exc: Exception | None = None
    for model_id in models:
        try:
            text = vision.describe_jpeg(
                creds.api_key,
                jpeg_bytes,
                prompt,
                opener=opener,
                signer=creds.signer,
                model=model_id,
            )
            cleaned = " ".join(str(text or "").split()).strip()
            if cleaned:
                return cleaned, model_id
            last_exc = ValueError(f"Empty response from {model_id}")
        except Exception as exc:
            last_exc = exc
    raise RuntimeError(f"All vision models failed: {last_exc}")


class VisionSnapshotService:
    """Manages optional user-pinned snapshots and on-demand compressed JPEG inspection."""

    def __init__(
        self,
        latest_jpg_path: Path | None = None,
        pinned_jpg_path: Path | None = None,
        describe_fn: Callable[[bytes, str], tuple[str, str] | str] | None = None,
        harness_dir: Path | None = None,
        snap_width: int = SNAP_WIDTH,
        snap_height: int = SNAP_HEIGHT,
        snap_quality: int = SNAP_QUALITY,
    ) -> None:
        self.latest_jpg_path = Path(latest_jpg_path) if latest_jpg_path is not None else CAM_LATEST_JPG_PATH
        self.pinned_jpg_path = Path(pinned_jpg_path) if pinned_jpg_path is not None else CAM_PINNED_JPG_PATH
        self._describe_fn = describe_fn
        self.harness_dir = harness_dir
        self.snap_width = int(snap_width)
        self.snap_height = int(snap_height)
        self.snap_quality = max(20, min(70, int(snap_quality)))

    def latest_jpg_info(self) -> tuple[bool, int]:
        try:
            if not self.latest_jpg_path.is_file():
                return (False, 0)
            st = self.latest_jpg_path.stat()
            fresh = (time.time() - st.st_mtime) <= LIVE_MAX_AGE_S
            valid_size = 4 <= st.st_size <= MAX_SNAP_BYTES
            return (bool(fresh and valid_size), int(st.st_size))
        except OSError:
            return (False, 0)

    def _read_fresh_jpeg(self, path: Path, max_age_s: float) -> bytes | None:
        try:
            if not path.is_file():
                return None
            st = path.stat()
            if (time.time() - st.st_mtime) > max_age_s:
                return None
            if st.st_size < 4 or st.st_size > MAX_SNAP_BYTES:
                return None
            raw = path.read_bytes()
            return raw if _is_valid_jpeg(raw) else None
        except OSError:
            return None

    def pin_current_snapshot(self) -> dict[str, Any]:
        raw = self._read_fresh_jpeg(self.latest_jpg_path, LIVE_MAX_AGE_S)
        if raw is None:
            return {"ok": False, "error": "Camera frame not ready yet"}
        tmp = self.pinned_jpg_path.with_name(self.pinned_jpg_path.name + ".tmp")
        try:
            self.pinned_jpg_path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_bytes(raw)
            os.replace(tmp, self.pinned_jpg_path)
        except OSError as exc:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            return {"ok": False, "error": f"Failed to pin snapshot: {exc}"}
        return {
            "ok": True,
            "bytes": len(raw),
            "resolution": f"{self.snap_width}x{self.snap_height}",
            "quality": self.snap_quality,
        }

    def look_at_camera(self, focus: str = "", session_mode: str = "omni") -> dict[str, Any]:
        if str(session_mode or "").strip().lower() != "omni":
            return {
                "ok": False,
                "error": "Camera is off in Audio mode. Switch to Omni mode to show objects.",
            }

        source = ""
        raw = self._read_fresh_jpeg(self.pinned_jpg_path, PINNED_MAX_AGE_S)
        if raw is not None:
            source = "pinned"
            try:
                self.pinned_jpg_path.unlink(missing_ok=True)
            except OSError:
                pass
        else:
            raw = self._read_fresh_jpeg(self.latest_jpg_path, LIVE_MAX_AGE_S)
            if raw is not None:
                source = "live"

        if raw is None:
            return {
                "ok": False,
                "error": "Camera is still warming up; try again in a second.",
            }

        focus_clean = " ".join(str(focus or "").split()).strip()[:120]
        prompt = _BASE_PROMPT
        if focus_clean:
            prompt = f"{prompt} Focus especially on: {focus_clean}."

        t0 = time.monotonic()
        try:
            if self._describe_fn is not None:
                out = self._describe_fn(raw, prompt)
                if isinstance(out, tuple):
                    obs_raw, model_id = out[0], out[1]
                else:
                    obs_raw, model_id = str(out), PRIMARY_VISION_MODEL
            else:
                obs_raw, model_id = _describe_via_map_demos(raw, prompt, harness_dir=self.harness_dir)
        except Exception as exc:
            return {"ok": False, "error": f"Vision snapshot failed: {exc}"[:160]}

        elapsed_ms = int((time.monotonic() - t0) * 1000)
        obs = " ".join(str(obs_raw or "").split()).strip()
        if len(obs) > 360:
            obs = obs[:357].rstrip() + "..."
        if not obs:
            return {"ok": False, "error": "Vision snapshot returned an empty observation"}

        return {
            "ok": True,
            "observation": obs,
            "source": source,
            "bytes": len(raw),
            "resolution": f"{self.snap_width}x{self.snap_height}",
            "quality": self.snap_quality,
            "model": str(model_id or PRIMARY_VISION_MODEL),
            "elapsed_ms": elapsed_ms,
        }

    def cleanup_files(self) -> None:
        for p in (
            self.pinned_jpg_path,
            self.pinned_jpg_path.with_name(self.pinned_jpg_path.name + ".tmp"),
        ):
            try:
                p.unlink(missing_ok=True)
            except OSError:
                pass
