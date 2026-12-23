import contextlib
import io
import json
import os
import sqlite3
import subprocess
import tempfile
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import db
import settings
import ticker_names
import sa_llm
from scripts import sa_publish, sa_summarize_claude


# 폴백 동작 검증용 순번(설정 화면에서는 아직 Claude를 고를 수 없다)
import summary_config as _sc  # noqa: E402
GROK_THEN_CLAUDE = _sc.normalize({"slots": [{"model": "grok-4.7", "effort": "default"},
                                             {"model": "claude-opus-5-5", "effort": "default"}]})
CLAUDE_THEN_GROK = _sc.normalize({"slots": [{"model": "claude-opus-5-5", "effort": "default"},
                                             {"model": "grok-4.7", "effort": "default"}]})


class SummaryChainTests(unittest.TestCase):
    """요약 순번은 대시보드 설정(summary_config)을 따른다 — 2026-09-26부터 Grok 4.7 한 칸."""

    def test_default_chain_is_grok_47_only(self):
        with patch.dict(os.environ, {"SA_SUMMARY_CONFIG_IGNORE_DB": "1"}):
            chain = sa_summarize_claude.summary_chain()
        self.assertEqual([name for name, _ in chain], ["grok-4.7"])

    def test_chain_passes_model_and_reasoning_to_grok(self):
        cfg = {"providers": ["grok"], "grok_model": "grok-4.7", "reasoning": {"grok": "high"}}
        with patch.object(sa_summarize_claude, "call_grok", return_value=("t", "grok-4.7")) as g:
            name, fn = sa_summarize_claude.summary_chain(cfg)[0]
            fn("prompt", title="T")
        g.assert_called_once_with("prompt", title="T", model="grok-4.7", reasoning="high")

    def test_chain_follows_catalog_order_across_providers(self):
        cfg = {"providers": ["codex", "grok"], "claude_model": "claude-opus-5-5",
               "codex_model": "gpt-6-luna", "grok_model": "grok-4.6",
               "reasoning": {"claude": "default", "codex": "low", "grok": "default"}}
        with patch.object(sa_summarize_claude, "call_codex", return_value=(None, None)) as c, \
             patch.object(sa_summarize_claude, "call_grok", return_value=("t", "grok-4.6")) as g:
            chain = sa_summarize_claude.summary_chain(cfg)
            self.assertEqual([name for name, _ in chain], ["gpt-6-luna", "grok-4.6"])
            chain[0][1]("p", title="T")
            chain[1][1]("p", title="T")
        c.assert_called_once_with("p", title="T", model="gpt-6-luna", reasoning="low")
        g.assert_called_once_with("p", title="T", model="grok-4.6", reasoning="default")

    def test_round_robin_by_article_id(self):
        """2026-10-12: 순차 폴백 → 라운드로빈. 시작 모델은 기사 id로 돌고, 나머지가 뒤를 받는다."""
        cfg = {"providers": ["claude", "codex", "grok"], "claude_model": "claude-opus-5-5",
               "codex_model": "gpt-6-sol", "grok_model": "grok-4.7",
               "reasoning": {"claude": "default", "codex": "default", "grok": "default"}}
        names = lambda aid: [n for n, _ in sa_summarize_claude.summary_chain(cfg, article_id=aid)]
        self.assertEqual(names(9), ["claude-opus-5-5", "gpt-6-sol", "grok-4.7"])
        self.assertEqual(names(10), ["gpt-6-sol", "grok-4.7", "claude-opus-5-5"])
        self.assertEqual(names(11), ["grok-4.7", "claude-opus-5-5", "gpt-6-sol"])
        self.assertEqual(names(None), ["claude-opus-5-5", "gpt-6-sol", "grok-4.7"])
        one = dict(cfg, providers=["grok"])
        self.assertEqual([n for n, _ in sa_summarize_claude.summary_chain(one, article_id=10)], ["grok-4.7"])

    def test_config_normalize_and_validate(self):
        import summary_config as sc
        base = sc.DEFAULT_CONFIG
        self.assertEqual(base["slots"], [{"model": "grok-4.7", "effort": "default"}])
        self.assertEqual(sc.normalize({"slots": []})["slots"], base["slots"])          # 비면 기본값
        codex = _sc.llm_catalog.options("codex")[0]["value"]   # 카탈로그 이름 변경에도 안 깨지게
        claude = _sc.llm_catalog.options("claude")[0]["value"]
        ok = {"slots": [{"model": claude, "effort": "high"}, {"model": codex, "effort": "medium"},
                        {"model": claude, "effort": "high"}]}                # 같은 모델 여러 칸 허용
        self.assertIsNone(sc.validate(ok, base))
        self.assertIsNotNone(sc.validate({"slots": []}, base))
        self.assertIsNotNone(sc.validate({"slots": [{"model": "grok-4.7"}] * 6}, base))   # 최대 5칸
        self.assertIsNotNone(sc.validate({"slots": [{"model": "grok-9", "effort": "default"}]}, base))
        self.assertIsNotNone(sc.validate({"slots": [{"model": "grok-4.7", "effort": "ultra"}]}, base))
        self.assertIsNotNone(sc.validate({"providers": ["grok"]}, base))               # 옛 형식 POST는 거부
        # 옛 저장값(제공사 순번)은 읽을 때 슬롯으로 옮긴다
        legacy = sc.normalize({"providers": ["codex", "grok"], "codex_model": "gpt-6-astra",
                               "reasoning": {"codex": "low"}})
        self.assertEqual(legacy["slots"], [{"model": "gpt-6-astra", "effort": "low"},
                                           {"model": "grok-4.7", "effort": "default"}])
        self.assertEqual(legacy["providers"], ["codex", "grok"])
        self.assertIsNone(sc.validate(legacy, legacy))

    def test_slots_round_robin_with_duplicates(self):
        cfg = {"slots": [{"model": "claude-opus-5-5", "effort": "default"},
                         {"model": "grok-4.7", "effort": "high"},
                         {"model": "claude-opus-5-5", "effort": "default"}]}
        names = lambda aid: [n for n, _ in sa_summarize_claude.summary_chain(cfg, article_id=aid)]
        self.assertEqual(names(3), ["claude-opus-5-5", "grok-4.7"])
        self.assertEqual(names(4), ["grok-4.7", "claude-opus-5-5"])
        self.assertEqual(names(5), ["claude-opus-5-5", "grok-4.7"])    # 3번 칸 시작, 같은 모델은 한 번만
        with patch.object(sa_summarize_claude, "call_grok", return_value=("t", "grok-4.7")) as g:
            sa_summarize_claude.summary_chain(cfg, article_id=4)[0][1]("p", title="T")
        g.assert_called_once_with("p", title="T", model="grok-4.7", reasoning="high")

    def test_catalog_outage_keeps_saved_model_in_options(self):
        """Astra 검토(2026-09-26): 카탈로그 장애 중에도 저장된 모델이 목록에 남아야 화면이 실제와 같다."""
        import summary_config as sc
        cfg = sc.normalize({"slots": [{"model": "gpt-6-astra", "effort": "default"}]})
        with patch.object(sc, "llm_catalog", None):
            values = [o["value"] for o in sc.model_options(cfg) if o["provider"] == "codex"]
            self.assertIn("gpt-6-astra", values)
            self.assertIsNone(sc.validate(cfg, cfg))
            self.assertIsNotNone(sc.validate({"slots": [{"model": "gpt-9-bogus", "effort": "default"}]}, cfg))

