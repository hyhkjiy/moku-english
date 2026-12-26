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
        self.outbox_dead_path = self.data_dir / "outbox_dead.jsonl"
        self._outbox_lock = threading.Lock()
        self._auth_error = False
        self._last_sync_error = ""

    @property
    def configured(self) -> bool:
        return bool(self.server_url)

    @property
    def auth_error(self) -> bool:
        return self._auth_error

    @property
    def last_sync_error(self) -> str:
        return self._last_sync_error

    def outbox_count(self) -> int:
        with self._outbox_lock:
            return self._count_lines_locked(self.outbox_path)

    def dead_outbox_count(self) -> int:
        with self._outbox_lock:
            return self._count_lines_locked(self.outbox_dead_path)

    def sync_diagnostics(self) -> dict[str, Any]:
        with self._outbox_lock:
            pending = self._count_lines_locked(self.outbox_path)
            dead = self._count_lines_locked(self.outbox_dead_path)
        return {
            "configured": self.configured,
            "outbox_pending": pending,
            "dead_count": dead,
            "auth_error": self._auth_error,
            "last_error": self._last_sync_error,
        }

    @staticmethod
    def _count_lines_locked(path: Path) -> int:
        try:
            if not path.is_file():
                return 0
            return sum(1 for ln in path.read_text(encoding="utf-8", errors="ignore").splitlines() if ln.strip())
        except OSError:
            return 0

    @staticmethod
    def _is_permanent_http_error(code: int) -> bool:
        return int(code) in (400, 404, 405, 422)

    def _write_outbox_locked(self, lines: list[str]) -> None:
        try:
            if lines:
                self.data_dir.mkdir(parents=True, exist_ok=True)
                tmp = self.outbox_path.with_name(self.outbox_path.name + ".tmp")
                tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
                os.replace(tmp, self.outbox_path)
            else:
                self.outbox_path.unlink(missing_ok=True)
        except OSError:
            pass

    def _append_dead_locked(self, raw_line: str, reason: str) -> None:
        try:
            self.data_dir.mkdir(parents=True, exist_ok=True)
            entry = {"reason": str(reason)[:160], "raw": str(raw_line)[:2000]}
            with self.outbox_dead_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except OSError:
            pass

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
        raw_line = json.dumps({"path": path, "payload": payload}, ensure_ascii=False)
        with self._outbox_lock:
            try:
                existing: list[str] = []
                if self.outbox_path.is_file():
                    existing = [
                        ln
                        for ln in self.outbox_path.read_text(encoding="utf-8", errors="ignore").splitlines()
                        if ln.strip()
                    ]
                existing.append(raw_line)
                self._write_outbox_locked(existing)
            except OSError:
                pass

    def _post_or_queue(self, path: str, payload: dict[str, Any]) -> dict[str, Any] | None:
        if not self.configured:
            return None
        try:
            resp = self._request_json("POST", path, payload)
            self._auth_error = False
            self._last_sync_error = ""
            return resp
        except urllib.error.HTTPError as err:
            if err.code == 401:
                self._auth_error = True
                self._last_sync_error = "HTTP 401 Unauthorized"
                self._enqueue(path, payload)
                return None
            if self._is_permanent_http_error(err.code):
                self._last_sync_error = f"HTTP {err.code}"
                raw_line = json.dumps({"path": path, "payload": payload}, ensure_ascii=False)
                with self._outbox_lock:
                    self._append_dead_locked(raw_line, f"HTTP {err.code}")
                return None
            self._last_sync_error = f"HTTP {err.code}"
            self._enqueue(path, payload)
            return None
        except Exception as exc:
            self._last_sync_error = str(exc)[:120]
            self._enqueue(path, payload)
            return None

    def flush_outbox_detailed(self) -> dict[str, Any]:
        if not self.configured:
            return {"flushed": 0, "remaining": 0, "dead": 0, "auth_error": False, "error": ""}
        with self._outbox_lock:
            if not self.outbox_path.is_file():
                return {"flushed": 0, "remaining": 0, "dead": 0, "auth_error": self._auth_error, "error": ""}
            try:
                lines = [
                    ln
                    for ln in self.outbox_path.read_text(encoding="utf-8", errors="ignore").splitlines()
                    if ln.strip()
                ]
            except OSError as exc:
                self._last_sync_error = str(exc)[:120]
                return {"flushed": 0, "remaining": 0, "dead": 0, "auth_error": self._auth_error, "error": self._last_sync_error}
            if not lines:
                self._write_outbox_locked([])
                return {"flushed": 0, "remaining": 0, "dead": 0, "auth_error": self._auth_error, "error": ""}

            remaining: list[str] = []
            flushed = 0
            dead = 0
            err_msg = ""
            for idx, ln in enumerate(lines):
                try:
                    entry = json.loads(ln)
                    if not isinstance(entry, dict) or not isinstance(entry.get("path"), str) or not entry["path"].startswith("/"):
                        raise ValueError("Malformed outbox entry")
                except Exception as exc:
                    self._append_dead_locked(ln, f"corrupt: {exc}")
                    dead += 1
                    continue
                try:
                    self._request_json("POST", entry["path"], entry.get("payload") or {})
                    flushed += 1
                    self._auth_error = False
                    self._last_sync_error = ""
                except urllib.error.HTTPError as err:
                    if err.code == 401:
                        self._auth_error = True
                        err_msg = "HTTP 401 Unauthorized"
                        self._last_sync_error = err_msg
                        remaining = lines[idx:]
                        break
                    if self._is_permanent_http_error(err.code):
                        self._append_dead_locked(ln, f"HTTP {err.code}")
                        dead += 1
                        continue
                    err_msg = f"HTTP {err.code}"
                    self._last_sync_error = err_msg
                    remaining = lines[idx:]
                    break
                except Exception as exc:
                    err_msg = str(exc)[:120]
                    self._last_sync_error = err_msg
                    remaining = lines[idx:]
                    break

            self._write_outbox_locked(remaining)
            return {
                "flushed": flushed,
                "remaining": len(remaining),
                "dead": dead,
                "auth_error": self._auth_error,
                "error": err_msg,
            }

    def flush_outbox(self) -> int:
        return int(self.flush_outbox_detailed().get("flushed") or 0)

    def fetch_mission(self) -> dict[str, Any] | None:
        if not self.configured:
            return None
        try:
            data = self._request_json("GET", "/api/mission")
            self._auth_error = False
            self._last_sync_error = ""
            return data
        except urllib.error.HTTPError as err:
            if err.code == 401:
                self._auth_error = True
                self._last_sync_error = "HTTP 401 Unauthorized"
            else:
                self._last_sync_error = f"HTTP {err.code}"
            return None
        except Exception as exc:
            self._last_sync_error = str(exc)[:120]
            return None

    def fetch_flashcards(self) -> list[dict[str, Any]] | None:
        if not self.configured:
            return None
        try:
            data = self._request_json("GET", "/api/flashcards")
            self._auth_error = False
            self._last_sync_error = ""
            cards = data.get("flashcards")
            return cards if isinstance(cards, list) else None
        except urllib.error.HTTPError as err:
            if err.code == 401:
                self._auth_error = True
                self._last_sync_error = "HTTP 401 Unauthorized"
            else:
                self._last_sync_error = f"HTTP {err.code}"
            return None
        except Exception as exc:
            self._last_sync_error = str(exc)[:120]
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

    def mark_mastered(
        self,
        card_id: str,
        mastered: bool = True,
        srs: bool = False,
        review_stage: int | None = None,
        next_review_at: str | None = None,
    ) -> dict[str, Any] | None:
        payload: dict[str, Any] = {"mastered": bool(mastered)}
        if srs:
            payload["srs"] = True
        if review_stage is not None:
            payload["review_stage"] = int(review_stage)
        if next_review_at is not None:
            payload["next_review_at"] = str(next_review_at)
        return self._post_or_queue(f"/api/flashcards/{card_id}/master", payload)

    def mark_archived(self, card_id: str, archived: bool = True) -> dict[str, Any] | None:
        return self._post_or_queue(f"/api/flashcards/{card_id}/archive", {"archived": bool(archived)})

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
        metrics: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        payload: dict[str, Any] = {"summary": summary, "mode": mode}
        if missed_cards:
            payload["missed_cards"] = missed_cards
        if session_key:
            payload["session_key"] = session_key
        if isinstance(metrics, dict) and metrics:
            payload["metrics"] = metrics
        return self._post_or_queue("/api/sessions/finish", payload)
