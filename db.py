"""SA News Dashboard SQLite repository and workflow state machine."""

from __future__ import annotations

import ast
import datetime as dt
import json
import re
import sqlite3
import sys
from typing import Optional
from zoneinfo import ZoneInfo

import db_schema
import sa_login_state
import settings

DB_PATH = settings.DB_PATH

STATUS_PENDING = "pending"
STATUS_PUBLISHED = "published"
STATUS_FAILED = "failed"
STATUS_DELETED = "deleted"
STATUS_PURGED = "purged"
MUTABLE_STATUSES = (STATUS_PENDING, STATUS_PUBLISHED, STATUS_FAILED)

# 사실상 같은 종목(주식 클래스 차이 등)을 하나의 대표 티커로 병합.
#   key(별칭, 대문자) → value(대표 티커). 필요 시 항목 추가.
TICKER_ALIASES = {
    "GOOGL": "GOOG",   # Alphabet Class A → Class C
    "FOXA": "FOX",     # Fox Class A → Class B
    "NWSA": "NWS",     # News Corp Class A → Class B
    "UAA": "UA",       # Under Armour Class A → Class C
    # 한국 거래소 코드 → OTC ADR 티커 (FOREIGN_LISTINGS가 OTC 키로 한글명 표시)
    "005930": "SSNLF", "005930.KS": "SSNLF",   # 삼성전자
    "000660": "HXSCL", "000660.KS": "HXSCL",   # SK하이닉스
    "066570": "LGEIY", "066570.KS": "LGEIY",   # LG전자
    "035420": "NHNCF", "035420.KS": "NHNCF",   # 네이버
    "005380": "HYMLF", "005380.KS": "HYMLF", "HYMTF": "HYMLF",   # 현대차(2026-11-25)
}


def canonicalize_tickers(ticker_str: str, company_str: str = "") -> tuple:
    """다중 ticker 문자열에서 동일 종목(클래스 차이)을 대표 티커로 병합하고 중복 제거.
    'GOOGL, GOOG' → 'GOOG'. company_name도 ticker 순서에 맞춰 정렬·중복 제거.
    반환: (정규화 ticker_str, 정규화 company_str)."""
    tks = [t.strip() for t in str(ticker_str or "").split(",") if t.strip()]
    cos = [c.strip() for c in str(company_str or "").split("·")]
    out_t, out_c, seen = [], [], set()
    for i, t in enumerate(tks):
        canon = TICKER_ALIASES.get(t.upper(), t)
        if canon in seen:
            continue  # 이미 대표 티커로 들어온 중복(클래스 별칭) 제거
        seen.add(canon)
        out_t.append(canon)
        out_c.append(cos[i] if i < len(cos) else "")
    new_ticker = ", ".join(out_t)
    # company가 원래 비어있었으면 그대로 빈 값 유지
    new_company = "·".join(out_c) if any(out_c) else company_str
    return new_ticker, new_company

class ClosingConnection(sqlite3.Connection):
    def __exit__(self, exc_type, exc, tb):
        try:
            return super().__exit__(exc_type, exc, tb)
        finally:
            self.close()


def get_conn():
    conn = sqlite3.connect(
        DB_PATH,
        timeout=settings.DB_BUSY_TIMEOUT_MS / 1_000,
        factory=ClosingConnection,
    )
    conn.row_factory = sqlite3.Row
    conn.execute(f"PRAGMA busy_timeout={settings.DB_BUSY_TIMEOUT_MS}")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


def init_db() -> None:
    """DB 파일을 만들고 구조를 현재 정의(db_schema)로 맞춘다."""
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with get_conn() as conn:
        db_schema.apply(conn)
        print(f"DB initialized: {DB_PATH}", file=sys.stderr)


def build_fts_query(query: str) -> str:
    """Convert free-form user text into a safe FTS5 prefix query.

    FTS operators and punctuation are deliberately treated as text.  This
    avoids syntax errors for searches such as a lone quote while retaining
    Unicode Korean and ticker-friendly dots/hyphens.
    """
    tokens = re.findall(r"[^\W_]+(?:[.\-][^\W_]+)*", query or "", re.UNICODE)
    return " AND ".join(f'"{token.replace(chr(34), chr(34) * 2)}"*' for token in tokens)


