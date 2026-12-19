# sa-news 작업 규칙

Seeking Alpha 속보 메일을 수집해 한국어로 요약하고 대시보드(8181)에 올리는 서비스다.
이 문서에는 **지금 지켜야 할 규칙**만 둔다. 도입 계기·소급 건수·백업 이름은 `docs/HISTORY.md`, 운영 절차는 `SKILL.md`·`deploy/DEPLOY.md`를 본다.

## 코드 배치 (2026-11-16 리팩토링)

| 파일 | 맡은 일 |
|---|---|
| `scripts/sa_collect.py` | 수집 흐름: 메일 읽기 → pending 적재 → seen 처리 |
| `collect_filters.py` | 수집 제외 규칙 전부(`is_*`, `excluded_reason`) |
| `scripts/extract_sa_urls.py` | himalaya 출력에서 기사 주소 추출 |
| `scripts/sa_summarize_claude.py` | 발행 흐름: 원문 → 요약 → 검증 → DB 발행 |
| `summary_contract.py` | 요약 계약: 지시문(`_PROMPT_TMPL`)·응답 검증(`validate`)·`_checked_summary` |
| `sa_llm.py` | Claude·Codex·Grok CLI와 Gemini API 호출기(실행·시간 초과·실패 기록은 `_guarded`·`_rc_failed` 공통) |
| `scripts/sa_publish.py` | 원문 받기(`parse`)를 별도 프로세스로 실행 |
| `sa_article_parser.py`, `sa_login_state.py` | SA 사이트 원문 받기(site 모드) |
| `grok_bridge.py`, `gdrive.py` | Grok Bot 원문 통로(grok 모드) |
| `db.py` | 연결, 기사 조회·검색, 읽음·삭제, 발행 대기열 |
| `db_schema.py` | 테이블·검색 색인 정의와 나중에 더한 열 |
| `summary_config.py` | 요약 슬롯 설정 |
| `company_table.py`, `foreign_tickers.py`, `ticker_names.py` | 티커 표·제목 보정·회사명 |
| `sa_url.py` | 기사 주소 다듬기(`strip_utm`) |
| `app.py` | FastAPI 엔드포인트 |
| `tools/` | 일회성 도구: 옛 HTML 대시보드 들여오기(`migrate.py`), 메일 시각 KST 소급(`backfill_email_time_kst.py`) |
| `static/app*.js` | 화면(아래 순서) |

- **규칙·열·화면 코드를 넣는 자리**: 수집 제외 규칙은 `collect_filters.py`, DB 열 추가는 `db_schema.add_missing_columns`(다른 모듈에서 `ALTER TABLE` 하지 않는다), 화면 코드는 해당 `app-*.js`.
- **화면 스크립트 순서**: `app-utils.js` → `app.js`(상태·공용) → `app-cards.js`(티커 표·카드) → `app-quote.js`(시세 팝오버) → `app-actions.js`(스와이프·읽음·삭제·토스트) → `app-feed.js`(목록·검색·무한 스크롤) → `app-settings.js`(글꼴·크기·모델) → `app-boot.js`. 전역 범위를 함께 쓰는 일반 스크립트라 읽는 순서가 실행 순서다. **`init()`이 든 `app-boot.js`는 반드시 마지막**이고, 파일을 더하면 `index.html`과 `tests/test_static_layout.py`의 순서 목록에 넣는다.
- **정적 파일 버전**: `app.root()`가 `/static/*.js`·`*.css` 주소에 mtime 버전을 패턴으로 붙인다. 캐시가 1년 고정(immutable)이므로 버전 없는 주소를 만들지 않는다. 프런트는 새로고침만으로 반영되고, `.py`를 고치면 `launchctl kickstart -k gui/$(id -u)/com.user.sa-dashboard`.
- **원문 받기는 별도 프로세스로 둔다**(`sa_summarize_claude.parse_article` → `sa_publish.py parse`). 시간 초과 때 브라우저까지 확실히 끊기 위한 장치다.
- 옛 설계·디버깅 메모(2026-05~08)는 `docs/archive/`에 있다 — 현재 구조와 다른 내용이 섞여 있어 규칙의 근거로 쓰지 않는다. **진입 파일·`tools/` 스크립트를 `--help`로 확인하지 않는다**(`backfill_email_time_kst.py` 등은 인자를 무시하고 실제로 돈다).
- **테스트**: `venv/bin/python -m pytest -q`, `node tests/test_app_utils.js`. 테스트는 이름을 가진 모듈을 직접 부르거나 patch한다(규칙은 `collect_filters`, 흐름은 `sa_collect`). 운영 DB를 건드리지 않는다 — `main()`·`app`을 부르는 테스트는 `db.init_db`를 막거나 `db.DB_PATH`를 임시 DB로 돌린다.
- 크론 진입점은 `~/.hermes/scripts/sa_{collect,publish,purge}.sh`이고 `deploy/hermes-scripts/`에 사본을 둔다. 둘을 함께 고친다.

## 수집 제외 규칙

메일 제목만 보고 판정한다(`collect_filters.excluded_reason`). 제외한 메일은 DB에 넣지 않고 읽음 처리만 한다.

- **규칙을 넣거나 넓힐 때**: 게시 중인 기사 제목 전체에 먼저 돌려 새로 걸리는 제목을 눈으로 확인하고, 걸린 게시 기사는 DB 백업 뒤 휴지통으로 옮기는 것까지 한 번에 한다.
- 일반 낱말 목록(`_PM_GENERIC` 등)을 늘릴 때도 같은 확인을 한다.

