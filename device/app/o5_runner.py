#!/usr/bin/env python3
"""Lifecycle manager for o5-harness-rs --headless coexisting with MaixPy GUI."""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from state import MokuState

READY_MARKERS = (
    "session.created",
    "state -> ready",
    "realtime ready",
    "ready for audio",
    "session_ready",
    "unit_001",
    "aec ready",
)


def read_system_volume(configs_path: Path = Path("/boot/configs"), fallback: int = 65) -> int:
    """Read MaixCAM2 system speaker volume (0..100) from /boot/configs."""
    try:
        if not configs_path.is_file():
            return fallback
        values: dict[str, str] = {}
        for line in configs_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            s = line.strip()
            if not s or s.startswith("#") or "=" not in s:
                continue
            k, v = s.split("=", 1)
            values[k.strip()] = v.strip()
        for key in ("maix_audio_output_volume", "maix_volume_speaker_volume"):
            raw = values.get(key)
            if raw is not None and raw != "":
                return max(0, min(100, int(round(float(raw)))))
    except Exception:
        pass
    return fallback


def find_o5_harness_dir(candidates: list[Path] | None = None) -> Path | None:
    """Return the first directory containing an executable o5-harness-rs binary.

    Does NOT modify permissions inside /maixapp/modelbest/.
    """
    if candidates is not None:
        dirs = list(candidates)
    else:
        dirs = []
        env_dir = os.environ.get("MOKU_O5_DIR", "").strip()
        if env_dir:
            dirs.append(Path(env_dir))
        dirs.append(Path("/maixapp/modelbest/current/apps/map_omni_cam2"))
        dirs.append(Path("/maixapp/modelbest/previous/apps/map_omni_cam2"))
        releases_root = Path("/maixapp/modelbest/releases")
        if releases_root.is_dir():
            for child in sorted(releases_root.iterdir(), reverse=True):
                dirs.append(child / "apps" / "map_omni_cam2")

    seen: set[str] = set()
    for d in dirs:
        try:
            key = str(d.resolve())
        except OSError:
            key = str(d)
        if key in seen:
            continue
        seen.add(key)
        bin_path = d / "o5-harness-rs"
        if bin_path.is_file() and os.access(bin_path, os.X_OK):
            return d
    return None


