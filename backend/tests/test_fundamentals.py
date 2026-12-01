"""Tests de fundamentals.py: métricas, revisión básica, analistas y datos ausentes."""
from unittest.mock import patch

import pytest

from app import fundamentals


@pytest.fixture(autouse=True)
def clean_cache():
    fundamentals.clear_cache()
    yield
    fundamentals.clear_cache()


def full_info(**overrides) -> dict:
    """Info completa estilo AAPL; los tests parciales sobrescriben campos."""
    base = {
        "quoteType": "EQUITY",
        "sector": "Technology",
        "industry": "Consumer Electronics",
        "currentPrice": 200.0,
        "regularMarketPrice": 200.0,
        "trailingPE": 25.0,
        "priceToSalesTrailing12Months": 8.0,
        "priceToBook": 30.0,
        "trailingPegRatio": 1.5,
        "debtToEquity": 40.0,
        "currentRatio": 2.0,
        "profitMargins": 0.25,
        "operatingMargins": 0.30,
        "returnOnEquity": 0.35,
        "revenueGrowth": 0.12,
        "earningsGrowth": 0.20,
        "freeCashflow": 5_000_000_000,
        "dividendYield": 0.005,
        "payoutRatio": 0.15,
        "marketCap": 2_000_000_000_000,
        "beta": 1.1,
        "recommendationKey": "buy",
        "recommendationMean": 2.0,
        "numberOfAnalystOpinions": 30,
        "targetMeanPrice": 230.0,
    }
    base.update(overrides)
    return base


def test_analyze_normal_equity():
    with patch.object(fundamentals, "_fetch_info", return_value=full_info()):
        result = fundamentals.analyze("AAPL")
    assert result["error"] is None
    assert result["is_fund"] is False
    assert result["sector"] == "Technology"
    pe = next(m for b in result["blocks"] if b["key"] == "valuation" for m in b["metrics"] if m["key"] == "trailingPE")
    assert pe["display"] == "25.00"
    assert pe["status"] == "none"    # sin umbral fijo: el color lo pone la comparación con su promedio
    debt = next(m for b in result["blocks"] if b["key"] == "debt" for m in b["metrics"] if m["key"] == "debtToEquity")
    assert debt["status"] == "green"  # <50
    pb = next(m for b in result["blocks"] if b["key"] == "valuation" for m in b["metrics"] if m["key"] == "priceToBook")
    assert pb["status"] == "none"  # sin regla universal de bueno/malo
    checks = result["checks"]
    assert (checks["level"], checks["label"], checks["alerts"], checks["reviewed"]) == ("ok", "Sin alertas", 0, 3)
    assert [(i["key"], i["state"]) for i in checks["items"]] == [("profit", "ok"), ("debt", "ok"), ("cash", "ok")]
    assert "score" not in checks and "semaphores" not in result       # ni nota ni veredicto
    analysts = result["analysts"]
    assert (analysts["label"], analysts["count"], analysts["breakdown"]) == ("Comprar", 30, None)
    assert analysts["target"] == 230.0 and analysts["upside_pct"] == pytest.approx(0.15)
    assert "score" not in analysts and "level" not in analysts


def test_target_price_includes_low_and_high():
    info = full_info(targetLowPrice=180.0, targetHighPrice=260.0)
    with patch.object(fundamentals, "_fetch_info", return_value=info):
        result = fundamentals.analyze("AAPL")
    tp = result["analysts"]
    assert tp["target_low"] == 180.0
    assert tp["target_high"] == 260.0
    assert tp["target"] == 230.0


def test_analyze_etf_has_no_metrics():
    with patch.object(fundamentals, "_fetch_info", return_value={"quoteType": "ETF"}):
        result = fundamentals.analyze("QQQ")
    assert result["is_fund"] is True
    assert result["blocks"] == []
    assert result["checks"] is None and result["analysts"] is None


