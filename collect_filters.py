"""SA 수집 제외 규칙 — 메일 제목만 보고 저가치 기사를 걸러낸다(LLM·SA 접속 없음).

`excluded_reason(subject, ticker)`가 유일한 진입점이다: 제외 대상이면 사유 라벨('지표스크린'·
'애널리스트' 등), 아니면 None. 규칙마다 판정 함수(`is_*`)가 하나씩 있고, 새 규칙은 함수를 더한 뒤
`excluded_reason`에 한 줄을 넣는다. 규칙을 넣거나 넓힐 때는 게시 중인 기사 제목에 먼저 돌려 본다
(AGENTS.md '수집 제외 규칙').

수집 흐름(메일 읽기 → pending 적재 → seen 처리)은 `scripts/sa_collect.py`에 있다.
"""
import re

TICKER_PREFIX = re.compile(r'^([A-Z0-9][A-Z0-9.,\s]{0,40}[A-Z0-9])\s*:\s')

# 우선주 배당 공시 필터 — 시리즈별로 쏟아지는 저가치 뉴스(예: BAC.PR.S declares $0.29 dividend) 제외.
_DIVIDEND_RE = re.compile(r'\bdeclares?\b.*\bdividend\b', re.I)
_PREFERRED_TICKER_RE = re.compile(r'\.PR[.A-Z]')  # BAC.PR.S / BML.PR.G (RMS.PA 등 .PA는 불매치)
_PREFERRED_SUBJECT_RE = re.compile(
    r'\bPFD\b|\bPfd\b|Preferred|Perp\.?\s*Pfd|Depositary|Deposit\s+Sh|'
    r'Non[-\s]?Cum|\bNCUM\b|Cum\s+Pfd|Repr\s+1/',
    re.I,
)


def is_preferred_dividend(subject: str, ticker: str) -> bool:
    """우선주(preferred stock) 배당 공시 뉴스인가 → 수집 제외 대상.
    조건: 배당 선언 문구 + (우선주 티커 접미사 .PR. 또는 제목의 우선주 표지).
    일반주 배당 뉴스(예: 'AAPL declares $0.25 dividend')는 제외하지 않음."""
    s = subject or ''
    if not _DIVIDEND_RE.search(s):
        return False
    return bool(_PREFERRED_TICKER_RE.search(ticker or '') or _PREFERRED_SUBJECT_RE.search(s))


# 실적발표 '예정/프리뷰' 필터 — 실적 이벤트 자체가 주제인 기사만 제외.
# ⚠️ 'ahead of earnings'는 넣지 않는다: 실제 뉴스의 꼬리 문구인 경우가 대부분
#    (예: 'Tesla adds robotaxi cities ahead of earnings', 'Wedbush ups PT ahead of earnings').
_EARNINGS_PREVIEW_RE = re.compile(
    r'earnings\s+preview'
    r'|earnings\s+setup'
    r'|here\s+are\s+the\s+major\s+earnings'
    r'|earnings\s+(?:are\s+|is\s+)?estimated\s+to'
    r'|upcoming\s+earnings'
    r'|next\s+earnings\s+call'
    r'|heads?\s+into\s+(?:\S+\s+){0,3}earnings'
    r'|enters\s+earnings'
    r'|all\s+eyes\s+on\b[^;]{0,60}\bearnings'
    r'|earnings\s+to\s+shed\s+light'
    r'|may\s+move\s+[\d.]+%\s+on\s+earnings'
    r'|post-earnings\s+swing'
    r'|what\s+will\b[^?]{0,60}\bearnings\s+call'
    r'|what\s+to\s+expect\b[^?]{0,60}\bearnings'
    r'|earnings\s+approach'
    # 2026-12-23 새던 표현: 'Nike Q2 preview: …', 'Ciena Q4 likely strong …', 'faces next big test with Q4 earnings', 옵션 예상 변동폭
    r'|\bQ[1-4]\s+preview\b'
    r'|\bQ[1-4]\s+likely\b'
    r'|\bnext\s+(?:big\s+)?test\s+with\b[^;]{0,30}\bearnings'
    r'|\boptions\s+price\s+in\b[^;]{0,40}\bearnings',
    re.I,
)


def is_earnings_preview(subject: str) -> bool:
    """실적발표 예정/프리뷰 뉴스인가 → 수집 제외 대상.
    실제 실적 발표 결과(‘Q2 earnings beat’, ‘after earnings’ 등)는 제외하지 않음."""
    return bool(_EARNINGS_PREVIEW_RE.search(subject or ''))


# 펀드·전략의 분기 보유종목 변경/수익률 공시 필터.
# 펀드명은 항상 고유명사가 앞에 붙는다는 점을 이용 — 사명이 'Strategy'인 MSTR
# ('Strategy didn't buy or sell any bitcoin') 같은 실제 기업 뉴스 오탐 방지.
_FUND_ENTITY = (
    r"(?:(?:[A-Z][\w.&'-]*\s+){1,5}"
    r"(?:Fund|Strategy|Composite|Portfolio|Partners|Capital|Trust|Advisers?|Management)"
    r"|Fundsmith)"
)
_FUND_HOLDINGS_RE = re.compile(
    rf'{_FUND_ENTITY}\b[^:]{{0,80}}?\b(?:adds?|buys?|initiates?|boosts?|exits?|sells?|trims?)\b'
    rf'.{{0,120}}\b(?:exits?|adds?|buys?|sells?|trims?|positions?|holdings?|stakes?)\b'
    rf'|{_FUND_ENTITY}\b.{{0,80}}\b(?:returned|gained|posts?|returns?)\b.{{0,40}}\d+(?:\.\d+)?%'
    rf'|{_FUND_ENTITY}\b.{{0,60}}\bQ[1-4]\s+(?:moves|commentary|letter|update)\b'
    # 2026-12-23: Ark 주간 매매 모음, 펀드 이름 + 편입 종목 티커만 있는 제목('Baron Opportunity Fund adds BE')
    r"|\bCathie\s+Wood['’]s\b.{0,20}\bweekly\s+(?:update|recap)\b"
    r'|\bFund\s+(?:adds|exits)\s+[A-Z]{1,5}$'
)


