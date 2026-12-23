#!/usr/bin/env python3
"""SA news — 요약 LLM 호출기(Claude·GPT(Codex)·Grok·Gemini). 2026-11-17 scripts/sa_claude_cli.py에서 이름·자리를 옮김.

sa_summarize_claude.py 가 사용:
  - resolve_claude_bin(): 버전 pin 없이 최신 Claude CLI 바이너리 동적 탐지
  - call_claude(prompt, timeout, title=): stream-json 호출 후 최종 텍스트 반환
  - call_grok(prompt, timeout, title=): grok json 봉투 호출 후 텍스트 반환
  - extract_json(text): 응답에서 JSON 객체 추출

두 call_* 은 호출 1건당 llm_log(~/projects/hermes-llm-log) 이력 1행을 남긴다
(성공·실패·타임아웃 모두). 이력 기록은 어떤 경우에도 요약 본업을 실패시키지 않는다.

환경변수:
  CLAUDE_BIN / CLAUDE_CODE_BIN — 바이너리 경로 override
  CLAUDE_MODEL — 모델명 (기본 'opus' 이동 별칭, 실제 모델 ID는 응답에서 기록)
  HERMES_LLM_LOG_DB / HERMES_LLM_LOG_DISABLED — 이력 DB 경로 / 기록 끄기(llm_log 참고)
"""

# Shared metadata; service execution policy remains local.
# 카탈로그는 부가 정보라 못 불러와도 요약은 계속한다(아래 _grok_default_model이 None을 처리).
import sys as _catalog_sys
from pathlib import Path as _CatalogPath
_CATALOG_DIR = str(_CatalogPath.home() / "projects/hermes-llm-log")
if _CATALOG_DIR not in _catalog_sys.path:
    _catalog_sys.path.append(_CATALOG_DIR)
try:
    import llm_catalog
except Exception as _catalog_exc:  # noqa: BLE001 — SyntaxError 포함 어떤 실패든 본업은 계속
    llm_catalog = None
    _catalog_sys.stderr.write(f"[llm_catalog] 불러오기 실패 → 카탈로그 없이 진행: {type(_catalog_exc).__name__}: {_catalog_exc}\n")

import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent   # 2026-11-17 scripts/sa_claude_cli.py에서 저장소 루트로 옮김
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
import settings

# LLM 호출 이력(hermes-llm-log, ~/.hermes/data/llm_calls.db) — 모듈이 없어도 요약 본업은 돈다.
try:
    _LLM_LOG_DIR = os.path.expanduser("~/projects/hermes-llm-log")
    if _LLM_LOG_DIR not in sys.path:
        sys.path.append(_LLM_LOG_DIR)
    import llm_log
except Exception:
    llm_log = None

# CLI 최소 구성(2026-09-30 사용자 지시): 요약은 텍스트 전용이라 CLI 자체 시스템 프롬프트·도구
# 정의를 걷어낸다(hermes-llm-log/cli_minimal.py). 없거나 실패하면 빈 인자 = 예전 구성.
try:
    import cli_minimal as _cli_minimal
except Exception:
    _cli_minimal = None

# Gemini API 호출기(hermes-llm-log/gemini_api.py, 2026-11-16 사용자 지시 — SA 요약 슬롯에 Gemini 추가).
# 구독 CLI가 아니라 API 키(~/.hermes/gemini.env)로 부른다. 모듈이 없으면 Gemini 슬롯만 실패하고 다음 슬롯으로 넘어간다.
try:
    import gemini_api as _gemini_api
except Exception:
    _gemini_api = None


def _minimal_args(kind):
    try:
        if _cli_minimal is None:
            return []
        return _cli_minimal.claude_args() if kind == "claude" else _cli_minimal.codex_args()
    except Exception:
        return []


def _codex_env():
    """codex exec 자식 환경(cli_minimal.codex_env: CODEX_HOME 고정 + HOME만 빈 폴더). codex가 HOME
    아래 ~/.agents 스킬 목록을 요청마다 넣는 것을 막는다(2026-11-04, 호출당 입력 약 15k 절감).
    None이면 부모 환경 그대로."""
    try:
        if _cli_minimal is not None and hasattr(_cli_minimal, "codex_env"):
            return _cli_minimal.codex_env()
    except Exception:
        pass
    return None


SERVICE_CODE = "sa"


