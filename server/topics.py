#!/usr/bin/env python3
"""Free English conversation topics pool (24 curated topics + Hacker News fetcher)."""
from __future__ import annotations

import json
import urllib.request
from typing import Any

OPENER_VIBES: tuple[str, ...] = (
    "curious_friend",
    "playful_tease",
    "quick_story",
    "hot_take",
    "mini_roleplay",
    "show_and_tell",
)

FALLBACK_TOPICS: tuple[dict[str, str], ...] = (
    {
        "title": "Grab the weirdest thing on your desk and sell it to me in 15 seconds!",
        "summary": "Show & Tell pitch: name one funny feature and one absurd price.",
        "url": "",
        "source": "builtin",
    },
    {
        "title": "Coffee vs. tea vs. sheer willpower: what runs your morning?",
        "summary": "Pick a side and defend your choice with one dramatic reason.",
        "url": "",
        "source": "builtin",
    },
    {
        "title": "Would you rather have a 4-day work week or work from anywhere forever?",
        "summary": "Practice 'I'd rather...' and explain the trade-off.",
        "url": "",
        "source": "builtin",
    },
    {
        "title": "What is one tiny bug or annoyance today that nearly broke your patience?",
        "summary": "Vent casually in English — Moku is totally on your side.",
        "url": "",
        "source": "builtin",
    },
    {
        "title": "Quick roleplay: you're ordering food at a noisy cafe in New York!",
        "summary": "Moku plays the impatient barista. Ask for one custom change.",
        "url": "",
        "source": "builtin",
    },
    {
        "title": "If you won a free weekend flight tomorrow, where are you landing?",
        "summary": "Name the city, first meal you'd eat, and who you'd text.",
        "url": "",
        "source": "builtin",
    },
    {
        "title": "What app or gadget do you secretly rely on every single day?",
        "summary": "Describe what makes it indispensable in plain English.",
        "url": "",
        "source": "builtin",
    },
    {
        "title": "Unpopular opinion time: what overrated food or movie do you dislike?",
        "summary": "Use 'Honestly...' or 'To be fair...' and make your case.",
        "url": "",
        "source": "builtin",
    },
    {
        "title": "Show Moku your mug, bottle, or keyboard and tell its backstory.",
        "summary": "How did you get it? Would you buy it again?",
        "url": "",
        "source": "builtin",
    },
    {
        "title": "Are you an early bird or a certified night owl?",
        "summary": "Explain when your brain actually wakes up and what ruins your sleep.",
        "url": "",
        "source": "builtin",
    },
    {
        "title": "You just bumped into your old classmate at the airport. Break the ice!",
        "summary": "Mini small-talk challenge: ask two warm, natural questions.",
        "url": "",
        "source": "builtin",
    },
    {
        "title": "What is the best meal you had this week—home-cooked or takeout?",
        "summary": "Describe the flavor, texture, or why it hit the spot.",
        "url": "",
        "source": "builtin",
    },
    {
        "title": "If AI handled one boring chore forever, which one goes first?",
        "summary": "Pick laundry, emails, cooking, or commuting and complain dramatically.",
        "url": "",
        "source": "builtin",
    },
    {
        "title": "Tell me about a hobby you dropped—or one you want to pick back up.",
        "summary": "Practice 'I used to...' and 'I've been meaning to...'.",
        "url": "",
        "source": "builtin",
    },
    {
        "title": "Quick debate: physical books, e-readers, or audiobooks?",
        "summary": "Defend your favorite format and roast the worst one.",
        "url": "",
        "source": "builtin",
    },
    {
        "title": "Describe the view right outside your window without saying the city name.",
        "summary": "Let Moku guess the weather, vibe, and time of day!",
        "url": "",
        "source": "builtin",
    },
    {
        "title": "What song, podcast, or video have you replayed way too many times?",
        "summary": "Explain the mood it puts you in without spoiling everything.",
        "url": "",
        "source": "builtin",
    },
    {
        "title": "Imagine you have to cancel dinner plans politely with a friend.",
        "summary": "Practice natural, warm excuses instead of blunt textbook lines.",
        "url": "",
        "source": "builtin",
    },
    {
        "title": "What is one purchase under 100 RMB that wildly improved your life?",
        "summary": "Recommend it like a skeptical friend just asked if it's worth it.",
        "url": "",
        "source": "builtin",
    },
    {
        "title": "Rainy Sunday afternoon: cozy nap, deep cleaning, or binge-watching?",
        "summary": "Walk Moku through your ideal zero-pressure weekend plan.",
        "url": "",
        "source": "builtin",
    },
    {
        "title": "Would you rather speak every language fluently or play every instrument?",
        "summary": "Make your pick and tell me the very first thing you'd do.",
        "url": "",
        "source": "builtin",
    },
    {
        "title": "Explain what you do for work as if Moku were a curious 10-year-old!",
        "summary": "No jargon allowed—only simple, vivid everyday English.",
        "url": "",
        "source": "builtin",
    },
    {
        "title": "Quick memory lane: what's a small childhood snack you still miss?",
        "summary": "Describe where you bought it and how it tasted.",
        "url": "",
        "source": "builtin",
    },
    {
        "title": "If we could teleport to any street market for dinner right now, where?",
        "summary": "Practice food ordering words and vivid sensory descriptions.",
        "url": "",
        "source": "builtin",
    },
)

HN_TOP_URL = "https://hacker-news.firebaseio.com/v0/topstories.json"
HN_ITEM_URL = "https://hacker-news.firebaseio.com/v0/item/{item_id}.json"


def _fetch_json(url: str, timeout: float) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": "moku-english/0.2"})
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