def decode_summary_details(value) -> list[str]:
    """Decode canonical JSON plus legacy Python-list representations."""
    if isinstance(value, list):
        return [str(item) for item in value]
    for parser in (json.loads, ast.literal_eval):
        try:
            parsed = parser(value)
            if isinstance(parsed, list):
                return [str(item) for item in parsed]
        except (TypeError, ValueError, SyntaxError, json.JSONDecodeError):
            continue
    return []


def row_to_dict(row: sqlite3.Row) -> dict:
    article = dict(row)
    article["summary_details"] = decode_summary_details(article.get("summary_details"))
    return article


ARTICLE_LIST_COLUMNS = (
    "id",
    "email_id",
    "ticker",
    "original_title",
    "company_name",
    "headline",
    "summary_details",
    "ticker_color",
    "article_url",
    "email_time_et",
    "is_read",
    "parse_method",
    "summary_model",
)


def _mark_source_cut(items: list[dict]) -> None:
    """Jina로 요약한 기사에 source_cut(유료벽에서 문장 중간에 끊긴 원문이면 True)을 단다 — 카드 라벨 'Jina(일부)'
    (2026-12-04 사용자 지시 '전문을 받았는지 화면에서 구분'). 판정은 병행 모드가 Grok 원문으로 갈아 끼울지 정하는
    grok_bridge.jina_cut과 같다. 원문이 지금도 Jina 것일 때만 본다(Grok 원문으로 바뀌고 재요약 전인 기사는 판정 안 함)."""
    ids = [a["id"] for a in items if str(a.get("parse_method") or "").startswith("jina")]
    if not ids:
        return
    from grok_bridge import jina_cut                  # grok_bridge가 db를 불러오므로 여기서 늦게 부른다
    with get_conn() as conn:
        rows = conn.execute(
            f"SELECT id, source_method, source_text FROM articles WHERE id IN ({','.join('?' * len(ids))})", ids
        ).fetchall()
    cut = {r["id"]: jina_cut(r["source_text"]) for r in rows
           if str(r["source_method"] or "").startswith("jina") and r["source_text"]}
    for a in items:
        if a["id"] in cut:
            a["source_cut"] = cut[a["id"]]