@contextlib.contextmanager
def _llm_track(provider, model=None, **fields):
    """llm_log 호출 이력 컨텍스트 — 진입·종료 어느 쪽도 본업(요약)을 실패시키지 않는다.

    llm_log.track() 대신 Call 생성과 finish()를 각각 try로 감싼다. 모듈이 없거나
    생성이 실패하면 call=None을 넘기고, 종료 시 기록 실패는 조용히 무시한다.
    본업 예외는 그대로 다시 던져진다(call_* 내부에서 잡아 명시적으로 fail 처리).
    """
    call = None
    if llm_log is not None:
        try:
            call = llm_log.Call(SERVICE_CODE, provider, model, **fields)
        except Exception:
            call = None
    try:
        yield call
    finally:
        if call is not None:
            try:
                call.finish()
            except Exception:
                pass


def _log_fail(call, error, status: str = "error") -> None:
    """이력 행을 실패로 표시 — 기록 실패는 무시(반환값 경로와 분리)."""
    if call is None:
        return
    try:
        call.fail(str(error)[:500], status=status)
    except Exception:
        pass


def _log_usage(call, usage: dict, fallback_model=None) -> None:
    """토큰·실제 모델을 이력 행에 반영 — 기록 실패는 무시(반환값 경로와 분리)."""
    if call is None:
        return
    try:
        call.usage(usage or None)
        if fallback_model and not (usage or {}).get("model"):
            call.model = fallback_model
    except Exception:
        pass


def _usage_from_envelope(data) -> dict:
    """Claude result 이벤트·grok json 봉투에서 토큰·실제 모델 ID를 뽑는다.

    두 봉투 모두 usage{input_tokens, output_tokens, cache_read_input_tokens,
    cache_creation_input_tokens} + modelUsage{"<실제 모델>": ...} 형태라 파서를 공유한다.
    """
    if llm_log is None or not isinstance(data, dict):
        return {}
    try:
        return llm_log.usage_from_claude_json(data)
    except Exception:
        return {}


def _version_key(path: Path) -> tuple[int, ...]:
    for part in path.parts:
        if re.fullmatch(r"\d+(?:\.\d+)+", part):
            return tuple(int(x) for x in part.split("."))
    return ()


def resolve_claude_bin() -> str:
    """Resolve Claude CLI path without pinning a versioned app bundle."""
    env_bin = os.environ.get("CLAUDE_BIN") or os.environ.get("CLAUDE_CODE_BIN")
    if env_bin:
        return str(Path(env_bin).expanduser())
    # 2026-10-07 사용자 지시: 독립 설치판(~/.local/bin/claude, 자동 업데이트 켬)으로 통일. 앱 번들은 앱 업데이트 때 경로가
    # 바뀌고(10/02 사고) 서비스마다 버전이 갈려서 최후 폴백으로만 남긴다.
    native = Path.home() / ".local/bin/claude"
    if native.is_file():
        return str(native)

    app_support = Path.home() / "Library/Application Support/Claude"
    candidates = [
        *app_support.glob("claude-code/*/claude.app/Contents/MacOS/claude"),
        *app_support.glob("claude-code/*/*/claude.app/Contents/MacOS/claude"),  # 2026-10-02 앱 업데이트: <ver>/<hash>/claude.app
        *app_support.glob("claude-code-vm/*/claude"),
    ]
    candidates = [p for p in candidates if p.is_file()]
    if candidates:
        return str(max(candidates, key=lambda p: (_version_key(p), "claude.app" in str(p))))

    return "claude"


CLAUDE_BIN = resolve_claude_bin()
CLAUDE_MODEL = os.environ.get("CLAUDE_MODEL", "opus")


def resolve_grok_bin() -> str:
    """grok CLI 경로 — cron bare PATH 대비 절대경로 fallback."""
    env_bin = os.environ.get("GROK_BIN")
    if env_bin:
        return str(Path(env_bin).expanduser())
    return shutil.which("grok") or str(Path.home() / ".grok" / "bin" / "grok")


GROK_BIN = resolve_grok_bin()
GROK_MODEL = os.environ.get("GROK_MODEL", "")  # 빈값 = grok 기본 모델


