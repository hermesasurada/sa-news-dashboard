"""수집 제외 규칙 주간 자동 갱신(auto_filter) — 임시 DB, 모델 호출은 가짜."""
import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import auto_filter as af
import db
import summary_config as sc

NOW = datetime(2026, 12, 28, 8, 15, tzinfo=af.KST)
TITLES = {
    1: ("deleted", "Podcast: the week in chips"),
    2: ("deleted", "Podcast: what Fed minutes say"),
    3: ("published", "NVDA: Podcast: is the AI trade over"),
    4: ("published", "SPOT: Spotify buys podcast maker for $300M"),
    5: ("published", "MU: Micron declares $0.15 dividend"),
    6: ("published", "BA: Boeing wins $2B order"),
}


class AutoFilterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p = mock.patch.object(db, "DB_PATH", Path(self.tmp.name) / "t.db")
        p.start()
        self.addCleanup(p.stop)
        db.init_db()
        with db.get_conn() as conn:
            for i, (status, title) in TITLES.items():
                conn.execute("INSERT INTO articles (id, email_id, ticker, original_title, article_url, email_time_et, "
                             "last_modified, pub_status) VALUES (?,?,?,?,?,?,?,?)",
                             (i, f"e{i}", "NONE", title, f"https://x/{i}", "2026-12-26 09:00", "2026-12-26 10:00 KST", status))
            conn.commit()

    def run_update(self, *answers, **kw):
        replies = iter(answers)

        def fake(prompt, title, valid):
            data = next(replies)
            self.assertTrue(valid(data))
            return data, "m"
        with mock.patch.object(af, "ask", side_effect=fake):
            return af.update(now=NOW, **kw)

    def status(self, i):
        with db.get_conn() as conn:
            return conn.execute("SELECT pub_status FROM articles WHERE id = ?", (i,)).fetchone()[0]

    @staticmethod
    def propose(pattern, **kw):
        return {"rules": [{"label": "팟캐스트", "basis": "trash", "pattern": pattern, "reason": "팟캐스트 안내", "ids": [1], **kw}]}

    def test_rule_added_trashes_week_and_blocks_collection(self):
        out = self.run_update(self.propose(r"^(?:[A-Z.]+:\s*)?Podcast:"), {"keep": {"0": []}})
        self.assertEqual([r["label"] for r in out["added"]], ["팟캐스트"])
        self.assertEqual((self.status(3), self.status(4)), ("deleted", "published"))
        rules = af.active_rules()
        hit = af.match("AAPL: Podcast: holiday sales", rules)
        self.assertEqual(hit["label"], "팟캐스트")
        af.record_blocked([(hit["id"], "AAPL: Podcast: holiday sales")])
        later = self.run_update({"rules": []})
        self.assertIn("AAPL: Podcast: holiday sales", af.report(later))
        self.assertEqual(af.report(self.run_update({"rules": []})), "")       # 보고한 기록은 비운다

    def test_collector_skips_titles_blocked_by_auto_rule(self):
        from scripts import sa_collect
        self.run_update(self.propose(r"^(?:[A-Z.]+:\s*)?Podcast:"), {"keep": {"0": []}})
        items = [{"email_id": "901", "title": "AAPL: Podcast: holiday sales", "article_url": "https://x/901"},
                 {"email_id": "902", "title": "GM: GM opens battery plant", "article_url": "https://x/902"}]
        with mock.patch.object(sa_collect, "run_extract", return_value=["x"]), \
             mock.patch.object(sa_collect, "_iter_extracted", return_value=items), \
             mock.patch.object(sa_collect, "mark_seen", return_value=True) as seen, \
             mock.patch.object(af, "price_only", return_value=set()):
            self.assertEqual(sa_collect.main(), sa_collect.EXIT_OK)
        seen.assert_called_once_with(["901", "902"])
        with db.get_conn() as conn:                                # DB에 없으면 Grok 요청 대상도 아니다
            got = {r[0] for r in conn.execute("SELECT email_id FROM articles WHERE email_id IN ('901', '902')")}
            blocked = af._read(conn)["rules"][0]["recent"]
        self.assertEqual((got, blocked), ({"902"}, ["AAPL: Podcast: holiday sales"]))

    def test_restoring_an_article_turns_the_rule_off(self):
        self.run_update(self.propose(r"^(?:[A-Z.]+:\s*)?Podcast:"), {"keep": {"0": []}})
        db.restore_article(3)
        self.assertEqual(af.active_rules(), [])
        self.assertEqual(af.status()["rules"], 0)
        self.assertEqual(self.run_update({"rules": []})["retired"], ["팟캐스트"])

    def test_wide_rule_is_narrowed_or_dropped(self):
        wide, keep = self.propose(r"\bpodcast\b"), {"keep": {"0": [4]}}
        out = self.run_update(wide, keep, {"patterns": {"0": r"\bpodcast:"}}, apply=False)
        self.assertEqual(out["added"][0]["hits"], [3])
        out = self.run_update(wide, keep, {"patterns": {"0": r"podcast"}}, apply=False)
        self.assertEqual((out["added"], out["rejected"][0]["label"]), ([], "팟캐스트"))
        self.assertEqual(af.active_rules(), [])                               # apply=False는 저장하지 않는다

    def test_unsafe_rules_are_rejected(self):
        for rule in (self.propose(r"declares|podcast"), self.propose(r"(podcast"), self.propose(r"(?:podcast)?"),
                     self.propose(r"\bBoeing\b"), self.propose(r"podcast:", basis="variant"),
                     self.propose(r"podcast:" + "x?" * 200)):
            out = self.run_update(rule, apply=False)
            self.assertEqual(out["added"], [], rule)
            self.assertEqual(len(out["rejected"]), 1, rule)

    def test_runaway_regex_is_stopped(self):
        rx = af.re.compile(r"(a+)+$")
        with mock.patch.object(af, "MATCH_SECONDS", 0.2), self.assertRaises(af.RuleError):
            af._timed_hits(rx, {1: "a" * 40 + "!"})

    def test_protected_titles_never_match(self):
        rules = [{"id": "x", "label": "x", "rx": af.re.compile(".")}]
        self.assertIsNone(af.match("MU: Micron declares $0.15 dividend", rules))
        self.assertIsNone(af.match("Eli Lilly raises quarterly dividend by 15% to  $1.99/share", rules))
        self.assertIsNone(af.match("NKE: Nike GAAP EPS of $0.37 in-line, revenue of $11B misses by $100M", rules))

    def test_broken_storage_does_not_stop_collection(self):
        with db.get_conn() as conn:
            sc._ensure(conn)
            conn.execute("INSERT INTO app_settings VALUES (?, ?, '')", (af.KEY, "{broken"))
            conn.commit()
        self.assertEqual(af.active_rules(), [])
        af.record_blocked([("x", "title")])

    def test_price_only_judgement_skips_collection_and_is_reported(self):
        from scripts import sa_collect
        titles = ["Anthropic finishes higher by 11%, now up 71% over past month",
                  "GM: GM opens battery plant", "ENSG: Ensign raises dividend by 4% to $0.0675"]
        items = [{"email_id": str(n), "title": t, "article_url": f"https://x/{n}"} for n, t in enumerate(titles, 901)]
        prompts = []

        def fake(prompt, title, valid, timeout, key):
            self.assertEqual(key, sc.JUDGE_KEY)
            prompts.append(prompt)
            return {"drop": [1, 7, "x"]}, "m"                      # 목록에 없는 번호는 버린다
        with mock.patch.object(sa_collect, "run_extract", return_value=["x"]), \
             mock.patch.object(sa_collect, "_iter_extracted", return_value=items), \
             mock.patch.object(sa_collect, "mark_seen", return_value=True) as seen, \
             mock.patch.object(af, "ask", side_effect=fake):
            self.assertEqual(sa_collect.main(), sa_collect.EXIT_OK)
        seen.assert_called_once_with(["901", "902", "903"])
        self.assertEqual(len(prompts), 1)                          # 새 제목을 한 번에 묻는다
        self.assertNotIn("Ensign", prompts[0])                     # 배당은 묻지 않고 수집한다
        with db.get_conn() as conn:
            got = {r[0] for r in conn.execute("SELECT email_id FROM articles WHERE email_id LIKE '90_'")}
        self.assertEqual(got, {"902", "903"})
        self.assertIn(titles[0], af.report(self.run_update({"rules": []})))
        self.assertEqual(af.report(self.run_update({"rules": []})), "")

    def test_price_only_failure_collects_everything(self):
        with mock.patch.object(af, "ask", side_effect=RuntimeError("모델 없음")):
            self.assertEqual(af.price_only(["Dell retreats 7%"]), set())
        with mock.patch.object(af, "ask") as ask:
            self.assertEqual(af.price_only([]), set())
        ask.assert_not_called()

    def test_model_slots_fall_back_in_order(self):
        sc.save({"slots": [{"model": "claude-a", "effort": "low"}, {"model": "gpt-b", "effort": "default"}]}, sc.FILTER_KEY)
        self.assertNotEqual(sc.load()["slots"], sc.load(sc.FILTER_KEY)["slots"])      # 요약 설정과 따로 저장
        with mock.patch.object(af.sa_llm, "call_claude", return_value=("말", "claude-a")) as first, \
             mock.patch.object(af.sa_llm, "call_codex", return_value=(json.dumps({"rules": []}), "gpt-b")) as second:
            data, model = af.ask("p", "t", lambda d: "rules" in d)
        self.assertEqual((data, model), ({"rules": []}, "gpt-b"))
        self.assertEqual(first.call_args.kwargs["purpose"], "filter")
        second.assert_called_once()

    def test_collection_filter_uses_its_own_model_setting(self):
        sc.save({"slots": [{"model": "claude-week", "effort": "default"}]}, sc.FILTER_KEY)
        sc.save({"slots": [{"model": "claude-judge", "effort": "low"}]}, sc.JUDGE_KEY)
        with mock.patch.object(af.sa_llm, "call_claude", return_value=('{"drop": [1]}', "m")) as call:
            self.assertEqual(af.price_only(["Dell retreats 7%"]), {"Dell retreats 7%"})
        self.assertEqual((call.call_args.kwargs["model"], call.call_args.kwargs["reasoning"]), ("claude-judge", "low"))


if __name__ == "__main__":
    unittest.main()
