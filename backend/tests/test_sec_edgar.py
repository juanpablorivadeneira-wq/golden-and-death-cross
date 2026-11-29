"""SEC EDGAR: lectura de los hechos XBRL, y cómo se combinan con lo de Yahoo.

Los números de los ejemplos son los reales de Nvidia, Amazon y Apple (en millones)."""
from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app import fundamental_research, fundamentals, market, sec_edgar

EPOCA = date(1970, 1, 1)


def dia(fecha):
    return (date.fromisoformat(fecha) - EPOCA).days


def hecho(ini, fin, val, filed, form="10-Q"):
    return {"start": ini, "end": fin, "val": val, "filed": filed, "form": form}


def gaap(unidad="USD", **etiquetas):
    return {etiqueta: {"units": {unidad: hechos}} for etiqueta, hechos in etiquetas.items()}


# ── EPS por ejercicio ───────────────────────────────────────────────────────
EPS_NVDA = gaap("USD/shares", EarningsPerShareDiluted=[
    hecho("2021-02-01", "2022-01-30", 3.85, "2022-03-18", "10-K"),
    hecho("2021-02-01", "2022-01-30", 3.85, "2024-02-21", "10-K"),
    hecho("2022-01-31", "2023-01-29", 1.74, "2023-02-24", "10-K"),
    hecho("2022-01-31", "2023-01-29", 0.17, "2025-02-26", "10-K"),     # ya con el split 10:1 de 2024
    hecho("2023-01-30", "2024-01-28", 11.93, "2024-02-21", "10-K"),
    hecho("2023-01-30", "2024-01-28", 1.19, "2026-02-25", "10-K"),
    hecho("2024-01-29", "2025-01-26", 2.94, "2026-02-25", "10-K"),
    hecho("2024-10-28", "2025-01-26", 0.89, "2025-02-26", "10-K"),     # un trimestre: no es un ejercicio
    hecho("2024-01-29", "2025-01-26", 9.99, "2026-03-01", "8-K"),      # no es un informe anual
])


def test_eps_toma_el_ultimo_informe_anual_que_incluye_cada_ejercicio():
    assert sec_edgar.eps_por_ejercicio(EPS_NVDA) == [
        {"fin": "2022-01-30", "val": 3.85, "filed": "2024-02-21"},
        {"fin": "2023-01-29", "val": 0.17, "filed": "2025-02-26"},
        {"fin": "2024-01-28", "val": 1.19, "filed": "2026-02-25"},
        {"fin": "2025-01-26", "val": 2.94, "filed": "2026-02-25"},
    ]


def test_eps_diluido_manda_y_el_basico_rellena_lo_que_falte():
    datos = {**gaap("USD/shares", EarningsPerShareDiluted=[hecho("2023-01-01", "2023-12-31", 5.0, "2024-02-01", "10-K")]),
             **gaap("USD/shares", EarningsPerShareBasic=[hecho("2023-01-01", "2023-12-31", 5.2, "2024-02-01", "10-K"),
                                                         hecho("2022-01-01", "2022-12-31", 4.1, "2023-02-01", "10-K")])}
    assert [(e["fin"], e["val"]) for e in sec_edgar.eps_por_ejercicio(datos)] == [("2022-12-31", 4.1), ("2023-12-31", 5.0)]


def test_eps_de_la_sec_se_ajusta_por_los_splits_posteriores_a_cada_informe():
    yahoo = {"2023-01-31": 0.17, "2024-01-31": 1.19, "2025-01-31": 2.94}
    splits = [(dia("2021-07-20"), 4.0), (dia("2024-06-10"), 10.0)]
    eps, de_la_sec = fundamental_research.eps_historico(yahoo, sec_edgar.eps_por_ejercicio(EPS_NVDA), splits)
    # 3.85 se presentó (feb 2024) antes del split 10:1 de junio de 2024 y después del 4:1 de 2021.
    assert eps == {"2022-01-30": pytest.approx(0.385), **yahoo}
    assert de_la_sec == {dia("2022-01-30")}


def test_eps_de_la_sec_no_se_usa_si_no_cuadra_con_yahoo():
    yahoo = {"2023-01-31": 0.17, "2024-01-31": 1.19}
    sec = sec_edgar.eps_por_ejercicio(EPS_NVDA)
    otra_empresa = fundamental_research.eps_historico({"2023-01-31": 4.0, "2024-01-31": 5.0}, sec, [])
    assert otra_empresa == ({"2023-01-31": 4.0, "2024-01-31": 5.0}, set())          # no coincide: fuera
    sin_comunes = fundamental_research.eps_historico({"2030-12-31": 1.0}, sec, [])
    assert sin_comunes == ({"2030-12-31": 1.0}, set())                              # nada que comprobar: fuera
    sin_splits = fundamental_research.eps_historico(yahoo, sec, None)
    assert sin_splits == (yahoo, set())                                             # fuente sin splits: fuera