def test_analyze_partial_data_missing_debt_fields():
    # Bancos: yfinance no reporta debtToEquity ni currentRatio.
    info = full_info(debtToEquity=None, currentRatio=None)
    with patch.object(fundamentals, "_fetch_info", return_value=info):
        result = fundamentals.analyze("JPM")
    debt_block = next(b for b in result["blocks"] if b["key"] == "debt")
    displays = {m["key"]: m["display"] for m in debt_block["metrics"]}
    assert displays["debtToEquity"] == "Sin dato"
    assert displays["currentRatio"] == "Sin dato"
    # El resto de métricas de otros bloques sigue disponible.
    deuda = next(i for i in result["checks"]["items"] if i["key"] == "debt")
    assert deuda["state"] == "unknown"                                # lo que no se pudo revisar se dice, no se aprueba
    assert result["checks"]["reviewed"] == 2 and result["checks"]["label"] == "Sin alertas"


def test_analyze_analyst_breakdown_passthrough():
    info = full_info()
    info["_recommendations_breakdown"] = {"strong_buy": 10, "buy": 15, "hold": 13, "sell": 5, "strong_sell": 1}
    with patch.object(fundamentals, "_fetch_info", return_value=info):
        result = fundamentals.analyze("AAPL")
    assert result["analysts"]["breakdown"] == {"strong_buy": 10, "buy": 15, "hold": 13, "sell": 5, "strong_sell": 1}


def test_analyze_analyst_count_matches_breakdown_total_when_available():
    # Caso real (HIMS): numberOfAnalystOpinions (14) y el desglose por
    # categoría (16) vienen de dos tablas distintas de Yahoo y pueden no
    # coincidir -- si el texto de la tarjeta usa un número y el anillo otro,
    # se contradicen visualmente en la misma tarjeta. Debe mostrarse un solo
    # número, el mismo que suman las barras del anillo.
    info = full_info(numberOfAnalystOpinions=14)
    info["_recommendations_breakdown"] = {"strong_buy": 1, "buy": 2, "hold": 13, "sell": 0, "strong_sell": 0}
    with patch.object(fundamentals, "_fetch_info", return_value=info):
        result = fundamentals.analyze("HIMS")
    assert result["analysts"]["count"] == 16


def test_fetch_recommendations_breakdown_aggregates_current_period():
    import pandas as pd

    class FakeTicker:
        recommendations = pd.DataFrame([
            {"period": "0m", "strongBuy": 5, "buy": 20, "hold": 10, "sell": 2, "strongSell": 1},
            {"period": "-1m", "strongBuy": 4, "buy": 18, "hold": 12, "sell": 1, "strongSell": 1},
        ])

    result = fundamentals._fetch_recommendations_breakdown(FakeTicker())
    assert result == {"strong_buy": 5, "buy": 20, "hold": 10, "sell": 2, "strong_sell": 1}  # período "0m", sin colapsar


def test_fetch_recommendations_breakdown_handles_missing_data():
    class FakeTicker:
        recommendations = None

    assert fundamentals._fetch_recommendations_breakdown(FakeTicker()) is None


def test_fetch_recommendations_breakdown_returns_none_without_current_period():
    # Sin fila "0m" no hay forma confiable de saber cuál fila es la más
    # reciente -- se omite en vez de arriesgar mostrar un dato viejo como actual.
    import pandas as pd

    class FakeTicker:
        recommendations = pd.DataFrame([
            {"period": "-1m", "strongBuy": 4, "buy": 18, "hold": 12, "sell": 1, "strongSell": 1},
        ])

    assert fundamentals._fetch_recommendations_breakdown(FakeTicker()) is None


def test_fetch_info_skips_breakdown_for_non_equity():
    # Los fondos/ETFs no tienen analistas -- no vale la pena el round-trip
    # extra a Yahoo para un dato que analyze() descarta de todas formas.
    class FakeTicker:
        info = {"quoteType": "ETF", "symbol": "QQQ"}

    with patch("yfinance.Ticker", return_value=FakeTicker()), \
         patch.object(fundamentals, "_fetch_recommendations_breakdown") as mock_breakdown:
        info = fundamentals._fetch_info("QQQ")
    mock_breakdown.assert_not_called()
    assert "_recommendations_breakdown" not in info


def test_fetch_quarterly_trend_returns_ascending_series():
    import pandas as pd

    class FakeTicker:
        # índice = conceptos, columnas = fechas -- misma forma que entrega yfinance
        quarterly_income_stmt = pd.DataFrame(
            {"2026-07-31": [96221.0], "2026-04-30": [81615.0], "2026-01-31": [68127.0]},
            index=["Total Revenue"],
        )

    result = fundamentals._fetch_quarterly_trend(FakeTicker(), "Total Revenue")
    assert result == [68127.0, 81615.0, 96221.0]  # más antiguo primero


