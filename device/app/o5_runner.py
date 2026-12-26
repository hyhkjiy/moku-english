#!/usr/bin/env python3
"""Lifecycle manager for o5-harness-rs --headless coexisting with MaixPy GUI."""
from __future__ import annotations

import json
import os
import re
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
CAM_PREVIEW_PATH = Path(os.environ.get("MOKU_CAM_PREVIEW_PATH", "/tmp/moku_cam_preview.rgb"))
CAM_LATEST_JPG_PATH = Path(os.environ.get("MOKU_CAM_LATEST_JPG_PATH", "/tmp/moku_cam_latest.jpg"))
CAM_PINNED_JPG_PATH = Path(os.environ.get("MOKU_CAM_PINNED_JPG_PATH", "/tmp/moku_cam_pinned.jpg"))
SNAP_WIDTH = int(os.environ.get("MOKU_SNAP_WIDTH", "320"))
SNAP_HEIGHT = int(os.environ.get("MOKU_SNAP_HEIGHT", "240"))
SNAP_QUALITY = max(20, min(70, int(os.environ.get("MOKU_SNAP_QUALITY", "38"))))


SPEED_DIRECTIVES = {
    "slow": "Speaking pace: SLOW (0.8x). Speak slowly, clearly, and distinctly with brief pauses between phrases, using simple everyday words.",
    "normal": "Speaking pace: NORMAL (1.0x). Speak at a natural, relaxed everyday conversational pace.",
    "fast": "Speaking pace: FAST (1.2x). Speak briskly and naturally like a native friend in casual conversation.",
}
_PACE_BLOCK_RE = re.compile(r"\n*\[SPEAKING_PACE\].*?\[/SPEAKING_PACE\]\s*", re.DOTALL)
_CARD_PRACTICE_RE = re.compile(r"\n*\[CARD_PRACTICE\].*?\[/CARD_PRACTICE\]\s*", re.DOTALL)
_CAMERA_MODE_RE = re.compile(r"\n*\[CAMERA_SNAPSHOT_MODE\].*?\[/CAMERA_SNAPSHOT_MODE\]\s*", re.DOTALL)
_AMIXER_VAL_RE = re.compile(r":\s*values=(\d+)")
DEFAULT_VOLUME_SCALE = 0.3
MIN_O5_OUTPUT_VOLUME = 10
MAX_O5_OUTPUT_VOLUME = 36
DEFAULT_MIC_DUCK_WHILE_PLAYING = 0.35
DEFAULT_GATE_TAIL_MS = 350
DEFAULT_ALSA_MAX_ANA_GAIN = 49
DEFAULT_ALSA_MAX_GAIN = 40
DEFAULT_ALSA_BASE_RX_DIG_GAIN = 15
MAX_ALSA_DIG_GAIN_CEILING = 60
_HWREF_DB_RE = re.compile(r"mic=(-?\d+(?:\.\d+)?)\s+out=(-?\d+(?:\.\d+)?)\s+dbfs", re.IGNORECASE)
_REF_ACTIVE_RE = re.compile(r"ref_active=(\d+)%", re.IGNORECASE)
_DOWN_KB_RE = re.compile(r"下行\s*(\d+(?:\.\d+)?)\s*kb/s", re.IGNORECASE)
_SPOKEN_TURN_RE = re.compile(r"\[口播回合\]\s*(.+)")


def apply_speed_to_prompt(prompt: str, speed: str = "normal") -> str:
    """Replace or append the idempotent [SPEAKING_PACE] directive block."""
    key = str(speed or "normal").strip().lower()
    if key not in SPEED_DIRECTIVES:
        key = "normal"
    cleaned = _PACE_BLOCK_RE.sub("", str(prompt or "")).strip()
    block = f"[SPEAKING_PACE]\n{SPEED_DIRECTIVES[key]}\n[/SPEAKING_PACE]"
    return f"{cleaned}\n\n{block}" if cleaned else block


def compute_aec_profile(ui_volume: int) -> dict[str, Any]:
    """Scale software AEC gating/ducking and live mic trim with UI volume (0-100)."""
    v = max(0, min(100, int(ui_volume)))
    if v == 0:
        return {
            "mic_duck_while_playing": DEFAULT_MIC_DUCK_WHILE_PLAYING,
            "gate_tail_ms": DEFAULT_GATE_TAIL_MS,
            "rx_dig_trim_steps": 0,
        }
    if v <= 40:
        mic_duck = 0.45
        gate_tail_ms = 300
    elif v <= 70:
        t = (v - 40) / 30.0
        mic_duck = round(0.45 - t * 0.15, 2)
        gate_tail_ms = int(round(300 + t * 100))
    else:
        t = (v - 70) / 30.0
        mic_duck = round(0.30 - t * 0.15, 2)
        gate_tail_ms = int(round(400 + t * 150))
    rx_dig_trim_steps = 0 if v <= 60 else int(round(((v - 60) / 40.0) * 10))
    return {
        "mic_duck_while_playing": mic_duck,
        "gate_tail_ms": gate_tail_ms,
        "rx_dig_trim_steps": rx_dig_trim_steps,
    }