def _parse_claude_stream_ex(output: str) -> tuple[str | None, str | None, dict]:
    """stream-json 출력 → (최종 텍스트, 실제 모델 ID, usage dict).

    usage는 result 이벤트의 usage/modelUsage에서 뽑는다(llm_log 이력용). 없으면 {}.
    """
    result_text = None
    model_id = None
    usage: dict = {}
    for line in (output or "").splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(event, dict):
            continue
        if not model_id:
            message = event.get("message") if isinstance(event.get("message"), dict) else {}
            model_id = event.get("model") or message.get("model")
        if event.get("type") == "result":
            usage = _usage_from_envelope(event) or usage
            if event.get("subtype") == "success":
                result_text = event.get("result", "")
        elif event.get("type") == "assistant" and result_text is None:
            message = event.get("message") if isinstance(event.get("message"), dict) else {}
            for block in message.get("content", []):
                if isinstance(block, dict) and block.get("type") == "text":
                    result_text = block.get("text", "")
    text = (result_text or "").strip() or None
    return text, (model_id or CLAUDE_MODEL if text else None), usage


def _parse_claude_stream(output: str) -> tuple[str | None, str | None]:
    """Extract the final text and concrete model ID from stream-json output."""
    text, model_id, _usage = _parse_claude_stream_ex(output)
    return text, model_id


def _guarded(call, label: str, timeout: int, run, fail=(None, None)):
    """CLI 호출 한 번(run)을 감싼다 — 시간 초과·예외는 stderr와 이력에 남기고 fail을 돌려준다.

    Claude·GPT(Codex)·Grok 호출기가 같은 문구로 같은 처리를 하던 부분(2026-11-17 공통화). run 안에서 난
    예외(응답 해석 포함)도 '호출 실패'로 남는다 — 예전과 같다."""
    try:
        return run()
    except subprocess.TimeoutExpired:
        # subprocess.run()은 timeout 시 자식 프로세스를 종료한 뒤 예외를 발생시킨다.
        print(f"     {label} CLI 타임아웃", file=sys.stderr)
        _log_fail(call, f"timeout after {timeout}s", status="timeout")
        return fail
    except Exception as e:
        print(f"     {label} CLI 호출 실패: {e}", file=sys.stderr)
        _log_fail(call, f"{type(e).__name__}: {e}")
        return fail


def _rc_failed(call, label: str, proc) -> bool:
    """종료 코드가 0이 아니면 stderr·이력에 남기고 True."""
    if proc.returncode == 0:
        return False
    err = (proc.stderr or "")[:300]
    print(f"     {label} CLI 오류 (rc={proc.returncode}): {err}", file=sys.stderr)
    _log_fail(call, f"rc={proc.returncode}: {err[:200]}")
    return True


def call_claude(
    prompt: str,
    timeout: int = settings.SUMMARY_TIMEOUT_SECONDS,
    *,
    title: str | None = None,
    model: str | None = None,
    reasoning: str | None = None,
    purpose: str = "summary",
) -> tuple[str | None, str | None]:
    """Claude CLI 호출 → (응답 텍스트, 실제 모델ID) 반환. 실패 시 (None, None).

    model·reasoning은 대시보드 설정(summary_config)이 정한 값 — 없으면 CLAUDE_MODEL 환경값.

    모델ID는 stream-json 이벤트의 model 필드(예: 'claude-opus-4-8')를 캡처 —
    'opus' 별칭이 아니라 실제 처리 모델 버전을 기록하기 위함.
    title은 llm_log 이력의 제목(기사 원제)으로만 쓰인다. 성공·실패·타임아웃 모두 1행 기록.
    """
    chosen = model or CLAUDE_MODEL
    effort = (reasoning or "default").lower()
    with _llm_track(
        "claude", chosen, purpose=purpose, title=title, backend="cli",
        reasoning=None if effort == "default" else effort, meta={"alias": chosen},
    ) as call:
        def run():
            cmd = [CLAUDE_BIN, "--output-format", "stream-json", "--verbose", "--model", chosen]
            if effort != "default":
                cmd += ["--effort", effort]
            cmd += _minimal_args("claude")
            proc = subprocess.run(
                cmd + ["-p", prompt],
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=timeout,
                cwd=tempfile.gettempdir(),
            )
            if _rc_failed(call, "Claude", proc):
                return None, None
            text, model_id, usage = _parse_claude_stream_ex(proc.stdout)
            _log_usage(call, usage, model_id or chosen)
            if not text:
                _log_fail(call, "empty output")
            return text, model_id
        return _guarded(call, "Claude", timeout, run)


