#!/usr/bin/env python3
"""SQLite store and Obsidian Markdown exporter for Moku English Server."""
from __future__ import annotations

import datetime as dt
import json
import re
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from topics import FALLBACK_TOPICS, OPENER_VIBES

SEED_TIPS: tuple[dict[str, str], ...] = (
    {
        "id": "card_01",
        "user_said": "I am very busy today.",
        "native_way": "I'm swamped today.",
        "reason": "形容忙到喘不过气，比 very busy 更地道",
    },
    {
        "id": "card_02",
        "user_said": "I will return your message later.",
        "native_way": "I'll get back to you soon.",
        "reason": "职场回消息高频句，自然又礼貌",
    },
    {
        "id": "card_03",
        "user_said": "Open the light, please.",
        "native_way": "Turn on the light.",
        "reason": "电器开关用 turn on/off，不用 open/close",
    },
    {
        "id": "card_04",
        "user_said": "My English is very poor.",
        "native_way": "My English is a bit rusty.",
        "reason": "表示生疏了用 rusty，听起来更轻松",
    },
    {
        "id": "card_05",
        "user_said": "Let's discuss about this.",
        "native_way": "Let's talk this through.",
        "reason": "discuss 不加 about；talk through 更有沟通感",
    },
    {
        "id": "card_06",
        "user_said": "I very like this idea.",
        "native_way": "I'm really into this idea.",
        "reason": "英文里 very 不能直接修饰动词 like",
    },
    {
        "id": "card_07",
        "user_said": "Can you repeat it again?",
        "native_way": "Could you say that again?",
        "reason": "repeat 本身就含 again，日常口语更爱用 say that again",
    },
    {
        "id": "card_08",
        "user_said": "I go to bed very late yesterday.",
        "native_way": "I stayed up late last night.",
        "reason": "熬夜用 stay up late，且昨晚用 last night",
    },
)

_WS_RE = re.compile(r"\s+")


def _clean_text(text: str | None, max_len: int = 240) -> str:
    s = _WS_RE.sub(" ", str(text or "")).strip()
    if len(s) <= max_len:
        return s
    return s[: max(0, max_len - 3)].rstrip() + "..."


def _md_cell(text: str) -> str:
    return (text or "").replace("|", "\\|").replace("\n", " ").strip()


def _now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


