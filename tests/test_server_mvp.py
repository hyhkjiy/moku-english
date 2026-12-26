#!/usr/bin/env python3
"""Unit tests for Moku English self-hosted server, SQLite store, Obsidian export, and auth."""
from __future__ import annotations

import datetime as dt
import json
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
SERVER_DIR = REPO_ROOT / "server"
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

from app import MokuServer
from storage import MokuStore


class TestMokuServerMVP(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.data_dir = self.root / "data"
        self.vault_dir = self.root / "vault"
        self.server = MokuServer(
            host="127.0.0.1",
            port=0,
            data_dir=self.data_dir,
            vault_dir=self.vault_dir,
            auth_token="",
            quiet=True,
        )
        self.server.start()
        host, port = self.server.address
        self.base = f"http://{host}:{port}"

    def tearDown(self) -> None:
        self.server.stop()
        self._tmp.cleanup()

    def _get(self, path: str, headers: dict | None = None) -> tuple[int, str]:
        req = urllib.request.Request(f"{self.base}{path}", headers=headers or {}, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=3) as resp:
                return resp.status, resp.read().decode("utf-8")
        except urllib.error.HTTPError as err:
            return err.code, err.read().decode("utf-8")

    def _post(self, path: str, payload: dict, headers: dict | None = None) -> tuple[int, dict]:
        hdrs = {"Content-Type": "application/json", **(headers or {})}
        req = urllib.request.Request(
            f"{self.base}{path}",
            data=json.dumps(payload).encode("utf-8"),
            headers=hdrs,
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=3) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            return err.code, json.loads(err.read().decode("utf-8"))

    def test_web_ui_and_health(self) -> None:
        code, html = self._get("/")
        self.assertEqual(code, 200)
        self.assertIn("今日复盘", html)
        self.assertIn("练习话题", html)
        self.assertIn("设备配对", html)
        self.assertIn("vault-modal", html)
        self.assertIn("edit-modal", html)

        code, raw = self._get("/health")
        self.assertEqual(code, 200)
        health = json.loads(raw)
        self.assertTrue(health["ok"])
        self.assertEqual(health["total_tips"], 8)

    def test_mission_flashcards_tips_sessions_and_obsidian(self) -> None:
        code, raw = self._get("/api/mission")
        self.assertEqual(code, 200)
        mission = json.loads(raw)
        self.assertTrue(mission["ok"])
        self.assertLessEqual(len(mission["review_cards"]), 3)

        # Master a card
        code, body = self._post("/api/flashcards/card_01/master", {"mastered": True})
        self.assertEqual(code, 200)
        self.assertTrue(body["flashcard"]["mastered"])

        # Add a tip
        code, body = self._post(
            "/api/tips",
            {"user_said": "I open the computer", "native_way": "I turn on the computer", "reason": "电器用 turn on"},
        )
        self.assertEqual(code, 200)
        self.assertTrue(body["ok"])
        notebook = self.vault_dir / "chinglish-notebook.md"
        self.assertTrue(notebook.is_file())
        nb_text = notebook.read_text(encoding="utf-8")
        self.assertIn("I turn on the computer", nb_text)
        self.assertIn("已掌握", nb_text)

        # Finish session twice on same day -> streak increments once
        code, s1 = self._post("/api/sessions/finish", {"summary": "First coffee chat", "mode": "audio"})
        self.assertEqual(code, 200)
        self.assertEqual(s1["streak_days"], 1)
        code, s2 = self._post("/api/sessions/finish", {"summary": "Showed my mug", "mode": "omni"})
        self.assertEqual(code, 200)
        self.assertEqual(s2["streak_days"], 1)

        daily_md = self.vault_dir / f"{dt.date.today().isoformat()}-moku-english.md"
        self.assertTrue(daily_md.is_file())
        daily_text = daily_md.read_text(encoding="utf-8")
        self.assertIn("tags: [moku-english, english-practice]", daily_text)
        self.assertIn("First coffee chat", daily_text)
        self.assertIn("Showed my mug", daily_text)

        # Reviews endpoint
        code, raw = self._get("/api/reviews")
        self.assertEqual(code, 200)
        rev = json.loads(raw)
        self.assertEqual(rev["sessions_count"], 2)
        self.assertEqual(rev["mastered_count"], 1)
        self.assertIn(daily_md.name, rev["vault_files"])
        self.assertIn("chinglish-notebook.md", rev["vault_files"])

    def test_topics_and_pairing(self) -> None:
        with mock.patch("app.fetch_hn_topics", return_value=[
            {"title": "Show HN: Tiny Desktop Pet", "summary": "Talk about it", "url": "https://example.com", "source": "hn"}
        ]):
            code, raw = self._get("/api/topics?refresh=1")
            self.assertEqual(code, 200)
            titles = [t["title"] for t in json.loads(raw)["topics"]]
            self.assertIn("Show HN: Tiny Desktop Pet", titles)

        code, body = self._post("/api/topics", {"title": "Talk about my mechanical keyboard", "summary": "Show switches"})
        self.assertEqual(code, 200)
        self.assertTrue(body["topic"]["active"])

        code, raw = self._get("/api/mission")
        self.assertEqual(json.loads(raw)["topic"], "Talk about my mechanical keyboard")

        code, raw = self._get("/api/pairing")
        self.assertEqual(code, 200)
        pair = json.loads(raw)
        self.assertIn("deploy_mvp.sh", pair["deploy_cmd"])
        self.assertIn("server_url", pair["payload"])

    def test_topics_pool_and_rotation(self) -> None:
        code, raw = self._get("/api/topics")
        self.assertEqual(code, 200)
        topics = json.loads(raw)["topics"]
        self.assertGreaterEqual(len(topics), 24)

        seen_topics = set()
        seen_vibes = set()
        for _ in range(5):
            code, raw = self._get("/api/mission")
            self.assertEqual(code, 200)
            m = json.loads(raw)
            seen_topics.add(m["topic"])
            seen_vibes.add(m["opener_vibe"])
        self.assertGreaterEqual(len(seen_topics), 4)
        self.assertGreaterEqual(len(seen_vibes), 3)

    def test_vocab_cards_chat_logs_and_legacy_migration(self) -> None:
        # Vocab card creation + dedupe + ordering ahead of seed cards
        code, c1 = self._post(
            "/api/vocab_cards",
            {
                "term": "pick-me-up",
                "meaning_zh": "提神饮品；让人打起精神的东西",
                "context": "Coffee sounds like a great pick-me-up.",
                "kind": "vocab",
                "source_session": "sess_test_1",
            },
        )
        self.assertEqual(code, 200)
        self.assertTrue(c1["ok"])
        self.assertEqual(c1["card"]["kind"], "vocab")
        self.assertEqual(c1["card"]["term"], "pick-me-up")

        # Duplicate same-day vocab card updates instead of duplicating
        code, c2 = self._post(
            "/api/vocab_cards",
            {
                "term": "Pick-Me-Up",
                "meaning_zh": "提神饮品或小物",
                "context": "Coffee sounds like a great pick-me-up.",
                "kind": "vocab",
                "source_session": "sess_test_1",
            },
        )
        self.assertEqual(code, 200)
        self.assertEqual(c1["card"]["id"], c2["card"]["id"])
        self.assertEqual(c2["card"]["meaning_zh"], "提神饮品或小物")

        code, raw = self._get("/api/flashcards")
        self.assertEqual(code, 200)
        cards = json.loads(raw)["flashcards"]
        self.assertEqual(cards[0]["term"], "pick-me-up")

        # finish_session accepts missed_cards
        code, fin = self._post(
            "/api/sessions/finish",
            {
                "summary": "Talked about coffee and sleep",
                "mode": "audio",
                "session_key": "sess_test_1",
                "missed_cards": [
                    {
                        "term": "decaf",
                        "meaning_zh": "低因咖啡",
                        "context": "Maybe try switching to decaf after dinner?",
                        "kind": "vocab",
                    }
                ],
            },
        )
        self.assertEqual(code, 200)
        self.assertEqual(fin["missed_saved"], 1)

        # Save & query date-archived chat logs on demand
        code, log_res = self._post(
            "/api/chat_logs",
            {
                "session_key": "sess_test_1",
                "mode": "audio",
                "topic": "Coffee vs. tea",
                "cards_captured": 1,
                "turns": [
                    {"speaker": "moku", "text": "Coffee sounds like a great pick-me-up.", "gap_s": 2.4},
                    {"speaker": "moku", "text": "Maybe try switching to decaf after dinner?", "gap_s": 8.1},
                ],
            },
        )
        self.assertEqual(code, 200)
        self.assertTrue(log_res["ok"])

        code, q_raw = self._get("/api/chat_logs?days=7&limit=5&q=decaf")
        self.assertEqual(code, 200)
        logs = json.loads(q_raw)["logs"]
        self.assertEqual(len(logs), 1)
        self.assertEqual(logs[0]["matched_turns"][0]["text"], "Maybe try switching to decaf after dinner?")

        # Legacy SQLite DB missing kind/source_session migrates safely
        import sqlite3
        legacy_dir = self.root / "legacy"
        legacy_data = legacy_dir / "data"
        legacy_vault = legacy_dir / "vault"
        legacy_data.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(str(legacy_data / "moku_english.sqlite3"))
        db.executescript(
            """
            CREATE TABLE tips (
                id TEXT PRIMARY KEY,
                user_said TEXT NOT NULL,
                native_way TEXT NOT NULL,
                reason TEXT DEFAULT '',
                mastered INTEGER DEFAULT 0,
                created_at TEXT NOT NULL,
                mastered_at TEXT DEFAULT ''
            );
            INSERT INTO tips VALUES ('old_1', 'Open the light', 'Turn on the light', '开关用 turn on', 0, '2026-12-20T10:00:00+08:00', '');
            """
        )
        db.commit()
        db.close()

        migrated = MokuStore(legacy_data, legacy_vault)
        try:
            migrated_cards = migrated.list_flashcards()
            self.assertEqual(len(migrated_cards), 1)
            self.assertEqual(migrated_cards[0]["kind"], "chinglish")
            migrated.add_vocab_card("cozy vibe", "温馨惬意的氛围", "It keeps the cozy vibe.")
            self.assertEqual(migrated.list_flashcards()[0]["term"], "cozy vibe")
        finally:
            migrated.close()

    def test_auth_token_enforcement(self) -> None:
        tmp2 = tempfile.TemporaryDirectory()
        srv = MokuServer(
            host="127.0.0.1",
            port=0,
            data_dir=Path(tmp2.name) / "data",
            vault_dir=Path(tmp2.name) / "vault",
            auth_token="secret-xyz-123",
            quiet=True,
        )
        srv.start()
        try:
            base = f"http://{srv.address[0]}:{srv.address[1]}"
            # Health remains open
            with urllib.request.urlopen(f"{base}/health", timeout=3) as resp:
                self.assertEqual(resp.status, 200)
            # Protected API rejects missing token
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(f"{base}/api/mission", timeout=3)
            self.assertEqual(ctx.exception.code, 401)
            # Accepts X-Moku-Token
            req = urllib.request.Request(f"{base}/api/mission", headers={"X-Moku-Token": "secret-xyz-123"})
            with urllib.request.urlopen(req, timeout=3) as resp:
                self.assertEqual(resp.status, 200)
        finally:
            srv.stop()
            tmp2.cleanup()

    def test_true_streak_break_total_days_and_vocab_filter(self) -> None:
        from llm import extract_vocab_cards_from_turns, is_low_value_vocab_term

        store = self.server.store
        s1 = store.finish_session("Day 1", mode="audio", practice_date="2026-12-20")
        self.assertEqual(s1["streak_days"], 1)
        self.assertEqual(s1["total_practice_days"], 1)

        s2 = store.finish_session("Day 2", mode="audio", practice_date="2026-12-21")
        self.assertEqual(s2["streak_days"], 2)
        self.assertEqual(s2["total_practice_days"], 2)

        # Gap of 3 days resets streak to 1, while total_practice_days keeps counting up to 3
        s3 = store.finish_session("Day 5", mode="omni", practice_date="2026-12-24")
        self.assertEqual(s3["streak_days"], 1)
        self.assertEqual(s3["total_practice_days"], 3)

        # If last_practice_date is far in the past vs today, health() dynamically reports streak_days=0
        old_date = (dt.date.today() - dt.timedelta(days=5)).isoformat()
        with store._lock:
            store._set_meta_locked("last_practice_date", old_date)
            store._set_meta_locked("streak_days", "4")
            store._conn.commit()
        h = store.health()
        self.assertEqual(h["streak_days"], 0)
        self.assertGreaterEqual(h["total_practice_days"], 3)

        # Low-value vocab filter drops trivial words like 'mini' and keeps idioms
        self.assertTrue(is_low_value_vocab_term("mini"))
        self.assertTrue(is_low_value_vocab_term("OK"))
        self.assertFalse(is_low_value_vocab_term("pick-me-up"))
        self.assertFalse(is_low_value_vocab_term("cozy vibe"))

        fake_body = json.dumps(
            {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                [
                                    {"term": "mini", "meaning_zh": "小型的", "context": "What's mini?", "kind": "vocab"},
                                    {"term": "pick-me-up", "meaning_zh": "提神饮品", "context": "Need a pick-me-up.", "kind": "vocab"},
                                ]
                            )
                        }
                    }
                ]
            }
        ).encode("utf-8")

        class _FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return fake_body

        with mock.patch("llm.urllib.request.urlopen", return_value=_FakeResp()):
            cards = extract_vocab_cards_from_turns(
                turns=[{"speaker": "moku", "text": "Need a pick-me-up?", "gap_s": 7.5}],
                base_url="https://api.example/v1",
                api_key="sk-test",
                model="mock",
            )
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0]["term"], "pick-me-up")

    def test_flashcard_edit_delete_vault_preview_and_daily_denoise(self) -> None:
        # Add a custom card, edit it, preview vault, and confirm daily review excludes untouched seed cards
        code, added = self._post(
            "/api/vocab_cards",
            {"term": "wind down", "meaning_zh": "放松", "context": "I wind down after work.", "kind": "vocab"},
        )
        self.assertEqual(code, 200)
        cid = added["card"]["id"]

        code, upd = self._post(
            f"/api/flashcards/{cid}/update",
            {"term": "wind down", "meaning_zh": "下班后放松休息", "context": "Time to wind down.", "kind": "vocab"},
        )
        self.assertEqual(code, 200)
        self.assertEqual(upd["flashcard"]["meaning_zh"], "下班后放松休息")

        # Finish a session today -> daily markdown includes today's new card, NOT untouched seed card_02
        code, fin = self._post("/api/sessions/finish", {"summary": "Evening wind-down chat", "mode": "audio"})
        self.assertEqual(code, 200)
        today_name = f"{dt.date.today().isoformat()}-moku-english.md"

        code, vraw = self._get(f"/api/vault/{today_name}")
        self.assertEqual(code, 200)
        vdata = json.loads(vraw)
        self.assertIn("wind down", vdata["content"])
        self.assertNotIn("I'll get back to you soon.", vdata["content"])

        # Path traversal rejected strictly
        code_bad, _ = self._get("/api/vault/..%2F..%2Fetc%2Fpasswd")
        self.assertEqual(code_bad, 404)

        # Delete removes card from DB and notebook
        code, d_res = self._post(f"/api/flashcards/{cid}/delete", {})
        self.assertEqual(code, 200)
        self.assertEqual(d_res["deleted_id"], cid)
        code, nb_raw = self._get("/api/vault/chinglish-notebook.md")
        self.assertEqual(code, 200)
        self.assertNotIn("wind down", json.loads(nb_raw)["content"])

    def test_session_metrics_persisted_and_rendered_in_debug_box(self) -> None:
        sample_metrics = {
            "duration_s": 192.4,
            "turns_count": 8,
            "interrupted_count": 2,
            "cards_captured": 3,
            "vision_calls": 3,
            "vision_ok": 2,
            "vision_cache_hits": 1,
            "vision_avg_ms": 480,
            "vision_models": {"MiniCPM-V-4.7-35B-A3B": 1, "MiniCPM-V-4.7-1B": 1},
        }
        code, fin = self._post(
            "/api/sessions/finish",
            {"summary": "Omni Show & Tell metrics check", "mode": "omni", "metrics": sample_metrics},
        )
        self.assertEqual(code, 200)
        self.assertEqual(fin["session"]["metrics"]["turns_count"], 8)
        self.assertEqual(fin["session"]["metrics"]["vision_models"]["MiniCPM-V-4.7-35B-A3B"], 1)

        code, rev_raw = self._get("/api/reviews")
        self.assertEqual(code, 200)
        rev = json.loads(rev_raw)
        latest = rev["sessions"][0]
        self.assertEqual(latest["metrics"]["interrupted_count"], 2)
        self.assertEqual(latest["metrics"]["vision_avg_ms"], 480)
        self.assertEqual(latest["metrics"]["cards_captured"], 3)

        code, html = self._get("/")
        self.assertEqual(code, 200)
        self.assertIn("debug-box session-metrics", html)
        self.assertIn("运行账本（轮次 / 打断 / 视觉模型）", html)

    def test_flashcard_archive_unarchive_excludes_from_mission_and_splits_notebook(self) -> None:
        code, added = self._post(
            "/api/vocab_cards",
            {"term": "on the same page", "meaning_zh": "达成共识", "context": "Let's get on the same page.", "kind": "vocab"},
        )
        self.assertEqual(code, 200)
        cid = added["card"]["id"]

        code, arch = self._post(f"/api/flashcards/{cid}/archive", {"archived": True})
        self.assertEqual(code, 200)
        self.assertTrue(arch["flashcard"]["archived"])

        # Archived card excluded from mission review_cards and pending_count
        code, mraw = self._get("/api/mission")
        self.assertEqual(code, 200)
        mission = json.loads(mraw)
        review_ids = [r["id"] for r in mission["review_cards"]]
        self.assertNotIn(cid, review_ids)

        code, rev_raw = self._get("/api/reviews")
        self.assertEqual(code, 200)
        rev = json.loads(rev_raw)
        self.assertEqual(rev["archived_count"], 1)

        # Obsidian notebook places archived card under ## 已归档
        code, nb_raw = self._get("/api/vault/chinglish-notebook.md")
        self.assertEqual(code, 200)
        nb_content = json.loads(nb_raw)["content"]
        self.assertIn("## 已归档", nb_content)
        self.assertIn("on the same page", nb_content.split("## 已归档", 1)[1])

        # Unarchive restores card to active pool
        code, unarch = self._post(f"/api/flashcards/{cid}/archive", {"archived": False})
        self.assertEqual(code, 200)
        self.assertFalse(unarch["flashcard"]["archived"])
        code, rev2_raw = self._get("/api/reviews")
        self.assertEqual(json.loads(rev2_raw)["archived_count"], 0)

    def test_srs_master_progression_resurface_and_notebook_status(self) -> None:
        code, added = self._post(
            "/api/vocab_cards",
            {"term": "call it a day", "meaning_zh": "收工吧", "context": "Let's call it a day.", "kind": "vocab"},
        )
        self.assertEqual(code, 200)
        cid = added["card"]["id"]

        # Stage 1 via API with srs=True -> scheduled +1d, excluded from today's mission review_cards
        code, m1 = self._post(f"/api/flashcards/{cid}/master", {"mastered": True, "srs": True})
        self.assertEqual(code, 200)
        fc1 = m1["flashcard"]
        self.assertEqual(fc1["review_stage"], 1)
        self.assertTrue(bool(fc1["next_review_at"]))
        self.assertFalse(fc1["is_due"])
        self.assertTrue(fc1["mastered"])

        code, mraw = self._get("/api/mission")
        self.assertEqual(code, 200)
        review_ids = [r["id"] for r in json.loads(mraw)["review_cards"]]
        self.assertNotIn(cid, review_ids)

        # Obsidian notebook displays 巩固中(1/3 · YYYY-MM-DD)
        code, nb_raw = self._get("/api/vault/chinglish-notebook.md")
        self.assertEqual(code, 200)
        nb_text = json.loads(nb_raw)["content"]
        self.assertIn(f"巩固中(1/3 · {fc1['next_review_at']})", nb_text)

        # Advance date to next_review_at in storage -> card resurfaces as due
        due_day = dt.date.fromisoformat(fc1["next_review_at"])
        mission_due = self.server.store.get_mission(today=due_day)
        due_ids = [r["id"] for r in mission_due["review_cards"]]
        self.assertIn(cid, due_ids)

        # Stages 2 (+3d), 3 (+7d), 4 (graduated)
        fc2 = self.server.store.set_flashcard_mastered(cid, True, srs=True, today=due_day)
        self.assertEqual(fc2["review_stage"], 2)
        d3 = dt.date.fromisoformat(fc2["next_review_at"])
        self.assertEqual((d3 - due_day).days, 3)

        fc3 = self.server.store.set_flashcard_mastered(cid, True, srs=True, today=d3)
        self.assertEqual(fc3["review_stage"], 3)
        d4 = dt.date.fromisoformat(fc3["next_review_at"])
        self.assertEqual((d4 - d3).days, 7)

        fc4 = self.server.store.set_flashcard_mastered(cid, True, srs=True, today=d4)
        self.assertEqual(fc4["review_stage"], 4)
        self.assertEqual(fc4["next_review_at"], "")
        self.assertTrue(fc4["mastered"])
        self.assertFalse(fc4["is_due"])

    def test_riffle_config_resolution_and_brief_topic_builder(self) -> None:
        from topics import build_riffle_topics_from_brief, resolve_riffle_config, strip_social_noise

        # Zero-config open-source clone without ../riffle/.env -> gracefully inactive
        cfg_empty = resolve_riffle_config(repo_root=self.root / "moku-clone", env={})
        self.assertEqual(cfg_empty.get("base_url", ""), "")
        self.assertIn("hn", cfg_empty["sources"])

        # Sibling ../riffle/.env auto-discovery + opt-out via MOKU_TOPIC_SOURCES=hn
        sibling_env = self.root / "riffle" / ".env"
        sibling_env.parent.mkdir(parents=True, exist_ok=True)
        sibling_env.write_text(
            "RIFFLE_URL=https://riffle.example.com/\n"
            "CF_ACCESS_CLIENT_ID=id_123\n"
            "CF_ACCESS_CLIENT_SECRET=sec_456\n",
            encoding="utf-8",
        )
        moku_dir = self.root / "moku-english"
        moku_dir.mkdir(parents=True, exist_ok=True)
        cfg_auto = resolve_riffle_config(repo_root=moku_dir, env={})
        self.assertEqual(cfg_auto["base_url"], "https://riffle.example.com")
        self.assertEqual(cfg_auto["client_id"], "id_123")
        self.assertEqual(cfg_auto["client_secret"], "sec_456")

        cfg_hn_only = resolve_riffle_config(repo_root=moku_dir, env={"MOKU_TOPIC_SOURCES": "hn"})
        self.assertNotIn("base_url", cfg_hn_only)

        # Unpaired CF Access credential fails closed
        cfg_unpaired = resolve_riffle_config(
            repo_root=self.root / "isolated",
            env={"RIFFLE_URL": "https://riffle.example.com", "CF_ACCESS_CLIENT_ID": "only_id"},
        )
        self.assertNotIn("base_url", cfg_unpaired)

        # Social noise cleaning + cluster editorial upgrade
        self.assertEqual(
            strip_social_noise("@foo 卧槽！！独立开发者把 Alma 全开源了🤣 https://t.co/abc"),
            "独立开发者把 Alma 全开源了",
        )

        brief_payload = {
            "available": True,
            "schema_version": 1,
            "date": "2026-12-26",
            "summary": "Agent orchestration & Guardrails brief.",
            "top": [
                {
                    "item_id": "tw:1",
                    "title": "卧槽，独立开发者把 Alma 全开源了🤣",
                    "source": "twitter",
                    "score": 99,
                    "why_now": "多 Harness 等待提醒与跨设备接管案例。",
                    "urls": ["https://t.co/short", "https://x.com/dev/status/1"],
                },
                {
                    "item_id": "rss:2",
                    "title": "Quoting Sholto Douglas, Anthropic",
                    "source": "rss",
                    "score": 94,
                    "why_now": "Opus 5.6 自设约束与交接核验启示。",
                    "urls": ["https://simonwillison.net/2026/Dec/26/sholto-douglas/"],
                },
            ],
            "clusters": [
                {
                    "topic": "Alma 的多 Agent 管理与跨设备接管",
                    "summary": "Alma 开放全平台源码与 500 篇事故复盘。",
                    "item_ids": ["tw:1"],
                },
                {
                    "topic": "SQLite 浏览器内清洗优化",
                    "summary": "Datasette Edit 支持本地清洗 SQLite。",
                    "item_ids": ["rss:9"],
                },
            ],
            "convergences": [],
        }

        topics, bdate = build_riffle_topics_from_brief(brief_payload, limit=5)
        self.assertEqual(bdate, "2026-12-26")
        self.assertEqual(len(topics), 3)
        # First topic upgraded from clickbait tweet to clean cluster topic, preferring non-t.co URL
        self.assertIn("Alma 的多 Agent 管理与跨设备接管", topics[0]["title"])
        self.assertNotIn("卧槽", topics[0]["title"])
        self.assertEqual(topics[0]["url"], "https://x.com/dev/status/1")
        self.assertEqual(topics[0]["source"], "riffle")
        # Second topic keeps clean English title directly
        self.assertEqual(topics[1]["title"], "Quoting Sholto Douglas, Anthropic")

    def test_riffle_live_sync_rotation_redirect_guard_and_hn_fallback(self) -> None:
        from http.server import BaseHTTPRequestHandler, HTTPServer
        import threading

        state = {"mode": "ok"}

        class FakeRiffleHandler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                return

            def do_GET(self):
                if self.path != "/api/brief/latest":
                    self.send_response(404)
                    self.end_headers()
                    return
                if state["mode"] == "redirect":
                    self.send_response(302)
                    self.send_header("Location", "https://access.login.example/auth")
                    self.end_headers()
                    return
                if state["mode"] == "error":
                    self.send_response(503)
                    self.end_headers()
                    return
                body = json.dumps(
                    {
                        "available": True,
                        "schema_version": 1,
                        "date": "2026-12-26",
                        "summary": "Daily AI engineering brief",
                        "top": [
                            {
                                "item_id": "rss:101",
                                "title": "Building reliable multi-device coding agents over LAN",
                                "source": "rss",
                                "score": 96,
                                "why_now": "分离控制面与代码面，降低任务调度摩擦。",
                                "urls": ["https://example.com/lan-agents"],
                            },
                            {
                                "item_id": "rss:102",
                                "title": "Why zero-debt diagnostic packages win first B2B deals",
                                "source": "rss",
                                "score": 91,
                                "why_now": "固定低价只读体检包更容易破冰。",
                                "urls": ["https://example.com/b2b-wedge"],
                            },
                        ],
                        "clusters": [],
                        "convergences": [],
                    }
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        fake_riffle = HTTPServer(("127.0.0.1", 0), FakeRiffleHandler)
        r_host, r_port = fake_riffle.server_address[:2]
        t = threading.Thread(target=fake_riffle.serve_forever, daemon=True)
        t.start()

        r_srv = MokuServer(
            host="127.0.0.1",
            port=0,
            data_dir=self.root / "data_riffle",
            vault_dir=self.root / "vault_riffle",
            riffle_config={"base_url": f"http://{r_host}:{r_port}", "sources": "riffle,hn"},
            quiet=True,
        )
        try:
            r_srv.start()
            h, p = r_srv.address
            r_base = f"http://{h}:{p}"

            def r_get(subpath: str) -> dict:
                with urllib.request.urlopen(f"{r_base}{subpath}", timeout=3) as resp:
                    return json.loads(resp.read().decode("utf-8"))

            # Explicit refresh syncs from Riffle
            ref = r_get("/api/topics?refresh=1")
            self.assertTrue(ref["ok"])
            self.assertEqual(ref["source_used"], "riffle")
            self.assertEqual(ref["brief_date"], "2026-12-26")
            self.assertEqual(ref["fetched_count"], 2)

            health = r_get("/health")
            self.assertEqual(health["topic_sources"], "riffle+hn")
            self.assertEqual(health["last_riffle_brief_date"], "2026-12-26")

            # Mission rotation prioritizes synced Riffle topics
            sources_seen = [r_get("/api/mission")["topic_source"] for _ in range(3)]
            self.assertIn("riffle", sources_seen)

            # When Riffle 302-redirects (e.g. expired Access token) or 503s, refresh falls back to HN cleanly
            state["mode"] = "redirect"
            with mock.patch(
                "app.fetch_hn_topics",
                return_value=[
                    {"title": "Show HN: Fallback Topic After Redirect", "summary": "Fallback", "url": "", "source": "hn"}
                ],
            ):
                ref_fb = r_get("/api/topics?refresh=1")
                self.assertEqual(ref_fb["source_used"], "hn")
                titles = [x["title"] for x in ref_fb["topics"]]
                self.assertIn("Show HN: Fallback Topic After Redirect", titles)
        finally:
            r_srv.stop()
            fake_riffle.shutdown()
            fake_riffle.server_close()


if __name__ == "__main__":
    unittest.main()