def is_fund_holdings_news(subject: str) -> bool:
    """펀드·전략의 분기 보유종목 변경·수익률 공시인가 → 수집 제외 대상.
    (예: 'Polaris Global Equity Composite adds new holdings, exits positions in Q2')
    티커가 펀드 자체(PGVFX)이거나 편입 종목 나열이라 개별 종목 뉴스 가치가 낮음."""
    return bool(_FUND_HOLDINGS_RE.search(subject or ''))


# 애널리스트 커버리지 개시 필터.
# ⚠️ 'coverage'는 보험·의약품 급여, 통신망 커버리지로도 쓰이므로 반드시 애널리스트
#    동사(starts/initiates/launches/resumes/assumes)와 함께일 때만 매치시킨다.
#    'initiates'도 기업 행위(구조조정·감원 착수)에 쓰이므로 coverage 없이는
#    'initiated at/with/by' 또는 'initiated <등급>' 형태만 인정.
_COVERAGE_INIT_RE = re.compile(
    r'\b(?:starts?|initiat(?:es?|ed|ing)|launch(?:es|ed)|resum(?:es|ed)|assum(?:es|ed))\b'
    r'[^.;]{0,45}\bcoverage\b'
    r'|\bnew\s+coverage\b'
    r'|\bcoverage\s+(?:initiated|launched|assumed|resumed)\b'
    r'|\binitiated\s+(?:at|with|by)\b'
    r'|\binitiated\s+(?:Overweight|Underweight|Buy|Sell|Hold|Neutral|Outperform'
    r'|Underperform|Equal[-\s]?Weight|Market\s+Perform)\b'
    r'|\banalyst\s+initiations?\b'
    r'|\bstarts\s+[^;]{1,40}?\bat\s+(?:Overweight|Underweight|Buy|Sell|Hold|Neutral|Outperform|Underperform|Equal[-\s]?Weight)\b',
    re.I,
)


def is_coverage_initiation(subject: str) -> bool:
    """증권사·기관의 커버리지 개시 뉴스인가 → 수집 제외 대상.
    등급 상·하향·목표가 변경은 '애널리스트'(is_analyst_rating_news)가 따로 거른다(2026-11-03)."""
    return bool(_COVERAGE_INIT_RE.search(subject or ''))


# ETF·펀드의 배당/분배 선언 필터 (커버드콜 ETF 등).
# ⚠️ 리츠(Digital Realty Trust)·일반주 배당, 그리고 'equity distribution pact'(유상증자)는
#    실제 기업 뉴스이므로 '배당/분배 선언' + 'ETF·운용사' 표지가 함께 있을 때만 매치한다.
#    금액에 마침표가 들어가므로($0.50) 사이 구간에서 '.'을 배제하면 안 된다.
_ETF_PAYOUT_RE = re.compile(r'\bdeclares?\b.{0,80}?\b(?:dividend|distribution)\b', re.I)
_ETF_VEHICLE_RE = re.compile(
    r'\bETF\b|\bYield\s+Shares\b|\bCovered\s+Call\b'
    r'|\biShares\b|\bProShares\b|\bSPDR\b|\bInvesco\b|\bVanguard\b|\bDirexion\b|\bGlobal\s+X\b'
    r'|\bIncome\s+Fund\b|\bClosed[-\s]?End\s+Fund\b',
    re.I,
)


def is_etf_distribution(subject: str) -> bool:
    """ETF·펀드의 배당/분배 선언인가 → 수집 제외 대상.
    (예: 'Palantir (PLTR) Yield Shares Purpose ETF declares $0.50 dividend')
    개별 기업 배당(NOC·Realty Income)과 리츠(Digital Realty Trust)는 제외하지 않음."""
    s = subject or ''
    return bool(_ETF_PAYOUT_RE.search(s) and _ETF_VEHICLE_RE.search(s))


_ROUNDUP_BODY_RE = re.compile(
    r"^Notable\s+\w+\s+headlines\s+for\s+the\s+week\b"
    r"|^Catalyst\s+[Ww]atch\s*:"
    # 'N stocks to watch on Wednesday: F, SNOW …'·'Stocks to watch after hours: …' — 장 전·장 후 관심 종목 모음(2026-12-03 sa 12992)
    r"|^(?:\d+|two|three|four|five|six|seven|eight|nine|ten)?\s*stocks\s+to\s+watch\b"
    # 2026-12-23 새던 정기 모음
    r"|^\d+\s+things\s+to\s+watch\b|^AM\s+Markets\s*:|^Dividend\s+Roundup\s*:|^Global\s+top\s+stories\b",
    re.I,
)
_ROUNDUP_ANY_RE = re.compile(
    r"\bEarnings\s+Scorecard\b"
    r"|\bKey deals this week\b"
    r"|At a glance:\s*stocks gapping"
    r"|Big movers after the closing bell"
    r"|Midday (?:Markets )?Need to Know"
    r"|week['’]s\s+financials\s+wrap",
    re.I,
)


def _subject_body(subject: str) -> str:
    """티커 prefix를 뺀 제목 본문."""
    if not subject:
        return ""
    m = TICKER_PREFIX.match(subject)
    return subject[m.end():].strip() if m else subject.strip()


def is_roundup_news(subject: str) -> bool:
    """특정 기업 뉴스가 아닌 주간 모음·스코어카드·갭핑 라운드업인가."""
    s = subject or ""
    body = _subject_body(s)
    if _ROUNDUP_BODY_RE.search(body):
        return True
    return bool(_ROUNDUP_ANY_RE.search(s) or _ROUNDUP_ANY_RE.search(body))


_STREAK_NAMED_RE = re.compile(r'\b(?:losing|winning)\s+streak\b', re.I)
# 'Citigroup extends decline for seventh straight session'(2026-12-23)
_STREAK_NTH_RE = re.compile(r'\bfor\s+(?:an?\s+)?\w+\s+(?:straight|consecutive)\s+(?:session|day|week)\b', re.I)
_STREAK_SPAN_RE = re.compile(
    r'\b(?:\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|multi)'
    r'[\s-](?:session|day|week)s?\b',
    re.I,
)
_STREAK_MOVE_RE = re.compile(
    r'\b(?:streak|rally|advance|slide|skid|slump|winning|losing|retreat|selloff|sell-off)\b',
    re.I,
)