def map_ui_volume_to_alsa(
    ui_volume: int,
    max_dig_gain: int = DEFAULT_ALSA_MAX_GAIN,
    max_ana_gain: int = DEFAULT_ALSA_MAX_ANA_GAIN,
    base_rx_dig_gain: int = DEFAULT_ALSA_BASE_RX_DIG_GAIN,
) -> dict[str, Any]:
    """Map UI volume (0-100) into MaixCAM2 ALSA DAC mute + analog/digital gains.

    Analog gain spans -18 dB .. 0 dB (0..49, 0.37 dB/step).
    Digital gain spans 0 dB .. +20.0 dB (0..max_dig_gain, 0.50 dB/step).
    RX digital gain trims down slightly at high volumes to assist AEC.
    """
    v = max(0, min(100, int(ui_volume)))
    base_rx = max(0, min(120, int(base_rx_dig_gain)))
    if v == 0:
        return {"mute": True, "ana_gain": 0, "dig_gain": 0, "rx_dig_gain": base_rx}
    max_dig = max(0, int(max_dig_gain))
    max_ana = max(0, int(max_ana_gain))
    frac = (v - 1) / 99.0
    target_db = -18.0 + frac * (18.0 + max_dig * 0.5)
    if target_db <= 0.0:
        ana_gain = max(0, min(max_ana, int(round((target_db + 18.0) / 0.37))))
        dig_gain = 0
    else:
        ana_gain = max_ana
        dig_gain = max(0, min(max_dig, int(round(target_db / 0.5))))
    aec = compute_aec_profile(v)
    rx_dig_gain = max(0, base_rx - int(aec["rx_dig_trim_steps"]))
    return {"mute": False, "ana_gain": ana_gain, "dig_gain": dig_gain, "rx_dig_gain": rx_dig_gain}


def apply_card_practice_to_prompt(prompt: str, practice_card: dict[str, Any] | None = None) -> str:
    """Replace, append, or strip the idempotent [CARD_PRACTICE] context block."""
    cleaned = _CARD_PRACTICE_RE.sub("", str(prompt or "")).strip()
    if not practice_card or not str(practice_card.get("term") or practice_card.get("native") or "").strip():
        return cleaned
    term = str(practice_card.get("term") or practice_card.get("native") or "").strip()
    meaning_zh = str(practice_card.get("meaning_zh") or practice_card.get("tip") or "").strip()
    context = str(practice_card.get("context") or practice_card.get("chinglish") or "").strip()
    excerpt = practice_card.get("excerpt") or []
    lines = [
        "[CARD_PRACTICE]",
        f'The user tapped a flashcard to practice this expression with you RIGHT NOW: "{term}".',
    ]
    if meaning_zh:
        lines.append(f"Chinese meaning (for your reference only, keep speaking English): {meaning_zh}")
    if context:
        lines.append(f'Original sentence/situation from your earlier chat: "{context}"')
    if isinstance(excerpt, list) and excerpt:
        snippets = " | ".join(str(x).strip() for x in excerpt[:2] if str(x).strip())
        if snippets:
            lines.append(f"Recent chat excerpt: {snippets}")
    lines.append(
        "Opening rule: start immediately by warmly revisiting that previous chat moment and "
        "inviting the user to use the target phrase in a natural 1–2 sentence English turn. "
        "Do NOT switch to a random topic until the user has practiced this phrase at least twice."
    )
    lines.append("[/CARD_PRACTICE]")
    block = "\n".join(lines)
    return f"{cleaned}\n\n{block}" if cleaned else block


def apply_camera_mode_to_prompt(prompt: str, camera_enabled: bool = False) -> str:
    """Replace, append, or strip the idempotent [CAMERA_SNAPSHOT_MODE] directive block."""
    cleaned = _CAMERA_MODE_RE.sub("", str(prompt or "")).strip()
    if not camera_enabled:
        return cleaned
    block = (
        "[CAMERA_SNAPSHOT_MODE]\n"
        "Show & Tell camera preview is LIVE on the user's screen, but continuous video is NOT streamed to save bandwidth.\n"
        "Opening rule: DO NOT call `get_today_mission` and DO NOT start with a random text topic! "
        "Greet warmly in 1 short sentence and invite the user to hold up something nearby to the camera (or tap the preview screen).\n"
        "When the user holds something up, asks 'what is this?' / 'look at this', or taps the camera preview, "
        "call `look_at_camera(focus)` ONCE to grab a single compressed snapshot, then react vividly in 1-2 short English sentences "
        "and ask one fun follow-up question.\n"
        "Do NOT call `look_at_camera` when nothing new is shown. If `look_at_camera` returns an error, playfully ask them to hold steady "
        "or tap the preview screen again instead of jumping to an unrelated canned topic.\n"
        "[/CAMERA_SNAPSHOT_MODE]"
    )
    return f"{cleaned}\n\n{block}" if cleaned else block


