"""sa-news 백엔드·DB·파서·시세 폴백 회귀 테스트."""
from __future__ import annotations

import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import db  # noqa: E402
import extract_sa_urls  # noqa: E402
import grok_bridge  # noqa: E402
import quote_service  # noqa: E402
import sa_llm  # noqa: E402
import sa_login_state  # noqa: E402
import settings  # noqa: E402


class SaHardeningTests(unittest.TestCase):
    def test_extract_json_rejects_non_dict_payloads(self) -> None:
        self.assertIsNone(sa_llm.extract_json('[1, 2, 3]'))
        self.assertIsNone(sa_llm.extract_json('"just a string"'))
        self.assertIsNone(sa_llm.extract_json('true'))
        self.assertEqual(sa_llm.extract_json('```json\n{"ticker": "AAPL"}\n```'), {"ticker": "AAPL"})

    def test_login_state_warnings_never_write_to_stdout(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            state_path = Path(td) / "login_state.json"
            with patch.object(settings, "LOGIN_STATE_PATH", state_path), \
                 patch.object(settings, "USE_LOGIN_SESSION", True), \
                 patch.object(settings, "LOGIN_FAIL_THRESHOLD", 1):
                out, err = io.StringIO(), io.StringIO()
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    sa_login_state.record_auth_result(False, probed=True)
                    sa_login_state.record_auth_result(True, probed=True)
                self.assertEqual(out.getvalue(), "")
                self.assertIn("SA 로그인 세션 무효", err.getvalue())
                self.assertIn("SA 로그인 세션 복구", err.getvalue())

    def test_extract_sa_urls_handles_pipe_in_subject(self) -> None:
        table = "\n".join([
            "| ID | FLAGS | SUBJECT | FROM | DATE |",
            "|----|-------|---------|------|------|",
            "| 42 | * | AAPL: Earnings | Q4 Beat | SA Breaking News <sa@example.com> | 2026-11-29 10:00 +09:00 |",
        ])
        mock_res = MagicMock(returncode=0, stdout=table, stderr="")
        with patch.object(extract_sa_urls.subprocess, "run", return_value=mock_res):
            items, total = extract_sa_urls.get_unread_sa_emails()
        self.assertEqual(total, 1)
        self.assertEqual(items[0]["id"], 42)
        self.assertEqual(items[0]["subject"], "AAPL: Earnings | Q4 Beat")

    def test_purge_clears_grok_json_and_removes_from_fts_and_partial_indexes_exist(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp_db = Path(td) / "sa.db"
            with patch.object(db, "DB_PATH", tmp_db):
                db.init_db()
                with db.get_conn() as conn:
                    indexes = {r[1] for r in conn.execute("PRAGMA index_list(articles)")}
                    self.assertIn("idx_unread_published", indexes)
                    self.assertIn("idx_grok_active", indexes)
                    self.assertIn("idx_grok_update_due", indexes)
                    conn.execute(
                        """INSERT INTO articles(
                               email_id, ticker, company_name, headline, summary_details,
                               original_title, article_url, pub_status, last_modified, grok_result_json
                           ) VALUES('999', 'ZZZZ', 'ZetaCorp', 'UniquePurgeHeadlineToken', '[]',
                                    'Orig', 'https://seekingalpha.com/news/999-test', 'deleted',
                                    '2025-01-01 00:00 KST', '{"status":"full"}')"""
                    )
                purged = db.purge_old_deleted(days=30)
                self.assertEqual(purged, 1)
                with db.get_conn() as conn:
                    row = conn.execute(
                        "SELECT pub_status, grok_result_json FROM articles WHERE email_id = '999'"
                    ).fetchone()
                    self.assertEqual(row["pub_status"], "purged")
                    self.assertIsNone(row["grok_result_json"])
                    fts_hits = conn.execute(
                        "SELECT COUNT(*) FROM articles_fts WHERE articles_fts MATCH 'UniquePurgeHeadlineToken'"
                    ).fetchone()[0]
                    self.assertEqual(fts_hits, 0)

    def test_backfill_result_json_skips_timeout_rows(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp_db = Path(td) / "sa.db"
            with patch.object(db, "DB_PATH", tmp_db):
                db.init_db()
                with db.get_conn() as conn:
                    conn.execute(
                        """INSERT INTO articles(
                               email_id, ticker, article_url, pub_status, grok_status, grok_result_json
                           ) VALUES('100', 'AAPL', 'https://seekingalpha.com/news/100-x',
                                    'published', 'timeout', NULL)"""
                    )
                with patch.object(grok_bridge, "_result_files") as m_list:
                    saved = grok_bridge.backfill_result_json({"results": "fid"})
                self.assertEqual(saved, 0)
                m_list.assert_not_called()

    def test_quote_service_falls_back_name_when_category_missing(self) -> None:
        fake_raw = {
            "ticker": "ZZZZ",
            "name": "ZZZZ",
            "category": "",
            "current_price": 12.34,
            "previous_close": 12.00,
        }
        with patch.object(quote_service, "_fetch_raw", return_value=fake_raw), \
             patch.object(quote_service, "_fallback_name", return_value="Zeta Holdings"):
            out = quote_service.get_price_quote("ZZZZ")
        self.assertEqual(out["name"], "Zeta Holdings")


if __name__ == "__main__":
    unittest.main()
