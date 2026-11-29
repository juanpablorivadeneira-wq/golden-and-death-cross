from app.fundamental_research import build, fetch_annual


def fixture():
    income, balance, cash = {}, {}, {}
    for year in range(2019, 2025):
        date = f"{year}-12-31"
        income[date] = {"Total Revenue": 100 * 1.1 ** (year-2019), "Net Income": 20,
                        "EBIT": 30, "Operating Income": 30, "EBITDA": 40,
                        "Gross Profit": 60, "Interest Expense": 5,
                        "Tax Provision": 5, "Pretax Income": 25, "Cost Of Revenue": 40}
        balance[date] = {"Total Debt": 80, "Stockholders Equity": 120,
                         "Cash And Cash Equivalents": 20, "Inventory": 10,
                         "Accounts Receivable": 10, "Accounts Payable": 5}
        cash[date] = {"Operating Cash Flow": 30, "Capital Expenditure": -10,
                     "Common Stock Dividend Paid": -5, "Repurchase Of Capital Stock": -8}
    return {"_annual": {"income_stmt":income,"balance_sheet":balance,"cashflow":cash},
            "sector":"Technology", "currency":"USD", "financialCurrency":"USD",
            "marketCap":400, "currentPrice":40,"trailingEps":2,"forwardPE":15}


def metrics(result):
    return {m["key"]:m for b in result["blocks"] for m in b["metrics"]}


def test_aligned_annual_calculations_and_dates():
    import pytest
    result=build(fixture(),"TEST")
    m=metrics(result)
    assert m["roic"]["value"] == pytest.approx(24/180)
    assert m["interestCoverage"]["value"] == 6
    assert m["debtEbitda"]["value"] == 1.5
    assert m["priceFcf"]["value"] == 20
    assert m["fcfYield"]["value"] == .05
    assert m["fcfPayout"]["value"] == .25
    assert m["conversion"]["value"] == 1
    assert m["cagr5"]["value"] == pytest.approx(.1, abs=.0001)
    assert m["roic"]["period"] == "2024-12-31"
    assert all(m["explanation"] and m["source"].startswith("https://") for m in m.values())


def test_currency_mismatch_blocks_price_to_cashflow_and_eps_model():
    info=fixture();info["financialCurrency"]="EUR"
    result=build(info,"TEST");m=metrics(result)
    assert m["priceFcf"]["value"] is None
    assert m["fcfYield"]["value"] is None
    assert result["scenario"]["eps"] is None


def test_short_history_is_not_five_year_cagr():
    info=fixture();del info["_annual"]["income_stmt"]["2019-12-31"]
    assert metrics(build(info,"TEST"))["cagr5"]["value"] is None


def test_missing_capex_is_not_assumed_zero():
    info=fixture();del info["_annual"]["cashflow"]["2024-12-31"]["Capital Expenditure"]
    m=metrics(build(info,"TEST"))
    assert m["conversion"]["value"] is None
    assert m["priceFcf"]["value"] is None


def test_bank_does_not_get_generic_roic_or_debt_model():
    info=fixture();info["sector"]="Financial Services"
    result=build(info,"BANK");m=metrics(result)
    assert m["roic"]["condition"] == "No aplicable"
    assert m["debtEbitda"]["value"] is None
    assert not result["scenario"]["applicable"]


def test_fetch_missing_statements_and_invalid_denominators():
    assert fetch_annual(object()) == {"income_stmt":{},"balance_sheet":{},"cashflow":{}}
    info=fixture();info["_annual"]["income_stmt"]["2024-12-31"].update({"EBITDA":0,"Net Income":-5,"Interest Expense":0})
    m=metrics(build(info,"TEST"))
    for key in ("debtEbitda","conversion","interestCoverage"):
        assert m[key]["value"] is None


def test_no_mixing_dates_for_roic():
    info=fixture();del info["_annual"]["balance_sheet"]["2023-12-31"]
    assert metrics(build(info,"TEST"))["roic"]["value"] is None


# ── P/E actual contra su promedio histórico ──────────────────────────────────
import pytest  # noqa: E402
from types import SimpleNamespace  # noqa: E402
from datetime import date, timedelta  # noqa: E402

from app.fundamental_research import pe_inputs, pe_vs_average  # noqa: E402