def query_articles(
    q: str = "",
    ticker: str = "",
    date_from: str = "",
    date_to: str = "",
    sort_by: str = "email_time_et",  # email_time_et | last_modified
    order: str = "desc",             # desc(최신순) | asc(과거순)
    unread_only: bool = False,
    deleted: bool = False,
    limit: int = 50,
    offset: int = 0,
    include_total: bool = True,
    include_queue: bool = True,
) -> dict:
    """기사 목록 조회. 기본은 pub_status='published'만 노출.
    deleted=True 이면 휴지통(pub_status='deleted')만 노출.
    정렬 기본: email_time_et DESC → email_id DESC. order=asc면 오름차순(과거순).
    날짜 필터는 email_time_et 기준 (YYYY-MM-DD)."""
    params = []
    joins = ""
    wheres = ["articles.pub_status = 'deleted'"] if deleted \
        else ["articles.pub_status = 'published'"]

    if q:
        fts_query = build_fts_query(q)
        if fts_query:
            joins = "JOIN articles_fts ON articles.id = articles_fts.rowid"
            wheres.append("articles_fts MATCH ?")
            params.append(fts_query)
        else:
            wheres.append("0")

    if ticker:
        # 다중 ticker 행("FCX, MP" 등) 대응 — 공백 제거 후 ',T,' 패턴으로 토큰 매칭
        # ticker = 'FCX' → 행 ticker가 'FCX'·'FCX, MP'·'MP, FCX' 모두 매치, 'MFCX'는 매치 안 됨
        t = ticker.upper().strip().replace(' ', '')
        wheres.append(
            "(',' || REPLACE(articles.ticker, ' ', '') || ',') LIKE ?"
        )
        params.append(f'%,{t},%')

    if date_from:
        wheres.append("articles.email_time_et >= ?")
        params.append(date_from)

    if date_to:
        wheres.append("articles.email_time_et <= ?")
        params.append(date_to + " 23:59 KST")

    if unread_only:
        wheres.append("articles.is_read = 0")

    where_sql = "WHERE " + " AND ".join(wheres)

    # 정렬 조건 (방향: asc=과거순 / 그 외=desc 최신순)
    direction = "ASC" if str(order).lower() == "asc" else "DESC"
    field = "articles.last_modified" if sort_by == "last_modified" else "articles.email_time_et"
    order_clause = f"{field} {direction}, CAST(articles.email_id AS INTEGER) {direction}"

    list_columns = ", ".join(f"articles.{column}" for column in ARTICLE_LIST_COLUMNS)

    with get_conn() as conn:
        total = None
        if include_total:
            total = conn.execute(
                f"SELECT COUNT(*) FROM articles {joins} {where_sql}", params
            ).fetchone()[0]

        rows = conn.execute(
            f"""
            SELECT {list_columns} FROM articles {joins}
            {where_sql}
            ORDER BY {order_clause}
            LIMIT ? OFFSET ?
            """,
            params + [limit, offset],
        ).fetchall()

        queue_row = None
        if include_queue:
            # 최초 목록 조회에서는 별도 왕복 없이 배지까지 함께 반환한다.
            queue_row = conn.execute(
                """
                SELECT
                    SUM(CASE WHEN pub_status = 'published' AND is_read = 0 THEN 1 ELSE 0 END) AS unread,
                    SUM(CASE WHEN pub_status = 'pending' AND grok_requested_at IS NOT NULL
                             AND COALESCE(source_method, '') NOT IN ('grok', 'grok_partial')
                             THEN 1 ELSE 0 END) AS grok_waiting,
                    MAX(CASE WHEN pub_status = 'pending' AND grok_requested_at IS NOT NULL
                             AND COALESCE(source_method, '') NOT IN ('grok', 'grok_partial')
                             THEN grok_requested_at END) AS grok_latest,
                    SUM(CASE WHEN pub_status = 'pending' AND source_method IN ('grok', 'grok_partial')
                             AND COALESCE(source_text, '') <> '' AND retry_count < ?
                             THEN 1 ELSE 0 END) AS grok_summarizing,
                    SUM(CASE WHEN grok_status IN ('requested', 'waiting')
                             AND pub_status IN ('pending', 'published', 'failed')
                             THEN 1 ELSE 0 END) AS hybrid_waiting,
                    MAX(CASE WHEN grok_status IN ('requested', 'waiting')
                             AND pub_status IN ('pending', 'published', 'failed')
                             THEN grok_requested_at END) AS hybrid_latest
                FROM articles
                """,
                (settings.MAX_RETRY,),
            ).fetchone()

    items = [row_to_dict(r) for r in rows]
    _mark_source_cut(items)
    result = {
        "limit": limit,
        "offset": offset,
        "items": items,
    }
    if total is not None:
        result["total"] = total
    if queue_row is not None:
        result["queue"] = {"unread": queue_row["unread"] or 0}
        # Grok Bot 모드일 때만(2026-11-25): 원문을 요청하고 기다리는 기사(waiting·마지막 요청 시각 latest)와
        # 원문이 들어와 요약을 기다리는 기사(summarizing — grok_bridge.ready_rows와 같은 조건)
        if settings.SOURCE_MODE == "grok":
            result["queue"]["grok"] = {"waiting": queue_row["grok_waiting"] or 0,
                                       "latest": queue_row["grok_latest"],
                                       "summarizing": queue_row["grok_summarizing"] or 0}
        # 병행 모드(2026-11-26 사용자 지시로 같은 줄 다시 표시): Grok 결과를 기다리는 기사(게시 여부 무관)와
        # Grok 원문을 받아 갱신 요약을 기다리는 기사(grok_bridge.update_rows — 요약 기준 미달 원문 제외)
        elif settings.SOURCE_MODE == "hybrid":
            import grok_bridge   # grok_bridge가 db를 불러 순환 — 여기서만 늦게 부른다
            result["queue"]["grok"] = {"waiting": queue_row["hybrid_waiting"] or 0,
                                       "latest": queue_row["hybrid_latest"],
                                       "summarizing": len(grok_bridge.update_rows(1000))}
    return result


