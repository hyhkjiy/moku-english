#!/usr/bin/env python3
"""Local HTTP status bridge (default 127.0.0.1:18790) for Moku English."""
from __future__ import annotations

import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from state import ALL_MOODS, MokuState, SPEED_LIVE_INSTRUCTIONS, VALID_MODES, VALID_MOODS

MAX_BODY_BYTES = 16 * 1024
MAX_TOOL_RESPONSE_BYTES = 1200


def read_mem_avail_mb() -> int | None:
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("MemAvailable:"):
                kb = int(line.split()[1])
                return kb // 1024
    except Exception:
        return None
    return None


def _encode_json(payload: dict[str, Any], max_bytes: int | None = None) -> bytes:
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    if max_bytes is None or len(raw) <= max_bytes:
        return raw
    trimmed = dict(payload)
    if "entries" in trimmed and isinstance(trimmed["entries"], list):
        while len(trimmed["entries"]) > 1:
            trimmed["entries"] = trimmed["entries"][:-1]
            raw = json.dumps(trimmed, ensure_ascii=False).encode("utf-8")
            if len(raw) <= max_bytes:
                return raw
    if "practice_card" in trimmed and isinstance(trimmed["practice_card"], dict):
        pc = dict(trimmed["practice_card"])
        pc.pop("excerpt", None)
        trimmed["practice_card"] = pc
        raw = json.dumps(trimmed, ensure_ascii=False).encode("utf-8")
        if len(raw) <= max_bytes:
            return raw
    if "review_cards" in trimmed and isinstance(trimmed["review_cards"], list):
        trimmed["review_cards"] = trimmed["review_cards"][:1]
        raw = json.dumps(trimmed, ensure_ascii=False).encode("utf-8")
        if len(raw) <= max_bytes:
            return raw
    for key in ("observation", "topic", "summary", "phrase", "error"):
        if key in trimmed and isinstance(trimmed[key], str):
            val = trimmed[key]
            if len(val) > 240:
                trimmed[key] = val[:237].rstrip() + "..."
                raw = json.dumps(trimmed, ensure_ascii=False).encode("utf-8")
                if len(raw) <= max_bytes:
                    return raw
            if len(val) > 48:
                trimmed[key] = val[:45] + "..."
                raw = json.dumps(trimmed, ensure_ascii=False).encode("utf-8")
                if len(raw) <= max_bytes:
                    return raw
    fallback: dict[str, Any] = {"ok": bool(payload.get("ok", True)), "truncated": True}
    for keep_key in ("pace_update", "instruction"):
        if keep_key in payload:
            fallback[keep_key] = payload[keep_key]
    return json.dumps(fallback, ensure_ascii=False).encode("utf-8")