def resolve_codex_bin() -> str:
    env_bin = os.environ.get("CODEX_BIN")
    if env_bin and Path(env_bin).expanduser().is_file():
        return str(Path(env_bin).expanduser())
    # npm판 고정(2026-09-30): ChatGPT.app 번들은 앱 업데이트 때 경로·알파 빌드가 바뀌고(9/27 Resources/codex →
    # codex-cli/bin/codex) 새 모델을 늦게 받는다(0.158-alpha는 gpt-6.1-sol 거부). 번들 경로는 찾지 않는다.
    for candidate in (Path.home() / ".hermes/node/bin/codex", Path.home() / ".local/bin/codex"):
        if candidate.is_file():
            return str(candidate)
    return shutil.which("codex") or "codex"


CODEX_BIN = resolve_codex_bin()


def _codex_message_from_events(stdout: str) -> str:
    """`codex exec --json` 이벤트에서 마지막 agent_message 본문(-o 파일이 비었을 때 폴백)."""
    text = ""
    for line in (stdout or "").splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            item = (json.loads(line) or {}).get("item")
        except (json.JSONDecodeError, AttributeError):
            continue
        if isinstance(item, dict) and item.get("type") == "agent_message":
            text = str(item.get("text") or "")
    return text


def call_codex(
    prompt: str,
    timeout: int = settings.SUMMARY_TIMEOUT_SECONDS,
    *,
    title: str | None = None,
    model: str = "gpt-6-sol",
    reasoning: str | None = None,
    purpose: str = "summary",
) -> tuple[str | None, str | None]:
    """Codex CLI(GPT) 헤드리스 호출 → (텍스트, 모델ID). 실패 시 (None, None). 읽기 전용 샌드박스."""
    effort = (reasoning or "default").lower()
    with _llm_track("codex", model, purpose=purpose, title=title, backend="cli",
                    reasoning=None if effort == "default" else effort) as call:
        fd, out_path = tempfile.mkstemp(prefix="sa_codex_", suffix=".txt")
        os.close(fd)

        def run():
            cmd = [CODEX_BIN, "exec", "--ephemeral", "--skip-git-repo-check", "--color", "never",
                   "-s", "read-only", "-m", model]
            if effort != "default":          # "default"는 codex가 받는 값이 아니다 — 플래그를 뺀다
                cmd += ["-c", f'model_reasoning_effort="{effort}"']
            cmd += _minimal_args("codex")
            cmd += ["--json", "-o", out_path, "-"]
            proc = subprocess.run(cmd, input=prompt, capture_output=True, text=True,
                                  encoding="utf-8", timeout=timeout, cwd=tempfile.gettempdir(),
                                  env=_codex_env())
            try:
                text = Path(out_path).read_text(encoding="utf-8", errors="replace").strip()
            except OSError:
                text = ""
            text = text or _codex_message_from_events(proc.stdout).strip()
            try:
                if llm_log is not None and call is not None:
                    call.usage(llm_log.usage_from_codex_events(proc.stdout or "") or None)
            except Exception:
                pass
            if proc.returncode != 0 or not text:
                try:                              # 사유는 stderr가 아니라 stdout 이벤트에 온다
                    err = llm_log.codex_failure(proc.stdout, proc.stderr)
                except Exception:
                    err = (proc.stderr or "").strip()[:300]
                print(f"     Codex CLI 오류 (rc={proc.returncode}): {err}", file=sys.stderr)
                _log_fail(call, f"rc={proc.returncode}: {err[:200]}" if proc.returncode else "empty output")
                return None, None
            return text, model
        try:
            return _guarded(call, "Codex", timeout, run)
        finally:
            try:
                os.remove(out_path)
            except OSError:
                pass


def extract_json(text: str) -> dict | None:
    """Claude 응답에서 JSON 객체 추출."""
    text = text.strip()
    # 마크다운 코드블럭 제거
    m = re.search(r"```(?:json)?\s*\n?(.*?)\n?```", text, re.DOTALL)
    if m:
        text = m.group(1).strip()
    # 직접 파싱 시도
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    # { ... } 블럭 추출
    m2 = re.search(r"\{[\s\S]*\}", text)
    if m2:
        try:
            parsed = json.loads(m2.group())
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass
    return None


