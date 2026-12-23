import contextlib
import io
import unittest
from unittest.mock import patch

from scripts import sa_collect
import collect_filters


class PreferredDividendFilterTests(unittest.TestCase):
    def test_preferred_dividend_news_is_filtered(self):
        cases = [
            ("BAC.PR.S", "BAC: Bank of America Corporation 4.750% DP PFD SS declares $0.2968 dividend"),
            ("BAC", "BAC: Bank of America Corporation Deposit Shs Perp Pfd Shs Series E declares $0.2723 dividend"),
            ("BML.PR.G", "BAC: Bank of America Deposit shs Repr 1/1200th Fltg Rate Non-Cum Pfd Shs Series 1 declares $0.29 dividend"),
            ("BAC.PR.B", "BAC: Bank of America Corporation 6 NCUM PFD SR GG declares $0.375 dividend"),
        ]
        for ticker, subject in cases:
            self.assertTrue(
                collect_filters.is_preferred_dividend(subject, ticker),
                msg=f"should filter: {subject}",
            )

    def test_common_and_nondividend_news_are_kept(self):
        keep = [
            ("AAPL", "AAPL: Apple Inc. declares $0.25 dividend"),        # 일반주 배당
            ("KO", "KO: Coca-Cola declares $0.485 dividend"),
            ("TSLA", "TSLA: Tesla unveils new Model Y refresh"),          # 비배당
            ("RMS.PA", "RMS.PA: Hermes reports Q2 sales beat"),          # .PA(파리)는 우선주 아님
            ("MSFT", "MSFT: Microsoft raises quarterly dividend by 10%"),
        ]
        for ticker, subject in keep:
            self.assertFalse(
                collect_filters.is_preferred_dividend(subject, ticker),
                msg=f"should keep: {subject}",
            )


class EarningsPreviewFilterTests(unittest.TestCase):
    def test_earnings_preview_is_filtered(self):
        drop = [
            "PYPL: PayPal's Q2 earnings estimated to be hit on lower margin despite rise in payment volume",
            "HLT: Hilton Worldwide Q2 2026 Earnings Preview",
            "INTC: Intel earnings setup: Options market prices in double-digit move",
            "DECK: Here are the major earnings after the close Thursday",
            "AXP: All eyes on American Express Q2 earnings: Will card spending offset rising costs?",
            "INTC: Intel is on the radar; what will be said in its upcoming earnings call?",
            "Ford heads into Q2 earnings after double-digit sales decline",
            "TSLA: Tesla enters earnings with shorts piling in, technicals weakening: S3 Partners",
            "GOOGL: Alphabet may move 5.4% on earnings report",
            "Mastercard, Visa earnings to shed light on consumer spending this week",
        ]
        for subject in drop:
            self.assertTrue(collect_filters.is_earnings_preview(subject), msg=f"should filter: {subject}")

    def test_actual_earnings_results_are_kept(self):
        keep = [
            "VZ: Verizon holds near flat after Q2 earnings beat and guidance boost",
            "LMT: Lockheed Martin raises 2026 outlook after Q2 earnings beat, shares climb",
            "Tenet Healthcare surges on Q2 earnings beat, lifts full-year guidance",
            # 'ahead of earnings'는 실제 뉴스의 꼬리 문구 → 유지해야 함
            "TSLA: Tesla adds Orlando and Tampa to robotaxi service network ahead of earnings",
            "STX: Seagate, Western Digital in focus as Wedbush ups price targets ahead of earnings",
            "GOOGL: Earnings scorecard: Communication sector sees 4 of 6 stocks top EPS estimates",
        ]
        for subject in keep:
            self.assertFalse(collect_filters.is_earnings_preview(subject), msg=f"should keep: {subject}")


class FundHoldingsFilterTests(unittest.TestCase):
    def test_fund_disclosure_is_filtered(self):
        drop = [
            "ADBE: Polaris Global Equity Composite adds new holdings, exits multiple positions in Q2",
            "ClearBridge ESG Strategy adds SpaceX, AMD, and Micron; exits Roblox, AbbVie",
            "Parnassus Value Equity Fund adds KO; exits BIO",
            "HESAY: Wedgewood Partners adds Hermès, exits Tractor Supply, Zoetis in Q2",
            "NKE: Fundsmith adds AppLovin, TSMC, Uber; exits Nike, LVMH among 1H moves",
            "ECHO: The Nightview Fund exits Meta, Shopify; buys Las Vegas Sands and MGM in Q2",
        ]
        for subject in drop:
            self.assertTrue(collect_filters.is_fund_holdings_news(subject), msg=f"should filter: {subject}")

    def test_company_and_market_news_are_kept(self):
        keep = [
            # 사명이 'Strategy'인 MSTR — 실제 기업 뉴스
            "MSTR: Strategy didn't buy or sell any bitcoin last week",
            "BX: Blackstone, Wellington, Vanguard alliance launch two investment funds",
            "SOXX: Hedge funds dump U.S. tech stocks at record clip - Goldman",
            "GS: Goldman Sachs private credit fund gets redemption requests of 3.24% in Q2",
            "ANTHRO: Abu Dhabi-based AI investment firm MGX raises $49B for its Fund I",
        ]
        for subject in keep:
            self.assertFalse(collect_filters.is_fund_holdings_news(subject), msg=f"should keep: {subject}")


