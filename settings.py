"""Runtime configuration shared by the dashboard and worker scripts.

Environment variables are intentionally resolved once at process startup.  This
keeps the existing cron/launchd entrypoints stable while making local tests and
machine migrations independent from hard-coded paths.
"""

from __future__ import annotations

import os
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent


def _env_int(name: str, default: int, *, minimum: int = 1) -> int:
    raw = os.environ.get(name)
    if raw is None:
        return default
    try:
        return max(minimum, int(raw))
    except ValueError:
        return default


def _env_float(name: str, default: float, *, minimum: float = 0.1) -> float:
    raw = os.environ.get(name)
    if raw is None:
        return default
    try:
        return max(minimum, float(raw))
    except ValueError:
        return default


DB_PATH = Path(os.environ.get("SA_DB_PATH", str(BASE_DIR / "sa_news.db"))).expanduser()
DB_BUSY_TIMEOUT_MS = _env_int("SA_DB_BUSY_TIMEOUT_MS", 5_000)

PORTFOLIO_API_BASE = os.environ.get(
    "PORTFOLIO_API_BASE", "http://127.0.0.1:8765"
).rstrip("/")
PORTFOLIO_API_TIMEOUT_SECONDS = _env_float("PORTFOLIO_API_TIMEOUT_SECONDS", 6.0)

# 요약 모델·추론 수준은 대시보드 설정 팝업(summary_config.py, app_settings)이 정한다.

PUBLISH_BATCH_SIZE = _env_int("SA_PUBLISH_BATCH_SIZE", 10)
PUBLISH_PARSE_TIMEOUT_SECONDS = _env_int("SA_PARSE_TIMEOUT_SECONDS", 200)
# 기사와 기사 사이 Playwright 요청 간격. SA 차단 완화. 0이면 대기 없음.
# 20초로는 16건 연속 배치 후반에 SA가 차단을 걸었다(직전에 4021자를 받던
# 기사가 같은 쿠키로 2자·locked 반환). 25초로 올린다.
ARTICLE_GAP_SECONDS = _env_int("SA_ARTICLE_GAP_SECONDS", 25, minimum=0)
# 원문 출처: 'hybrid'(기본, 2026-11-26 사용자 지시) = Grok Bot에 요청하고 직접 수집(Jina) 원문도 받아 둔 뒤, 보류
# 시간(GROK_HOLD_*)만큼 기다려도 Grok 결과가 없으면 Jina 원문으로 게시한다. 게시 뒤에도 대기 시간 안에 Grok 결과가 오면 Jina가 못 준 기사만
# 갱신한다(grok_bridge.collect_updates). 'grok' = SA 사이트에 접속하지 않고
# Grok Bot이 드라이브에 올린 원문으로만 요약(2026-10-11~11-25). 'site' = 직접 수집만.
SOURCE_MODE = os.environ.get("SA_SOURCE_MODE", "hybrid").strip().lower()
# Grok에 요청한 뒤 이 시간이 지나도 결과가 없으면 실패 처리
GROK_TIMEOUT_HOURS = _env_int("SA_GROK_TIMEOUT_HOURS", 48, minimum=1)
# 병행 모드(hybrid)에서 Grok 결과를 기다리는 최대 시간(2026-12-04 사용자 지시 24시간 — 그 전 11-26 12시간. Grok Bot이
# 밀리면 결과가 13~19시간 늦게 와 12시간으로는 전부 버려졌다). 그 안에 final 결과(full이거나 final=true)가 오면
# 바로 종결하고, 지나면 Jina 판을 그대로 둔다.
GROK_HYBRID_WAIT_HOURS = _env_int("SA_GROK_HYBRID_WAIT_HOURS", 24, minimum=1)
# 병행 모드 게시 보류(2026-12-10 사용자 지시): 새 기사는 Grok에 요청하고 Jina 원문도 바로 받아 두되, 이 시간 동안
# 요약·게시를 미룬다. 그 안에 Grok 전문이 오면 그 원문으로 요약·게시하고, Grok이 최종 실패를 알리거나 시간이 지나면
# 받아 둔 Jina 원문으로 처리한다.
# 값은 12-06~10 Grok 응답 284건의 분포로 사용자가 정했다 — 밤(요청 시각 KST 20~07시대, Grok 30분 간격) 최대 60분,
# 낮(08~19시대, Grok 2시간 간격) 최대 160분. 0이면 보류 없이 바로 Jina로 게시한다.
GROK_HOLD_NIGHT_MINUTES = _env_int("SA_GROK_HOLD_NIGHT_MINUTES", 60, minimum=0)
GROK_HOLD_DAY_MINUTES = _env_int("SA_GROK_HOLD_DAY_MINUTES", 160, minimum=0)
# Grok full 원문(끝까지 확인)의 최소 길이 — 짧은 SA 기사(배당 선언·실적 속보)는 받되 제목만 온 결과는 거른다
GROK_FULL_MIN_CHARS = _env_int("SA_GROK_FULL_MIN_CHARS", 100)
SOURCE_MIN_CHARS = _env_int("SA_SOURCE_MIN_CHARS", 700)
# 로그인 세션 사용 여부. 2026-10-11 사용자 결정으로 기본 끔: 로그인 쿠키를 붙인 자동 수집이
# 거듭 봇으로 판정돼(PerimeterX) 유료 계정 정지 위험이 있다. 비로그인 미리보기(~500자)로 요약한다.
# 다시 켜려면 SA_USE_LOGIN=1.
USE_LOGIN_SESSION = os.environ.get("SA_USE_LOGIN", "0").strip().lower() not in {
    "0",
    "false",
    "no",
    "off",
}

# 로그인 세션이 서버에서 무효화되면(쿠키 만료일과 무관) 익명 경로로 자동 폴백한다.
#   LOGIN_FAIL_THRESHOLD : 인증이 연속 몇 회 프리뷰만 반환하면 무효로 볼지
#   LOGIN_REPROBE_MINUTES: 폴백 중 재로그인 여부를 다시 확인하는 주기
#   DEGRADED_MIN_CHARS   : 폴백 중 본문 길이 기준(익명은 프리뷰라 700자를 못 넘는다)
LOGIN_STATE_PATH = Path(
    os.environ.get("SA_LOGIN_STATE_PATH", str(BASE_DIR / ".sa_login_state.json"))
).expanduser()
LOGIN_FAIL_THRESHOLD = _env_int("SA_LOGIN_FAIL_THRESHOLD", 3)
LOGIN_REPROBE_MINUTES = _env_int("SA_LOGIN_REPROBE_MINUTES", 180)
DEGRADED_MIN_CHARS = _env_int("SA_DEGRADED_MIN_CHARS", 200)

ALLOW_ANON_FETCH = os.environ.get("SA_ALLOW_ANON_FETCH", "0").strip().lower() not in {
    "0",
    "false",
    "no",
    "off",
    "",
}
SUMMARY_TIMEOUT_SECONDS = _env_int("SA_SUMMARY_TIMEOUT_SECONDS", 120)
SUMMARY_CONTENT_LIMIT = _env_int("SA_SUMMARY_CONTENT_LIMIT", 10_000)
MAX_RETRY = _env_int("SA_MAX_RETRY", 5)
RETRY_BASE_MINUTES = _env_int("SA_RETRY_BASE_MINUTES", 20)
