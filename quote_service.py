"""Portfolio quote adapter used by the FastAPI layer.

The adapter owns ticker validation, transport failures and response
normalization so HTTP concerns stay out of the service logic and the behavior
can be tested without starting the dashboard.
"""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import quote
from urllib.request import Request, urlopen

import settings


QUOTE_REDIRECTS = {
    "GOOG": "GOOGL",  # dashboard uses Class C; portfolio serves Class A
}
_TICKER_RE = re.compile(r"^[A-Z0-9.^:-]{1,32}$")


class InvalidTickerError(ValueError):
    """Raised when a ticker cannot safely be passed to the portfolio API."""


def normalize_ticker(ticker: str) -> str:
    clean = (ticker or "").strip().upper()
    if not _TICKER_RE.fullmatch(clean):
        raise InvalidTickerError("invalid ticker")
    return QUOTE_REDIRECTS.get(clean, clean)


def _fallback_name(ticker: str) -> str:
    try:
        import ticker_names

        return ticker_names.name_for(ticker) or ""
    except Exception:
        return ""


def _as_float(value: Any) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _empty_quote(ticker: str) -> dict[str, Any]:
    return {
        "ticker": ticker,
        "name": _fallback_name(ticker),
        "found": False,
        "currency": "",
        "current_price": None,
        "previous_price": None,
        "change": None,
        "change_pct": None,
        "extended_change_pct": None,
        "extended_market_state": None,
        "market_label": "",
        "market_status": "",
        "is_regular": None,
    }


def _fetch_raw(ticker: str) -> dict[str, Any] | None:
    # us_extended=1 — 장외(프리/애프터) 시간대에 current_price를 장외가로 받는다.
    # 이 파라미터가 없으면 포트폴리오 기본값(0)이라 정규장 종가만 돌아온다.
    url = (
        f"{settings.PORTFOLIO_API_BASE}/api/chart"
        f"?ticker={quote(ticker, safe='.-:')}&us_extended=1&lite=1"
    )
    try:
        request = Request(url, headers={"User-Agent": "sa-dashboard/1.0"})
        with urlopen(request, timeout=settings.PORTFOLIO_API_TIMEOUT_SECONDS) as response:
            payload = json.loads(response.read().decode("utf-8"))
        return payload if isinstance(payload, dict) else None
    except Exception:
        return None


def _quote_stats(raw: dict) -> dict | None:
    """포트폴리오 /api/chart의 quote_stats(일·주·월 RSI·BB %B, 1주·1개월·3개월 등락률)를 그대로 옮긴다.

    티커칩 전광판 표시용(2026-11-07 사용자 지시, wm·sa·td 공통). 계산은 포트폴리오가 한다 —
    보유 종목 표와 같은 숫자가 나오게. 값이 없거나 숫자가 아니면 None.
    """
    src = raw.get("quote_stats") if isinstance(raw, dict) else None
    if not isinstance(src, dict):
        return None

    def num(v):
        try:
            f = float(v)
        except (TypeError, ValueError):
            return None
        return f if f == f else None   # NaN 제외

    out = {
        "rsi": {k: num((src.get("rsi") or {}).get(k)) for k in ("day", "week", "month")},
        "bollinger_pband": {k: num((src.get("bollinger_pband") or {}).get(k)) for k in ("day", "week", "month")},
        "performance": {k: num((src.get("performance") or {}).get(k)) for k in ("one_week", "one_month", "three_month", "ytd")},
    }
    if not any(v is not None for group in out.values() for v in group.values()):
        return None
    return out