| 사유 | 제외하는 것 | 남기는 것 |
|---|---|---|
| 우선주배당 | 우선주 시리즈 배당 공시(`.PR.` 티커, Preferred 표지) | 보통주 배당 |
| 라운드업 | 주간 모음·스코어카드·갭핑 라운드업, 장 전·장 후 관심 종목 모음('4 stocks to watch on Wednesday:'·'Stocks to watch after hours:', 2026-12-03 sa 12992) | 특정 기업 기사, 'catalysts to watch with Meta'처럼 한 회사의 관전 포인트 |
| 실적프리뷰 | 실적 발표 예정·프리뷰 | 실적 결과, 꼬리 문구 'ahead of earnings' |
| 펀드공시 | 펀드·전략의 분기 보유 변경·수익률 | 사명이 Strategy인 MSTR |
| 커버리지개시 | 증권사 커버리지 개시 | 보험·통신망의 coverage |
| ETF배당 | ETF·펀드 분배 선언 | 기업·리츠 배당 |
| 주가연속 | 연속 상승·하락의 지속·종료만 전하는 기사 | 재료가 있는 기사 |
| 지표스크린 | 퀀트·지표 등급으로 종목을 나열한 목록(복수형 stocks·순위 표현, `lead list of …`, 앞머리가 '(형용사)(섹터) stocks with/that') | 단일 종목의 공매도·과매도 언급, 질문형 분석, 실적·섹터 뉴스에 곁들인 순위 |
| 추천목록 | 증권사 Buy 목록·best ideas·conviction·top picks 명단 | 등급 변경·커버리지 개시와 함께 나온 top picks, 단수 'top pick' |
| 등락목록 | 앞머리가 목록 이름인 자동 생성 등락 목록(Midday Pulse, `S&P 500 gainers:`) | 섹터·주간 시황의 'leads gainers' |
| 월간순위 | 월 이름·한 달 등락이 기준인 섹터별 상위 종목 순위 | 분기 섹터 리뷰, 주간 시황, 월간 지수 기사 |
| 주가등락 | 회사 고유 재료 없이 등락폭만 전하는 기사 | 재료 낱말이 하나라도 있는 기사(실적·가이던스·등급·자금조달·행사·제품·질문형) |
| 퀀트등급 | SA 퀀트 등급·순위가 주제(Quant Rating, top Quant list, Strong Buy streak). 2026-12-03 sa 13016 '퀀트종목기사 다 날려'로 확장: SA Quant 상·하향 목록, Strong Buy/Sell 유지 목록, 섹터별 저평가·밸류에이션·성장 등급 상위(top-rated·highest-rated) 목록, EPS 수정 순위 | quantum·Quanta·Quantinuum, 증권사 Strong Buy 상향 |
| 애널리스트 | 등급 상·하향, 목표가 변경, 등급 유지, 지수·자산배분 전략 | 아래 참고 |

- **주가등락은 화이트리스트 방식**이다: 등락 문구(동사+N%) 앞은 회사명과 일반 낱말, 뒤는 `_PM_GENERIC`뿐이어야 제외한다. 재료 낱말을 금지하는 블랙리스트 방식은 고유 재료를 계속 놓쳐서 버렸다. 2026-12-04 sa 13199~13208(업종 동반 하락 10건)로 동사 `loses`·`lost`와 일반 낱말 technology-sector·stocks·come·under·across·cool·pull을 더했다 — 게시 기사 11,357건에 돌려 새로 걸린 23건(전부 업종 시황 동반 등락)을 휴지통으로(백업 `sa_news.pricemove-backup-20261205010513.db`). 2026-12-18 사용자 지시 '단순 주가 등락뉴스는 수집제외'로 동사 `adds`와 대장·업종 동반 등락 낱말(alongside·market·rises·lifts·indexes·memory·EV·요일 이름 등)을 더했다 — 게시 기사 12,186건에 돌려 새로 걸린 69건(전부 재료 없는 등락)을 휴지통으로(백업 `sa_news.pricemove2-backup-20261218080030.db`). 'alongside FCC approval'·'alongside launch of'처럼 재료가 붙으면 남는다.
- **애널리스트 판정**: 제목을 `;`로 나눠 절마다 등급 문구를 찾는다. 등급 문구 **앞**이나 등급 없는 다른 절에 회사 고유 재료(`_AR_MATERIAL_RE`: 실적·가이던스·계약·인수·임상·FDA·출시 등)가 있으면 남기고, 등급 문구 **뒤**의 이유('on Marvell deal')는 리포트 근거라 제외한다. `upgrade/downgrade`·`Buy rating`은 증권사 이름(`_AR_BROKER_RE`)이 함께 있을 때만 인정한다 — 상품 업그레이드와 신용·ESG 등급은 남는다. 새 증권사 이름이 안 걸리면 `_AR_BROKER_RE`에 더한다. 등급 없이 견해만 전하는 기사는 범위 밖이다.

## 티커

