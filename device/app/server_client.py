#!/usr/bin/env python3
"""Optional HTTP client syncing the MaixCAM2 device with Moku Server (with offline outbox)."""
from __future__ import annotations

import json
import os
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any


def load_device_config(config_path: Path) -> dict[str, str]:
    cfg = {
        "server_url": "",
        "auth_token": "",
        "o5_config_path": "/root/.config/moku_english/o5_moku_config.json",
    }
    try:
        if config_path.is_file():
            raw = json.loads(config_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for key in ("server_url", "auth_token", "o5_config_path"):
                    if isinstance(raw.get(key), str) and raw[key].strip():
                        cfg[key] = raw[key].strip()
    except Exception:
        pass
    for env_key, cfg_key in (
        ("MOKU_SERVER_URL", "server_url"),
        ("MOKU_AUTH_TOKEN", "auth_token"),
        ("MOKU_O5_CONFIG", "o5_config_path"),
    ):
        val = os.environ.get(env_key, "").strip()
        if val:
            cfg[cfg_key] = val
    cfg["server_url"] = cfg["server_url"].rstrip("/")
    return cfg


class DeviceServerClient:
    """Best-effort REST client with JSONL outbox replay for offline resilience."""

    def __init__(
        self,
        data_dir: Path,
        server_url: str | None = None,
        auth_token: str | None = None,
        timeout: float = 3.0,
    ) -> None:
        self.data_dir = Path(data_dir)
        cfg = load_device_config(self.data_dir / "device_config.json")
        self.server_url = (server_url if server_url is not None else cfg["server_url"]).rstrip("/")
        self.auth_token = auth_token if auth_token is not None else cfg["auth_token"]
        self.o5_config_path = cfg["o5_config_path"]
        self.timeout = float(timeout)
        self.outbox_path = self.data_dir / "outbox.jsonl"
        self._outbox_lock = threading.Lock()

    @property
    def configured(self) -> bool:
        return bool(self.server_url)

    def _headers(self, has_body: bool = False) -> dict[str, str]:
        headers: dict[str, str] = {}
        if has_body:
            headers["Content-Type"] = "application/json"
        if self.auth_token:
            headers["X-Moku-Token"] = self.auth_token
        return headers

    def _request_json(self, method: str, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        if not self.configured:
            raise RuntimeError("Moku server_url is not configured")
        url = f"{self.server_url}{path}"
        data = None
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers=self._headers(has_body=data is not None), method=method)
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
        parsed = json.loads(raw) if raw.strip() else {}
        return parsed if isinstance(parsed, dict) else {"ok": True}

    def _enqueue(self, path: str, payload: dict[str, Any]) -> None:
        with self._outbox_lock:
            try:
                self.data_dir.mkdir(parents=True, exist_ok=True)
                with self.outbox_path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps({"path": path, "payload": payload}, ensure_ascii=False) + "\n")
            except OSError:
                pass

    def _post_or_queue(self, path: str, payload: dict[str, Any]) -> dict[str, Any] | None:
        if not self.configured:
            return None
        try:
            return self._request_json("POST", path, payload)
        except Exception:
            self._enqueue(path, payload)
            return None

    def flush_outbox(self) -> int:
        if not self.configured:
            return 0
        with self._outbox_lock:
            if not self.outbox_path.is_file():
                return 0
            try:
                lines = [ln for ln in self.outbox_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
            except OSError:
                return 0
            if not lines:
                return 0
            remaining: list[str] = []
            flushed = 0
            for idx, ln in enumerate(lines):
                try:
                    entry = json.loads(ln)
                    self._request_json("POST", entry["path"], entry.get("payload") or {})
                    flushed += 1
                except Exception:
                    remaining = lines[idx:]
                    break
            try:
                if remaining:
                    self.outbox_path.write_text("\n".join(remaining) + "\n", encoding="utf-8")
                else:
                    self.outbox_path.unlink(missing_ok=True)
            except OSError:
                pass
            return flushed

    def fetch_mission(self) -> dict[str, Any] | None:
        if not self.configured:
            return None
        try:
            return self._request_json("GET", "/api/mission")
        except Exception:
            return None

    def fetch_flashcards(self) -> list[dict[str, Any]] | None:
        if not self.configured:
            return None
        try:
            data = self._request_json("GET", "/api/flashcards")
            cards = data.get("flashcards")
            return cards if isinstance(cards, list) else None
        except Exception:
            return None

    def fetch_chat_logs(self, days: int = 7, limit: int = 6, query: str = "") -> list[dict[str, Any]] | None:
        if not self.configured:
            return None
        try:
            from urllib.parse import urlencode

            params: dict[str, Any] = {"days": int(days), "limit": int(limit)}
            if query and query.strip():
                params["q"] = query.strip()
            data = self._request_json("GET", f"/api/chat_logs?{urlencode(params)}")
            logs = data.get("logs")
            return logs if isinstance(logs, list) else None
        except Exception:
            return None

    def mark_mastered(self, card_id: str, mastered: bool = True) -> dict[str, Any] | None:
        return self._post_or_queue(f"/api/flashcards/{card_id}/master", {"mastered": bool(mastered)})

    def push_tip(
        self,
        user_said: str,
        native_way: str,
        reason: str = "",
        kind: str = "chinglish",
        source_session: str = "",
    ) -> dict[str, Any] | None:
        return self._post_or_queue(
            "/api/tips",
            {
                "user_said": user_said,
                "native_way": native_way,
                "reason": reason,
                "kind": kind,
                "source_session": source_session,
            },
        )

    def push_vocab_card(
        self,
        term: str,
        meaning_zh: str,
        context: str = "",
        kind: str = "vocab",
        source_session: str = "",
    ) -> dict[str, Any] | None:
        return self._post_or_queue(
            "/api/vocab_cards",
            {
                "term": term,
                "meaning_zh": meaning_zh,
                "context": context,
                "kind": kind,
                "source_session": source_session,
            },
        )

    def push_chat_log(
        self,
        session_key: str,
        mode: str,
        turns: list[dict[str, Any]],
        topic: str = "",
        log_date: str = "",
        cards_captured: int = 0,
    ) -> dict[str, Any] | None:
        payload: dict[str, Any] = {
            "session_key": session_key,
            "mode": mode,
            "turns": turns,
            "topic": topic,
            "cards_captured": int(cards_captured or 0),
        }
        if log_date:
            payload["log_date"] = log_date
        return self._post_or_queue("/api/chat_logs", payload)

    def push_finish_session(
        self,
        summary: str,
        mode: str = "audio",
        missed_cards: list[dict[str, Any]] | None = None,
        session_key: str = "",
    ) -> dict[str, Any] | None:
        payload: dict[str, Any] = {"summary": summary, "mode": mode}
        if missed_cards:
            payload["missed_cards"] = missed_cards
        if session_key:
            payload["session_key"] = session_key
        return self._post_or_queue("/api/sessions/finish", payload)