def is_price_streak_news(subject: str) -> bool:
    """연속 상승·하락의 지속/종료만 전하는 단순 주가 흐름 기사인가 → 수집 제외.
    (예: 'Honeywell Technologies snaps eight-session losing streak')

    두 경로로 잡는다.
      1) 'losing/winning streak' 명시 — 기간 표현이 없어도 매치
         ('breaking recent losing streak')
      2) 'N-session/day/week' + 움직임 명사 — streak 없이 쓰는 형태
         ('slips after seven-session advance', 'ending six-session rally')

    기간 단위를 session/day/week으로 한정해 배당성장('57-year growth streak')과
    등급·흥행 관련('Strong Buy streak', 'box office hot streak')은 걸리지 않는다."""
    s = subject or ''
    if _STREAK_NAMED_RE.search(s) or _STREAK_NTH_RE.search(s):
        return True
    return bool(_STREAK_SPAN_RE.search(s) and _STREAK_MOVE_RE.search(s))


# 지표 스크리닝 목록 기사(2026-10-08 사용자 지시, 9348 'These low-priced stocks are flashing overbought
# signals'): SA 퀀트 화면을 그대로 옮긴 '모멘텀 등급 상·하위 10선', '공매도 상·하위', '과매수·과매도 종목',
# '퀀트 등급 상위', '$10 미만 배당성장주' 같은 목록. 단일 종목의 공매도·과매도 언급('SpaceX ... amid short
# interest surge', 'Walmart stock dives into oversold')과 질문형 분석('Semi stocks overbought?')은 남긴다 —
# 복수형 stocks·순위 표현이 있을 때만 목록으로 본다.
_SCREEN_RES = (
    re.compile(r"\bmomentum\s+(?:grades?|scores?)\b"
               r"|\b(?:strong(?:est)?|weak(?:est)?|top)\s+momentum\b.*\b(?:stocks|REITs|names)\b"
               r"|\b(?:stocks|REITs)\b.*\b(?:strong(?:est)?|weak(?:est)?)\s+momentum\b", re.I),
    re.compile(r"\b(?:most|least)\s+(?:and\s+least\s+)?shorted\b|\b(?:highest|lowest)\s+short interest\b"
               r"|\bshort interest\b.*\bstocks\b|\bstocks\b.*\bshort interest\b|short interest heatmap", re.I),
    re.compile(r"^(?!.*\?).*(?:\bstocks\b[^.]*\b(?:overbought|oversold)\b|\b(?:overbought|oversold)\b[^.]*\bstocks\b)", re.I),
    re.compile(r"\bquant[- ]rated\b|\bQuant\s+(?:signals?|ratings?|grades?)\b.*\bstocks\b"
               r"|\bstocks\b.*\bQuant\s+(?:signals?|ratings?)\b", re.I),
    re.compile(r"\bstocks\s+under\s+\$\d+", re.I),
    re.compile(r"\bscreen\s+of\b.*\b(?:candidates|stocks|names)\b|\bamong\s+top\s+\d+\s+in\b.*\bscreen\b", re.I),
    # 그 밖의 퀀트 요인 등급 목록(2026-10-09 사용자 지시, 기사 8951 'Top industrials stocks with A+ EPS
    # revision grades'): EPS 수정·성장·밸류에이션·수익성·배당 등급으로 여러 종목을 줄 세운 것.
    # 단일 종목('Apple's growth grade slips')은 남기도록 복수 종목 표현이 함께 있을 때만.
    re.compile(r"^(?=.*\b(?:stocks|peers|among|lead)\b).*\b(?:EPS\s+revisions?|revisions?|valuation|growth|profitability"
               r"|dividend\s+(?:safety|growth|yield|consistency))\s+(?:grades?|scores?)\b", re.I),
    # 제목에 등급 낱말 없이 '○○·○○ lead list of undervalued healthcare stocks'처럼 쓰는 같은 퀀트 목록
    # (2026-10-23 사용자 지시, 기사 9942 — 본문은 밸류에이션 등급 A+~A 7종목). 실적·섹터 뉴스에 퀀트 순위가
    # 곁들여진 기사('Top-rated travel stocks gain spotlight amid … rally' 1673, 'Ford's earnings beat puts
    # spotlight on these top-rated …' 4420)는 남기도록 'lead … stocks' 줄 세우기 표현이 있을 때만.
    re.compile(r"\blead\b.*\b(?:list of|undervalued|overvalued|top[- ]rated|cheapest)\b.*\bstocks\b", re.I),
    # 제목이 '(N개) (형용사) (섹터) stocks with/that …'로 시작하는 스크리닝 목록(2026-10-28 사용자 지시, 기사 10176
    # 'Undervalued industrial stocks with strong year-over-year revenue growth' — 본문은 퀀트 밸류에이션 등급 11종목).
    # 사용자가 전에 지운 8316 'Ten financial stocks that outperformed in September'·8409·9345·9584도 같은 꼴.
    # 앞머리가 목록 이름일 때만이라 'Piper Sandler initiates semi stocks with …' 같은 기사 문장은 남고,
    # 테마 기사('Stocks that are benefiting from the Hyrox …' 7022)도 'that are/could/may …'라 남는다.
    re.compile(
        r"^(?:[A-Z0-9.,&\s-]+:\s*)?(?:[\w&.]+'s\s+)?"
        r"(?:(?:\d{1,3}|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty)\s+)?"
        r"(?:(?:undervalued|overvalued|cheap(?:est)?|top(?:-rated)?|best|high-quality|quality|dividend|defensive"
        r"|small-cap|mid-cap|large-cap|high-growth)\s+)*"
        r"(?:(?:industrials?|tech(?:nology)?|financials?|energy|materials|utilit(?:y|ies)|health\s?care|biotech"
        r"|consumer(?:\s+(?:discretionary|staples))?|communications?\s+services|real\s+estate|REIT|semiconductor|semi"
        r"|chip|software|AI|growth|value|bank|insurance|retail|defense|aerospace|transportation)\s+)?"
        r"stocks\s+(?:with|that(?!\s+(?:are|could|may|might|will|can|stand)\b))\b", re.I),
)