class O5Runner:
    """Spawns, monitors, and cleanly stops o5-harness-rs --headless."""

    def __init__(
        self,
        state: MokuState,
        default_config: Path | None = None,
        default_log: Path | None = None,
        harness_dir: Path | None = None,
        command_override: list[str] | None = None,
        almost_ready_s: float = 6.0,
        follow_system_volume: bool = True,
        system_configs_path: Path | None = None,
    ) -> None:
        self.state = state
        self.default_config = Path(default_config or "/root/.config/moku_english/o5_moku_config.json")
        self.default_log = Path(default_log or "/root/.config/moku_english/o5_harness.log")
        self.harness_dir = harness_dir
        self._command_override = command_override
        self.almost_ready_s = float(almost_ready_s)
        self.follow_system_volume = bool(follow_system_volume)
        self.system_configs_path = Path(system_configs_path or "/boot/configs")

        self._lock = threading.RLock()
        self._proc: subprocess.Popen | None = None
        self._watch_thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._stderr_fh = None
        self._active_log = self.default_log
        self._active_stderr = self.default_log.with_name("o5_stderr.log")
        self._active_mode = ""

    def is_running(self) -> bool:
        with self._lock:
            return self._proc is not None and self._proc.poll() is None

    def status(self) -> dict[str, Any]:
        with self._lock:
            running = self._proc is not None and self._proc.poll() is None
            pid = self._proc.pid if running and self._proc is not None else None
            return {
                "running": running,
                "pid": pid,
                "mode": self._active_mode if running else "",
                "log_file": str(self._active_log),
                "system_volume": read_system_volume(self.system_configs_path, fallback=65),
            }

    def _sync_config_volume(self, cfg_path: Path) -> int | None:
        if not cfg_path.is_file():
            return None
        try:
            sys_vol = read_system_volume(self.system_configs_path, fallback=65)
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return None
            audio_sec = data.setdefault("audio", {})
            if audio_sec.get("outputVolume") != sys_vol:
                audio_sec["outputVolume"] = sys_vol
                tmp = cfg_path.with_name(cfg_path.name + ".tmp")
                tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
                os.chmod(tmp, 0o600)
                os.replace(tmp, cfg_path)
            return sys_vol
        except Exception:
            return None

    def _read_combined_tail(self, log_path: Path, stderr_path: Path, max_bytes: int = 65536) -> str:
        parts: list[str] = []
        for p in (log_path, stderr_path):
            try:
                if not p.is_file():
                    continue
                size = p.stat().st_size
                with p.open("rb") as fh:
                    if size > max_bytes:
                        fh.seek(size - max_bytes)
                    parts.append(fh.read().decode("utf-8", errors="ignore"))
            except OSError:
                continue
        return "\n".join(parts).lower()

    def _watch_loop(
        self,
        proc: subprocess.Popen,
        log_path: Path,
        stderr_path: Path,
        started_at: float,
    ) -> None:
        switched_happy = False
        marked_active = False
        while not self._stop_event.is_set():
            if proc.poll() is not None:
                if not self._stop_event.is_set():
                    rc = proc.returncode
                    self.state.exit_session(error=f"O5 exited ({rc})" if rc else None)
                return
            if not marked_active:
                text = self._read_combined_tail(log_path, stderr_path)
                if any(marker in text for marker in READY_MARKERS):
                    self.state.mark_session_active()
                    marked_active = True
                elif not switched_happy and (time.monotonic() - started_at) >= self.almost_ready_s:
                    snap = self.state.snapshot()
                    if snap["mode"] == "session" and snap["session_phase"] == "connecting":
                        self.state.set_mood("happy", "Almost ready...")
                    switched_happy = True
            self._stop_event.wait(0.25)

    def _close_stderr(self) -> None:
        fh = self._stderr_fh
        self._stderr_fh = None
        if fh is not None:
            try:
                fh.close()
            except Exception:
                pass

    def start(
        self,
        mode: str = "audio",
        config_path: str | Path | None = None,
        log_path: str | Path | None = None,
    ) -> dict[str, Any]:
        clean_mode = str(mode or "audio").strip().lower()
        if clean_mode not in ("audio", "omni"):
            return {"ok": False, "error": f"Unsupported mode: {mode!r}"}

        self.stop()

        cfg = Path(config_path) if config_path else self.default_config
        log = Path(log_path) if log_path else self.default_log
        stderr_log = log.with_name("o5_stderr.log")

        if config_path is None and self.follow_system_volume and cfg.is_file():
            self._sync_config_volume(cfg)

        if self._command_override is not None:
            cmd = [*self._command_override, "--headless", "--mode", clean_mode, "--config", str(cfg), "--log-file", str(log)]
            cwd = None
        else:
            if not cfg.is_file():
                self.state.set_mood("cry", "Missing O5 config", duration_s=3.0, revert_mood="happy", revert_phrase="Tap for a quick flashcard")
                return {"ok": False, "error": f"Config not found: {cfg}"}
            hdir = self.harness_dir or find_o5_harness_dir()
            if hdir is None:
                self.state.set_mood("cry", "O5 binary not ready", duration_s=3.0, revert_mood="happy", revert_phrase="Tap for a quick flashcard")
                return {"ok": False, "error": "No executable o5-harness-rs found in /maixapp/modelbest/"}
            bin_path = hdir / "o5-harness-rs"
            cmd = [str(bin_path), "--headless", "--mode", clean_mode, "--config", str(cfg), "--log-file", str(log)]
            cwd = str(hdir)

        try:
            log.parent.mkdir(parents=True, exist_ok=True)
            log.write_text("", encoding="utf-8")
            stderr_log.write_text("", encoding="utf-8")
            stderr_fh = stderr_log.open("wb")
        except OSError as exc:
            return {"ok": False, "error": f"Cannot prepare log dir: {exc}"}

        env = os.environ.copy()
        env.setdefault("HOME", "/root")
        env["O5_SKIP_SETUP"] = "1"
        env["PYTHONUNBUFFERED"] = "1"

        try:
            proc = subprocess.Popen(
                cmd,
                cwd=cwd,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=stderr_fh,
                stderr=stderr_fh,
                start_new_session=True,
            )
        except OSError as exc:
            try:
                stderr_fh.close()
            except Exception:
                pass
            self.state.set_mood("cry", "Failed to start O5", duration_s=3.0, revert_mood="happy", revert_phrase="Tap for a quick flashcard")
            return {"ok": False, "error": f"Failed to spawn O5: {exc}"}

        with self._lock:
            self._proc = proc
            self._stderr_fh = stderr_fh
            self._active_log = log
            self._active_stderr = stderr_log
            self._active_mode = clean_mode
            self._stop_event = threading.Event()
            started_at = time.monotonic()
            self.state.enter_session(clean_mode)
            self._watch_thread = threading.Thread(
                target=self._watch_loop,
                args=(proc, log, stderr_log, started_at),
                name="o5-watcher",
                daemon=True,
            )
            self._watch_thread.start()

        return {"ok": True, "pid": proc.pid, "mode": clean_mode, "log_file": str(log), "stderr_log": str(stderr_log)}

    def stop(self) -> dict[str, Any]:
        with self._lock:
            proc = self._proc
            watcher = self._watch_thread
            stop_ev = self._stop_event
            self._proc = None
            self._watch_thread = None
            self._active_mode = ""

        stop_ev.set()
        was_running = False
        if proc is not None and proc.poll() is None:
            was_running = True
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
            except Exception:
                try:
                    proc.terminate()
                except Exception:
                    pass
            try:
                proc.wait(timeout=5.0)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
                try:
                    proc.wait(timeout=2.0)
                except Exception:
                    pass

        if watcher is not None:
            watcher.join(timeout=1.5)
        self._close_stderr()
        if was_running or self.state.snapshot().get("mode") == "session":
            self.state.exit_session()
        return {"ok": True, "stopped": was_running}