class CoverageInitiationFilterTests(unittest.TestCase):
    def test_coverage_initiation_is_filtered(self):
        drop = [
            "CRWD: CrowdStrike in focus as Loop Capital starts coverage with Buy rating",
            "Rigetti, IonQ, D-Wave Quantum in focus as Benchmark starts coverage",
            "ARM: Arteris receives Outperform rating as Oppenheimer initiates coverage",
            "VRT: Vertiv rated Outperform in new coverage at Baird on data center demand",
            "BWXT: BWX Technologies initiated Overweight at J.P. Morgan",
            "CRWV: CoreWeave, Nebius initiated with Outperform ratings at Baird",
            "TSLA: Tesla initiated at Market Perform on concerns over near-term AI",
            "SPCX: SpaceX sinks despite flurry of bullish analyst initiations",
        ]
        for subject in drop:
            self.assertTrue(collect_filters.is_coverage_initiation(subject), msg=f"should filter: {subject}")

    def test_other_coverage_and_initiates_are_kept(self):
        keep = [
            # 보험·의약품 급여, 통신망 커버리지
            "LLY: Cigna reportedly dropping GLP-1 obesity drug coverage for its own employees",
            "CVS Health reintroduces coverage for Lilly's Zepbound",
            "UNH: Guardant Health rises following UnitedHealth coverage of Shield test",
            "AT&T reaffirms profit targets, goal of 60M fiber internet coverage by 2030",
            # 기업 행위로서의 initiates / initiatives
            "BSX: Boston Scientific initiates new restructuring plan",
            "INTC: Intel initiates new round of layoffs centering on its data center group",
            "AAPL: India commits about $20B for chip, smartphone initiatives",
            # 등급 변경·목표주가는 유지
            "AT&T upgraded by Wolfe Research as improving fundamentals outweigh competitive risks",
            "STX: Seagate, Western Digital in focus as Wedbush ups price targets",
        ]
        for subject in keep:
            self.assertFalse(collect_filters.is_coverage_initiation(subject), msg=f"should keep: {subject}")


class EtfDistributionFilterTests(unittest.TestCase):
    def test_etf_payout_is_filtered(self):
        drop = [
            "Palantir (PLTR) Yield Shares Purpose ETF declares $0.50 dividend",
            "META (META) Yield Shares Purpose ETF declares $0.35 dividend",
            "Tesla (TSLA) Yield Shares Purpose ETF - ETF Units declares $0.50 dividend",
            "Purpose SpaceX (SPCX) Yield Shares ETF declares $0.50 dividend",
            "SOXX: iShares PHLX Semiconductor ETF declares quarterly distribution of $0.19",
            "SCHD: Schwab U.S. Dividend Equity ETF declares quarterly distribution of $0.26",
            "QLD: ProShares Ultra QQQ declares quarterly distribution of $0.0607",
        ]
        for subject in drop:
            self.assertTrue(collect_filters.is_etf_distribution(subject), msg=f"should filter: {subject}")

    def test_company_payouts_and_offerings_are_kept(self):
        keep = [
            # 개별 기업 배당
            "NOC: Northrop Grumman declares $2.47 dividend",
            "AAPL: Apple Inc. declares $0.25 dividend",
            "Realty Income declares $0.271 dividend",
            # 리츠 — 이름에 Trust가 있어도 실제 기업
            "DLR: Digital Realty Trust declares $1.22 dividend",
            # 유상증자(ATM) — 'distribution'이지만 declares가 아님
            "RKLB: Rocket Lab enters up to $1.94B equity distribution pact",
            "Joby Aviation enters up to $750M equity distribution pact",
            # 사업상 유통망
            "CVX: Chevron boosts North American base oils distribution network in deals",
            "AAPL: Apple to change iOS app distribution and payments in Brazil",
        ]
        for subject in keep:
            self.assertFalse(collect_filters.is_etf_distribution(subject), msg=f"should keep: {subject}")


