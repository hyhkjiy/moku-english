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