def get_published_article_count() -> int:
    """새 기사 확인용 경량 카운트. 목록 본문과 큐 집계는 읽지 않는다."""
    with get_conn() as conn:
        return conn.execute(
            "SELECT COUNT(*) FROM articles WHERE pub_status = 'published'"
        ).fetchone()[0]


def get_filter_options() -> dict:
    """검색 UI용 티커 목록. 다중 ticker 행('FCX, MP')은 분리 + 중복 제거.
    placeholder('NONE')와 빈값은 제외. pub_status='published'만 집계."""
    with get_conn() as conn:
        rows = conn.execute(
            """SELECT DISTINCT ticker FROM articles
               WHERE pub_status = 'published'
                 AND ticker IS NOT NULL AND ticker != ''"""
        ).fetchall()
    tickers: set[str] = set()
    for (raw,) in rows:
        for t in raw.split(','):
            t = t.strip()
            if not t or t.upper() == 'NONE':
                continue
            tickers.add(TICKER_ALIASES.get(t.upper(), t))  # GOOGL=GOOG 병합
    # aliases도 함께 내려 프런트가 동일 병합 규칙을 공유 (단일 소스: db.TICKER_ALIASES)
    return {"tickers": sorted(tickers), "aliases": TICKER_ALIASES}


def mark_article_read(article_id: int, is_read: bool = True) -> bool:
    """읽음/안읽음 토글. 소프트삭제된 레코드는 제외."""
    with get_conn() as conn:
        cur = conn.execute(
            "UPDATE articles SET is_read = ? "
            "WHERE id = ? AND pub_status = ?",
            (1 if is_read else 0, article_id, STATUS_PUBLISHED),
        )
        return cur.rowcount > 0


def mark_all_read() -> list[int]:
    """게시 중인 안읽음 기사를 한 번에 읽음으로 바꾸고, 바꾼 id를 돌려준다(되돌리기용).
    미읽음 버튼 길게 누르기(2026-12-19 사용자 지시)가 쓴다."""
    with get_conn() as conn:
        rows = conn.execute(
            "UPDATE articles SET is_read = 1 "
            "WHERE is_read = 0 AND pub_status = ? RETURNING id",
            (STATUS_PUBLISHED,),
        ).fetchall()
        return sorted(r[0] for r in rows)


def mark_articles_unread(article_ids: list[int]) -> int:
    """mark_all_read 되돌리기: 주어진 기사들을 다시 안읽음으로. 바꾼 건수를 돌려준다."""
    ids = [int(i) for i in article_ids]
    if not ids:
        return 0
    with get_conn() as conn:
        cur = conn.executemany(
            "UPDATE articles SET is_read = 0 WHERE id = ? AND pub_status = ?",
            [(i, STATUS_PUBLISHED) for i in ids],
        )
        return cur.rowcount


def delete_article(article_id: int) -> bool:
    """기사 소프트 삭제 (pub_status='deleted'). 이미 삭제된 레코드면 False.
    last_modified를 삭제 시각으로 갱신 → 30일 경과 영구삭제(purge) 기준이 됨."""
    with get_conn() as conn:
        cur = conn.execute(
            "UPDATE articles SET pub_status = ?, last_modified = ? "
            "WHERE id = ? AND pub_status IN (?, ?, ?)",
            (STATUS_DELETED, _now_kst(), article_id, *MUTABLE_STATUSES),
        )
        return cur.rowcount > 0


def purge_old_deleted(days: int = 30) -> int:
    """삭제(deleted) 후 N일 경과한 행의 세부 텍스트를 영구삭제하여 저장공간 회수.
    - row 자체는 유지(email_id UNIQUE 보존 → 재수집/재처리 방지)
    - pub_status='purged'로 전환 → 휴지통(pub_status='deleted')에서도 조회되지 않음
    - 재처리는 pub_status='pending'만 대상이므로 'purged'는 안전
    삭제 시점(last_modified)의 날짜 기준으로 경과 여부 판단. DB 컬럼 추가 없음.
    반환: 영구삭제 처리된 행 수."""
    cutoff = (dt.datetime.now(ZoneInfo("Asia/Seoul")) - dt.timedelta(days=days)).strftime("%Y-%m-%d")
    with get_conn() as conn:
        cur = conn.execute(
            """
            UPDATE articles
               SET original_title   = '',
                   company_name     = '',
                   headline         = '',
                   summary_details  = '[]',
                   source_text      = NULL,
                   source_method    = NULL,
                   source_chars     = NULL,
                   source_locked    = 0,
                   source_tickers   = NULL,
                   grok_result_json = NULL,
                   fail_reason      = NULL,
                   pub_status       = 'purged'
             WHERE pub_status = 'deleted'
               AND last_modified IS NOT NULL
               AND substr(last_modified, 1, 10) < ?
            """,
            (cutoff,),
        )
        return cur.rowcount