class MokuStore:
    """Thread-safe SQLite storage with automatic Obsidian Markdown vault export."""

    def __init__(self, data_dir: Path, vault_dir: Path, auth_token: str = "") -> None:
        self.data_dir = Path(data_dir)
        self.vault_dir = Path(vault_dir)
        self.auth_token = auth_token
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.vault_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.data_dir / "moku_english.sqlite3"
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()
        self._seed_if_empty()

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except Exception:
                pass

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS tips (
                    id TEXT PRIMARY KEY,
                    user_said TEXT NOT NULL,
                    native_way TEXT NOT NULL,
                    reason TEXT DEFAULT '',
                    mastered INTEGER DEFAULT 0,
                    created_at TEXT NOT NULL,
                    mastered_at TEXT DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS sessions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    mode TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    review_md_path TEXT DEFAULT '',
                    llm_notes TEXT DEFAULT '',
                    streak_days INTEGER NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS topics (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT UNIQUE NOT NULL,
                    summary TEXT DEFAULT '',
                    url TEXT DEFAULT '',
                    source TEXT DEFAULT 'custom',
                    active INTEGER DEFAULT 0,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                """
            )
            self._conn.commit()

    def _seed_if_empty(self) -> None:
        now = _now_iso()
        with self._lock:
            tip_count = self._conn.execute("SELECT COUNT(*) FROM tips").fetchone()[0]
            if tip_count == 0:
                for row in SEED_TIPS:
                    self._conn.execute(
                        """
                        INSERT OR IGNORE INTO tips (id, user_said, native_way, reason, mastered, created_at)
                        VALUES (?, ?, ?, ?, 0, ?)
                        """,
                        (row["id"], row["user_said"], row["native_way"], row["reason"], now),
                    )
            self._ensure_builtin_topics_locked(now)
            if self._get_meta_locked("streak_days") is None:
                self._set_meta_locked("streak_days", "0")
            if self._get_meta_locked("last_practice_date") is None:
                self._set_meta_locked("last_practice_date", "")
            self._conn.commit()
            self.write_notebook_md()

    def _ensure_builtin_topics_locked(self, now: str | None = None) -> None:
        ts = now or _now_iso()
        has_active = self._conn.execute("SELECT 1 FROM topics WHERE active = 1 LIMIT 1").fetchone() is not None
        for idx, item in enumerate(FALLBACK_TOPICS):
            self._conn.execute(
                """
                INSERT OR IGNORE INTO topics (title, summary, url, source, active, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (item["title"], item["summary"], item["url"], item["source"], 1 if (not has_active and idx == 0) else 0, ts),
            )

    def _get_meta_locked(self, key: str) -> str | None:
        row = self._conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return str(row[0]) if row is not None else None

    def _set_meta_locked(self, key: str, value: str) -> None:
        self._conn.execute(
            "INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )

    def _row_to_tip(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "user_said": row["user_said"],
            "chinglish": row["user_said"],
            "native_way": row["native_way"],
            "native": row["native_way"],
            "reason": row["reason"],
            "tip": row["reason"],
            "mastered": bool(row["mastered"]),
            "created_at": row["created_at"],
            "mastered_at": row["mastered_at"],
        }

    def _row_to_topic(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "title": row["title"],
            "summary": row["summary"],
            "url": row["url"],
            "source": row["source"],
            "active": bool(row["active"]),
            "created_at": row["created_at"],
        }

    def _row_to_session(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "mode": row["mode"],
            "summary": row["summary"],
            "review_md_path": row["review_md_path"],
            "llm_notes": row["llm_notes"],
            "streak_days": int(row["streak_days"]),
            "created_at": row["created_at"],
        }

    def _active_topic_locked(self) -> dict[str, Any]:
        row = self._conn.execute("SELECT * FROM topics WHERE active = 1 ORDER BY id DESC LIMIT 1").fetchone()
        if row is None:
            row = self._conn.execute("SELECT * FROM topics ORDER BY id ASC LIMIT 1").fetchone()
        if row is None:
            return {
                "id": 0,
                "title": FALLBACK_TOPICS[0]["title"],
                "summary": FALLBACK_TOPICS[0]["summary"],
                "url": "",
                "source": "builtin",
                "active": True,
                "created_at": _now_iso(),
            }
        return self._row_to_topic(row)

    def write_notebook_md(self) -> Path:
        self.vault_dir.mkdir(parents=True, exist_ok=True)
        path = self.vault_dir / "chinglish-notebook.md"
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM tips ORDER BY mastered ASC, created_at DESC"
            ).fetchall()
            streak = int(self._get_meta_locked("streak_days") or 0)
            lines = [
                "---",
                "tags: [moku-english, chinglish-notebook]",
                f"updated_at: {_now_iso()}",
                f"streak_days: {streak}",
                f"total_tips: {len(rows)}",
                "---",
                "",
                "# Moku English — 中式英语纠错本",
                "",
                "| 你说的 (Chinglish) | 地道表达 (Native) | 解析 | 状态 |",
                "|---|---|---|---|",
            ]
            for r in rows:
                status = "已掌握" if r["mastered"] else "待复习"
                lines.append(
                    f"| {_md_cell(r['user_said'])} | **{_md_cell(r['native_way'])}** | {_md_cell(r['reason'])} | {status} |"
                )
            lines.append("")
            tmp = path.with_suffix(".tmp")
            tmp.write_text("\n".join(lines), encoding="utf-8")
            tmp.replace(path)
        return path

    def write_daily_review_md(
        self,
        date_str: str | None = None,
        latest_mode: str = "audio",
    ) -> Path:
        day = date_str or dt.date.today().isoformat()
        self.vault_dir.mkdir(parents=True, exist_ok=True)
        path = self.vault_dir / f"{day}-moku-english.md"
        with self._lock:
            streak = int(self._get_meta_locked("streak_days") or 0)
            sessions = self._conn.execute(
                "SELECT * FROM sessions WHERE created_at LIKE ? ORDER BY id ASC",
                (f"{day}%",),
            ).fetchall()
            recent_tips = self._conn.execute(
                "SELECT * FROM tips ORDER BY created_at DESC LIMIT 12"
            ).fetchall()
            topic = self._active_topic_locked()
            lines = [
                "---",
                f"date: {day}",
                "tags: [moku-english, english-practice]",
                f"streak: {streak}",
                f"mode: {latest_mode}",
                "---",
                "",
                f"# Moku English 复盘 — {day}",
                "",
                f"- **魂火连胜**：{streak} 天",
                f"- **今日话题**：{topic['title']}",
                f"- **本日对话次数**：{len(sessions)}",
                "",
                "## 对话记录",
                "",
            ]
            if sessions:
                for s in sessions:
                    lines.append(f"### Session #{s['id']}（`{s['mode']}` · {s['created_at']}）")
                    lines.append("")
                    lines.append(s["summary"])
                    if s["llm_notes"]:
                        lines.append("")
                        lines.append("#### 复盘建议")
                        lines.append("")
                        lines.append(s["llm_notes"])
                    lines.append("")
            else:
                lines.append("_暂无今日会话记录_")
                lines.append("")

            lines.extend(
                [
                    "## 最近纠错表达",
                    "",
                    "| 你说的 (Chinglish) | 地道表达 (Native) | 解析 | 状态 |",
                    "|---|---|---|---|",
                ]
            )
            for r in recent_tips:
                status = "已掌握" if r["mastered"] else "待复习"
                lines.append(
                    f"| {_md_cell(r['user_said'])} | **{_md_cell(r['native_way'])}** | {_md_cell(r['reason'])} | {status} |"
                )
            lines.append("")
            tmp = path.with_suffix(".tmp")
            tmp.write_text("\n".join(lines), encoding="utf-8")
            tmp.replace(path)
        return path

    def health(self) -> dict[str, Any]:
        with self._lock:
            streak = int(self._get_meta_locked("streak_days") or 0)
            total_tips = self._conn.execute("SELECT COUNT(*) FROM tips").fetchone()[0]
            pending_tips = self._conn.execute("SELECT COUNT(*) FROM tips WHERE mastered = 0").fetchone()[0]
            sessions_count = self._conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
            return {
                "ok": True,
                "streak_days": streak,
                "total_tips": total_tips,
                "pending_cards": pending_tips,
                "sessions_count": sessions_count,
            }

    def _rotate_topic_locked(self) -> tuple[dict[str, Any], list[str], str]:
        all_rows = self._conn.execute("SELECT * FROM topics ORDER BY id ASC").fetchall()
        if not all_rows:
            fallback = {
                "id": 0,
                "title": FALLBACK_TOPICS[0]["title"],
                "summary": FALLBACK_TOPICS[0]["summary"],
                "url": "",
                "source": "builtin",
                "active": True,
                "created_at": _now_iso(),
            }
            return fallback, [], OPENER_VIBES[0]

        recent_raw = self._get_meta_locked("recent_topic_ids") or "[]"
        try:
            recent = [int(x) for x in json.loads(recent_raw) if isinstance(x, (int, float, str))]
        except Exception:
            recent = []
        last_id = recent[-1] if recent else None
        opener_idx = int(self._get_meta_locked("opener_idx") or 0)

        # Respect a newly activated custom topic if it wasn't just served
        chosen = None
        active_row = self._conn.execute("SELECT * FROM topics WHERE active = 1 ORDER BY id DESC LIMIT 1").fetchone()
        if active_row is not None and active_row["source"] == "custom" and int(active_row["id"]) != last_id:
            chosen = active_row

        if chosen is None:
            recent_set = set(recent[-12:])
            pool = [r for r in all_rows if int(r["id"]) not in recent_set]
            if not pool:
                # Reset rotation window while avoiding immediate back-to-back repeat
                pool = [r for r in all_rows if int(r["id"]) != last_id] or list(all_rows)
                recent = [last_id] if last_id is not None else []
            # Favor custom & HN topics softly, then deterministic spread across builtins
            custom_hn = [r for r in pool if r["source"] in ("custom", "hn")]
            pick_pool = custom_hn if (custom_hn and opener_idx % 2 == 1) else pool
            chosen = pick_pool[opener_idx % len(pick_pool)]

        chosen_id = int(chosen["id"])
        self._conn.execute("UPDATE topics SET active = 0")
        self._conn.execute("UPDATE topics SET active = 1 WHERE id = ?", (chosen_id,))
        recent.append(chosen_id)
        self._set_meta_locked("recent_topic_ids", json.dumps(recent[-16:]))
        vibe = OPENER_VIBES[opener_idx % len(OPENER_VIBES)]
        self._set_meta_locked("opener_idx", str(opener_idx + 1))
        self._conn.commit()

        alt_titles = [
            str(r["title"])
            for r in all_rows
            if int(r["id"]) != chosen_id
        ]
        alts = [alt_titles[(opener_idx + k) % len(alt_titles)] for k in range(min(2, len(alt_titles)))]
        return self._row_to_topic(chosen), alts, vibe

    def get_mission(self) -> dict[str, Any]:
        with self._lock:
            topic, alt_topics, opener_vibe = self._rotate_topic_locked()
            streak = int(self._get_meta_locked("streak_days") or 0)
            pending_rows = self._conn.execute(
                "SELECT * FROM tips WHERE mastered = 0 ORDER BY created_at DESC"
            ).fetchall()
            review = [
                {
                    "id": r["id"],
                    "user_said": r["user_said"],
                    "native_way": r["native_way"],
                }
                for r in pending_rows[:3]
            ]
            return {
                "ok": True,
                "topic": topic["title"],
                "topic_summary": topic["summary"],
                "opener_vibe": opener_vibe,
                "alt_topics": alt_topics,
                "streak_days": streak,
                "pending_cards": len(pending_rows),
                "review_cards": review,
            }

    def list_flashcards(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM tips ORDER BY mastered ASC, created_at DESC"
            ).fetchall()
            return [self._row_to_tip(r) for r in rows]

    def set_flashcard_mastered(self, card_id: str, mastered: bool = True) -> dict[str, Any] | None:
        cid = str(card_id or "").strip()
        if not cid:
            return None
        with self._lock:
            row = self._conn.execute("SELECT * FROM tips WHERE id = ?", (cid,)).fetchone()
            if row is None:
                return None
            mastered_int = 1 if mastered else 0
            mastered_at = _now_iso() if mastered else ""
            self._conn.execute(
                "UPDATE tips SET mastered = ?, mastered_at = ? WHERE id = ?",
                (mastered_int, mastered_at, cid),
            )
            self._conn.commit()
            updated = self._conn.execute("SELECT * FROM tips WHERE id = ?", (cid,)).fetchone()
            self.write_notebook_md()
            return self._row_to_tip(updated)

    def add_tip(self, user_said: str, native_way: str, reason: str = "") -> dict[str, Any]:
        said = _clean_text(user_said, max_len=160)
        native = _clean_text(native_way, max_len=160)
        why = _clean_text(reason, max_len=120)
        if not said or not native:
            raise ValueError("user_said and native_way are required")
        tip_id = f"tip_{int(time.time() * 1000)}"
        now = _now_iso()
        with self._lock:
            # Ensure unique id even within the same millisecond
            while self._conn.execute("SELECT 1 FROM tips WHERE id = ?", (tip_id,)).fetchone():
                tip_id += "x"
            self._conn.execute(
                """
                INSERT INTO tips (id, user_said, native_way, reason, mastered, created_at)
                VALUES (?, ?, ?, ?, 0, ?)
                """,
                (tip_id, said, native, why or "来自日常对话纠错", now),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM tips WHERE id = ?", (tip_id,)).fetchone()
            self.write_notebook_md()
            return self._row_to_tip(row)

    def finish_session(self, summary: str, mode: str = "audio") -> dict[str, Any]:
        clean_summary = _clean_text(summary, max_len=280)
        if not clean_summary:
            raise ValueError("summary is required")
        clean_mode = str(mode or "audio").strip().lower()
        if clean_mode not in ("audio", "omni"):
            clean_mode = "audio"

        today_str = dt.date.today().isoformat()
        now = _now_iso()
        with self._lock:
            streak = int(self._get_meta_locked("streak_days") or 0)
            last_date = self._get_meta_locked("last_practice_date") or ""
            if last_date != today_str:
                streak += 1
                self._set_meta_locked("streak_days", str(streak))
                self._set_meta_locked("last_practice_date", today_str)
            cur = self._conn.execute(
                """
                INSERT INTO sessions (mode, summary, review_md_path, llm_notes, streak_days, created_at)
                VALUES (?, ?, '', '', ?, ?)
                """,
                (clean_mode, clean_summary, streak, now),
            )
            session_id = int(cur.lastrowid)
            self._conn.commit()
            md_path = self.write_daily_review_md(date_str=today_str, latest_mode=clean_mode)
            self._conn.execute(
                "UPDATE sessions SET review_md_path = ? WHERE id = ?",
                (str(md_path), session_id),
            )
            self._conn.commit()
            self.write_notebook_md()
            row = self._conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
            return self._row_to_session(row)

    def update_session_llm_notes(self, session_id: int, llm_notes: str) -> None:
        if not llm_notes:
            return
        with self._lock:
            row = self._conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
            if row is None:
                return
            self._conn.execute("UPDATE sessions SET llm_notes = ? WHERE id = ?", (llm_notes.strip(), session_id))
            self._conn.commit()
            day = str(row["created_at"])[:10]
            self.write_daily_review_md(date_str=day, latest_mode=str(row["mode"]))

    def list_reviews(self) -> dict[str, Any]:
        with self._lock:
            streak = int(self._get_meta_locked("streak_days") or 0)
            last_date = self._get_meta_locked("last_practice_date") or ""
            sessions = [
                self._row_to_session(r)
                for r in self._conn.execute("SELECT * FROM sessions ORDER BY id DESC LIMIT 30").fetchall()
            ]
            tips = [
                self._row_to_tip(r)
                for r in self._conn.execute("SELECT * FROM tips ORDER BY mastered ASC, created_at DESC").fetchall()
            ]
            vault_files = sorted(p.name for p in self.vault_dir.glob("*.md"))
            mastered_count = sum(1 for t in tips if t["mastered"])
            return {
                "ok": True,
                "streak_days": streak,
                "last_practice_date": last_date,
                "sessions_count": len(sessions),
                "mastered_count": mastered_count,
                "pending_count": len(tips) - mastered_count,
                "sessions": sessions,
                "tips": tips,
                "vault_files": vault_files,
            }

    def list_topics(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM topics ORDER BY active DESC, id DESC").fetchall()
            return [self._row_to_topic(r) for r in rows]

    def upsert_topics(self, items: list[dict[str, Any]], activate_first: bool = False) -> list[dict[str, Any]]:
        now = _now_iso()
        with self._lock:
            inserted_first_id: int | None = None
            for item in items:
                title = _clean_text(item.get("title"), max_len=140)
                if not title:
                    continue
                summary = _clean_text(item.get("summary"), max_len=180)
                url = str(item.get("url") or "").strip()[:300]
                source = _clean_text(item.get("source") or "hn", max_len=24)
                self._conn.execute(
                    """
                    INSERT OR IGNORE INTO topics (title, summary, url, source, active, created_at)
                    VALUES (?, ?, ?, ?, 0, ?)
                    """,
                    (title, summary, url, source, now),
                )
                if inserted_first_id is None:
                    row = self._conn.execute("SELECT id FROM topics WHERE title = ?", (title,)).fetchone()
                    if row:
                        inserted_first_id = int(row[0])
            if activate_first and inserted_first_id is not None:
                self._conn.execute("UPDATE topics SET active = 0")
                self._conn.execute("UPDATE topics SET active = 1 WHERE id = ?", (inserted_first_id,))
            self._conn.commit()
            return self.list_topics()

    def add_custom_topic(self, title: str, summary: str = "", activate: bool = True) -> dict[str, Any]:
        clean_title = _clean_text(title, max_len=140)
        if not clean_title:
            raise ValueError("title is required")
        clean_summary = _clean_text(summary, max_len=180)
        now = _now_iso()
        with self._lock:
            if activate:
                self._conn.execute("UPDATE topics SET active = 0")
            self._conn.execute(
                """
                INSERT INTO topics (title, summary, url, source, active, created_at)
                VALUES (?, ?, '', 'custom', ?, ?)
                ON CONFLICT(title) DO UPDATE SET
                    summary = CASE WHEN excluded.summary != '' THEN excluded.summary ELSE topics.summary END,
                    active = excluded.active
                """,
                (clean_title, clean_summary, 1 if activate else 0, now),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM topics WHERE title = ?", (clean_title,)).fetchone()
            return self._row_to_topic(row)

    def activate_topic(self, topic_id: int) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM topics WHERE id = ?", (int(topic_id),)).fetchone()
            if row is None:
                return None
            self._conn.execute("UPDATE topics SET active = 0")
            self._conn.execute("UPDATE topics SET active = 1 WHERE id = ?", (int(topic_id),))
            self._conn.commit()
            updated = self._conn.execute("SELECT * FROM topics WHERE id = ?", (int(topic_id),)).fetchone()
            return self._row_to_topic(updated)