- 제목 주체가 빠졌으면 포트폴리오 티커 목록과 별칭으로 보충한다(`foreign_tickers.missing_from_title`). ADR·현지 상장은 하나로 묶는다.
- 입국 비자 표기는 Visa Inc.(V)가 아니다(2026-11-30 sa 12766·9013): 제목의 `Visa` 뒤에 정책 낱말(curbs·bonds·program·rules·restrictions …)이 오거나 앞에 비자 종류(H-1B·student·work·tourist …)가 오면 보충하지 않는다(`foreign_tickers._VISA_POLICY_AFTER`·`_VISA_KIND_BEFORE`, 공용 칩 `company_chips.VISA_IMMIGRATION_RE`와 같은 목록).
- 리서치 출처와 비교 대상 언급은 주체 후보가 아니다. 모호한 짧은 별칭은 추론하지 않는다.
- 심볼·회사명 짝은 함께 다루고, DB·API의 문자열 형식은 그대로 둔다.
- 티커 소급은 요약·읽음·게시 상태·기사 시각을 보존하고 DB 백업부터 한다. `scripts/backfill_ticker_subjects.py --exclude id,…`로 사람이 뺀 건을 제외한다.
- **같은 회사 심볼 묶음과 칩 표시 표는 증류 기업 등록부가 정본이다**(`company_table.py`가 `~/.hermes/scripts/distill/company_registry.py`를 읽는다). 새 OTC·ADR 심볼은 등록부 그 회사의 `other_symbols`에 넣고 sa에 표를 다시 만들지 않는다. 등록부를 못 읽으면 `company_table.snapshot.json`, 그것도 없으면 빈 표로 돈다.
- 칩 이름은 그 상장의 `chip_label`, 없으면 회사 정규 이름이다. 아시아 상장(.KS·.T·.TW·.HK·.SS·.SZ)은 이름 배지로 보인다. 시세 조회 상장은 회사 `symbol`이 해외 상장이면 그것, 미국 심볼이면 첫 해외 상장이다.
- **sa에 남는 고유 규칙**: 바꿔 보일 OTC 목록 `company_table.FOREIGN_KEYS`, 칩을 더할 심볼 `EXTRA_KEYS`, 접미사 없는 코드 `BARE_CODES`, 제목 별칭 `foreign_tickers._COMPANIES`(대소문자 구분), 병합 방향 `db.TICKER_ALIASES`(GOOGL→GOOG, 한국 코드→OTC).
- **제목 앞 티커('ANT: …')는 SA가 팔로우 종목에 단 태그일 뿐이라 칩에 강제로 넣지 않는다**(2026-11-24 사용자 지시, sa 12497 유럽 시황의 ANT — 2026-10-08부터의 강제 병합 `merge_title_prefix`는 삭제). 모델은 메일 제목(앞 티커)을 보지 않고 SA 페이지 원문과 'SA 공식 태깅 후보'(제목 앞 티커도 여기 들어 있다)를 받으므로, 지시문 ticker 규칙에 '후보에 있다는 이유만으로 넣지 말고 실질 관련일 때만'을 적어 모델이 판단한다. **모델이 티커를 비우면 빈 값으로 저장한다**(`AttemptSuccess.ticker=""` — 예전엔 None으로 넘겨 1단계에 저장된 메일 제목 앞 티커가 남았다). 새 요약부터 적용, 지난 칩은 소급하지 않았다(12497만 재요약해 확인 — ANT 빠짐). 본문 회사명 언급으로 거르는 규칙은 시험 계산(31일 309칩 중 약 절반만 맞음 — 업종 기사 UNH·BAC 등을 잘못 뺌) 끝에 택하지 않았다.
- **숫자 종목코드 칩은 기업명으로 표기한다**(2330.TW → TSMC). `/api/filters`의 `home_names`를 `app-cards.js`의 `codeLabel`이 쓴다. 영문 티커는 그대로이고, 시세 조회·검색은 계속 코드로 한다.
- 포트폴리오 이름이 전부 대문자라 별칭이 안 생기는 회사(CXMT)는 `foreign_tickers._COMPANIES`에 직접 넣는다.
- **경영자 직함으로만 나오는 회사는 티커에서 뺀다**(2026-11-26 사용자 지시, sa 12666 Neuralink에 붙은 TSLA): 지시문 '또한 제외'에 'Tesla CEO Elon Musk가 이끄는 Neuralink' 꼴을 적었다(Haiku가 규칙을 별도 ⚠️ 줄로 두면 무시해 제외 목록 안에 넣음). 12666·7750(Boring Company의 SPCX)은 티커를 비웠다. 두 회사가 거래로 얽힌 기사(12562 SpaceX·Tesla 협상)는 그대로 둘 다 잡힌다.
- **제목에 자회사·브랜드가 나오면 모회사 티커를 보탠다**(2026-11-20 사용자 지시, sa 12163 Boston Dynamics → 현대차): 등록부 `brands`를 `company_table.brands()`가 {브랜드: 모회사 심볼}로 내려 주고 `foreign_tickers._brand_patterns`가 회사 별칭과 같은 규칙(제목 한정·대소문자 구분·오탐 가드)으로 맞춘다. 등록부 `word_lists`의 no_chip·ambiguous·title_exclude 이름(YouTube·WhatsApp·ESPN 등)과 두 회사가 같이 쓰는 이름은 뺀다. **본문은 보지 않는다**(비교·출처 언급 오탐 — 사용자가 1번만 선택). 모회사의 OTC 심볼이 등록부 `other_symbols`에 없으면 중복 칩이 생길 수 있다(8834는 그래서 소급에서 뺐다). 현대차 HYMLF·HYMTF는 2026-11-25 등록부에 넣고 `FOREIGN_KEYS`·`TICKER_ALIASES`(005380·005380.KS·HYMTF → HYMLF)에 더해, 칩이 '현대차'(시세 005380.KS)로 보인다(사용자 지시, sa 12587).
- **암호화폐 칩**(2026-11-24 사용자 지시, sa 12490): 원제나 모델 헤드라인에 비트코인·이더리움이 나오면 BTC·ETH 칩을 보탠다(`foreign_tickers._ASSET_CHIPS`·`supplement_asset_chips`, `summary_contract.validate`에서 회사 보충 뒤). 원제가 'COIN: … crypto …'처럼 코인 이름을 안 쓰는 일이 많아 헤드라인도 보지만 본문은 보지 않는다. 영문은 대소문자 구분(Bitcoin·bitcoin·BTC, Ethereum·ethereum·Ether·ETH), 한글은 '비트코인'·'이더리움'만 — 맨 '이더'는 '트레이더'·'레이더'에 걸린다. 칩이 'NONE'뿐이면 바꿔 넣는다. 심볼은 포트폴리오 crypto 종목이라 시세 팝오버(전광판)가 원화 시세로 열린다. 최근 31일 16건 소급(백업 `sa_news.crypto-backup-20261124184144.db`).
- **보유 종목 칩**(2026-12-01 사용자 지시 "티커칩 중에서 보유종목은 색상을 다르게"): 공용 `/reader-fonts/ui/held-chips.js`(정본 `~/projects/hermes-reader-fonts/ui/held-chips.js`, td·wm·sa·xw 공통)가 이 서비스의 `GET /api/held-tickers`(포트폴리오 8765 `/api/held-tickers` = 보유 수량>0 티커, 5분 캐시 프록시)를 한 번 받아 보유 종목 칩에 `.held`(보라 바탕·테두리·글자, 다크 모드 따로)를 붙인다. 나중에 그려지는 카드는 MutationObserver로 따라간다. 직접 보유만(ETF 속 종목은 아님), 못 받으면 아무것도 바꾸지 않는다.
- **칩에 논조색 없음**(2026-12-01 사용자 지시 "논조색상 필요없어"): 티커 배지는 `ticker-green/red/blue` 같은 색 클래스 없이 한 색(hermes-ui.css `.app-sa .ticker-badge`)이다. `ticker_color`는 카드 제목 왼쪽 막대(`--accent`)에만 쓴다.
- **금 칩**(2026-11-25 사용자 지시, sa 12595): 원제나 모델 헤드라인에 금이 나오면 GLD(SPDR Gold Shares — 포트폴리오에 금 현물이 없어 금 ETF로 시세를 연다) 칩을 보탠다. 암호화폐와 같은 표 `foreign_tickers._ASSET_CHIPS`·`supplement_asset_chips`. 영문 Gold·gold는 낱말 경계 + 회사 이름 가드(대문자 낱말 뒤 'Maple Gold'·'Barrick Gold', 회사 접미사 앞 'Gold Fields' 제외). 한글 '금'은 앞이 한글·영숫자가 아니고 뒤가 끝·공백·문장부호·조사·값·가격·ETF·선물·현물·시세일 때만('금리'·'금융'·'자금'·'현금'·'금요일' 제외). 90일 5,913건 시험에서 오탐은 Maple Gold 1건(가드로 해결), 90일 6건 소급(백업 `sa_news.gold-backup-20261125200237.db`). '디지털 골드'처럼 '골드'는 보지 않는다.
- **지수 칩**(유럽 2026-12-02 sa 12969, 대만 2026-12-07 sa 13272 사용자 지시): 원제나 모델 헤드라인이 그 시장 전체를 말하면 포트폴리오 지수 칩을 보탠다 — 유럽 증시·Stoxx 600 → `STOXX600`, Euro Stoxx 50 → `EUROSTOXX50`, Taiex·대만 증시·'Taiwan shares/stocks/benchmark'·같은 절의 'Taiwan … stock market' → `TAIWAN`(Taiwan Weighted). 금·암호화폐와 같은 표 `foreign_tickers._ASSET_CHIPS`. 맨 'Taiwan'(정치·투자·밀수 기사)과 지수 구성 변경(편입·제외)은 칩이 아니다. 칩 글자는 포트폴리오 심볼 그대로이고 시세 창은 포트폴리오 지수로 열린다. 대만은 전체 11,483건 시험에서 4건(487·11223·12256·13272) 모두 맞아 소급(백업 `sa_news.taiwan-backup-20261207115755.db`).
- **기업명 대문자는 원제를 따른다**(2026-12-02 사용자 지적, sa 12979 'argenx'): `summary_contract._follow_title_casing` — company_name 안의 전부 소문자인 낱말(`argenx`·`hynix`)이 원제에 첫 글자 대문자로 나오면 원제 표기로 바꾸고, 헤드라인·요점의 같은 낱말도 맞춘다. 원제도 소문자면(onsemi) 그대로, eBay처럼 섞인 낱말과 of·and·de 같은 이어 주는 말은 건드리지 않는다. Grok 재요약도 같은 `validate`를 지나서 다시 소문자로 돌아가지 않는다. 소급은 12979만(대상이던 19건, 대부분 SK hynix → SK Hynix는 그대로 둠).
- **`missing_from_title` 오탐 가드를 지우지 않는다**: Leonardo DRS, `X-class/-like` 복합어, `former`·`aboard` 앞말, ClearBridge 'OO Strategy', Mitsubishi 계열사, Eaton Fiber/Vance, Reliance Industries, Merck KGaA, 다른 Brookfield 상장사, 'for Airbus aircraft', BlackRock 발언·펀드 언급.

