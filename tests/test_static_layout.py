"""화면 스크립트 배치 — app.js를 나눈 뒤(2026-11-16) 지켜야 할 것들."""
import contextlib
import io
import re
import tempfile
import unittest
from pathlib import Path

STATIC = Path(__file__).resolve().parent.parent / "static"
ORDER = ["app.js", "app-cards.js", "app-actions.js",
         "app-feed.js", "app-settings.js", "app-boot.js"]


class StaticLayoutTests(unittest.TestCase):
    def setUp(self):
        self.html = (STATIC / "index.html").read_text(encoding="utf-8")

    def test_scripts_load_in_order_with_boot_last(self):
        # 전역 범위를 함께 쓰는 일반 스크립트라 순서가 곧 실행 순서다. init()이 든 app-boot.js가 마지막.
        loaded = re.findall(r'<script src="/static/(app(?:-[a-z]+)?\.js)"', self.html)
        self.assertEqual([n for n in loaded if n != "app-utils.js"], ORDER)
        self.assertLess(loaded.index("app-utils.js"), loaded.index("app.js"))

    def test_every_app_script_is_loaded(self):
        on_disk = sorted(p.name for p in STATIC.glob("app*.js"))
        self.assertEqual(on_disk, sorted(ORDER + ["app-utils.js"]))

    def test_init_runs_only_in_boot(self):
        for name in ORDER[:-1]:
            self.assertNotRegex((STATIC / name).read_text(encoding="utf-8"), r"(?m)^init\(\);")
        self.assertRegex((STATIC / "app-boot.js").read_text(encoding="utf-8"), r"(?m)^init\(\);\s*\Z")

    def test_view_toggle_is_wired_and_pc_only(self):
        # 카드 ↔ 리스트(2026-11-18): 버튼·함수·첫 그리기 전 적용·PC 전용 CSS가 함께 있어야 한다.
        self.assertIn('id="view-toggle"', self.html)
        self.assertIn('onclick="toggleViewMode()"', self.html)
        cards = (STATIC / "app-cards.js").read_text(encoding="utf-8")
        self.assertRegex(cards, r"function toggleViewMode\(")
        self.assertIn("'saViewMode'", cards)
        boot = (STATIC / "app-boot.js").read_text(encoding="utf-8")
        self.assertLess(boot.index("applyViewMode();"), boot.index("search(savedOffset);"))
        css = (STATIC / "app.css").read_text(encoding="utf-8")
        self.assertIn("@media (min-width: 681px) {\n  .app-sa .container.view-list", css)
        self.assertIn("@media (max-width: 680px) { body.app-sa .search-bar #view-toggle { display: none; } }", css)
        # 페이지 크기는 카드 15·리스트 25 — 고정 상수가 다시 들어오면 리스트도 15건이 된다
        app = (STATIC / "app.js").read_text(encoding="utf-8")
        self.assertIn("const PAGE_SIZE_LIST = 25;", app)
        self.assertIn("p.set('limit', pageSize());", app)
        for name in ORDER:
            self.assertNotRegex((STATIC / name).read_text(encoding="utf-8"), r"\bPAGE_SIZE\b")

    def test_shared_ui_comes_from_reader_fonts(self):
        # 공용 화면 파일은 hermes-reader-fonts/ui/ 한 벌만 쓴다(2026-12-05·12-22) — static/에 사본을 되살리지 않는다.
        shared = Path.home() / "projects" / "hermes-reader-fonts" / "ui"
        for name in ("hermes-ui.css", "ticker-quote.js", "ticker-quote.css", "held-chips.js",
                     "term-tips.js", "term-tips.css"):
            self.assertIn(f"/reader-fonts/ui/{name}", self.html, msg=name)
            self.assertTrue((shared / name).is_file(), msg=name)
            self.assertFalse((STATIC / name).exists(), msg=name)
        self.assertLess(self.html.index("/reader-fonts/ui/term-tips.js"), self.html.index("HermesTermTips.mount("))

    def test_every_local_asset_gets_a_version(self):
        # 캐시가 1년 고정이라 버전 없는 주소가 하나라도 남으면 고쳐도 옛 파일이 보인다.
        # app을 불러오면 db.init_db()가 돈다 — 운영 DB 대신 임시 DB를 가리키게 한 뒤 불러온다.
        import db
        original = db.DB_PATH
        with tempfile.TemporaryDirectory() as tmp:
            db.DB_PATH = Path(tmp) / "layout.db"
            try:
                with contextlib.redirect_stderr(io.StringIO()):
                    import app
                html = app.root().body.decode("utf-8")
            finally:
                db.DB_PATH = original
        assets = re.findall(r'/(?:static|reader-fonts/ui)/[A-Za-z0-9._-]+\.(?:js|css)[^"]*"', html)
        self.assertGreaterEqual(len(assets), len(ORDER) + 10)
        for ref in assets:
            self.assertRegex(ref, r"\?v=[1-9]\d*\"$", msg=ref)


if __name__ == "__main__":
    unittest.main()
