#!/usr/bin/env python3
"""Optional OpenAI-compatible LLM review enrichment for Moku English."""
from __future__ import annotations

import json
import urllib.request
from typing import Any


def generate_review_notes(
    summary: str,
    tips: list[dict[str, Any]],
    base_url: str,
    api_key: str,
    model: str,
    timeout: float = 15.0,
) -> str | None:
    """Generate concise follow-up questions and recap notes. Returns None if disabled or on error."""
    key = (api_key or "").strip()
    if not key:
        return None
    endpoint = (base_url or "https://api.modelbest.cn/v1").rstrip("/") + "/chat/completions"
    tips_text = "\n".join(
        f"- {t.get('user_said', '')} -> {t.get('native_way', '')}" for t in tips[:5]
    ) or "- (no new tips recorded)"
    user_prompt = (
        f"Session summary: {summary}\n"
        f"Recent expressions:\n{tips_text}\n\n"
        "Write a concise Markdown note (under 120 words) in Chinese+English with:\n"
        "1. 1 encouraging sentence\n"
        "2. 2 bite-sized follow-up English speaking prompts for tomorrow"
    )
    payload = {
        "model": model or "MiniCPM5-15B-A2.5B",
        "messages": [
            {"role": "system", "content": "You are Moku, a warm concise English speaking coach."},
            {"role": "user", "content": user_prompt},
        ],
        "max_tokens": 220,
        "temperature": 0.6,
    }
    try:
        req = urllib.request.Request(
            endpoint,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {key}",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        choices = data.get("choices") or []
        if not choices:
            return None
        content = choices[0].get("message", {}).get("content", "")
        return str(content).strip() or None
    except Exception:
        return None


_TRIVIAL_VOCAB_TERMS = frozenset(
    {
        "mini",
        "ok",
        "okay",
        "yes",
        "no",
        "hi",
        "hey",
        "hello",
        "bye",
        "good",
        "nice",
        "great",
        "cool",
        "big",
        "small",
        "very",
        "really",
        "thanks",
        "thank you",
        "sorry",
        "please",
        "what",
        "why",
        "how",
        "today",
        "tomorrow",
        "yesterday",
        "coffee",
        "water",
    }
)


def is_low_value_vocab_term(term: str) -> bool:
    norm = " ".join(str(term or "").strip().lower().split())
    if not norm or len(norm) <= 2:
        return True
    return norm in _TRIVIAL_VOCAB_TERMS


def extract_vocab_cards_from_turns(
    turns: list[dict[str, Any]],
    base_url: str,
    api_key: str,
    model: str,
    timeout: float = 15.0,
) -> list[dict[str, str]]:
    """Optional post-session extractor: returns 1-3 vocab/stuck cards or [] if disabled/unavailable."""
    key = (api_key or "").strip()
    if not key or not turns:
        return []
    endpoint = (base_url or "https://api.modelbest.cn/v1").rstrip("/") + "/chat/completions"
    convo_lines: list[str] = []
    for t in turns[-24:]:
        if not isinstance(t, dict):
            continue
        txt = str(t.get("text") or "").strip()
        if not txt:
            continue
        raw_spk = str(t.get("speaker") or "moku").strip().lower()
        spk = "User (captured quote)" if raw_spk == "user_quote" else ("User" if raw_spk == "user" else "Moku")
        gap = t.get("gap_s")
        meta = f" (pause {gap}s)" if isinstance(gap, (int, float)) and gap >= 6.0 else ""
        convo_lines.append(f"{spk}{meta}: {txt}")
    if not convo_lines:
        return []
    convo_text = "\n".join(convo_lines)
    prompt = (
        "Note: This log mainly records Moku's spoken turns, pause lengths before turns, and any tool-captured user quotes "
        "(there is NO full ASR transcript of the user). Do NOT invent unseen user sentences.\n"
        "Extract 0 to 3 genuinely useful idiomatic phrases, phrasal verbs, collocations, or non-trivial words that a Chinese "
        "intermediate English learner can review (prioritize expressions Moku used or questions right before long pauses >= 6s). "
        "NEVER extract ultra-basic beginner words like 'mini', 'hello', 'good', 'nice', 'big', 'small', 'coffee'.\n"
        "Return ONLY a JSON array of objects with keys: "
        '"term" (English word/phrase <= 40 chars), "meaning_zh" (concise Chinese meaning <= 30 chars), '
        '"context" (exact short sentence from the log <= 120 chars), "kind" ("vocab" or "stuck").\n\n'
        f"Log:\n{convo_text}"
    )
    payload = {
        "model": model or "MiniCPM5-15B-A2.5B",
        "messages": [
            {"role": "system", "content": "You output strict JSON arrays only, no markdown fences."},
            {"role": "user", "content": prompt},
        ],
        "max_tokens": 360,
        "temperature": 0.3,
    }
    try:
        req = urllib.request.Request(
            endpoint,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {key}",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        choices = data.get("choices") or []
        if not choices:
            return []
        raw = str(choices[0].get("message", {}).get("content", "")).strip()
        if raw.startswith("```"):
            raw = raw.strip("`").lstrip("json").strip()
        start = raw.find("[")
        end = raw.rfind("]")
        if start == -1 or end == -1 or end <= start:
            return []
        items = json.loads(raw[start : end + 1])
        if not isinstance(items, list):
            return []
        out: list[dict[str, str]] = []
        for item in items[:5]:
            if not isinstance(item, dict):
                continue
            term = str(item.get("term") or "").strip()
            meaning_zh = str(item.get("meaning_zh") or "").strip()
            if not term or not meaning_zh or is_low_value_vocab_term(term):
                continue
            kind = str(item.get("kind") or "vocab").strip().lower()
            if kind not in ("vocab", "stuck"):
                kind = "vocab"
            out.append(
                {
                    "term": term[:80],
                    "meaning_zh": meaning_zh[:60],
                    "context": str(item.get("context") or "").strip()[:160],
                    "kind": kind,
                }
            )
            if len(out) >= 3:
                break
        return out
    except Exception:
        return []
