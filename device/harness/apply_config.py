#!/usr/bin/env python3
"""Safely build an O5 Harness config for Moku English from config.example.json."""
from __future__ import annotations

import argparse
import copy
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_BASE = Path("/maixapp/modelbest/current/apps/map_omni_cam2/config.example.json")
DEFAULT_INHERIT = Path("/root/o5_config.json")
DEFAULT_OUT = Path("/root/.config/moku_english/o5_moku_config.json")
DEFAULT_LOG = "/root/.config/moku_english/o5_harness.log"
DEFAULT_PROMPT = SCRIPT_DIR / "task_prompt.txt"
DEFAULT_TOOLS = SCRIPT_DIR / "tools.template.json"
DEFAULT_SYSTEM_CONFIGS = Path("/boot/configs")
DEFAULT_VOLUME_SCALE = 0.3
MIN_O5_OUTPUT_VOLUME = 10
MAX_O5_OUTPUT_VOLUME = 36
DEFAULT_MIC_DUCK_WHILE_PLAYING = 0.35
DEFAULT_GATE_TAIL_MS = 350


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

SPEED_DIRECTIVES = {
    "slow": "Speaking pace: SLOW (0.8x). Speak slowly, clearly, and distinctly with brief pauses between phrases, using simple everyday words.",
    "normal": "Speaking pace: NORMAL (1.0x). Speak at a natural, relaxed everyday conversational pace.",
    "fast": "Speaking pace: FAST (1.2x). Speak briskly and naturally like a native friend in casual conversation.",
}
_PACE_BLOCK_RE = re.compile(r"\n*\[SPEAKING_PACE\].*?\[/SPEAKING_PACE\]\s*", re.DOTALL)


def apply_speed_to_prompt(prompt: str, speed: str = "normal") -> str:
    """Replace or append the idempotent [SPEAKING_PACE] directive block."""
    key = str(speed or "normal").strip().lower()
    if key not in SPEED_DIRECTIVES:
        key = "normal"
    cleaned = _PACE_BLOCK_RE.sub("", str(prompt or "")).strip()
    block = f"[SPEAKING_PACE]\n{SPEED_DIRECTIVES[key]}\n[/SPEAKING_PACE]"
    return f"{cleaned}\n\n{block}" if cleaned else block


def read_system_volume(configs_path: Path = DEFAULT_SYSTEM_CONFIGS, fallback: int = 65) -> int:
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
    configs_path: Path = DEFAULT_SYSTEM_CONFIGS,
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


def _o5_running() -> bool:
    try:
        out = subprocess.check_output(["pgrep", "-f", "[o]5-harness-rs"], stderr=subprocess.DEVNULL)
        return bool(out.strip())
    except Exception:
        return False


def build_config(
    base_cfg: dict[str, Any],
    task_prompt: str,
    tools: list[dict[str, Any]],
    inherit_cfg: dict[str, Any] | None = None,
    volume: int = 14,
    mode: str = "audio",
    speed: str = "normal",
    bridge_url: str = "http://127.0.0.1:18790",
    log_file: str = DEFAULT_LOG,
    residual_echo_guard: bool = True,
    mic_duck_while_playing: float = DEFAULT_MIC_DUCK_WHILE_PLAYING,
    mic_gate_while_playing: bool = True,
    gate_tail_ms: int = DEFAULT_GATE_TAIL_MS,
    echo_trace: bool = True,
    log_level: str = "debug",
    camera_feeder_path: str = "",
) -> dict[str, Any]:
    cfg = copy.deepcopy(base_cfg)
    fg = cfg.setdefault("foreground", {})
    audio = cfg.setdefault("audio", {})
    video = cfg.setdefault("video", {})
    log_cfg = cfg.setdefault("log", {})
    tools_cfg = cfg.setdefault("tools", {})
    custom = tools_cfg.setdefault("custom", {})

    # Inherit only credentials / endpoint / voice / network / device metadata.
    if isinstance(inherit_cfg, dict):
        infg = inherit_cfg.get("foreground") or {}
        for key in ("apiKey", "endpoint", "voice"):
            val = infg.get(key)
            if isinstance(val, str) and val.strip():
                fg[key] = val.strip()
        for section in ("network", "device"):
            if isinstance(inherit_cfg.get(section), dict):
                cfg[section] = copy.deepcopy(inherit_cfg[section])

    fg["mode"] = mode if mode in ("audio", "omni", "video") else "audio"
    fg["autoStartSession"] = True
    fg["taskPrompt"] = apply_speed_to_prompt(task_prompt, speed)

    audio["outputVolume"] = max(0, min(100, int(volume)))
    audio["echoCancel"] = True
    audio["micGateWhilePlaying"] = bool(mic_gate_while_playing)
    audio["gateTailMs"] = max(0, int(gate_tail_ms))
    audio["residualEchoGuard"] = bool(residual_echo_guard)
    audio["micDuckWhilePlaying"] = max(0.0, min(1.0, float(mic_duck_while_playing)))
    audio["echoTrace"] = bool(echo_trace)
    video["enabled"] = fg["mode"] != "audio"
    video["width"] = 320
    video["height"] = 240
    video["jpegQuality"] = 38
    if camera_feeder_path:
        cfg.setdefault("device", {})["cameraFeederPath"] = str(camera_feeder_path)

    log_cfg["file"] = log_file
    log_cfg["level"] = str(log_level or "debug")

    base_bridge = bridge_url.rstrip("/")
    patched_tools: list[dict[str, Any]] = []
    for item in tools:
        t = copy.deepcopy(item)
        raw_url = str(t.get("url") or "")
        if "/tools/" in raw_url:
            suffix = raw_url.split("/tools/", 1)[1]
            t["url"] = f"{base_bridge}/tools/{suffix}"
        patched_tools.append(t)

    custom["http"] = patched_tools
    if not isinstance(custom.get("mcp"), list):
        custom["mcp"] = []
    return cfg


