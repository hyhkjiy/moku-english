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

DEFAULT_MOOD_PHRASES = {
    "angry": "No Chinese! Try EN",
    "blush": "Aww, thanks!",
    "cheer": "Nailed it! +1 Flame",
    "cry": "Oops, try again?",
    "happy": "Nice! Tell me more",
    "hug": "Hey! Ready to chat?",
    "melt": "Feed me English!",
    "ok": "Got it! Well said",
    "sleepy": "Waking up...",
    "sorry": 'Try: "I\'m swamped"',
    "thanks": "Great talk today!",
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
    if key not in VALID_MOODS:
        raise ValueError(f"Unsupported mood: {mood!r}")
    return key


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
        self._last_practice_date = ""
        self._custom_cards: list[dict[str, Any]] = []
        self._mastered_ids: set[str] = set()
        self._card_index = 0
        self._tips_count = 0
        self._sessions_count = 0
        self._fps = 0.0
        self._topic = DEFAULT_TOPIC
        self._server_synced = False
        self._volume = 76
        self._last_nonzero_volume = 76
        self._speed = "normal"
        self._controls_open = False
        self._speed_dirty_in_session = False
        self._voice_level = 0.0
        self._renderer = "frames"
        self._poke_seq = 0
        self._spoken_text = ""
        self._spoken_updated_at = 0.0
        self._offline_topic_idx = 0

        self._load_persisted()
        if initial_volume is not None:
            v = max(0, min(100, int(initial_volume)))
            self._volume = v
            if v > 0:
                self._last_nonzero_volume = v

    def _build_cards_locked(self) -> list[dict[str, Any]]:
        cards: list[dict[str, Any]] = []
        seen: set[str] = set()
        for raw in list(self._custom_cards) + list(DEFAULT_FLASHCARDS):
            cid = str(raw.get("id") or "")
            if not cid or cid in seen:
                continue
            seen.add(cid)
            cards.append(
                {
                    "id": cid,
                    "chinglish": str(raw.get("chinglish") or ""),
                    "native": str(raw.get("native") or ""),
                    "tip": str(raw.get("tip") or ""),
                    "mastered": cid in self._mastered_ids,
                }
            )
        return cards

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
        self._last_practice_date = str(raw.get("last_practice_date") or "")
        mastered = raw.get("mastered_ids")
        if isinstance(mastered, list):
            self._mastered_ids = {str(x) for x in mastered if x}
        custom = raw.get("custom_cards")
        if isinstance(custom, list):
            self._custom_cards = [c for c in custom if isinstance(c, dict) and c.get("id") and c.get("native")]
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
            "last_practice_date": self._last_practice_date,
            "mastered_ids": sorted(self._mastered_ids),
            "custom_cards": self._custom_cards[:50],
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

    def sync_from_server(self) -> bool:
        """Pull mission & flashcards from Moku Server and flush any queued offline writes."""
        client = self.server_client
        if client is None or not getattr(client, "configured", False):
            return False
        client.flush_outbox()
        mission = client.fetch_mission()
        cards = client.fetch_flashcards()
        if mission is None and cards is None:
            with self._lock:
                self._server_synced = False
            return False
        with self._lock:
            if isinstance(mission, dict):
                topic = mission.get("topic")
                if isinstance(topic, str) and topic.strip():
                    self._topic = normalize_phrase(topic, max_len=120)
                if "streak_days" in mission:
                    self._streak_days = max(self._streak_days, int(mission.get("streak_days") or 0))
            if isinstance(cards, list) and cards:
                custom: list[dict[str, Any]] = []
                mastered: set[str] = set()
                default_ids = {c["id"] for c in DEFAULT_FLASHCARDS}
                for item in cards:
                    if not isinstance(item, dict) or not item.get("id"):
                        continue
                    cid = str(item["id"])
                    if item.get("mastered"):
                        mastered.add(cid)
                    if cid not in default_ids:
                        custom.append(
                            {
                                "id": cid,
                                "chinglish": str(item.get("chinglish") or item.get("user_said") or ""),
                                "native": str(item.get("native") or item.get("native_way") or ""),
                                "tip": str(item.get("tip") or item.get("reason") or ""),
                            }
                        )
                self._custom_cards = custom[:50]
                self._mastered_ids = mastered
            self._server_synced = True
            self._save_persisted_locked()
        return True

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
            self._speed_dirty_in_session = False
            self._spoken_text = ""
            self._spoken_updated_at = 0.0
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
            self._speed_dirty_in_session = False
            self._spoken_text = ""
            self._spoken_updated_at = 0.0
            if error:
                self._mood = "cry"
                self._phrase = normalize_phrase(error, max_len=36)
                self._mood_revert_at = time.monotonic() + 3.0
                self._revert_mood = "happy"
                self._revert_phrase = "Tap for a quick flashcard"
            elif self._mood != "thanks":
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

    def set_speed(self, speed: str) -> dict[str, Any]:
        key = str(speed or "").strip().lower()
        if key not in VALID_SPEEDS:
            raise ValueError(f"Unsupported speed: {speed!r}")
        with self._lock:
            changed = key != self._speed
            self._speed = key
            if changed and self._mode == "session":
                self._speed_dirty_in_session = True
            self._save_persisted_locked()
            return {
                "ok": True,
                "speed": self._speed,
                "speed_label": SPEED_LABELS[self._speed],
                "speed_dirty_in_session": self._speed_dirty_in_session,
            }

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

    def current_flashcard(self) -> dict[str, Any]:
        with self._lock:
            cards = self._build_cards_locked()
            if not cards:
                return {"id": "", "chinglish": "", "native": "", "tip": "", "mastered": False, "index": 0, "total": 0}
            idx = self._card_index % len(cards)
            self._card_index = idx
            card = dict(cards[idx])
            card["index"] = idx + 1
            card["total"] = len(cards)
            card["mastered_count"] = sum(1 for c in cards if c["mastered"])
            card["pending_count"] = sum(1 for c in cards if not c["mastered"])
            return card

    def next_flashcard(self) -> dict[str, Any]:
        with self._lock:
            cards = self._build_cards_locked()
            if cards:
                self._card_index = (self._card_index + 1) % len(cards)
            return self.current_flashcard()

    def master_current_flashcard(self) -> dict[str, Any]:
        with self._lock:
            cards = self._build_cards_locked()
            mastered_id = ""
            if cards:
                idx = self._card_index % len(cards)
                mastered_id = cards[idx]["id"]
                self._mastered_ids.add(mastered_id)
                self._card_index = (idx + 1) % len(cards)
            self._mode = "desk"
            self._save_persisted_locked()
            self._mood = "cheer"
            self._phrase = "Nailed it! +1"
            self._mood_updated_at = time.time()
            self._mood_revert_at = time.monotonic() + 2.5
            self._revert_mood = "happy"
            self._revert_phrase = "Tap for a quick flashcard"
            result = {
                "ok": True,
                "mastered_id": mastered_id,
                "mastered_count": sum(1 for c in self._build_cards_locked() if c["mastered"]),
                "mood": self._mood,
                "phrase": self._phrase,
                "mode": self._mode,
            }
        if mastered_id and self.server_client is not None:
            threading.Thread(
                target=lambda: self.server_client.mark_mastered(mastered_id, True),
                daemon=True,
            ).start()
        return result

    def get_today_mission(self) -> dict[str, Any]:
        if self.server_client is not None and getattr(self.server_client, "configured", False):
            remote = self.server_client.fetch_mission()
            if isinstance(remote, dict) and remote.get("ok"):
                with self._lock:
                    if remote.get("topic"):
                        self._topic = normalize_phrase(remote["topic"], max_len=120)
                    if "streak_days" in remote:
                        self._streak_days = max(self._streak_days, int(remote.get("streak_days") or 0))
                    self._server_synced = True
                return {
                    "ok": True,
                    "topic": normalize_phrase(remote.get("topic") or self._topic, max_len=140),
                    "opener_vibe": str(remote.get("opener_vibe") or OPENER_VIBES[0]),
                    "alt_topics": [normalize_phrase(t, max_len=90) for t in list(remote.get("alt_topics") or [])[:2]],
                    "streak_days": int(remote.get("streak_days") or self._streak_days),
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
            return {
                "ok": True,
                "topic": topic,
                "opener_vibe": vibe,
                "alt_topics": [normalize_phrase(t, max_len=90) for t in alts],
                "streak_days": self._streak_days,
                "pending_cards": len(unmastered),
                "speaking_speed": self._speed,
                "review_cards": review,
            }

    def log_english_tip(self, user_said: str, native_way: str, reason: str = "") -> dict[str, Any]:
        said = normalize_phrase(user_said, max_len=100)
        native = normalize_phrase(native_way, max_len=100)
        why = normalize_phrase(reason, max_len=80)
        if not said or not native:
            raise ValueError("user_said and native_way are required")

        now_iso = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
        with self._lock:
            self._tips_count += 1
            tip_id = f"tip_{int(time.time() * 1000)}_{self._tips_count}"
            card = {
                "id": tip_id,
                "chinglish": said,
                "native": native,
                "tip": why or "来自实时对话纠错",
            }
            self._custom_cards.insert(0, card)
            self._card_index = 0
            self._append_jsonl_locked(
                self.tips_file,
                {
                    "id": tip_id,
                    "user_said": said,
                    "native_way": native,
                    "reason": why,
                    "ts": now_iso,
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
            resp = self.server_client.push_tip(said, native, why)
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
        }

    def finish_session(self, summary: str, mode: str = "audio") -> dict[str, Any]:
        clean_summary = normalize_phrase(summary, max_len=160)
        if not clean_summary:
            raise ValueError("summary is required")
        clean_mode = str(mode or "audio").strip().lower()
        if clean_mode not in ("audio", "omni"):
            clean_mode = "audio"

        today_str = dt.date.today().isoformat()
        now_iso = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
        with self._lock:
            if self._last_practice_date != today_str:
                self._streak_days += 1
                self._last_practice_date = today_str
            self._sessions_count += 1
            entry = {
                "session_no": self._sessions_count,
                "mode": clean_mode,
                "summary": clean_summary,
                "streak_days": self._streak_days,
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
            sessions_count = self._sessions_count

        synced = False
        if self.server_client is not None and getattr(self.server_client, "configured", False):
            resp = self.server_client.push_finish_session(clean_summary, clean_mode)
            synced = bool(resp and resp.get("ok"))
            if synced and "streak_days" in resp:
                with self._lock:
                    self._streak_days = max(self._streak_days, int(resp["streak_days"] or 0))
                    streak_days = self._streak_days
                    self._server_synced = True
                    self._save_persisted_locked()

        return {
            "ok": True,
            "streak_days": streak_days,
            "sessions_count": sessions_count,
            "mode": clean_mode,
            "synced": synced,
            "mood": self._mood,
            "phrase": self._phrase,
        }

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

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            cards = self._build_cards_locked()
            idx = self._card_index % len(cards) if cards else 0
            current = dict(cards[idx]) if cards else None
            mastered_count = sum(1 for c in cards if c["mastered"])
            pending_count = len(cards) - mastered_count
            elapsed = round(max(0.0, time.monotonic() - self._session_started_at), 1) if self._session_started_at else 0.0
            srv_url = getattr(self.server_client, "server_url", "") if self.server_client is not None else ""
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
                "streak_days": self._streak_days,
                "last_practice_date": self._last_practice_date,
                "tips_count": self._tips_count,
                "sessions_count": self._sessions_count,
                "card_index": idx + 1 if cards else 0,
                "cards_total": len(cards),
                "mastered_count": mastered_count,
                "pending_count": pending_count,
                "current_card": current,
                "topic": self._topic,
                "server_synced": self._server_synced,
                "server_url": srv_url,
                "volume": self._volume,
                "speed": self._speed,
                "speed_label": SPEED_LABELS.get(self._speed, "正常"),
                "controls_open": self._controls_open,
                "speed_dirty_in_session": self._speed_dirty_in_session,
                "voice_level": round(self._voice_level, 2),
                "renderer": self._renderer,
                "poke_seq": self._poke_seq,
                "spoken_text": self._spoken_text,
                "spoken_updated_at": round(self._spoken_updated_at, 3),
            }
