#!/usr/bin/env python3
"""English conversation topics pool (Riffle daily brief + Hacker News + 24 curated fallbacks)."""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlparse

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

_EMOJI_RE = re.compile(r"[\U00010000-\U0010ffff\u2600-\u27bf]+")
_RAW_URL_RE = re.compile(r"https?://\S+")
_NOISE_PREFIX_RE = re.compile(
    r"^(?:@[A-Za-z0-9_]+\s+)*(?:卧槽|我靠|天哪|救命|绝了|wtf|omg|breaking)[！!？?，,：:\s]*",
    re.IGNORECASE,
)


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        return None


def parse_env_file(path: Path) -> dict[str, str]:
    if not path.is_file():
        return {}
    values: dict[str, str] = {}
    try:
        for raw_line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            k = key.strip()
            v = val.strip()
            if len(v) >= 2 and ((v[0] == '"' and v[-1] == '"') or (v[0] == "'" and v[-1] == "'")):
                v = v[1:-1]
            if k:
                values[k] = v
    except OSError:
        return {}
    return values


def _normalize_topic_sources(raw: str) -> list[str]:
    tokens = [t.strip().lower() for t in str(raw or "auto").split(",") if t.strip()]
    if not tokens or "auto" in tokens:
        return ["riffle", "hn"]
    valid = [t for t in tokens if t in ("riffle", "hn", "builtin")]
    return valid or ["hn"]