def _find_camera_feeder_script() -> Path | None:
    env_path = os.environ.get("MOKU_CAMERA_FEEDER_PATH", "").strip()
    candidates = []
    if env_path:
        candidates.append(Path(env_path))
    here = Path(__file__).resolve().parent
    candidates.append(here / "harness" / "moku_camera_feeder.py")
    candidates.append(here.parent / "harness" / "moku_camera_feeder.py")
    for cand in candidates:
        if cand.is_file():
            return cand
    return None


def _cleanup_camera_files() -> None:
    for p in (
        CAM_PREVIEW_PATH,
        CAM_PREVIEW_PATH.with_name(CAM_PREVIEW_PATH.name + ".tmp"),
        CAM_LATEST_JPG_PATH,
        CAM_LATEST_JPG_PATH.with_name(CAM_LATEST_JPG_PATH.name + ".tmp"),
        CAM_PINNED_JPG_PATH,
        CAM_PINNED_JPG_PATH.with_name(CAM_PINNED_JPG_PATH.name + ".tmp"),
    ):
        try:
            p.unlink(missing_ok=True)
        except OSError:
            pass


def write_system_volume(volume: int, configs_path: Path = Path("/boot/configs")) -> bool:
    """Update maix_audio_output_volume and maix_volume_speaker_volume in /boot/configs."""
    vol = max(0, min(100, int(volume)))
    try:
        if not configs_path.is_file():
            return False
        raw = configs_path.read_text(encoding="utf-8", errors="ignore")
        lines = raw.splitlines()
        found_out = False
        found_spk = False
        new_lines: list[str] = []
        for line in lines:
            stripped = line.strip()
            if stripped.startswith("maix_audio_output_volume="):
                new_lines.append(f"maix_audio_output_volume={vol}")
                found_out = True
            elif stripped.startswith("maix_volume_speaker_volume="):
                new_lines.append(f"maix_volume_speaker_volume={vol}")
                found_spk = True
            else:
                new_lines.append(line)
        if not found_out:
            new_lines.append(f"maix_audio_output_volume={vol}")
        if not found_spk:
            new_lines.append(f"maix_volume_speaker_volume={vol}")
        content = "\n".join(new_lines) + "\n"
        tmp = configs_path.with_name(f".{configs_path.name}.moku.tmp")
        tmp.write_text(content, encoding="utf-8")
        os.replace(tmp, configs_path)
        return True
    except OSError:
        return False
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


def read_system_volume_scale(
    configs_path: Path = Path("/boot/configs"),
    fallback: float = DEFAULT_VOLUME_SCALE,
) -> float:
    """Read MaixCAM2 audio output volume scale (0 < s <= 1) from /boot/configs."""
    try:
        if not configs_path.is_file():
            return fallback
        for line in configs_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            s = line.strip()
            if not s or s.startswith("#") or "=" not in s:
                continue
            k, v = s.split("=", 1)
            if k.strip() == "maix_audio_output_volume_scale" and v.strip():
                val = float(v.strip())
                if 0.0 < val <= 1.0:
                    return val
    except Exception:
        pass
    return fallback