def test_fetch_quarterly_trend_single_point_is_none():
    import pandas as pd

    class FakeTicker:
        quarterly_income_stmt = pd.DataFrame({"2026-07-31": [96221.0]}, index=["Total Revenue"])

    assert fundamentals._fetch_quarterly_trend(FakeTicker(), "Total Revenue") is None


def test_fetch_quarterly_trend_missing_row_is_none():
    import pandas as pd

    class FakeTicker:
        quarterly_income_stmt = pd.DataFrame({"2026-07-31": [1.0]}, index=["Net Income"])

    assert fundamentals._fetch_quarterly_trend(FakeTicker(), "Total Revenue") is None


def test_fetch_ratio_trend_computes_per_quarter_ratio_same_statement():
    import pandas as pd

    class FakeTicker:
        quarterly_income_stmt = pd.DataFrame({
            "2026-07-31": [30.0, 100.0], "2026-04-30": [20.0, 100.0], "2026-01-31": [10.0, 100.0],
        }, index=["Net Income", "Total Revenue"])

    result = fundamentals._fetch_ratio_trend(
        FakeTicker(), "quarterly_income_stmt", "Net Income", "quarterly_income_stmt", "Total Revenue")
    assert result == [0.1, 0.2, 0.3]  # más antiguo primero


def test_fetch_ratio_trend_aligns_by_date_across_two_statements():
    import pandas as pd

    class FakeTicker:
        quarterly_income_stmt = pd.DataFrame(
            {"2026-07-31": [30.0], "2026-04-30": [20.0]}, index=["Net Income"])
        # el balance sheet trae un trimestre extra sin contraparte en el income
        # statement -- debe ignorarse, no romper el emparejamiento por fecha.
        quarterly_balance_sheet = pd.DataFrame(
            {"2026-07-31": [200.0], "2026-04-30": [100.0], "2026-01-31": [50.0]}, index=["Stockholders Equity"])

    result = fundamentals._fetch_ratio_trend(
        FakeTicker(), "quarterly_income_stmt", "Net Income",
        "quarterly_balance_sheet", "Stockholders Equity")
    assert result == [0.2, 0.15]  # 20/100 (04-30), 30/200 (07-31), en ese orden


def test_fetch_ratio_trend_skips_zero_denominator():
    import pandas as pd

    class FakeTicker:
        quarterly_income_stmt = pd.DataFrame({
            "2026-07-31": [30.0, 100.0], "2026-04-30": [20.0, 0.0],
        }, index=["Net Income", "Total Revenue"])

    result = fundamentals._fetch_ratio_trend(
        FakeTicker(), "quarterly_income_stmt", "Net Income", "quarterly_income_stmt", "Total Revenue")
    assert result is None  # el único punto con denominador válido no alcanza para una tendencia


def test_fetch_ratio_trend_missing_statement_is_none():
    class FakeTicker:
        pass  # sin quarterly_balance_sheet

    assert fundamentals._fetch_ratio_trend(
        FakeTicker(), "quarterly_income_stmt", "Net Income",
        "quarterly_balance_sheet", "Stockholders Equity") is None


def test_analyze_profitability_and_debt_blocks_include_ratio_trends():
    info = full_info()
    info["_trends"] = {
        "profitMargins": [0.20, 0.22, 0.25],
        "operatingMargins": None,
        "returnOnEquity": [0.30, 0.33, 0.35],
        "debtToEquity": [0.35, 0.38, 0.40],
        "currentRatio": [2.1, 2.0, 2.0],
    }
    with patch.object(fundamentals, "_fetch_info", return_value=info):
        result = fundamentals.analyze("AAPL")
    profitability = next(b for b in result["blocks"] if b["key"] == "profitability")
    debt = next(b for b in result["blocks"] if b["key"] == "debt")
    margin = next(m for m in profitability["metrics"] if m["key"] == "profitMargins")
    operating = next(m for m in profitability["metrics"] if m["key"] == "operatingMargins")
    roe = next(m for m in profitability["metrics"] if m["key"] == "returnOnEquity")
    de = next(m for m in debt["metrics"] if m["key"] == "debtToEquity")
    cr = next(m for m in debt["metrics"] if m["key"] == "currentRatio")
    assert margin["trend"] == [0.20, 0.22, 0.25]
    assert operating["trend"] is None
    assert roe["trend"] == [0.30, 0.33, 0.35]
    assert de["trend"] == [0.35, 0.38, 0.40]
    assert cr["trend"] == [2.1, 2.0, 2.0]