def is_indicator_screen(subject: str) -> bool:
    """지표·퀀트 등급으로 종목을 나열하는 스크리닝 목록 기사인가 → 수집 제외."""
    s = subject or ""
    return any(rx.search(s) for rx in _SCREEN_RES)


# 증권사 추천 종목 목록(2026-10-28 사용자 지시, 기사 10156 'Oppenheimer flags 16 Buys outside the AI trade'):
# 증권사·기관이 Buy 목록·best ideas·conviction·top picks 명단을 내거나 갱신한 기사 — 한 기사에 수십 종목이
# 이름만 나열된다. 사용자가 전에 지운 8534('refreshes its analyst conviction list')·9633('updates its top 50
# buy list')도 같은 유형. 등급 상·하향이나 커버리지 개시와 함께 나온 top picks(945·3057·402)는 견해 변화라
# 남기고, 단일 종목 'top pick'(단수)도 남는다.
_PICK_N = r"(?:\d{1,3}|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty|dozen)"
_PICK_LIST_RE = re.compile(
    rf"\b(?:flags|names|picks|lists|highlights|unveils)\s+{_PICK_N}\s+(?:new\s+)?(?:Buys|Buy-rated|top picks|stock picks)\b"
    r"|\bBuy\s+list\b|\bupgraded\s+stock\s+picks\b"
    r"|\b(?:best\s+ideas|top\s+picks|conviction|franchise\s+picks|focus)'?\s+(?:list|roster)\b"
    r"|\blead\s+(?:new\s+)?top\s+picks\s+at\b"
    r"|^(?!.*\b(?:upgrad|downgrad|initiat))[^:]*:?\s*\w[\w&.\-]*'s\s+top\s+picks\b",
    re.I,
)


# 이듬해 추천 명단(2026-12-23 사용자 지시 — 직접 지운 13835·13946·14013·14043과 같은 꼴): '○○ among Wedbush's
# top security picks for 2027', '… favorite stocks for 2027', 'JPMorgan's list of 33 top value stocks'.
# 한 회사만 다룬 'one of JPMorgan's top picks'·'added to … list'와 등급 변경이 붙은 기사는 남긴다.
_PICK_ROUNDUP_RE = re.compile(
    r"^(?!.*\b(?:upgrad|downgrad|initiat|one\s+of\b|added\s+to\b)).*(?:"
    r"\btop\s+(?:[\w&-]+\s+){0,2}picks\b"
    r"|\btop\s+(?:[\w&-]+\s+){1,2}stocks\s+for\s+20\d\d\b"
    r"|\blist\s+of\s+(?:\d+\s+)?top\s+(?:[\w&-]+\s+){0,2}stocks?\b"
    r"|\bfavorite\s+stocks\s+for\s+20\d\d\b|\bFranchise\s+Picks\b"
    r"|\bbest\s+ideas\s+for\s+20\d\d\b|\bshort\s+idea\s+at\b"
    r"|\bamong\s+['‘’\"]?top\s+pick['‘’\"]?\s+(?!in\b|at\b)\w+"
    r"|\b(?:calls|picks)\s+out\b.*\bwinners\s+and\s+losers\b)",
    re.I,
)


def is_broker_pick_list(subject: str) -> bool:
    """증권사·기관의 추천 종목 명단(Buy 목록·best ideas·top picks) 기사인가 → 수집 제외."""
    s = subject or ""
    return bool(_PICK_LIST_RE.search(s) or _PICK_ROUNDUP_RE.search(s))


# 장중·당일 등락 상위 종목 목록(2026-10-28 사용자 지시, 기사 10170·10171 'Midday Pulse: S&P 500 top intraday
# gainers/losers'): 종목명과 등락률만 나열하는 자동 생성 기사. 사용자가 그 전에도 여러 번 지웠다(9462·9463·9540 등,
# 퀀트 순위판 'S&P 500 gainers: Today's top performers ranked by Quant' 9219 포함). 섹터·주간 시황 기사의
# 'leads gainers'·'week's financials wrap'은 남긴다(제목 앞머리가 목록 이름일 때만).
_MOVERS_LIST_RE = re.compile(
    r"\bMidday\s+Pulse\b"
    r"|^(?:[A-Z0-9.,\s-]+:\s*)?(?:S&P\s*500|Nasdaq|Dow)\s+(?:top\s+)?(?:gainers|losers|decliners|movers)\s*:"
    r"|\btop\s+performers\s+ranked\s+by\s+Quant\b",
    re.I,
)


def is_movers_list(subject: str) -> bool:
    """장중·당일 등락 상위 종목 목록 기사인가 → 수집 제외."""
    return bool(_MOVERS_LIST_RE.search(subject or ""))


_PM_VERB = (r"(?:falls?|slides?|slumps?|sinks?|drops?|declines?|tumbles?|plunges?|dips?|slips?|retreats?|sheds?|loses|lost|adds|"
            r"rises?|gains?|jumps?|climbs?|soars?|surges?|rallies|advances?|pops?|spikes?|rebounds?|"
            r"(?:finishes|ends|closes)\s+(?:lower|higher)\s+by|(?:lower|higher)\s+by)")
_PM_MOVE_RE = re.compile(
    rf"\b{_PM_VERB}\s+(?:another\s+|an\s+additional\s+|over\s+|nearly\s+|about\s+|almost\s+|more\s+than\s+)?\d+(?:\.\d+)?%"
    r"|\bwith\s+(?:another\s+|an?\s+)?\d+(?:\.\d+)?%\s+(?:retreat|rally|gain|drop|decline|slide)\b", re.I)