def _make_handler(state: MokuState, o5_runner: Any | None, quiet: bool, vision_service: Any | None = None):
    def _maybe_attach_pace_update(payload: dict[str, Any]) -> dict[str, Any]:
        if payload.get("ok"):
            pace_msg = state.consume_pending_speed_sync()
            if pace_msg:
                return {**payload, "pace_update": pace_msg}
        return payload

    class MokuBridgeHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:
            if quiet:
                return
            sys.stderr.write(f"[bridge] {format % args}\n")

        def _send_json(self, status: int, payload: dict[str, Any], is_tool: bool = False) -> None:
            limit = MAX_TOOL_RESPONSE_BYTES if is_tool else None
            body = _encode_json(payload, max_bytes=limit)
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)

        def _parse_tool_body(self) -> dict[str, Any]:
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                raise ValueError("Invalid Content-Length header")
            if length < 0 or length > MAX_BODY_BYTES:
                raise ValueError(f"Request body exceeds {MAX_BODY_BYTES} bytes")
            if length == 0:
                return {}
            raw = self.rfile.read(length)
            if not raw.strip():
                return {}
            try:
                parsed = json.loads(raw.decode("utf-8"))
            except Exception as exc:
                raise ValueError(f"Invalid JSON: {exc}") from exc
            if not isinstance(parsed, dict):
                raise ValueError("JSON body must be an object")
            if isinstance(parsed.get("arguments"), dict):
                return parsed["arguments"]
            return parsed

        def do_GET(self) -> None:
            path = urlparse(self.path).path.rstrip("/") or "/"
            if path == "/health":
                snap = state.snapshot()
                o5_running = bool(o5_runner.is_running()) if o5_runner is not None else False
                sys_vol = None
                cam_preview_running = False
                if o5_runner is not None and hasattr(o5_runner, "status"):
                    try:
                        st_o5 = o5_runner.status()
                        sys_vol = st_o5.get("system_volume")
                        cam_preview_running = bool(st_o5.get("cam_preview_running", False))
                    except Exception:
                        sys_vol = None
                        cam_preview_running = False
                if vision_service is not None and hasattr(vision_service, "latest_jpg_info"):
                    try:
                        cam_latest_live, cam_latest_bytes = vision_service.latest_jpg_info()
                    except Exception:
                        cam_latest_live, cam_latest_bytes = (False, 0)
                else:
                    jpg_path = Path(os.environ.get("MOKU_CAM_LATEST_JPG_PATH", "/tmp/moku_cam_latest.jpg"))
                    try:
                        if jpg_path.is_file():
                            st_jpg = jpg_path.stat()
                            cam_latest_bytes = int(st_jpg.st_size)
                            cam_latest_live = (time.time() - st_jpg.st_mtime) <= 4.0 and 4 <= cam_latest_bytes <= 128 * 1024
                        else:
                            cam_latest_live, cam_latest_bytes = (False, 0)
                    except OSError:
                        cam_latest_live, cam_latest_bytes = (False, 0)
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "mood": snap["mood"],
                        "phrase": snap["phrase"],
                        "mode": snap["mode"],
                        "session_mode": snap["session_mode"],
                        "session_phase": snap["session_phase"],
                        "o5_running": o5_running,
                        "system_volume": sys_vol,
                        "volume": snap["volume"],
                        "speed": snap["speed"],
                        "speed_dirty_in_session": snap["speed_dirty_in_session"],
                        "pending_speed_sync": snap["pending_speed_sync"],
                        "controls_open": snap["controls_open"],
                        "fps": snap["fps"],
                        "renderer": snap.get("renderer", "frames"),
                        "voice_level": snap.get("voice_level", 0.0),
                        "cam_preview_live": Path(os.environ.get("MOKU_CAM_PREVIEW_PATH", "/tmp/moku_cam_preview.rgb")).is_file(),
                        "cam_preview_running": cam_preview_running,
                        "cam_latest_jpg_live": cam_latest_live,
                        "cam_latest_jpg_bytes": cam_latest_bytes,
                        "cam_snap_seq": int(snap.get("cam_snap_seq") or 0),
                        "cam_snap_bytes": int(snap.get("cam_snap_bytes") or 0),
                        "cam_snap_source": str(snap.get("cam_snap_source") or ""),
                        "streak_days": snap["streak_days"],
                        "total_practice_days": snap.get("total_practice_days", 0),
                        "last_practice_date": snap.get("last_practice_date", ""),
                        "flame_status": snap.get("flame_status", "new"),
                        "uptime_s": snap["uptime_s"],
                        "mem_avail_mb": read_mem_avail_mb(),
                        "server_synced": snap["server_synced"],
                        "sync_status": snap.get("sync_status", "local_only"),
                        "outbox_pending": int(snap.get("outbox_pending") or 0),
                        "server_url": snap["server_url"],
                    },
                )
                return
            if path == "/state":
                snap = state.snapshot()
                snap["o5_running"] = bool(o5_runner.is_running()) if o5_runner is not None else False
                self._send_json(200, snap)
                return
            if path == "/chat_logs":
                qs = parse_qs(urlparse(self.path).query)
                try:
                    days = int(qs.get("days", ["14"])[0])
                except ValueError:
                    days = 14
                try:
                    limit = int(qs.get("limit", ["20"])[0])
                except ValueError:
                    limit = 20
                q = str(qs.get("q", [""])[0] or "")
                self._send_json(200, state.query_recent_chat_logs(days=days, limit=limit, query=q))
                return
            self._send_json(404, {"ok": False, "error": f"Unknown path: {path}"})

        def do_POST(self) -> None:
            path = urlparse(self.path).path.rstrip("/") or "/"
            try:
                args = self._parse_tool_body()
            except ValueError as exc:
                self._send_json(400, {"ok": False, "error": str(exc)}, is_tool=path.startswith("/tools/"))
                return

            if path == "/tools/set_moku_mood":
                mood = args.get("mood")
                phrase = args.get("phrase")
                if not isinstance(mood, str) or not mood.strip():
                    self._send_json(
                        400,
                        {"ok": False, "error": "mood is required", "valid_moods": list(ALL_MOODS)},
                        is_tool=True,
                    )
                    return
                if phrase is not None and not isinstance(phrase, str):
                    self._send_json(
                        400,
                        {"ok": False, "error": "phrase must be a string"},
                        is_tool=True,
                    )
                    return
                try:
                    res = state.set_mood(mood, phrase)
                except ValueError as exc:
                    self._send_json(
                        400,
                        {"ok": False, "error": str(exc), "valid_moods": list(ALL_MOODS)},
                        is_tool=True,
                    )
                    return
                self._send_json(200, _maybe_attach_pace_update(res), is_tool=True)
                return

            if path == "/tools/get_today_mission":
                self._send_json(200, _maybe_attach_pace_update(state.get_today_mission()), is_tool=True)
                return

            if path == "/tools/look_at_camera":
                if vision_service is None:
                    self._send_json(
                        503,
                        {"ok": False, "error": "Vision snapshot service unavailable"},
                        is_tool=True,
                    )
                    return
                focus = str(args.get("focus") or "")
                session_mode = str(state.snapshot().get("session_mode") or "")
                res = vision_service.look_at_camera(focus=focus, session_mode=session_mode)
                state.record_vision_call(
                    ok=bool(res.get("ok")),
                    model=str(res.get("model") or ""),
                    elapsed_ms=int(res.get("elapsed_ms") or 0),
                    cached=bool(res.get("cached", False)),
                )
                if res.get("ok"):
                    state.record_camera_snap(
                        source="ai",
                        bytes_len=int(res.get("bytes") or 0),
                        model=str(res.get("model") or ""),
                    )
                self._send_json(200 if res.get("ok") else 400, _maybe_attach_pace_update(res), is_tool=True)
                return

            if path == "/tools/log_english_tip":
                user_said = args.get("user_said")
                native_way = args.get("native_way")
                reason = args.get("reason", "")
                if not isinstance(user_said, str) or not isinstance(native_way, str):
                    self._send_json(
                        400,
                        {"ok": False, "error": "user_said and native_way must be strings"},
                        is_tool=True,
                    )
                    return
                try:
                    res = state.log_english_tip(user_said, native_way, str(reason or ""))
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)}, is_tool=True)
                    return
                self._send_json(200, _maybe_attach_pace_update(res), is_tool=True)
                return

            if path == "/tools/save_vocab_card":
                term = args.get("term")
                meaning_zh = args.get("meaning_zh")
                context = args.get("context", "")
                kind = args.get("kind", "vocab")
                if not isinstance(term, str) or not isinstance(meaning_zh, str):
                    self._send_json(
                        400,
                        {"ok": False, "error": "term and meaning_zh must be strings"},
                        is_tool=True,
                    )
                    return
                try:
                    res = state.save_vocab_card(term, meaning_zh, str(context or ""), kind=str(kind or "vocab"))
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)}, is_tool=True)
                    return
                self._send_json(200, _maybe_attach_pace_update(res), is_tool=True)
                return

            if path == "/tools/archive_flashcard":
                term = str(args.get("term") or "")
                card_id = str(args.get("card_id") or "")
                raw_action = str(args.get("action") or "archive").strip().lower()
                if raw_action not in ("archive", "unarchive"):
                    self._send_json(
                        400,
                        {"ok": False, "error": f"Unsupported action: {raw_action!r}", "valid_actions": ["archive", "unarchive"]},
                        is_tool=True,
                    )
                    return
                try:
                    res = state.archive_flashcard(term=term, card_id=card_id, archived=(raw_action == "archive"))
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)}, is_tool=True)
                    return
                self._send_json(200, _maybe_attach_pace_update(res), is_tool=True)
                return

            if path == "/tools/get_recent_chats":
                query = str(args.get("query") or "")
                try:
                    days = max(1, min(30, int(args.get("days") or 7)))
                except (TypeError, ValueError):
                    days = 7
                try:
                    limit = max(1, min(8, int(args.get("limit") or 5)))
                except (TypeError, ValueError):
                    limit = 5
                state.trigger_working(2.0)
                self._send_json(
                    200,
                    _maybe_attach_pace_update(state.query_recent_chat_logs(days=days, limit=limit, query=query)),
                    is_tool=True,
                )
                return

            if path == "/tools/set_voice_settings":
                vol_action = args.get("volume_action")
                vol_val = args.get("volume")
                speed_val = args.get("speed")
                has_vol = vol_action is not None or vol_val is not None
                has_speed = speed_val is not None
                if not has_vol and not has_speed:
                    self._send_json(
                        400,
                        {"ok": False, "error": "At least one of volume_action, volume, or speed is required"},
                        is_tool=True,
                    )
                    return

                instructions: list[str] = []
                if has_vol:
                    try:
                        vol_res = state.adjust_volume_voice(
                            action=str(vol_action) if vol_action is not None else None,
                            volume=vol_val,
                        )
                    except ValueError as exc:
                        self._send_json(400, {"ok": False, "error": str(exc)}, is_tool=True)
                        return
                    if o5_runner is not None and hasattr(o5_runner, "apply_live_volume"):
                        o5_runner.apply_live_volume(vol_res["volume"])
                    if vol_res["muted"]:
                        instructions.append("Speaker volume is now MUTED (0%) live.")
                    else:
                        instructions.append(f"Speaker volume is now {vol_res['volume']}% live.")

                if has_speed:
                    raw_spd = str(speed_val or "").strip().lower()
                    spd_aliases = {
                        "slow": "slow",
                        "slower": "slow",
                        "normal": "normal",
                        "medium": "normal",
                        "fast": "fast",
                        "faster": "fast",
                    }
                    if raw_spd not in spd_aliases:
                        self._send_json(
                            400,
                            {"ok": False, "error": f"Unsupported speed: {speed_val!r}", "valid_speeds": ["slow", "normal", "fast"]},
                            is_tool=True,
                        )
                        return
                    norm_spd = spd_aliases[raw_spd]
                    spd_res = state.set_speed(norm_spd, source="voice")
                    if o5_runner is not None and hasattr(o5_runner, "apply_speed"):
                        o5_runner.apply_speed(norm_spd)
                    instructions.append(SPEED_LIVE_INSTRUCTIONS[spd_res["speed"]])

                snap_after = state.snapshot()
                cur_vol = int(snap_after["volume"])
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "applied_live": True,
                        "volume": cur_vol,
                        "muted": cur_vol == 0,
                        "speed": snap_after["speed"],
                        "speed_label": snap_after["speed_label"],
                        "instruction": " ".join(instructions),
                    },
                    is_tool=True,
                )
                return

            if path == "/tools/finish_session":
                summary = args.get("summary")
                mode = args.get("mode", "audio")
                missed_cards = args.get("missed_cards")
                if not isinstance(summary, str):
                    self._send_json(400, {"ok": False, "error": "summary must be a string"}, is_tool=True)
                    return
                try:
                    res = state.finish_session(
                        summary,
                        str(mode or "audio"),
                        missed_cards=missed_cards if isinstance(missed_cards, list) else None,
                    )
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)}, is_tool=True)
                    return
                self._send_json(200, res, is_tool=True)
                return

            if path == "/control":
                action = str(args.get("action") or "").strip().lower()
                if action == "open_flashcard":
                    self._send_json(200, state.set_mode("flashcard"))
                elif action == "close_flashcard":
                    self._send_json(200, state.set_mode("desk"))
                elif action == "next_card":
                    card = state.next_flashcard()
                    self._send_json(200, {"ok": True, "card": card})
                elif action == "prev_card":
                    card = state.prev_flashcard()
                    self._send_json(200, {"ok": True, "card": card})
                elif action == "master_card":
                    self._send_json(200, state.master_current_flashcard())
                elif action == "archive_card":
                    cid = str(args.get("card_id") or "")
                    term = str(args.get("term") or "")
                    if cid or term:
                        try:
                            res = state.archive_flashcard(term=term, card_id=cid, archived=True)
                            self._send_json(200, res)
                        except ValueError as exc:
                            self._send_json(400, {"ok": False, "error": str(exc)})
                    else:
                        res = state.archive_current_flashcard()
                        self._send_json(200 if res.get("ok") else 400, res)
                elif action == "unarchive_card":
                    cid = str(args.get("card_id") or "")
                    term = str(args.get("term") or "")
                    try:
                        res = state.archive_flashcard(term=term, card_id=cid, archived=False)
                        self._send_json(200, res)
                    except ValueError as exc:
                        self._send_json(400, {"ok": False, "error": str(exc)})
                elif action == "cycle_mood":
                    self._send_json(200, state.cycle_mood())
                elif action == "poke":
                    self._send_json(200, state.trigger_poke())
                elif action == "pet":
                    self._send_json(200, state.trigger_pet())
                elif action == "shake":
                    self._send_json(200, state.trigger_shake())
                elif action == "flame_burst":
                    self._send_json(200, state.trigger_flame_burst())
                elif action == "set_speaking":
                    dur = args.get("duration_s")
                    self._send_json(
                        200,
                        state.set_speaking(bool(args.get("active", True)), duration_s=float(dur) if dur is not None else None),
                    )
                elif action == "set_working":
                    dur = float(args.get("duration_s", 2.5))
                    self._send_json(200, state.trigger_working(dur))
                elif action == "trigger_capture_fx":
                    self._send_json(200, state.trigger_card_capture(str(args.get("term") or "")))
                elif action == "snap_camera":
                    if vision_service is None:
                        self._send_json(503, {"ok": False, "error": "Vision snapshot service unavailable"})
                        return
                    res = vision_service.pin_current_snapshot()
                    if res.get("ok"):
                        rec = state.record_camera_snap(
                            source="user",
                            bytes_len=int(res.get("bytes") or 0),
                        )
                        res = {**res, "cam_snap_seq": rec["cam_snap_seq"]}
                    self._send_json(200 if res.get("ok") else 400, res)
                elif action == "practice_current_card":
                    if o5_runner is None:
                        self._send_json(503, {"ok": False, "error": "O5 runner unavailable"})
                        return
                    card = state.current_flashcard()
                    res = o5_runner.start(
                        mode=str(args.get("mode") or "audio"),
                        practice_card=card,
                    )
                    self._send_json(200 if res.get("ok") else 400, res)
                elif action == "open_controls":
                    self._send_json(200, state.open_controls())
                elif action == "close_controls":
                    self._send_json(200, state.close_controls())
                elif action == "set_volume":
                    try:
                        vol = int(args.get("volume"))
                    except (TypeError, ValueError):
                        self._send_json(400, {"ok": False, "error": "volume must be an integer 0-100"})
                        return
                    res = state.set_volume(vol)
                    if o5_runner is not None and hasattr(o5_runner, "apply_live_volume"):
                        o5_runner.apply_live_volume(res["volume"])
                    self._send_json(200, res)
                elif action == "set_speed":
                    try:
                        res = state.set_speed(str(args.get("speed") or ""))
                    except ValueError as exc:
                        self._send_json(400, {"ok": False, "error": str(exc)})
                        return
                    if o5_runner is not None and hasattr(o5_runner, "apply_speed"):
                        o5_runner.apply_speed(res["speed"])
                    self._send_json(200, res)
                elif action == "restart_session":
                    if o5_runner is None:
                        self._send_json(503, {"ok": False, "error": "O5 runner unavailable"})
                        return
                    self._send_json(200, o5_runner.restart_current_session())
                elif action == "sync_server":
                    ok = state.sync_from_server()
                    self._send_json(200, {"ok": ok, "server_synced": ok})
                elif action == "start_session":
                    if o5_runner is None:
                        self._send_json(503, {"ok": False, "error": "O5 runner unavailable"})
                        return
                    res = o5_runner.start(
                        mode=str(args.get("mode") or "audio"),
                        config_path=args.get("config_path"),
                    )
                    self._send_json(200 if res.get("ok") else 400, res)
                elif action == "stop_session":
                    if o5_runner is None:
                        self._send_json(200, state.exit_session())
                        return
                    self._send_json(200, o5_runner.stop())
                elif action == "set_mode":
                    try:
                        res = state.set_mode(str(args.get("mode") or ""))
                    except ValueError as exc:
                        self._send_json(400, {"ok": False, "error": str(exc), "valid_modes": list(VALID_MODES)})
                        return
                    self._send_json(200, res)
                else:
                    self._send_json(400, {"ok": False, "error": f"Unknown control action: {action!r}"})
                return

            self._send_json(404, {"ok": False, "error": f"Unknown path: {path}"})

    return MokuBridgeHandler