def test_analyze_growth_block_includes_trend_for_revenue_and_income():
    info = full_info(totalRevenue=96_221_000_000, netIncomeToCommon=26_422_000_000)
    info["_trends"] = {
        "totalRevenue": [68_127.0, 81_615.0, 96_221.0],
        "netIncomeToCommon": None,  # ej. datos insuficientes para ese campo puntual
    }
    with patch.object(fundamentals, "_fetch_info", return_value=info):
        result = fundamentals.analyze("NVDA")
    growth = next(b for b in result["blocks"] if b["key"] == "growth")
    revenue = next(m for m in growth["metrics"] if m["key"] == "totalRevenue")
    income = next(m for m in growth["metrics"] if m["key"] == "netIncomeToCommon")
    revenue_growth_pct = next(m for m in growth["metrics"] if m["key"] == "revenueGrowth")
    assert revenue["trend"] == [68_127.0, 81_615.0, 96_221.0]
    assert income["trend"] is None
    assert revenue_growth_pct["trend"] is None  # campos sin serie histórica nunca traen "trend"


def test_fetch_info_fetches_breakdown_for_equity():
    class FakeTicker:
        info = {"quoteType": "EQUITY", "symbol": "AAPL"}

    with patch("yfinance.Ticker", return_value=FakeTicker()), \
         patch.object(fundamentals, "_fetch_recommendations_breakdown", return_value={"strong_buy": 0, "buy": 1, "hold": 0, "sell": 0, "strong_sell": 0}) as mock_breakdown:
        info = fundamentals._fetch_info("AAPL")
    mock_breakdown.assert_called_once()
    assert info["_recommendations_breakdown"] == {"strong_buy": 0, "buy": 1, "hold": 0, "sell": 0, "strong_sell": 0}


def test_analyze_no_analyst_coverage():
    info = full_info(recommendationKey=None, numberOfAnalystOpinions=0, targetMeanPrice=None)
    with patch.object(fundamentals, "_fetch_info", return_value=info):
        result = fundamentals.analyze("SMALLCAP")
    assert result["analysts"] == {"label": "Sin cobertura", "count": 0, "breakdown": None, "target": None,
                                  "target_low": None, "target_high": None, "upside_pct": None}


def estado(result, key):
    return next(i for i in result["checks"]["items"] if i["key"] == key)


def revisar(ticker="XYZ", **overrides):
    with patch.object(fundamentals, "_fetch_info", return_value=full_info(**overrides)):
        return fundamentals.analyze(ticker)


def test_caja_libre_negativa_sin_dato_operativo_es_alerta():
    # Sin flujo operativo, una caja libre negativa no se puede distinguir de quema de
    # caja real: se marca por precaución, junto con la deuda.
    result = revisar("ORCL", debtToEquity=251.7, freeCashflow=-45_850_000_000)
    assert result["checks"]["label"] == "2 alertas" and result["checks"]["level"] == "red"
    assert estado(result, "debt")["state"] == "alert" and "252%" in estado(result, "debt")["text"]
    assert estado(result, "cash")["state"] == "alert"


def test_caja_libre_negativa_por_inversion_no_es_alerta():
    # Caso real (ORCL): deuda muy alta y caja libre negativa, pero flujo operativo
    # positivo. La caja libre negativa es inversión, no quema: solo la deuda alerta.
    result = revisar("ORCL", debtToEquity=251.7, freeCashflow=-45_850_000_000, operatingCashflow=46_940_000_000)
    assert result["checks"]["label"] == "1 alerta"
    assert estado(result, "debt")["state"] == "alert"
    caja = estado(result, "cash")
    assert caja["state"] == "note" and "por inversión" in caja["text"] and "46.94B" in caja["text"]