def test_ejercicios_anteriores_a_los_precios_guardados_no_se_usan():
    yahoo = {"2023-01-31": 0.17, "2024-01-31": 1.19, "2025-01-31": 2.94}
    splits = [(dia("2024-06-10"), 10.0)]
    # El ejercicio 2022 se presentó en feb 2024; si los precios empiezan después, un split
    # anterior podría faltar en la lista y el valor no sería comparable.
    eps, de_la_sec = fundamental_research.eps_historico(yahoo, sec_edgar.eps_por_ejercicio(EPS_NVDA), splits,
                                                        primer_dia=dia("2024-12-01"))
    assert eps == yahoo and de_la_sec == set()


# ── Flujo de caja de 12 meses ───────────────────────────────────────────────
def test_doce_meses_con_acumulados_del_ejercicio():
    operativo = gaap(NetCashProvidedByUsedInOperatingActivities=[
        hecho("2025-01-27", "2025-07-27", 42779, "2025-08-27"),
        hecho("2025-01-27", "2025-10-26", 66530, "2025-11-19"),
        hecho("2025-01-27", "2026-01-25", 102718, "2026-02-25", "10-K"),
        hecho("2026-01-26", "2026-04-26", 50344, "2026-05-20"),
        hecho("2026-01-26", "2026-07-26", 74421, "2026-08-26"),
    ])
    periodos = sec_edgar._periodos(operativo, "NetCashProvidedByUsedInOperatingActivities", "USD")
    # ejercicio anterior + acumulado de este año − el mismo acumulado un año antes
    assert sec_edgar._doce_meses(periodos) == 102718 + 74421 - 42779
    assert sec_edgar._doce_meses(periodos, "2026-01-25") == 102718
    assert sec_edgar._doce_meses(periodos, "2026-04-26") is None        # falta el acumulado de abril de 2025
    assert sec_edgar._doce_meses([]) is None


FLUJO_AMZN = gaap(
    NetCashProvidedByUsedInOperatingActivities=[
        hecho("2024-01-01", "2024-12-31", 115877, "2025-02-07", "10-K"),
        hecho("2025-01-01", "2025-12-31", 139514, "2026-02-06", "10-K"),
        hecho("2025-10-01", "2026-09-30", 168300, "2026-10-30"),        # Amazon presenta los 12 meses
        hecho("2026-07-01", "2026-09-30", 42422, "2026-10-30"),
    ],
    PaymentsToAcquirePropertyPlantAndEquipment=[                        # etiqueta que dejó de usar en 2017
        hecho("2016-01-01", "2016-12-31", 6737, "2017-02-10", "10-K"),
    ],
    PaymentsToAcquireProductiveAssets=[
        hecho("2024-01-01", "2024-12-31", 82999, "2025-02-07", "10-K"),
        hecho("2025-01-01", "2025-12-31", -131819, "2026-02-06", "10-K"),   # el signo no importa
        hecho("2025-10-01", "2026-09-30", 215192, "2026-10-30"),
    ])


def test_flujo_de_caja_usa_la_etiqueta_vigente_y_trae_los_ejercicios_para_comprobar():
    assert sec_edgar.flujo_de_caja(FLUJO_AMZN) == {
        "ocf": 168300, "capex": 215192, "hasta": "2026-09-30",
        "anual": {"2024-12-31": {"ocf": 115877, "capex": 82999},
                  "2025-12-31": {"ocf": 139514, "capex": 131819}}}
    assert sec_edgar.flujo_de_caja({}) is None
    sin_capex_al_dia = gaap(NetCashProvidedByUsedInOperatingActivities=FLUJO_AMZN["NetCashProvidedByUsedInOperatingActivities"]["units"]["USD"],
                            PaymentsToAcquirePropertyPlantAndEquipment=FLUJO_AMZN["PaymentsToAcquirePropertyPlantAndEquipment"]["units"]["USD"])
    assert sec_edgar.flujo_de_caja(sin_capex_al_dia) is None


def anual_yahoo(ocf=139514, capex=-131819):
    return {"cashflow": {"2025-12-31": {"Operating Cash Flow": ocf, "Capital Expenditure": capex}}}