def map_ui_volume_to_o5(
    ui_volume: int,
    scale: float = DEFAULT_VOLUME_SCALE,
    max_output: int = MAX_O5_OUTPUT_VOLUME,
    min_output: int = MIN_O5_OUTPUT_VOLUME,
) -> int:
    """Map UI/system volume (0-100) into O5 Harness AEC-safe outputVolume range."""
    v = max(0, min(100, int(ui_volume)))
    if v == 0:
        return 0
    try:
        s_val = float(scale)
    except (TypeError, ValueError):
        s_val = DEFAULT_VOLUME_SCALE
    s = s_val if (0.0 < s_val <= 1.0) else DEFAULT_VOLUME_SCALE
    return max(int(min_output), min(int(max_output), int(round(v * s))))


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
        camera_preview_cmd_override: list[str] | None = None,
        almost_ready_s: float = 6.0,
        connect_timeout_s: float = 35.0,
        follow_system_volume: bool = True,
        system_configs_path: Path | None = None,
        enable_alsa_live: bool | None = None,
        vision_service: Any | None = None,
    ) -> None:
        self.state = state
        self.default_config = Path(default_config or "/root/.config/moku_english/o5_moku_config.json")
        self.default_log = Path(default_log or "/root/.config/moku_english/o5_harness.log")
        self.harness_dir = harness_dir
        self._command_override = command_override
        self._camera_preview_cmd_override = camera_preview_cmd_override
        self.almost_ready_s = float(almost_ready_s)
        self.connect_timeout_s = max(0.5, float(connect_timeout_s))
        self.follow_system_volume = bool(follow_system_volume)
        self.system_configs_path = Path(system_configs_path or "/boot/configs")
        self.enable_alsa_live = (sys.platform == "linux") if enable_alsa_live is None else bool(enable_alsa_live)
        self.vision_service = vision_service

        self._alsa_base_gain = DEFAULT_ALSA_MAX_GAIN
        self._alsa_orig_ana_gain = DEFAULT_ALSA_MAX_ANA_GAIN
        self._alsa_orig_dig_gain = DEFAULT_ALSA_MAX_GAIN
        self._alsa_orig_rx_dig_gain = DEFAULT_ALSA_BASE_RX_DIG_GAIN
        self._alsa_max_dig_gain = DEFAULT_ALSA_MAX_GAIN
        self._alsa_modified = False
        self._alsa_session_active = False
        self._session_start_volume = 76

        self._lock = threading.RLock()
        self._proc: subprocess.Popen | None = None
        self._cam_proc: subprocess.Popen | None = None
        self._cam_log_fh = None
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
            cam_running = self._cam_proc is not None and self._cam_proc.poll() is None
            cam_pid = self._cam_proc.pid if cam_running and self._cam_proc is not None else None
            sys_vol = read_system_volume(self.system_configs_path, fallback=65)
            vol_scale = read_system_volume_scale(self.system_configs_path)
            return {
                "running": running,
                "pid": pid,
                "mode": self._active_mode if running else "",
                "cam_preview_running": cam_running,
                "cam_preview_pid": cam_pid,
                "log_file": str(self._active_log),
                "system_volume": sys_vol,
                "o5_output_volume": map_ui_volume_to_o5(sys_vol, scale=vol_scale),
                "aec_profile": compute_aec_profile(sys_vol),
            }

    def _close_cam_log(self) -> None:
        fh = self._cam_log_fh
        self._cam_log_fh = None
        if fh is not None:
            try:
                fh.close()
            except Exception:
                pass

    def _start_camera_preview(self, log_dir: Path) -> bool:
        self._stop_camera_preview()
        snap_args = [
            "--preview-only",
            "--snap-width",
            str(SNAP_WIDTH),
            "--snap-height",
            str(SNAP_HEIGHT),
            "--snap-quality",
            str(SNAP_QUALITY),
        ]
        if self._camera_preview_cmd_override is not None:
            cmd = [*self._camera_preview_cmd_override, *snap_args]
        elif self._command_override is not None:
            return False
        else:
            feeder = _find_camera_feeder_script()
            if feeder is None:
                return False
            cmd = [sys.executable, str(feeder), "512", "384", "--fps", "15", *snap_args]

        cam_log_fh = None
        try:
            log_dir.mkdir(parents=True, exist_ok=True)
            cam_log = log_dir / "cam_preview.log"
            cam_log.write_text("", encoding="utf-8")
            cam_log_fh = cam_log.open("wb")
            env = os.environ.copy()
            env["PYTHONUNBUFFERED"] = "1"
            proc = subprocess.Popen(
                cmd,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=cam_log_fh,
                stderr=cam_log_fh,
                start_new_session=True,
            )
            with self._lock:
                self._cam_proc = proc
                self._cam_log_fh = cam_log_fh
            return True
        except OSError:
            if cam_log_fh is not None:
                try:
                    cam_log_fh.close()
                except Exception:
                    pass
            return False

    def _stop_camera_preview(self) -> None:
        with self._lock:
            cam_proc = self._cam_proc
            self._cam_proc = None
        if cam_proc is not None and cam_proc.poll() is None:
            try:
                os.killpg(os.getpgid(cam_proc.pid), signal.SIGTERM)
            except Exception:
                try:
                    cam_proc.terminate()
                except Exception:
                    pass
            try:
                cam_proc.wait(timeout=3.0)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(os.getpgid(cam_proc.pid), signal.SIGKILL)
                except Exception:
                    try:
                        cam_proc.kill()
                    except Exception:
                        pass
                try:
                    cam_proc.wait(timeout=1.5)
                except Exception:
                    pass
        self._close_cam_log()
        _cleanup_camera_files()
        if sys.platform == "linux":
            try:
                subprocess.run(
                    ["pkill", "-TERM", "-f", "[m]oku_camera_feeder.py"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=1,
                )
            except Exception:
                pass

    def _sync_config_volume(
        self,
        cfg_path: Path,
        explicit_volume: int | None = None,
        speed: str | None = None,
        practice_card: dict[str, Any] | None = None,
        update_practice_card: bool = False,
        camera_enabled: bool = False,
        update_camera_mode: bool = False,
        o5_output_override: int | None = None,
    ) -> int | None:
        if not cfg_path.is_file():
            return None
        try:
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return None
            changed = False
            # Always keep o5-harness-rs in audio-only mode (no continuous video stream to AI)
            fg_sec = data.setdefault("foreground", {})
            if fg_sec.get("mode") != "audio":
                fg_sec["mode"] = "audio"
                changed = True
            video_sec = data.setdefault("video", {})
            if video_sec.get("enabled") is not False:
                video_sec["enabled"] = False
                changed = True

            o5_vol: int | None = None
            if o5_output_override is not None or explicit_volume is not None or self.follow_system_volume:
                if explicit_volume is not None:
                    ui_vol = max(0, min(100, int(explicit_volume)))
                elif self.follow_system_volume:
                    ui_vol = read_system_volume(
                        self.system_configs_path,
                        fallback=int(self.state.snapshot().get("volume", 65)),
                    )
                else:
                    ui_vol = max(0, min(100, int(self.state.snapshot().get("volume", 76))))
                if o5_output_override is not None:
                    o5_vol = max(0, min(100, int(o5_output_override)))
                else:
                    vol_scale = read_system_volume_scale(self.system_configs_path)
                    o5_vol = map_ui_volume_to_o5(ui_vol, scale=vol_scale)
                aec = compute_aec_profile(ui_vol)
                audio_sec = data.setdefault("audio", {})
                if audio_sec.get("outputVolume") != o5_vol:
                    audio_sec["outputVolume"] = o5_vol
                    changed = True
                for k, v in (
                    ("echoCancel", True),
                    ("micGateWhilePlaying", True),
                    ("gateTailMs", aec["gate_tail_ms"]),
                    ("residualEchoGuard", True),
                    ("micDuckWhilePlaying", aec["mic_duck_while_playing"]),
                    ("echoTrace", True),
                ):
                    if audio_sec.get(k) != v:
                        audio_sec[k] = v
                        changed = True
                log_sec = data.setdefault("log", {})
                if log_sec.get("level") != "debug":
                    log_sec["level"] = "debug"
                    changed = True
            if speed is not None or update_practice_card or update_camera_mode:
                updated_prompt = str(fg_sec.get("taskPrompt", ""))
                if speed is not None:
                    updated_prompt = apply_speed_to_prompt(updated_prompt, speed)
                if update_practice_card:
                    updated_prompt = apply_card_practice_to_prompt(updated_prompt, practice_card)
                if update_camera_mode:
                    updated_prompt = apply_camera_mode_to_prompt(updated_prompt, camera_enabled=camera_enabled)
                if fg_sec.get("taskPrompt") != updated_prompt:
                    fg_sec["taskPrompt"] = updated_prompt
                    changed = True
            if changed:
                tmp = cfg_path.with_name(cfg_path.name + ".tmp")
                tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
                os.chmod(tmp, 0o600)
                os.replace(tmp, cfg_path)
            return o5_vol
        except Exception:
            return None

    def _run_amixer(self, args: list[str], capture: bool = False) -> str:
        cmd = ["amixer", *args]
        if capture:
            return subprocess.check_output(cmd, stderr=subprocess.DEVNULL, timeout=2).decode("utf-8", errors="ignore")
        subprocess.run(cmd, stderr=subprocess.DEVNULL, timeout=2)
        return ""

    def _capture_alsa_baseline(self) -> None:
        self._alsa_modified = False
        self._session_start_volume = int(self.state.snapshot().get("volume", 76))
        self._alsa_orig_ana_gain = DEFAULT_ALSA_MAX_ANA_GAIN
        self._alsa_orig_dig_gain = DEFAULT_ALSA_MAX_GAIN
        self._alsa_orig_rx_dig_gain = DEFAULT_ALSA_BASE_RX_DIG_GAIN
        self._alsa_max_dig_gain = DEFAULT_ALSA_MAX_GAIN
        if not self.enable_alsa_live:
            return
        try:
            out_dig = self._run_amixer(["cget", "name=TX LEFT DIG GAIN"], capture=True)
            match_dig = _AMIXER_VAL_RE.search(out_dig)
            if match_dig:
                measured_dig = max(0, min(120, int(match_dig.group(1))))
                self._alsa_orig_dig_gain = measured_dig
                self._alsa_max_dig_gain = max(
                    DEFAULT_ALSA_MAX_GAIN,
                    min(MAX_ALSA_DIG_GAIN_CEILING, measured_dig),
                )
                self._alsa_base_gain = self._alsa_max_dig_gain
        except Exception:
            pass
        try:
            out_ana = self._run_amixer(["cget", "name=TX LEFT ANA GAIN"], capture=True)
            match_ana = _AMIXER_VAL_RE.search(out_ana)
            if match_ana:
                self._alsa_orig_ana_gain = max(0, min(DEFAULT_ALSA_MAX_ANA_GAIN, int(match_ana.group(1))))
        except Exception:
            pass
        try:
            out_rx = self._run_amixer(["cget", "name=RX LEFT DIG GAIN"], capture=True)
            match_rx = _AMIXER_VAL_RE.search(out_rx)
            if match_rx:
                self._alsa_orig_rx_dig_gain = max(0, min(120, int(match_rx.group(1))))
        except Exception:
            pass

    def _apply_alsa_volume(self, volume: int) -> None:
        if not self.enable_alsa_live:
            return
        cfg = map_ui_volume_to_alsa(
            volume,
            max_dig_gain=self._alsa_max_dig_gain,
            base_rx_dig_gain=self._alsa_orig_rx_dig_gain,
        )
        try:
            if cfg["mute"]:
                self._run_amixer(["-q", "cset", "name=DAC MUTE", "on"])
                for ctrl in ("TX LEFT ANA GAIN", "TX RIGHT ANA GAIN"):
                    self._run_amixer(["-q", "cset", f"name={ctrl}", "0"])
                for ctrl in ("TX LEFT DIG GAIN", "TX RIGHT DIG GAIN"):
                    self._run_amixer(["-q", "cset", f"name={ctrl}", "0"])
                for ctrl in ("RX LEFT DIG GAIN", "RX RIGHT DIG GAIN"):
                    self._run_amixer(["-q", "cset", f"name={ctrl}", str(cfg["rx_dig_gain"])])
            else:
                for ctrl in ("TX LEFT ANA GAIN", "TX RIGHT ANA GAIN"):
                    self._run_amixer(["-q", "cset", f"name={ctrl}", str(cfg["ana_gain"])])
                for ctrl in ("TX LEFT DIG GAIN", "TX RIGHT DIG GAIN"):
                    self._run_amixer(["-q", "cset", f"name={ctrl}", str(cfg["dig_gain"])])
                for ctrl in ("RX LEFT DIG GAIN", "RX RIGHT DIG GAIN"):
                    self._run_amixer(["-q", "cset", f"name={ctrl}", str(cfg["rx_dig_gain"])])
                self._run_amixer(["-q", "cset", "name=DAC MUTE", "off"])
            self._alsa_modified = True
        except Exception:
            pass

    def _restore_alsa_baseline(self) -> None:
        if not self.enable_alsa_live or not self._alsa_modified:
            return
        self._alsa_modified = False
        try:
            self._run_amixer(["-q", "cset", "name=DAC MUTE", "off"])
            for ctrl in ("TX LEFT ANA GAIN", "TX RIGHT ANA GAIN"):
                self._run_amixer(["-q", "cset", f"name={ctrl}", str(self._alsa_orig_ana_gain)])
            restore_dig = min(MAX_ALSA_DIG_GAIN_CEILING, self._alsa_orig_dig_gain)
            for ctrl in ("TX LEFT DIG GAIN", "TX RIGHT DIG GAIN"):
                self._run_amixer(["-q", "cset", f"name={ctrl}", str(restore_dig)])
            for ctrl in ("RX LEFT DIG GAIN", "RX RIGHT DIG GAIN"):
                self._run_amixer(["-q", "cset", f"name={ctrl}", str(self._alsa_orig_rx_dig_gain)])
        except Exception:
            pass

    def apply_live_volume(self, volume: int) -> None:
        vol = max(0, min(100, int(volume)))
        write_system_volume(vol, self.system_configs_path)
        carrier_override = MAX_O5_OUTPUT_VOLUME if (self.enable_alsa_live and self._alsa_session_active) else None
        self._sync_config_volume(
            self.default_config,
            explicit_volume=vol,
            o5_output_override=carrier_override,
        )
        if self.is_running() and self.enable_alsa_live and self._alsa_session_active:
            self._apply_alsa_volume(vol)

    def apply_speed(self, speed: str) -> None:
        if not self.default_config.is_file():
            return
        try:
            data = json.loads(self.default_config.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return
            fg_sec = data.setdefault("foreground", {})
            updated = apply_speed_to_prompt(fg_sec.get("taskPrompt", ""), speed)
            if fg_sec.get("taskPrompt") != updated:
                fg_sec["taskPrompt"] = updated
                tmp = self.default_config.with_name(self.default_config.name + ".tmp")
                tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
                os.chmod(tmp, 0o600)
                os.replace(tmp, self.default_config)
        except Exception:
            pass

    def restart_current_session(self) -> dict[str, Any]:
        with self._lock:
            mode = self._active_mode or self.state.snapshot().get("session_mode") or "audio"
        self.stop()
        return self.start(mode=mode)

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

    def _estimate_voice_level(self, text: str) -> float:
        level = 0.12
        m_db = list(_HWREF_DB_RE.finditer(text))
        if m_db:
            mic_db = float(m_db[-1].group(1))
            out_db = float(m_db[-1].group(2))
            loudest = max(mic_db, out_db)
            level = max(level, min(1.0, (loudest + 60.0) / 42.0))
        m_ref = list(_REF_ACTIVE_RE.finditer(text))
        if m_ref:
            ref_pct = float(m_ref[-1].group(1))
            if ref_pct > 5.0:
                level = max(level, min(1.0, 0.35 + ref_pct / 130.0))
        m_dn = list(_DOWN_KB_RE.finditer(text))
        if m_dn:
            down_kb = float(m_dn[-1].group(1))
            if down_kb >= 4.0:
                level = max(level, min(1.0, 0.40 + down_kb / 60.0))
        return max(0.0, min(1.0, level))

    def _is_moku_output_active(self, text: str) -> bool:
        m_db = list(_HWREF_DB_RE.finditer(text))
        if m_db and float(m_db[-1].group(2)) > -36.0:
            return True
        m_ref = list(_REF_ACTIVE_RE.finditer(text))
        if m_ref and float(m_ref[-1].group(1)) > 15.0:
            return True
        m_dn = list(_DOWN_KB_RE.finditer(text))
        if m_dn and float(m_dn[-1].group(1)) >= 4.0:
            return True
        return False

    def _read_new_lines(self, path: Path, pos_attr: str) -> list[str]:
        try:
            if not path.is_file():
                return []
            size = path.stat().st_size
            pos = int(getattr(self, pos_attr, 0))
            if size < pos:
                pos = 0
            if size == pos:
                return []
            with path.open("rb") as fh:
                fh.seek(pos)
                chunk = fh.read(65536)
                setattr(self, pos_attr, pos + len(chunk))
            return chunk.decode("utf-8", errors="ignore").splitlines()
        except OSError:
            return []

    def _watch_loop(
        self,
        proc: subprocess.Popen,
        log_path: Path,
        stderr_path: Path,
        started_at: float,
    ) -> None:
        switched_happy = False
        marked_active = False
        self._log_read_pos = 0
        self._last_spoken_ts = 0.0
        self._prev_turn_ts = started_at
        self._turn_interrupted = True
        while not self._stop_event.is_set():
            if proc.poll() is not None:
                if not self._stop_event.is_set():
                    rc = proc.returncode
                    self._stop_camera_preview()
                    self._close_stderr()
                    self.state.flush_session_log(self._active_mode or "audio")
                    self.state.set_speaking(False)
                    self.state.set_voice_level(0.0)
                    self.state.exit_session(error=f"O5 exited ({rc})" if rc else None)
                return

            new_lines = self._read_new_lines(log_path, "_log_read_pos")
            now_mono = time.monotonic()
            for ln in new_lines:
                if "[打断]" in ln:
                    self._turn_interrupted = True
                    self.state.set_speaking(False)
                m_say = _SPOKEN_TURN_RE.search(ln)
                if m_say:
                    spoken = m_say.group(1).strip()
                    if spoken:
                        append = (not self._turn_interrupted) and (now_mono - self._last_spoken_ts <= 1.5)
                        gap_s = max(0.0, now_mono - self._prev_turn_ts)
                        speak_dur = max(1.8, min(4.8, len(spoken) * 0.065))
                        self.state.set_speaking(True, duration_s=speak_dur)
                        self.state.set_spoken_text(spoken, append=append)
                        self.state.record_chat_turn(
                            "moku",
                            spoken,
                            gap_s=gap_s,
                            interrupted=bool(self._turn_interrupted and self._last_spoken_ts > 0.0),
                        )
                        self._prev_turn_ts = now_mono
                        self._last_spoken_ts = now_mono
                        self._turn_interrupted = False
                if "播放通道就绪" in ln:
                    self.state.set_voice_level(0.65)
                    if self._alsa_session_active:
                        self._apply_alsa_volume(int(self.state.snapshot().get("volume", 76)))

            text = self._read_combined_tail(log_path, stderr_path, max_bytes=16384)
            if not marked_active:
                if any(marker in text for marker in READY_MARKERS):
                    self.state.mark_session_active()
                    marked_active = True
                    if self._alsa_session_active:
                        self._apply_alsa_volume(int(self.state.snapshot().get("volume", 76)))
                elif (now_mono - started_at) >= self.connect_timeout_s:
                    # Guard against hung TLS / network stall during connecting phase
                    try:
                        os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
                    except Exception:
                        try:
                            proc.terminate()
                        except Exception:
                            pass
                    try:
                        proc.wait(timeout=3.0)
                    except subprocess.TimeoutExpired:
                        try:
                            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                        except Exception:
                            try:
                                proc.kill()
                            except Exception:
                                pass
                    self._stop_camera_preview()
                    self._close_stderr()
                    if self.vision_service is not None and hasattr(self.vision_service, "cleanup_files"):
                        self.vision_service.cleanup_files()
                    self._restore_alsa_baseline()
                    self._alsa_session_active = False
                    self.state.flush_session_log(self._active_mode or "audio")
                    self.state.set_speaking(False)
                    self.state.set_voice_level(0.0)
                    self.state.exit_session(error="连接超时，请检查网络或重试")
                    return
                elif not switched_happy and (now_mono - started_at) >= self.almost_ready_s:
                    snap = self.state.snapshot()
                    if snap["mode"] == "session" and snap["session_phase"] == "connecting":
                        self.state.set_mood("happy", "Almost ready...")
                    switched_happy = True
            else:
                self.state.set_voice_level(self._estimate_voice_level(text))
                if self._is_moku_output_active(text):
                    self.state.set_speaking(True, duration_s=1.0)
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
        practice_card: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        clean_mode = str(mode or "audio").strip().lower()
        if clean_mode not in ("audio", "omni"):
            return {"ok": False, "error": f"Unsupported mode: {mode!r}"}

        self.stop()

        cfg = Path(config_path) if config_path else self.default_config
        log = Path(log_path) if log_path else self.default_log
        stderr_log = log.with_name("o5_stderr.log")
        _cleanup_camera_files()

        camera_enabled = clean_mode == "omni"
        self._alsa_session_active = config_path is None and self.enable_alsa_live
        enriched_card = self.state.set_practice_card(practice_card)
        if config_path is None and cfg.is_file():
            cur_speed = str(self.state.snapshot().get("speed") or "normal")
            if self.follow_system_volume:
                live_vol = read_system_volume(self.system_configs_path, fallback=int(self.state.snapshot().get("volume", 65)))
                self.state.set_volume(live_vol)
                if self._alsa_session_active:
                    self._sync_config_volume(
                        cfg,
                        explicit_volume=live_vol,
                        speed=cur_speed,
                        practice_card=enriched_card,
                        update_practice_card=True,
                        camera_enabled=camera_enabled,
                        update_camera_mode=True,
                        o5_output_override=MAX_O5_OUTPUT_VOLUME,
                    )
                    self._capture_alsa_baseline()
                    self._apply_alsa_volume(live_vol)
                else:
                    self._sync_config_volume(
                        cfg,
                        explicit_volume=live_vol,
                        speed=cur_speed,
                        practice_card=enriched_card,
                        update_practice_card=True,
                        camera_enabled=camera_enabled,
                        update_camera_mode=True,
                    )
            else:
                live_vol = int(self.state.snapshot().get("volume", 76))
                if self._alsa_session_active:
                    self._sync_config_volume(
                        cfg,
                        explicit_volume=live_vol,
                        speed=cur_speed,
                        practice_card=enriched_card,
                        update_practice_card=True,
                        camera_enabled=camera_enabled,
                        update_camera_mode=True,
                        o5_output_override=MAX_O5_OUTPUT_VOLUME,
                    )
                    self._capture_alsa_baseline()
                    self._apply_alsa_volume(live_vol)
                else:
                    self._sync_config_volume(
                        cfg,
                        explicit_volume=live_vol,
                        speed=cur_speed,
                        practice_card=enriched_card,
                        update_practice_card=True,
                        camera_enabled=camera_enabled,
                        update_camera_mode=True,
                    )

        # Always run o5-harness-rs in audio mode so no continuous video stream is pushed to AI.
        if self._command_override is not None:
            cmd = [*self._command_override, "--headless", "--mode", "audio", "--config", str(cfg), "--log-file", str(log)]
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
            cmd = [str(bin_path), "--headless", "--mode", "audio", "--config", str(cfg), "--log-file", str(log)]
            cwd = str(hdir)

        try:
            log.parent.mkdir(parents=True, exist_ok=True)
            log.write_text("", encoding="utf-8")
            stderr_log.write_text("", encoding="utf-8")
            stderr_fh = stderr_log.open("wb")
        except OSError as exc:
            return {"ok": False, "error": f"Cannot prepare log dir: {exc}"}

        cam_preview_started = False
        if camera_enabled:
            cam_preview_started = self._start_camera_preview(log.parent)
            if self.vision_service is not None and hasattr(self.vision_service, "prewarm"):
                self.vision_service.prewarm()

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
            self._stop_camera_preview()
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
            self.state.begin_session_log(clean_mode)
            self._watch_thread = threading.Thread(
                target=self._watch_loop,
                args=(proc, log, stderr_log, started_at),
                name="o5-watcher",
                daemon=True,
            )
            self._watch_thread.start()

        return {
            "ok": True,
            "pid": proc.pid,
            "mode": clean_mode,
            "o5_mode": "audio",
            "cam_preview_running": cam_preview_started,
            "log_file": str(log),
            "stderr_log": str(stderr_log),
        }

    def stop(self) -> dict[str, Any]:
        with self._lock:
            proc = self._proc
            watcher = self._watch_thread
            stop_ev = self._stop_event
            prev_mode = self._active_mode or "audio"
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
        self._stop_camera_preview()
        if self.vision_service is not None and hasattr(self.vision_service, "cleanup_files"):
            self.vision_service.cleanup_files()
        self._restore_alsa_baseline()
        self._alsa_session_active = False
        self.state.set_speaking(False)
        self.state.set_voice_level(0.0)
        auto_finished = False
        if was_running or self.state.snapshot().get("mode") == "session":
            if hasattr(self.state, "auto_finish_session_if_needed"):
                auto_finished = bool(self.state.auto_finish_session_if_needed(prev_mode))
            self.state.flush_session_log(prev_mode)
            self.state.exit_session()
        return {"ok": True, "stopped": was_running, "auto_finished": auto_finished}
