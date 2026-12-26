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
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def _parse_date(date_str: str | None) -> dt.date | None:
    raw = str(date_str or "").strip()[:10]
    if len(raw) != 10:
        return None
    try:
        return dt.date.fromisoformat(raw)
    except ValueError:
        return None


def compute_streak_on_practice(
    last_date_str: str,
    prev_streak: int,
    today: dt.date | None = None,
) -> tuple[int, bool]:
    """Return (new_streak_days, is_new_practice_day) using true consecutive calendar days."""
    ref = today or dt.date.today()
    prev = max(0, int(prev_streak or 0))
    last = _parse_date(last_date_str)
    if last == ref:
        return (max(1, prev), False)
    if last is not None and (ref - last).days == 1:
        return (prev + 1, True)
    return (1, True)


def effective_streak_days(
    last_date_str: str,
    stored_streak: int,
    today: dt.date | None = None,
) -> int:
    """Return active consecutive streak, resetting to 0 when >= 2 calendar days elapsed."""
    streak = max(0, int(stored_streak or 0))
    if streak <= 0:
        return 0
    last = _parse_date(last_date_str)
    if last is None:
        return 0
    ref = today or dt.date.today()
    if (ref - last).days > 1:
        return 0
    return streak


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
                CREATE TABLE IF NOT EXISTS chat_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_key TEXT UNIQUE NOT NULL,
                    log_date TEXT NOT NULL,
                    mode TEXT NOT NULL,
                    topic TEXT DEFAULT '',
                    turns_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )
            # Safe idempotent migration for pre-existing SQLite DBs missing vocab columns
            cols = {
                str(r[1])
                for r in self._conn.execute("PRAGMA table_info(tips)").fetchall()
            }
            if "kind" not in cols:
                self._conn.execute("ALTER TABLE tips ADD COLUMN kind TEXT DEFAULT 'chinglish'")
            if "source_session" not in cols:
                self._conn.execute("ALTER TABLE tips ADD COLUMN source_session TEXT DEFAULT ''")
            if "archived" not in cols:
                self._conn.execute("ALTER TABLE tips ADD COLUMN archived INTEGER DEFAULT 0")
            if "archived_at" not in cols:
                self._conn.execute("ALTER TABLE tips ADD COLUMN archived_at TEXT DEFAULT ''")
            if "review_stage" not in cols:
                self._conn.execute("ALTER TABLE tips ADD COLUMN review_stage INTEGER DEFAULT 0")
            if "next_review_at" not in cols:
                self._conn.execute("ALTER TABLE tips ADD COLUMN next_review_at TEXT DEFAULT ''")
            sess_cols = {
                str(r[1])
                for r in self._conn.execute("PRAGMA table_info(sessions)").fetchall()
            }
            if "metrics_json" not in sess_cols:
                self._conn.execute("ALTER TABLE sessions ADD COLUMN metrics_json TEXT DEFAULT '{}'")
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
            if self._get_meta_locked("last_practice_at") is None:
                self._set_meta_locked("last_practice_at", "")
            if self._get_meta_locked("total_practice_days") is None:
                migrated_total = max(0, int(self._get_meta_locked("streak_days") or 0))
                self._set_meta_locked("total_practice_days", str(migrated_total))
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

    def get_meta(self, key: str) -> str | None:
        with self._lock:
            return self._get_meta_locked(key)

    def set_meta(self, key: str, value: str) -> None:
        with self._lock:
            self._set_meta_locked(key, value)
            self._conn.commit()

    def _get_meta_locked(self, key: str) -> str | None:
        row = self._conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return str(row[0]) if row is not None else None

    def _set_meta_locked(self, key: str, value: str) -> None:
        self._conn.execute(
            "INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )

    def _streak_summary_locked(self, today: dt.date | None = None) -> dict[str, Any]:
        stored_streak = max(0, int(self._get_meta_locked("streak_days") or 0))
        last_date = self._get_meta_locked("last_practice_date") or ""
        last_at = self._get_meta_locked("last_practice_at") or ""
        total_raw = self._get_meta_locked("total_practice_days")
        total_days = max(stored_streak, int(total_raw or 0)) if total_raw is not None else stored_streak
        eff_streak = effective_streak_days(last_date, stored_streak, today=today)
        return {
            "streak_days": eff_streak,
            "stored_streak_days": stored_streak,
            "total_practice_days": total_days,
            "last_practice_date": last_date,
            "last_practice_at": last_at,
        }

    def _row_to_tip(self, row: sqlite3.Row, today: dt.date | None = None) -> dict[str, Any]:
        keys = row.keys()
        kind = str(row["kind"] if "kind" in keys and row["kind"] else "chinglish")
        if kind not in ("vocab", "stuck", "chinglish"):
            kind = "chinglish"
        source_session = str(row["source_session"] if "source_session" in keys and row["source_session"] else "")
        archived = bool(row["archived"]) if "archived" in keys and row["archived"] else False
        archived_at = str(row["archived_at"] if "archived_at" in keys and row["archived_at"] else "")
        review_stage = max(0, int(row["review_stage"] if "review_stage" in keys and row["review_stage"] is not None else 0))
        next_review_at = str(row["next_review_at"] if "next_review_at" in keys and row["next_review_at"] else "").strip()
        today_str = (today or dt.date.today()).isoformat()
        raw_mastered = bool(row["mastered"])
        if archived:
            is_due = False
            eff_mastered = raw_mastered
        elif raw_mastered and not next_review_at:
            is_due = False
            eff_mastered = True
        elif next_review_at:
            is_due = today_str >= next_review_at
            eff_mastered = not is_due
        else:
            is_due = True
            eff_mastered = False
        return {
            "id": row["id"],
            "kind": kind,
            "term": row["native_way"],
            "meaning_zh": row["reason"],
            "context": row["user_said"],
            "source_session": source_session,
            "user_said": row["user_said"],
            "chinglish": row["user_said"],
            "native_way": row["native_way"],
            "native": row["native_way"],
            "reason": row["reason"],
            "tip": row["reason"],
            "review_stage": review_stage,
            "next_review_at": next_review_at,
            "is_due": is_due,
            "mastered": eff_mastered,
            "archived": archived,
            "archived_at": archived_at,
            "created_at": row["created_at"],
            "mastered_at": row["mastered_at"],
        }

    def _row_to_chat_log(self, row: sqlite3.Row) -> dict[str, Any]:
        try:
            turns = json.loads(row["turns_json"] or "[]")
            if not isinstance(turns, list):
                turns = []
        except Exception:
            turns = []
        return {
            "id": int(row["id"]),
            "session_key": str(row["session_key"]),
            "log_date": str(row["log_date"]),
            "mode": str(row["mode"]),
            "topic": str(row["topic"] or ""),
            "turns": turns,
            "created_at": str(row["created_at"]),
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

    def _sanitize_session_metrics(self, raw: Any) -> dict[str, Any]:
        if not isinstance(raw, dict) or not raw:
            return {}
        out: dict[str, Any] = {}
        try:
            out["duration_s"] = round(max(0.0, float(raw.get("duration_s") or 0.0)), 1)
        except (TypeError, ValueError):
            out["duration_s"] = 0.0
        for key in (
            "turns_count",
            "interrupted_count",
            "cards_captured",
            "vision_calls",
            "vision_ok",
            "vision_cache_hits",
            "vision_avg_ms",
        ):
            try:
                out[key] = max(0, int(raw.get(key) or 0))
            except (TypeError, ValueError):
                out[key] = 0
        models_clean: dict[str, int] = {}
        models_raw = raw.get("vision_models")
        if isinstance(models_raw, dict):
            for k, v in list(models_raw.items())[:8]:
                mk = _clean_text(str(k), max_len=64)
                if not mk:
                    continue
                try:
                    cnt = max(0, int(v))
                except (TypeError, ValueError):
                    cnt = 0
                if cnt > 0:
                    models_clean[mk] = cnt
        out["vision_models"] = models_clean
        return out

    def _row_to_session(self, row: sqlite3.Row) -> dict[str, Any]:
        keys = row.keys()
        metrics: dict[str, Any] = {}
        if "metrics_json" in keys and row["metrics_json"]:
            try:
                parsed = json.loads(str(row["metrics_json"]))
                if isinstance(parsed, dict) and parsed:
                    metrics = self._sanitize_session_metrics(parsed)
            except Exception:
                metrics = {}
        return {
            "id": row["id"],
            "mode": row["mode"],
            "summary": row["summary"],
            "review_md_path": row["review_md_path"],
            "llm_notes": row["llm_notes"],
            "streak_days": int(row["streak_days"]),
            "metrics": metrics,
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

    def _kind_label(self, kind: str) -> str:
        if kind == "vocab":
            return "生词"
        if kind == "stuck":
            return "卡壳"
        return "纠错"

    def write_notebook_md(self) -> Path:
        self.vault_dir.mkdir(parents=True, exist_ok=True)
        path = self.vault_dir / "chinglish-notebook.md"
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM tips
                ORDER BY
                    COALESCE(archived, 0) ASC,
                    mastered ASC,
                    (CASE WHEN id LIKE 'card_%' THEN 1 ELSE 0 END) ASC,
                    created_at DESC
                """
            ).fetchall()
            active_rows = [r for r in rows if not (r["archived"] if "archived" in r.keys() else 0)]
            archived_rows = [r for r in rows if (r["archived"] if "archived" in r.keys() else 0)]
            summary = self._streak_summary_locked()
            streak = summary["streak_days"]
            total_days = summary["total_practice_days"]
            lines = [
                "---",
                "tags: [moku-english, chinglish-notebook]",
                f"updated_at: {_now_iso()}",
                f"streak_days: {streak}",
                f"total_practice_days: {total_days}",
                f"total_tips: {len(rows)}",
                f"archived_tips: {len(archived_rows)}",
                "---",
                "",
                "# Moku English — 聊天生词与纠错本",
                "",
                "| 类型 | 聊天情境 / 原话 | 单词 / 地道表达 | 中文解释 | 状态 |",
                "|---|---|---|---|---|",
            ]
            today_str = dt.date.today().isoformat()
            for r in active_rows:
                keys = r.keys()
                kind = str(r["kind"] if "kind" in keys and r["kind"] else "chinglish")
                nxt_rev = str(r["next_review_at"] if "next_review_at" in keys and r["next_review_at"] else "").strip()
                stg = max(0, int(r["review_stage"] if "review_stage" in keys and r["review_stage"] is not None else 0))
                if r["mastered"] and not nxt_rev:
                    status = "已掌握"
                elif nxt_rev and today_str < nxt_rev:
                    status = f"巩固中({min(3, stg)}/3 · {nxt_rev})"
                else:
                    status = "待复习"
                lines.append(
                    f"| {self._kind_label(kind)} | {_md_cell(r['user_said'])} | **{_md_cell(r['native_way'])}** | {_md_cell(r['reason'])} | {status} |"
                )
            if archived_rows:
                lines.extend(
                    [
                        "",
                        "## 已归档",
                        "",
                        "| 类型 | 聊天情境 / 原话 | 单词 / 地道表达 | 中文解释 | 状态 |",
                        "|---|---|---|---|---|",
                    ]
                )
                for r in archived_rows:
                    keys = r.keys()
                    kind = str(r["kind"] if "kind" in keys and r["kind"] else "chinglish")
                    lines.append(
                        f"| {self._kind_label(kind)} | {_md_cell(r['user_said'])} | **{_md_cell(r['native_way'])}** | {_md_cell(r['reason'])} | 已归档 |"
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
            streak = self._streak_summary_locked()["streak_days"]
            sessions = self._conn.execute(
                "SELECT * FROM sessions WHERE created_at LIKE ? ORDER BY id ASC",
                (f"{day}%",),
            ).fetchall()
            day_tips = self._conn.execute(
                """
                SELECT * FROM tips
                WHERE (created_at LIKE ? AND id NOT LIKE 'card_%')
                   OR mastered_at LIKE ?
                ORDER BY created_at DESC LIMIT 24
                """,
                (f"{day}%", f"{day}%"),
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

            lines.extend(["## 今日新增与复习词卡", ""])
            if day_tips:
                lines.extend(
                    [
                        "| 类型 | 聊天情境 / 原话 | 单词 / 地道表达 | 中文解释 | 状态 |",
                        "|---|---|---|---|---|",
                    ]
                )
                for r in day_tips:
                    keys = r.keys()
                    kind = str(r["kind"] if "kind" in keys and r["kind"] else "chinglish")
                    status = "已掌握" if r["mastered"] else "待复习"
                    lines.append(
                        f"| {self._kind_label(kind)} | {_md_cell(r['user_said'])} | **{_md_cell(r['native_way'])}** | {_md_cell(r['reason'])} | {status} |"
                    )
            else:
                lines.append("_今日暂无新增或复习词卡_")
            lines.append("")
            tmp = path.with_suffix(".tmp")
            tmp.write_text("\n".join(lines), encoding="utf-8")
            tmp.replace(path)
        return path

    def health(self) -> dict[str, Any]:
        with self._lock:
            summary = self._streak_summary_locked()
            today_str = dt.date.today().isoformat()
            total_tips = self._conn.execute("SELECT COUNT(*) FROM tips").fetchone()[0]
            pending_tips = self._conn.execute(
                """
                SELECT COUNT(*) FROM tips
                WHERE COALESCE(archived, 0) = 0
                  AND mastered = 0
                  AND (COALESCE(next_review_at, '') = '' OR next_review_at <= ?)
                """,
                (today_str,),
            ).fetchone()[0]
            archived_tips = self._conn.execute(
                "SELECT COUNT(*) FROM tips WHERE COALESCE(archived, 0) = 1"
            ).fetchone()[0]
            sessions_count = self._conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
            return {
                "ok": True,
                "streak_days": summary["streak_days"],
                "total_practice_days": summary["total_practice_days"],
                "last_practice_date": summary["last_practice_date"],
                "last_practice_at": summary["last_practice_at"],
                "total_tips": total_tips,
                "pending_cards": pending_tips,
                "archived_cards": archived_tips,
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

        # Respect a newly activated custom or Riffle brief topic if it wasn't just served
        chosen = None
        active_row = self._conn.execute("SELECT * FROM topics WHERE active = 1 ORDER BY id DESC LIMIT 1").fetchone()
        if active_row is not None and active_row["source"] in ("custom", "riffle") and int(active_row["id"]) != last_id:
            chosen = active_row

        if chosen is None:
            recent_set = set(recent[-12:])
            pool = [r for r in all_rows if int(r["id"]) not in recent_set]
            if not pool:
                # Reset rotation window while avoiding immediate back-to-back repeat
                pool = [r for r in all_rows if int(r["id"]) != last_id] or list(all_rows)
                recent = [last_id] if last_id is not None else []
            # Favor fresh Riffle brief topics first, then custom/HN topics, with builtin spread
            riffle_pool = [r for r in pool if r["source"] == "riffle"]
            custom_hn = [r for r in pool if r["source"] in ("riffle", "custom", "hn")]
            if riffle_pool and opener_idx % 3 != 2:
                pick_pool = riffle_pool
            elif custom_hn and opener_idx % 2 == 1:
                pick_pool = custom_hn
            else:
                pick_pool = pool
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

    def get_mission(self, today: dt.date | None = None) -> dict[str, Any]:
        with self._lock:
            topic, alt_topics, opener_vibe = self._rotate_topic_locked()
            summary = self._streak_summary_locked()
            today_str = (today or dt.date.today()).isoformat()
            pending_rows = self._conn.execute(
                """
                SELECT * FROM tips
                WHERE COALESCE(archived, 0) = 0
                  AND mastered = 0
                  AND (COALESCE(next_review_at, '') = '' OR next_review_at <= ?)
                ORDER BY
                    (CASE WHEN COALESCE(next_review_at, '') != '' AND next_review_at <= ? THEN 0 ELSE 1 END) ASC,
                    (CASE WHEN id LIKE 'card_%' THEN 1 ELSE 0 END) ASC,
                    created_at DESC
                """,
                (today_str, today_str),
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
                "topic_source": topic["source"],
                "topic_url": topic["url"],
                "opener_vibe": opener_vibe,
                "alt_topics": alt_topics,
                "streak_days": summary["streak_days"],
                "total_practice_days": summary["total_practice_days"],
                "last_practice_date": summary["last_practice_date"],
                "last_practice_at": summary["last_practice_at"],
                "pending_cards": len(pending_rows),
                "review_cards": review,
            }

    def list_flashcards(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM tips
                ORDER BY
                    COALESCE(archived, 0) ASC,
                    mastered ASC,
                    (CASE WHEN id LIKE 'card_%' THEN 1 ELSE 0 END) ASC,
                    created_at DESC
                """
            ).fetchall()
            return [self._row_to_tip(r) for r in rows]

    def set_flashcard_mastered(
        self,
        card_id: str,
        mastered: bool = True,
        srs: bool = False,
        review_stage: int | None = None,
        next_review_at: str | None = None,
        today: dt.date | None = None,
    ) -> dict[str, Any] | None:
        cid = str(card_id or "").strip()
        if not cid:
            return None
        srs_intervals = (1, 3, 7)
        today_obj = today or dt.date.today()
        with self._lock:
            row = self._conn.execute("SELECT * FROM tips WHERE id = ?", (cid,)).fetchone()
            if row is None:
                return None
            if not mastered:
                self._conn.execute(
                    "UPDATE tips SET mastered = 0, mastered_at = '', review_stage = 0, next_review_at = '' WHERE id = ?",
                    (cid,),
                )
            elif srs:
                cur_stage = max(0, int(row["review_stage"] if "review_stage" in row.keys() and row["review_stage"] is not None else 0))
                if review_stage is not None:
                    new_stage = max(0, int(review_stage))
                    nxt_date = str(next_review_at or "").strip()[:16]
                elif cur_stage < len(srs_intervals):
                    new_stage = cur_stage + 1
                    nxt_date = (today_obj + dt.timedelta(days=srs_intervals[cur_stage])).isoformat()
                else:
                    new_stage = len(srs_intervals) + 1
                    nxt_date = ""
                graduated = 1 if (new_stage > len(srs_intervals) or not nxt_date) else 0
                if graduated:
                    nxt_date = ""
                self._conn.execute(
                    """
                    UPDATE tips
                    SET mastered = ?, mastered_at = ?, review_stage = ?, next_review_at = ?
                    WHERE id = ?
                    """,
                    (graduated, _now_iso(), new_stage, nxt_date, cid),
                )
            else:
                self._conn.execute(
                    """
                    UPDATE tips
                    SET mastered = 1, mastered_at = ?, review_stage = ?, next_review_at = ''
                    WHERE id = ?
                    """,
                    (_now_iso(), len(srs_intervals) + 1, cid),
                )
            self._conn.commit()
            updated = self._conn.execute("SELECT * FROM tips WHERE id = ?", (cid,)).fetchone()
            self.write_notebook_md()
            return self._row_to_tip(updated, today=today_obj)

    def set_flashcard_archived(self, card_id: str, archived: bool = True) -> dict[str, Any] | None:
        cid = str(card_id or "").strip()
        if not cid:
            return None
        with self._lock:
            row = self._conn.execute("SELECT * FROM tips WHERE id = ?", (cid,)).fetchone()
            if row is None:
                return None
            archived_int = 1 if archived else 0
            archived_at = _now_iso() if archived else ""
            self._conn.execute(
                "UPDATE tips SET archived = ?, archived_at = ? WHERE id = ?",
                (archived_int, archived_at, cid),
            )
            self._conn.commit()
            updated = self._conn.execute("SELECT * FROM tips WHERE id = ?", (cid,)).fetchone()
            self.write_notebook_md()
            return self._row_to_tip(updated)

    def update_flashcard(
        self,
        card_id: str,
        term: str | None = None,
        meaning_zh: str | None = None,
        context: str | None = None,
        kind: str | None = None,
    ) -> dict[str, Any] | None:
        cid = str(card_id or "").strip()
        if not cid:
            return None
        with self._lock:
            row = self._conn.execute("SELECT * FROM tips WHERE id = ?", (cid,)).fetchone()
            if row is None:
                return None
            new_native = _clean_text(term, max_len=160) if term is not None else str(row["native_way"])
            if not new_native:
                raise ValueError("term / native_way cannot be empty")
            new_reason = _clean_text(meaning_zh, max_len=120) if meaning_zh is not None else str(row["reason"])
            new_said = _clean_text(context, max_len=160) if context is not None else str(row["user_said"])
            cur_kind = str(row["kind"] if "kind" in row.keys() and row["kind"] else "chinglish")
            new_kind = str(kind).strip().lower() if kind is not None else cur_kind
            if new_kind not in ("vocab", "stuck", "chinglish"):
                new_kind = cur_kind
            self._conn.execute(
                "UPDATE tips SET user_said = ?, native_way = ?, reason = ?, kind = ? WHERE id = ?",
                (new_said, new_native, new_reason, new_kind, cid),
            )
            self._conn.commit()
            updated = self._conn.execute("SELECT * FROM tips WHERE id = ?", (cid,)).fetchone()
            self.write_notebook_md()
            return self._row_to_tip(updated)

    def delete_flashcard(self, card_id: str) -> bool:
        cid = str(card_id or "").strip()
        if not cid:
            return False
        with self._lock:
            cur = self._conn.execute("DELETE FROM tips WHERE id = ?", (cid,))
            deleted = cur.rowcount > 0
            if deleted:
                self._conn.commit()
                self.write_notebook_md()
            return deleted

    def read_vault_file(self, filename: str) -> str | None:
        name = str(filename or "").strip()
        if not name or "/" in name or "\\" in name or ".." in name or not name.endswith(".md"):
            return None
        vault_root = self.vault_dir.resolve()
        target = (vault_root / name).resolve()
        if target.parent != vault_root or not target.is_file():
            return None
        try:
            return target.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None

    def add_tip(
        self,
        user_said: str,
        native_way: str,
        reason: str = "",
        kind: str = "chinglish",
        source_session: str = "",
    ) -> dict[str, Any]:
        norm_kind = str(kind or "chinglish").strip().lower()
        if norm_kind not in ("vocab", "stuck", "chinglish"):
            norm_kind = "chinglish"
        said = _clean_text(user_said, max_len=160)
        native = _clean_text(native_way, max_len=160)
        why = _clean_text(reason, max_len=120)
        src_sess = _clean_text(source_session, max_len=80)
        if norm_kind in ("vocab", "stuck"):
            if not native:
                raise ValueError("term is required")
            if not said:
                said = "来自最近对话"
        elif not said or not native:
            raise ValueError("user_said and native_way are required")

        today_str = dt.date.today().isoformat()
        now = _now_iso()
        with self._lock:
            # Deduplicate identical unmastered card added in the same session or same day
            existing = self._conn.execute(
                """
                SELECT * FROM tips
                WHERE mastered = 0 AND COALESCE(kind, 'chinglish') = ? AND lower(native_way) = lower(?)
                ORDER BY created_at DESC LIMIT 1
                """,
                (norm_kind, native),
            ).fetchone()
            if existing is not None:
                ex_day = str(existing["created_at"] or "")[:10]
                ex_sess = str(existing["source_session"] or "")
                same_scope = (src_sess and ex_sess == src_sess) or (ex_day == today_str)
                if same_scope:
                    new_reason = why or str(existing["reason"] or "")
                    new_said = said if said != "来自最近对话" else str(existing["user_said"] or said)
                    new_sess = src_sess or ex_sess
                    self._conn.execute(
                        """
                        UPDATE tips
                        SET user_said = ?, reason = ?, source_session = ?
                        WHERE id = ?
                        """,
                        (new_said, new_reason, new_sess, existing["id"]),
                    )
                    self._conn.commit()
                    updated = self._conn.execute("SELECT * FROM tips WHERE id = ?", (existing["id"],)).fetchone()
                    self.write_notebook_md()
                    return self._row_to_tip(updated)

            tip_id = f"{norm_kind}_{int(time.time() * 1000)}" if norm_kind in ("vocab", "stuck") else f"tip_{int(time.time() * 1000)}"
            while self._conn.execute("SELECT 1 FROM tips WHERE id = ?", (tip_id,)).fetchone():
                tip_id += "x"
            default_why = "来自最近对话" if norm_kind in ("vocab", "stuck") else "来自日常对话纠错"
            self._conn.execute(
                """
                INSERT INTO tips (id, user_said, native_way, reason, mastered, created_at, kind, source_session)
                VALUES (?, ?, ?, ?, 0, ?, ?, ?)
                """,
                (tip_id, said, native, why or default_why, now, norm_kind, src_sess),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM tips WHERE id = ?", (tip_id,)).fetchone()
            self.write_notebook_md()
            return self._row_to_tip(row)

    def add_vocab_card(
        self,
        term: str,
        meaning_zh: str,
        context: str = "",
        kind: str = "vocab",
        source_session: str = "",
    ) -> dict[str, Any]:
        norm_kind = str(kind or "vocab").strip().lower()
        if norm_kind not in ("vocab", "stuck", "chinglish"):
            norm_kind = "vocab"
        clean_term = _clean_text(term, max_len=100)
        clean_meaning = _clean_text(meaning_zh, max_len=120)
        if not clean_term:
            raise ValueError("term is required")
        if not clean_meaning:
            raise ValueError("meaning_zh is required")
        clean_ctx = _clean_text(context, max_len=160) or "来自最近对话"
        return self.add_tip(
            user_said=clean_ctx,
            native_way=clean_term,
            reason=clean_meaning,
            kind=norm_kind,
            source_session=source_session,
        )

    def save_chat_log(
        self,
        session_key: str,
        mode: str,
        turns: list[dict[str, Any]],
        topic: str = "",
        log_date: str | None = None,
    ) -> dict[str, Any]:
        clean_key = _clean_text(session_key, max_len=80)
        if not clean_key:
            raise ValueError("session_key is required")
        clean_mode = str(mode or "audio").strip().lower()
        if clean_mode not in ("audio", "omni"):
            clean_mode = "audio"
        day = _clean_text(log_date, max_len=16) or dt.date.today().isoformat()
        clean_topic = _clean_text(topic, max_len=160)
        sanitized: list[dict[str, Any]] = []
        for t in (turns or [])[:200]:
            if not isinstance(t, dict):
                continue
            txt = _clean_text(t.get("text"), max_len=420)
            if not txt:
                continue
            try:
                gap_s = round(max(0.0, float(t.get("gap_s") or 0.0)), 1)
            except (TypeError, ValueError):
                gap_s = 0.0
            sanitized.append(
                {
                    "ts": _clean_text(t.get("ts"), max_len=40) or _now_iso(),
                    "speaker": _clean_text(t.get("speaker") or "moku", max_len=24).lower(),
                    "text": txt,
                    "gap_s": gap_s,
                    "interrupted": bool(t.get("interrupted", False)),
                }
            )
        turns_json = json.dumps(sanitized, ensure_ascii=False)
        now = _now_iso()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO chat_logs (session_key, log_date, mode, topic, turns_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(session_key) DO UPDATE SET
                    mode = excluded.mode,
                    topic = CASE WHEN excluded.topic != '' THEN excluded.topic ELSE chat_logs.topic END,
                    turns_json = excluded.turns_json
                """,
                (clean_key, day, clean_mode, clean_topic, turns_json, now),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM chat_logs WHERE session_key = ?", (clean_key,)).fetchone()
            return self._row_to_chat_log(row)

    def query_chat_logs(self, days: int = 7, limit: int = 8, query: str = "") -> list[dict[str, Any]]:
        days_n = max(1, min(365, int(days or 7)))
        limit_n = max(1, min(50, int(limit or 8)))
        q = str(query or "").strip().lower()
        cutoff = (dt.date.today() - dt.timedelta(days=days_n - 1)).isoformat()
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM chat_logs WHERE log_date >= ? ORDER BY log_date DESC, id DESC",
                (cutoff,),
            ).fetchall()
            out: list[dict[str, Any]] = []
            for r in rows:
                entry = self._row_to_chat_log(r)
                if q:
                    in_topic = q in entry["topic"].lower()
                    matched_turns = [t for t in entry["turns"] if q in str(t.get("text") or "").lower()]
                    if not in_topic and not matched_turns:
                        continue
                    if matched_turns:
                        entry["matched_turns"] = matched_turns[:4]
                out.append(entry)
                if len(out) >= limit_n:
                    break
            return out

    def finish_session(
        self,
        summary: str,
        mode: str = "audio",
        practice_date: str | None = None,
        metrics: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        clean_summary = _clean_text(summary, max_len=280)
        if not clean_summary:
            raise ValueError("summary is required")
        clean_mode = str(mode or "audio").strip().lower()
        if clean_mode not in ("audio", "omni"):
            clean_mode = "audio"
        clean_metrics = self._sanitize_session_metrics(metrics)
        metrics_json = json.dumps(clean_metrics, ensure_ascii=False) if clean_metrics else "{}"

        today_obj = _parse_date(practice_date) or dt.date.today()
        today_str = today_obj.isoformat()
        now = _now_iso()
        with self._lock:
            stored_streak = max(0, int(self._get_meta_locked("streak_days") or 0))
            last_date = self._get_meta_locked("last_practice_date") or ""
            total_raw = self._get_meta_locked("total_practice_days")
            total_days = max(stored_streak, int(total_raw or 0)) if total_raw is not None else stored_streak

            streak, is_new_day = compute_streak_on_practice(last_date, stored_streak, today=today_obj)
            if is_new_day:
                total_days += 1
                self._set_meta_locked("streak_days", str(streak))
                self._set_meta_locked("total_practice_days", str(total_days))
                self._set_meta_locked("last_practice_date", today_str)
            self._set_meta_locked("last_practice_at", now)
            cur = self._conn.execute(
                """
                INSERT INTO sessions (mode, summary, review_md_path, llm_notes, streak_days, metrics_json, created_at)
                VALUES (?, ?, '', '', ?, ?, ?)
                """,
                (clean_mode, clean_summary, streak, metrics_json, now),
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
            out = self._row_to_session(row)
            out["total_practice_days"] = total_days
            out["last_practice_date"] = today_str
            out["last_practice_at"] = now
            return out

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
            summary = self._streak_summary_locked()
            sessions = [
                self._row_to_session(r)
                for r in self._conn.execute("SELECT * FROM sessions ORDER BY id DESC LIMIT 30").fetchall()
            ]
            tips = [
                self._row_to_tip(r)
                for r in self._conn.execute(
                    """
                    SELECT * FROM tips
                    ORDER BY
                        COALESCE(archived, 0) ASC,
                        mastered ASC,
                        (CASE WHEN id LIKE 'card_%' THEN 1 ELSE 0 END) ASC,
                        created_at DESC
                    """
                ).fetchall()
            ]
            vault_files = sorted(p.name for p in self.vault_dir.glob("*.md"))
            archived_count = sum(1 for t in tips if t.get("archived"))
            active_tips = [t for t in tips if not t.get("archived")]
            mastered_count = sum(1 for t in active_tips if t["mastered"])
            return {
                "ok": True,
                "streak_days": summary["streak_days"],
                "total_practice_days": summary["total_practice_days"],
                "last_practice_date": summary["last_practice_date"],
                "last_practice_at": summary["last_practice_at"],
                "sessions_count": len(sessions),
                "mastered_count": mastered_count,
                "pending_count": len(active_tips) - mastered_count,
                "archived_count": archived_count,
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
                    INSERT INTO topics (title, summary, url, source, active, created_at)
                    VALUES (?, ?, ?, ?, 0, ?)
                    ON CONFLICT(title) DO UPDATE SET
                        summary = CASE WHEN excluded.summary != '' THEN excluded.summary ELSE topics.summary END,
                        url = CASE WHEN excluded.url != '' THEN excluded.url ELSE topics.url END,
                        source = CASE WHEN topics.source = 'custom' THEN topics.source ELSE excluded.source END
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
