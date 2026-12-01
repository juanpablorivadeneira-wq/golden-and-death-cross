"""La guía de lectura ordena los datos de la ficha en seis preguntas y señala por cuál
empezar. No pone nota: estas pruebas fijan qué pregunta destaca en cada tipo de empresa."""
from app import guia_lectura
from app.guia_lectura import DECIDE, MIRAR, NORMAL


def ficha(sector="Technology", precio=100.0, analistas=None, comparacion=None, **valores):
    base = {"profitMargins": 0.20, "freeCashflow": 9e9, "operatingCashflow": 12e9, "netIncomeToCommon": 10e9,
            "debtToEquity": 40.0, "currentRatio": 1.8, "revenueGrowth": 0.08, "earningsGrowth": 0.10,
            "trailingPE": 25.0, "priceToSalesTrailing12Months": 5.0, "returnOnEquity": 0.2}
    base.update(valores)
    metricas = [{"key": clave, "value": valor, "display": "sin dato" if valor is None else f"{valor:g}"}
                for clave, valor in base.items()]
    for m in metricas:
        if m["key"] == "trailingPE":
            m["compare"] = comparacion
    return {"error": None, "is_fund": False, "sector": sector, "price": precio,
            "analysts": analistas or {"target": 120.0, "target_low": 90.0, "target_high": 140.0},
            "blocks": [{"metrics": metricas}]}


def niveles(resultado):
    return {item["key"]: item["level"] for item in resultado["items"]}


def test_seis_preguntas_en_orden_y_sin_nota():
    guia = guia_lectura.construir(ficha())
    assert [i["key"] for i in guia["items"]] == ["ganancias", "aguante", "crecimiento", "precio", "mercado", "analistas"]
    assert [i["n"] for i in guia["items"]] == [1, 2, 3, 4, 5, 6]
    assert set(guia) == {"items", "focus"}                     # ni puntaje ni veredicto
    assert all(i["reading"] for i in guia["items"])


def test_empresa_sin_nada_llamativo_no_tiene_foco():
    guia = guia_lectura.construir(ficha())
    assert guia["focus"] is None
    assert set(niveles(guia).values()) == {NORMAL}


def test_pe_bajo_con_mucho_crecimiento_el_foco_es_lo_que_supone_el_mercado():
    # Caso NVDA: el promedio propio no es comparable, así que «bajo» sale del rango general.
    guia = guia_lectura.construir(ficha(trailingPE=16.0, revenueGrowth=1.03, earningsGrowth=1.07,
                                        comparacion={"average": 51.9, "diff_pct": -69.0, "years": 10, "reliable": False}))
    assert guia["focus"] == "mercado"
    assert niveles(guia)["crecimiento"] == MIRAR
    precio = next(i for i in guia["items"] if i["key"] == "precio")
    assert "no sirve de vara" in precio["reading"]


def test_ventas_cayendo_el_foco_es_el_crecimiento():
    # Caso NKE: P/E bajo contra su promedio y ventas en caída; gana la primera en el orden.
    guia = guia_lectura.construir(ficha(trailingPE=17.9, revenueGrowth=-0.043, earningsGrowth=-0.021,
                                        comparacion={"average": 35.4, "diff_pct": -49.0, "years": 10, "reliable": True}))
    assert guia["focus"] == "crecimiento"
    assert niveles(guia)["mercado"] == DECIDE


def test_caja_libre_negativa_por_inversion_el_foco_son_las_ganancias():
    # Caso AMZN.
    guia = guia_lectura.construir(ficha(freeCashflow=-46e9, operatingCashflow=168e9))
    assert guia["focus"] == "ganancias"
    assert "invierte más de lo que genera" in guia["items"][0]["reading"]


def test_empresa_que_pierde_dinero_no_tiene_pe():
    guia = guia_lectura.construir(ficha(profitMargins=-0.3, trailingPE=None, freeCashflow=-1e9, operatingCashflow=-5e8))
    assert guia["focus"] == "ganancias"
    textos = {i["key"]: i["reading"] for i in guia["items"]}
    assert "No tiene P/E" in textos["precio"] and "P/S" in textos["precio"]
    assert niveles(guia)["mercado"] == MIRAR


def test_deuda_alta_es_alarma_salvo_en_sectores_donde_es_normal():
    assert niveles(guia_lectura.construir(ficha(debtToEquity=250.0)))["aguante"] == DECIDE
    electrica = guia_lectura.construir(ficha(sector="Utilities", debtToEquity=153.0, currentRatio=0.5))
    assert niveles(electrica)["aguante"] == MIRAR
    assert "servicios públicos" in electrica["items"][1]["reading"]


def test_en_financieras_no_se_usa_la_caja_libre():
    banco = guia_lectura.construir(ficha(sector="Financial Services", freeCashflow=-10e9, operatingCashflow=-10e9))
    assert niveles(banco)["ganancias"] == NORMAL
    assert "ROE" in banco["items"][0]["reading"]


def test_pe_alto_con_poco_crecimiento_destaca():
    guia = guia_lectura.construir(ficha(trailingPE=45.0, revenueGrowth=0.04))
    assert guia["focus"] == "mercado"


