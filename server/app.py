#!/usr/bin/env python3
"""Zero-dependency HTTP Server for Moku English (SQLite + Obsidian + Web UI)."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

SERVER_DIR = Path(__file__).resolve().parent
REPO_ROOT = SERVER_DIR.parent
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

from llm import extract_vocab_cards_from_turns, generate_review_notes
from storage import MokuStore
from topics import fetch_hn_topics, fetch_riffle_topics, resolve_riffle_config
from web_ui import render_index_html

PLACEHOLDER_TOKEN = "change-me-to-a-random-token"
MAX_BODY_BYTES = 32 * 1024


def load_dotenv(path: Path) -> None:
    if not path.is_file():
        return
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if not s or s.startswith("#") or "=" not in s:
                continue
            k, v = s.split("=", 1)
            k = k.strip()
            v = v.strip().strip('"').strip("'")
            if k and k not in os.environ:
                os.environ[k] = v
    except OSError:
        pass


def detect_lan_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.168.12.190", 80))
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
    except OSError:
        pass
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
    except OSError:
        pass
    return "127.0.0.1"


def _effective_auth_token(token: str) -> str:
    tok = (token or "").strip()
    if not tok or tok == PLACEHOLDER_TOKEN:
        return ""
    return tok


class _ReusableThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def _make_handler(
    store: MokuStore,
    auth_token: str,
    llm_config: dict[str, str],
    get_server_port,
    refresh_topics_fn,
    maybe_daily_sync_fn,
    riffle_enabled: bool,
    quiet: bool,
):
    eff_token = _effective_auth_token(auth_token)
    index_html = render_index_html().encode("utf-8")

    class MokuServerHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:
            if quiet:
                return
            sys.stderr.write(f"[server] {format % args}\n")

        def _send_bytes(self, status: int, body: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)

        def _send_json(self, status: int, payload: dict[str, Any]) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self._send_bytes(status, body, "application/json; charset=utf-8")

        def _is_authorized(self) -> bool:
            if not eff_token:
                return True
            hdr = (self.headers.get("X-Moku-Token") or "").strip()
            if hdr == eff_token:
                return True
            auth = (self.headers.get("Authorization") or "").strip()
            if auth.lower().startswith("bearer ") and auth[7:].strip() == eff_token:
                return True
            return False

        def _read_json(self) -> dict[str, Any]:
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                raise ValueError("Invalid Content-Length")
            if length < 0 or length > MAX_BODY_BYTES:
                raise ValueError("Request body too large")
            if length == 0:
                return {}
            raw = self.rfile.read(length)
            if not raw.strip():
                return {}
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("JSON body must be an object")
            return data

        def _public_server_url(self) -> str:
            host_hdr = (self.headers.get("Host") or "").strip()
            if host_hdr and not host_hdr.startswith(("127.0.0.1", "localhost")):
                return f"http://{host_hdr}"
            return f"http://{detect_lan_ip()}:{get_server_port()}"

        def _spawn_llm_enrichment(self, session_id: int, summary: str) -> None:
            if not llm_config.get("api_key"):
                return

            def worker() -> None:
                recent = store.list_flashcards()[:5]
                notes = generate_review_notes(
                    summary=summary,
                    tips=recent,
                    base_url=llm_config.get("base_url", "https://api.modelbest.cn/v1"),
                    api_key=llm_config.get("api_key", ""),
                    model=llm_config.get("model", "MiniCPM5-15B-A2.5B"),
                )
                if notes:
                    store.update_session_llm_notes(session_id, notes)

            threading.Thread(target=worker, daemon=True, name=f"llm-review-{session_id}").start()

        def _spawn_vocab_extraction(self, session_key: str, turns: list[dict[str, Any]]) -> None:
            if not llm_config.get("api_key") or not turns:
                return

            def worker() -> None:
                cards = extract_vocab_cards_from_turns(
                    turns=turns,
                    base_url=llm_config.get("base_url", "https://api.modelbest.cn/v1"),
                    api_key=llm_config.get("api_key", ""),
                    model=llm_config.get("model", "MiniCPM5-15B-A2.5B"),
                )
                for c in cards[:3]:
                    try:
                        store.add_vocab_card(
                            term=c["term"],
                            meaning_zh=c["meaning_zh"],
                            context=c.get("context", ""),
                            kind=c.get("kind", "vocab"),
                            source_session=session_key,
                        )
                    except ValueError:
                        continue

            threading.Thread(target=worker, daemon=True, name=f"llm-vocab-{session_key}").start()

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path.rstrip("/") or "/"
            qs = parse_qs(parsed.query)

            if path == "/":
                self._send_bytes(200, index_html, "text/html; charset=utf-8")
                return

            if path == "/health":
                health = store.health()
                health["topic_sources"] = "riffle+hn" if riffle_enabled else "hn"
                health["last_riffle_brief_date"] = store.get_meta("last_riffle_brief_date") or ""
                self._send_json(200, health)
                return

            if path.startswith("/api/") and not self._is_authorized():
                self._send_json(401, {"ok": False, "error": "Unauthorized"})
                return

            if path == "/api/mission":
                maybe_daily_sync_fn()
                self._send_json(200, store.get_mission())
                return

            if path == "/api/flashcards":
                cards = store.list_flashcards()
                self._send_json(200, {"ok": True, "flashcards": cards})
                return

            if path == "/api/reviews":
                self._send_json(200, store.list_reviews())
                return

            if path.startswith("/api/vault/"):
                fname = unquote(path[len("/api/vault/") :]).strip("/")
                content = store.read_vault_file(fname)
                if content is None:
                    self._send_json(404, {"ok": False, "error": f"Vault file not found: {fname}"})
                    return
                self._send_json(200, {"ok": True, "filename": fname, "content": content})
                return

            if path == "/api/chat_logs":
                try:
                    days = int(qs.get("days", ["7"])[0])
                except ValueError:
                    days = 7
                try:
                    limit = int(qs.get("limit", ["8"])[0])
                except ValueError:
                    limit = 8
                q = str(qs.get("q", [""])[0] or "")
                logs = store.query_chat_logs(days=days, limit=limit, query=q)
                self._send_json(200, {"ok": True, "logs": logs})
                return

            if path == "/api/topics":
                if qs.get("refresh", ["0"])[0] == "1":
                    self._send_json(200, refresh_topics_fn(activate_first=False))
                else:
                    self._send_json(
                        200,
                        {
                            "ok": True,
                            "topics": store.list_topics(),
                            "riffle_enabled": riffle_enabled,
                            "last_riffle_brief_date": store.get_meta("last_riffle_brief_date") or "",
                        },
                    )
                return

            if path == "/api/pairing":
                url = self._public_server_url()
                payload = {
                    "server_url": url,
                    "token": eff_token,
                    "version": "0.1",
                }
                token_arg = f" --auth-token '{eff_token}'" if eff_token else ""
                deploy_cmd = f"./device/deploy_mvp.sh --server-url {url}{token_arg} --launch"
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "server_url": url,
                        "token": eff_token,
                        "payload": payload,
                        "deploy_cmd": deploy_cmd,
                    },
                )
                return

            self._send_json(404, {"ok": False, "error": f"Unknown path: {path}"})

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path.rstrip("/") or "/"

            if path.startswith("/api/") and not self._is_authorized():
                self._send_json(401, {"ok": False, "error": "Unauthorized"})
                return

            try:
                body = self._read_json()
            except Exception as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
                return

            if path.startswith("/api/flashcards/") and path.endswith("/master"):
                mid = path[len("/api/flashcards/") : -len("/master")]
                card_id = unquote(mid).strip("/")
                mastered = bool(body.get("mastered", True))
                srs = bool(body.get("srs", False))
                raw_stage = body.get("review_stage")
                review_stage = int(raw_stage) if raw_stage is not None else None
                next_review_at = str(body.get("next_review_at")) if "next_review_at" in body and body.get("next_review_at") is not None else None
                updated = store.set_flashcard_mastered(
                    card_id,
                    mastered=mastered,
                    srs=srs,
                    review_stage=review_stage,
                    next_review_at=next_review_at,
                )
                if updated is None:
                    self._send_json(404, {"ok": False, "error": f"Flashcard not found: {card_id}"})
                    return
                self._send_json(200, {"ok": True, "flashcard": updated})
                return

            if path.startswith("/api/flashcards/") and path.endswith("/archive"):
                mid = path[len("/api/flashcards/") : -len("/archive")]
                card_id = unquote(mid).strip("/")
                archived = bool(body.get("archived", True))
                updated = store.set_flashcard_archived(card_id, archived=archived)
                if updated is None:
                    self._send_json(404, {"ok": False, "error": f"Flashcard not found: {card_id}"})
                    return
                self._send_json(200, {"ok": True, "flashcard": updated})
                return

            if path.startswith("/api/flashcards/") and path.endswith("/update"):
                mid = path[len("/api/flashcards/") : -len("/update")]
                card_id = unquote(mid).strip("/")
                try:
                    updated = store.update_flashcard(
                        card_id,
                        term=body.get("term") if "term" in body else body.get("native_way"),
                        meaning_zh=body.get("meaning_zh") if "meaning_zh" in body else body.get("reason"),
                        context=body.get("context") if "context" in body else body.get("user_said"),
                        kind=body.get("kind"),
                    )
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                    return
                if updated is None:
                    self._send_json(404, {"ok": False, "error": f"Flashcard not found: {card_id}"})
                    return
                self._send_json(200, {"ok": True, "flashcard": updated})
                return

            if path.startswith("/api/flashcards/") and path.endswith("/delete"):
                mid = path[len("/api/flashcards/") : -len("/delete")]
                card_id = unquote(mid).strip("/")
                if not store.delete_flashcard(card_id):
                    self._send_json(404, {"ok": False, "error": f"Flashcard not found: {card_id}"})
                    return
                self._send_json(200, {"ok": True, "deleted_id": card_id})
                return

            if path == "/api/tips":
                try:
                    tip = store.add_tip(
                        str(body.get("user_said") or body.get("context") or ""),
                        str(body.get("native_way") or body.get("term") or ""),
                        str(body.get("reason") or body.get("meaning_zh") or ""),
                        kind=str(body.get("kind") or "chinglish"),
                        source_session=str(body.get("source_session") or ""),
                    )
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                    return
                self._send_json(200, {"ok": True, "tip": tip})
                return

            if path == "/api/vocab_cards":
                try:
                    card = store.add_vocab_card(
                        term=str(body.get("term") or body.get("native_way") or ""),
                        meaning_zh=str(body.get("meaning_zh") or body.get("reason") or ""),
                        context=str(body.get("context") or body.get("user_said") or ""),
                        kind=str(body.get("kind") or "vocab"),
                        source_session=str(body.get("source_session") or ""),
                    )
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                    return
                self._send_json(200, {"ok": True, "card": card})
                return

            if path == "/api/chat_logs":
                turns = body.get("turns")
                if not isinstance(turns, list):
                    self._send_json(400, {"ok": False, "error": "turns must be a list"})
                    return
                try:
                    entry = store.save_chat_log(
                        session_key=str(body.get("session_key") or ""),
                        mode=str(body.get("mode") or "audio"),
                        turns=turns,
                        topic=str(body.get("topic") or ""),
                        log_date=str(body.get("log_date") or "") or None,
                    )
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                    return
                try:
                    captured = int(body.get("cards_captured") or 0)
                except (TypeError, ValueError):
                    captured = 0
                if captured == 0 and entry.get("turns"):
                    self._spawn_vocab_extraction(entry["session_key"], entry["turns"])
                self._send_json(200, {"ok": True, "log": entry})
                return

            if path == "/api/sessions/finish":
                missed_saved: list[dict[str, Any]] = []
                missed_raw = body.get("missed_cards")
                if isinstance(missed_raw, list):
                    src_sess = str(body.get("session_key") or "")
                    for item in missed_raw[:3]:
                        if not isinstance(item, dict):
                            continue
                        term = str(item.get("term") or "").strip()
                        meaning_zh = str(item.get("meaning_zh") or "").strip()
                        if not term or not meaning_zh:
                            continue
                        try:
                            saved = store.add_vocab_card(
                                term=term,
                                meaning_zh=meaning_zh,
                                context=str(item.get("context") or ""),
                                kind=str(item.get("kind") or "vocab"),
                                source_session=src_sess,
                            )
                            missed_saved.append(saved)
                        except ValueError:
                            continue
                try:
                    raw_metrics = body.get("metrics") if isinstance(body.get("metrics"), dict) else None
                    session = store.finish_session(
                        str(body.get("summary") or ""),
                        str(body.get("mode") or "audio"),
                        metrics=raw_metrics,
                    )
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                    return
                self._spawn_llm_enrichment(session["id"], session["summary"])
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "session": session,
                        "streak_days": session["streak_days"],
                        "total_practice_days": session.get("total_practice_days", session["streak_days"]),
                        "last_practice_date": session.get("last_practice_date", ""),
                        "last_practice_at": session.get("last_practice_at", ""),
                        "missed_saved": len(missed_saved),
                    },
                )
                return

            if path == "/api/topics":
                action = str(body.get("action") or "").strip().lower()
                if action == "activate":
                    topic_id = int(body.get("topic_id") or 0)
                    topic = store.activate_topic(topic_id)
                    if topic is None:
                        self._send_json(404, {"ok": False, "error": "Topic not found"})
                        return
                    self._send_json(200, {"ok": True, "topic": topic})
                    return
                try:
                    topic = store.add_custom_topic(
                        str(body.get("title") or ""),
                        str(body.get("summary") or ""),
                        activate=bool(body.get("activate", True)),
                    )
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                    return
                self._send_json(200, {"ok": True, "topic": topic})
                return

            self._send_json(404, {"ok": False, "error": f"Unknown path: {path}"})

    return MokuServerHandler


class MokuServer:
    """Thread-managed Moku English HTTP server."""

    def __init__(
        self,
        host: str = "0.0.0.0",
        port: int = 18790,
        data_dir: Path | None = None,
        vault_dir: Path | None = None,
        auth_token: str = "",
        llm_config: dict[str, str] | None = None,
        riffle_config: dict[str, str] | None = None,
        quiet: bool = False,
    ) -> None:
        self.host = host
        self.port = int(port)
        self.store = MokuStore(
            data_dir=Path(data_dir or REPO_ROOT / "data"),
            vault_dir=Path(vault_dir or REPO_ROOT / "vault"),
            auth_token=auth_token,
        )
        self.auth_token = auth_token
        self.llm_config = llm_config or {}
        self.riffle_config = dict(riffle_config or {})
        self.quiet = quiet
        self._server: _ReusableThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._sync_lock = threading.Lock()
        self._sync_inflight = False

    @property
    def riffle_enabled(self) -> bool:
        sources = [s.strip() for s in str(self.riffle_config.get("sources") or "").split(",") if s.strip()]
        has_url = bool(str(self.riffle_config.get("base_url") or "").strip())
        return has_url and (not sources or "riffle" in sources)

    def refresh_topics(self, activate_first: bool = False) -> dict[str, Any]:
        raw_sources = str(self.riffle_config.get("sources") or ("riffle,hn" if self.riffle_enabled else "hn"))
        sources = [s.strip().lower() for s in raw_sources.split(",") if s.strip()] or ["hn"]
        today_str = dt.date.today().isoformat()

        if "riffle" in sources and self.riffle_enabled:
            riffle_items, brief_date = fetch_riffle_topics(
                self.riffle_config,
                limit=5,
                llm_config=self.llm_config,
            )
            if riffle_items:
                current = self.store.list_topics()
                active = next((t for t in current if t.get("active")), None)
                should_activate = bool(activate_first and (active is None or active.get("source") != "custom"))
                topics = self.store.upsert_topics(riffle_items, activate_first=should_activate)
                self.store.set_meta("last_riffle_sync_date", today_str)
                if brief_date:
                    self.store.set_meta("last_riffle_brief_date", brief_date)
                return {
                    "ok": True,
                    "topics": topics,
                    "source_used": "riffle",
                    "brief_date": brief_date,
                    "fetched_count": len(riffle_items),
                    "riffle_enabled": True,
                }

        if "hn" in sources or "riffle" in sources:
            fetched = fetch_hn_topics(limit=5)
            topics = self.store.upsert_topics(fetched, activate_first=False)
            return {
                "ok": True,
                "topics": topics,
                "source_used": "hn",
                "brief_date": "",
                "fetched_count": len(fetched),
                "riffle_enabled": self.riffle_enabled,
            }

        return {
            "ok": True,
            "topics": self.store.list_topics(),
            "source_used": "builtin",
            "brief_date": "",
            "fetched_count": 0,
            "riffle_enabled": self.riffle_enabled,
        }

    def _maybe_schedule_daily_riffle_sync(self) -> None:
        if not self.riffle_enabled:
            return
        today_str = dt.date.today().isoformat()
        if self.store.get_meta("last_riffle_sync_date") == today_str:
            return
        with self._sync_lock:
            if self._sync_inflight or self.store.get_meta("last_riffle_sync_date") == today_str:
                return
            self._sync_inflight = True

        def worker() -> None:
            try:
                self.refresh_topics(activate_first=True)
            except Exception:
                pass
            finally:
                with self._sync_lock:
                    self._sync_inflight = False

        threading.Thread(target=worker, daemon=True, name="moku-riffle-daily-sync").start()

    @property
    def address(self) -> tuple[str, int]:
        if self._server is None:
            return (self.host, self.port)
        h, p = self._server.server_address[:2]
        return (str(h), int(p))

    def start(self) -> None:
        if self._server is not None:
            return
        handler = _make_handler(
            store=self.store,
            auth_token=self.auth_token,
            llm_config=self.llm_config,
            get_server_port=lambda: self.address[1],
            refresh_topics_fn=self.refresh_topics,
            maybe_daily_sync_fn=self._maybe_schedule_daily_riffle_sync,
            riffle_enabled=self.riffle_enabled,
            quiet=self.quiet,
        )
        self._server = _ReusableThreadingHTTPServer((self.host, self.port), handler)
        self._thread = threading.Thread(target=self._server.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True)
        self._thread.start()
        time.sleep(0.01)
        self._maybe_schedule_daily_riffle_sync()

    def stop(self) -> None:
        srv, thr = self._server, self._thread
        self._server, self._thread = None, None
        if srv is not None:
            try:
                srv.shutdown()
            except Exception:
                pass
            try:
                srv.server_close()
            except Exception:
                pass
        if thr is not None:
            thr.join(timeout=2.0)
        self.store.close()


def main() -> int:
    load_dotenv(REPO_ROOT / ".env")
    parser = argparse.ArgumentParser(description="Moku English self-hosted review server.")
    parser.add_argument("--host", default=os.environ.get("MOKU_HOST", "0.0.0.0"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("MOKU_PORT", "18790")))
    parser.add_argument("--data-dir", type=Path, default=Path(os.environ.get("MOKU_DATA_DIR", str(REPO_ROOT / "data"))))
    parser.add_argument("--vault-dir", type=Path, default=Path(os.environ.get("MOKU_VAULT_DIR", str(REPO_ROOT / "vault"))))
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args()

    llm_cfg = {
        "base_url": os.environ.get("LLM_BASE_URL", "https://api.modelbest.cn/v1"),
        "api_key": os.environ.get("LLM_API_KEY", ""),
        "model": os.environ.get("LLM_MODEL", "MiniCPM5-15B-A2.5B"),
    }
    riffle_cfg = resolve_riffle_config(REPO_ROOT)
    server = MokuServer(
        host=args.host,
        port=args.port,
        data_dir=args.data_dir,
        vault_dir=args.vault_dir,
        auth_token=os.environ.get("MOKU_AUTH_TOKEN", ""),
        llm_config=llm_cfg,
        riffle_config=riffle_cfg,
        quiet=args.quiet,
    )
    server.start()
    h, p = server.address
    src_mode = "riffle+hn" if server.riffle_enabled else riffle_cfg.get("sources", "hn")
    print(f"[moku-server] listening on http://{h}:{p} (LAN: http://{detect_lan_ip()}:{p})", flush=True)
    print(f"[moku-server] data={args.data_dir} vault={args.vault_dir} topics={src_mode}", flush=True)
    try:
        while True:
            time.sleep(1.0)
    except KeyboardInterrupt:
        print("\n[moku-server] stopping...", flush=True)
    finally:
        server.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
