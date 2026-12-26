#!/usr/bin/env python3
"""Thread-safe runtime state for Moku English device app and local bridge."""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any

VALID_MOODS = (
    "angry",
    "blush",
    "cheer",
    "cry",
    "happy",
    "hug",
    "melt",
    "ok",
    "sleepy",
    "sorry",
    "thanks",
)

EXTENDED_3D_MOODS = (
    "confused",
    "curious",
    "dizzy",
    "flame_up",
    "listening",
    "speaking",
    "working",
)

ALL_MOODS = VALID_MOODS + EXTENDED_3D_MOODS

VALID_MODES = ("desk", "flashcard", "session")
VALID_SPEEDS = ("slow", "normal", "fast")
SPEED_LABELS = {
    "slow": "慢速",
    "normal": "正常",
    "fast": "地道",
}
SPEED_TAGS = {
    "slow": "0.8x",
    "normal": "1.0x",
    "fast": "1.2x",
}
SPEED_DESCS = {
    "slow": "慢速清晰，句间停顿，适合精听",
    "normal": "自然轻松的日常口语节奏",
    "fast": "偏快母语者节奏，适合进阶挑战",
}
SPEED_LIVE_INSTRUCTIONS = {
    "slow": "Speaking pace is now SLOW (0.8x). From this reply onward, speak noticeably slower, very clearly, with brief pauses between phrases and simple everyday words.",
    "normal": "Speaking pace is now NORMAL (1.0x). From this reply onward, speak at a natural, relaxed everyday conversational pace.",
    "fast": "Speaking pace is now FAST (1.2x). From this reply onward, speak briskly and naturally like a native friend in casual conversation.",
}

DEFAULT_MOOD_PHRASES = {
    "angry": "No Chinese! Try EN",
    "blush": "Aww, thanks!",
    "cheer": "Nailed it! +1 Flame",
    "confused": "Wait, say that again?",
    "cry": "Oops, try again?",
    "curious": "Ooh! What's that?",
    "dizzy": "Whoa, too fast!",
    "flame_up": "Streak UP! Keep blazing!",
    "happy": "Nice! Tell me more",
    "hug": "Hey! Ready to chat?",
    "listening": "I'm all ears!",
    "melt": "Feed me English!",
    "ok": "Got it! Well said",
    "sleepy": "Waking up...",
    "sorry": 'Try: "I\'m swamped"',
    "speaking": "Coffee sounds great today!",
    "thanks": "Great talk today!",
    "working": "Taking notes...",
}

DEFAULT_TOPICS = (
    "Grab the weirdest thing on your desk and sell it to me in 15 seconds!",
    "Coffee vs. tea vs. sheer willpower: what runs your morning?",
    "Would you rather have a 4-day work week or work from anywhere forever?",
    "Quick roleplay: you're ordering food at a noisy cafe in New York!",
    "What tiny annoyance today nearly broke your patience?",
    "If you won a free weekend flight tomorrow, where are you landing?",
    "Unpopular opinion: what overrated food or movie do you dislike?",
    "Show Moku your mug or keyboard and tell its backstory.",
    "Are you an early bird or a certified night owl?",
    "If AI handled one boring chore forever, which one goes first?",
    "Quick debate: physical books, e-readers, or audiobooks?",
    "Explain what you do for work as if Moku were a curious 10-year-old!",
)
DEFAULT_TOPIC = DEFAULT_TOPICS[0]
OPENER_VIBES = ("curious_friend", "playful_tease", "quick_story", "hot_take", "mini_roleplay", "show_and_tell")
SRS_INTERVALS_DAYS: tuple[int, ...] = (1, 3, 7)


def compute_next_srs(current_stage: int, today: dt.date | None = None) -> tuple[int, str, int]:
    """Advance lightweight 3-stage SRS (+1d -> +3d -> +7d -> graduated).

    Returns (new_stage, next_review_at_iso_date, interval_days).
    When graduated (new_stage > len(SRS_INTERVALS_DAYS)), next_review_at is "" and interval_days is 0.
    """
    st = max(0, int(current_stage or 0))
    ref = today or dt.date.today()
    if st < len(SRS_INTERVALS_DAYS):
        interval = SRS_INTERVALS_DAYS[st]
        next_date = (ref + dt.timedelta(days=interval)).isoformat()
        return (st + 1, next_date, interval)
    return (len(SRS_INTERVALS_DAYS) + 1, "", 0)

DEFAULT_FLASHCARDS = (
    {
        "id": "card_01",
        "chinglish": "I am very busy today.",
        "native": "I'm swamped today.",
        "tip": "形容忙到喘不过气，比 very busy 更地道",
    },
    {
        "id": "card_02",
        "chinglish": "I will return your message later.",
        "native": "I'll get back to you soon.",
        "tip": "职场回消息高频句，自然又礼貌",
    },
    {
        "id": "card_03",
        "chinglish": "Open the light, please.",
        "native": "Turn on the light.",
        "tip": "电器开关用 turn on/off，不用 open/close",
    },
    {
        "id": "card_04",
        "chinglish": "My English is very poor.",
        "native": "My English is a bit rusty.",
        "tip": "表示生疏了用 rusty，听起来更轻松",
    },
    {
        "id": "card_05",
        "chinglish": "Let's discuss about this.",
        "native": "Let's talk this through.",
        "tip": "discuss 不加 about；talk through 更有沟通感",
    },
    {
        "id": "card_06",
        "chinglish": "I very like this idea.",
        "native": "I'm really into this idea.",
        "tip": "英文里 very 不能直接修饰动词 like",
    },
    {
        "id": "card_07",
        "chinglish": "Can you repeat it again?",
        "native": "Could you say that again?",
        "tip": "repeat 本身就含 again，日常口语更爱用 say that again",
    },
    {
        "id": "card_08",
        "chinglish": "I go to bed very late yesterday.",
        "native": "I stayed up late last night.",
        "tip": "熬夜用 stay up late，且昨晚用 last night",
    },
)

_WHITESPACE_RE = re.compile(r"\s+")


def normalize_phrase(text: str | None, max_len: int = 260) -> str:
    if text is None:
        return ""
    cleaned = _WHITESPACE_RE.sub(" ", str(text)).strip()
    if len(cleaned) <= max_len:
        return cleaned
    return cleaned[: max(0, max_len - 3)].rstrip() + "..."


def normalize_mood(mood: str) -> str:
    key = str(mood or "").strip().lower()
    if key == "idle":
        key = "ok"
    if key not in ALL_MOODS:
        raise ValueError(f"Unsupported mood: {mood!r}")
    return key


def _parse_date(date_str: str | None) -> dt.date | None:
    raw = str(date_str or "").strip()[:10]
    if len(raw) != 10:
        return None
    try:
        return dt.date.fromisoformat(raw)
    except ValueError:
        return None


def _parse_iso_dt(ts: str | None) -> dt.datetime | None:
    raw = str(ts or "").strip()
    if not raw:
        return None
    try:
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        parsed = dt.datetime.fromisoformat(raw)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.datetime.now().astimezone().tzinfo)
        return parsed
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
    """Return active consecutive streak, resetting to 0 once >= 2 calendar days pass."""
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


def compute_flame_status(
    last_practice_date: str,
    last_practice_at: str = "",
    now_dt: dt.datetime | None = None,
) -> tuple[str, float | None]:
    """Compute (flame_status, hours_since_practice): 'new' | 'lit' | 'dim' (24h+) | 'melting' (48h+)."""
    now = now_dt or dt.datetime.now().astimezone()
    if now.tzinfo is None:
        now = now.replace(tzinfo=dt.datetime.now().astimezone().tzinfo)
    parsed_at = _parse_iso_dt(last_practice_at)
    if parsed_at is not None:
        hours = max(0.0, (now - parsed_at).total_seconds() / 3600.0)
        if hours >= 48.0:
            return ("melting", round(hours, 1))
        if hours >= 24.0:
            return ("dim", round(hours, 1))
        return ("lit", round(hours, 1))
    last_date = _parse_date(last_practice_date)
    if last_date is None:
        return ("new", None)
    days_gap = max(0, (now.date() - last_date).days)
    if days_gap >= 3:
        return ("melting", float(days_gap * 24))
    if days_gap == 2:
        return ("dim", 36.0)
    if days_gap == 1:
        return ("lit", 12.0)
    return ("lit", 0.0)