def restore_article(article_id: int) -> bool:
    """휴지통 기사 복원 (pub_status='deleted' → 'published'). 삭제 상태가 아니면 False."""
    with get_conn() as conn:
        cur = conn.execute(
            "UPDATE articles SET pub_status = ?, last_modified = ? "
            "WHERE id = ? AND pub_status = ?",
            (STATUS_PUBLISHED, _now_kst(), article_id, STATUS_DELETED),
        )
        return cur.rowcount > 0


def _now_kst() -> str:
    return dt.datetime.now(ZoneInfo("Asia/Seoul")).strftime("%Y-%m-%d %H:%M KST")


def insert_pending_article(
    *,
    email_id: str,
    ticker: str,
    article_url: str,
    original_title: str = "",
    email_time_et: str = "",
) -> Optional[int]:
    """작업 1 (collect) — envelope 정보로 pending 행 INSERT.
    필수: email_id, ticker, article_url.
    pub_status='pending', last_modified=now 자동 설정.
    한국어 컬럼(company_name 등)은 NULL로 비워두고 작업 2에서 채움.
    email_id 중복 시 None 반환 (이미 수집된 메일)."""
    last_modified = _now_kst()
    with get_conn() as conn:
        try:
            cur = conn.execute(
                """
                INSERT INTO articles
                  (email_id, ticker, original_title, article_url,
                   email_time_et, last_modified, pub_status, retry_count)
                VALUES (?, ?, ?, ?, ?, ?, 'pending', 0)
                """,
                (str(email_id), ticker, original_title, article_url,
                 email_time_et, last_modified),
            )
            return cur.lastrowid
        except sqlite3.IntegrityError:
            return None


def source_quality_ok(chars: int | None, locked: int | bool | None, method: str | None = None) -> bool:
    """미리보기·잠금 본문은 요약/발행에 쓰지 않는다.

    단 로그인 세션을 쓰지 않는(익명) 모드나 세션 무효로 폴백 중일 때는 SA가
    애초에 프리뷰만 주므로, 잠금 여부를 따지면 아무것도 발행할 수 없다.
    이때는 완화된 길이 기준만 본다(sa_login_state).

    Grok이 끝까지 읽었다고 확인한 원문(method 'grok' = status full)은 길이 기준을 적용하지 않는다 —
    배당 선언·실적 속보처럼 SA 기사 자체가 두세 줄이라 200자를 못 넘는다(2026-11-25, sa 12603 Deere
    177자가 '품질 미달'로 계속 실패, 10월 배당 선언 등 9건은 5회 실패로 끝났다). 제목만 온 결과는 거르도록
    GROK_FULL_MIN_CHARS만 본다. 앞부분만 받은 grok_partial은 기존 길이 기준 그대로."""
    if method == "grok":
        return int(chars or 0) >= settings.GROK_FULL_MIN_CHARS
    if locked and sa_login_state.enforce_locked_gate():
        return False
    return int(chars or 0) >= int(sa_login_state.effective_min_chars())