def _redact(obj: Any) -> Any:
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if any(s in k.lower() for s in ("apikey", "token", "secret", "password")):
                out[k] = "<REDACTED>" if v else ""
            else:
                out[k] = _redact(v)
        return out
    if isinstance(obj, list):
        return [_redact(x) for x in obj]
    return obj


def main() -> int:
    parser = argparse.ArgumentParser(description="Merge Moku English prompt & tools into an O5 Harness config.")
    parser.add_argument("--base", type=Path, default=DEFAULT_BASE)
    parser.add_argument("--inherit", type=Path, default=DEFAULT_INHERIT)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--prompt", type=Path, default=DEFAULT_PROMPT)
    parser.add_argument("--tools", type=Path, default=DEFAULT_TOOLS)
    parser.add_argument("--volume", default="auto", help="Speaker volume: 'auto' (follow /boot/configs) or 0-100")
    parser.add_argument("--speed", choices=("slow", "normal", "fast"), default="normal", help="Speaking pace tier")
    parser.add_argument("--mode", choices=("audio", "omni"), default="audio")
    parser.add_argument("--bridge-url", default="http://127.0.0.1:18790")
    parser.add_argument("--log-file", default=DEFAULT_LOG)
    parser.add_argument(
        "--camera-feeder",
        default=str(SCRIPT_DIR / "moku_camera_feeder.py"),
        help="Optional custom cameraFeederPath (empty string to disable)",
    )
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    out_resolved = args.out.resolve()
    if out_resolved == Path("/root/o5_config.json").resolve() and _o5_running():
        print("[ERROR] Refusing to overwrite /root/o5_config.json while o5-harness-rs is running.", file=sys.stderr)
        return 2

    if not args.base.is_file():
        print(f"[ERROR] Base config not found: {args.base}", file=sys.stderr)
        return 1

    base_cfg = json.loads(args.base.read_text(encoding="utf-8"))
    inherit_cfg = None
    if args.inherit and args.inherit.is_file():
        try:
            inherit_cfg = json.loads(args.inherit.read_text(encoding="utf-8"))
        except Exception as exc:
            print(f"[WARN] Could not parse inherit config {args.inherit}: {exc}", file=sys.stderr)

    vol_arg = str(args.volume or "auto").strip().lower()
    if vol_arg == "auto":
        sys_vol = read_system_volume()
        vol_scale = read_system_volume_scale()
        resolved_volume = map_ui_volume_to_o5(sys_vol, scale=vol_scale)
        aec_ui_vol = sys_vol
    else:
        try:
            resolved_volume = max(0, min(100, int(vol_arg)))
        except ValueError:
            print(f"[ERROR] Invalid --volume value: {args.volume!r} (use 'auto' or 0-100)", file=sys.stderr)
            return 1
        aec_ui_vol = 0 if resolved_volume == 0 else min(100, int(round(resolved_volume / DEFAULT_VOLUME_SCALE)))

    aec = compute_aec_profile(aec_ui_vol)
    feeder_arg = str(args.camera_feeder or "").strip()
    resolved_feeder = feeder_arg if (feeder_arg and Path(feeder_arg).is_file()) else ""

    prompt_text = args.prompt.read_text(encoding="utf-8")
    tools_list = json.loads(args.tools.read_text(encoding="utf-8"))
    merged = build_config(
        base_cfg=base_cfg,
        task_prompt=prompt_text,
        tools=tools_list,
        inherit_cfg=inherit_cfg,
        volume=resolved_volume,
        mode=args.mode,
        speed=args.speed,
        bridge_url=args.bridge_url,
        log_file=args.log_file,
        mic_duck_while_playing=aec["mic_duck_while_playing"],
        gate_tail_ms=aec["gate_tail_ms"],
        camera_feeder_path=resolved_feeder,
    )

    if args.dry_run:
        print(json.dumps(_redact(merged), ensure_ascii=False, indent=2))
        return 0

    args.out.parent.mkdir(parents=True, exist_ok=True)
    tmp = args.out.with_name(args.out.name + ".tmp")
    tmp.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, args.out)
    print(
        f"[OK] wrote {args.out} "
        f"(mode={merged['foreground']['mode']}, volume={merged['audio']['outputVolume']}, "
        f"tools={len(merged['tools']['custom']['http'])})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
