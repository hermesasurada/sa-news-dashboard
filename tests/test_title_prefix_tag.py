"""제목 앞 티커는 SA 태그일 뿐 — 강제로 칩에 넣지 않고 모델이 관련성으로 판단한다(2026-11-24 사용자 지시, sa 12497)."""
import summary_contract


def test_prefix_ticker_not_forced():
    d = summary_contract.validate({"ticker": "", "company_name": "", "headline": "유럽 증시, 전날 급등 후 혼조세",
                                   "summary_details": ["영국 증시 0.04% 하락"]},
                                  original_title="ANT: European markets flat after strong gains in previous session")
    # 머리 ANT는 넣지 않는다. 유럽 증시 기사라 지수 칩 Stoxx 600만 붙는다(2026-12-02 사용자 지시, sa 12969)
    assert d["ticker"] == "STOXX600"


def test_europe_index_chips():
    import foreign_tickers as ft
    assert ft._stoxx600_hit("유럽 증시 상승, Stoxx 600 1.50% 올라")
    assert ft._stoxx600_hit("NVDA: Europe markets slip as AI trade curbs dent sentiment")
    assert not ft._stoxx600_hit("TSLA: Tesla’s November sales diverge across key European markets")   # 판매 시장
    assert not ft._stoxx600_hit("Nokia set to rejoin Euro Stoxx 50 index")
    assert not ft._eurostoxx50_hit("Nokia set to rejoin Euro Stoxx 50 index")                           # 지수 구성 변경
    assert ft._eurostoxx50_hit("유로스톡스50 1% 상승")
    assert not ft._stoxx600_hit("유로스톡스50 1% 상승, 유럽 증시 강세")                                  # 이름을 쓴 지수만


def test_jalapeno_links_openai_and_broadcom():
    d = summary_contract.validate({"ticker": "SFTBY", "company_name": "SoftBank Group", "headline": "h",
                                   "summary_details": ["x"]},
                                  original_title="OpenAI discusses leasing SB Energy data center for Jalapeño AI chips - report")
    tickers = [t.strip() for t in d["ticker"].split(",")]
    assert "OPENAI" in tickers and "AVGO" in tickers


def test_model_pick_kept_as_is():
    d = summary_contract.validate({"ticker": "XPO, FDX", "company_name": "XPO·FedEx", "headline": "Citi, XPO 매수 상향",
                                   "summary_details": ["x"]},
                                  original_title="FDX: Citi Research sees opportunities in trucking, upgrades XPO to Buy")
    assert d["ticker"] == "XPO, FDX"


def test_prompt_explains_prefix_tag():
    assert "후보에 있다는 이유만으로 넣지 말고" in summary_contract._PROMPT_TMPL