class SummaryPipelineTests(unittest.TestCase):
    def test_validate_normalizes_tickers_and_markdown(self):
        result = sa_summarize_claude.validate(
            {
                "ticker": "googl, GOOG, 005930.KS, bad ticker",
                "company_name": "**Alphabet**·삼성전자",
                "headline": "[Alphabet](https://example.com), 서비스_공개",
                "summary_details": ["**첫째**", "둘째"],
                "ticker_color": "GREEN",
            }
        )
        self.assertEqual(result["ticker"], "GOOGL, GOOG, 005930.KS")
        self.assertEqual(result["company_name"], "Alphabet·삼성전자")
        self.assertEqual(result["headline"], "Alphabet, 서비스 공개")
        self.assertEqual(result["summary_details"], ["첫째", "둘째"])
        self.assertEqual(result["ticker_color"], "green")

    def test_prompt_uses_only_collected_source_and_does_not_pad(self):
        prompt = sa_summarize_claude._PROMPT_TMPL
        self.assertIn("아래 기사 원문에 있는 내용만", prompt)
        self.assertIn("1~2개로 충분하다", prompt)
        self.assertIn("한 항목에 사실 하나", prompt)
        self.assertIn("명사구·체언으로 끝낸다", prompt)
        self.assertIn("사전 지식", prompt)
        self.assertNotIn("4~6개", prompt)
        self.assertNotIn("핵심 정보를 반드시 포함", prompt)
        self.assertNotIn("짧은 완결 문장", prompt)

    def test_validate_accepts_one_detail_sentence(self):
        result = sa_summarize_claude.validate(
            {
                "ticker": "WBD",
                "company_name": "Warner Bros. Discovery",
                "headline": "Paramount, 월요일 법무장관 회동",
                "summary_details": ["Variety는 월요일 회동 예정이라고 보도했다."],
                "ticker_color": "blue",
            }
        )
        self.assertEqual(len(result["summary_details"]), 1)

    def test_validate_rejects_han_and_kana(self):
        for contaminated in ("売上 증가", "メーカー 전망"):
            with self.subTest(contaminated=contaminated):
                with self.assertRaises(ValueError):
                    sa_summarize_claude.validate(
                        {"headline": contaminated, "summary_details": ["정상 문장"]}
                    )

    def test_parse_claude_stream_prefers_result_event(self):
        output = "\n".join(
            [
                json.dumps(
                    {
                        "type": "assistant",
                        "message": {
                            "model": "claude-opus-4-8",
                            "content": [{"type": "text", "text": "draft"}],
                        },
                    }
                ),
                json.dumps({"type": "result", "subtype": "success", "result": "final"}),
            ]
        )
        self.assertEqual(
            sa_llm._parse_claude_stream(output),
            ("final", "claude-opus-4-8"),
        )

    def test_call_claude_timeout_returns_empty_result(self):
        expired = subprocess.TimeoutExpired(cmd="claude", timeout=1)
        with (
            patch.dict(os.environ, {"HERMES_LLM_LOG_DISABLED": "1"}),  # 실제 이력 DB 오염 방지
            patch.object(sa_llm.subprocess, "run", side_effect=expired),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            result = sa_llm.call_claude("test", timeout=1)
        self.assertEqual(result, (None, None))


_GROK_ENVELOPE = {
    "text": "ok",
    "stopReason": "end_turn",
    "sessionId": "s",
    "usage": {
        "input_tokens": 8428, "cache_read_input_tokens": 10496,
        "cache_creation_input_tokens": 0, "output_tokens": 25,
        "reasoning_tokens": 24, "total_tokens": 18949,
    },
    "num_turns": 1,
    "modelUsage": {
        "grok-4.6-build": {
            "inputTokens": 8428, "outputTokens": 25, "cacheReadInputTokens": 10496,
            "cacheCreationInputTokens": 0, "modelCalls": 1,
        }
    },
}

_CLAUDE_STREAM = "\n".join([
    json.dumps({"type": "system", "subtype": "init", "model": "claude-opus-4-8"}),
    json.dumps({
        "type": "assistant",
        "message": {"model": "claude-opus-4-8", "content": [{"type": "text", "text": "draft"}]},
    }),
    json.dumps({
        "type": "result", "subtype": "success", "result": "final",
        "usage": {"input_tokens": 1200, "output_tokens": 80,
                  "cache_read_input_tokens": 300, "cache_creation_input_tokens": 40},
        "modelUsage": {"claude-opus-4-8": {"inputTokens": 1200, "outputTokens": 80}},
    }),
])


@unittest.skipIf(sa_llm.llm_log is None, "hermes-llm-log 모듈 없음")
class LlmLogWiringTests(unittest.TestCase):
    """LLM 호출 이력(llm_log) 배선 — 실 CLI 없이 fixture로 행이 남는지 확인."""

    def setUp(self):
        self._tempdir = tempfile.TemporaryDirectory()
        self._db = Path(self._tempdir.name) / "llm_calls.db"
        self._env = patch.dict(
            os.environ, {"HERMES_LLM_LOG_DB": str(self._db), "HERMES_LLM_LOG_DISABLED": ""}
        )
        self._env.start()

    def tearDown(self):
        self._env.stop()
        self._tempdir.cleanup()

    def _rows(self):
        if not self._db.exists():
            return []
        conn = sqlite3.connect(str(self._db))
        conn.row_factory = sqlite3.Row
        try:
            return [dict(r) for r in conn.execute("SELECT * FROM calls ORDER BY id")]
        finally:
            conn.close()

    @staticmethod
    def _proc(stdout: str, rc: int = 0, stderr: str = ""):
        return subprocess.CompletedProcess(args=[], returncode=rc, stdout=stdout, stderr=stderr)

    # ── 파서 ──
    def test_parse_grok_json_envelope(self):
        text, usage = sa_llm._parse_grok_json(json.dumps(_GROK_ENVELOPE, indent=2))
        self.assertEqual(text, "ok")
        self.assertEqual(usage["model"], "grok-4.6-build")
        self.assertEqual((usage["input_tokens"], usage["output_tokens"]), (8428, 25))
        self.assertEqual((usage["cache_read_tokens"], usage["cache_write_tokens"]), (10496, 0))

    def test_parse_grok_json_passes_plain_output_through(self):
        # plain 출력(구버전)·요약 JSON 텍스트('{'로 시작)는 봉투가 아니므로 strip만 하고 그대로.
        self.assertEqual(sa_llm._parse_grok_json("ok\n"), ("ok", {}))
        summary = '{"ticker":"AAPL","headline":"제목"}'
        self.assertEqual(sa_llm._parse_grok_json(summary + "\n"), (summary, {}))
        self.assertEqual(sa_llm._parse_grok_json(""), (None, {}))

    def test_parse_claude_stream_ex_reads_usage_from_result_event(self):
        text, model, usage = sa_llm._parse_claude_stream_ex(_CLAUDE_STREAM)
        self.assertEqual((text, model), ("final", "claude-opus-4-8"))
        self.assertEqual(usage["model"], "claude-opus-4-8")
        self.assertEqual((usage["input_tokens"], usage["output_tokens"]), (1200, 80))
        self.assertEqual((usage["cache_read_tokens"], usage["cache_write_tokens"]), (300, 40))
        # 기존 2-튜플 API는 그대로
        self.assertEqual(sa_llm._parse_claude_stream(_CLAUDE_STREAM), ("final", "claude-opus-4-8"))

    # ── call_grok ──
    def test_call_grok_records_row_with_actual_model_and_tokens(self):
        with (
            patch.object(sa_llm, "_grok_default_model", return_value="grok-4.6"),
            patch.object(sa_llm, "GROK_MODEL", ""),
            patch.object(sa_llm.subprocess, "run", return_value=self._proc(json.dumps(_GROK_ENVELOPE))) as run,
        ):
            result = sa_llm.call_grok("p", timeout=5, title="AAPL: test title")
        self.assertEqual(result, ("ok", "grok-4.6"))   # 반환 모델(summary_model)은 기존대로
        self.assertIn("--output-format", run.call_args.args[0])
        self.assertEqual(run.call_args.args[0][run.call_args.args[0].index("--output-format") + 1], "json")
        rows = self._rows()
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual((r["service"], r["provider"], r["model"]), ("sa", "grok", "grok-4.6-build"))
        self.assertEqual((r["purpose"], r["title"], r["backend"]), ("summary", "AAPL: test title", "cli"))
        self.assertEqual((r["input_tokens"], r["output_tokens"]), (8428, 25))
        self.assertEqual((r["cache_read_tokens"], r["cache_write_tokens"]), (10496, 0))
        self.assertEqual(r["status"], "ok")
        self.assertIsNone(r["reasoning"])

    def test_call_grok_nonzero_exit_records_error_row(self):
        with (
            patch.object(sa_llm, "_grok_default_model", return_value="grok-4.6"),
            patch.object(sa_llm.subprocess, "run", return_value=self._proc("", rc=1, stderr="boom")),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            self.assertEqual(sa_llm.call_grok("p", timeout=5, title="T"), (None, None))
        rows = self._rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["status"], rows[0]["model"]), ("error", "grok-4.6"))
        self.assertIn("rc=1", rows[0]["error"])

    def test_call_codex_failure_records_reason_from_events(self):
        events = json.dumps({"type": "thread.started"}) + "\n" + json.dumps(
                {"type": "turn.failed", "error": {"message": "You've hit your usage limit."}})
        with (
            patch.object(sa_llm.subprocess, "run", return_value=self._proc(events, rc=1)),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            self.assertEqual(sa_llm.call_codex("p", timeout=5, title="T"), (None, None))
        self.assertEqual(self._rows()[0]["error"], "rc=1: You've hit your usage limit.")

    # ── call_claude ──
    def test_call_claude_records_usage_and_alias(self):
        with patch.object(sa_llm.subprocess, "run", return_value=self._proc(_CLAUDE_STREAM)):
            self.assertEqual(sa_llm.call_claude("p", timeout=5, title="T"), ("final", "claude-opus-4-8"))
        rows = self._rows()
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual((r["provider"], r["model"], r["status"]), ("claude", "claude-opus-4-8", "ok"))
        self.assertEqual((r["input_tokens"], r["output_tokens"]), (1200, 80))
        self.assertEqual((r["cache_read_tokens"], r["cache_write_tokens"]), (300, 40))
        self.assertEqual(json.loads(r["meta"])["alias"], sa_llm.CLAUDE_MODEL)
        self.assertEqual(r["title"], "T")

    def test_call_claude_timeout_records_timeout_row(self):
        expired = subprocess.TimeoutExpired(cmd="claude", timeout=1)
        with (
            patch.object(sa_llm.subprocess, "run", side_effect=expired),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            self.assertEqual(sa_llm.call_claude("p", timeout=1, title="T"), (None, None))
        rows = self._rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["status"], rows[0]["model"]), ("timeout", sa_llm.CLAUDE_MODEL))

    # ── 본업 실패 불가: 이력 코드가 어떤 상태여도 요약 결과는 그대로 ──
    def test_summary_survives_missing_llm_log_module(self):
        with (
            patch.object(sa_llm, "llm_log", None),
            patch.object(sa_llm, "_grok_default_model", return_value="grok-4.6"),
            patch.object(sa_llm.subprocess, "run", return_value=self._proc(json.dumps(_GROK_ENVELOPE))),
        ):
            self.assertEqual(sa_llm.call_grok("p", timeout=5, title="T"), ("ok", "grok-4.6"))
        with (
            patch.object(sa_llm, "llm_log", None),
            patch.object(sa_llm.subprocess, "run", return_value=self._proc(_CLAUDE_STREAM)),
        ):
            self.assertEqual(sa_llm.call_claude("p", timeout=5, title="T"), ("final", "claude-opus-4-8"))
        self.assertEqual(self._rows(), [])

    def test_summary_survives_unwritable_log_db(self):
        err = io.StringIO()
        with (
            patch.dict(os.environ, {"HERMES_LLM_LOG_DB": "/dev/null/x/calls.db"}),
            patch.object(sa_llm, "_grok_default_model", return_value="grok-4.6"),
            patch.object(sa_llm.subprocess, "run", return_value=self._proc(json.dumps(_GROK_ENVELOPE))),
            contextlib.redirect_stderr(err),
        ):
            self.assertEqual(sa_llm.call_grok("p", timeout=5, title="T"), ("ok", "grok-4.6"))
        with (
            patch.dict(os.environ, {"HERMES_LLM_LOG_DB": "/dev/null/x/calls.db"}),
            patch.object(sa_llm.subprocess, "run", return_value=self._proc(_CLAUDE_STREAM)),
            contextlib.redirect_stderr(err),
        ):
            self.assertEqual(sa_llm.call_claude("p", timeout=5, title="T"), ("final", "claude-opus-4-8"))
        self.assertIn("[llm_log] record failed", err.getvalue())

    def test_summary_survives_broken_log_calls(self):
        # Call 생성·finish·usage가 전부 예외를 내도 반환값은 그대로.
        class Broken:
            def __init__(self, *a, **k):
                raise RuntimeError("no call")
        with (
            patch.object(sa_llm.llm_log, "Call", Broken),
            patch.object(sa_llm, "_grok_default_model", return_value="grok-4.6"),
            patch.object(sa_llm.subprocess, "run", return_value=self._proc(json.dumps(_GROK_ENVELOPE))),
        ):
            self.assertEqual(sa_llm.call_grok("p", timeout=5, title="T"), ("ok", "grok-4.6"))
        with (
            patch.object(sa_llm.llm_log.Call, "finish", side_effect=RuntimeError("finish")),
            patch.object(sa_llm.llm_log.Call, "usage", side_effect=RuntimeError("usage")),
            patch.object(sa_llm.subprocess, "run", return_value=self._proc(_CLAUDE_STREAM)),
        ):
            self.assertEqual(sa_llm.call_claude("p", timeout=5, title="T"), ("final", "claude-opus-4-8"))

    def test_parse_grok_json_falls_back_to_raw_on_broken_envelope(self):
        # 봉투처럼 보이지만 해석 중 예외 → 원문 stdout(strip) 그대로.
        with patch.object(sa_llm, "_usage_from_envelope", side_effect=RuntimeError("x")):
            raw = json.dumps(_GROK_ENVELOPE)
            self.assertEqual(sa_llm._parse_grok_json(raw + "\n"), (raw, {}))
        self.assertEqual(sa_llm._parse_grok_json('{"text": "broken'), ('{"text": "broken', {}))

    # ── 1차 실패 → 폴백: 행 2개 ──
    def test_fallback_leaves_failure_row_and_success_row_with_article_title(self):
        summary = json.dumps({
            "ticker": "AAPL", "company_name": "Apple", "headline": "제목",
            "summary_details": ["하나"], "ticker_color": "blue",
        }, ensure_ascii=False)
        claude_stream = "\n".join([
            json.dumps({"type": "system", "model": "claude-opus-4-8"}),
            json.dumps({"type": "result", "subtype": "success", "result": summary,
                        "usage": {"input_tokens": 10, "output_tokens": 5},
                        "modelUsage": {"claude-opus-4-8": {"outputTokens": 5}}}),
        ])
        # id 2 → 라운드로빈 시작이 0번(grok), 실패하면 claude
        row = {"id": 2, "ticker": "AAPL", "original_title": "AAPL: Apple raises prices"}
        with (
            patch.object(sa_summarize_claude.summary_config, "load", return_value=GROK_THEN_CLAUDE),
            patch.object(sa_summarize_claude, "parse_article",
                         return_value=("article body " * 80, "sa_api", [], None)),
            patch.object(sa_llm, "_grok_default_model", return_value="grok-4.6"),
            patch.object(sa_llm.subprocess, "run",
                         side_effect=[subprocess.TimeoutExpired(cmd="grok", timeout=1),
                                      self._proc(claude_stream)]),
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            outcome = sa_summarize_claude.attempt_article(row)
        self.assertIsInstance(outcome, sa_summarize_claude.AttemptSuccess)
        self.assertEqual(outcome.summary_model, "claude-opus-4-8")
        rows = self._rows()
        self.assertEqual([(r["provider"], r["status"]) for r in rows],
                         [("grok", "timeout"), ("claude", "ok")])
        self.assertEqual({r["title"] for r in rows}, {"AAPL: Apple raises prices"})
        self.assertEqual(rows[1]["input_tokens"], 10)


class OutputValidationFallbackTests(unittest.TestCase):
    """Astra 검토(2026-09-26): 응답은 왔지만 검증에 실패하면 다음 순번 모델로 넘어간다."""

    GOOD = json.dumps({"ticker": "AAPL", "company_name": "Apple", "headline": "제목",
                       "summary_details": ["하나"], "ticker_color": "blue"}, ensure_ascii=False)

    def _run(self, responses):
        calls = []

        def model(name, response):
            def fn(prompt, title=None):
                calls.append(name)
                return response, name
            return fn
        chain = [(f"m{i}", model(f"m{i}", r)) for i, r in enumerate(responses)]
        row = {"id": 1, "ticker": "AAPL", "original_title": "AAPL: Apple raises prices"}
        with (
            patch.object(sa_summarize_claude, "summary_chain", return_value=chain),
            patch.object(sa_summarize_claude, "parse_article",
                         return_value=("article body " * 80, "sa_api", [], None)),
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            return sa_summarize_claude.attempt_article(row), calls

    def test_invalid_output_falls_through_to_next_model(self):
        missing = json.dumps({"ticker": "AAPL", "company_name": "Apple", "headline": "",
                              "summary_details": [], "ticker_color": "blue"})
        for bad in ("그냥 문장입니다", missing):
            outcome, calls = self._run([bad, self.GOOD])
            self.assertIsInstance(outcome, sa_summarize_claude.AttemptSuccess)
            self.assertEqual((calls, outcome.summary_model), (["m0", "m1"], "m1"))

    def test_every_model_invalid_fails_with_last_reason(self):
        outcome, calls = self._run(["문장", "", "{}"])
        self.assertIsInstance(outcome, sa_summarize_claude.AttemptFailure)
        self.assertEqual(calls, ["m0", "m1", "m2"])
        self.assertTrue(outcome.reason)

    def test_first_valid_output_stops_the_chain(self):
        outcome, calls = self._run([self.GOOD, self.GOOD])
        self.assertEqual((calls, outcome.summary_model), (["m0"], "m0"))


class GrokModelDetectionTests(unittest.TestCase):
    """grok 기본 모델 탐지 — 간헐 실패로 버전('grok-4.5')이 소실되지 않아야 한다."""

    def setUp(self):
        self.catalog_patch = patch.object(sa_llm.llm_catalog, "resolve", return_value=None)
        self.catalog_patch.start()
        self.addCleanup(self.catalog_patch.stop)
        self._tempdir = tempfile.TemporaryDirectory()
        self._orig_cache = sa_llm.GROK_MODEL_CACHE
        sa_llm.GROK_MODEL_CACHE = Path(self._tempdir.name) / "grok_model.json"
        sa_llm._GROK_DEFAULT_MODEL = None   # 프로세스 메모리 캐시 초기화

    def tearDown(self):
        sa_llm.GROK_MODEL_CACHE = self._orig_cache
        sa_llm._GROK_DEFAULT_MODEL = None
        self._tempdir.cleanup()

    def test_shared_catalog_observation_skips_local_probe(self):
        with patch.object(sa_llm.llm_catalog, "resolve", return_value={"resolved_model": "grok-shared"}), patch.object(sa_llm, "_probe_grok_model") as probe:
            self.assertEqual(sa_llm._grok_default_model(), "grok-shared")
            probe.assert_not_called()

    def test_probe_success_is_cached_to_disk(self):
        with patch.object(sa_llm, "_probe_grok_model", return_value="grok-4.5"):
            self.assertEqual(sa_llm._grok_default_model(), "grok-4.5")
        self.assertTrue(sa_llm.GROK_MODEL_CACHE.exists())
        cached, _fresh = sa_llm._read_grok_model_cache()
        self.assertEqual(cached, "grok-4.5")

    def test_probe_failure_falls_back_to_stale_cache(self):
        # 어제 저장된(만료된) 캐시가 있으면 탐지 실패해도 버전을 유지한다.
        sa_llm.GROK_MODEL_CACHE.write_text(
            json.dumps({"model": "grok-4.5", "fetched_at": time.time() - 86400 * 5}),
            encoding="utf-8",
        )
        with (
            patch.object(sa_llm, "_probe_grok_model", return_value=None),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            self.assertEqual(sa_llm._grok_default_model(), "grok-4.5")

    def test_probe_failure_without_cache_marks_unknown(self):
        with (
            patch.object(sa_llm, "_probe_grok_model", return_value=None),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            self.assertEqual(sa_llm._grok_default_model(), sa_llm.GROK_MODEL_UNKNOWN)

    def test_fresh_cache_skips_probe(self):
        sa_llm.GROK_MODEL_CACHE.write_text(
            json.dumps({"model": "grok-9", "fetched_at": time.time()}), encoding="utf-8"
        )
        with patch.object(sa_llm, "_probe_grok_model") as probe:
            self.assertEqual(sa_llm._grok_default_model(), "grok-9")
        probe.assert_not_called()

    def test_probe_retries_once_on_transient_failure(self):
        ok = subprocess.CompletedProcess(args=[], returncode=0, stdout="Default model: grok-4.5\n", stderr="")
        with patch.object(
            sa_llm.subprocess, "run",
            side_effect=[subprocess.TimeoutExpired(cmd="grok", timeout=1), ok],
        ):
            self.assertEqual(sa_llm._probe_grok_model(), "grok-4.5")


class BatchResilienceTests(unittest.TestCase):
    def setUp(self):
        self._original_path = db.DB_PATH
        self._tempdir = tempfile.TemporaryDirectory()
        db.DB_PATH = Path(self._tempdir.name) / "summary.db"
        with contextlib.redirect_stdout(io.StringIO()):
            db.init_db()
        # 배치 격리·폴백 자체를 검증하는 테스트이므로 순번을 Claude → grok으로 고정한다.
        # (실제 순번 규칙은 SummaryChainTests에서 별도로 검증)
        self._load = patch.object(sa_summarize_claude.summary_config, "load",
                                  return_value=CLAUDE_THEN_GROK)
        self._load.start()
        # 라운드로빈 회전(기사 id)은 끄고 설정 순서 그대로 — 회전은 SummaryChainTests에서 검증.
        _chain = sa_summarize_claude.summary_chain
        self._rr = patch.object(sa_summarize_claude, "summary_chain",
                                side_effect=lambda config=None, article_id=None: _chain(config))
        self._rr.start()
        self._gap = settings.ARTICLE_GAP_SECONDS
        settings.ARTICLE_GAP_SECONDS = 0
        # SA 페이지 직접 수집(site) 경로 검증 — 2026-10-11부터 기본은 Grok 원문 모드
        self._mode = patch.object(settings, "SOURCE_MODE", "site")
        self._mode.start()

    def tearDown(self):
        self._mode.stop()
        self._rr.stop()
        self._load.stop()
        settings.ARTICLE_GAP_SECONDS = self._gap
        db.DB_PATH = self._original_path
        self._tempdir.cleanup()

    def _pending(self, email_id: str, minute: int) -> int:
        article_id = db.insert_pending_article(
            email_id=email_id,
            ticker="AAPL",
            article_url=f"https://seekingalpha.com/news/{email_id}-test",
            original_title=f"AAPL: test {email_id}",
            email_time_et=f"2026-08-01 01:{minute:02d} KST",
        )
        self.assertIsNotNone(article_id)
        return int(article_id)

    @staticmethod
    def _response(headline: str) -> str:
        return json.dumps(
            {
                "ticker": "AAPL",
                "company_name": "Apple",
                "headline": headline,
                "summary_details": ["첫 번째", "두 번째", "세 번째", "네 번째"],
                "ticker_color": "blue",
            },
            ensure_ascii=False,
        )

    def _row(self, article_id: int):
        with db.get_conn() as conn:
            return conn.execute(
                "SELECT * FROM articles WHERE id = ?", (article_id,)
            ).fetchone()

    def test_claude_timeout_grok_success_publishes_and_continues(self):
        first = self._pending("9101", 1)
        second = self._pending("9102", 2)
        with (
            patch.object(
                sa_summarize_claude,
                "parse_article",
                return_value=("article body " * 80, "playwright_auth", [], None),
            ),
            patch.object(
                sa_summarize_claude,
                "call_claude",
                side_effect=[(None, None), (self._response("둘째 기사"), "claude-opus-5")],
            ),
            patch.object(
                sa_summarize_claude,
                "call_grok",
                return_value=(self._response("첫 기사"), "grok-4.5"),
            ) as grok,
            patch.object(ticker_names, "fill_company", side_effect=lambda _t, c: c),
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            result = sa_summarize_claude.run_batch(2)

        self.assertEqual((result.succeeded, result.failed), (2, 0))
        self.assertEqual(grok.call_count, 1)
        self.assertEqual(self._row(first)["pub_status"], db.STATUS_PUBLISHED)
        self.assertEqual(self._row(first)["summary_model"], "grok-4.5")
        self.assertEqual(self._row(first)["retry_count"], 0)
        self.assertEqual(self._row(second)["pub_status"], db.STATUS_PUBLISHED)
        self.assertEqual(self._row(second)["summary_model"], "claude-opus-5")

    def test_both_models_fail_records_once_and_continues(self):
        first = self._pending("9201", 1)
        second = self._pending("9202", 2)
        with (
            patch.object(
                sa_summarize_claude,
                "parse_article",
                return_value=("article body " * 80, "playwright_auth", [], None),
            ),
            patch.object(
                sa_summarize_claude,
                "call_claude",
                side_effect=[(None, None), (self._response("둘째 기사"), "claude-opus-5")],
            ),
            patch.object(sa_summarize_claude, "call_grok", return_value=(None, None)),
            patch.object(ticker_names, "fill_company", side_effect=lambda _t, c: c),
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            result = sa_summarize_claude.run_batch(2)

        first_row = self._row(first)
        self.assertEqual((result.succeeded, result.failed), (1, 1))
        self.assertEqual(first_row["pub_status"], db.STATUS_PENDING)
        self.assertEqual(first_row["retry_count"], 1)
        self.assertTrue(first_row["last_attempt"])
        self.assertIn("요약 모델 응답 없음", first_row["fail_reason"])
        self.assertEqual(self._row(second)["pub_status"], db.STATUS_PUBLISHED)
        self.assertNotIn(first, [row["id"] for row in db.get_pending_due(batch_size=10)])

    def test_unexpected_article_error_records_once_and_continues(self):
        first = self._pending("9301", 1)
        second = self._pending("9302", 2)
        success = sa_summarize_claude.AttemptSuccess(
            ticker="AAPL",
            company_name="Apple",
            headline="둘째 기사",
            summary_details=["상세"],
            ticker_color="blue",
            parse_method="sa_api",
            summary_model="claude-opus-5",
        )
        with (
            patch.object(
                sa_summarize_claude,
                "attempt_article",
                side_effect=[RuntimeError("boom"), success],
            ),
            patch.object(ticker_names, "fill_company", side_effect=lambda _t, c: c),
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            result = sa_summarize_claude.run_batch(2)

        self.assertEqual((result.succeeded, result.failed), (1, 1))
        self.assertEqual(self._row(first)["retry_count"], 1)
        self.assertIn("예상하지 못한", self._row(first)["fail_reason"])
        self.assertEqual(self._row(second)["pub_status"], db.STATUS_PUBLISHED)

    def test_main_returns_infrastructure_exit_for_database_error(self):
        with (
            patch.object(
                sa_summarize_claude,
                "single_instance",
                return_value=contextlib.nullcontext(True),
            ),
            patch.object(
                sa_summarize_claude.db,
                "get_pending_due",
                side_effect=sqlite3.OperationalError("db down"),
            ),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            exit_code = sa_summarize_claude.main(["--batch", "2"])
        self.assertEqual(exit_code, sa_summarize_claude.EXIT_INFRA_FAILURE)

    def test_main_returns_partial_exit_for_recorded_article_failure(self):
        result = sa_summarize_claude.BatchResult(attempted=2, succeeded=1, failed=1)
        with (
            patch.object(
                sa_summarize_claude,
                "single_instance",
                return_value=contextlib.nullcontext(True),
            ),
            patch.object(sa_summarize_claude, "run_batch", return_value=result),
        ):
            exit_code = sa_summarize_claude.main(["--batch", "2"])
        self.assertEqual(exit_code, sa_summarize_claude.EXIT_PARTIAL_FAILURE)

    def test_batch_waits_between_articles(self):
        self._pending("9401", 1)
        self._pending("9402", 2)
        settings.ARTICLE_GAP_SECONDS = 20
        with (
            patch.object(sa_summarize_claude, "process_article", return_value=True) as proc,
            patch.object(sa_summarize_claude.time, "sleep") as slept,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            sa_summarize_claude.run_batch(2)
        self.assertEqual(proc.call_count, 2)
        slept.assert_called_once_with(20)


class ParseUsesSiteTests(unittest.TestCase):
    def setUp(self):
        self._original_path = db.DB_PATH
        self._tempdir = tempfile.TemporaryDirectory()
        db.DB_PATH = Path(self._tempdir.name) / "parse.db"
        with contextlib.redirect_stdout(io.StringIO()):
            db.init_db()

    def tearDown(self):
        db.DB_PATH = self._original_path
        self._tempdir.cleanup()

    def test_parse_fetches_article_url(self):
        article_id = db.insert_pending_article(
            email_id="6492",
            ticker="WBD",
            article_url="https://seekingalpha.com/news/4636039-paramount",
            original_title="WBD: Paramount to meet California AG",
            email_time_et="2026-08-22 22:21 KST",
        )
        fake = {
            "success": True,
            "content": "SITE FULL ARTICLE " * 80,
            "method": "sa_api_auth",
            "tickers": [{"symbol": "WBD", "name": "Warner Bros. Discovery"}],
        }
        with patch(
            "sa_article_parser.parse_sa_article", return_value=fake
        ) as mocked:
            out = io.StringIO()
            err = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                sa_publish.cmd_parse(int(article_id))
        mocked.assert_called_once_with(
            "https://seekingalpha.com/news/4636039-paramount"
        )
        stdout = out.getvalue()
        stderr = err.getvalue()
        self.assertIn("SITE FULL ARTICLE", stdout)
        self.assertIn("PARSE_METHOD: sa_api_auth", stderr)
        self.assertIn("WBD", stderr)
        src = db.get_source(int(article_id))
        self.assertIsNotNone(src)
        self.assertGreaterEqual(src["chars"], settings.SOURCE_MIN_CHARS)
        self.assertFalse(src["locked"])

    def test_reuse_source_skips_sa_fetch(self):
        article_id = db.insert_pending_article(
            email_id="6493",
            ticker="MRVL",
            article_url="https://seekingalpha.com/news/2-test",
            original_title="MRVL: test",
            email_time_et="2026-08-22 21:00 KST",
        )
        body = "Marvell reported stronger hyperscaler demand. " * 40
        db.save_source(int(article_id), text=body, method="playwright_auth", locked=False)
        content, method, tickers, err = sa_summarize_claude.parse_article(
            int(article_id), reuse_source=True
        )
        self.assertIsNone(err)
        self.assertEqual(method, "playwright_auth")
        self.assertEqual(content, body)
        self.assertEqual(tickers, [])

    def test_reuse_source_rejects_locked_preview(self):
        article_id = db.insert_pending_article(
            email_id="6494",
            ticker="WBD",
            article_url="https://seekingalpha.com/news/3-test",
            original_title="WBD: test",
            email_time_et="2026-08-22 21:00 KST",
        )
        db.save_source(int(article_id), text="preview only", method="sa_api", locked=True)
        content, method, tickers, err = sa_summarize_claude.parse_article(
            int(article_id), reuse_source=True
        )
        self.assertIsNone(content)
        self.assertIn("품질 미달", err)



if __name__ == "__main__":
    unittest.main()


class ForeignTickerBackfillTests(unittest.TestCase):
    """제목에 드러난 비미국 상장사를 티커에 보탠다(#7864 MediaTek 누락)."""

    def test_title_company_missing_from_tickers_is_added(self):
        out = sa_summarize_claude.validate(
            {"ticker": "TSM, QCOM",
             "company_name": "Taiwan Semiconductor Manufacturing Company·Qualcomm",
             "headline": "제목", "summary_details": ["내용"], "ticker_color": "blue"},
            "QCOM: MediaTek takes aim at Qualcomm with TSMC-built 2-nanometer chip",
        )
        self.assertEqual(out["ticker"], "TSM, QCOM, 2454.TW")
        self.assertEqual(
            out["company_name"],
            "Taiwan Semiconductor Manufacturing Company·Qualcomm·MediaTek")

    def test_already_present_or_absent_from_title_is_untouched(self):
        same = sa_summarize_claude.validate(
            {"ticker": "NVDA, 2454.TW", "company_name": "Nvidia·MediaTek",
             "headline": "제목", "summary_details": ["내용"], "ticker_color": "blue"},
            "NVDA: NVIDIA, MediaTek deepen AI collaboration",
        )
        self.assertEqual(same["ticker"], "NVDA, 2454.TW")
        none = sa_summarize_claude.validate(
            {"ticker": "AVGO", "company_name": "Broadcom",
             "headline": "제목", "summary_details": ["내용"], "ticker_color": "blue"},
            "AVGO: Broadcom wins an order",
        )
        self.assertEqual(none["ticker"], "AVGO")

    def test_existing_us_otc_symbol_for_same_company_is_not_duplicated(self):
        """모델이 미국 OTC 심볼로 이미 넣었으면 그대로 둔다(SKHY·SSNLF 같은 다수 사례)."""
        out = sa_summarize_claude.validate(
            {"ticker": "MRAAY, SNPS", "company_name": "Murata Manufacturing·Synopsys",
             "headline": "제목", "summary_details": ["내용"], "ticker_color": "blue"},
            "SNPS: Murata, Synopsys team up on simulation models",
        )
        self.assertEqual(out["ticker"], "MRAAY, SNPS")

    def test_alias_match_is_case_sensitive_and_word_bounded(self):
        """'sap' 같은 영어 단어나 'Wistronics' 류 부분일치로 티커를 붙이지 않는다."""
        out = sa_summarize_claude.validate(
            {"ticker": "GOOG", "company_name": "Alphabet",
             "headline": "제목", "summary_details": ["내용"], "ticker_color": "blue"},
            "GOOGL: Alphabet upsizes its raise as it looks to sap demand for wistron-like parts",
        )
        self.assertEqual(out["ticker"], "GOOG")

    def test_missing_company_name_uses_symbol_and_allows_supplement(self):
        out = sa_summarize_claude.validate(
            {"ticker": "TSM", "company_name": "",
             "headline": "제목", "summary_details": ["내용"], "ticker_color": "blue"},
            "MediaTek news",
        )
        self.assertEqual(out["ticker"], "TSM, 2454.TW")
        self.assertEqual(out["company_name"], "TSM·MediaTek")

    def test_prompt_documents_non_us_ticker_format(self):
        self.assertIn("2454.TW", sa_summarize_claude._PROMPT_TMPL)
        self.assertIn("6981.T", sa_summarize_claude._PROMPT_TMPL)

    def test_backfill_map_symbols_are_portfolio_form(self):
        import foreign_tickers
        for symbol, aliases in foreign_tickers._COMPANIES:      # 이름·다른 심볼은 등록부(company_table)
            self.assertRegex(symbol, r"^[A-Z0-9.]{1,12}$", symbol)
            self.assertTrue(aliases, symbol)


class GrokDriveCase(unittest.TestCase):
    """Grok 연동 시험 공통 — 임시 DB, 드라이브는 가짜로 바꿔 끼운다."""

    def setUp(self):
        import grok_bridge
        self.gb = grok_bridge
        self._original_path = db.DB_PATH
        self._tempdir = tempfile.TemporaryDirectory()
        db.DB_PATH = Path(self._tempdir.name) / "grok.db"
        with contextlib.redirect_stdout(io.StringIO()):
            db.init_db()
        self.gb.ensure_columns()
        self.uploads, self.results = [], {}
        fake = {
            "upload_json": lambda name, parent, obj: self.uploads.append((name, obj)) or "f1",
            "list_children": lambda parent, prefix="": [
                {"id": k, "name": k, "modifiedTime": v[0]} for k, v in self.results.items()],
            "download_text": lambda fid: json.dumps(self.results[fid][1]),
        }
        self._patches = [patch.object(self.gb.gdrive, k, v) for k, v in fake.items()]
        for p in self._patches:
            p.start()
        self.fold = {"root": "r", "requests": "q", "results": "s"}

    def tearDown(self):
        for p in self._patches:
            p.stop()
        db.DB_PATH = self._original_path
        self._tempdir.cleanup()

    def _pending(self, nid: str, url: str | None = None) -> int:
        return int(db.insert_pending_article(
            email_id=nid, ticker="AAPL", article_url=url or f"https://seekingalpha.com/news/{nid}-x",
            original_title="AAPL: t", email_time_et="2026-10-11 01:00 KST"))

    def _status(self, aid):
        with db.get_conn() as conn:
            return dict(conn.execute("SELECT pub_status, source_method, source_text, grok_requested_at "
                                     "FROM articles WHERE id=?", (aid,)).fetchone())



class GrokBridgeTests(GrokDriveCase):
    """Grok Bot 원문 연동(2026-10-11, grok 모드)."""

    def test_requests_once_and_bad_url_fails(self):
        a = self._pending("111")
        b = self._pending("222", url="NO_MAIN_ARTICLE (found 0 related links)")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(self.gb.send_requests(self.fold), 1)
            self.assertEqual(self.gb.send_requests(self.fold), 0)        # 두 번 요청하지 않는다
        self.assertEqual(self.uploads[0][1]["items"], [{"news_id": "111", "url": "https://seekingalpha.com/news/111-x"}])
        self.assertIsNotNone(self._status(a)["grok_requested_at"])
        self.assertEqual(self._status(b)["pub_status"], "failed")

    def test_full_result_becomes_source_partial_waits_until_last_attempt(self):
        a = self._pending("111")
        b = self._pending("222")
        c = self._pending("333")
        with contextlib.redirect_stdout(io.StringIO()):
            self.gb.send_requests(self.fold)
        self.results = {
            "sa_111.json": ("t1", {"status": "full", "attempt": 1, "title": "T", "subtitle": "S",
                                   "key_facts": ["사실 1 " + "가" * 150, "사실 2 " + "나" * 150]}),
            "sa_222.json": ("t1", {"status": "partial", "attempt": 1, "title": "T", "body": "P" * 300}),
            "sa_333.json": ("t1", {"status": "failed", "attempt": 3, "body": "", "note": "blocked"}),
        }
        st = self.gb.collect_results(self.fold)
        self.assertEqual((st["ready"], st["waiting"], st["failed"]), (1, 1, 1))
        self.assertEqual(self._status(a)["source_method"], "grok")
        self.assertTrue(self._status(a)["source_text"].startswith("T\n\nS\n\n- 사실 1"))
        with db.get_conn() as conn:                     # 결과 JSON 원본도 남는다(Grok이 5일 뒤 드라이브에서 지움)
            raw = conn.execute("SELECT grok_result_json FROM articles WHERE id=?", (a,)).fetchone()[0]
        self.assertEqual(json.loads(raw)["status"], "full")
        self.assertIsNone(self._status(b)["source_method"])
        self.assertEqual(self._status(c)["pub_status"], "failed")
        self.assertEqual([r["id"] for r in self.gb.ready_rows(10)], [a])
        # 같은 결과 파일은 다시 내려받지 않고, 3회차 partial이 오면 그걸로 요약
        self.results["sa_222.json"] = ("t2", {"status": "partial", "attempt": 3, "title": "T", "body": "P" * 300})
        self.gb.collect_results(self.fold)
        self.assertEqual(self._status(b)["source_method"], "grok_partial")

    def test_final_flag_overrides_attempt(self):
        """2026-10-13: final=true면 1회차여도 끝(프리미엄 전용 partial은 읽은 만큼으로 요약), false면 3회차여도 기다린다."""
        a, b, c = self._pending("411"), self._pending("422"), self._pending("433")
        with contextlib.redirect_stdout(io.StringIO()):
            self.gb.send_requests(self.fold)
        self.results = {
            "sa_411.json": ("t1", {"status": "partial", "attempt": 1, "final": True, "reason": "premium",
                                   "title": "T", "body": "P" * 300}),
            "sa_422.json": ("t1", {"status": "partial", "attempt": 3, "final": False, "reason": "truncated",
                                   "title": "T", "body": "P" * 300}),
            "sa_433.json": ("t1", {"status": "failed", "attempt": 1, "final": "true", "reason": "not_found"}),
        }
        with contextlib.redirect_stdout(io.StringIO()):
            st = self.gb.collect_results(self.fold)
        self.assertEqual((st["ready"], st["waiting"], st["failed"]), (1, 1, 1))
        self.assertEqual(self._status(a)["source_method"], "grok_partial")
        self.assertIsNone(self._status(b)["source_method"])
        self.assertEqual(self._status(c)["pub_status"], "failed")

    def test_unfinished_result_stays_open_for_hybrid(self):
        """2026-11-26 sa 12623·12624: grok 모드가 차단·끊김 1회차를 failed·partial로 적어 두면, 병행 모드로 바꾼 뒤
        Grok이 다시 올린 전문을 collect_updates가 읽지 않았다. 끝나지 않은 결과는 waiting으로 남는다."""
        a = self._pending("611")
        with contextlib.redirect_stdout(io.StringIO()):
            self.gb.send_requests(self.fold)
        self.results = {"sa_611.json": ("t1", {"status": "failed", "attempt": 1, "final": False, "reason": "blocked"})}
        with contextlib.redirect_stdout(io.StringIO()):
            self.gb.collect_results(self.fold)
        with db.get_conn() as conn:
            self.assertEqual(conn.execute("SELECT grok_status FROM articles WHERE id=?", (a,)).fetchone()[0], "waiting")
            conn.execute("UPDATE articles SET grok_requested_at=? WHERE id=?",
                         (datetime.now(self.gb.KST).isoformat(timespec="seconds"), a))
        self.results = {"sa_611.json": ("t2", {"status": "full", "attempt": 2, "final": True,
                                               "title": "T", "body": "전문 " * 200})}
        with contextlib.redirect_stdout(io.StringIO()):
            st = self.gb.collect_updates(self.fold)
        self.assertEqual(st["adopted"], 1)
        self.assertEqual(self._status(a)["source_method"], "grok")

    def test_short_final_source_fails_at_collect(self):
        """2026-11-25 sa 12601: 유료 기사라 앞부분만 온 partial(final)이 요약 기준 미달이면 받을 때 바로 실패 —
        요약 단계가 같은 원문으로 5번 재시도하지 않게. 짧아도 full(배당 선언 등)은 요약 차례로 간다."""
        a, b = self._pending("511"), self._pending("522")
        with contextlib.redirect_stdout(io.StringIO()):
            self.gb.send_requests(self.fold)
        self.results = {
            "sa_511.json": ("t1", {"status": "partial", "attempt": 1, "final": True, "reason": "premium_only",
                                   "title": "Nvidia slides", "body": "가" * 90}),
            "sa_522.json": ("t1", {"status": "full", "attempt": 1, "final": True,
                                   "title": "KO declares $0.53 dividend", "body": "나" * 90}),
        }
        with contextlib.redirect_stdout(io.StringIO()):
            st = self.gb.collect_results(self.fold)
        self.assertEqual((st["ready"], st["failed"]), (1, 1))
        self.assertEqual(self._status(a)["pub_status"], "failed")
        self.assertEqual(self._status(a)["source_method"], "grok_partial")     # 원문은 남긴다
        with db.get_conn() as conn:
            self.assertIn("유료 기사 앞부분만", conn.execute("SELECT fail_reason FROM articles WHERE id=?", (a,)).fetchone()[0])
        self.assertEqual([r["id"] for r in self.gb.ready_rows(10)], [b])

    def test_grok_batch_never_touches_sa_site(self):
        a = self._pending("111")
        with contextlib.redirect_stdout(io.StringIO()):
            self.gb.send_requests(self.fold)
        self.results = {"sa_111.json": ("t1", {"status": "full", "attempt": 1, "title": "T", "body": "B" * 300})}
        with (
            patch.object(settings, "SOURCE_MODE", "grok"),
            patch.object(self.gb, "folders", return_value=self.fold),
            patch.object(self.gb, "cleanup_requests", return_value=0),
            patch.object(sa_summarize_claude, "process_article", return_value=True) as proc,
            patch.object(sa_summarize_claude.subprocess, "run") as site,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            sa_summarize_claude.run_batch(10)
        site.assert_not_called()
        self.assertEqual(proc.call_args.kwargs.get("reuse_source"), True)
        self.assertEqual(proc.call_args.args[0]["id"], a)

    def test_newest_duplicate_result_wins(self):
        """교체 시 Grok은 새 파일을 올리고 옛 파일을 휴지통으로 보낸다 — 잠깐 둘이면 최신 것."""
        a = self._pending("111")
        with contextlib.redirect_stdout(io.StringIO()):
            self.gb.send_requests(self.fold)
        files = [{"id": "old", "name": "sa_111.json", "modifiedTime": "2026-10-11T01:00:00Z"},
                 {"id": "new", "name": "sa_111.json", "modifiedTime": "2026-10-11T02:00:00Z"}]
        data = {"old": {"status": "failed", "attempt": 1},
                "new": {"status": "full", "attempt": 2, "title": "T", "key_facts": ["가" * 300]}}
        with patch.object(self.gb.gdrive, "list_children", lambda parent, prefix="": files), \
             patch.object(self.gb.gdrive, "download_text", lambda fid: json.dumps(data[fid])):
            self.gb.collect_results(self.fold)
        self.assertEqual(self._status(a)["source_method"], "grok")


class HybridGrokTests(GrokDriveCase):
    """병행 모드(2026-11-26): Jina로 게시하고, 대기 시간 안에 온 Grok 결과로 Jina가 못 준 기사만 갱신한다."""

    JINA_FULL = "# T\n\nApple raised its dividend to $0.27.\n\n## Recommended For You\n\nx"
    JINA_CUT = "# T\n\n*   The trial, known as LINK, is intended for people with tetraplegia, the\n\n## Recommended For You"

    def _published(self, nid: str, source: str, method: str = "jina_reader") -> int:
        aid = self._pending(nid)
        db.save_source(aid, text=source, method=method, locked=False)
        db.publish_article(aid, ticker="AAPL", company_name="Apple", headline="h", summary_details=["a", "b"],
                           parse_method=method)
        return aid

    def _parse_method(self, aid):
        with db.get_conn() as conn:
            return dict(conn.execute("SELECT parse_method, grok_status, retry_count FROM articles WHERE id=?",
                                     (aid,)).fetchone())

    def test_jina_cut(self):
        self.assertFalse(self.gb.jina_cut(self.JINA_FULL))
        self.assertTrue(self.gb.jina_cut(self.JINA_CUT))
        self.assertTrue(self.gb.jina_cut('“I would do it. These\n\n## Recommended For You'))
        self.assertTrue(self.gb.jina_cut(""))
        promo = ("# T\n\n*   RTX secured a $2.53B contract.  \n*   The  \n\nFresh Stock Ideas, Every Day\n\n"
                 "Explore diverse investing perspectives.\n\nSubscribe to Stock Ideas\n\nSign Up\n\n*   Share\n*   Print\n"
                 "*   [Comments](https://x)\n\n## Recommended For You")        # sa 12667 — 홍보 블록 앞에서 끊김
        self.assertTrue(self.gb.jina_cut(promo))
        self.assertFalse(self.gb.jina_cut(promo.replace("*   The  \n", "")))
        qa = ("# Gold\n\nPrediction markets indicate growing caution over the metal's\n\n## Quick Insights\n\n"
              "*   ### What do markets expect?\n\nKalshi gives a 60% chance.")     # sa 12624 — 문답 블록은 본문이 아니다
        self.assertTrue(self.gb.jina_cut(qa))
        ai = ("# T\n\nQQQ gained\n\n**Seeking Alpha's Disclaimer:**This article was automatically generated by an AI "
              "tool. Seeking Alpha is not a licensed securities dealer.\n\n## Quick Insights\n\n*   ### Q?\n\nA.")
        self.assertTrue(self.gb.jina_cut(ai))                                 # sa 12447 — 면책 문구도 뺀다
        self.assertFalse(self.gb.jina_cut(ai.replace("QQQ gained", "QQQ gained 3%.")))

    def test_adopts_only_where_jina_fell_short(self):
        full = self._published("111", self.JINA_FULL)
        cut = self._published("222", self.JINA_CUT)
        preview = self._published("333", "A" * 300, method="sa_api")
        pending = self._pending("444")                     # Jina가 아직 못 받았다
        for aid in (full, cut, preview, pending):
            with db.get_conn() as conn:
                conn.execute("UPDATE articles SET grok_requested_at=?, grok_status='requested' WHERE id=?",
                             (self.gb._now(), aid))
        good = {"status": "full", "attempt": 1, "title": "T", "key_facts": ["가" * 300]}
        self.results = {f"sa_{n}.json": ("t1", good) for n in ("111", "222", "333", "444")}
        st = self.gb.collect_updates(self.fold)
        self.assertEqual((st["adopted"], st["kept"]), (3, 1))
        self.assertEqual(self._status(full)["source_method"], "jina_reader")
        self.assertEqual(self._parse_method(full)["grok_status"], "full")      # 다시 보지 않는다
        self.assertEqual({r["id"] for r in self.gb.update_rows(10)}, {cut, preview, pending})
        self.assertEqual(self.gb.collect_updates(self.fold)["adopted"], 0)

    def test_wait_limit_and_retry_wait(self):
        old = self._published("111", self.JINA_CUT)
        new = self._published("222", self.JINA_CUT)
        stale = (datetime.now(self.gb.KST) - timedelta(hours=settings.GROK_HYBRID_WAIT_HOURS + 1)).isoformat()
        with db.get_conn() as conn:
            conn.execute("UPDATE articles SET grok_requested_at=?, grok_status='requested' WHERE id=?", (stale, old))
            conn.execute("UPDATE articles SET grok_requested_at=?, grok_status='requested' WHERE id=?",
                         (self.gb._now(), new))
        self.results = {
            "sa_111.json": ("t1", {"status": "full", "attempt": 1, "title": "T", "key_facts": ["가" * 300]}),
            "sa_222.json": ("t1", {"status": "partial", "attempt": 1, "final": False, "body": "P" * 300}),
        }
        st = self.gb.collect_updates(self.fold)
        self.assertEqual((st["timeout"], st["waiting"], st["adopted"]), (1, 1, 0))
        self.assertEqual(self._parse_method(old)["grok_status"], "timeout")   # 늦은 결과로 요약을 바꾸지 않는다
        self.assertEqual(self._parse_method(new)["grok_status"], "waiting")
        self.results["sa_222.json"] = ("t2", {"status": "partial", "attempt": 2, "final": True, "body": "P" * 300})
        self.assertEqual(self.gb.collect_updates(self.fold)["adopted"], 1)

    def test_grok_failure_never_fails_article(self):
        a = self._pending("111", url="NO_MAIN_ARTICLE (found 0 related links)")
        b = self._pending("222")
        with contextlib.redirect_stdout(io.StringIO()):
            self.gb.send_requests(self.fold, fail_bad=False)
        self.results = {"sa_222.json": ("t1", {"status": "failed", "attempt": 3, "final": True})}
        self.gb.collect_updates(self.fold)
        self.assertEqual((self._status(a)["pub_status"], self._status(b)["pub_status"]), ("pending", "pending"))
        self.assertEqual(self._parse_method(b)["grok_status"], "failed")      # final이면 대기 시간 전이라도 종결

    def test_hybrid_batch_updates_then_fetches_rest(self):
        cut = self._published("111", self.JINA_CUT)
        fresh = self._pending("222")
        db.mark_article_read(cut, True)
        with db.get_conn() as conn:
            conn.execute("UPDATE articles SET grok_requested_at=?, grok_status='requested' WHERE id=?",
                         (self.gb._now(), cut))
        self.results = {"sa_111.json": ("t1", {"status": "full", "attempt": 1, "title": "T",
                                               "key_facts": ["가" * 300]})}
        calls = []
        with (
            patch.object(settings, "SOURCE_MODE", "hybrid"),
            patch.object(self.gb, "folders", return_value=self.fold),
            patch.object(self.gb, "cleanup_requests", return_value=0),
            patch.object(sa_summarize_claude, "process_article",
                         side_effect=lambda row, reuse_source=False: calls.append((row["id"], reuse_source)) or True),
            patch.object(sa_summarize_claude, "fetch_source",
                         side_effect=lambda row: calls.append((row["id"], "fetch")) or True),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            sa_summarize_claude.run_batch(10)
        # Grok 갱신은 저장 원문, 새 기사는 Jina 원문만 받아 두고 게시는 Grok 대기로 보류
        self.assertEqual(calls, [(cut, True), (fresh, "fetch")])
        self.assertEqual(self._status(fresh)["pub_status"], "pending")
        with db.get_conn() as conn:                                     # 갱신돼도 읽음 상태는 그대로(2026-12-02)
            self.assertEqual(conn.execute("SELECT is_read FROM articles WHERE id=?", (cut,)).fetchone()[0], 1)
        self.assertEqual([i["news_id"] for i in self.uploads[0][1]["items"]], ["222"])   # 새 기사도 Grok에 요청

    PAD = "Apple said it will keep raising prices next year. " * 6 + "\n\n"   # 요약 기준(200자)을 넘기는 앞 문단

    def _run_hybrid(self, fetched: str | None = None):
        """병행 배치를 돌려 호출 기록을 돌려준다. fetched를 주면 원문만 받기(fetch_source)가 그 글을 Jina 원문으로 저장한다."""
        calls = []

        def fetch(row):
            calls.append((row["id"], "fetch"))
            if fetched:
                db.save_source(row["id"], text=fetched, method="jina_reader", locked=False)
            return bool(fetched)

        with (
            patch.object(settings, "SOURCE_MODE", "hybrid"),
            patch.object(settings, "ARTICLE_GAP_SECONDS", 0),
            patch.object(self.gb, "folders", return_value=self.fold),
            patch.object(self.gb, "cleanup_requests", return_value=0),
            patch.object(sa_summarize_claude, "process_article",
                         side_effect=lambda row, reuse_source=False: calls.append((row["id"], reuse_source)) or True),
            patch.object(sa_summarize_claude, "fetch_source", side_effect=fetch),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            sa_summarize_claude.run_batch(10)
        return calls

    def _requested(self, aid: int, when: datetime, status: str = "requested") -> None:
        with db.get_conn() as conn:
            conn.execute("UPDATE articles SET grok_requested_at=?, grok_status=? WHERE id=?",
                         (when.isoformat(timespec="seconds"), status, aid))

    def test_hold_minutes_follow_grok_schedule(self):
        # 2026-12-10 사용자 지시: 밤(요청 20~07시대) 60분, 낮(08~19시대) 160분
        at = lambda h: datetime(2026, 12, 10, h, 10, tzinfo=self.gb.KST)
        self.assertEqual((settings.GROK_HOLD_NIGHT_MINUTES, settings.GROK_HOLD_DAY_MINUTES), (60, 160))
        self.assertEqual([self.gb.hold_minutes(at(h)) for h in (20, 23, 0, 7)], [60] * 4)
        self.assertEqual([self.gb.hold_minutes(at(h)) for h in (8, 13, 19)], [160] * 3)

    def test_held_until_hold_time_then_jina(self):
        night, day, day_late, waiting = (self._pending(n) for n in ("111", "222", "333", "444"))
        unrequested = self._pending("555", url="NO_MAIN_ARTICLE (found 0 related links)")
        now = datetime(2026, 12, 10, 14, 0, tzinfo=self.gb.KST)
        self._requested(night, datetime(2026, 12, 10, 1, 0, tzinfo=self.gb.KST))
        self._requested(day, now - timedelta(minutes=159))
        self._requested(day_late, now - timedelta(minutes=160))
        self._requested(waiting, now - timedelta(minutes=20), status="waiting")       # Grok이 다시 시도 중
        self.assertEqual(self.gb.held_ids(now), {day, waiting})
        night_now = datetime(2026, 12, 10, 1, 59, tzinfo=self.gb.KST)
        self.assertIn(night, self.gb.held_ids(night_now))
        self.assertNotIn(night, self.gb.held_ids(night_now + timedelta(minutes=1)))
        self.assertNotIn(unrequested, self.gb.held_ids(now))                          # 요청을 못 올린 기사는 바로 Jina
        with patch.object(settings, "GROK_HOLD_DAY_MINUTES", 0):                      # 0이면 보류 없음
            self.assertEqual(self.gb.held_ids(now), set())

    def test_hybrid_batch_publishes_grok_result_without_jina(self):
        fresh = self._pending("111")
        self._requested(fresh, datetime.now(self.gb.KST) - timedelta(minutes=20))
        db.save_source(fresh, text=self.PAD + self.JINA_FULL, method="jina_reader", locked=False)   # 보류 중 받아 둔 Jina 전문
        self.results = {"sa_111.json": ("t1", {"status": "full", "attempt": 1, "title": "T", "body": "B" * 300})}
        self.assertEqual(self._run_hybrid(), [(fresh, True)])            # Grok 전문이 오면 Grok 원문으로 요약
        self.assertEqual(self._status(fresh)["source_method"], "grok")

    def test_held_article_fetches_jina_once_and_waits(self):
        fresh = self._pending("111")
        self.assertEqual(self._run_hybrid(fetched=self.PAD + self.JINA_CUT), [(fresh, "fetch")])   # 요청 + 원문만 받기
        self.assertEqual(self._status(fresh)["source_method"], "jina_reader")
        self.assertEqual(self._run_hybrid(fetched=self.PAD + self.JINA_CUT), [])        # 보류 중엔 다시 받지 않는다
        self.assertEqual(self._status(fresh)["pub_status"], "pending")
        # 보류 시간이 지나면 받아 둔 Jina 원문으로 요약·게시한다(SA에 다시 접속하지 않는다)
        self._requested(fresh, datetime.now(self.gb.KST) - timedelta(minutes=settings.GROK_HOLD_DAY_MINUTES + 1))
        self.assertEqual(self._run_hybrid(), [(fresh, True)])
        self.assertEqual(self._status(fresh)["source_method"], "jina_reader")

    def test_grok_partial_replaces_held_jina_only_when_cut(self):
        full, cut = self._pending("111"), self._pending("222")
        now = datetime.now(self.gb.KST)
        for aid, text in ((full, self.JINA_FULL), (cut, self.JINA_CUT)):
            db.save_source(aid, text=self.PAD + text, method="jina_reader", locked=False)
            self._requested(aid, now - timedelta(minutes=20))
        part = {"status": "partial", "attempt": 3, "final": True, "body": "P" * 300}
        self.results = {"sa_111.json": ("t1", part), "sa_222.json": ("t1", part)}
        calls = self._run_hybrid()
        self.assertEqual(sorted(calls), [(full, True), (cut, True)])     # 둘 다 이번 실행에 게시(Grok이 최종 결과를 줬다)
        self.assertEqual(self._status(full)["source_method"], "jina_reader")   # Jina 전문은 Grok 일부로 바꾸지 않는다
        self.assertEqual(self._status(cut)["source_method"], "grok_partial")

    def test_stored_tickers_feed_deferred_summary(self):
        aid = self._pending("111")
        db.save_source(aid, text="A" * 800, method="jina_reader", locked=False)
        db.save_source_tickers(aid, [{"symbol": "AAPL", "name": "Apple"}])
        self.assertEqual(sa_summarize_claude.parse_article(aid, reuse_source=True)[2],
                         [{"symbol": "AAPL", "name": "Apple"}])
        self.assertTrue(sa_summarize_claude.has_site_source(aid))
        db.save_source(aid, text="A" * 800, method="grok", locked=False)
        self.assertFalse(sa_summarize_claude.has_site_source(aid))

    def test_hybrid_batch_falls_back_to_jina(self):
        failed = self._pending("111")                                    # Grok이 최종 실패를 알렸다 → 바로 Jina
        expired = self._pending("222")                                   # 보류 시간이 지났다 → Jina
        held = self._pending("333")
        now = datetime.now(self.gb.KST)
        self._requested(failed, now - timedelta(minutes=20))
        self._requested(expired, now - timedelta(minutes=settings.GROK_HOLD_DAY_MINUTES + 1))
        self._requested(held, now - timedelta(minutes=1))
        self.results = {"sa_111.json": ("t1", {"status": "failed", "attempt": 3, "final": True})}
        # 받아 둔 원문이 없으면(수집 실패 등) 풀릴 때 Jina로 받아 요약하고, 보류 중인 기사는 원문만 받는다
        self.assertEqual(sorted(self._run_hybrid(), key=str), sorted([(failed, False), (expired, False), (held, "fetch")], key=str))
        self.assertEqual(self._status(held)["pub_status"], "pending")
        # 보류가 풀려 Jina로 게시한 뒤에도 대기 시간(24시간) 안의 Grok 결과는 계속 기다린다
        self.assertEqual(self._parse_method(expired)["grok_status"], "requested")