# 등락 문구 앞뒤에 남아도 되는 '일반 낱말' — 업종·시장 분위기, 최근 흐름, 신고가·신저가뿐. 이 밖의 낱말
# (실적·거래·등급·제품·인물·규제 등 회사 고유 재료)이 하나라도 있으면 단순 등락 기사가 아니다.
_PM_GENERIC = set("""
amid as in with on along part of the a an to after again another additional from by and its
broader broad wider tech technology tech-sector sector sector-wide crypto-sector semiconductor semiconductors chip chips
storage neocloud optical networking cybersecurity crypto bitcoin software enterprise equipment peer peers infrastructure ai
selloff sell-off selling slide rout plunge weakness pressure decline retreat rally rallies strength upswing advance surge
recovery gains gain losses loss rebound bouncing back reversing resuming continuing continues continued extending extends
adding adds renews renewing moderating rebounding slump drop pullback run ends sends dragged down pulled lower higher
recent previous prior earlier sharp steep deep heavy longer-term multi-session session sessions day days week weeks
three-day four-session three-session two-day straight second third some today prior-session day's late following consecutive two three four five six seven eight nine ten
volatile choppy trading whipsaw new high highs low lows 52-week multi-month fresh set setting reach reaches record
profit-taking falls fall gets hammered stock shares up over last month bounces retreats rebounds fades posts partial
technology-sector stocks come comes coming under across cool cools cooling pull pulls pulling
alongside market markets broadly rise rises rising advances advancing lifts lift lifting indexes indices
move moves moving look looks stage staging memory ev step joining joins it monthly one-month five-day reverses
break breaks below nearing resumes dip dips declines declining rallying pushes push further climb climbing bounce bounces
monday tuesday wednesday thursday friday
also for off sell benefits boosted carried follows ground lose loses quantum quantum-computing gaming space chip-related chip-stock ai-stock
face faces feel weak weaken renewed extend strong trade soar surges jump slides squeeze gathers pace names monthly
""".split())
_PM_DAYS = {"monday's", "tuesday's", "wednesday's", "thursday's", "friday's"}

def is_simple_price_move(subject: str) -> bool:
    """회사 고유 재료 없이 주가 등락폭만 전하는 기사인가 → 수집 제외(2026-10-31 사용자 지시).
    예: 'Dell slumps 12% as tech sector gets hammered', 'Tech drop sends Datadog lower by 12%',
    'CoreWeave surges 8%, bouncing back from recent weakness', 'Moderna rallies 12% to set new high'.
    등락 문구(동사+N%) 앞은 회사명(대문자 낱말 1~6개)과 일반 낱말, 뒤는 일반 낱말(_PM_GENERIC)뿐일 때만
    판정한다 — 실적·가이던스·거래·등급·제품·인물·규제 같은 재료 낱말이 하나라도 있으면 남는다
    ('Intel plunges 29% on weak Q4 guidance', 'CoreWeave declines 10% amid financing concerns …').
    지수·원자재·업종 시황('Nasdaq tanks 5% …', 'Gold jumps 3%; …')도 앞부분 낱말 검사에서 빠진다."""
    s = re.sub(r"^[A-Z0-9.,\s-]+:\s*", "", subject or "")           # 'TICKER: ' 머리
    s = re.sub(r"\s*\([A-Z0-9.]{1,6}\)", "", s)                      # 'Okta (OKTA)'
    m = _PM_MOVE_RE.search(s)
    if not m:
        return False
    head, tail = s[:m.start()], s[m.end():]
    words = lambda t: re.findall(r"[A-Za-z0-9&'’.-]+", re.sub(r"\bpeers'", "peers", t.replace("’", "'")))
    # 앞부분: 대문자로 시작하는 낱말은 회사명(최대 6개), 소문자 낱말은 일반 낱말이어야 한다
    caps = 0
    for w in words(head):
        if w[0].isupper() or w[0].isdigit() or w == "&":
            if w.lower() in _PM_GENERIC and caps == 0 and w.lower() in {"tech", "technology"}:
                continue                                              # 'Tech drop sends Datadog lower …'
            caps += 1
        elif w.lower().strip(".,") not in _PM_GENERIC:
            return False
    if not 1 <= caps <= 6:
        return False
    # 뒷부분: 전부 일반 낱말(숫자·% 표현 포함)
    for w in words(tail):
        lw = w.lower().strip(".,")
        if not lw or re.fullmatch(r"[\d.,%]+", lw) or lw in _PM_GENERIC or lw in _PM_DAYS:
            continue
        return False
    return True


_MONTHS = r"(?:January|February|March|April|May|June|July|August|September|October|November|December)"
_MONTHLY_RANKING_RE = re.compile(
    rf"\b{_MONTHS}(?:'s|\u2019s)\s+top\s+[\w&\s-]{{1,40}}?\s*(?:gainers|losers|decliners|performers)\b"
    rf"|\b(?:stock\s+|stocks\s+)?(?:gainers|losers|decliners|performers)\s+(?:in|for)\s+{_MONTHS}\b"
    r"|\bstocks\s+posted\s+the\s+(?:biggest|best|worst)\s+(?:one|1)-month\s+(?:gains|losses)\b",
    re.I,
)


# 연말·연간·월간 성과와 배당 성장으로 섹터 종목을 줄 세운 목록(2026-12-23 사용자 지시 — 직접 지운 13908·13991·
# 14203·14287 등과 같은 꼴). 복수 종목의 순위 표현이 있을 때만이라 단일 기업 기사는 남는다.
_RK_SECTOR = (r"(?:industrials?|tech(?:nology)?|IT|financials?|energy|(?:basic\s+)?materials|utilit(?:y|ies)|health\s?care"
              r"|biotech|consumer(?:\s+(?:discretionary|staples))?|communications?(?:\s+services)?|real\s+estate|REITs?"
              r"|semiconductors?|chip|software|(?:cyber)?security|restaurant|bank|retail|growth|value|dividend"
              r"|(?:large|mid|small)-cap)")