def test_el_flujo_de_la_sec_reemplaza_al_de_yahoo_cuando_miden_lo_mismo():
    sec = {"flujo": sec_edgar.flujo_de_caja(FLUJO_AMZN)}
    viejo = {"value": 7695, "hasta": "2025-12-31", "ocf": None, "anual": True, "period": "ejercicio anual…"}
    elegido = fundamentals._fcf_de_la_sec(viejo, sec, anual_yahoo())
    assert elegido["value"] == 168300 - 215192 and elegido["ocf"] == 168300
    assert elegido["period"].startswith("12 meses hasta 2026-09-30") and "SEC" in elegido["period"]
    # También cuando Yahoo trae los mismos 12 meses (fechados a fin de mes) o no trae nada.
    mismo = {"value": -46000, "hasta": "2026-09-30", "ocf": 168300, "period": "12 meses hasta 2026-09-30"}
    assert fundamentals._fcf_de_la_sec(mismo, sec, anual_yahoo())["value"] == 168300 - 215192
    assert fundamentals._fcf_de_la_sec(None, sec, anual_yahoo())["value"] == 168300 - 215192


def test_el_flujo_de_la_sec_no_se_usa_si_no_se_puede_comprobar_o_va_atrasado():
    sec = {"flujo": sec_edgar.flujo_de_caja(FLUJO_AMZN)}
    yahoo = {"value": -40000, "hasta": "2026-09-30", "ocf": 168300, "period": "12 meses hasta 2026-09-30"}
    assert fundamentals._fcf_de_la_sec(yahoo, sec, anual_yahoo(capex=-100000)) is None     # otra definición de inversión
    assert fundamentals._fcf_de_la_sec(yahoo, sec, anual_yahoo(ocf=150000)) is None        # otro flujo operativo
    assert fundamentals._fcf_de_la_sec(yahoo, sec, {"cashflow": {}}) is None               # nada en común
    assert fundamentals._fcf_de_la_sec(yahoo, sec, {"cashflow": {"2023-12-31": {"Operating Cash Flow": 1, "Capital Expenditure": -1}}}) is None
    assert fundamentals._fcf_de_la_sec(yahoo, None, anual_yahoo()) is None
    assert fundamentals._fcf_de_la_sec(yahoo, {"flujo": None, "eps": []}, anual_yahoo()) is None
    adelantado = {**yahoo, "hasta": "2026-12-31"}                                          # Yahoo ya tiene otro trimestre
    assert fundamentals._fcf_de_la_sec(adelantado, sec, anual_yahoo()) is None


def test_con_el_flujo_de_la_sec_la_ficha_muestra_operativo_y_libre_del_mismo_periodo():
    info = fundamentals._normalize_info({
        "quoteType": "EQUITY", "operatingCashflow": 139_000, "financialCurrency": "USD",
        "_fcf": {"value": -46_892, "ocf": 168_300, "period": "12 meses hasta 2026-09-30, según los informes presentados a la SEC"}})
    assert info["freeCashflow"] == -46_892 and info["operatingCashflow"] == 168_300
    caja = next(i for i in fundamentals._checks(info)["items"] if i["key"] == "cash")
    assert caja["state"] == "note" and "12 meses hasta 2026-09-30" in caja["text"] and "SEC" not in caja["text"]


# ── P/E promedio con la historia larga ──────────────────────────────────────
def precios(desde, dias, cierre):
    inicio = date.fromisoformat(desde)
    return [SimpleNamespace(t=((inicio + timedelta(days=i)) - EPOCA).days * 86400, c=cierre) for i in range(dias)]


def eps_sec(desde, hasta, valor=5.0):
    return [{"fin": f"{anio}-12-31", "val": valor, "filed": f"{anio + 1}-02-01"} for anio in range(desde, hasta + 1)]


def test_el_pe_promedio_pasa_de_3_a_10_anos_con_la_sec():
    barras = precios("2016-03-01", 3650, 100.0)
    entradas = {"eps": {"2022-12-31": 5.0, "2023-12-31": 5.0, "2024-12-31": 5.0}, "trailing_eps": 5.0, "trailing_pe": 30.0}
    corto = fundamental_research.pe_vs_average(entradas, barras, [])
    largo = fundamental_research.pe_vs_average({**entradas, "sec_eps": eps_sec(2015, 2024)}, barras, [])
    assert corto["years"] == pytest.approx(3.2, abs=0.2) and corto["source"] == "Yahoo"
    # 2015 se presentó en feb 2016, antes del primer precio guardado: empieza en el cierre de 2016.
    assert largo["years"] == pytest.approx(9.2, abs=0.2) and largo["source"] == "Yahoo + SEC EDGAR"
    assert largo["average"] == pytest.approx(20.0) and largo["reliable"] is True
    assert fundamental_research.pe_vs_average({**entradas, "sec_eps": eps_sec(2015, 2024)}, barras) == corto   # sin splits conocidos