def test_quema_de_caja_real_es_alerta():
    result = revisar(freeCashflow=-2_000_000_000, operatingCashflow=-500_000_000)
    assert estado(result, "cash")["state"] == "alert" and "Quema caja" in estado(result, "cash")["text"]


def test_deuda_alta_en_sector_donde_es_normal_se_informa_sin_alertar():
    for sector in ("Utilities", "Real Estate", "Financial Services"):
        result = revisar("NEE", sector=sector, debtToEquity=250.0)
        deuda = estado(result, "debt")
        assert deuda["state"] == "note" and "habitual en su sector" in deuda["text"]
        assert result["checks"]["alerts"] == 0
        metrica = next(m for b in result["blocks"] if b["key"] == "debt" for m in b["metrics"] if m["key"] == "debtToEquity")
        assert metrica["status"] == "yellow"                          # el punto de color dice lo mismo


def test_deuda_alta_en_sector_normal_es_alerta():
    result = revisar(sector="Technology", debtToEquity=250.0)
    assert estado(result, "debt")["state"] == "alert"
    metrica = next(m for b in result["blocks"] if b["key"] == "debt" for m in b["metrics"] if m["key"] == "debtToEquity")
    assert metrica["status"] == "red"


def test_perdidas_son_alerta_aunque_lo_demas_vaya_bien():
    # Caso real (INTC): pierde dinero pero crece, con deuda baja y caja positiva.
    result = revisar("INTC", profitMargins=-0.20, returnOnEquity=-0.10, revenueGrowth=0.25, debtToEquity=49.0)
    assert result["checks"]["label"] == "1 alerta"
    assert estado(result, "profit") == {"key": "profit", "title": "Ganancias", "state": "alert", "text": "Pierde dinero: margen neto -20.0%"}


def test_caja_no_se_revisa_en_financieras():
    # En un banco el flujo de caja incluye depósitos y préstamos: un negativo no es quema.
    result = revisar("NU", sector="Financial Services", freeCashflow=-600_000_000, operatingCashflow=-9_000_000_000)
    assert estado(result, "cash")["state"] == "unknown" and "No aplica" in estado(result, "cash")["text"]
    assert result["checks"]["alerts"] == 0 and result["checks"]["reviewed"] == 2


def test_patrimonio_negativo_no_se_interpreta_como_deuda_baja():
    result = revisar(debtToEquity=-20.0)
    assert estado(result, "debt")["state"] == "unknown" and "Patrimonio negativo" in estado(result, "debt")["text"]


def test_sin_datos_no_hay_nada_que_revisar():
    with patch.object(fundamentals, "_fetch_info", return_value={"quoteType": "EQUITY", "trailingPE": 20.0}):
        result = fundamentals.analyze("THIN")
    assert result["checks"]["level"] == "none" and result["checks"]["label"] == "Sin datos para revisar"
    assert all(i["state"] == "unknown" for i in result["checks"]["items"])


# ── Flujo de caja libre calculado de los estados (no el campo de Yahoo) ──

def flujo_trimestral(valores, fila="Free Cash Flow"):
    import pandas as pd
    fechas = pd.to_datetime(["2026-09-30", "2026-06-30", "2026-03-31", "2025-12-31", "2025-09-30"][:len(valores)])
    return pd.DataFrame([valores], index=[fila], columns=fechas)


def test_fcf_suma_los_ultimos_cuatro_trimestres():
    class FakeTicker:
        quarterly_cashflow = flujo_trimestral([18.63e9, 19.64e9, 15.80e9, 5.88e9, 25.66e9])

    fcf = fundamentals._free_cashflow(FakeTicker(), {})
    assert fcf["value"] == pytest.approx(59.95e9)                     # el quinto trimestre (el más viejo) queda fuera
    assert fcf["period"] == "12 meses hasta 2026-09-30"


def test_fcf_se_calcula_de_operativo_menos_capex_si_falta_la_fila():
    import pandas as pd

    class FakeTicker:
        quarterly_cashflow = pd.concat([flujo_trimestral([10.0, 10.0, 10.0, 10.0], "Operating Cash Flow"),
                                        flujo_trimestral([-3.0, -3.0, -3.0, -3.0], "Capital Expenditure")])

    assert fundamentals._free_cashflow(FakeTicker(), {})["value"] == pytest.approx(28.0)