_SECTOR_RANKING_RES = tuple(re.compile(p, re.I) for p in (
    r"\bstand\s+out\s+for\s+dividend\s+(?:growth|yield|safety)\b",
    rf"\b{_RK_SECTOR}\s+stocks?\b.*\b(?:biggest|best|worst|top|weakest)\s+(?:winners|losers|performers|gainers|decliners)\b",
    rf"\b(?:best|worst|top)[- ]performing\s+(?:{_RK_SECTOR}\s+)?(?:stocks|REITs)\b",
    rf"\b{_RK_SECTOR}\s+stocks\s+(?:have\s+)?(?:outperformed|underperformed)\s+in\b",
    rf"\blead\s+{_RK_SECTOR}\s+stocks?(?:['’]\s+{_MONTHS})?\s+(?:winners|losers|gainers|gains|decliners)\b",
    r"\b(?:biggest|weakest|strongest|best|worst)\s+(?:[\w&’'-]+\s+){0,3}?(?:winners|losers|performers)\b"
    r".*\b(?:of|in|heading\s+into)\s+(?:20\d\d|year[- ]end)\b",
    rf"\bamong\s+{_MONTHS}['’]s\s+(?:biggest|best|worst|top)\b",
    rf"\b{_RK_SECTOR}\s+stocks\s+in\s+{_MONTHS}\s*:|\bstocks\s+surge\s+more\s+than\s+\d+%\s+in\s+{_MONTHS}\b",
    rf"\bgainer\s+among\s+{_RK_SECTOR}\s+in\s+{_MONTHS}\b",
    r"\bmomentum-rated\b|\bREITs\s+by\s+short\s+interest\b",
))


def is_sector_ranking(subject: str) -> bool:
    """연말·연간·월간 성과나 배당 성장으로 섹터 종목을 줄 세운 목록 기사인가 → 수집 제외."""
    s = subject or ""
    return any(rx.search(s) for rx in _SECTOR_RANKING_RES)


def is_monthly_ranking(subject: str) -> bool:
    """섹터별 한 달 등락률 상위 종목 순위 기사(SA 월간 정기물)인가 → 수집 제외.
    예: "October's top industrials gainers", "consumer staples stock gainers in October",
    "These ten financial stocks posted the biggest one-month losses". 분기 섹터 리뷰("sector slips in Q2
    as … leads gainers")와 주간 시황은 남긴다 — 월 이름·한 달 등락이 순위의 기준일 때만 판정."""
    return bool(_MONTHLY_RANKING_RE.search(subject or ""))


# SA 퀀트 등급 기사(2026-11-03 사용자 지시, 기사 10758 "Intel's Quant Rating plunges to 3.26 as weak Q4 outlook
# weighs on sentiment"): 단일 종목의 Quant Rating 상·하향과 뉴스에 곁들인 퀀트 순위('… top Quant list',
# 'rank on quant', 'Quant Holds')까지 — 지표스크린은 복수 종목 목록만 잡아 이것들이 빠졌다. SA 퀀트 용어가
# 제목에 있을 때만 판정하므로 quantum·Quanta·Quantinuum·'Quant giant Jane Street'·'Quant's QNT token'은 남는다.
_QUANT_RATING_RE = re.compile(
    r"\bquant[- ]rated\b"
    r"|\bQuant\s+(?:ratings?|rankings?|scores?|grades?|metrics|lists?|picks|snapshot|signals?|Holds?"
    r"|Strong\s+Buys?|Buys?|Sells?)\b"
    r"|\b(?:rank|ranks|ranked|ranking)\s+(?:on|by)\s+quant\b"
    r"|\b(?:longest|persistent)\s+Strong\s+(?:Buy|Sell)\b"
    # 2026-12-03 사용자 지시 'sa 13016 퀀트종목기사 다 날려'(SA Quant upgrades 주간 목록): SA 퀀트 등급·팩터 등급으로
    # 종목을 고르거나 줄 세운 기사 전부 — 퀀트 상·하향 목록, Strong Buy/Sell 유지 목록, 섹터별 저평가·밸류에이션·
    # 성장 등급 상위(top-rated·highest-rated) 목록, EPS 수정 순위. 'Burry … prefers undervalued stocks'처럼
    # 저평가가 목록 이름이 아닌 기사는 남긴다(undervalued는 제목 앞머리·숫자·tops/leads 뒤일 때만).
    r"|\b(?:SA|Seeking\s+Alpha)\s+Quant\b|\bquant\s+(?:upgrades?|downgrades?|movers|leaders|laggards)\b|^(?:[\w&-]+\s+){1,4}quant\s*:"
    r"|\b(?:sustain|sustains|held|hold|holds|keep|keeps|maintain|maintains|months-long|weeks-long)\s+Strong\s+(?:Buy|Sell)\s+ratings?\b"
    r"|\bstocks\s+(?:flashing|with)\s+(?:Strong\s+)?(?:Buy|Sell|Hold)\s+ratings?\b|\bstay\s+on\s+(?:Strong\s+)?(?:Buy|Sell|Hold)\s+rating\b"
    r"|(?:^(?:[A-Z0-9.]{1,10}:\s*)?|\b(?:tops?|leads?|ten|five|three|\d+)\s+)undervalued\s+(?:[\w&-]+\s+){0,3}stocks\b"
    r"|\bstocks\s+with\s+attractive\s+valuations\b|\bstand\s+out\s+(?:for|on)\s+(?:both\s+)?(?:attractive\s+)?(?:value|valuations?)\b"
    r"|\b(?:top|highest|lowest)-rated\s+(?:[\w&-]+\s+){0,4}(?:stocks?|names)\b|\bhighest-\s+and\s+lowest-rated\b"
    r"|\bhighest\s+Strong\s+(?:Buy|Sell)\s+ratings\b|\b(?:most|list\s+of)\s+undervalued\s+(?:[\w&-]+\s+){0,3}stocks\b"
    r"|\bvaluation\s+grades\b"
    r"|\btop\s+growth\s+stocks\b|\bwith\s+strong\s+ratings\b|\bEPS\s+revision\s+rankings\b",
    re.I,
)


def is_quant_rating_news(subject: str) -> bool:
    """SA 퀀트 등급·순위가 주제인 기사인가 → 수집 제외."""
    return bool(_QUANT_RATING_RE.search(subject or ""))