_GROK_DEFAULT_MODEL = None
# 탐지 결과를 파일로 보존 — cron이 배치마다 새 프로세스를 띄워 메모리 캐시가
# 매번 비고, 탐지가 간헐 실패하면 버전 없는 'grok'이 DB에 기록되기 때문.
# (ticker_names.py와 동일한 원자적 쓰기 + TTL 패턴)
GROK_MODEL_CACHE = REPO_ROOT / "grok_model.json"
GROK_MODEL_CACHE_MAX_AGE_DAYS = 1
GROK_MODEL_UNKNOWN = "grok"


def _read_grok_model_cache() -> tuple[str | None, bool]:
    """(캐시된 모델명, 신선한지) — 파일이 없거나 깨졌으면 (None, False)."""
    try:
        data = json.loads(GROK_MODEL_CACHE.read_text(encoding="utf-8"))
        model = str(data.get("model") or "").strip()
        if not model:
            return None, False
        age_days = (time.time() - float(data.get("fetched_at") or 0)) / 86400
        return model, age_days < GROK_MODEL_CACHE_MAX_AGE_DAYS
    except Exception:
        return None, False


def _write_grok_model_cache(model: str) -> None:
    tmp = GROK_MODEL_CACHE.with_name(f".{GROK_MODEL_CACHE.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(
            json.dumps({"model": model, "fetched_at": time.time()}), encoding="utf-8"
        )
        tmp.replace(GROK_MODEL_CACHE)   # 원자적 교체
    except Exception:
        try:
            tmp.unlink()
        except Exception:
            pass


def _probe_grok_model() -> str | None:
    """`grok models`의 'Default model: X' 파싱. 간헐 실패 대비 1회 재시도."""
    for _ in range(2):
        try:
            proc = subprocess.run(
                [GROK_BIN, "models"],
                capture_output=True, text=True, encoding="utf-8",
                timeout=30, cwd=tempfile.gettempdir(),
            )
            m = re.search(r"Default model:\s*(\S+)", proc.stdout or "")
            if m:
                return m.group(1)
        except Exception:
            pass
    return None


def _grok_default_model() -> str:
    """grok 기본 모델명. 탐지 실패 시 stale 캐시라도 사용해 버전 소실을 막는다.

    우선순위: 프로세스 메모리 → 신선한 파일 캐시 → 재탐지 → stale 파일 캐시 → 'grok'.
    """
    global _GROK_DEFAULT_MODEL
    if _GROK_DEFAULT_MODEL is not None:
        return _GROK_DEFAULT_MODEL

    registered = None
    if llm_catalog is not None:
        try:
            registered = llm_catalog.resolve("grok", "grok")
        except Exception:  # noqa: BLE001 — 카탈로그 오류는 아래 캐시·탐지로 넘어간다
            registered = None
    if registered and registered.get("resolved_model"):
        return registered["resolved_model"]

    cached, fresh = _read_grok_model_cache()
    if cached and fresh:
        _GROK_DEFAULT_MODEL = cached
        return cached

    probed = _probe_grok_model()
    if probed:
        _write_grok_model_cache(probed)
        _GROK_DEFAULT_MODEL = probed
        return probed

    # 탐지 실패 — 오래된 캐시라도 버전 없는 'grok'보다 정확하다.
    model = cached or GROK_MODEL_UNKNOWN
    if not cached:
        print("     grok 기본 모델 탐지 실패 — 버전 미상으로 기록", file=sys.stderr)
    _GROK_DEFAULT_MODEL = model
    return model


def _parse_grok_json(output: str) -> tuple[str | None, dict]:
    """`grok -p … --output-format json` stdout → (응답 텍스트, usage dict).

    봉투: {"text": "<응답>", "stopReason": …, "usage": {input_tokens, output_tokens,
    cache_read_input_tokens, cache_creation_input_tokens, …},
    "modelUsage": {"<실제 모델, 예 grok-4.6-build>": {...}}}.
    봉투가 아니면(구버전 CLI·plain 출력) stdout을 예전처럼 그대로 텍스트로 본다 —
    요약 JSON 텍스트 자체가 '{'로 시작하므로 text+usage/stopReason 키가 있을 때만 봉투로 판정.
    """
    raw = (output or "").strip()
    try:
        data = json.loads(raw) if raw.startswith("{") else None
        is_envelope = (
            isinstance(data, dict) and "text" in data
            and any(k in data for k in ("usage", "modelUsage", "stopReason"))
        )
        if not is_envelope:
            return raw or None, {}
        text = str(data.get("text") or "").strip() or None
        return text, _usage_from_envelope(data)
    except Exception:
        # 어떤 이유로든 봉투 해석에 실패하면 원문 stdout(strip)을 그대로 — 본업 우선.
        return raw or None, {}