def test_un_ejercicio_con_perdidas_corta_el_promedio_en_vez_de_anularlo():
    barras = precios("2016-03-01", 3650, 100.0)
    sec = eps_sec(2016, 2024)
    sec[3]["val"] = -1.0                        # pérdidas en 2019
    entradas = {"eps": {"2022-12-31": 5.0, "2023-12-31": 5.0, "2024-12-31": 5.0}, "trailing_eps": 5.0,
                "trailing_pe": 30.0, "sec_eps": sec}
    out = fundamental_research.pe_vs_average(entradas, barras, [])
    assert out["years"] == pytest.approx(5.2, abs=0.2)        # desde el cierre de 2020
    assert out["average"] == pytest.approx(20.0)


def test_si_el_promedio_largo_no_es_fiable_se_entrega_el_corto():
    barras = precios("2016-03-01", 3650, 100.0)
    sec = [{"fin": f"{2016 + i}-12-31", "val": 0.05 * 2.2 ** i, "filed": f"{2017 + i}-02-01"} for i in range(6)]   # crecía 120 % al año
    entradas = {"eps": {"2022-12-31": 5.0, "2023-12-31": 5.0, "2024-12-31": 5.0}, "trailing_eps": 5.0,
                "trailing_pe": 30.0, "sec_eps": sec + [{"fin": "2022-12-31", "val": 5.0, "filed": "2023-02-01"}]}
    out = fundamental_research.pe_vs_average(entradas, barras, [])
    assert out["source"] == "Yahoo" and out["reliable"] is True and out["years"] < 4


def test_promedio_arrastrado_por_pocos_dias_extremos_se_marca():
    barras = precios("2021-06-01", 1500, 100.0)
    # Un ejercicio casi sin ganancias: P/E de miles durante meses, que sube el promedio muy por encima de lo típico.
    out = fundamental_research.pe_vs_average(
        {"eps": {"2021-12-31": 5.0, "2022-12-31": 0.02, "2023-12-31": 5.0, "2024-12-31": 5.0}, "trailing_pe": 20.0}, barras)
    assert out["reliable"] is False and out["average"] > 2 * 20


# ── Descarga y copia ────────────────────────────────────────────────────────
@pytest.fixture
def sec_encendida(tmp_db, monkeypatch):
    from app.config import get_settings
    monkeypatch.setenv("SEC_EDGAR", "true")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def respuestas(url):
    if url == sec_edgar.TICKERS_URL:
        return {"0": {"cik_str": 1018724, "ticker": "AMZN", "title": "AMAZON COM INC"},
                "1": {"cik_str": 1067983, "ticker": "BRK-B", "title": "BERKSHIRE"}}
    assert url == sec_edgar.FACTS_URL.format(cik=1018724) and url.endswith("CIK0001018724.json")
    return {"cik": 1018724, "facts": {"us-gaap": FLUJO_AMZN}}


def test_datos_se_bajan_una_vez_al_dia(sec_encendida):
    with patch.object(sec_edgar, "_descargar", side_effect=respuestas) as descarga:
        primero = sec_edgar.datos("amzn")
        assert primero["flujo"]["hasta"] == "2026-09-30" and primero["eps"] == []
        assert sec_edgar.datos("AMZN") == primero
        assert descarga.call_count == 2             # la lista de tickers y la empresa, una vez cada una
        sec_edgar.datos("AMZN", force=True)
        assert descarga.call_count == 3             # la lista de tickers vale un mes


def test_empresa_que_no_presenta_en_la_sec_no_se_vuelve_a_buscar(sec_encendida):
    with patch.object(sec_edgar, "_descargar", side_effect=respuestas) as descarga:
        assert sec_edgar.datos("SAN.MC") is None
        assert sec_edgar.datos("SAN.MC") is None
        assert descarga.call_count == 1
        assert sec_edgar._cik("BRK.B") == 1067983   # la SEC escribe BRK-B


def test_si_la_sec_falla_la_ficha_sigue_y_se_reintenta(sec_encendida):
    with patch.object(sec_edgar, "_descargar", side_effect=ConnectionError("sin red")) as descarga:
        assert sec_edgar.datos("AMZN") is None
        assert sec_edgar.datos("AMZN") is None
        assert descarga.call_count == 2             # un fallo no se guarda