# 단순 애널리스트 리포트(2026-11-03 사용자 지시, 10818 'Lumentum upgraded as market reaction
# to Marvell deal appears overdone'): 증권사 등급 상·하향·목표가·등급 유지가 주제인 기사.
# 등급 문구 앞에(또는 ';'로 나뉜 다른 절에) 회사 고유 재료(실적·가이던스·계약·임상 등)가
# 있으면 남긴다 — 'Apple slides on Q3 results, guidance; GF Securities downgrades'.
# 등급 문구 뒤의 이유('on Marvell deal', 'after earnings miss')는 리포트 근거라 제외 대상이다.
# 신용·ESG 등급(Fitch·Moody's·MSCI)과 상품 'upgrade'(Ghost Bat drone)는 남는다.
_AR_RATING = (r"(?:Strong\s+Buy|Buy|Strong\s+Sell|Sell|Hold|Neutral|Outperform|Underperform|Overweight"
              r"|Underweight|Equal[-\s]?Weight|Market\s+Perform|Sector\s+Perform|Peer\s+Perform|Sector\s+Weight"
              r"|Accumulate|Reduce|In[-\s]Line)")
_AR_BROKER_RE = re.compile(
    r"\b(?:J\.?\s?P\.?\s?Morgan|JPMorgan|JPM|Morgan\s+Stanley|Goldman(?:\s+Sachs)?|BofA|Bank\s+of\s+America"
    r"|Citi(?:group)?|Wells\s+Fargo|WF|UBS|Barclays|Deutsche\s+Bank|Jefferies|Bernstein|Baird|Mizuho|Stifel"
    r"|Cantor(?:\s+Fitzgerald)?|KeyBanc|Needham|Piper\s+Sandler|Oppenheimer|Raymond\s+James|Truist|Evercore"
    r"|Wolfe(?:\s+Research)?|Guggenheim|HSBC|BNP(?:\s+Paribas)?|Seaport(?:\s+Research)?|Susquehanna"
    r"|Loop(?:\s+Capital)?|Northland|Rothschild|Redburn|Wedbush|Benchmark|Rosenblatt|BTIG|Macquarie|Nomura"
    r"|Melius|Argus|D\.?\s?A\.?\s+Davidson|Roth(?:\s+Capital)?|TD\s+Cowen|Cowen|Citizens(?:\s+JMP)?|JMP"
    r"|Craig[-\s]Hallum|Monness|Freedom(?:\s+Capital|\s+Broker)?|GLJ(?:\s+Research)?|Morningstar|CFRA|Erste"
    r"|Daiwa|Canaccord(?:\s+Genuity)?|William\s+Blair|Lake\s+Street|B\.\s?Riley|H\.?C\.?\s+Wainwright"
    r"|Ladenburg|New\s+Street|MoffettNathanson|BMO|RBC|Scotiabank|CIBC|Desjardins|Exane|Kepler|Berenberg"
    r"|Itau|Arete|Telsey|Stephens|Sidoti|GF(?:\s+Securities)?|China\s+Renaissance|StoneX|Capital\s+One"
    r"|FBN|FCM|Phill?ip(?:\s?Capital)?|Titan\s+Partners|Vertical\s+Research|CLSA|CICC|Haitong"
    r"|analysts?|Wall\s+Street(?:'s)?|on\s+SA)\b")
_AR_ACTION_RE = re.compile(
    r"\b(?:double[-\s]?)?(?:upgraded|downgraded)\b(?=\s*(?:to|at|by|as|on|amid|after|from|in|following|due|,|;|$|--|—))"
    r"|\b(?:raised|cut|lowered|lifted|moved|bumped|boosted|hiked|trimmed|reduced)\s+to\s+" + _AR_RATING + r"\b"
    r"|\bprice\s+targets?\b|\bPTs?\b|\btarget\s+price\b|\btargets\s+set\s+higher\b"
    r"|\b(?:EPS\s+)?estimates?\s+(?:cut|raised|lowered|lifted|boosted|trimmed|hiked)\s+(?:at|by)\b"
    r"|\breiterat\w*\s+(?:its\s+|an?\s+)?" + _AR_RATING + r"\b"
    r"|\bassigned\s+(?:an?\s+)?" + _AR_RATING + r"\s+rating\b"
    r"|\b(?:on|amid|after)\s+(?:an?\s+)?(?:rare\s+)?(?:upgrade|downgrade)s?\b"
    r"|\brating\s+(?:cut|upgrade|downgrade|changes)\b"
    r"|\banalyst\s+upgrades?\s*/\s*downgrades?\b"
    # 2026-12-23: '… all cut at Wells Fargo as', '… cut at Morgan Stanley', 'earns an upgrade'
    r"|\b(?:all\s+)?(?:cut|raised)\s+at\s+(?=[A-Z])|\bearns\s+an\s+upgrade\b")
# 등급 이름+rating(s), 등급 유지·변경 동사, upgrade/downgrade 낱말은 증권사·애널리스트가 함께 있을 때만.
_AR_WITH_BROKER_RE = re.compile(
    r"\b(?:" + _AR_RATING + r"|bull(?:ish)?|bear(?:ish)?|Top\s+Pick|high)['’]?\s+(?:equivalent\s+)?ratings?\b"
    r"|\b(?:keeps?|cuts?|lifts?|raises?|lowers?|shuffles?)\s+(?:[\w.'’&-]+\s+){0,3}?ratings?\b"
    r"|\b(?:double[-\s]?)?(?:upgrade|downgrade)s?\b", re.I)
_AR_CREDIT_RE = re.compile(r"\b(?:credit|ESG|issuer|Fitch|Moody['’]?s|MSCI|bonds?)\b", re.I)
_AR_MATERIAL_RE = re.compile(
    r"\b(?:Q[1-4]|[1-4]Q|results?|earnings|beats?|miss(?:es)?|guidance|forecasts?|outlook|reports?|posts?"
    r"|revenue|sales|EPS|contracts?|deal|acquir\w*|acquisition|merger|buyout|takeover|lawsuit|FDA|approval"
    r"|trials?|setback|launch\w*|unveil\w*|IPO|layoffs?|CEO|CFO|dividend|buyback|offering|bankruptcy|recall"
    r"|probe|investigation|tariffs?)\b", re.I)


def _analyst_action(clause: str):
    if _AR_CREDIT_RE.search(clause):
        return None
    m = _AR_ACTION_RE.search(clause)
    if m:
        return m
    m = _AR_WITH_BROKER_RE.search(clause)
    if m and _AR_BROKER_RE.search(clause):
        return m
    return None