def get_price_quote(ticker: str) -> dict[str, Any]:
    clean = normalize_ticker(ticker)
    raw = _fetch_raw(clean)
    current = raw.get("current_price") if raw else None
    if not raw or not raw.get("ticker") or current is None:
        return {**_empty_quote(clean), "registered": _registered(raw)}

    previous = raw.get("previous_price")
    change = raw.get("change")
    market = raw.get("market") if isinstance(raw.get("market"), dict) else {}

    change_number = _as_float(change)
    previous_number = _as_float(previous)

    # 전일대비는 '정규장 구간'만 표기한다(장외분 미포함).
    # 표시 가격은 장외가지만, 정규장 등락과 장외 등락을 각각 보여주고
    # 합산은 보는 쪽에 맡기는 편이 해석이 명확하다.
    #   예: PLTR 전일 123.06 → 정규장 125.65(전일대비 +2.10%) → 장외 143.66(장외 +14.33%)
    change_pct = _as_float(raw.get("change_pct"))
    if change_number is not None and previous_number not in (None, 0):
        change_pct = change_number / previous_number * 100.0

    # 장외 등락률(정규장 종가 대비)은 장외 시간대이고 값이 있으면 병기한다.
    # 이전에는 current == extended_price 일치를 요구했는데, 장외 변동이 클수록
    # 두 값이 벌어져 '정보가 가장 중요할 때 정확히 사라지는' 결함이 있었다.
    extended_change_pct = None
    ext_pct = _as_float(raw.get("extended_change_pct"))
    if ext_pct is not None and not market.get("is_regular", True):
        extended_change_pct = ext_pct

    change_pct_number = _as_float(change_pct)
    if (
        extended_change_pct is not None
        and change_pct_number is not None
        and abs(extended_change_pct - change_pct_number) < 0.005
    ):
        extended_change_pct = None

    # 기업명은 포트폴리오의 표시명칭(display_name)을 그대로 쓴다.
    # 예전에는 '이름이 티커와 같으면 미상'으로 보고 로컬 표로 덮었는데,
    # 표시명칭이 티커와 같은 종목(ASML 등)까지 'ASML Holding'으로 바뀌었다.
    # 미등록 티커는 API가 category 없이 name=ticker를 돌려주므로 그때만 폴백한다.
    name = raw.get("name") or ""
    registered = bool(raw.get("category"))
    if not name or (str(name).upper() == clean and not registered):
        name = _fallback_name(clean) or name or clean

    return {
        "ticker": raw.get("ticker") or clean,
        "name": name,
        "found": True,
        "currency": raw.get("currency") or "",
        "current_price": current,
        "previous_price": previous,
        "change": change,
        "change_pct": change_pct,
        "extended_change_pct": extended_change_pct,
        "extended_market_state": raw.get("extended_market_state") or None,
        "market_label": market.get("label") or "",
        "market_status": market.get("status") or "",
        "is_regular": bool(market.get("is_regular")) if market else None,
        "quote_stats": _quote_stats(raw),
        "registered": _registered(raw),
    }


def _registered(raw: dict | None) -> bool | None:
    """포트폴리오 관리종목 여부(/api/chart의 registered). 응답이 없거나 옛 응답이면 None — 추가 단추를 띄우지 않는다."""
    value = raw.get("registered") if isinstance(raw, dict) else None
    return value if isinstance(value, bool) else None


def add_to_portfolio(ticker: str) -> dict[str, Any]:
    """종목 전광판의 '포트폴리오에 추가'(2026-11-30 사용자 지시) — 포트폴리오 관리종목 등록 API를 서버끼리 부른다.
    브라우저가 8765로 바로 보내면 포트폴리오의 다른 출처 POST 차단에 막히므로 이 서비스가 대신 보낸다(wm·td·xw는 company_chips)."""
    clean = normalize_ticker(ticker)
    body = json.dumps({"tickers": [{"ticker": clean}]}).encode("utf-8")
    request = Request(f"{settings.PORTFOLIO_API_BASE}/api/watchlist", data=body, method="POST",
                      headers={"User-Agent": "sa-dashboard/1.0", "Content-Type": "application/json"})
    try:
        # 등록 때 종목명 조회(야후·KRX)가 붙어 시세 조회보다 오래 걸릴 수 있다.
        with urlopen(request, timeout=max(settings.PORTFOLIO_API_TIMEOUT_SECONDS, 20)) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except Exception as exc:  # HTTPError(400: 종목을 찾지 못함 등)도 여기로
        detail = ""
        try:
            detail = json.loads(exc.read().decode("utf-8")).get("error") or ""  # type: ignore[attr-defined]
        except Exception:
            pass
        return {"ok": False, "ticker": clean, "error": detail or "포트폴리오에 추가하지 못했습니다."}
    payload = payload if isinstance(payload, dict) else {}
    added = (payload.get("tickers") or [{}])[0]
    return {"ok": bool(payload.get("ok")), "ticker": added.get("ticker") or clean,
            "name": added.get("name") or "", "message": payload.get("message") or "추가했습니다."}


_held: dict[str, Any] = {"at": 0.0, "tickers": None}


def held_symbols() -> list[str]:
    """포트폴리오 보유 종목(수량>0) 티커 — 티커칩 '보유' 표시(2026-12-01 사용자 지시). 5분 캐시,
    못 읽으면 마지막 목록(처음이면 빈 목록)."""
    import time
    now = time.monotonic()
    if _held["tickers"] is not None and now - _held["at"] < 300:
        return list(_held["tickers"])
    try:
        request = Request(f"{settings.PORTFOLIO_API_BASE}/api/held-tickers", headers={"User-Agent": "sa-dashboard/1.0"})
        with urlopen(request, timeout=settings.PORTFOLIO_API_TIMEOUT_SECONDS) as response:
            payload = json.loads(response.read().decode("utf-8"))
        _held.update(at=now, tickers=sorted({str(t).strip().upper() for t in (payload.get("tickers") or []) if str(t).strip()}))
    except Exception:
        _held["at"] = now - 300 + 30
    return list(_held["tickers"] or [])