def _bars(start, days, close):
    epoch = date(1970, 1, 1)
    return [SimpleNamespace(t=((start + timedelta(days=i)) - epoch).days * 86400, c=close)
            for i in range(days)]


def _pe_inputs(eps, trailing_eps=None, trailing_pe=30.0):
    return {"eps": eps, "trailing_eps": trailing_eps, "trailing_pe": trailing_pe}


def test_pe_average_with_flat_eps_is_price_over_eps():
    eps = {"2022-12-31": 5.0, "2023-12-31": 5.0, "2024-12-31": 5.0}
    out = pe_vs_average(_pe_inputs(eps, trailing_pe=30.0), _bars(date(2022, 6, 1), 1000, 100.0))
    assert out["average"] == pytest.approx(20.0)
    assert out["diff_pct"] == pytest.approx(50.0)
    assert out["years"] == pytest.approx(2.0, abs=0.1)


def test_pe_average_interpolates_eps_between_fiscal_years():
    eps = {"2022-12-31": 4.0, "2023-12-31": 5.0, "2024-12-31": 6.0}
    out = pe_vs_average(_pe_inputs(eps, trailing_pe=20.0), _bars(date(2022, 12, 31), 732, 100.0))
    # EPS va de 4 a 6: el P/E diario baja de 25 a 16,7 y su promedio queda entre ambos
    assert 100 / 6 < out["average"] < 25
    assert out["average"] == pytest.approx(20.3, abs=0.4)


def test_pe_average_not_given_when_it_would_mislead():
    bars = _bars(date(2022, 6, 1), 1000, 100.0)
    flat = {"2022-12-31": 5.0, "2023-12-31": 5.0, "2024-12-31": 5.0}
    assert pe_vs_average(_pe_inputs(flat, trailing_pe=None), bars) is None           # pérdidas hoy: sin P/E
    assert pe_vs_average(_pe_inputs({**flat, "2023-12-31": -1.0}), bars) is None     # un año con pérdidas
    assert pe_vs_average(_pe_inputs({"2023-12-31": 5.0, "2024-12-31": 5.0}), bars) is None  # menos de 3 ejercicios
    assert pe_vs_average(_pe_inputs(flat), bars[:100]) is None                       # muy pocas sesiones
    assert pe_vs_average(None, bars) is None


def test_pe_average_is_flagged_unreliable_when_eps_grew_too_fast():
    bars = _bars(date(2022, 6, 1), 1000, 100.0)
    fast = pe_vs_average(_pe_inputs({"2022-12-31": 1.0, "2023-12-31": 3.0, "2024-12-31": 9.0}), bars)  # EPS x3 por año
    steady = pe_vs_average(_pe_inputs({"2022-12-31": 5.0, "2023-12-31": 5.5, "2024-12-31": 6.0}), bars)
    falling = pe_vs_average(_pe_inputs({"2022-12-31": 8.0, "2023-12-31": 4.0, "2024-12-31": 2.0}), bars)  # EPS a la mitad por año
    assert fast["reliable"] is False and fast["average"] > 0
    assert falling["reliable"] is False
    assert steady["reliable"] is True


def test_pe_inputs_reads_diluted_then_basic_eps():
    info = {"_annual": {"income_stmt": {"2023-12-31": {"Diluted EPS": 5.0, "Basic EPS": 5.2},
                                        "2024-12-31": {"Basic EPS": 6.1},
                                        "2022-12-31": {"Total Revenue": 10}}},
            "trailingEps": 6.5, "trailingPE": 22.0}
    assert pe_inputs(info) == {"eps": {"2023-12-31": 5.0, "2024-12-31": 6.1}, "trailing_eps": 6.5, "trailing_pe": 22.0}


def test_pe_inputs_sin_eps_anual_si_los_estados_estan_en_otra_moneda():
    from app.fundamental_research import pe_inputs
    anual = {"income_stmt": {"2023-12-31": {"Diluted EPS": 32.0}, "2024-12-31": {"Diluted EPS": 45.0}}}
    base = {"_annual": anual, "trailingEps": 9.0, "trailingPE": 25.0}
    assert pe_inputs({**base, "currency": "USD", "financialCurrency": "TWD"})["eps"] == {}      # TSM: no se mezcla
    assert len(pe_inputs({**base, "currency": "USD", "financialCurrency": "USD"})["eps"]) == 2
    assert len(pe_inputs(base)["eps"]) == 2                                                     # sin dato de moneda: se asume igual