def call_grok(
    prompt: str,
    timeout: int = settings.SUMMARY_TIMEOUT_SECONDS,
    *,
    title: str | None = None,
    model: str | None = None,
    reasoning: str | None = None,
    purpose: str = "summary",
) -> tuple[str | None, str | None]:
    """grok CLI 헤드리스 호출 → (텍스트, 모델ID). 실패 시 (None, None).

    model·reasoning은 대시보드 설정(summary_config)이 정한 값 — 주면 `-m`·
    `--reasoning-effort`로 넘기고, 없으면 GROK_MODEL 환경값·CLI 기본을 쓴다.

    `grok -p <PROMPT> --output-format json` 봉투에서 text만 꺼내 돌려준다(plain 출력을
    strip한 것과 동일). 응답 형식은 Claude와 동일(요약 JSON 텍스트) → 호출측에서 extract_json 재사용.
    반환 모델ID는 GROK_MODEL(지정 시) 또는 grok 기본 모델(예: 'grok-4.6'); llm_log 이력에는
    봉투 modelUsage의 실제 모델(예: 'grok-4.6-build')과 토큰이 남는다.
    title은 llm_log 이력의 제목(기사 원제)으로만 쓰인다. 성공·실패·타임아웃 모두 1행 기록.
    """
    chosen = model or GROK_MODEL
    model = chosen or _grok_default_model()
    effort = (reasoning or "default").lower()
    with _llm_track("grok", model, purpose=purpose, title=title, backend="cli",
                    reasoning=None if effort == "default" else effort) as call:
        def run():
            cmd = [GROK_BIN, "-p", prompt, "--output-format", "json"]
            if chosen:
                cmd += ["-m", chosen]
            if effort != "default":
                cmd += ["--reasoning-effort", effort]
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=timeout,
                cwd=tempfile.gettempdir(),  # 프로젝트 파일 스캔 방지 (순수 텍스트 생성)
            )
            if _rc_failed(call, "Grok", proc):
                return None, None
            text, usage = _parse_grok_json(proc.stdout)
            _log_usage(call, usage)   # modelUsage 키(실제 모델)로 model 정정 + 토큰
            if not text:
                _log_fail(call, "empty output")
            return text, (model if text else None)
        return _guarded(call, "Grok", timeout, run)


def call_gemini(
    prompt: str,
    timeout: int = settings.SUMMARY_TIMEOUT_SECONDS,
    *,
    title: str | None = None,
    model: str = "gemini-4-hydrogen",
    reasoning: str | None = None,
    purpose: str = "summary",
) -> tuple[str | None, str | None]:
    """Gemini API(키) 호출 → (텍스트, 모델ID). 실패 시 (None, None) — 429(무료 한도) 포함, 다음 슬롯이 받는다.

    reasoning이 default가 아니면 thinkingLevel로 넘긴다. 이력에는 생각 토큰을 포함한 출력 토큰이 남는다.
    """
    effort = (reasoning or "default").lower()
    with _llm_track("gemini", model, purpose=purpose, title=title, backend="http",
                    reasoning=None if effort == "default" else effort) as call:
        if _gemini_api is None:
            print("     Gemini 호출 모듈 없음(hermes-llm-log/gemini_api.py)", file=sys.stderr)
            _log_fail(call, "gemini_api module missing")
            return None, None
        try:
            text, usage = _gemini_api.generate(prompt, model, effort, timeout=timeout)
            _log_usage(call, usage)
            return text, model
        except Exception as e:
            print(f"     Gemini API 호출 실패: {e}", file=sys.stderr)
            _log_usage(call, getattr(e, "usage", None) or {})
            status = "timeout" if isinstance(e, TimeoutError) or "timed out" in str(e) else "error"
            _log_fail(call, f"{type(e).__name__}: {e}", status=status)
            return None, None
