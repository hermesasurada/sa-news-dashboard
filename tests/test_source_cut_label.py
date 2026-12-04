"""카드 라벨 'Jina(일부)'(2026-12-04 사용자 지시) — 목록 응답의 source_cut이 grok_bridge.jina_cut과 같은 판정인지."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


class SourceCutTests(unittest.TestCase):
    def setUp(self):
        import db
        self.db = db                                   # DB는 열지 않는다 — get_conn을 가짜로 바꿔 판정만 본다

    def test_mark_source_cut(self):
        items = [{"id": 1, "parse_method": "jina_reader"}, {"id": 2, "parse_method": "jina_reader"},
                 {"id": 3, "parse_method": "grok"}, {"id": 4, "parse_method": "jina_reader"}]
        texts = {1: ("jina_reader", "Body line one.\nSecond line ends cleanly."),
                 2: ("jina_reader", "Body line one.\n*   The"),
                 3: ("grok", "whatever"),
                 4: ("grok", "Grok text replaced but not yet re-summarized")}

        class Conn:
            def __enter__(s):
                return s

            def __exit__(s, *a):
                return False

            def execute(s, sql, ids):
                return type("R", (), {"fetchall": lambda _s: [
                    {"id": i, "source_method": texts[i][0], "source_text": texts[i][1]} for i in ids]})()
        from unittest import mock
        with mock.patch.object(self.db, "get_conn", lambda: Conn()):
            self.db._mark_source_cut(items)
        self.assertIs(items[0].get("source_cut"), False)
        self.assertIs(items[1].get("source_cut"), True)
        self.assertNotIn("source_cut", items[2])        # Grok 기사는 판정 안 함
        self.assertNotIn("source_cut", items[3])        # 원문이 이미 Grok으로 바뀐 기사도 판정 안 함

    def test_label_in_cards_js(self):
        js = (Path(__file__).resolve().parents[1] / "static" / "app-cards.js").read_text(encoding="utf-8")
        self.assertIn("cut ? 'Jina(일부)' : 'Jina'", js)
        self.assertIn("parseMethodLabel(a.parse_method, a.source_cut)", js)


if __name__ == "__main__":
    unittest.main()