class _ReusableThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


class MokuBridgeServer:
    """Background HTTP server wrapping MokuState."""

    def __init__(
        self,
        state: MokuState,
        host: str | None = None,
        port: int | None = None,
        o5_runner: Any | None = None,
        vision_service: Any | None = None,
        quiet: bool = True,
    ) -> None:
        self.state = state
        self.o5_runner = o5_runner
        self.vision_service = vision_service
        self.host = host if host is not None else os.environ.get("MOKU_BRIDGE_HOST", "127.0.0.1")
        self.port = int(port) if port is not None else int(os.environ.get("MOKU_BRIDGE_PORT", "18790"))
        self.quiet = quiet
        self._server: _ReusableThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def address(self) -> tuple[str, int]:
        if self._server is None:
            return (self.host, self.port)
        host, port = self._server.server_address[:2]
        return (str(host), int(port))

    def start(self) -> None:
        if self._server is not None:
            return
        handler = _make_handler(self.state, self.o5_runner, self.quiet, vision_service=self.vision_service)
        self._server = _ReusableThreadingHTTPServer((self.host, self.port), handler)
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            kwargs={"poll_interval": 0.2},
            name="moku-bridge",
            daemon=True,
        )
        self._thread.start()
        time.sleep(0.01)

    def stop(self) -> None:
        server = self._server
        thread = self._thread
        self._server = None
        self._thread = None
        if server is not None:
            try:
                server.shutdown()
            except Exception:
                pass
            try:
                server.server_close()
            except Exception:
                pass
        if thread is not None:
            thread.join(timeout=2.0)