## 요약 모델

- 모델 목록·표시 이름·추론 단계는 공용 LLM 카탈로그(`~/projects/hermes-llm-log/llm_catalog.py`)에서 온다. 화면에 독립된 선택 목록을 만들지 않는다.
- **카탈로그는 부가 정보다 — 못 불러와도 요약이 멈추면 안 된다.** import는 `try/except Exception`으로 감싸고, 경로는 `sys.path.append`로 뒤에 붙인다. 모델 계열은 선택지 소속이 아니라 `llm_catalog.resolve()`의 provider → 모델 ID 접두어 순으로 판단한다(`summary_config.family`). 검증은 `tests/test_catalog_isolation.py`.
- 저장된 선택은 카탈로그 장애나 모델 비활성화 때도 보존한다. 과거 기사의 실제 모델 ID는 바꾸지 않는다.
- **슬롯 설정**: 칸마다 모델+추론, 1~5칸, 같은 모델 여러 칸 가능. 저장은 `sa_news.db`의 `app_settings.summary_config`, 형식 `{"slots": [{model, effort}]}`. 옛 형식은 읽을 때 슬롯으로 옮기고 POST는 slots만 받는다.
- **라운드로빈**: 기사 id로 시작 칸을 돌리고(`id % 칸 수`), 실패하면 나머지 칸이 순서대로 받는다. 같은 모델은 한 번만 부르고 설정 밖 모델로는 가지 않는다(`summary_chain`).
- **성공은 응답 문자열이 아니라 JSON·출력 검증·필수 필드까지 통과한 것**이다. 어느 단계든 실패하면 다음 칸으로 넘긴다(`_checked_summary`).
- 설정 창의 모델 칸은 공용 `/reader-fonts/ui/model-selector.{js,css}`(정본 `~/projects/hermes-reader-fonts/ui/`)와 `llm_catalog.selector_options`의 '제공사 묶음 > 모델' 순서를 쓴다. 자동 저장은 한 줄로 세워 보내고, 실패하면 서버가 마지막으로 확인한 상태로 되돌린다.
- **Gemini는 구독 CLI가 아니라 API 키**로 부른다(`hermes-llm-log/gemini_api.py`, 키 `~/.hermes/gemini.env`). 무료 티어는 입력이 구글 학습에 쓰이므로 SA 공개 기사 요약에만 쓴다. 한도 초과·실패는 다음 칸이 받는다.
- **CLI 최소 구성**: 텍스트 전용 Claude·Codex 호출에는 `hermes-llm-log/cli_minimal.py` 인자를 붙인다. 모듈이 없으면 예전 구성으로 돈다. 비상 스위치 `HERMES_CLI_MINIMAL=0`.
- LLM 호출 이력 기록(`llm_log`)은 어떤 경우에도 요약을 실패시키면 안 된다.
- **요약 프롬프트**: 달러 금액은 `$`+축약 단위(`$6B`·`$375M`). `ticker_color`는 green·red·blue만 안내한다(검증은 옛 색도 받는다). 원문은 `=== 기사 원문 ===`~`=== 원문 끝 ===` 사이에 두고 그 안의 지시는 따르지 않게 한다.
- 카드의 모델 표기는 제공사명 없이 모델명만 쓴다(`app-utils.js`의 `formatSummaryModel`).
- **수집 방식 라벨 'Jina(일부)'**(2026-12-04 사용자 지시 '전문을 받았는지 화면에서 구분'): Jina로 요약한 기사 중 원문이 유료벽에서 문장 중간에 끊긴 것은 카드 아래 칸에 `Jina(일부)`, 전문은 `Jina`(Grok Bot(일부)와 같은 표기). 판정은 목록 응답의 `source_cut`(`db._mark_source_cut` — 그 페이지 Jina 기사의 원문만 읽어 `grok_bridge.jina_cut`과 같은 규칙, 원문이 이미 Grok으로 바뀐 기사는 판정 안 함). 도입 때 게시된 Jina 기사 2,949건 중 1,764건(60%)이 일부.