class RoundupFilterTests(unittest.TestCase):
    def test_roundups_are_filtered(self):
        drop = [
            "AVGO: Notable tech headlines for the week: Nvidia, Micron, Broadcom in focus",
            "Notable healthcare headlines for the week: Eli Lilly, Hims & Hers Health, and Merck in focus",
            "AMD: Catalyst Watch: Nvidia blockbuster, Warsh at Jackson Hole, and the Humanoid Robot Games",
            "Catalyst Watch: Inflation reads, AMAT earnings, Google Pixel event, and MLB on Netflix",
            "AMD: 16 out of 16 technology stocks deliver EPS wins this week: Earnings Scorecard",
            "Key deals this week: Stripe, IBM, Repligen, LXP Industrial Trust and more",
            "ANET: At a glance: stocks gapping up premarket",
            "Big movers after the closing bell: COST, NVCR, PNW",
            "NVDA: Midday Need to Know: SpaceX makes historic debut, Copper rallies & more",
            "4 stocks to watch on Wednesday:  F, SNOW, SMMT, and PFE",
            "Stocks to watch on Thursday after hours: INTC, SBUX, RBLX",
            "Stocks to watch after hours: BE, RBRK, and NNE",
        ]
        for subject in drop:
            self.assertTrue(collect_filters.is_roundup_news(subject), msg=f"should filter: {subject}")

    def test_company_news_is_kept(self):
        keep = [
            "AMAT: Applied Materials in spotlight as Citi adds 90-day catalyst watch",
            "WFC: Wells Fargo on positive catalyst watch at J.P. Morgan ahead of Q2 earnings",
            "AAPL: Apple WWDC 2026 preview: Siri, AI, and more",
            "TSLA: Tesla adds Orlando and Tampa to robotaxi service network ahead of earnings",
            "ABNB: Airbnb CEO Brian Chesky aims to be 'Amazon for services,' adds hotels, car rentals and more",
            "META: Three catalysts to watch with Meta that could boost shares",
            "HIMS: Four stock-moving events to watch as FDA revives AdComs",
        ]
        for subject in keep:
            self.assertFalse(collect_filters.is_roundup_news(subject), msg=f"should keep: {subject}")


class ExcludedReasonTests(unittest.TestCase):
    def test_reason_labels(self):
        cases = [
            ("BAC.PR.S", "BAC: Bank of America 4.750% DP PFD SS declares $0.2968 dividend", "우선주배당"),
            ("HLT", "HLT: Hilton Worldwide Q2 2026 Earnings Preview", "실적프리뷰"),
            ("PGVFX", "ADBE: Polaris Global Equity Composite adds new holdings, exits positions in Q2", "펀드공시"),
            ("CRWD", "CRWD: CrowdStrike in focus as Loop Capital starts coverage with Buy rating", "커버리지개시"),
            ("NONE", "Palantir (PLTR) Yield Shares Purpose ETF declares $0.50 dividend", "ETF배당"),
            ("AVGO", "AVGO: Notable tech headlines for the week: Nvidia, Micron, Broadcom in focus", "라운드업"),
            ("AAPL", "AAPL: Apple unveils new MacBook Pro lineup", None),
        ]
        for ticker, subject, expected in cases:
            self.assertEqual(collect_filters.excluded_reason(subject, ticker), expected, msg=subject)