def test_empresa_listada_pero_sin_datos_se_recuerda(sec_encendida):
    import httpx

    def sin_datos(url):
        if url == sec_edgar.TICKERS_URL:
            return respuestas(url)
        pedido = httpx.Request("GET", url)
        raise httpx.HTTPStatusError("404", request=pedido, response=httpx.Response(404, request=pedido))

    with patch.object(sec_edgar, "_descargar", side_effect=sin_datos) as descarga:
        assert sec_edgar.datos("AMZN") is None
        assert sec_edgar.datos("AMZN") is None
        assert descarga.call_count == 2             # la lista y un único 404


def test_eps_pequeno_que_no_cuadra_no_pasa_por_redondeo():
    sec = [{"fin": "2023-12-31", "val": 0.02, "filed": "2024-02-01"}, {"fin": "2022-12-31", "val": 0.5, "filed": "2023-02-01"}]
    assert fundamental_research.eps_historico({"2023-12-31": 0.04}, sec, []) == ({"2023-12-31": 0.04}, set())
    eps, de_la_sec = fundamental_research.eps_historico({"2023-12-31": 0.03}, sec, [])     # un centavo: redondeo
    assert "2022-12-31" in eps and de_la_sec


def test_sec_apagada_no_consulta(tmp_db):
    with patch.object(sec_edgar, "_descargar") as descarga:
        assert sec_edgar.datos("AMZN") is None
    descarga.assert_not_called()


# ── La ficha guarda en disco sus dos partes ─────────────────────────────────
def ticker_falso(con_estados=True):
    import pandas as pd
    consultas = {"info": 0}

    class Falso:
        @property
        def info(self):
            consultas["info"] += 1
            return {"quoteType": "EQUITY", "symbol": "AAPL", "trailingPE": 25.0, "currency": "USD", "financialCurrency": "USD"}

        if con_estados:
            income_stmt = pd.DataFrame({pd.Timestamp("2025-12-31"): {"Total Revenue": 100.0, "Diluted EPS": 5.0}})

    return Falso(), consultas


def test_la_ficha_no_vuelve_a_yahoo_mientras_lo_guardado_sirva(tmp_db):
    falso, consultas = ticker_falso()
    desglose = {"strong_buy": 1, "buy": 2, "hold": 3, "sell": 0, "strong_sell": 0}
    with patch("yfinance.Ticker", return_value=falso), \
         patch.object(fundamentals, "_fetch_recommendations_breakdown", return_value=desglose) as analistas:
        primera = fundamentals._fetch_info("AAPL")
        segunda = fundamentals._fetch_info("AAPL")
        assert consultas["info"] == 1 and analistas.call_count == 1
        assert segunda["_annual"] == primera["_annual"] and segunda["_recommendations_breakdown"] == desglose
        assert segunda["_annual"]["income_stmt"]["2025-12-31"]["Diluted EPS"] == 5.0
        fundamentals._fetch_info("AAPL", force=True)        # el botón de refrescar la ficha
        assert consultas["info"] == 2 and analistas.call_count == 2


def test_el_resumen_caduca_con_el_mercado_y_los_estados_duran_un_dia(tmp_db, monkeypatch):
    falso, consultas = ticker_falso()
    with patch("yfinance.Ticker", return_value=falso), \
         patch.object(fundamentals, "_fetch_recommendations_breakdown", return_value=None) as analistas:
        fundamentals._fetch_info("AAPL")
        monkeypatch.setattr(market, "vigente", lambda *a, **k: False)       # abrió el mercado
        fundamentals._fetch_info("AAPL")
        assert consultas["info"] == 2 and analistas.call_count == 1        # precio nuevo, estados los mismos
        monkeypatch.setattr(fundamentals, "VIGENCIA_ESTADOS", 0)
        fundamentals._fetch_info("AAPL")
        assert analistas.call_count == 2


def test_estados_vacios_por_un_fallo_de_yahoo_no_se_guardan(tmp_db):
    falso, _ = ticker_falso(con_estados=False)
    with patch("yfinance.Ticker", return_value=falso), \
         patch.object(fundamentals, "_fetch_recommendations_breakdown", return_value=None) as analistas:
        fundamentals._fetch_info("AAPL")
        fundamentals._fetch_info("AAPL")
        assert analistas.call_count == 2


def test_la_ficha_dice_cuando_se_bajo_cada_parte(tmp_db):
    falso, _ = ticker_falso()
    fundamentals.clear_cache()
    with patch("yfinance.Ticker", return_value=falso), \
         patch.object(fundamentals, "_fetch_recommendations_breakdown", return_value=None):
        ficha = fundamentals.analyze("AAPL")
    fundamentals.clear_cache()
    assert set(ficha["as_of"]) == {"info", "estados"}
    assert all(momento.endswith("+00:00") for momento in ficha["as_of"].values())