def test_fcf_con_trimestres_incompletos_usa_el_ultimo_ejercicio_anual():
    import math

    class FakeTicker:
        quarterly_cashflow = flujo_trimestral([5.0, math.nan, 4.0, 3.0, math.nan])   # no hay 4 seguidos

    anual = {"cashflow": {"2024-12-31": {"Operating Cash Flow": 90.0, "Capital Expenditure": -20.0},
                          "2025-12-31": {"Operating Cash Flow": 100.0, "Capital Expenditure": -30.0}}}
    fcf = fundamentals._free_cashflow(FakeTicker(), anual)
    assert fcf["value"] == 70.0 and fcf["period"].startswith("ejercicio anual cerrado el 2025-12-31")
    assert fundamentals._free_cashflow(object(), {}) is None


def test_fcf_de_estados_en_otra_moneda_se_pasa_a_la_del_resumen():
    # Caso real (VALE): el resumen de Yahoo viene en BRL y los estados en USD. El flujo
    # operativo de 12 meses de ambos (49.85 vs 9.51) delata la diferencia.
    import pandas as pd

    class FakeTicker:
        quarterly_cashflow = pd.concat([flujo_trimestral([1.07, 1.17, 0.69, 0.51]),
                                        flujo_trimestral([2.52, 2.41, 1.88, 2.70], "Operating Cash Flow")])

    fcf = fundamentals._free_cashflow(FakeTicker(), {}, info_ocf=49.85)
    assert fcf["value"] == pytest.approx(3.44 * 49.85 / 9.51)
    assert "convertido" in fcf["period"]
    # Misma moneda: los dos flujos operativos coinciden y no se toca nada.
    assert fundamentals._free_cashflow(FakeTicker(), {}, info_ocf=9.6) == {"value": pytest.approx(3.44), "period": "12 meses hasta 2026-09-30"}


def test_la_ficha_usa_el_fcf_de_los_estados_y_no_el_de_yahoo():
    # Caso real: Yahoo daba a GOOGL -1.2 B de "free cash flow" con ~20 B reales.
    info = full_info(freeCashflow=-1_162_000_000, operatingCashflow=179_550_000_000, financialCurrency="USD")
    info["_fcf"] = {"value": 19_750_000_000, "period": "12 meses hasta 2026-09-30"}
    with patch.object(fundamentals, "_fetch_info", return_value=info):
        result = fundamentals.analyze("GOOGL")
    fila = next(m for b in result["blocks"] for m in b["metrics"] if m["key"] == "freeCashflow")
    assert fila["value"] == 19_750_000_000 and fila["status"] == "green"
    assert "12 meses hasta 2026-09-30" in fila["explanation"]
    assert estado(result, "cash") == {"key": "cash", "title": "Caja", "state": "ok",
                                      "text": "Genera caja libre: 19.75B USD (12 meses hasta 2026-09-30)"}
    # Si de los estados no sale un número, se dice "Sin dato": no se vuelve al de Yahoo.
    info["_fcf"] = None
    with patch.object(fundamentals, "_fetch_info", return_value=info):
        result = fundamentals.analyze("GOOGL", force=True)
    fila = next(m for b in result["blocks"] for m in b["metrics"] if m["key"] == "freeCashflow")
    assert fila["display"] == "Sin dato" and estado(result, "cash")["state"] == "unknown"


def test_el_crecimiento_se_rotula_como_un_solo_trimestre():
    result = revisar()
    etiquetas = {m["key"]: m["label"] for b in result["blocks"] for m in b["metrics"]}
    assert "último trimestre" in etiquetas["revenueGrowth"] and "último trimestre" in etiquetas["earningsGrowth"]


def test_analyze_error_propagates_as_field():
    with patch.object(fundamentals, "_fetch_info", side_effect=fundamentals.FundamentalsError("sin datos")):
        result = fundamentals.analyze("XXXX")
    assert result["error"] == "sin datos"


def test_cache_avoids_second_fetch():
    with patch.object(fundamentals, "_fetch_info", return_value=full_info()) as mock:
        fundamentals.analyze("AAPL")
        fundamentals.analyze("AAPL")
        assert mock.call_count == 1
        fundamentals.analyze("AAPL", force=True)
        assert mock.call_count == 2