def test_analistas_muy_separados_se_marcan_y_sin_objetivos_se_dice():
    separados = guia_lectura.construir(ficha(analistas={"target": 242.0, "target_low": 130.0, "target_high": 425.0}))
    assert niveles(separados)["analistas"] == MIRAR
    sin = guia_lectura.construir(ficha(analistas={"target": None, "target_low": None, "target_high": None}))
    assert "Sin precios objetivo" in sin["items"][5]["reading"]
    debajo = guia_lectura.construir(ficha(precio=130.0))
    assert "por debajo del precio" in debajo["items"][5]["reading"]


def test_faltan_datos_no_rompe_y_los_fondos_no_tienen_guia():
    vacia = guia_lectura.construir(ficha(profitMargins=None, debtToEquity=None, revenueGrowth=None,
                                         trailingPE=None, priceToSalesTrailing12Months=None))
    assert len(vacia["items"]) == 6
    assert guia_lectura.construir({"error": None, "is_fund": True, "blocks": []}) is None
    assert guia_lectura.construir({"error": "sin datos"}) is None


def test_caja_menor_que_la_utilidad_distingue_inversion_de_ganancia_que_no_se_cobra():
    invierte = guia_lectura.construir(ficha(freeCashflow=2e9, operatingCashflow=11e9))
    assert niveles(invierte)["ganancias"] == MIRAR and "reinvierte" in invierte["items"][0]["reading"]
    no_cobra = guia_lectura.construir(ficha(freeCashflow=2e9, operatingCashflow=3e9))
    assert "no toda la ganancia se está convirtiendo en caja" in no_cobra["items"][0]["reading"]


def test_ventas_planas_con_utilidades_cayendo_no_es_caida_de_ventas():
    # Caso TSLA: −0,2 % de ventas es estancamiento, no caída; lo que se mira son los márgenes.
    guia = guia_lectura.construir(ficha(revenueGrowth=-0.002, earningsGrowth=-0.436))
    assert niveles(guia)["crecimiento"] == MIRAR
    assert "Vende casi lo mismo pero gana menos" in guia["items"][2]["reading"]


def test_lo_ciclico_solo_se_menciona_en_negocios_ciclicos():
    def mercado(**extra):
        f = ficha(trailingPE=16.0, revenueGrowth=0.5)
        f.update(extra)
        return guia_lectura.construir(f)["items"][4]["reading"]
    assert "pico de ganancias" in mercado(industry="Semiconductors")
    assert "pico de ganancias" not in mercado(sector="Communication Services")


def test_pe_alto_contra_los_rangos_pero_bajo_contra_su_promedio_se_dice_como_es():
    # Caso MELI: 41 veces no es «bajo», es «por debajo de su promedio».
    guia = guia_lectura.construir(ficha(trailingPE=41.0, revenueGrowth=0.45,
                                        comparacion={"average": 64.6, "diff_pct": -36.0, "years": 4, "reliable": True}))
    assert guia["items"][4]["reading"].startswith("P/E por debajo de su promedio")


def test_un_comparativo_incompleto_no_rompe_la_guia():
    guia = guia_lectura.construir(ficha(comparacion={"average": 30.0, "diff_pct": None, "years": 5, "reliable": True}))
    assert len(guia["items"]) == 6


# ── ETF y fondos ─────────────────────────────────────────────────────────────

def fondo(**cambios):
    base = {"top_holdings": [{"symbol": s, "weight": 0.03} for s in ("AAPL", "NVDA", "MSFT")], "top_weight": 0.25,
            "sectors": [{"name": "Tecnología", "weight": 0.30}, {"name": "Salud", "weight": 0.15}],
            "expense_ratio": 0.0009, "pe": 22.0}
    base.update(cambios)
    return base


def test_un_etf_tiene_cuatro_preguntas_propias_y_su_cierre():
    guia = guia_lectura.construir({"error": None, "is_fund": True, "blocks": [], "fund": fondo()})
    assert [i["key"] for i in guia["items"]] == ["contenido", "sectores", "costo", "precio"]
    assert guia["focus"] is None and "canasta" in guia["closing"]
    assert "0.09% al año" in guia["items"][2]["reading"] and "Es baja" in guia["items"][2]["reading"]


def test_etf_concentrado_en_pocas_empresas_o_en_un_sector_se_marca():
    # Caso QQQ: 46,5 % en diez empresas y 58 % en tecnología.
    guia = guia_lectura.construir_fondo(fondo(top_weight=0.465, sectors=[{"name": "Tecnología", "weight": 0.58}]))
    assert niveles(guia) == {"contenido": MIRAR, "sectores": MIRAR, "costo": NORMAL, "precio": NORMAL}
    assert guia["focus"] == "contenido"
    assert "AAPL, NVDA, MSFT" in guia["items"][0]["reading"]
    # Caso IWM: muy repartido.
    repartido = guia_lectura.construir_fondo(fondo(top_weight=0.035))
    assert "muy repartido" in repartido["items"][0]["reading"] and repartido["focus"] is None


def test_etf_caro_de_mantener_se_marca_y_sin_datos_no_rompe():
    assert niveles(guia_lectura.construir_fondo(fondo(expense_ratio=0.0095)))["costo"] == MIRAR
    vacio = guia_lectura.construir_fondo({"top_holdings": [], "sectors": [], "expense_ratio": None, "pe": None})
    assert len(vacio["items"]) == 4 and vacio["focus"] is None