def is_analyst_rating_news(subject: str) -> bool:
    """증권사 등급·목표가 변경이 주제인 단순 애널리스트 리포트 기사인가 → 수집 제외."""
    s = re.sub(r"^[A-Z0-9.\-, ]{1,30}:\s+", "", subject or "")
    found = False
    for clause in (c for c in re.split(r";\s*", s) if c.strip()):
        m = _analyst_action(clause)
        if m:
            found = True
            if _AR_MATERIAL_RE.search(clause[:m.start()]):
                return False
        elif _AR_MATERIAL_RE.search(clause):
            return False
    return found


# 증시 시황(2026-12-23 사용자 승인): 지수·시장 이름이 주어이고 등락이 서술어인 기사. 거래소 운영사 Nasdaq(NDAQ)의
# 기업 소식('Nasdaq ties up with BNY')과 화학회사 Dow(DOW)의 소식은 남긴다 — 그 태그가 붙으면 판정하지 않고,
# 'opens·adds·extends·gains'처럼 회사 행위로도 쓰는 동사는 등락 표현이 뒤따를 때만 본다.
_MARKET_RECAP_RE = re.compile(
    r"^(?!(?:NDAQ|DOW):)(?!(?:Nasdaq|Dow)\s.*\b(?:Q[1-4]|guidance|dividend)\b)(?:[A-Z.]+:\s*)?"
    r"(?:Nasdaq(?:[- ]100)?|Dow(?:\s+Jones)?|S&P\s*500|Wall\s+Street(?:\s+futures)?|U\.S\.\s+(?:stocks|equities)"
    r"|(?:Stock\s+index|Nasdaq)\s+futures|Europe(?:an)?(?:['’]s\s+STOXX|\s+(?:indexes|markets))|Taiwan\s+stocks),?\s+"
    r"(?:Dow\s+and\s+S&P\s+500\s+|Nasdaq\s+)?"
    r"(?:(?:adds?|extends?|opens?|gains?|closes?)\s+(?:[~+-]?\d|nearly|more\s+than|over|to\s+gains|losses|gains|its\s+(?:slide|rally)"
    r"|ground|higher|lower|mixed|flat|little|in\s+the\s+(?:red|green)|on\s+top|as\b|for\b|after\b|ahead\b)"
    r"|ends?|slides?|slips?|jumps?|rises?|falls?|drops?|advances?|registers|(?:is\s+|are\s+)?mixed"
    r"|turns\s+red|pushed|finish|tumbles?|slump|reverse|plunges|bleeds|on\s+track|rebounds?|rallies|climbs?"
    r"|declines?|nearly|tanks|sinks?|retreats?|struggles?)(?!\w)", re.I)


def is_market_recap(subject: str) -> bool:
    """지수·시장 전체의 장중·마감·주간 등락을 전하는 시황 기사인가 → 수집 제외."""
    return bool(_MARKET_RECAP_RE.search(subject or ""))


# 대형 방산업체의 1억 달러 미만 정부 계약(2026-12-23 사용자 승인): 매출에 견줘 작은 수주·계약 변경 공시.
# 작은 회사(Rocket Lab·Viasat·Redwire 등)에는 같은 금액도 큰 소식이라 업체를 한정하고, 1억 달러 이상 금액이
# 하나라도 있으면 남긴다.
_DEFENSE_PRIME_RE = re.compile(
    r"\b(?:Lockheed\s+Martin|Boeing|Northrop\s+Grumman|General\s+Dynamics|RTX|Raytheon|L3Harris|Huntington\s+Ingalls|HII"
    r"|GE\s+Aerospace|General\s+Electric|Honeywell|Leidos|BAE\s+Systems)\b", re.I)
_DEFENSE_AWARD_RE = re.compile(
    r"\b(?:contracts?|modifications?|orders?|awards?|awarded|deal)\b", re.I)
_DEFENSE_BUYER_RE = re.compile(
    r"\b(?:Navy|Army|Air\s+Force|Space\s+Force|Missile\s+Defense|Pentagon|DOD|Marine\s+Corps|F-\d+|B-\d+)\b", re.I)
_USD_RE = re.compile(r"\$(\d+(?:,\d{3})*(?:\.\d+)?)\s*(M|B|million|billion)\b", re.I)


def is_small_defense_contract(subject: str) -> bool:
    """대형 방산업체가 따낸 1억 달러 미만 군 계약 공시인가 → 수집 제외."""
    s = subject or ""
    amounts = [float(n.replace(",", "")) * (1000 if u[0] in "bB" else 1) for n, u in _USD_RE.findall(s)]
    return (bool(amounts) and max(amounts) < 100 and bool(_DEFENSE_PRIME_RE.search(s))
            and bool(_DEFENSE_AWARD_RE.search(s)) and bool(_DEFENSE_BUYER_RE.search(s)))


def excluded_reason(subject: str, ticker: str) -> str | None:
    """수집 제외 대상이면 사유 라벨, 아니면 None."""
    if is_preferred_dividend(subject, ticker):
        return '우선주배당'
    if is_roundup_news(subject):
        return '라운드업'
    if is_earnings_preview(subject):
        return '실적프리뷰'
    if is_fund_holdings_news(subject):
        return '펀드공시'
    if is_coverage_initiation(subject):
        return '커버리지개시'
    if is_etf_distribution(subject):
        return 'ETF배당'
    if is_price_streak_news(subject):
        return '주가연속'
    if is_indicator_screen(subject):
        return '지표스크린'
    if is_broker_pick_list(subject):
        return '추천목록'
    if is_movers_list(subject):
        return '등락목록'
    if is_monthly_ranking(subject):
        return '월간순위'
    if is_sector_ranking(subject):
        return '섹터순위'
    if is_simple_price_move(subject):
        return '주가등락'
    if is_market_recap(subject):
        return '증시시황'
    if is_small_defense_contract(subject):
        return '방산소액'
    if is_quant_rating_news(subject):
        return '퀀트등급'
    if is_analyst_rating_news(subject):
        return '애널리스트'
    return None