def save_source(
    article_id: int,
    *,
    text: str,
    method: str | None,
    locked: bool = False,
) -> None:
    chars = len(text or "")
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE articles SET
              source_text = ?, source_method = ?, source_chars = ?, source_locked = ?
            WHERE id = ?
            """,
            (text or None, method, chars, 1 if locked else 0, article_id),
        )


def save_source_tickers(article_id: int, tickers: list | None) -> None:
    """직접 수집 때 받은 SA 공식 태깅 티커([{symbol,name}])를 원문 옆에 둔다 — 저장 원문으로 나중에 요약할 때 후보로 쓴다."""
    with get_conn() as conn:
        conn.execute("UPDATE articles SET source_tickers = ? WHERE id = ?",
                     (json.dumps(tickers, ensure_ascii=False) if tickers else None, article_id))


def get_source(article_id: int) -> Optional[dict]:
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT source_text, source_method, source_chars, source_locked, source_tickers
            FROM articles WHERE id = ?
            """,
            (article_id,),
        ).fetchone()
    if not row:
        return None
    text = row["source_text"]
    if not text:
        return None
    return {
        "text": text,
        "method": row["source_method"],
        "chars": int(row["source_chars"] or len(text)),
        "locked": bool(row["source_locked"]),
        "tickers": _json_list(row["source_tickers"]),
    }


def _json_list(raw: str | None) -> list:
    try:
        value = json.loads(raw) if raw else []
    except ValueError:
        return []
    return value if isinstance(value, list) else []