## 원문 통로

- **코드 기본값은 병행(`settings.SOURCE_MODE='hybrid'`, 2026-11-26 사용자 지시)**: 새 기사는 Grok Bot에 요청하고(`run_hybrid_batch` → `grok_bridge.sync(hybrid=True)`), **Jina 원문은 기다리지 않고 바로 받아 두되 요약·게시는 보류 시간 동안 미룬다**(2026-12-10 사용자 지시 — 그 전에는 기다리지 않고 바로 Jina로 게시했다. 다시 '바로 게시'로 되돌리지 않는다. 같은 날 첫 판은 Jina 수집까지 미뤘다가 사용자 지시로 '수집은 바로, 게시만 보류'로 바꿨다). 보류 시간은 요청 시각(KST) 기준 **밤(20~07시대) 60분·낮(08~19시대) 160분**(`GROK_HOLD_NIGHT_MINUTES`·`GROK_HOLD_DAY_MINUTES`, env `SA_GROK_HOLD_*_MINUTES`, 0이면 보류 없음 — 12-06~10 응답 284건 분포를 보고 사용자가 정한 값: 밤은 전부 60분 안, 낮은 전부 160분 안). 보류 중에는 `fetch_source`가 원문과 SA 공식 태깅 티커(`articles.source_tickers`)만 저장하고 LLM은 부르지 않는다(Jina 전문·일부 모두 기다린다). 그 안에 **Grok 전문(full)이 오면 그 원문으로** 요약·게시하고, Grok도 일부만 받았으면(final partial) 받아 둔 Jina가 끊겼을 때만 Grok 것으로 바꾼다(`_grok_worth`). Grok이 최종 실패·기준 미달을 알리거나 보류 시간이 지나면 **받아 둔 Jina 원문으로**(SA 재접속 없이, 공식 티커 후보 포함) 요약·게시한다(`grok_bridge.held_ids` — 결과 수집 뒤에 판정하므로 보류가 끝나는 실행에 도착한 결과는 Grok 것을 쓴다). 보류 중 Jina 수집이 실패하면 기존 재시도 간격으로 다시 받고, 요청을 못 올린 기사(드라이브 장애·SA 링크 아님)는 보류하지 않는다. 저장 원문으로 요약할 때는 Grok 원문이어도 받아 둔 공식 티커 후보를 같이 넘긴다. **게시 뒤에도** Grok 결과가 **요청 뒤 `GROK_HYBRID_WAIT_HOURS`(24시간 — 2026-12-04 사용자 지시, 그 전 11-26 12시간. env `SA_GROK_HYBRID_WAIT_HOURS`) 안에** 오면 Jina가 못 준 기사만 Grok 원문으로 바꿔 다시 요약한다(`collect_updates` → `update_rows`): Jina 실패·미수집(pending·failed), Jina 아닌 짧은 경로(SA API 미리보기 등), **유료벽에서 문장 중간에 끊긴 Jina 본문**(`jina_cut` — 본문(공유 버튼·'## Recommended For You' 앞, 뉴스레터 홍보 블록 제외) 마지막 줄이 문장부호로 끝나지 않음 — 11-17~25 Jina 753건 중 537건(71%), 비로그인에는 대개 첫 불릿 한두 개만 보인다). Jina가 전문을 받은 기사는 원문이 Grok의 바꿔 쓴 본문보다 나아 그대로 둔다(`grok_status`만 기록). **그 전에 final 결과(full, 또는 final=true인 partial·failed)가 오면 바로 종결**(`grok_status`=full·partial·failed — 다시 보지 않음), final=false면 `waiting`으로 Grok 재시도를 기다린다. 24시간이 지나면 `grok_status='timeout'`. (12-04 경위: 12-03 밤 Grok 실행 공백 뒤 결과가 요청 13~19시간 뒤에 와 12시간 대기로 이틀간 0건 반영 — 24시간으로 늘리고, 드라이브에 남은 늦은 결과 144건을 한 번 다시 읽어 117건을 Grok 원문으로 갈아 끼웠다(21건 Jina 전문 유지·6건 기준 미달), 24시간 안 요청 30건은 대기로 되돌림. 백업 `sa_news.pre-grok24h-20261204204017.db`.) Grok 쪽 실패·시간 초과는 기사를 실패 처리하지 않는다. 갱신 요약은 Jina 배치와 별도로 한 번에 최대 `--batch`건, **갱신돼도 읽음 상태는 그대로 둔다**(2026-12-02 사용자 지시 — 11-26의 '갱신되면 다시 안읽음'은 폐지, 다시 넣지 않는다). 요약 기준에 못 미친 원문은 갱신 대상에서 뺀다. **대기 줄('원문 대기 N건 (마지막 …) · 요약 대기 M건')은 병행 모드에서도 보인다**(2026-11-26 사용자 지시): 원문 대기 = `grok_status` requested·waiting인 기사(게시 여부 무관), 요약 대기 = `update_rows` 건수.
- **Grok Bot 실행 시각**(Grok 측 문서 드라이브 `SA Grok/SA_처리방식.md`, 2026-11-26): KST 20:00~07:30 매시 정각·30분, 낮 08~18시 2시간 간격(08·10·12·14·16·18시, 11-26 09:23 개정). 1회 최대 10건·기사 간 75~90초, 끊긴 본문은 다음 실행에서 재시도(3회째 종결), 차단되면 배치 중단 후 60분 쉼, results 파일은 5일 보관. sa-publish(10·30·50분)는 밤엔 Grok 실행이 끝난 뒤 다음 차례에 결과를 줍고, 낮엔 2시간에 한 번이라 결과가 최대 2시간 넘게 늦다(병행 대기 24시간 안). Grok 실행 시각이 바뀌면 게시 보류 시간(밤 60분·낮 160분)과 밤·낮 경계(`grok_bridge.hold_minutes`)도 같이 본다.
- 다른 값: `grok` = SA 사이트에 접속하지 않고 Grok 원문으로만 요약(2026-10-11~11-25 기본, 대기 48시간 뒤 실패 처리), `site` = 직접 수집만. 바꿀 때는 진입점 `~/.hermes/scripts/sa_publish.sh`에 `export SA_SOURCE_MODE=…`, 대기 줄까지 맞추려면 대시보드 plist `EnvironmentVariables`에도(plist 값은 `kickstart`로 안 읽히니 `launchctl bootout`→`bootstrap`).
- **크론 시각**(2026-11-25 사용자 지시): 메일 수집 hermes `sa-collect`(b706d2818127, `sa_collect.sh`)는 **매시 0·20·40분**(이전 0·30분), 요약 게시 `sa-publish`(ba4f399d5e5c, no-agent `sa_publish.sh`)는 **매시 10·30·50분**(이전 10·40분) — 수집 10분 뒤 게시. 바꿀 때는 `hermes cron edit <id> --schedule "…"`.
- 경위: 2026-10-20~11-25 Grok Bot 장애로 진입점에 `site`를 넣어 직접 수집했고 11-25 복구를 확인해 grok으로 되돌렸다. 11-26 Grok이 다시 처리 불가가 되자 site로 바꿨다가 같은 날 병행(hybrid)을 기본값으로 만들고 진입점·plist의 임시 값을 지웠다. 직접 수집은 유료벽 기사에서 앞 두세 문단에서 잘린다.
- **curl_cffi 지문은 버전을 고정하지 않는다**(2026-11-18): `sa_article_parser.CFFI_IMPERSONATE`(기본 `chrome`, env `SA_CFFI_IMPERSONATE`) — 설치된 curl_cffi의 최신 별칭. 순번은 `chrome → safari → firefox`, User-Agent는 지문과 맞게 curl_cffi가 채운다. 옛 고정값 `safari17_2`는 curl_cffi 0.15에서 지원이 빠져 매번 오류였고, wm은 Akamai가 `chrome131`을 막아 IR 49곳이 동시에 0건이 됐다(2026-11-17).
- **SA 로그인 수집은 기본 끔**(`SA_USE_LOGIN=0`): 로그인 쿠키를 붙인 자동 수집이 봇으로 판정돼 유료 계정 정지 위험이 있다. 비로그인 경로만 쓰고 품질 기준은 미리보기용(`DEGRADED_MIN_CHARS` 200자)이다. 로그인 경로 테스트는 `USE_LOGIN_SESSION=True`로 명시한다.
- **SA 원문은 영문으로 고정**한다: `load_sa_cookies`가 `user_locale=en`, Playwright `locale="en-US"`, API `Accept-Language: en-US`.
- SA 봇 차단(PerimeterX)은 우회하지 않는다. 풀릴 때까지 기다리거나 사용자가 `scripts/sa_refresh_login.py`로 직접 통과한다. 차단 감지 쿨다운 장치는 넣지 않는다(넣었다가 사용자 지시로 되돌렸다). 기사 간격은 25초.
- **Grok 통로**(`grok_bridge.py`): 구글 드라이브 `SA Grok` 폴더에 `requests/req_<시각>.json`을 올리고 `results/sa_<news_id>.json`을 읽는다. 토큰 `~/.hermes/gdrive_token.json`, 폴더 id는 `.grok_bridge_state.json`.
- **2026-12-08부터 Grok Bot은 SA 기사 전문(영문 원문)을 `body`로 넘긴다**(사용자 통보). 그 전(2026-10-11~12-07)에는 저작권·약관 때문에 전문 대신 한국어로 자세히 옮긴 글이었다 — 옛 `grok` 원문은 한국어이고, 포트폴리오 배당 반영(`hermes-portfolio/portfolio_core/sa_dividends`)은 두 꼴을 모두 읽는다. sa는 title·subtitle·body를 원문 자리(`source_text`, method `grok`/`grok_partial`)에 넣고 기존 요약 파이프라인이 헤드라인·요약·티커를 만든다. **Grok full 원문(method `grok`)은 길이 기준(익명 200자·로그인 700자)을 적용하지 않고 `GROK_FULL_MIN_CHARS`(100자)만 본다**(2026-11-25, `db.source_quality_ok`의 method 인자) — 배당 선언·실적 속보는 SA 기사 자체가 두세 줄이라, 예전엔 '저장된 본문 없음 또는 품질 미달'로 5회 실패해 끝났다(10월 9건, 11-25 Deere 12603). `grok_partial`은 기존 기준 그대로. 기준에 못 미치는 Grok 원문(유료 기사라 앞부분만 온 final partial 등)은 **결과를 받을 때 바로 실패 처리**한다(`grok_bridge.collect_results`, 사유 'Grok 유료 기사 앞부분만(N자, 요약 기준 미달)' — Grok reason에 premium이 없으면 'Grok 본문 일부만(…)' — 원문은 남김). 예전엔 요약 대기로 넘겨 같은 원문으로 5번 재시도하며 매 실행이 오류로 찍혔다(sa 12601).
- **판정**: 결과에 `final`이 있으면 그것만 본다 — true면 partial도 읽은 만큼 요약하고 failed는 실패 처리, false면 기다린다(`_is_final`). `final`이 없는 옛 형식은 3회차 규칙. 요청 후 `GROK_TIMEOUT_HOURS`(48) 무응답이면 failed. 같은 이름이 둘이면 최신 modifiedTime.
- 결과 JSON 원본은 `articles.grok_result_json`에 남긴다(Grok이 5일 뒤 드라이브에서 지운다). 요청 파일은 7일 뒤 sa가 지운다. 수동 `--id` 재처리도 grok 모드에서는 저장 원문만 쓴다.