class MokuState:
    """Shared state accessed concurrently by the MaixPy render loop and HTTP bridge."""

    def __init__(
        self,
        data_dir: Path | None = None,
        initial_mood: str = "happy",
        initial_phrase: str | None = None,
        server_client: Any | None = None,
        initial_volume: int | None = None,
    ) -> None:
        default_dir = os.environ.get("MOKU_DATA_DIR", "/root/.config/moku_english")
        self.data_dir = Path(data_dir) if data_dir is not None else Path(default_dir)
        self.state_file = self.data_dir / "state.json"
        self.tips_file = self.data_dir / "tips.jsonl"
        self.sessions_file = self.data_dir / "sessions.jsonl"
        self.chat_logs_dir = self.data_dir / "chat_logs"
        self.server_client = server_client

        self._lock = threading.RLock()
        self.started_at = time.monotonic()

        self._mood = normalize_mood(initial_mood)
        self._phrase = (
            normalize_phrase(initial_phrase)
            if initial_phrase is not None
            else "Tap for a quick flashcard"
        )
        self._mode = "desk"
        self._session_mode = ""
        self._session_phase = ""
        self._session_started_at = 0.0
        self._mood_revert_at: float | None = None
        self._revert_mood: str | None = None
        self._revert_phrase: str | None = None
        self._mood_updated_at = time.time()

        self._streak_days = 0
        self._total_practice_days = 0
        self._last_practice_date = ""
        self._last_practice_at = ""
        self._custom_cards: list[dict[str, Any]] = []
        self._mastered_ids: set[str] = set()
        self._archived_ids: set[str] = set()
        self._srs_state: dict[str, dict[str, Any]] = {}
        self._cards_version = 0
        self._cached_all_cards: list[dict[str, Any]] | None = None
        self._cached_cards_version = -1
        self._cached_cards_date = ""
        self._card_index = 0
        self._tips_count = 0
        self._sessions_count = 0
        self._fps = 0.0
        self._topic = DEFAULT_TOPIC
        self._server_synced = False
        self._volume = 76
        self._last_nonzero_volume = 76
        self._speed = "normal"
        self._session_applied_speed = ""
        self._controls_open = False
        self._speed_dirty_in_session = False
        self._pending_speed_sync: str | None = None
        self._voice_level = 0.0
        self._renderer = "frames"
        self._poke_seq = 0
        self._pet_seq = 0
        self._shake_seq = 0
        self._flame_burst_seq = 0
        self._speaking_active = False
        self._speaking_until = 0.0
        self._working_until = 0.0
        self._spoken_text = ""
        self._spoken_updated_at = 0.0
        self._offline_topic_idx = 0
        self._card_capture_seq = 0
        self._card_capture_term = ""
        self._card_capture_at = 0.0
        self._cam_snap_seq = 0
        self._cam_snap_source = ""
        self._cam_snap_bytes = 0
        self._cam_snap_at = 0.0
        self._cam_snap_model = ""
        self._practice_card: dict[str, Any] | None = None
        self._active_session_key = ""
        self._active_session_turns: list[dict[str, Any]] = []
        self._active_session_cards = 0
        self._active_session_date = ""
        self._session_moku_turns = 0
        self._session_interrupted_turns = 0
        self._session_vision_calls = 0
        self._session_vision_ok = 0
        self._session_vision_cache_hits = 0
        self._session_vision_elapsed_ms_total = 0
        self._session_vision_models: dict[str, int] = {}
        self._session_finished = False
        self._vision_busy_count = 0

        self._load_persisted()
        if initial_volume is not None:
            v = max(0, min(100, int(initial_volume)))
            self._volume = v
            if v > 0:
                self._last_nonzero_volume = v

    def _build_all_cards_locked(self, today: dt.date | None = None) -> list[dict[str, Any]]:
        today_str = (today or dt.date.today()).isoformat()
        if (
            self._cached_all_cards is not None
            and self._cached_cards_version == self._cards_version
            and self._cached_cards_date == today_str
        ):
            return self._cached_all_cards

        cards: list[dict[str, Any]] = []
        seen: set[str] = set()
        grad_stage = len(SRS_INTERVALS_DAYS) + 1
        for raw in list(self._custom_cards) + list(DEFAULT_FLASHCARDS):
            cid = str(raw.get("id") or "")
            if not cid or cid in seen:
                continue
            seen.add(cid)
            kind = str(raw.get("kind") or "chinglish").strip().lower()
            if kind not in ("vocab", "stuck", "chinglish"):
                kind = "chinglish"
            native = str(raw.get("native") or raw.get("term") or raw.get("native_way") or "")
            tip = str(raw.get("tip") or raw.get("meaning_zh") or raw.get("reason") or "")
            chinglish = str(raw.get("chinglish") or raw.get("context") or raw.get("user_said") or "")

            srs_entry = self._srs_state.get(cid) or {}
            review_stage = max(0, int(srs_entry.get("stage", raw.get("review_stage") or 0)))
            next_review_at = str(srs_entry.get("next_review_at", raw.get("next_review_at") or "")).strip()
            archived = cid in self._archived_ids
            if archived:
                is_due = False
                eff_mastered = cid in self._mastered_ids or review_stage >= grad_stage
            elif review_stage >= grad_stage or (cid in self._mastered_ids and not next_review_at):
                is_due = False
                eff_mastered = True
            elif next_review_at:
                is_due = today_str >= next_review_at
                eff_mastered = not is_due
            else:
                is_due = True
                eff_mastered = False

            cards.append(
                {
                    "id": cid,
                    "kind": kind,
                    "term": native,
                    "meaning_zh": tip,
                    "context": chinglish,
                    "chinglish": chinglish,
                    "native": native,
                    "tip": tip,
                    "source_session": str(raw.get("source_session") or ""),
                    "created_at": str(raw.get("created_at") or ""),
                    "review_stage": review_stage,
                    "next_review_at": next_review_at,
                    "is_due": is_due,
                    "mastered": eff_mastered,
                    "archived": archived,
                }
            )
        # Prioritize active due non-seed cards first while preserving relative order
        default_ids = {c["id"] for c in DEFAULT_FLASHCARDS}
        cards.sort(key=lambda c: (1 if c["archived"] else 0, 1 if c["mastered"] else 0, 1 if c["id"] in default_ids else 0))
        self._cached_all_cards = cards
        self._cached_cards_version = self._cards_version
        self._cached_cards_date = today_str
        return cards

    def _build_cards_locked(self, include_archived: bool = False, today: dt.date | None = None) -> list[dict[str, Any]]:
        all_cards = self._build_all_cards_locked(today=today)
        if include_archived:
            return all_cards
        return [c for c in all_cards if not c["archived"]]

    def _load_persisted(self) -> None:
        try:
            if not self.state_file.exists():
                return
            raw = json.loads(self.state_file.read_text(encoding="utf-8"))
        except Exception:
            return
        if not isinstance(raw, dict):
            return
        self._streak_days = max(0, int(raw.get("streak_days") or 0))
        self._total_practice_days = max(self._streak_days, int(raw.get("total_practice_days") or self._streak_days))
        self._last_practice_date = str(raw.get("last_practice_date") or "")
        self._last_practice_at = str(raw.get("last_practice_at") or "")
        mastered = raw.get("mastered_ids")
        if isinstance(mastered, list):
            self._mastered_ids = {str(x) for x in mastered if x}
        archived = raw.get("archived_ids")
        if isinstance(archived, list):
            self._archived_ids = {str(x) for x in archived if x}
        srs_raw = raw.get("srs_state")
        if isinstance(srs_raw, dict):
            cleaned_srs: dict[str, dict[str, Any]] = {}
            for k, v in srs_raw.items():
                if isinstance(v, dict) and str(k).strip():
                    cleaned_srs[str(k)] = {
                        "stage": max(0, int(v.get("stage") or 0)),
                        "next_review_at": str(v.get("next_review_at") or "").strip()[:16],
                    }
            self._srs_state = cleaned_srs
        self._cards_version += 1
        custom = raw.get("custom_cards")
        if isinstance(custom, list):
            self._custom_cards = [
                c for c in custom
                if isinstance(c, dict) and c.get("id") and (c.get("native") or c.get("term"))
            ]
        self._tips_count = max(0, int(raw.get("tips_count") or len(self._custom_cards)))
        self._sessions_count = max(0, int(raw.get("sessions_count") or 0))
        topic = raw.get("topic")
        if isinstance(topic, str) and topic.strip():
            self._topic = normalize_phrase(topic, max_len=120)
        if "volume" in raw:
            try:
                v = max(0, min(100, int(raw["volume"])))
                self._volume = v
                if v > 0:
                    self._last_nonzero_volume = v
            except (TypeError, ValueError):
                pass
        spd = str(raw.get("speed") or "").strip().lower()
        if spd in VALID_SPEEDS:
            self._speed = spd

    def _save_persisted_locked(self) -> None:
        payload = {
            "streak_days": self._streak_days,
            "total_practice_days": self._total_practice_days,
            "last_practice_date": self._last_practice_date,
            "last_practice_at": self._last_practice_at,
            "mastered_ids": sorted(self._mastered_ids),
            "archived_ids": sorted(self._archived_ids),
            "srs_state": self._srs_state,
            "custom_cards": self._custom_cards[:60],
            "tips_count": self._tips_count,
            "sessions_count": self._sessions_count,
            "topic": self._topic,
            "volume": self._volume,
            "speed": self._speed,
            "updated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        }
        try:
            self.data_dir.mkdir(parents=True, exist_ok=True)
            tmp = self.state_file.with_suffix(".tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(self.state_file)
        except OSError:
            pass

    def _append_jsonl_locked(self, path: Path, entry: dict[str, Any]) -> None:
        try:
            self.data_dir.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def _append_chat_log_file_locked(self, log_date: str, entry: dict[str, Any]) -> None:
        try:
            self.chat_logs_dir.mkdir(parents=True, exist_ok=True)
            try:
                os.chmod(self.chat_logs_dir, 0o700)
            except OSError:
                pass
            path = self.chat_logs_dir / f"{log_date}.jsonl"
            existed = path.exists()
            with path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
            if not existed:
                try:
                    os.chmod(path, 0o600)
                except OSError:
                    pass
        except OSError:
            pass

    def _reset_session_metrics_locked(self) -> None:
        self._session_moku_turns = 0
        self._session_interrupted_turns = 0
        self._session_vision_calls = 0
        self._session_vision_ok = 0
        self._session_vision_cache_hits = 0
        self._session_vision_elapsed_ms_total = 0
        self._session_vision_models = {}
        self._session_finished = False
        self._vision_busy_count = 0

    def set_vision_busy(self, active: bool) -> bool:
        with self._lock:
            if active:
                self._vision_busy_count += 1
            else:
                self._vision_busy_count = max(0, self._vision_busy_count - 1)
            return self._vision_busy_count > 0

    def _build_session_metrics_locked(self) -> dict[str, Any]:
        duration_s = round(max(0.0, time.monotonic() - self._session_started_at), 1) if self._session_started_at else 0.0
        avg_ms = (
            int(round(self._session_vision_elapsed_ms_total / self._session_vision_ok))
            if self._session_vision_ok > 0
            else 0
        )
        return {
            "duration_s": duration_s,
            "turns_count": int(self._session_moku_turns),
            "interrupted_count": int(self._session_interrupted_turns),
            "cards_captured": int(self._active_session_cards),
            "vision_calls": int(self._session_vision_calls),
            "vision_ok": int(self._session_vision_ok),
            "vision_cache_hits": int(self._session_vision_cache_hits),
            "vision_avg_ms": avg_ms,
            "vision_models": dict(self._session_vision_models),
        }

    def record_vision_call(
        self,
        ok: bool,
        model: str = "",
        elapsed_ms: int = 0,
        cached: bool = False,
    ) -> dict[str, Any]:
        clean_model = str(model or "").strip()[:64]
        ms = max(0, int(elapsed_ms or 0))
        with self._lock:
            self._session_vision_calls += 1
            if ok:
                self._session_vision_ok += 1
                if cached:
                    self._session_vision_cache_hits += 1
                self._session_vision_elapsed_ms_total += ms
                if clean_model:
                    self._session_vision_models[clean_model] = self._session_vision_models.get(clean_model, 0) + 1
            return self._build_session_metrics_locked()

    def begin_session_log(self, mode: str = "audio") -> str:
        clean_mode = "omni" if str(mode or "").strip().lower() == "omni" else "audio"
        today_str = dt.date.today().isoformat()
        with self._lock:
            self._active_session_key = f"sess_{int(time.time() * 1000)}"
            self._active_session_turns = []
            self._active_session_cards = 0
            self._active_session_date = today_str
            self._reset_session_metrics_locked()
            self._append_chat_log_file_locked(
                today_str,
                {
                    "type": "session_start",
                    "session_key": self._active_session_key,
                    "mode": clean_mode,
                    "topic": self._topic,
                    "ts": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
                },
            )
            return self._active_session_key

    def record_chat_turn(
        self,
        speaker: str,
        text: str,
        gap_s: float = 0.0,
        interrupted: bool = False,
    ) -> None:
        clean = normalize_phrase(text, max_len=420)
        if not clean:
            return
        now_iso = dt.datetime.now().astimezone().isoformat(timespec="seconds")
        today_str = dt.date.today().isoformat()
        turn = {
            "ts": now_iso,
            "speaker": str(speaker or "moku").strip().lower()[:24],
            "text": clean,
            "gap_s": round(max(0.0, float(gap_s or 0.0)), 1),
            "interrupted": bool(interrupted),
        }
        with self._lock:
            if not self._active_session_key:
                self._active_session_key = f"sess_{int(time.time() * 1000)}"
                self._active_session_date = today_str
            log_date = self._active_session_date or today_str
            if turn["speaker"] == "moku":
                self._session_moku_turns += 1
                if turn["interrupted"]:
                    self._session_interrupted_turns += 1
            self._active_session_turns.append(turn)
            if len(self._active_session_turns) > 200:
                self._active_session_turns = self._active_session_turns[-200:]
            self._append_chat_log_file_locked(
                log_date,
                {
                    "type": "turn",
                    "session_key": self._active_session_key,
                    "topic": self._topic,
                    **turn,
                },
            )

    def flush_session_log(self, mode: str = "audio") -> dict[str, Any] | None:
        clean_mode = "omni" if str(mode or "").strip().lower() == "omni" else "audio"
        with self._lock:
            sess_key = self._active_session_key
            turns = list(self._active_session_turns)
            cards_cap = int(self._active_session_cards)
            topic = self._topic
            log_date = self._active_session_date or dt.date.today().isoformat()
            self._active_session_key = ""
            self._active_session_turns = []
            self._active_session_cards = 0
            self._active_session_date = ""
            if not sess_key:
                return None
            self._append_chat_log_file_locked(
                log_date,
                {
                    "type": "session_end",
                    "session_key": sess_key,
                    "mode": clean_mode,
                    "turns_count": len(turns),
                    "cards_captured": cards_cap,
                    "ts": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
                },
            )
        if turns and self.server_client is not None and getattr(self.server_client, "configured", False):
            def _push() -> None:
                self.server_client.push_chat_log(
                    session_key=sess_key,
                    mode=clean_mode,
                    turns=turns,
                    topic=topic,
                    log_date=log_date,
                    cards_captured=cards_cap,
                )
            threading.Thread(target=_push, name="moku-chatlog-sync", daemon=True).start()
        return {"session_key": sess_key, "log_date": log_date, "turns_count": len(turns), "cards_captured": cards_cap}

    def query_recent_chat_logs(self, days: int = 7, limit: int = 6, query: str = "") -> dict[str, Any]:
        days_n = max(1, min(30, int(days or 7)))
        limit_n = max(1, min(20, int(limit or 6)))
        q = str(query or "").strip().lower()
        cutoff = (dt.date.today() - dt.timedelta(days=days_n - 1)).isoformat()
        entries: list[dict[str, Any]] = []

        if self.chat_logs_dir.is_dir():
            files = sorted(self.chat_logs_dir.glob("*.jsonl"), reverse=True)
            for f in files:
                day_str = f.stem
                if len(day_str) == 10 and day_str < cutoff:
                    continue
                try:
                    lines = f.read_text(encoding="utf-8", errors="ignore").splitlines()
                except OSError:
                    continue
                for raw_ln in reversed(lines):
                    if not raw_ln.strip():
                        continue
                    try:
                        obj = json.loads(raw_ln)
                    except Exception:
                        continue
                    if obj.get("type") not in ("turn", "card"):
                        continue
                    text = str(obj.get("text") or obj.get("term") or obj.get("context") or "")
                    topic = str(obj.get("topic") or "")
                    if q and q not in text.lower() and q not in topic.lower() and q not in str(obj.get("term") or "").lower():
                        continue
                    entries.append(
                        {
                            "date": day_str,
                            "type": str(obj.get("type")),
                            "speaker": str(obj.get("speaker") or ""),
                            "text": normalize_phrase(text, max_len=140),
                            "gap_s": obj.get("gap_s", 0.0),
                        }
                    )
                    if len(entries) >= limit_n:
                        break
                if len(entries) >= limit_n:
                    break

        if not entries and self.server_client is not None and getattr(self.server_client, "configured", False):
            remote_logs = self.server_client.fetch_chat_logs(days=days_n, limit=limit_n, query=q) or []
            for rl in remote_logs:
                if not isinstance(rl, dict):
                    continue
                day_str = str(rl.get("log_date") or "")
                turns = rl.get("matched_turns") or rl.get("turns") or []
                for t in reversed(list(turns)):
                    if not isinstance(t, dict):
                        continue
                    entries.append(
                        {
                            "date": day_str,
                            "type": "turn",
                            "speaker": str(t.get("speaker") or "moku"),
                            "text": normalize_phrase(str(t.get("text") or ""), max_len=140),
                            "gap_s": t.get("gap_s", 0.0),
                        }
                    )
                    if len(entries) >= limit_n:
                        break
                if len(entries) >= limit_n:
                    break

        return {"ok": True, "count": len(entries), "entries": entries}

    def trigger_card_capture(self, term: str = "") -> dict[str, Any]:
        short_term = normalize_phrase(term, max_len=24) if term else ""
        with self._lock:
            self._card_capture_seq += 1
            self._card_capture_term = short_term
            self._card_capture_at = time.time()
            return {
                "ok": True,
                "card_capture_seq": self._card_capture_seq,
                "card_capture_term": self._card_capture_term,
            }

    def record_camera_snap(self, source: str = "user", bytes_len: int = 0, model: str = "") -> dict[str, Any]:
        clean_src = "ai" if str(source or "").strip().lower() == "ai" else "user"
        with self._lock:
            self._cam_snap_seq += 1
            self._cam_snap_source = clean_src
            self._cam_snap_bytes = max(0, int(bytes_len or 0))
            self._cam_snap_at = time.time()
            self._cam_snap_model = str(model or "").strip()[:64]
            return {
                "ok": True,
                "cam_snap_seq": self._cam_snap_seq,
                "cam_snap_source": self._cam_snap_source,
                "cam_snap_bytes": self._cam_snap_bytes,
                "cam_snap_at": round(self._cam_snap_at, 3),
                "cam_snap_model": self._cam_snap_model,
            }

    def set_practice_card(self, card: dict[str, Any] | None) -> dict[str, Any] | None:
        if card is None:
            with self._lock:
                self._practice_card = None
            return None
        term = normalize_phrase(str(card.get("term") or card.get("native") or ""), max_len=100)
        if not term:
            with self._lock:
                self._practice_card = None
            return None
        meaning_zh = normalize_phrase(str(card.get("meaning_zh") or card.get("tip") or ""), max_len=100)
        context = normalize_phrase(str(card.get("context") or card.get("chinglish") or ""), max_len=160)
        kind = str(card.get("kind") or "chinglish").strip().lower()
        if kind not in ("vocab", "stuck", "chinglish"):
            kind = "chinglish"
        # Look up matching recent chat snippet on demand
        excerpt: list[str] = []
        search_q = term if len(term) <= 32 else (term.split()[:2][0] if term.split() else "")
        if search_q:
            res = self.query_recent_chat_logs(days=30, limit=3, query=search_q)
            excerpt = [str(e.get("text") or "") for e in res.get("entries", []) if e.get("text")][:3]
        enriched = {
            "id": str(card.get("id") or ""),
            "kind": kind,
            "term": term,
            "meaning_zh": meaning_zh,
            "context": context,
            "excerpt": excerpt,
        }
        with self._lock:
            self._practice_card = enriched
            return dict(enriched)

    def _merge_remote_streak_locked(self, remote: dict[str, Any]) -> None:
        if not isinstance(remote, dict):
            return
        if "total_practice_days" in remote:
            self._total_practice_days = max(self._total_practice_days, int(remote.get("total_practice_days") or 0))
        remote_date = str(remote.get("last_practice_date") or "").strip()
        remote_at = str(remote.get("last_practice_at") or "").strip()
        remote_streak = max(0, int(remote.get("streak_days") or 0)) if "streak_days" in remote else None
        if remote_streak is None:
            return
        local_date = self._last_practice_date.strip()
        if remote_date and (not local_date or remote_date > local_date):
            self._last_practice_date = remote_date
            self._streak_days = remote_streak
            if remote_at:
                self._last_practice_at = remote_at
        elif remote_date and remote_date == local_date:
            self._streak_days = max(self._streak_days, remote_streak)
            if remote_at and (not self._last_practice_at or remote_at > self._last_practice_at):
                self._last_practice_at = remote_at
        elif not remote_date and not local_date:
            self._streak_days = max(self._streak_days, remote_streak)
        self._total_practice_days = max(self._total_practice_days, self._streak_days)

    def _sync_status_locked(self) -> tuple[str, int]:
        client = self.server_client
        if client is None or not getattr(client, "configured", False):
            return ("local_only", 0)
        pending = int(client.outbox_count()) if hasattr(client, "outbox_count") else 0
        auth_err = bool(getattr(client, "auth_error", False))
        if auth_err:
            return ("auth_error", pending)
        if pending > 0:
            return ("pending", pending)
        if self._server_synced:
            return ("synced", 0)
        return ("offline", 0)

    def sync_from_server(self) -> bool:
        """Pull mission & flashcards from Moku Server and flush any queued offline writes."""
        client = self.server_client
        if client is None or not getattr(client, "configured", False):
            return False
        if hasattr(client, "flush_outbox_detailed"):
            flush_info = client.flush_outbox_detailed()
            remaining_outbox = int(flush_info.get("remaining") or 0)
            auth_err = bool(flush_info.get("auth_error", False))
        else:
            client.flush_outbox()
            remaining_outbox = int(client.outbox_count()) if hasattr(client, "outbox_count") else 0
            auth_err = bool(getattr(client, "auth_error", False))

        mission = client.fetch_mission()
        cards = client.fetch_flashcards()
        auth_err = auth_err or bool(getattr(client, "auth_error", False))
        if hasattr(client, "outbox_count"):
            remaining_outbox = int(client.outbox_count())
        if mission is None and cards is None:
            with self._lock:
                self._server_synced = False
            return False
        with self._lock:
            if isinstance(mission, dict):
                topic = mission.get("topic")
                if isinstance(topic, str) and topic.strip():
                    self._topic = normalize_phrase(topic, max_len=120)
                self._merge_remote_streak_locked(mission)
            if isinstance(cards, list) and cards:
                custom: list[dict[str, Any]] = []
                mastered: set[str] = set()
                archived: set[str] = set()
                remote_srs: dict[str, dict[str, Any]] = {}
                default_ids = {c["id"] for c in DEFAULT_FLASHCARDS}
                for item in cards:
                    if not isinstance(item, dict) or not item.get("id"):
                        continue
                    cid = str(item["id"])
                    if item.get("mastered"):
                        mastered.add(cid)
                    if item.get("archived"):
                        archived.add(cid)
                    r_stage = max(0, int(item.get("review_stage") or 0))
                    r_next = str(item.get("next_review_at") or "").strip()[:16]
                    if r_stage > 0 or r_next:
                        remote_srs[cid] = {"stage": r_stage, "next_review_at": r_next}
                    if cid not in default_ids:
                        kind = str(item.get("kind") or "chinglish").strip().lower()
                        if kind not in ("vocab", "stuck", "chinglish"):
                            kind = "chinglish"
                        custom.append(
                            {
                                "id": cid,
                                "kind": kind,
                                "chinglish": str(item.get("context") or item.get("chinglish") or item.get("user_said") or ""),
                                "native": str(item.get("term") or item.get("native") or item.get("native_way") or ""),
                                "tip": str(item.get("meaning_zh") or item.get("tip") or item.get("reason") or ""),
                                "source_session": str(item.get("source_session") or ""),
                                "created_at": str(item.get("created_at") or ""),
                            }
                        )
                if remaining_outbox == 0:
                    self._custom_cards = custom[:60]
                    self._mastered_ids = mastered
                    self._archived_ids = archived
                    self._srs_state = remote_srs
                else:
                    # Keep unsynced local cards & mastered/archived/SRS marks; append remote items not yet present locally
                    local_ids = {str(c.get("id") or "") for c in self._custom_cards}
                    local_keys = {
                        (str(c.get("kind") or "chinglish"), str(c.get("native") or c.get("term") or "").strip().lower())
                        for c in self._custom_cards
                    }
                    merged = list(self._custom_cards)
                    for item in custom:
                        key = (item["kind"], item["native"].strip().lower())
                        if item["id"] not in local_ids and key not in local_keys:
                            merged.append(item)
                            local_ids.add(item["id"])
                            local_keys.add(key)
                    self._custom_cards = merged[:60]
                    self._mastered_ids |= mastered
                    self._archived_ids |= archived
                    for cid, rs in remote_srs.items():
                        cur_rs = self._srs_state.get(cid)
                        if cur_rs is None or rs["stage"] > int(cur_rs.get("stage") or 0):
                            self._srs_state[cid] = rs
                self._cards_version += 1
            self._server_synced = (remaining_outbox == 0) and (not auth_err)
            self._save_persisted_locked()
        return self._server_synced

    def enter_session(self, session_mode: str = "audio") -> dict[str, Any]:
        sm = str(session_mode or "audio").strip().lower()
        if sm not in ("audio", "omni"):
            sm = "audio"
        label = "Omni" if sm == "omni" else "Audio"
        with self._lock:
            self._mode = "session"
            self._session_mode = sm
            self._session_phase = "connecting"
            self._session_started_at = time.monotonic()
            self._reset_session_metrics_locked()
            self._session_applied_speed = self._speed
            self._speed_dirty_in_session = False
            self._pending_speed_sync = None
            self._spoken_text = ""
            self._spoken_updated_at = 0.0
            self._cam_snap_source = ""
            self._cam_snap_bytes = 0
            self._cam_snap_at = 0.0
            self._cam_snap_model = ""
            self._mood = "sleepy"
            self._phrase = f"Waking up... ({label})"
            self._mood_revert_at = None
            self._revert_mood = None
            self._revert_phrase = None
            self._mood_updated_at = time.time()
            return {"ok": True, "mode": self._mode, "session_mode": sm, "session_phase": "connecting"}

    def mark_session_active(self) -> dict[str, Any]:
        with self._lock:
            if self._mode != "session":
                return {"ok": False, "mode": self._mode}
            self._session_phase = "active"
            self._mood = "hug"
            self._phrase = DEFAULT_MOOD_PHRASES["hug"]
            self._mood_revert_at = None
            self._revert_mood = None
            self._revert_phrase = None
            self._mood_updated_at = time.time()
            return {"ok": True, "session_phase": "active", "mood": self._mood}

    def exit_session(self, error: str | None = None) -> dict[str, Any]:
        with self._lock:
            self._mode = "desk"
            self._session_mode = ""
            self._session_phase = ""
            self._session_started_at = 0.0
            self._session_applied_speed = ""
            self._speed_dirty_in_session = False
            self._pending_speed_sync = None
            self._spoken_text = ""
            self._spoken_updated_at = 0.0
            self._cam_snap_source = ""
            self._cam_snap_bytes = 0
            self._cam_snap_at = 0.0
            self._cam_snap_model = ""
            self._speaking_active = False
            self._speaking_until = 0.0
            self._working_until = 0.0
            self._vision_busy_count = 0
            self._practice_card = None
            if error:
                self._mood = "cry"
                self._phrase = normalize_phrase(error, max_len=36)
                self._mood_revert_at = time.monotonic() + 3.0
                self._revert_mood = "happy"
                self._revert_phrase = "Tap for a quick flashcard"
            elif self._mood == "thanks":
                if self._mood_revert_at is None:
                    self._mood_revert_at = time.monotonic() + 2.8
                    self._revert_mood = "happy"
                    self._revert_phrase = "Tap for a quick flashcard"
            else:
                self._mood = "happy"
                self._phrase = "Tap for a quick flashcard"
                self._mood_revert_at = None
                self._revert_mood = None
                self._revert_phrase = None
            self._mood_updated_at = time.time()
            return {"ok": True, "mode": self._mode, "mood": self._mood}

    def set_mood(
        self,
        mood: str,
        phrase: str | None = None,
        duration_s: float | None = None,
        revert_mood: str | None = None,
        revert_phrase: str | None = None,
    ) -> dict[str, Any]:
        target_mood = normalize_mood(mood)
        target_phrase = (
            DEFAULT_MOOD_PHRASES[target_mood]
            if phrase is None
            else normalize_phrase(phrase, max_len=260)
        )
        with self._lock:
            prev_mood = self._mood
            prev_phrase = self._phrase
            self._mood = target_mood
            self._phrase = target_phrase
            self._mood_updated_at = time.time()
            if duration_s is not None and duration_s > 0:
                self._mood_revert_at = time.monotonic() + float(duration_s)
                self._revert_mood = normalize_mood(revert_mood) if revert_mood is not None else prev_mood
                self._revert_phrase = (
                    normalize_phrase(revert_phrase, max_len=260) if revert_phrase is not None else prev_phrase
                )
            else:
                self._mood_revert_at = None
                self._revert_mood = None
                self._revert_phrase = None
            return {"ok": True, "mood": self._mood, "phrase": self._phrase}

    def tick(self, now: float | None = None) -> None:
        current = time.monotonic() if now is None else now
        with self._lock:
            if self._mood_revert_at is not None and current >= self._mood_revert_at:
                self._mood = self._revert_mood or "ok"
                self._phrase = (
                    self._revert_phrase
                    if self._revert_phrase is not None
                    else DEFAULT_MOOD_PHRASES[self._mood]
                )
                self._mood_revert_at = None
                self._revert_mood = None
                self._revert_phrase = None
                self._mood_updated_at = time.time()

    def set_mode(self, mode: str) -> dict[str, Any]:
        key = str(mode or "").strip().lower()
        if key not in VALID_MODES:
            raise ValueError(f"Unsupported mode: {mode!r}")
        with self._lock:
            self._mode = key
            return {"ok": True, "mode": self._mode}

    def set_volume(self, volume: int) -> dict[str, Any]:
        v = max(0, min(100, int(volume)))
        with self._lock:
            self._volume = v
            if v > 0:
                self._last_nonzero_volume = v
            self._save_persisted_locked()
            return {"ok": True, "volume": self._volume}

    def step_volume(self, delta: int) -> dict[str, Any]:
        with self._lock:
            return self.set_volume(self._volume + int(delta))

    def toggle_mute(self) -> dict[str, Any]:
        with self._lock:
            if self._volume > 0:
                self._last_nonzero_volume = self._volume
                return self.set_volume(0)
            target = self._last_nonzero_volume if self._last_nonzero_volume > 0 else 60
            return self.set_volume(target)

    def adjust_volume_voice(
        self,
        action: str | None = None,
        volume: int | None = None,
        step: int = 20,
    ) -> dict[str, Any]:
        aliases = {
            "up": "up",
            "louder": "up",
            "increase": "up",
            "down": "down",
            "quieter": "down",
            "lower": "down",
            "decrease": "down",
            "mute": "mute",
            "silent": "mute",
            "unmute": "unmute",
            "set": "set",
        }
        if action is None or not str(action).strip():
            if volume is None:
                raise ValueError("volume_action or volume is required")
            norm_action = "set"
        else:
            raw_act = str(action).strip().lower()
            if raw_act not in aliases:
                raise ValueError(f"Unsupported volume_action: {action!r}")
            norm_action = aliases[raw_act]

        with self._lock:
            if norm_action == "up":
                res = self.step_volume(step)
            elif norm_action == "down":
                if self._volume <= 0:
                    res = {"ok": True, "volume": 0}
                else:
                    res = self.set_volume(max(10, self._volume - int(step)))
            elif norm_action == "mute":
                res = self.set_volume(0)
            elif norm_action == "unmute":
                if self._volume == 0:
                    res = self.toggle_mute()
                else:
                    res = {"ok": True, "volume": self._volume}
            else:
                if volume is None or isinstance(volume, bool):
                    raise ValueError("volume must be an integer 0-100")
                try:
                    vol_int = int(volume)
                except (TypeError, ValueError) as exc:
                    raise ValueError("volume must be an integer 0-100") from exc
                res = self.set_volume(vol_int)
            return {
                "ok": True,
                "action": norm_action,
                "volume": int(res["volume"]),
                "muted": int(res["volume"]) == 0,
            }

    def set_speed(self, speed: str, source: str = "ui") -> dict[str, Any]:
        key = str(speed or "").strip().lower()
        if key not in VALID_SPEEDS:
            raise ValueError(f"Unsupported speed: {speed!r}")
        src = str(source or "ui").strip().lower()
        with self._lock:
            self._speed = key
            if src == "voice":
                if self._mode == "session":
                    self._session_applied_speed = self._speed
                self._speed_dirty_in_session = False
                self._pending_speed_sync = None
            elif self._mode == "session":
                applied = self._session_applied_speed or self._speed
                dirty = self._speed != applied
                self._speed_dirty_in_session = dirty
                self._pending_speed_sync = self._speed if dirty else None
            else:
                self._speed_dirty_in_session = False
                self._pending_speed_sync = None
            self._save_persisted_locked()
            return {
                "ok": True,
                "speed": self._speed,
                "speed_label": SPEED_LABELS[self._speed],
                "speed_dirty_in_session": self._speed_dirty_in_session,
                "pending_speed_sync": bool(self._pending_speed_sync),
                "session_applied_speed": self._session_applied_speed,
            }

    def consume_pending_speed_sync(self) -> str | None:
        with self._lock:
            if not self._pending_speed_sync or self._mode != "session":
                return None
            speed = self._pending_speed_sync
            self._session_applied_speed = speed
            self._pending_speed_sync = None
            self._speed_dirty_in_session = False
            return SPEED_LIVE_INSTRUCTIONS.get(speed)

    def open_controls(self) -> dict[str, Any]:
        with self._lock:
            self._controls_open = True
            return {"ok": True, "controls_open": True}

    def close_controls(self) -> dict[str, Any]:
        with self._lock:
            self._controls_open = False
            return {"ok": True, "controls_open": False}

    def cycle_mood(self) -> dict[str, Any]:
        with self._lock:
            idx = VALID_MOODS.index(self._mood) if self._mood in VALID_MOODS else 0
            nxt = VALID_MOODS[(idx + 1) % len(VALID_MOODS)]
        return self.set_mood(nxt)

    def _card_at_locked(self, cards: list[dict[str, Any]], idx: int) -> dict[str, Any]:
        archived_count = sum(1 for c in self._build_all_cards_locked() if c["archived"])
        if not cards:
            return {
                "id": "",
                "chinglish": "",
                "native": "",
                "tip": "",
                "mastered": False,
                "archived": False,
                "index": 0,
                "total": 0,
                "mastered_count": 0,
                "pending_count": 0,
                "archived_count": archived_count,
            }
        wrapped = idx % len(cards)
        card = dict(cards[wrapped])
        card["index"] = wrapped + 1
        card["total"] = len(cards)
        card["mastered_count"] = sum(1 for c in cards if c["mastered"])
        card["pending_count"] = sum(1 for c in cards if not c["mastered"])
        card["archived_count"] = archived_count
        return card

    def current_flashcard(self) -> dict[str, Any]:
        with self._lock:
            cards = self._build_cards_locked()
            if not cards:
                return self._card_at_locked(cards, 0)
            self._card_index = self._card_index % len(cards)
            return self._card_at_locked(cards, self._card_index)

    def peek_flashcard(self, offset: int = 0) -> dict[str, Any]:
        with self._lock:
            cards = self._build_cards_locked()
            if not cards:
                return self._card_at_locked(cards, 0)
            return self._card_at_locked(cards, (self._card_index + int(offset)) % len(cards))

    def next_flashcard(self) -> dict[str, Any]:
        with self._lock:
            cards = self._build_cards_locked()
            if cards:
                self._card_index = (self._card_index + 1) % len(cards)
            return self.current_flashcard()

    def prev_flashcard(self) -> dict[str, Any]:
        with self._lock:
            cards = self._build_cards_locked()
            if cards:
                self._card_index = (self._card_index - 1) % len(cards)
            return self.current_flashcard()

    def focus_flashcard(self, card_id: str, today: dt.date | None = None) -> dict[str, Any] | None:
        cid = str(card_id or "").strip()
        if not cid:
            return None
        with self._lock:
            cards = self._build_cards_locked(today=today)
            for idx, c in enumerate(cards):
                if c["id"] == cid:
                    self._card_index = idx
                    return self._card_at_locked(cards, idx)
            return None

    def pick_ambient_card(self, step: int = 0, today: dt.date | None = None) -> dict[str, Any] | None:
        """Pick a due (unmastered & unarchived) flashcard for silent 0dB desk bubble breathing."""
        with self._lock:
            cards = self._build_cards_locked(include_archived=False, today=today)
            due = [c for c in cards if c.get("is_due")]
            if not due:
                return None
            return dict(due[int(step) % len(due)])

    def master_current_flashcard(self, today: dt.date | None = None) -> dict[str, Any]:
        today_obj = today or dt.date.today()
        with self._lock:
            cards = self._build_cards_locked(today=today_obj)
            mastered_id = ""
            new_stage = 0
            next_review_at = ""
            interval_days = 0
            if cards:
                idx = self._card_index % len(cards)
                cur = cards[idx]
                mastered_id = cur["id"]
                cur_stage = int(cur.get("review_stage") or 0)
                new_stage, next_review_at, interval_days = compute_next_srs(cur_stage, today=today_obj)
                self._srs_state[mastered_id] = {"stage": new_stage, "next_review_at": next_review_at}
                if new_stage > len(SRS_INTERVALS_DAYS):
                    self._mastered_ids.add(mastered_id)
                else:
                    self._mastered_ids.discard(mastered_id)
                self._cards_version += 1
            cards_after = self._build_cards_locked(today=today_obj)
            pending_after = sum(1 for c in cards_after if not c["mastered"])
            all_mastered = bool(cards_after and pending_after == 0)
            if cards_after:
                # Keep due cards at the front; move cleanly to the next card in deck
                self._card_index = 0 if pending_after > 0 else ((self._card_index + 1) % len(cards_after))
            if all_mastered:
                self._mode = "desk"
                self._flame_burst_seq += 1
                self._mood = "cheer"
                self._phrase = "All cards nailed! +1"
                self._mood_updated_at = time.time()
                self._mood_revert_at = time.monotonic() + 2.8
                self._revert_mood = "happy"
                self._revert_phrase = "Tap for a quick flashcard"
            else:
                # Stay in flashcard flow so continuous review isn't interrupted
                self._mood = "cheer"
                self._phrase = "Nailed it! +1"
                self._mood_updated_at = time.time()
                self._mood_revert_at = time.monotonic() + 2.0
                self._revert_mood = "happy"
                self._revert_phrase = "Tap for a quick flashcard"
            self._save_persisted_locked()
            result = {
                "ok": True,
                "mastered_id": mastered_id,
                "review_stage": new_stage,
                "next_review_at": next_review_at,
                "interval_days": interval_days,
                "graduated": new_stage > len(SRS_INTERVALS_DAYS),
                "mastered_count": sum(1 for c in cards_after if c["mastered"]),
                "pending_count": pending_after,
                "all_mastered": all_mastered,
                "flame_burst_seq": self._flame_burst_seq,
                "mood": self._mood,
                "phrase": self._phrase,
                "mode": self._mode,
            }
        if mastered_id and self.server_client is not None:
            def _push_srs() -> None:
                try:
                    self.server_client.mark_mastered(
                        mastered_id,
                        True,
                        srs=True,
                        review_stage=new_stage,
                        next_review_at=next_review_at,
                    )
                except TypeError:
                    self.server_client.mark_mastered(mastered_id, True)
            threading.Thread(target=_push_srs, daemon=True).start()
        return result

    def _find_card_for_archive_locked(
        self,
        term: str = "",
        card_id: str = "",
        archived: bool = True,
    ) -> dict[str, Any] | None:
        all_cards = self._build_all_cards_locked()
        cid = str(card_id or "").strip()
        if cid:
            for c in all_cards:
                if c["id"] == cid:
                    return c
            return None

        clean_term = normalize_phrase(term, max_len=100).strip(" '\"“”‘’.,!?").lower()
        if not clean_term:
            # No explicit term: allow archiving the active practice_card in [CARD_PRACTICE]
            if self._practice_card and self._practice_card.get("id"):
                pid = str(self._practice_card["id"])
                for c in all_cards:
                    if c["id"] == pid:
                        return c
            return None

        # Prefer unarchived cards when archiving, and archived cards when unarchiving
        preferred = [c for c in all_cards if (not c["archived"] if archived else c["archived"])]
        pool = preferred + [c for c in all_cards if c not in preferred]

        def _norm(s: str) -> str:
            return normalize_phrase(s, max_len=120).strip(" '\"“”‘’.,!?").lower()

        for c in pool:
            if _norm(c.get("term") or c.get("native") or "") == clean_term:
                return c
        for c in pool:
            if clean_term in _norm(c.get("term") or c.get("native") or ""):
                return c
        for c in pool:
            if clean_term in _norm(c.get("context") or c.get("chinglish") or "") or clean_term in _norm(c.get("meaning_zh") or c.get("tip") or ""):
                return c
        return None

    def archive_flashcard(
        self,
        term: str = "",
        card_id: str = "",
        archived: bool = True,
    ) -> dict[str, Any]:
        target_flag = bool(archived)
        with self._lock:
            card = self._find_card_for_archive_locked(term=term, card_id=card_id, archived=target_flag)
            if card is None:
                if not str(term or "").strip() and not str(card_id or "").strip():
                    raise ValueError("Please specify which card term to archive.")
                raise ValueError(f"Flashcard not found for: {term or card_id}")
            cid = str(card["id"])
            card_term = str(card.get("term") or card.get("native") or cid)
            if target_flag:
                self._archived_ids.add(cid)
                if self._practice_card and str(self._practice_card.get("id") or "") == cid:
                    self._practice_card = None
            else:
                self._archived_ids.discard(cid)
            self._cards_version += 1

            active_after = self._build_cards_locked(include_archived=False)
            archived_count = sum(1 for c in self._build_all_cards_locked() if c["archived"])
            if active_after:
                self._card_index = self._card_index % len(active_after)
            else:
                self._card_index = 0
                if self._mode == "flashcard":
                    self._mode = "desk"
                    self._mood = "ok"
                    self._phrase = "All cards archived!"
                    self._mood_updated_at = time.time()
                    self._mood_revert_at = time.monotonic() + 2.4
                    self._revert_mood = "happy"
                    self._revert_phrase = "Tap for a quick flashcard"
            self._working_until = max(self._working_until, time.monotonic() + 1.8)
            self._save_persisted_locked()
            result = {
                "ok": True,
                "action": "archive" if target_flag else "unarchive",
                "card_id": cid,
                "term": card_term,
                "archived": target_flag,
                "remaining_cards": len(active_after),
                "pending_count": sum(1 for c in active_after if not c["mastered"]),
                "archived_count": archived_count,
                "deck_empty": len(active_after) == 0,
                "mode": self._mode,
            }

        if cid and self.server_client is not None and hasattr(self.server_client, "mark_archived"):
            threading.Thread(
                target=lambda: self.server_client.mark_archived(cid, target_flag),
                daemon=True,
            ).start()
        return result

    def archive_current_flashcard(self) -> dict[str, Any]:
        with self._lock:
            cards = self._build_cards_locked(include_archived=False)
            if not cards:
                return {
                    "ok": False,
                    "error": "No active flashcards to archive",
                    "remaining_cards": 0,
                    "deck_empty": True,
                }
            idx = self._card_index % len(cards)
            cid = str(cards[idx]["id"])
        return self.archive_flashcard(card_id=cid, archived=True)

    def get_today_mission(self) -> dict[str, Any]:
        with self._lock:
            practice = dict(self._practice_card) if self._practice_card is not None else None
            eff_streak = effective_streak_days(self._last_practice_date, self._streak_days)
        if practice is not None:
            return {
                "ok": True,
                "topic": normalize_phrase(f"Revisit '{practice['term']}' from our last chat", max_len=140),
                "opener_vibe": "warm_callback",
                "alt_topics": [],
                "streak_days": eff_streak,
                "pending_cards": sum(1 for c in self._build_cards_locked() if not c["mastered"]),
                "speaking_speed": self._speed,
                "review_cards": [],
                "practice_card": {
                    "kind": practice["kind"],
                    "term": practice["term"],
                    "meaning_zh": practice["meaning_zh"],
                    "context": practice["context"],
                    "excerpt": list(practice.get("excerpt") or [])[:2],
                },
            }
        if self.server_client is not None and getattr(self.server_client, "configured", False):
            remote = self.server_client.fetch_mission()
            if isinstance(remote, dict) and remote.get("ok"):
                with self._lock:
                    if remote.get("topic"):
                        self._topic = normalize_phrase(remote["topic"], max_len=120)
                    self._merge_remote_streak_locked(remote)
                    pending_outbox = int(self.server_client.outbox_count()) if hasattr(self.server_client, "outbox_count") else 0
                    self._server_synced = (pending_outbox == 0) and (not bool(getattr(self.server_client, "auth_error", False)))
                    eff_streak = effective_streak_days(self._last_practice_date, self._streak_days)
                return {
                    "ok": True,
                    "topic": normalize_phrase(remote.get("topic") or self._topic, max_len=140),
                    "opener_vibe": str(remote.get("opener_vibe") or OPENER_VIBES[0]),
                    "alt_topics": [normalize_phrase(t, max_len=90) for t in list(remote.get("alt_topics") or [])[:2]],
                    "streak_days": eff_streak,
                    "pending_cards": int(remote.get("pending_cards") or 0),
                    "speaking_speed": self._speed,
                    "review_cards": list(remote.get("review_cards") or [])[:2],
                }
        with self._lock:
            topic = DEFAULT_TOPICS[self._offline_topic_idx % len(DEFAULT_TOPICS)]
            vibe = OPENER_VIBES[self._offline_topic_idx % len(OPENER_VIBES)]
            alts = [
                DEFAULT_TOPICS[(self._offline_topic_idx + k) % len(DEFAULT_TOPICS)]
                for k in (1, 2)
            ]
            self._offline_topic_idx += 1
            self._topic = topic
            cards = self._build_cards_locked()
            unmastered = [c for c in cards if not c["mastered"]]
            review = [
                {
                    "user_said": c["chinglish"],
                    "native_way": c["native"],
                }
                for c in unmastered[:2]
            ]
            eff_streak = effective_streak_days(self._last_practice_date, self._streak_days)
            return {
                "ok": True,
                "topic": topic,
                "opener_vibe": vibe,
                "alt_topics": [normalize_phrase(t, max_len=90) for t in alts],
                "streak_days": eff_streak,
                "pending_cards": len(unmastered),
                "speaking_speed": self._speed,
                "review_cards": review,
            }

    def save_vocab_card(
        self,
        term: str,
        meaning_zh: str,
        context: str = "",
        kind: str = "vocab",
    ) -> dict[str, Any]:
        clean_term = normalize_phrase(term, max_len=80)
        clean_meaning = normalize_phrase(meaning_zh, max_len=60)
        if not clean_term:
            raise ValueError("term is required")
        if not clean_meaning:
            raise ValueError("meaning_zh is required")
        norm_kind = str(kind or "vocab").strip().lower()
        if norm_kind not in ("vocab", "stuck"):
            norm_kind = "vocab"

        now_iso = dt.datetime.now().astimezone().isoformat(timespec="seconds")
        today_str = dt.date.today().isoformat()
        with self._lock:
            clean_ctx = normalize_phrase(context, max_len=140)
            if not clean_ctx:
                clean_ctx = normalize_phrase(self._spoken_text or self._topic or "来自最近对话", max_len=140)
            sess_key = self._active_session_key

            # Deduplicate against unmastered recent custom card with same kind + term
            card_id = ""
            for existing in self._custom_cards:
                if (
                    str(existing.get("kind") or "chinglish") == norm_kind
                    and str(existing.get("native") or existing.get("term") or "").strip().lower() == clean_term.lower()
                    and str(existing.get("id") or "") not in self._mastered_ids
                ):
                    existing["tip"] = clean_meaning
                    if clean_ctx:
                        existing["chinglish"] = clean_ctx
                    if sess_key:
                        existing["source_session"] = sess_key
                    card_id = str(existing["id"])
                    break

            if not card_id:
                self._tips_count += 1
                card_id = f"{norm_kind}_{int(time.time() * 1000)}_{self._tips_count}"
                card = {
                    "id": card_id,
                    "kind": norm_kind,
                    "chinglish": clean_ctx,
                    "native": clean_term,
                    "tip": clean_meaning,
                    "source_session": sess_key,
                    "created_at": now_iso,
                }
                self._custom_cards.insert(0, card)
                self._active_session_cards += 1
            self._card_index = 0
            self._cards_version += 1
            # Brief note-taking keyboard pose + cute capture animation WITHOUT disrupting mood or subtitle
            self._working_until = max(self._working_until, time.monotonic() + 2.2)
            self._card_capture_seq += 1
            self._card_capture_term = normalize_phrase(clean_term, max_len=24)
            self._card_capture_at = time.time()
            cap_seq = self._card_capture_seq

            self._append_jsonl_locked(
                self.tips_file,
                {
                    "id": card_id,
                    "kind": norm_kind,
                    "term": clean_term,
                    "meaning_zh": clean_meaning,
                    "context": clean_ctx,
                    "source_session": sess_key,
                    "ts": now_iso,
                },
            )
            self._append_chat_log_file_locked(
                self._active_session_date or today_str,
                {
                    "type": "card",
                    "session_key": sess_key,
                    "kind": norm_kind,
                    "term": clean_term,
                    "meaning_zh": clean_meaning,
                    "context": clean_ctx,
                    "topic": self._topic,
                    "ts": now_iso,
                },
            )
            if sess_key and clean_ctx and clean_ctx != "来自最近对话":
                last_moku = self._active_session_turns[-1]["text"] if self._active_session_turns else ""
                if clean_ctx.strip().lower() != str(last_moku).strip().lower():
                    quote_text = f"{clean_ctx} ({clean_term}: {clean_meaning})"
                    quote_turn = {
                        "ts": now_iso,
                        "speaker": "user_quote",
                        "text": normalize_phrase(quote_text, max_len=240),
                        "gap_s": 0.0,
                        "interrupted": False,
                    }
                    self._active_session_turns.append(quote_turn)
                    if len(self._active_session_turns) > 200:
                        self._active_session_turns = self._active_session_turns[-200:]
            self._save_persisted_locked()

        synced = False
        if self.server_client is not None and getattr(self.server_client, "configured", False):
            resp = self.server_client.push_vocab_card(
                clean_term,
                clean_meaning,
                clean_ctx,
                kind=norm_kind,
                source_session=sess_key,
            )
            synced = bool(resp and resp.get("ok"))
            with self._lock:
                self._server_synced = synced

        return {
            "ok": True,
            "card_id": card_id,
            "kind": norm_kind,
            "term": clean_term,
            "meaning_zh": clean_meaning,
            "saved": True,
            "synced": synced,
            "card_capture_seq": cap_seq,
        }

    def log_english_tip(self, user_said: str, native_way: str, reason: str = "") -> dict[str, Any]:
        said = normalize_phrase(user_said, max_len=100)
        native = normalize_phrase(native_way, max_len=100)
        why = normalize_phrase(reason, max_len=80)
        if not said or not native:
            raise ValueError("user_said and native_way are required")

        now_iso = dt.datetime.now().astimezone().isoformat(timespec="seconds")
        with self._lock:
            self._tips_count += 1
            tip_id = f"tip_{int(time.time() * 1000)}_{self._tips_count}"
            sess_key = self._active_session_key
            card = {
                "id": tip_id,
                "kind": "chinglish",
                "chinglish": said,
                "native": native,
                "tip": why or "来自实时对话纠错",
                "source_session": sess_key,
                "created_at": now_iso,
            }
            self._custom_cards.insert(0, card)
            self._card_index = 0
            self._cards_version += 1
            self._active_session_cards += 1
            self._working_until = max(self._working_until, time.monotonic() + 2.2)
            self._card_capture_seq += 1
            self._card_capture_term = normalize_phrase(native, max_len=24)
            self._card_capture_at = time.time()
            cap_seq = self._card_capture_seq
            self._append_jsonl_locked(
                self.tips_file,
                {
                    "id": tip_id,
                    "kind": "chinglish",
                    "user_said": said,
                    "native_way": native,
                    "reason": why,
                    "source_session": sess_key,
                    "ts": now_iso,
                },
            )
            if sess_key:
                quote_turn = {
                    "ts": now_iso,
                    "speaker": "user_quote",
                    "text": normalize_phrase(f"{said} -> {native}", max_len=240),
                    "gap_s": 0.0,
                    "interrupted": False,
                }
                self._active_session_turns.append(quote_turn)
                if len(self._active_session_turns) > 200:
                    self._active_session_turns = self._active_session_turns[-200:]
                self._append_chat_log_file_locked(
                    self._active_session_date or dt.date.today().isoformat(),
                    {
                        "type": "turn",
                        "session_key": sess_key,
                        "topic": self._topic,
                        **quote_turn,
                    },
                )
            self._save_persisted_locked()
            short_native = native if len(native) <= 24 else native[:21].rstrip() + "..."
            bubble = normalize_phrase(f'Try: "{short_native}"', max_len=64)
            self._mood = "sorry"
            self._phrase = bubble
            self._mood_revert_at = None
            self._revert_mood = None
            self._revert_phrase = None
            self._mood_updated_at = time.time()

        synced = False
        if self.server_client is not None and getattr(self.server_client, "configured", False):
            resp = self.server_client.push_tip(said, native, why, kind="chinglish", source_session=sess_key)
            synced = bool(resp and resp.get("ok"))
            with self._lock:
                self._server_synced = synced

        return {
            "ok": True,
            "tip_id": tip_id,
            "saved": True,
            "synced": synced,
            "mood": self._mood,
            "phrase": self._phrase,
            "card_capture_seq": cap_seq,
        }

    def finish_session(
        self,
        summary: str,
        mode: str = "audio",
        missed_cards: list[dict[str, Any]] | None = None,
        now_dt: dt.datetime | None = None,
    ) -> dict[str, Any]:
        clean_summary = normalize_phrase(summary, max_len=160)
        if not clean_summary:
            raise ValueError("summary is required")
        clean_mode = str(mode or "audio").strip().lower()
        if clean_mode not in ("audio", "omni"):
            clean_mode = "audio"

        saved_missed: list[dict[str, Any]] = []
        if isinstance(missed_cards, list):
            for item in missed_cards[:3]:
                if not isinstance(item, dict):
                    continue
                term = str(item.get("term") or "").strip()
                meaning_zh = str(item.get("meaning_zh") or "").strip()
                if not term or not meaning_zh:
                    continue
                try:
                    self.save_vocab_card(
                        term=term,
                        meaning_zh=meaning_zh,
                        context=str(item.get("context") or ""),
                        kind=str(item.get("kind") or "vocab"),
                    )
                    saved_missed.append(
                        {
                            "term": term,
                            "meaning_zh": meaning_zh,
                            "context": str(item.get("context") or ""),
                            "kind": str(item.get("kind") or "vocab"),
                        }
                    )
                except ValueError:
                    continue

        ref_dt = now_dt or dt.datetime.now().astimezone()
        if ref_dt.tzinfo is None:
            ref_dt = ref_dt.replace(tzinfo=dt.datetime.now().astimezone().tzinfo)
        today_obj = ref_dt.date()
        today_str = today_obj.isoformat()
        now_iso = ref_dt.isoformat(timespec="seconds")
        with self._lock:
            sess_key = self._active_session_key
            new_streak, is_new_day = compute_streak_on_practice(
                self._last_practice_date,
                self._streak_days,
                today=today_obj,
            )
            if is_new_day:
                self._streak_days = new_streak
                self._total_practice_days += 1
                self._last_practice_date = today_str
                self._flame_burst_seq += 1
            self._last_practice_at = now_iso
            self._sessions_count += 1
            self._session_finished = True
            session_metrics = self._build_session_metrics_locked()
            entry = {
                "session_no": self._sessions_count,
                "mode": clean_mode,
                "summary": clean_summary,
                "streak_days": self._streak_days,
                "total_practice_days": self._total_practice_days,
                "missed_saved": len(saved_missed),
                "metrics": session_metrics,
                "ts": now_iso,
            }
            self._append_jsonl_locked(self.sessions_file, entry)
            self._save_persisted_locked()
            self._mood = "thanks"
            self._phrase = DEFAULT_MOOD_PHRASES["thanks"]
            self._mood_revert_at = None
            self._revert_mood = None
            self._revert_phrase = None
            self._mood_updated_at = time.time()
            streak_days = self._streak_days
            total_days = self._total_practice_days
            sessions_count = self._sessions_count

        synced = False
        if self.server_client is not None and getattr(self.server_client, "configured", False):
            resp = self.server_client.push_finish_session(
                clean_summary,
                clean_mode,
                missed_cards=saved_missed or None,
                session_key=sess_key,
                metrics=session_metrics,
            )
            synced = bool(resp and resp.get("ok"))
            if synced:
                with self._lock:
                    self._merge_remote_streak_locked(resp)
                    streak_days = effective_streak_days(self._last_practice_date, self._streak_days, today=today_obj)
                    total_days = self._total_practice_days
                    pending_outbox = int(self.server_client.outbox_count()) if hasattr(self.server_client, "outbox_count") else 0
                    self._server_synced = (pending_outbox == 0) and (not bool(getattr(self.server_client, "auth_error", False)))
                    self._save_persisted_locked()

        return {
            "ok": True,
            "streak_days": streak_days,
            "total_practice_days": total_days,
            "sessions_count": sessions_count,
            "mode": clean_mode,
            "missed_saved": len(saved_missed),
            "synced": synced,
            "mood": self._mood,
            "phrase": self._phrase,
        }

    def auto_finish_session_if_needed(
        self,
        mode: str = "audio",
        min_turns: int = 2,
        min_duration_s: float = 20.0,
    ) -> dict[str, Any] | None:
        """Fallback finish_session when user manually taps Stop after meaningful practice."""
        clean_mode = "omni" if str(mode or "").strip().lower() == "omni" else "audio"
        with self._lock:
            if self._session_finished:
                return None
            duration_s = max(0.0, time.monotonic() - self._session_started_at) if self._session_started_at else 0.0
            turns = int(self._session_moku_turns)
            cards = int(self._active_session_cards)
            if turns < int(min_turns) and duration_s < float(min_duration_s) and cards <= 0:
                return None
            dur_int = int(round(duration_s))
            dur_str = f"{dur_int // 60}m{dur_int % 60:02d}s" if dur_int >= 60 else f"{dur_int}s"
            if self._practice_card and self._practice_card.get("term"):
                term = normalize_phrase(str(self._practice_card["term"]), max_len=48)
                auto_summary = f"Practiced flashcard '{term}' ({turns} turns, {dur_str})"
            elif clean_mode == "omni":
                v_calls = int(self._session_vision_calls)
                auto_summary = f"Show & Tell session ({turns} turns, {v_calls} snaps, {dur_str})"
            else:
                short_topic = normalize_phrase(self._topic, max_len=64)
                auto_summary = f"Speaking practice: {short_topic} ({turns} turns, {dur_str})"
        return self.finish_session(auto_summary, mode=clean_mode)

    def record_frame_fps(self, fps: float) -> None:
        with self._lock:
            self._fps = round(max(0.0, float(fps)), 2)

    def set_voice_level(self, level: float) -> None:
        v = max(0.0, min(1.0, float(level)))
        with self._lock:
            self._voice_level = v

    def set_renderer(self, name: str) -> None:
        with self._lock:
            self._renderer = str(name or "frames")

    def trigger_poke(self) -> dict[str, Any]:
        with self._lock:
            self._poke_seq += 1
            return {"ok": True, "poke_seq": self._poke_seq}

    def trigger_pet(self) -> dict[str, Any]:
        with self._lock:
            self._pet_seq += 1
            return {"ok": True, "pet_seq": self._pet_seq}

    def trigger_shake(self) -> dict[str, Any]:
        with self._lock:
            self._shake_seq += 1
            return {"ok": True, "shake_seq": self._shake_seq}

    def trigger_flame_burst(self) -> dict[str, Any]:
        with self._lock:
            self._flame_burst_seq += 1
            return {"ok": True, "flame_burst_seq": self._flame_burst_seq}

    def set_speaking(self, active: bool, duration_s: float | None = None) -> dict[str, Any]:
        now = time.monotonic()
        with self._lock:
            if active:
                self._speaking_active = True
                if duration_s is not None and duration_s > 0:
                    self._speaking_until = max(self._speaking_until, now + float(duration_s))
                else:
                    self._speaking_until = 0.0
            else:
                self._speaking_active = False
                self._speaking_until = 0.0
            is_on = self._speaking_active and (self._speaking_until <= 0.0 or now < self._speaking_until)
            return {"ok": True, "speaking_active": is_on}

    def trigger_working(self, duration_s: float = 2.2) -> dict[str, Any]:
        dur = float(duration_s)
        with self._lock:
            if dur <= 0.0:
                self._working_until = 0.0
                return {"ok": True, "working_active": False}
            self._working_until = max(self._working_until, time.monotonic() + dur)
            return {"ok": True, "working_active": True}

    def set_spoken_text(self, text: str, append: bool = False) -> None:
        cleaned = normalize_phrase(text, max_len=420)
        if not cleaned:
            return
        with self._lock:
            if append and self._spoken_text:
                self._spoken_text = normalize_phrase(f"{self._spoken_text} {cleaned}", max_len=420)
            else:
                self._spoken_text = cleaned
            self._spoken_updated_at = time.time()
            self._phrase = self._spoken_text

    def snapshot(self, now_dt: dt.datetime | None = None) -> dict[str, Any]:
        with self._lock:
            cards = self._build_cards_locked()
            idx = self._card_index % len(cards) if cards else 0
            current = dict(cards[idx]) if cards else None
            mastered_count = sum(1 for c in cards if c["mastered"])
            pending_count = len(cards) - mastered_count
            elapsed = round(max(0.0, time.monotonic() - self._session_started_at), 1) if self._session_started_at else 0.0
            srv_url = getattr(self.server_client, "server_url", "") if self.server_client is not None else ""
            ref_dt = now_dt or dt.datetime.now().astimezone()
            eff_streak = effective_streak_days(self._last_practice_date, self._streak_days, today=ref_dt.date())
            flame_status, hours_since = compute_flame_status(
                self._last_practice_date,
                self._last_practice_at,
                now_dt=ref_dt,
            )
            sync_status, outbox_pending = self._sync_status_locked()
            return {
                "ok": True,
                "mood": self._mood,
                "phrase": self._phrase,
                "mode": self._mode,
                "session_mode": self._session_mode,
                "session_phase": self._session_phase,
                "session_elapsed_s": elapsed,
                "mood_updated_at": round(self._mood_updated_at, 3),
                "fps": self._fps,
                "uptime_s": round(time.monotonic() - self.started_at, 1),
                "streak_days": eff_streak,
                "total_practice_days": self._total_practice_days,
                "last_practice_date": self._last_practice_date,
                "last_practice_at": self._last_practice_at,
                "flame_status": flame_status,
                "hours_since_practice": hours_since,
                "tips_count": self._tips_count,
                "sessions_count": self._sessions_count,
                "card_index": idx + 1 if cards else 0,
                "cards_total": len(cards),
                "mastered_count": mastered_count,
                "pending_count": pending_count,
                "archived_count": sum(1 for c in self._build_all_cards_locked() if c["archived"]),
                "current_card": current,
                "topic": self._topic,
                "server_synced": sync_status == "synced",
                "sync_status": sync_status,
                "outbox_pending": outbox_pending,
                "server_url": srv_url,
                "volume": self._volume,
                "speed": self._speed,
                "speed_label": SPEED_LABELS.get(self._speed, "正常"),
                "session_applied_speed": self._session_applied_speed,
                "controls_open": self._controls_open,
                "speed_dirty_in_session": self._speed_dirty_in_session,
                "pending_speed_sync": bool(self._pending_speed_sync),
                "voice_level": round(self._voice_level, 2),
                "renderer": self._renderer,
                "poke_seq": self._poke_seq,
                "pet_seq": self._pet_seq,
                "shake_seq": self._shake_seq,
                "flame_burst_seq": self._flame_burst_seq,
                "speaking_active": bool(
                    self._speaking_active
                    and (self._speaking_until <= 0.0 or time.monotonic() < self._speaking_until)
                ),
                "working_active": bool(time.monotonic() < self._working_until),
                "vision_busy": bool(self._vision_busy_count > 0),
                "spoken_text": self._spoken_text,
                "spoken_updated_at": round(self._spoken_updated_at, 3),
                "card_capture_seq": self._card_capture_seq,
                "card_capture_term": self._card_capture_term,
                "card_capture_at": round(self._card_capture_at, 3),
                "cam_snap_seq": self._cam_snap_seq,
                "cam_snap_source": self._cam_snap_source,
                "cam_snap_bytes": self._cam_snap_bytes,
                "cam_snap_at": round(self._cam_snap_at, 3),
                "cam_snap_model": self._cam_snap_model,
                "practice_card": dict(self._practice_card) if self._practice_card is not None else None,
            }
