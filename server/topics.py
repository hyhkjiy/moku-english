#!/usr/bin/env python3
"""Free English conversation topics fetcher (Hacker News with offline fallback)."""
from __future__ import annotations

import json
import urllib.request
from typing import Any

FALLBACK_TOPICS: tuple[dict[str, str], ...] = (
    {
        "title": "What made you smile or annoyed at your desk today?",
        "summary": "Warm up with 3 short sentences about your day and one small win.",
        "url": "",
        "source": "builtin",
    },
    {
        "title": "Show Moku one thing on your desk and explain why you keep it.",
        "summary": "Great for omni mode: describe its color, story, or daily habit.",
        "url": "",
        "source": "builtin",
    },
    {
        "title": "Coffee vs. tea: which keeps you focused longer?",
        "summary": "Practice stating a preference and giving two quick reasons.",
        "url": "",
        "source": "builtin",
    },
    {
        "title": "If you had a free Saturday with no phone, what would you do?",
        "summary": "Practice hypothetical sentences with 'I would...' and 'I'd rather...'.",
        "url": "",
        "source": "builtin",
    },
    {
        "title": "What is one tool or gadget that actually saves you time?",
        "summary": "Explain how you use it in plain everyday English.",
        "url": "",
        "source": "builtin",
    },
)

HN_TOP_URL = "https://hacker-news.firebaseio.com/v0/topstories.json"
HN_ITEM_URL = "https://hacker-news.firebaseio.com/v0/item/{item_id}.json"


def _fetch_json(url: str, timeout: float) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": "moku-english/0.1"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_hn_topics(limit: int = 5, timeout: float = 5.0) -> list[dict[str, str]]:
    """Fetch top Hacker News titles as bite-sized English speaking topics."""
    results: list[dict[str, str]] = []
    try:
        ids = _fetch_json(HN_TOP_URL, timeout=timeout)
        if not isinstance(ids, list):
            return list(FALLBACK_TOPICS[:limit])
        for item_id in ids[: max(limit * 3, 12)]:
            if len(results) >= limit:
                break
            try:
                item = _fetch_json(HN_ITEM_URL.format(item_id=int(item_id)), timeout=timeout)
            except Exception:
                continue
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "").strip()
            if not title or len(title) > 120:
                continue
            if title.lower().startswith(("show hn:", "ask hn:")):
                summary = "Share your quick reaction in 2 simple English sentences."
            else:
                summary = "Try summarizing what this sounds like and whether you care."
            results.append(
                {
                    "title": title,
                    "summary": summary,
                    "url": str(item.get("url") or f"https://news.ycombinator.com/item?id={item_id}"),
                    "source": "hn",
                }
            )
    except Exception:
        return list(FALLBACK_TOPICS[:limit])

    return results if results else list(FALLBACK_TOPICS[:limit])