## 화면

- **공용 UI 5종은 `~/projects/hermes-reader-fonts/ui/` 단일 정본을 `/reader-fonts/ui/`(mtime `?v=` 스탬핑)로 로드한다**(2026-12-05 통합 — `static/`에 사본을 다시 두지 않는다): `hermes-theme.{js,css}`, `model-selector.{js,css}`, `held-chips.js`. (`hermes-ui.css`·`term-tips.{js,css}`는 별도 유지.)
- 색상 모드: 선택값은 localStorage `hermes-theme`, 실제 색은 `<html data-theme>`로만 건다. 다크 보정은 `:root[data-theme="dark"]` 절에 둔다. 스크립트는 `<head>`에서 defer 없이 불러 깜빡임을 막는다.
- **상단은 2줄**: 1줄 = 타이틀 + [설정][색상 모드][휴지통], 2줄 = 검색어 + 검색·정렬 방향·초기화·미읽음(눈 아이콘 안에 건수). 정렬 기준은 이메일 시간 고정이다. 결과 건수 줄(`#stats`)과 대기·실패 건수는 2026-11-25 사용자 지시로 삭제했다(목록 응답 `queue`에는 `unread`와 `grok`만 있다). **Grok 대기 줄**(2026-11-25 사용자 지시): Grok Bot 모드면 검색줄과 카드 사이에 `원문 대기 N건 (마지막 MM-DD HH:MM) · 요약 대기 M건`을 한 줄로 보인다(`#grok-wait`, `renderQueue`). 건수 숫자는 티커 칩 모양(`.ticker-badge`), 괄호 시각은 대기 중 기사의 마지막(가장 최근) 요청 시각이다. N = pending 중 요청을 올렸고(`grok_requested_at`) 아직 원문이 안 들어온(`source_method`가 grok·grok_partial 아님) 기사, M = 원문이 들어와 요약을 기다리는 기사(`grok_bridge.ready_rows`와 같은 조건). 목록 응답 `queue.grok`(`db.query_articles`)에서 오며 목록을 다시 받을 때 갱신된다. 휴지통 보기에서는 숨긴다. 티커 선택 버튼·모달은 없다(검색어로 찾는다). 모바일(≤680px)은 아이콘만.
- 상단은 스크롤해도 고정된다(`.hermes-gnb`). 조상에 `overflow-x: hidden`을 두면 sticky가 깨지므로 `clip`을 쓴다. z-index(40)는 모달보다 낮게 둔다.
- 요약 글꼴·글자 크기는 설정 창 안에 있다. 글꼴 목록은 공용 `hermes-reader-fonts/fonts.js`가 정본이다. 글자 크기는 12~17(기본 13), localStorage `saReaderSize` → body `--reader-scale`, 요약 본문만 바뀐다.
- **안읽음 표시는 제목 앞 작은 점**이다(wm·sa·td 통일). 좌측 세로줄·캡슐 바·inset 줄 강조를 다시 넣지 않는다.
- **보기 방식 전환**(2026-11-18 사용자 지시, PC 전용 — wm과 같은 방식): 검색줄 끝 `#view-toggle`이 카드 ↔ 리스트를 바꾸고 localStorage `saViewMode`에 기억한다. 리스트는 같은 카드 DOM을 CSS(`.view-list`, ≥681px, `app.css`)로 한 줄(제목 | 티커 | ID·시각+버튼)로 편 것이라 읽음·삭제·시세 팝오버가 그대로 동작한다. 제목 외의 열은 폭을 고정하고, 901px 미만은 티커 열을 숨긴다. **sa는 요약 팝업이 없어서 줄을 누르면 그 자리에서 요약이 펼쳐진다**(`.expanded`, 버튼·링크·칩 클릭과 글자 선택은 제외, 펼쳐도 읽음 처리는 하지 않는다). 모바일(≤680px)은 버튼이 없고 항상 카드다. **한 페이지 건수는 카드 15·PC 리스트 25**(2026-11-18 사용자 지시, `app.js`의 `pageSize()`) — 전환하면 지금 보던 첫 기사가 든 페이지로 다시 받고, 주소의 offset도 페이지 경계에 맞춘다.
- **용어 툴팁**(2026-11-18 사용자 지시 — yt·wm처럼 본문에 각주를 넣지 않고 td 인명 소개처럼 툴팁으로): 카드 요약(`.card-details`) 속 용어에 인명과 같은 회색 점선 밑줄(2026-11-26 사용자 지시로 파란 윗첨자 *에서 통일), 누르면 뜻풀이 창. 뜻풀이는 공용 용어집 `hermes-llm-log/term_glossary.py`(DB `~/.hermes/data/term_glossary.db`) — yt·wm 요약 각주를 30분마다 모은 것 + 이 서비스 새 글에서 LLM(Haiku 5.5)으로 뽑아 그 글에만 붙이는 용어이고 규칙·제외는 그 저장소 AGENTS.md가 정본이다. 화면은 `static/term-tips.{js,css}` — **td와 글자 단위로 같은 파일**(`tests/test_static_layout.py`가 대조). `#cards`를 MutationObserver로 지켜 새 카드만 `/api/terms?ids=`로 묻는다. 창의 ✕는 `POST /api/terms/excluded {key, excluded}` → td·yt·wm에서도 같이 빠진다.
- **한글 표기를 고른 인물은 카드에서 한글로**(2026-12-13 사용자 지시 'wm·sa에도 한글 표기'): yt·td 인명 소개 창에서 고른 인물(공용 `persons.prefer_korean`)을 `/`가 `name_resolver.korean_names()`로 `window.SA_KO_NAMES`에 넣고(`index.html`의 `/*KO_NAMES*/[]` 자리), `renderCard`가 요약 줄을 `koNames`(app-utils.js)로 바꾼다. 제목·DB 원문은 그대로. 낱말 안·주소·해시태그는 두고, 한 낱말 표기(성)는 앞에 다른 로마자 낱말이 붙으면(Melania Trump), 어떤 표기든 뒤에 대문자 낱말·Jr가 이어지면(Trump Media·Trump Jr.·Trump Accounts) 두는 `_koNameOk` 규칙은 yt·td·wm·sa가 같다. sa에는 인명 소개(밑줄·창)는 없다.
- **용어 제외는 네 서비스 공통**(2026-12-02 사용자 지시): 툴팁 ✕뿐 아니라 yt·wm에서 뺀 용어, 뺀 용어의 다른 표기(한글·영문·풀네임), 풀이 문장만 다른 같은 뜻도 빠진다. 같은 표기의 다른 뜻은 로컬 모델 판정 뒤 다시 보인다(판정 전에는 빠져 있다). 규칙·판정은 전부 `~/projects/hermes-llm-log/term_glossary.py`(AGENTS.md '제외는 한 곳에서')에 있고 이 저장소에는 코드가 없다.
- **카드 번호는 DB 기사 ID(`articles.id`)**이고 클릭하면 `sa 1234` 형식으로 복사한다. 2026-10-08 이전에 사용자가 말한 번호는 메일 ID(`email_id`)일 수 있다.
- 안읽음만 보기에서 읽음 처리로 카드가 사라지면 '되돌리기' 토스트를 6초 띄운다(삭제 되돌리기와 같은 `showToast`).
- **미읽음 버튼 길게 누르기(600ms) = 모두 읽음**(2026-12-19 사용자 지시): 확인창(건수 표시)을 거쳐 게시 중인 안읽음 전부를 읽음으로 바꾼다(`POST /api/articles/read-all` → `db.mark_all_read`). 범위는 배지 숫자와 같고 검색어와 무관하다. 바뀐 id로 '되돌리기' 토스트 6초(`POST /api/articles/unread-batch`). 짧게 누르면 지금처럼 필터 토글이고, 휴지통 보기에서는 길게 눌러도 동작하지 않는다.
- **팝업이 열려 있는 동안 뒤 화면 스크롤을 막되 화면 배치는 건드리지 않는다**: 스크롤 입력만 막는다. body를 고정하거나 `overflow: hidden`을 걸면 상단 고정 영역이 사라진다.
- **모바일 무한 스크롤**(≤640px): 목록 끝이 화면 아래 600px 안에 들어오면 다음 15건을 붙인다. 다음 시작 위치는 화면의 카드 수, 겹친 카드는 `data-id`로 거르고, 검색·필터가 바뀌면 `_feed.seq`로 늦은 응답을 버린다. PC는 페이지 버튼.
- **안드로이드 크롬**: `.swipe-row { touch-action: pan-y }`와 `touchcancel` 복귀를 유지한다. 모바일(≤480px) 토스트는 `left/right: 14px` 고정, 숨김은 아래로 내리기만 한다.
- **시세 팝오버**(wm·sa·td·xw 같은 함수 `renderQuoteStats`): `RSI 일·주·월`, `BB 일·주·월`을 각각 한 줄, 등락은 `1W`·`1M`만. 값은 포트폴리오 `/api/chart`의 `quote_stats`를 `quote_service.get_price_quote`가 그대로 옮긴다. BB 음수는 `−`(U+2212)로 쓴다. 값이 없으면 줄을 숨긴다.