def resolve_riffle_config(
    repo_root: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Resolve optional Riffle brief feed config without requiring private dependencies."""
    src_env = dict(os.environ if env is None else env)
    sources = _normalize_topic_sources(src_env.get("MOKU_TOPIC_SOURCES", "auto"))
    out: dict[str, str] = {"sources": ",".join(sources)}
    if "riffle" not in sources:
        return out

    file_values: dict[str, str] = {}
    explicit_env_file = str(src_env.get("MOKU_RIFFLE_ENV_FILE", "")).strip()
    if explicit_env_file.lower() in ("none", "off", "false", "0"):
        cand_path = None
    elif explicit_env_file:
        cand_path = Path(explicit_env_file).expanduser()
    elif repo_root is not None and not str(src_env.get("RIFFLE_URL", "")).strip():
        sibling = repo_root.resolve().parent / "riffle" / ".env"
        cand_path = sibling if sibling.is_file() else None
    else:
        cand_path = None

    if cand_path is not None:
        file_values = parse_env_file(cand_path)

    base_url = str(src_env.get("RIFFLE_URL") or file_values.get("RIFFLE_URL") or "").strip().rstrip("/")
    client_id = str(src_env.get("CF_ACCESS_CLIENT_ID") or file_values.get("CF_ACCESS_CLIENT_ID") or "").strip()
    client_secret = str(
        src_env.get("CF_ACCESS_CLIENT_SECRET") or file_values.get("CF_ACCESS_CLIENT_SECRET") or ""
    ).strip()

    if not base_url:
        return out
    parsed = urlparse(base_url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return out
    if bool(client_id) != bool(client_secret):
        return out

    out["base_url"] = base_url
    out["client_id"] = client_id
    out["client_secret"] = client_secret
    return out


def strip_social_noise(text: str) -> str:
    s = _RAW_URL_RE.sub(" ", str(text or ""))
    s = _EMOJI_RE.sub(" ", s)
    s = " ".join(s.split()).strip()
    s = _NOISE_PREFIX_RE.sub("", s).strip()
    s = re.sub(r"[！!？?]{2,}", "!", s)
    return " ".join(s.split()).strip(" -·|，,。")


def _is_mostly_english(text: str) -> bool:
    ascii_alpha = sum(1 for ch in text if "A" <= ch <= "Z" or "a" <= ch <= "z")
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    total = ascii_alpha + cjk
    if total == 0:
        return True
    return (ascii_alpha / total) >= 0.6


def _pick_best_url(urls: Any) -> str:
    if not isinstance(urls, list):
        return ""
    cleaned = [str(u).strip() for u in urls if isinstance(u, str) and str(u).strip().startswith(("http://", "https://"))]
    for u in cleaned:
        host = (urlparse(u).hostname or "").lower()
        if host and host != "t.co":
            return u[:300]
    return cleaned[0][:300] if cleaned else ""


def _rewrite_topics_to_english_via_llm(
    candidates: list[dict[str, str]],
    llm_config: Mapping[str, str] | None,
    timeout: float = 8.0,
) -> list[dict[str, str]] | None:
    if not llm_config or not candidates:
        return None
    api_key = str(llm_config.get("api_key") or "").strip()
    if not api_key:
        return None
    endpoint = str(llm_config.get("base_url") or "https://api.modelbest.cn/v1").rstrip("/") + "/chat/completions"
    model = str(llm_config.get("model") or "MiniCPM5-15B-A2.5B").strip()
    compact = [
        {"idx": i, "headline": c["headline"][:100], "why": c["why"][:140]}
        for i, c in enumerate(candidates)
    ]
    prompt = (
        "Turn each tech/indie-dev reading brief item below into ONE lively, natural English conversation starter "
        "for a daily spoken English session (under 110 chars, punchy question or hot-take prompt, NO emojis). "
        "Return ONLY a JSON array of objects: [{\"idx\": 0, \"title\": \"...\"}].\n\n"
        f"Items:\n{json.dumps(compact, ensure_ascii=False)}"
    )
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": "Output strict JSON array only, no markdown fences."},
            {"role": "user", "content": prompt},
        ],
        "max_tokens": 360,
        "temperature": 0.4,
    }
    try:
        req = urllib.request.Request(
            endpoint,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        choices = data.get("choices") or []
        if not choices:
            return None
        raw = str(choices[0].get("message", {}).get("content") or "").strip()
        start, end = raw.find("["), raw.rfind("]")
        if start == -1 or end <= start:
            return None
        arr = json.loads(raw[start : end + 1])
        if not isinstance(arr, list):
            return None
        by_idx = {
            int(row["idx"]): strip_social_noise(str(row["title"]))
            for row in arr
            if isinstance(row, dict) and isinstance(row.get("idx"), int) and str(row.get("title") or "").strip()
        }
        if not by_idx:
            return None
        merged: list[dict[str, str]] = []
        for idx, cand in enumerate(candidates):
            en_title = by_idx.get(idx)
            if en_title and _is_mostly_english(en_title):
                merged.append(
                    {
                        "title": en_title[:135],
                        "summary": cand["summary"],
                        "url": cand["url"],
                        "source": "riffle",
                    }
                )
            else:
                merged.append(cand["fallback_topic"])
        return merged
    except Exception:
        return None


def build_riffle_topics_from_brief(
    payload: Mapping[str, Any],
    limit: int = 5,
    llm_config: Mapping[str, str] | None = None,
    timeout: float = 8.0,
) -> tuple[list[dict[str, str]], str]:
    """Convert a Riffle /api/brief/latest JSON payload into clean Moku conversation topics."""
    if not isinstance(payload, Mapping) or payload.get("schema_version") != 1:
        return [], ""
    brief_date = str(payload.get("date") or "").strip()
    date_tag = f" ({brief_date})" if re.fullmatch(r"\d{4}-\d{2}-\d{2}", brief_date) else ""

    clusters = payload.get("clusters") if isinstance(payload.get("clusters"), list) else []
    cluster_by_item: dict[str, Mapping[str, Any]] = {}
    for cl in clusters:
        if not isinstance(cl, Mapping):
            continue
        for iid in cl.get("item_ids") or []:
            if isinstance(iid, str) and iid not in cluster_by_item:
                cluster_by_item[iid] = cl

    candidates: list[dict[str, Any]] = []
    seen_headlines: set[str] = set()
    used_cluster_topics: set[str] = set()

    top_items = payload.get("top") if isinstance(payload.get("top"), list) else []
    for item in top_items:
        if len(candidates) >= limit or not isinstance(item, Mapping):
            break
        item_id = str(item.get("item_id") or "").strip()
        raw_title = strip_social_noise(str(item.get("title") or ""))
        matched_cluster = cluster_by_item.get(item_id)
        cluster_topic = strip_social_noise(str((matched_cluster or {}).get("topic") or ""))
        if cluster_topic:
            used_cluster_topics.add(cluster_topic.lower())

        # Prefer clean English headline as-is; replace noisy Chinese social clickbait with Riffle's editorial cluster topic
        if raw_title and _is_mostly_english(raw_title) and len(raw_title) >= 12:
            headline = raw_title
        elif cluster_topic:
            headline = cluster_topic
        else:
            headline = raw_title
        if not headline or headline.lower() in seen_headlines:
            continue
        seen_headlines.add(headline.lower())

        why = strip_social_noise(
            str(item.get("why_now") or (matched_cluster or {}).get("summary") or payload.get("summary") or "")
        )
        url = _pick_best_url(item.get("urls"))
        if _is_mostly_english(headline):
            det_title = headline[:135]
        else:
            det_title = f"Today's Riffle pick: {headline[:86]} — explain it in English!"[:135]

        if why:
            summary = f"Riffle 简报{date_tag} · {why}"[:175]
        else:
            summary = f"Riffle 简报{date_tag} · Share your reaction in 2–3 simple English sentences."[:175]

        candidates.append(
            {
                "headline": headline,
                "why": why,
                "url": url,
                "summary": summary,
                "fallback_topic": {
                    "title": det_title,
                    "summary": summary,
                    "url": url,
                    "source": "riffle",
                },
            }
        )

    for cl in clusters:
        if len(candidates) >= limit or not isinstance(cl, Mapping):
            break
        ctopic = strip_social_noise(str(cl.get("topic") or ""))
        if not ctopic or ctopic.lower() in used_cluster_topics or ctopic.lower() in seen_headlines:
            continue
        seen_headlines.add(ctopic.lower())
        csum = strip_social_noise(str(cl.get("summary") or ""))
        det_title = (
            ctopic[:135]
            if _is_mostly_english(ctopic)
            else f"Today's Riffle pick: {ctopic[:86]} — explain it in English!"[:135]
        )
        summary = (
            f"Riffle 简报{date_tag} · {csum}"[:175]
            if csum
            else f"Riffle 简报{date_tag} · Share what stands out to you in plain English."[:175]
        )
        candidates.append(
            {
                "headline": ctopic,
                "why": csum,
                "url": "",
                "summary": summary,
                "fallback_topic": {
                    "title": det_title,
                    "summary": summary,
                    "url": "",
                    "source": "riffle",
                },
            }
        )

    if not candidates:
        return [], brief_date

    needs_en_rewrite = any(not _is_mostly_english(c["headline"]) for c in candidates)
    if needs_en_rewrite:
        rewritten = _rewrite_topics_to_english_via_llm(candidates, llm_config=llm_config, timeout=timeout)
        if rewritten:
            return rewritten[:limit], brief_date

    return [c["fallback_topic"] for c in candidates[:limit]], brief_date


def fetch_riffle_topics(
    riffle_config: Mapping[str, Any] | None,
    limit: int = 5,
    timeout: float = 6.0,
    llm_config: Mapping[str, str] | None = None,
) -> tuple[list[dict[str, str]], str]:
    """Fetch latest Riffle brief topics; returns ([], '') cleanly if unconfigured or unreachable."""
    if not riffle_config:
        return [], ""
    base_url = str(riffle_config.get("base_url") or "").strip().rstrip("/")
    if not base_url:
        return [], ""
    headers = {
        "Accept": "application/json",
        "User-Agent": "moku-english/0.3",
    }
    client_id = str(riffle_config.get("client_id") or "").strip()
    client_secret = str(riffle_config.get("client_secret") or "").strip()
    if base_url.startswith("https://") and client_id and client_secret:
        headers["CF-Access-Client-Id"] = client_id
        headers["CF-Access-Client-Secret"] = client_secret

    opener = urllib.request.build_opener(_NoRedirectHandler)
    try:
        req = urllib.request.Request(f"{base_url}/api/brief/latest", headers=headers, method="GET")
        with opener.open(req, timeout=timeout) as resp:
            ctype = str(resp.headers.get("Content-Type") or "").lower()
            if "application/json" not in ctype:
                return [], ""
            payload = json.loads(resp.read().decode("utf-8"))
        return build_riffle_topics_from_brief(payload, limit=limit, llm_config=llm_config, timeout=min(8.0, timeout + 2.0))
    except Exception:
        return [], ""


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