def test_dividend_yield_uses_explicit_rate_not_ambiguous_provider_units():
    for upstream in (0.33, 0.0033):
        info = fundamentals._normalize_info(full_info(dividendYield=upstream, dividendRate=1.10, currentPrice=332.41))
        metric = next(m for b in fundamentals._build_blocks(info) for m in b["metrics"] if m["key"] == "dividendYield")
        assert metric["display"] == "0.33%"
        assert "Calculado" in metric["explanation"]


def test_missing_dividend_rate_is_not_guessed_and_zero_is_valid():
    assert fundamentals._normalize_info(full_info())["dividendYield"] is None
    assert fundamentals._normalize_info(full_info(dividendRate=0))["dividendYield"] == 0


def test_invalid_ratios_and_nonfinite_values_are_not_scored_as_bargains():
    info = fundamentals._normalize_info(full_info(trailingPE=-5, debtToEquity=-20, profitMargins=float("nan"), freeCashflow=float("inf")))
    metrics = {m["key"]: m for b in fundamentals._build_blocks(info) for m in b["metrics"]}
    assert metrics["trailingPE"]["display"] == "No interpretable"
    assert metrics["debtToEquity"]["status"] == "none"
    assert metrics["profitMargins"]["display"] == "Sin dato"
    assert info["freeCashflow"] is None


def test_money_currency_and_debt_percentage_are_explicit():
    info = fundamentals._normalize_info(full_info(financialCurrency="EUR", currency="GBP"))
    metrics = {m["key"]: m for b in fundamentals._build_blocks(info) for m in b["metrics"]}
    assert metrics["freeCashflow"]["display"].endswith("EUR")
    assert metrics["marketCap"]["display"].endswith("GBP")
    assert metrics["debtToEquity"]["display"] == "40.0%"
    assert all(m["explanation"] for m in metrics.values())


def color(result, clave):
    return next(m["status"] for b in result["blocks"] for m in b["metrics"] if m["key"] == clave)


def test_la_valoracion_no_lleva_color_por_umbral_fijo():
    # Un P/S alto es un margen alto (NVDA: 10 de P/S con 62 % de margen) y el PEG premia
    # cualquier crecimiento: ninguno de los dos dice por sí solo si la acción está cara.
    result = revisar(ticker="VAL1", priceToSalesTrailing12Months=16.0, trailingPegRatio=0.15)
    assert color(result, "priceToSalesTrailing12Months") == "none"
    assert color(result, "trailingPegRatio") == "none"
    assert color(result, "trailingPE") == "none"


def test_el_color_no_contradice_a_la_revision_basica():
    # Caja libre negativa con el negocio generando caja es inversión (amarillo), no quema.
    invierte = revisar(ticker="COL1", freeCashflow=-46e9, operatingCashflow=168e9)
    assert estado(invierte, "cash")["state"] == "note" and color(invierte, "freeCashflow") == "yellow"
    quema = revisar(ticker="COL2", freeCashflow=-2e9, operatingCashflow=-5e8)
    assert color(quema, "freeCashflow") == "red" and color(quema, "operatingCashflow") == "red"
    # En financieras la caja «no aplica»: tampoco se colorea.
    banco = revisar(ticker="COL3", sector="Financial Services", freeCashflow=-10e9, operatingCashflow=-10e9)
    assert color(banco, "freeCashflow") == "none" and color(banco, "operatingCashflow") == "none"
    # Un margen bajo pero positivo «gana dinero»: amarillo. Rojo solo si pierde.
    assert color(revisar(ticker="COL4", profitMargins=0.03), "profitMargins") == "yellow"
    assert color(revisar(ticker="COL5", profitMargins=-0.07), "profitMargins") == "red"