def log_fetch_attempts(article_id: int, attempts: list) -> None:
    if not attempts:
        return
    now = _now_kst()
    with get_conn() as conn:
        conn.executemany(
            """
            INSERT INTO processing_attempts
              (article_id, stage, method, chars, locked, elapsed_ms, error, accepted, created_at)
            VALUES (?, 'fetch', ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    article_id,
                    att.get("method"),
                    att.get("chars"),
                    1 if att.get("locked") else 0,
                    att.get("elapsed_ms"),
                    att.get("error"),
                    1 if att.get("accepted") else 0,
                    now,
                )
                for att in attempts
            ],
        )


def get_pending_due(
    batch_size: int = settings.PUBLISH_BATCH_SIZE,
    max_retry: int = settings.MAX_RETRY,
) -> list[dict]:
    """작업 2 대상 조회 — pub_status='pending' AND 지수 백오프 due.
    next_due = last_attempt + 2^retry_count * 20 분.
      retry=0 →  20 min,  retry=1 →  40 min,  retry=2 →  80 min,
      retry=3 → 160 min,  retry=4 → 320 min.
    retry_count < max_retry 행만 (도달 시 pub_status='failed' 전환은 mark_attempt_failed 책임).
    정렬: retry_count ASC (새 행 우선) → email_time_et ASC (오래된 것 먼저)."""
    sql = f"""
        SELECT id, email_id, ticker, original_title, article_url,
               email_time_et, retry_count, last_attempt
        FROM articles
        WHERE pub_status = 'pending'
          AND retry_count < ?
          AND (
              last_attempt IS NULL
              OR datetime(REPLACE(last_attempt, ' KST', ''), '-9 hours',
                          '+' || ((1 << retry_count) * {settings.RETRY_BASE_MINUTES}) || ' minutes')
                 <= datetime('now')
          )
        ORDER BY retry_count ASC,
                 datetime(REPLACE(COALESCE(email_time_et, ''), ' KST', '')) ASC
        LIMIT ?
    """
    with get_conn() as conn:
        rows = conn.execute(sql, (max_retry, batch_size)).fetchall()
    return [dict(r) for r in rows]


def publish_article(
    article_id: int,
    *,
    ticker: Optional[str] = None,
    company_name: str,
    headline: str,
    summary_details,
    ticker_color: str = "blue",
    parse_method: Optional[str] = None,
    summary_model: Optional[str] = None,
) -> bool:
    """작업 2 성공 — 한국어 요약 UPDATE + pub_status='published'.
    ticker가 None이 아닌 경우 ticker 컬럼도 함께 업데이트.
    last_modified=now, fail_reason=NULL.
    pending/failed 발행과 published 수동 재처리는 허용하고 deleted/purged는 보호한다."""
    last_modified = _now_kst()
    if ticker is not None:
        # 동일 종목(GOOGL=GOOG 등) 티커 병합
        ticker, company_name = canonicalize_tickers(ticker, company_name)
    with get_conn() as conn:
        # company_name 빈 슬롯을 티커 정식명으로 백필 (매크로/라운드업 기사 영구 해결).
        # ticker가 None이면(=Claude 빈 반환, Stage-1 프리픽스 유지) 현재 저장된 ticker 기준.
        try:
            import ticker_names
            eff_ticker = ticker
            if eff_ticker is None:
                _r = conn.execute("SELECT ticker FROM articles WHERE id = ?", (article_id,)).fetchone()
                eff_ticker = _r[0] if _r else ""
            company_name = ticker_names.fill_company(eff_ticker, company_name)
        except Exception:
            pass
        if ticker is not None:
            cur = conn.execute(
                """
                UPDATE articles SET
                  ticker = ?, company_name = ?, headline = ?,
                  summary_details = ?, ticker_color = ?, parse_method = ?, summary_model = ?,
                  pub_status = 'published', last_modified = ?, fail_reason = NULL
                WHERE id = ? AND pub_status IN ('pending', 'published', 'failed')
                """,
                (
                    ticker, company_name, headline,
                    json.dumps(summary_details, ensure_ascii=False),
                    ticker_color, parse_method, summary_model, last_modified, article_id,
                ),
            )
        else:
            cur = conn.execute(
                """
                UPDATE articles SET
                  company_name = ?, headline = ?,
                  summary_details = ?, ticker_color = ?, parse_method = ?, summary_model = ?,
                  pub_status = 'published', last_modified = ?, fail_reason = NULL
                WHERE id = ? AND pub_status IN ('pending', 'published', 'failed')
                """,
                (
                    company_name, headline,
                    json.dumps(summary_details, ensure_ascii=False),
                    ticker_color, parse_method, summary_model, last_modified, article_id,
                ),
            )
        return cur.rowcount > 0


def mark_attempt_failed(
    article_id: int,
    reason: str,
    max_retry: int = settings.MAX_RETRY,
) -> dict:
    """Record a publish failure without reviving deleted or purged rows.

    A manual reprocess of an already-published article keeps the published
    version visible when parsing or summarization fails.
    """
    now = _now_kst()
    with get_conn() as conn:
        row = conn.execute(
            "SELECT retry_count, pub_status FROM articles WHERE id = ?", (article_id,)
        ).fetchone()
        if not row:
            return {"retry_count": -1, "pub_status": "not_found"}

        old_status = row["pub_status"]
        if old_status in (STATUS_DELETED, STATUS_PURGED):
            return {"retry_count": row["retry_count"] or 0, "pub_status": old_status}

        new_count = (row["retry_count"] or 0) + 1
        if old_status == STATUS_PUBLISHED:
            new_status = STATUS_PUBLISHED
        else:
            new_status = STATUS_FAILED if new_count >= max_retry else STATUS_PENDING
        updated = conn.execute(
            """UPDATE articles SET
                 retry_count = ?, last_attempt = ?, fail_reason = ?,
                 pub_status = ?, last_modified = ?
               WHERE id = ? AND pub_status = ?""",
            (new_count, now, reason[:200], new_status, now, article_id, old_status),
        )
        if updated.rowcount == 0:
            current = conn.execute(
                "SELECT retry_count, pub_status FROM articles WHERE id = ?", (article_id,)
            ).fetchone()
            if not current:
                return {"retry_count": -1, "pub_status": "not_found"}
            return {
                "retry_count": current["retry_count"] or 0,
                "pub_status": current["pub_status"],
            }
        return {"retry_count": new_count, "pub_status": new_status}


def get_queue_stats() -> dict:
    """발행 큐 통계 (어드민용). pub_status별 카운트 (deleted 포함 모든 상태).
    추가로 발행된 기사 중 미읽음 수를 'unread' 키로 포함."""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT pub_status, COUNT(*) FROM articles GROUP BY pub_status"
        ).fetchall()
        stats = {r[0]: r[1] for r in rows}
        unread = conn.execute(
            "SELECT COUNT(*) FROM articles WHERE pub_status = 'published' AND is_read = 0"
        ).fetchone()[0]
    stats["unread"] = unread
    return stats


def health_check() -> dict:
    """Minimal dependency check used by launchd and smoke tests."""
    with get_conn() as conn:
        conn.execute("SELECT 1").fetchone()
    return {"status": "ok", "database": "ok"}


if __name__ == "__main__":
    init_db()