class CollectExitCodeTests(unittest.TestCase):
    def setUp(self):
        # main()은 db.init_db()부터 부른다 — 막지 않으면 테스트가 운영 DB 구조 초기화를 돌린다.
        # 새 제목이 있으면 모델 판정도 부르므로 함께 막는다.
        for patcher in (patch.object(sa_collect.db, "init_db"),
                        patch.object(sa_collect.auto_filter, "price_only", return_value=set())):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_extract_failure_returns_infrastructure_exit(self):
        with (
            patch.object(sa_collect, "run_extract", return_value=None),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(sa_collect.main(), sa_collect.EXIT_INFRA_FAILURE)

    def test_no_unread_returns_success(self):
        with (
            patch.object(sa_collect, "run_extract", return_value=["NO_UNREAD_SA_EMAILS"]),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(sa_collect.main(), sa_collect.EXIT_OK)

    def test_seen_failure_returns_partial_exit(self):
        line = "9401\t2026-08-01 01:00 KST\tAAPL: test\thttps://seekingalpha.com/news/9401-test"
        with (
            patch.object(sa_collect, "run_extract", return_value=[line]),
            patch.object(sa_collect.db, "insert_pending_article", return_value=1),
            patch.object(sa_collect, "mark_seen", return_value=False),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(sa_collect.main(), sa_collect.EXIT_PARTIAL_FAILURE)

    def test_article_extract_error_returns_partial_exit(self):
        lines = [
            "9501\t2026-08-01 01:00 KST\tAAPL: failed\tERROR_TEMPORARY",
            "9502\t2026-08-01 01:01 KST\tMSFT: ok\thttps://seekingalpha.com/news/9502-test",
        ]
        with (
            patch.object(sa_collect, "run_extract", return_value=lines),
            patch.object(sa_collect.db, "insert_pending_article", return_value=1),
            patch.object(sa_collect, "mark_seen", return_value=True),
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            self.assertEqual(sa_collect.main(), sa_collect.EXIT_PARTIAL_FAILURE)


class PriceStreakFilterTests(unittest.TestCase):
    """연속 상승·하락만 전하는 단순 주가 흐름 기사 제외."""

    def test_streak_news_is_filtered(self):
        cases = [
            # 'losing/winning streak' 명시형
            "Honeywell Technologies snaps eight-session losing streak",
            "BA: Boeing shares snapped six-session losing streak",
            "JNJ: Johnson & Johnson shares fell after six-session winning streak",
            "NVDA: NVIDIA edges higher by 2% ahead of earnings, breaking recent losing streak",
            "Crypto stocks retreat as Bitcoin extends five-day losing streak",
            # streak 단어 없이 기간 + 움직임 명사만 쓰는 형태
            "AVGO: Broadcom slips after seven-session advance",
            "GM: General Motors slips, ending six-session rally",
            "COHR: Coherent slumps 12% after sharp multi-session rally",
            "CRWD: CrowdStrike climbs another 6% as part of three-day rally",
        ]
        for subject in cases:
            self.assertTrue(
                collect_filters.is_price_streak_news(subject),
                msg=f"should filter: {subject}",
            )
            self.assertEqual(collect_filters.excluded_reason(subject, "NONE"), "주가연속")

    def test_substantive_news_is_kept(self):
        keep = [
            # 'streak'이지만 주가 연속이 아닌 것
            "TGT: Target dividend could slip below prior payout, snapping 57-year growth streak",
            "GM: General Motors leads consumer discretionary stocks with longest Strong Buy streak",
            "AMAT: Tech equal weight has been bearish for 31 straight days – a record streak",
            "DIS: Star Wars' return and busy June slate could extend box office hot streak",
            "AAPL: A look at Apple's chart as weekly win streak builds",
            # 'losing'이 주가와 무관한 것
            "GOOGL: Alphabet losing AI talent is just 'noise, not thesis changing,' Jefferies says",
            # 실질 재료
            "NVDA: Nvidia beats Q3 estimates, guides higher",
        ]
        for subject in keep:
            self.assertFalse(
                collect_filters.is_price_streak_news(subject),
                msg=f"should keep: {subject}",
            )



class IndicatorScreenTests(unittest.TestCase):
    def test_screen_lists_are_filtered(self):
        for subject in (
            "RXRX: These low-priced stocks are flashing overbought signals",
            "SCHD: Top dividend growth stocks under $10 include Diversified Healthcare, Industrial Logistics & more",
            "AMAT: Stocks with the lowest short interest on Wall Street",
            "JPM: September short interest: Most and least shorted financial stocks above $2B",
            "AMD, Dell, HPE lead tech stocks with top momentum scores",
            "JOBY: 10 mid-cap industrial stocks with weakest momentum grades",
            "ATI: Four industrial stocks with persistent Strong Buy Quant signals",
            "DIS: Paramount-WBD deal closes; here are top quant-rated entertainment stocks",
            "CEG: Utilities stocks hit most oversold level in 3 years",
            "AME: Top industrials stocks with A+ EPS revision grades ahead of Q3 earnings",
            "CEG: These eight utilities stocks all carry A- or better growth grades",
            "COST: Ten consumer staples stocks with the strongest dividend growth grades",
            "DIS: Growth scores put streaming and internet platforms ahead of telecom peers",
            "PFE: Centene, Harmony Biosciences lead list of undervalued healthcare stocks",
            "SHW: Q3 earnings: Glencore, Nucor lead top-rated 'strong buy' materials stocks",
            "MTZ: Undervalued industrial stocks with strong year-over-year revenue growth",
            "COIN: Ten financial stocks that outperformed in September",
            "ABBV: Goldman's defensive stocks with quality-growth characteristics",
            "GOOGL: Stocks with rising earnings estimates despite YTD share-price declines",
        ):
            self.assertEqual(collect_filters.excluded_reason(subject, "NONE"), "지표스크린", msg=subject)

    def test_single_stock_and_analysis_kept(self):
        for subject in (
            "SPCX: SpaceX $330 calls dominate options ahead of earnings and amid short interest surge",
            "SPCX: SpaceX short interest trends higher ahead of earnings",
            "WMT: Walmart stock dives into oversold territory, eyeing $100 support",
            "SOXX: Semi stocks overbought? Not according to Korea",
            "Dell earnings blowout sparks fresh focus on high-momentum hardware stocks",
            "MU: Memory stocks face a new test as pricing momentum cools ahead of Micron",
            "GS: Goldman Sachs tests 200-day average as momentum weakens",
            "AAPL: Apple's growth grade slips after guidance cut",
            "MAR: Top-rated travel stocks gain spotlight amid sector-wide rally as oil price drops",
            "Ford's earnings beat puts spotlight on these top-rated global auto manufacturer stocks",
            "PFE: Is Pfizer undervalued after the selloff?",
            "NVDA: Nvidia leads chip stocks higher",
            "ONON: Stocks that are benefiting from the Hyrox global fitness trend",
            "AMD: Piper Sandler initiates semi stocks with high ratings as market is 'starving for compute'",
        ):
            self.assertFalse(collect_filters.is_indicator_screen(subject), msg=subject)


class QuantRatingTests(unittest.TestCase):
    def test_quant_rating_news_is_filtered(self):
        for subject in (
            "INTC: Intel's Quant Rating plunges to 3.26 as weak Q4 outlook weighs on sentiment",
            "NVDA: Nvidia's Quant Rating upgraded to Strong Buy after upbeat outlook",
            "SOXX: Semiconductor stocks in focus after SK Hynix results; Micron, Nvidia top Quant list",
            "SPCX: SpaceX Spectrum deal triggers telecom selloff: How T, VZ, and TMUS rank on quant",
            "ABBV: Healthcare breadth hits 15-year high, but XLV’s top holdings remain Quant Holds",
            "DLR: Welltower, Equinix lead XLRE quant rankings as real estate outperforms the S&P 500",
            "HD: Homebuilder ETF's rebound accelerates: Which top holdings score highest on Quant metrics?",
            "AMZN: Quant snapshot: HF Sinclair, Intel lead top-rated names; Community Financial System lag",
            "OKLO: Companhia and Iberdrola lead utilities quant picks ahead of Q3 earnings",
            "GM: General Motors leads consumer discretionary stocks with longest Strong Buy streak",
            "ADSK: Portfolio check: The biggest SA Quant upgrades over the past week",
            "Mid-cap materials quant: GGB tops; IVPAF, USAR, MP lag",
            "RGTI: BigBear.ai, ADTRAN lead tech stocks with longest Strong Sell streaks",
            "AMZN: These ten consumer discretionary stocks have held Strong Buy ratings for weeks",
            "ASTS: 30 large-cap stocks flashing Sell ratings as year-end approaches",
            "CVS: Undervalued healthcare stocks as Q3 earnings season winds down",
            "MTZ: American Airlines tops undervalued industrials stocks ahead of holiday travel rush",
            "CMCSA: Just three U.S. communication services stocks stand out for attractive valuations",
            "AMZN: Ten top-rated consumer discretionary stocks as BofA signals a sector rotation",
            "BRK.A: Berkshire's homebuilder bet shines light on sector's highest- and lowest-rated stocks",
            "ENSG: Medical device and healthcare services stocks lead sector's EPS revision rankings",
        ):
            self.assertEqual(collect_filters.excluded_reason(subject, "NONE"), "퀀트등급", msg=subject)

    def test_quantum_and_other_quant_kept(self):
        for subject in (
            "IONQ: Quantum computing stocks give back some gains after federal government-induced rally",
            "PWR: Quanta Services raised to Buy at Guggenheim after powerful Q2 beat-and-raise",
            "HON: Quantinuum leaps in IPO debut as quantum era approaches",
            "Quant giant Jane Street discloses $1B+ Bitcoin ETF stake led by BlackRock’s IBIT",
            "BAC: Quant’s QNT token surges after Clearing House taps tech for bank payments",
            "CRWV: CoreWeave inks cloud deal with quantitative trading firm Hudson River",
            "XYZ: Raymond James upgrades Block to Strong Buy on payments momentum",
            "NVDA: 'Big Short' Burry cuts bearish tech bets and prefers undervalued stocks",
        ):
            self.assertFalse(collect_filters.is_quant_rating_news(subject), msg=subject)


class AnalystRatingTests(unittest.TestCase):
    def test_simple_analyst_reports_are_filtered(self):
        for subject in (
            "LITE: Lumentum upgraded as market reaction to Marvell deal appears overdone",
            "LITE: Marvell downgraded to hold on likely overhang from Lumentum deal",
            "MU: Micron's price target boosted to $1,500 at Deutsche Bank",
            "NVDA: Nvidia rises as Bernstein reiterates Outperform rating",
            "TGT: HSBC upgrades Target to Buy, raises PT to $190",
            "Dell Technologies tumbles 11% on Barclays downgrade, tech slide",
            "AMKR: Amkor price target trimmed by analysts after earnings miss",
            "NVDA: Nvidia in focus as Seaport keeps Sell rating, citing 'growing' balance sheet worries",
            "AAPL: Apple gets rating cut at Jefferies as planned all-glass iPhone is canceled",
            "INTC: Intel wins multiple upgrades on SA after earnings-led selloff",
            "GOOGL: SA analyst upgrades/downgrades: GOOG, MSFT, NBIS, MU",
            "Eagle Materials upgraded at JPM; Cemex, CRH, Amrize top picks in construction materials",
        ):
            self.assertEqual(collect_filters.excluded_reason(subject, "NONE"), "애널리스트", msg=subject)

    def test_company_news_and_other_ratings_kept(self):
        for subject in (
            "AAPL: Apple slides on Q3 results, guidance; GF Securities downgrades",
            "Enphase sinks to six-year low on Q3 miss; Oppenheimer, Roth pile on with downgrades",
            "MRK: Moderna surges on trial win for cancer shot; William Blair upgrades",
            "MU: Micron surges after Q3 as analysts tout AI-driven demand, contracts; Susquehanna boosts PT to $2,000",
            "Boeing upgrades Ghost Bat drone as Germany weighs combat aircraft orders",
            "BA: Boeing wins $112.4M Saudi F-15 training upgrade contract",
            "ADBE: What’s new at Adobe? Acrobat gets a major AI upgrade",
            "BABA: MiniMax, ByteDance unveil upgraded AI video models",
            "Realty Income gets 'A' issuer default rating from Fitch; outlook stable",
            "TSLA: SpaceX draws MSCI's lowest ESG rating, matching Russia after Ukraine invasion",
            "BX: Anthropic may get junk credit rating after its IPO, Blackstone says: report",
            "WMT: Walmart forecasts Q2 EPS of $0.72-$0.74 amid higher fuel costs while reiterating FY sales growth of 3.5%-4.5%",
        ):
            self.assertIsNone(collect_filters.excluded_reason(subject, "NONE"), msg=subject)


class BrokerPickListTests(unittest.TestCase):
    def test_pick_lists_are_filtered(self):
        for subject in (
            "CTAS: Oppenheimer flags 16 Buys outside the AI trade as S&P 500 stalls near highs",
            "IRDM: Oppenheimer's top 50 small- and mid-cap Buy list",
            "AAPL: Oppenheimer updates its top 50 buy list, rotating away from big banks",
            "AEHR: William Blair refreshes its analyst conviction list",
            "BABA: StoneX updates its best ideas list",
            "CRWD: Benchmark refreshes 'best ideas' roster",
            "ABBV: HSBC's top picks heading into earnings season",
            "ORCL: Oracle, ServiceTitan, Everpure, Dynatrace added to Conviction List at William Blair",
            "Jefferies updates Franchise Picks list, adding AMZN, APP, MCD and more",
            "WMB: Devon, Williams and Targa lead new top picks at Stifel on higher commodity prices, tighter supply",
        ):
            self.assertEqual(collect_filters.excluded_reason(subject, "NONE"), "추천목록", msg=subject)

    def test_rating_changes_and_single_picks_kept(self):
        for subject in (
            "Eagle Materials upgraded at JPM; Cemex, CRH, Amrize top picks in construction materials",
            "NVDA: Nvidia remains top pick at Morgan Stanley",
            "DECK: Burry flags six stocks as likely tax-loss sale candidates",
            "AMAT: S&P 500 tags an all-time high and these 20 names have helped fuel the rally",
            "CRM: Salesforce agrees to buy Listen Labs",
            "CTAS: Cintas upgraded to Buy at Oppenheimer",
        ):
            self.assertFalse(collect_filters.is_broker_pick_list(subject), msg=subject)


class MoversListTests(unittest.TestCase):
    def test_movers_lists_are_filtered(self):
        for subject in (
            "BE: Midday Pulse: S&P 500 top intraday gainers",
            "FICO: Midday Pulse: S&P 500 top intraday losers",
            "GS: S&P 500 gainers: Today\u2019s top performers ranked by Quant",
        ):
            self.assertEqual(collect_filters.excluded_reason(subject, "NONE"), "등락목록", msg=subject)

    def test_market_wraps_kept(self):
        for subject in (
            "CRWD: Tech stocks weigh on Nasdaq for second week; Roper leads gainers",
            "BRK.A: Berkshire Hathaway, Blackstone in gainers; HSBC, Globe Life among losers: week's financials wrap",
            "CEG: Utilities sector slips in Q2 as Vistra leads gainers, Constellation Energy lags",
            "PANW: Wedbush picks winners and losers in the cybersecurity sector",
        ):
            self.assertFalse(collect_filters.is_movers_list(subject), msg=subject)



class MonthlyRankingTests(unittest.TestCase):
    def test_monthly_sector_rankings_are_filtered(self):
        for subject in (
            "HII: Consulting, defense stocks feature among October's top industrials gainers",
            "KDP: Maplebear, Coty lead consumer staples stock gainers in October",
            "BX: These ten financial stocks posted the biggest one-month losses",
            "XLK: Memory names top September\u2019s top tech performers",
        ):
            self.assertEqual(collect_filters.excluded_reason(subject, "NONE"), "월간순위", msg=subject)

    def test_sector_reviews_and_news_kept(self):
        for subject in (
            "CEG: Utilities sector slips in Q2 as Vistra leads gainers, Constellation Energy lags",
            "AAOI: Lumentum, Corning among gainers in optical networking as Nvidia praises Marvell",
            "CDNS: PayPal tops Nasdaq weekly decliners as deal talks fall off; CrowdStrike leads gainers after stellar results",
            "CRWV: Nasdaq tanks 5% in October as tech bloodbath deepens",
            "AMZN: S&P 500 ends week lower as AI concerns fuel rotation into defensive sectors",
            "CVX: Top energy gainers, losers as the sector slips in volatile Q2",
        ):
            self.assertFalse(collect_filters.is_monthly_ranking(subject), msg=subject)


class SimplePriceMoveTests(unittest.TestCase):
    def test_simple_moves_are_filtered(self):
        for subject in (
            "Dell slumps 12% as tech sector gets hammered",
            "DDOG: Tech drop sends Datadog lower by 12%",
            "STX: Seagate Technology dragged down by tech retreat, falls 8%",
            "AMD: Advanced Micro Devices slides 13% as part of tech selloff",
            "CRWV: CoreWeave surges 8%, bouncing back from recent weakness",
            "AT&T extends recent slump with another 8% retreat",
            "HPE: Hewlett Packard Enterprise retreats again, slides an additional 7%",
            "MRNA: Moderna rallies 12% to set new high",
            "CRWD: Okta (OKTA) rises 11% to set new high",
            "INTC: Intel advances 8%, adding to prior day\u2019s gains",
            # 2026-12-04 sa 13199~13208 — 'loses' 동사, 업종 시황 낱말(technology-sector·stocks·under·across·cool·pull)
            "ORCL: Oracle slides 7% amid broad technology-sector pullback",
            "Arm Holdings drops 11% as chip stocks come under pressure",
            "MRVL: Marvell Technology loses 7% as chip stocks pull back",
            "GLW: Corning loses 7% amid broader technology stock weakness",
            "LITE: Lumentum Holdings retreats 8% as technology shares slide across the sector",
            "ENTG: Entegris retreats 7% amid semiconductor stock pullback as recent gains cool",
            # 2026-12-18 사용자 지시 '단순 주가 등락뉴스는 수집제외' — 게시 중이던 68건(대장·업종 동반 등락)
            "LRCX: Lam Research climbs 8% alongside semiconductor equipment peers",
            "TXN: Texas Instruments adds 5% alongside gains across chip peers",
            "PS: Pershing Square gains 9% as broad market rally lifts indexes",
            "SNDK: Sandisk climbs 8% as semiconductor stocks look to stage a rebound",
            "Coinbase Global retreats 6% as shares break below 52-week low",
            "DDOG: Datadog resumes gains after recent dip, advances 9%",
            "CRWV: CoreWeave pushes further lower, drops another 7%",
            "Dell retreats 7% as it rebounds from Thursday",
            "LCID: Lucid Group retreats 8% as broader market and EV peers decline",
            # 2026-12-23 새던 표현(lose ground·face pressure·quantum-computing·peers’)
            "AMD: Advanced Micro Devices declines 7% as tech stocks lose ground",
            "NVTS: Navitas Semiconductor retreats 9% alongside semiconductor peers’ declines",
            "RGTI: Rigetti Computing loses 9% as quantum-computing peers also decline",
            "SNDK: Sandisk loses 7% as technology peers face renewed pressure",
            "RKLB: Rocket Lab slides 7% amid weakness in space stocks",
        ):
            self.assertEqual(collect_filters.excluded_reason(subject, "NONE"), "주가등락", msg=subject)

    def test_moves_with_company_news_kept(self):
        for subject in (
            "INTC: Intel plunges 29% on weak Q4 guidance",
            "RDDT: Reddit falls 29% to new 52-week low on weak Q4 guidance",
            "SNDK: Sandisk slides 13% on post-earnings selloff",
            "CRWV: CoreWeave declines 10% amid financing concerns and tech selloff",
            "Dell Technologies tumbles 11% on Barclays downgrade, tech slide",
            "MU: Micron jumps 12% on BofA note, chip rally",
            "TSLA: Tesla climbs 6% ahead of Cybercab event",
            "Dell Technologies continues AI server whipsaw with 8% drop",
            "SNDK: SanDisk drops 20% in two weeks: What's next for the stock?",
            "CRWV: Nasdaq tanks 5% in October as tech bloodbath deepens",
            "GLD: Gold jumps 3%; LBMA weighs earlier auction for Asian traders",
            "UNH: Obamacare premiums could rise 14% in 2027",
            "SMCI: Top ETF holders of Super Micro watch the stock surge 15%",
            "Intel, AMD lead semiconductor rout as SOXX drops about 10%",
            "AAPL: Apple loses 4% under DOJ antitrust probe",
            "NVDA: Nvidia loses 5% as China export curbs come into force",
            "RKLB: Rocket Lab drops 10% alongside FCC approval of Iridium acquisition",
            "IREN gains 12% alongside launch of first managed-services capacity",
            "Planet Labs climbs 7% ahead of Q3 results, with revenue estimates revised lower",
            "GEV: GE Vernova climbs 7% as it doubles quarterly dividend",
            "TTD: The Trade Desk adds 5% stake in ad-tech startup",
            "LRCX: Lam Research sheds 7% amid new U.S. chip-export legislation",
            "SNPS: Synopsys declines 7% as Citi turns defensive on semiconductors",
            "IonQ retreats about 8% amid prospectus supplement filing",
        ):
            self.assertFalse(collect_filters.is_simple_price_move(subject), msg=subject)


class YearEndListTests(unittest.TestCase):
    """연말 순위·추천 명단(2026-12-23 사용자 지시)."""

    def test_lists_excluded(self):
        for subject, reason in (
            ("NUE: These 13 materials stocks stand out for dividend growth as 2026 ends", "섹터순위"),
            ("CASY: These 10 consumer staples stocks are the sector's biggest winners heading into year-end", "섹터순위"),
            ("AMD: Netlist, Sandisk and Micron lead technology stock winners in 2026", "섹터순위"),
            ("MRNA: Ten best performing healthcare stocks so far in 2026", "섹터순위"),
            ("AMD: Naughty or Nice? The S&P 500’s biggest winners and losers of 2026", "섹터순위"),
            ("CRWD: Palo Alto, CrowdStrike, Rubrik rank as Wedbush's top security picks for 2027", "추천목록"),
            ("ADI: Broadcom, Texas Instruments stand out as top semiconductor stocks for 2027: JPM", "추천목록"),
            ("AAPL: Microsoft, Palantir, Apple among Yorkville Ives favorite stocks for 2027", "추천목록"),
            ("These 10 healthcare stocks carry the highest Strong Buy ratings before year-end", "퀀트등급"),
            ("CVS Health, Pfizer among most undervalued healthcare stocks", "퀀트등급"),
        ):
            self.assertEqual(collect_filters.excluded_reason(subject, "NONE"), reason, msg=subject)

    def test_market_recap_and_small_defense_contracts_excluded(self):
        for subject, reason in (
            ("COIN: Wall Street ends in the green as the holiday-shortened week begins", "증시시황"),
            ("AMD: Nasdaq rises 3% as U.S. stocks fight to sustain a December rally", "증시시황"),
            ("ASML: European markets mixed ahead of ECB's policy decision", "증시시황"),
            ("AMZN: Wall Street opens higher as enthusiasm brews before Fed's decision", "증시시황"),
            ("APP: Nasdaq adds 5.5% this week as Wall Street ends in the green", "증시시황"),
            ("GE Aerospace secures $9.54M Navy engineering order under propulsion component program", "방산소액"),
            ("LMT: Lockheed Martin and its Aeronautics division secure ~$57M in U.S. Navy and Air Force contracts", "방산소액"),
        ):
            self.assertEqual(collect_filters.excluded_reason(subject, "NONE"), reason, msg=subject)
        for subject in (
            "NDAQ: Nasdaq ties up with BNY, Kraken to launch 23/7 digital trading venue - report",
            "Nasdaq opens new headquarters in Dallas",
            "Nasdaq gains SEC approval for round-the-clock trading",
            "Nasdaq extends trading hours to 23 hours a day",
            "DOW: Dow falls on weak pricing",
            "Dow slides after Q3 results, guidance miss",
            "LMT: Lockheed Martin wins $276.3M F-35 modification, and $31.8M GPS IIIF antenna award",
            "RKLB: Rocket Lab secures $90M U.S. Space Force contract for GEO satellites",
            "BA: Boeing books 777-9 order from Vietnam\u2019s Sun PhuQuoc airways",
            "LHX: L3Harris secures $6B U.S. Army FMS contract extension",
        ):
            self.assertIsNone(collect_filters.excluded_reason(subject, "NONE"), msg=subject)

    def test_leaked_wordings_of_existing_types(self):
        for subject, reason in (
            ("GS: Largecap banks, Robinhood lead gainers: week's financials wrap", "라운드업"),
            ("GOOGL: AM Markets: Nadella flags AI risks, Paul sells bitcoin, and more", "라운드업"),
            ("Midday Markets Need to Know: Netflix wins FIFA rights, and more", "라운드업"),
            ("NKE: Nike Q2 preview: What to expect", "실적프리뷰"),
            ("ARKG: Cathie Wood's Ark Invest weekly update: loads up Absci, cuts Nvidia stake", "펀드공시"),
            ("Evercore starts GE Aerospace at Outperform, sees engine services powering growth", "커버리지개시"),
            ("AppLovin, Duolingo, and Roblox among JPMorgan's upgraded stock picks", "추천목록"),
            ("ADI: Analog Devices among TD Cowen's best ideas for 2027", "추천목록"),
            ("AA: Freeport, Southern Copper, Alcoa all cut at Wells Fargo as 'days of lean commodity supply over'", "애널리스트"),
            ("Citigroup extends decline for seventh straight session", "주가연속"),
        ):
            self.assertEqual(collect_filters.excluded_reason(subject, "NONE"), reason, msg=subject)
        for subject in (
            "Oracle Q2 non-GAAP EPS of $2.04 beats by $0.15, revenue of $22.09B beats by $770M",
            "Costco raised at least $5B at auction",
            "MU: Micron likely to beat estimates amid strong contract pricing, Wedbush says",
        ):
            self.assertIsNone(collect_filters.excluded_reason(subject, "NONE"), msg=subject)

    def test_single_company_and_theme_news_kept(self):
        for subject in (
            "Playing defense: British American Tobacco is one of JPMorgan's top picks",
            "SPCX: SpaceX added to BofA's 'US 1' list of top stock picks",
            "PG: Procter & Gamble named a top pick among HPC at Citi with topline, EPS growth to accelerate",
            "RVMD: These are the favorite stocks of healthcare hedge funds – Goldman",
            "DLR: Real estate stocks rise alongside broader markets; 2027 may hold positive surprises",
            "MU: S&P 500 headed for a fourth straight year of double-digit earnings growth",
        ):
            self.assertIsNone(collect_filters.excluded_reason(subject, "NONE"), msg=subject)

if __name__ == "__main__":
    unittest.main()