def test_rojo_en_crecimiento_solo_con_caida_real_y_payout_cero_sin_color():
    plano = revisar(ticker="COL6", revenueGrowth=-0.002, earningsGrowth=-0.03)
    assert color(plano, "revenueGrowth") == "yellow" and color(plano, "earningsGrowth") == "yellow"
    cae = revisar(ticker="COL7", revenueGrowth=-0.043, earningsGrowth=-0.44)
    assert color(cae, "revenueGrowth") == "red" and color(cae, "earningsGrowth") == "red"
    assert color(revisar(ticker="COL8", payoutRatio=0.0), "payoutRatio") == "none"
    assert color(revisar(ticker="COL9", payoutRatio=0.9), "payoutRatio") == "red"


def test_liquidez_baja_es_amarilla_donde_es_normal_del_negocio():
    assert color(revisar(ticker="COL10", currentRatio=0.99), "currentRatio") == "yellow"      # caso AMZN
    assert color(revisar(ticker="COL11", currentRatio=0.6), "currentRatio") == "red"
    assert color(revisar(ticker="COL12", sector="Utilities", currentRatio=0.53), "currentRatio") == "yellow"


# ── ETF y fondos ─────────────────────────────────────────────────────────────

def info_etf(**cambios):
    base = {
        "quoteType": "ETF", "longName": "Invesco QQQ Trust", "fundFamily": "Invesco", "category": "Large Growth",
        "currentPrice": 650.0, "currency": "USD", "trailingPE": 27.1, "yield": 0.0045, "totalAssets": 463.8e9,
        "netExpenseRatio": 0.18, "ytdReturn": 12.8, "threeYearAverageReturn": 0.1937, "fiveYearAverageReturn": 0.1138,
        "_fund": {
            "posiciones": [{"symbol": s, "name": s + " Inc", "weight": w} for s, w in
                           [("AAPL", 0.0816), ("NVDA", 0.08), ("MSFT", 0.0629), ("MU", 0.0447), ("AMZN", 0.0421),
                            ("AMD", 0.0369), ("TSLA", 0.0341), ("META", 0.0297), ("WMT", 0.0269), ("GOOGL", 0.0266),
                            ("COST", 0.02)]],
            "sectores": {"technology": 0.58, "communication_services": 0.11, "realestate": 0.0, "healthcare": 0.048},
            "ratios": {"Price/Earnings": 0.03516, "Price/Book": 0.1146, "Price/Sales": 0.16675},
            "operacion": {"Annual Report Expense Ratio": 0.0018, "Annual Holdings Turnover": 0.08},
        },
    }
    base.update(cambios)
    return base


def test_la_ficha_de_un_etf_muestra_lo_que_lleva_dentro():
    with patch.object(fundamentals, "_fetch_info", return_value=info_etf()):
        result = fundamentals.analyze("QQQ1")
    fondo = result["fund"]
    assert result["is_fund"] is True and result["blocks"] == [] and result["checks"] is None
    assert [p["symbol"] for p in fondo["top_holdings"]][:3] == ["AAPL", "NVDA", "MSFT"]
    assert len(fondo["top_holdings"]) == 10                                   # solo las diez mayores
    assert fondo["top_weight"] == pytest.approx(0.4655, abs=1e-4)
    assert [s["name"] for s in fondo["sectors"]] == ["Tecnología", "Comunicaciones", "Salud"]   # sin los de peso cero
    assert fondo["expense_ratio"] == 0.0018 and fondo["yield"] == 0.0045
    assert fondo["pe"] == 27.1
    assert fondo["pb"] == pytest.approx(8.73, abs=0.01)                        # Yahoo lo da invertido
    assert fondo["returns"] == {"ytd": pytest.approx(0.128), "three_year": 0.1937, "five_year": 0.1138}


def test_comision_del_resumen_si_falta_la_del_informe_y_etf_sin_datos_no_tiene_ficha():
    info = info_etf()
    info["_fund"]["operacion"] = {}
    with patch.object(fundamentals, "_fetch_info", return_value=info):
        assert fundamentals.analyze("QQQ2")["fund"]["expense_ratio"] == pytest.approx(0.0018)
    with patch.object(fundamentals, "_fetch_info", return_value={"quoteType": "ETF"}):
        assert fundamentals.analyze("QQQ3")["fund"] is None
    vacio = info_etf(_fund={"posiciones": [], "sectores": {}, "ratios": {}, "operacion": {}})
    with patch.object(fundamentals, "_fetch_info", return_value=vacio):
        assert fundamentals.analyze("QQQ4")["fund"] is None
