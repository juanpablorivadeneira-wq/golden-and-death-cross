"""Análisis fundamental: métricas de valoración/deuda/rentabilidad vía yfinance,
tres revisiones básicas (¿gana dinero?, ¿deuda extrema?, ¿quema caja?) y, como
dato de referencia, lo que dicen los analistas.

No hay puntaje ni veredicto: una nota 1-10 hecha con umbrales genéricos nunca se
pudo validar y no distinguía empresas (ver docs/DECISIONES.md, D11).

Cada campo puede faltar según el ticker (los ETFs no tienen casi ninguno; los
bancos no reportan debt/equity ni current ratio) — se refleja como None/"Sin
dato" en vez de forzar un valor.

Lo que se baja se guarda en disco (`cache.py`) en dos partes con distinta vida:
el resumen de Yahoo (precio, ratios, analistas) vale lo mismo que los precios
—hasta la próxima apertura del mercado—, y los estados financieros valen un día,
porque cambian cuatro veces al año. El flujo de caja y el EPS histórico se
completan con SEC EDGAR cuando la empresa presenta ahí (D13).
"""
import math
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone

from . import cache, market, sec_edgar

logger_name = __name__

CACHE_TTL_SECONDS = 300
VIGENCIA_ESTADOS = 24 * 3600
_cache: dict[str, tuple[float, dict]] = {}
_cache_lock = threading.Lock()


class FundamentalsError(Exception):
    """Error al obtener datos fundamentales para un ticker."""


# Sectores (tal como los reporta yfinance) donde una deuda/patrimonio alta es
# normal y estructural del modelo de negocio, no una señal de alerta: bancos
# y financieras se fondean con depósitos/pasivos por diseño, las utilities
# reguladas se financian con deuda de bajo riesgo respaldada por tarifas
# garantizadas, y los REITs están obligados por ley a repartir ~90% de su
# utilidad, por lo que no pueden retener ganancias para crecer sin deuda.
_DEBT_NORMAL_SECTORS = {"Financial Services", "Utilities", "Real Estate"}


# (campo yfinance, etiqueta, explicación de una línea, formato)
# formato: "pct" (0.12 -> "12.00%"), "ratio" (x -> "x.xx"), "money" (x -> "$1.23B"), "raw"
VALUATION_FIELDS = [
    ("trailingPE", "P/E (trailing)", "Precio ÷ beneficio por acción de los últimos doce meses. Compáralo con crecimiento, sector e historia; un múltiplo bajo no demuestra infravaloración.", "ratio"),
    ("priceToSalesTrailing12Months", "P/S", "Capitalización ÷ ventas de los últimos doce meses. Debe interpretarse junto con márgenes y sector; no mide por sí solo si una acción está barata.", "ratio"),
    ("priceToBook", "P/B", "Cuánto pagás por cada dólar de patrimonio contable. <1 puede indicar desconfianza o ganga; >5 común en tech.", "ratio"),
    ("trailingPegRatio", "PEG", "P/E relativo al crecimiento usado por el proveedor. Depende del horizonte y de la estabilidad de ese crecimiento; no determina un precio justo por sí solo.", "ratio"),
]
DEBT_FIELDS = [
    ("debtToEquity", "Deuda/Patrimonio", "Cuánta deuda tiene por cada 100 de capital propio. <50 conservador, 50-150 normal, >200 endeudada. En utilities, inmobiliarias (REITs) y financieras un valor alto es normal del negocio, no una alerta.", "de_ratio"),
    ("currentRatio", "Current ratio", "Activos corrientes ÷ pasivos corrientes; incluye inventarios, no solo efectivo. Un valor bajo requiere revisar el ciclo de caja y el sector.", "ratio"),
]
PROFITABILITY_FIELDS = [
    ("profitMargins", "Margen neto", "De cada 100 en ventas, cuánto es utilidad real. <5% ajustado, 10-20% saludable, >20% muy rentable.", "pct"),
    ("operatingMargins", "Margen operativo", "Rentabilidad del negocio antes de intereses e impuestos. Compara mejor entre empresas del mismo sector que el margen neto.", "pct"),
    ("returnOnEquity", "ROE", "Qué tan bien usa el capital de los accionistas. <10% débil, 15-25% bueno, muy alto (>40%) puede ser por exceso de deuda, no eficiencia.", "pct"),
]
GROWTH_FIELDS = [
    ("totalRevenue", "Ingresos", "El total de ventas de los últimos 12 meses, antes de restar ningún costo. Por sí solo no dice si la empresa gana dinero — mira la tendencia y la utilidad neta de abajo.", "money"),
    ("netIncomeToCommon", "Utilidad neta", "Lo que le queda a la empresa después de todos los costos, impuestos e intereses -- la ganancia real del período. Compará la tendencia, no solo el número de hoy.", "money"),
    ("revenueGrowth", "Ventas: último trimestre vs. un año antes", "Compara SOLO el último trimestre con el mismo trimestre del año anterior; no es el crecimiento del año. Negativo es alerta, 5-15% sólido, >20% alto crecimiento.", "pct"),
    ("earningsGrowth", "Utilidades: último trimestre vs. un año antes", "Un solo trimestre contra el mismo del año anterior: salta mucho por partidas puntuales (un -90% puede ser un cargo único). Mira la tendencia de utilidad neta de arriba antes de sacar conclusiones.", "pct"),
]

# Campos con serie histórica trimestral (mini-tendencia) tomada directamente
# de una fila del income statement trimestral -- mapea el campo de `info` a
# esa fila de yfinance.
DIRECT_TREND_FIELDS = {
    "totalRevenue": "Total Revenue",
    "netIncomeToCommon": "Net Income",
}

# Campos con tendencia = un ratio entre dos filas de los estados financieros
# (sin precio de por medio, a diferencia de P/E, P/S, P/B y PEG -- esos sí
# necesitan combinar precio con ganancias/ventas, y yfinance (plan gratuito)
# solo da ~5 trimestres, insuficiente para un TTM móvil de esas 4 métricas).
# (campo, (statement numerador, fila numerador, statement denominador, fila
# denominador, escala)). La escala solo importa si algún día se muestra el
# valor numérico de la tendencia (hoy el gráfico solo usa la forma, no el
# número) -- debtToEquity va a 100 porque `info["debtToEquity"]` de yfinance
# ya viene como porcentaje (78.4 == 78.4%, no 0.784, ver _fmt "de_ratio"),
# así el mismo campo no queda en dos escalas distintas si más adelante se
# muestra el valor. returnOnEquity acá es del trimestre puntual (utilidad
# trimestral / patrimonio de ese trimestre), no el TTM que muestra la tarjeta
# grande -- se resolvió así a propósito: un ROE TTM móvil necesitaría sumar
# 4 trimestres de utilidad por cada punto, y yfinance (plan gratuito) solo
# da ~5 trimestres en total, dejando apenas 1-2 puntos reales (mismo problema
# que impide una tendencia de P/E). La dirección de la tendencia se preserva
# igual; solo la escala absoluta difiere del número grande.
RATIO_TREND_FIELDS = {
    "profitMargins": ("quarterly_income_stmt", "Net Income", "quarterly_income_stmt", "Total Revenue", 1),
    "operatingMargins": ("quarterly_income_stmt", "Operating Income", "quarterly_income_stmt", "Total Revenue", 1),
    "returnOnEquity": ("quarterly_income_stmt", "Net Income", "quarterly_balance_sheet", "Stockholders Equity", 1),
    "debtToEquity": ("quarterly_balance_sheet", "Total Debt", "quarterly_balance_sheet", "Stockholders Equity", 100),
    "currentRatio": ("quarterly_balance_sheet", "Current Assets", "quarterly_balance_sheet", "Current Liabilities", 1),
}
TREND_FIELDS = {**DIRECT_TREND_FIELDS, **{k: None for k in RATIO_TREND_FIELDS}}
CASH_FIELDS = [
    ("operatingCashflow", "Flujo de caja operativo", "Efectivo que genera el negocio del día a día, antes de gastos de inversión (capex). Si el flujo libre es negativo, revisa la inversión y cómo se financia: flujo operativo positivo no elimina el riesgo de caja.", "money"),
    ("freeCashflow", "Flujo de caja libre", "Flujo de caja operativo menos inversión (capex), sumado de los estados financieros. Un valor negativo requiere revisar inversión, liquidez y financiación, aunque el flujo operativo sea positivo.", "money"),
    ("dividendYield", "Dividend yield", "Cuánto reparte en dividendos al año, como % del precio.", "pct"),
    ("payoutRatio", "Payout ratio", "% de la utilidad que destina a dividendos. >80% sostenido es señal de que el dividendo puede estar en riesgo.", "pct"),
]
SIZE_FIELDS = [
    ("marketCap", "Capitalización de mercado", "Precio por acción × acciones en circulación. Mide valor bursátil, no solvencia ni estabilidad garantizada.", "money"),
    ("beta", "Beta", "Sensibilidad histórica al mercado de referencia. No mide el riesgo total ni predice movimientos futuros.", "ratio"),
]

BLOCKS = [
    ("valuation", "Valoración", VALUATION_FIELDS),
    ("debt", "Endeudamiento y solvencia", DEBT_FIELDS),
    ("profitability", "Rentabilidad", PROFITABILITY_FIELDS),
    ("growth", "Crecimiento", GROWTH_FIELDS),
    ("cash", "Caja y dividendos", CASH_FIELDS),
    ("size", "Tamaño y riesgo", SIZE_FIELDS),
]


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value if math.isfinite(value) else None


def _normalize_info(source: dict) -> dict:
    """Normalize before presentation and scoring; never guess yield units."""
    info = dict(source)
    for _, _, fields in BLOCKS:
        for field, *_ in fields:
            info[field] = _number(info.get(field))
    for field in ("currentPrice", "regularMarketPrice", "targetMeanPrice", "targetLowPrice",
                  "targetHighPrice", "recommendationMean"):
        info[field] = _number(info.get(field))
    price = info.get("currentPrice") or info.get("regularMarketPrice")
    rate = _number(source.get("dividendRate"))
    # dividendYield has changed units upstream. Annual dividend / price is explicit.
    info["dividendYield"] = rate / price if rate is not None and rate >= 0 and price and price > 0 else None
    # Flujo de caja libre: el campo de Yahoo ("levered free cash flow") no cuadra con
    # los estados (daba MSFT 3 B con 60 B reales, y NFLX más que su flujo operativo).
    # Cuando _fetch_info trae el calculado de los estados, ese es el que vale -- aunque
    # sea None: mejor "Sin dato" que un número que contradice a la propia empresa.
    if "_fcf" in source:
        calculado = source["_fcf"] or {}
        info["freeCashflow"] = _number(calculado.get("value"))
        info["_fcf_note"] = calculado.get("period")
        # Si el libre sale de la SEC, el operativo también: misma fuente y mismos 12 meses.
        if _number(calculado.get("ocf")) is not None:
            info["operatingCashflow"] = calculado["ocf"]
    info["_yield_note"] = "Calculado: dividendo anual indicado ÷ precio actual. No garantiza pagos futuros." if info["dividendYield"] is not None else "Sin dato: falta dividendo anual o precio válido; no se infiere la unidad del rendimiento del proveedor."
    invalid = set()
    for field in ("trailingPE", "priceToBook", "trailingPegRatio", "debtToEquity", "payoutRatio"):
        if info.get(field) is not None and info[field] < 0:
            invalid.add(field)
            info[field] = None
    info["_invalid_metrics"] = invalid
    return info


def _fmt(value, kind: str) -> str | None:
    if _number(value) is None:
        return None
    try:
        if kind == "pct":
            return f"{value * 100:.2f}%"
        if kind == "de_ratio":
            # yfinance ya entrega debtToEquity como porcentaje (78.4 == 78.4%, no 0.784)
            return f"{value:.1f}%"
        if kind == "ratio":
            return f"{value:.2f}"
        if kind == "money":
            abs_v = abs(value)
            sign = "-" if value < 0 else ""
            if abs_v >= 1e12:
                return f"{sign}${abs_v / 1e12:.2f}T"
            if abs_v >= 1e9:
                return f"{sign}${abs_v / 1e9:.2f}B"
            if abs_v >= 1e6:
                return f"{sign}${abs_v / 1e6:.2f}M"
            return f"{sign}${abs_v:,.0f}"
    except (TypeError, ValueError):
        return None
    return str(value)


# (campo -> (umbral_bueno, umbral_malo, invertido)) para el color de cada fila en la UI.
# invertido=True significa "menor es mejor" (deuda, payout). El color avisa de la salud del
# negocio; nunca contradice a la Revisión básica ni a la guía de lectura (D17):
# - La valoración (P/E, P/S, PEG, P/B) no tiene umbral fijo: un P/S alto es un margen alto, y
#   el PEG premia cualquier crecimiento por pasajero que sea. El P/E se colorea contra su
#   propio promedio (routers/quotes.py, D16).
# - Rojo en márgenes y ROE solo si la empresa pierde dinero; un margen bajo es amarillo.
# - Rojo en crecimiento solo con caída real: ventas bajo −2 %, utilidades bajo −10 %.
_METRIC_STATUS_RULES = {
    "debtToEquity": (50, 200, True),
    "currentRatio": (1.5, 0.8, False),
    "profitMargins": (0.20, 0, False),
    "operatingMargins": (0.20, 0, False),
    "returnOnEquity": (0.15, 0, False),
    "revenueGrowth": (0.05, -0.02, False),
    "earningsGrowth": (0.05, -0.10, False),
    "freeCashflow": (0, 0, False),
    "operatingCashflow": (0, 0, False),
    "payoutRatio": (0.6, 0.8, True),
}
_CASH_FIELDS = {"freeCashflow", "operatingCashflow"}


def _metric_status(field: str, value, sector: str | None = None, info: dict | None = None) -> str:
    if value is None or field not in _METRIC_STATUS_RULES:
        return "none"
    good, bad, invert = _METRIC_STATUS_RULES[field]
    # Deuda alta y poca liquidez de corto plazo son normales del negocio en estos sectores
    # (ver _DEBT_NORMAL_SECTORS): se marcan en amarillo, no como alerta.
    if field == "debtToEquity" and sector in _DEBT_NORMAL_SECTORS:
        return "green" if value <= good else "yellow"
    if field == "currentRatio" and sector in _DEBT_NORMAL_SECTORS:
        return "green" if value >= good else "yellow"
    if field in _CASH_FIELDS:
        # Igual que la Revisión básica: en financieras la caja no se lee así, y una caja
        # libre negativa con el negocio generando caja es inversión, no quema.
        if sector == "Financial Services":
            return "none"
        if value >= 0:
            return "green"
        operativo = (info or {}).get("operatingCashflow")
        return "yellow" if field == "freeCashflow" and operativo is not None and operativo > 0 else "red"
    if field == "payoutRatio" and value <= 0:
        return "none"        # no reparte dividendos: no hay nada que calificar
    if invert:
        if value <= good:
            return "green"
        if value >= bad:
            return "red"
        return "yellow"
    if value >= good:
        return "green"
    if value <= bad:
        return "red"
    return "yellow"


def _build_blocks(info: dict) -> list[dict]:
    sector = info.get("sector")
    blocks = []
    for key, title, fields in BLOCKS:
        metrics = []
        for field, label, explanation, kind in fields:
            raw = info.get(field)
            display = _fmt(raw, kind)
            if display and kind == "money":
                currency = info.get("currency" if field == "marketCap" else "financialCurrency")
                display = display.replace("$", "") + " " + (currency or "(moneda no informada)")
            metrics.append({
                "key": field,
                "label": label,
                "value": raw,
                "display": "No interpretable" if field in info.get("_invalid_metrics", set()) else (display or "Sin dato"),
                "explanation": explanation + (" " + info["_yield_note"] if field == "dividendYield" and "_yield_note" in info else "") + (" El ratio negativo no permite aplicar los umbrales habituales y se excluye del puntaje." if field in info.get("_invalid_metrics", set()) else "") + (" Serie: trimestres individuales; no equivale al valor TTM. En ROE se usa patrimonio al cierre, no promedio." if field in TREND_FIELDS else "") + (" Período: " + info["_fcf_note"] + "." if field == "freeCashflow" and info.get("_fcf_note") else "") + (" Moneda de los estados: " + str(info.get("financialCurrency") or "no informada") + "." if kind == "money" and field != "marketCap" else ""),
                "status": _metric_status(field, raw, sector, info),
                "trend": info.get("_trends", {}).get(field) if field in TREND_FIELDS else None,
            })
        blocks.append({"key": key, "title": title, "metrics": metrics})
    return blocks


def _money(value, info: dict) -> str:
    return _fmt(value, "money").replace("$", "") + " " + (info.get("financialCurrency") or "")


def _checks(info: dict) -> dict:
    """Tres revisiones concretas, cada una con el dato que la respalda. No se suman ni
    se convierten en nota: pasar las tres solo dice que no hay una alarma evidente.

    - Ganancias: ¿pierde dinero? (margen neto negativo).
    - Deuda: ¿más de 200 % del patrimonio? En utilities, inmobiliarias y financieras
      eso es estructural del negocio: se informa, no se marca como alerta.
    - Caja: ¿quema caja? Solo si el flujo libre Y el operativo son negativos; un flujo
      libre negativo con operativo positivo es inversión (caso ORCL), no quema. No se
      aplica a financieras: su flujo de caja incluye depósitos y préstamos.
    """
    sector = info.get("sector")
    items = []

    def add(key, title, state, text):
        items.append({"key": key, "title": title, "state": state, "text": text})

    margins = info.get("profitMargins")
    if margins is None:
        add("profit", "Ganancias", "unknown", "Sin dato de margen neto")
    elif margins < 0:
        add("profit", "Ganancias", "alert", f"Pierde dinero: margen neto {margins * 100:.1f}%")
    else:
        add("profit", "Ganancias", "ok", f"Gana dinero: margen neto {margins * 100:.1f}%")

    de = info.get("debtToEquity")
    if de is None:
        negativo = "debtToEquity" in info.get("_invalid_metrics", set())
        add("debt", "Deuda", "unknown", "Patrimonio negativo: el ratio no se puede interpretar" if negativo else "Sin dato de deuda")
    elif de > 200 and sector in _DEBT_NORMAL_SECTORS:
        add("debt", "Deuda", "note", f"{de:.0f}% del patrimonio: alta, pero habitual en su sector")
    elif de > 200:
        add("debt", "Deuda", "alert", f"Muy alta: {de:.0f}% del patrimonio")
    else:
        add("debt", "Deuda", "ok", f"{de:.0f}% del patrimonio (alerta desde 200%)")

    fcf, ocf = info.get("freeCashflow"), info.get("operatingCashflow")
    cuando = f" ({info['_fcf_note'].split(',')[0].split(' (')[0]})" if info.get("_fcf_note") else ""
    if sector == "Financial Services":
        add("cash", "Caja", "unknown", "No aplica a bancos y financieras")
    elif fcf is None:
        add("cash", "Caja", "unknown", "Sin dato de flujo de caja libre")
    elif fcf >= 0:
        add("cash", "Caja", "ok", f"Genera caja libre: {_money(fcf, info)}{cuando}")
    elif ocf is not None and ocf > 0:
        add("cash", "Caja", "note", f"Caja libre negativa ({_money(fcf, info)}{cuando.replace(' (', ', ').rstrip(')')}) por inversión: el negocio genera {_money(ocf, info)}")
    elif ocf is not None:
        add("cash", "Caja", "alert", f"Quema caja: flujo libre {_money(fcf, info)} y operativo {_money(ocf, info)}")
    else:
        add("cash", "Caja", "alert", f"Caja libre negativa ({_money(fcf, info)}) y sin dato del flujo operativo")

    alerts = sum(i["state"] == "alert" for i in items)
    reviewed = sum(i["state"] != "unknown" for i in items)
    if not reviewed:
        label, level = "Sin datos para revisar", "none"
    elif alerts:
        label, level = ("1 alerta" if alerts == 1 else f"{alerts} alertas"), "red"
    else:
        label, level = "Sin alertas", "ok"
    return {"level": level, "label": label, "alerts": alerts, "reviewed": reviewed, "items": items}


_RECOMMENDATION_LABEL = {
    "strong_buy": "Comprar fuerte",
    "buy": "Comprar",
    "hold": "Mantener",
    "underperform": "Bajo rendimiento",
    "sell": "Vender",
    "strong_sell": "Vender fuerte",
}


def _analysts(info: dict) -> dict:
    """Lo que dicen los analistas, como dato y sin nota: en la práctica casi siempre
    recomiendan comprar y el precio objetivo se actualiza con retraso, así que no sirve
    para distinguir una empresa de otra."""
    n = info.get("numberOfAnalystOpinions")
    key = info.get("recommendationKey")
    covered = bool(n and key in _RECOMMENDATION_LABEL)
    breakdown = info.get("_recommendations_breakdown") if covered else None
    # numberOfAnalystOpinions y el desglose vienen de dos tablas distintas de Yahoo y
    # pueden no coincidir (14 vs 16): cuando hay desglose, su suma es el número que se ve.
    count = sum(breakdown.values()) if breakdown else (n or 0)
    target = info.get("targetMeanPrice")
    price = info.get("currentPrice") or info.get("regularMarketPrice")
    has_target = bool(target and price)
    return {
        "label": _RECOMMENDATION_LABEL[key] if covered else "Sin cobertura",
        "count": count if covered else 0,
        "breakdown": breakdown,
        "target": target if has_target else None,
        "target_low": info.get("targetLowPrice") if has_target else None,
        "target_high": info.get("targetHighPrice") if has_target else None,
        "upside_pct": target / price - 1 if has_target else None,
    }


def _fetch_recommendations_breakdown(t) -> dict | None:
    """Conteo real de analistas por categoría (más reciente), no solo el
    promedio. Si falla o viene vacío, se omite -- el anillo simplemente no
    se muestra, no es un dato crítico."""
    try:
        rec = t.recommendations
        if rec is None or rec.empty:
            return None
        row = rec[rec["period"] == "0m"]
        if row.empty:
            # Sin fila del período actual no hay forma confiable de saber cuál
            # fila es "la más reciente" (el orden del DataFrame no está
            # garantizado) -- mejor omitir el anillo que mostrar un dato viejo
            # presentado como si fuera actual.
            return None
        row = row.iloc[0]
        strong_buy = int(row["strongBuy"])
        buy = int(row["buy"])
        hold = int(row["hold"])
        sell = int(row["sell"])
        strong_sell = int(row["strongSell"])
        if strong_buy + buy + hold + sell + strong_sell == 0:
            return None
        return {
            "strong_buy": strong_buy,
            "buy": buy,
            "hold": hold,
            "sell": sell,
            "strong_sell": strong_sell,
        }
    except Exception:  # noqa: BLE001 — el desglose es un plus, nunca debe tumbar la página
        return None


def _statement_row(t, stmt_attr: str, row_name: str):
    """Serie (más antiguo -> más reciente, índice = fecha) de una fila de un
    estado financiero trimestral, o None si el estado/la fila no existe."""
    stmt = getattr(t, stmt_attr, None)
    if stmt is None or stmt.empty or row_name not in stmt.index:
        return None
    return stmt.loc[row_name].dropna().sort_index()


def _fetch_quarterly_trend(t, yf_row_name: str) -> list[float] | None:
    """Serie histórica trimestral directa (ingresos, utilidad neta). yfinance
    (plan gratuito) solo entrega ~4-5 trimestres -- insuficiente para un TTM
    móvil de métricas como P/E, pero alcanza para una mini-tendencia de la
    cifra cruda. None si hay menos de 2 puntos válidos."""
    try:
        row = _statement_row(t, "quarterly_income_stmt", yf_row_name)
        if row is None or len(row) < 2:
            return None
        return [float(v) for v in row.tolist()]
    except Exception:  # noqa: BLE001 — la mini-tendencia es un plus, nunca debe tumbar la página
        return None


def _fetch_ratio_trend(t, num_stmt: str, num_row: str, den_stmt: str, den_row: str,
                       scale: float = 1) -> list[float] | None:
    """Serie trimestral de un ratio (ej. margen neto = utilidad/ingresos)
    calculado directamente de los estados financieros -- sin precio de por
    medio, por lo que no tiene el problema de datos escasos de P/E, P/S, P/B
    y PEG. Empareja numerador y denominador por fecha (pueden venir de
    estados distintos, ej. income statement y balance sheet)."""
    try:
        num = _statement_row(t, num_stmt, num_row)
        den = _statement_row(t, den_stmt, den_row)
        if num is None or den is None:
            return None
        common_dates = sorted(set(num.index) & set(den.index))
        values = [float(num[d] / den[d]) * scale for d in common_dates if den[d] != 0]
        if len(values) < 2:
            return None
        return values
    except Exception:  # noqa: BLE001 — la mini-tendencia es un plus, nunca debe tumbar la página
        return None


def _fcf_de_estados(t, annual: dict) -> dict | None:
    """Flujo de caja libre = flujo operativo − inversión, de los estados que da Yahoo.

    Primero los últimos 4 trimestres (comparable con el flujo operativo de 12 meses que
    se muestra al lado); si no hay 4 trimestres seguidos, el último ejercicio anual.
    Devuelve {"value", "period", "hasta", "ocf"}: `ocf` es el flujo operativo de esos
    mismos 12 meses (None en el anual)."""
    try:
        stmt = getattr(t, "quarterly_cashflow", None)
        if stmt is not None and not stmt.empty:
            if "Free Cash Flow" in stmt.index:
                row = stmt.loc["Free Cash Flow"]
            elif {"Operating Cash Flow", "Capital Expenditure"} <= set(stmt.index):
                row = stmt.loc["Operating Cash Flow"] - stmt.loc["Capital Expenditure"].abs()
            else:
                row = None
            if row is not None:
                last = row.dropna().sort_index().iloc[-4:]
                # 4 trimestres seguidos ocupan unos 9 meses entre el primero y el último.
                if len(last) == 4 and 250 <= (last.index[-1] - last.index[0]).days <= 300:
                    hasta = str(last.index[-1])[:10]
                    ocf = _number(float(stmt.loc["Operating Cash Flow"][last.index].sum())) if "Operating Cash Flow" in stmt.index else None
                    return {"value": float(last.sum()), "period": f"12 meses hasta {hasta}", "hasta": hasta, "ocf": ocf}
    except Exception:  # noqa: BLE001 — si falla el trimestral se intenta el anual
        pass
    cash = (annual or {}).get("cashflow", {})
    for fecha in sorted(cash, reverse=True):
        ocf, capex = _number(cash[fecha].get("Operating Cash Flow")), _number(cash[fecha].get("Capital Expenditure"))
        if ocf is not None and capex is not None:
            return {"value": ocf - abs(capex), "hasta": fecha, "ocf": None, "anual": True,
                    "period": f"ejercicio anual cerrado el {fecha} (faltan trimestres recientes en la fuente)"}
    return None


def _a_moneda_del_resumen(fcf: dict | None, info_ocf) -> dict | None:
    """En algunos ADR (VALE) el resumen de Yahoo viene en una moneda y los estados en
    otra. Si los dos flujos operativos de 12 meses no coinciden, el libre se pasa a la
    moneda del resumen con esa misma proporción, para que las dos cifras que se muestran
    juntas sean comparables."""
    if not fcf:
        return None
    value, period = fcf["value"], fcf["period"]
    ocf, info_ocf = _number(fcf.get("ocf")), _number(info_ocf)
    if ocf and info_ocf and ocf > 0 and info_ocf > 0 and abs(info_ocf / ocf - 1) > 0.20:
        value *= info_ocf / ocf
        period += ", convertido a la moneda del resumen (los estados vienen en otra)"
    return {"value": value, "period": period}


def _free_cashflow(t, annual: dict, info_ocf=None) -> dict | None:
    """Flujo de caja libre de los estados de Yahoo, en la moneda del resumen."""
    return _a_moneda_del_resumen(_fcf_de_estados(t, annual), info_ocf)


def _fcf_de_la_sec(fcf: dict | None, sec: dict | None, annual: dict) -> dict | None:
    """El flujo de 12 meses de SEC EDGAR, si se puede usar en lugar del de Yahoo; si no, None.

    Dos condiciones. Que mida lo mismo: en el último ejercicio que tengan las dos fuentes,
    el flujo operativo y el libre deben coincidir (las etiquetas de inversión varían de
    una empresa a otra). Y que llegue al menos tan cerca de hoy como el de Yahoo, que a
    veces publica el trimestre unos días antes de que se presente a la SEC."""
    flujo = (sec or {}).get("flujo")
    if not flujo:
        return None
    cash = (annual or {}).get("cashflow", {})
    coincide = False
    for fecha in sorted(cash, reverse=True):
        ocf, capex = _number(cash[fecha].get("Operating Cash Flow")), _number(cash[fecha].get("Capital Expenditure"))
        par = next((v for fin, v in flujo.get("anual", {}).items()
                    if abs((date.fromisoformat(fin) - date.fromisoformat(fecha)).days) <= 7), None)
        if ocf is None or capex is None or par is None:
            continue
        coincide = (abs(par["ocf"] - ocf) <= 0.02 * abs(ocf)
                    and abs((par["ocf"] - par["capex"]) - (ocf - abs(capex))) <= 0.05 * abs(ocf))
        break
    if not coincide:
        return None
    # Yahoo fecha los trimestres a fin de mes aunque el ejercicio cierre unos días antes
    # (Apple, Nvidia): solo cuenta como más reciente si se adelanta más de 20 días.
    if fcf and not fcf.get("anual") and (date.fromisoformat(fcf["hasta"]) - date.fromisoformat(flujo["hasta"])).days > 20:
        return None
    return {"value": flujo["ocf"] - flujo["capex"], "ocf": flujo["ocf"],
            "period": f"12 meses hasta {flujo['hasta']}, según los informes presentados a la SEC"}


def _resumen(t, ticker: str, force: bool) -> tuple[dict, float]:
    """`info` de Yahoo (precio, ratios, analistas) y cuándo se bajó."""
    clave = f"info:{ticker}"
    if not force:
        guardado = cache.leer(clave)
        if guardado and market.vigente(guardado[0], ticker):
            return guardado[1], guardado[0]
    info = t.info
    if not info or info.get("quoteType") is None:
        raise FundamentalsError(f"Sin datos fundamentales para {ticker}")
    info = dict(info)
    cache.guardar(clave, info)
    return info, time.time()


def _estados(t, ticker: str, force: bool) -> tuple[dict, float]:
    """Lo que sale de los estados financieros de Yahoo y cuándo se bajó."""
    clave = f"estados:{ticker}"
    if not force:
        guardado = cache.leer(clave)
        if guardado and time.time() - guardado[0] < VIGENCIA_ESTADOS:
            return guardado[1], guardado[0]
    from .fundamental_research import fetch_annual
    trends = {field: _fetch_quarterly_trend(t, row_name)
              for field, row_name in DIRECT_TREND_FIELDS.items()}
    trends.update({field: _fetch_ratio_trend(t, *spec)
                   for field, spec in RATIO_TREND_FIELDS.items()})
    annual = fetch_annual(t)
    estados = {"recomendaciones": _fetch_recommendations_breakdown(t), "tendencias": trends,
               "anual": annual, "fcf": _fcf_de_estados(t, annual)}
    # Si Yahoo no entregó ningún estado (fallo pasajero) no se guarda: se reintenta en la
    # próxima consulta en vez de dejar la ficha vacía todo un día.
    if any(annual.values()):
        cache.guardar(clave, estados)
    return estados, time.time()


def _numero(valor) -> float | None:
    try:
        numero = float(valor)
    except (TypeError, ValueError):
        return None
    return numero if math.isfinite(numero) else None


def _fondo(t, ticker: str, force: bool) -> tuple[dict, float]:
    """Lo que Yahoo publica de un ETF o fondo por dentro: sus mayores posiciones, el
    reparto por sectores y los ratios de la canasta. Vale un día, como los estados."""
    clave = f"fondo:{ticker}"
    if not force:
        guardado = cache.leer(clave)
        if guardado and time.time() - guardado[0] < VIGENCIA_ESTADOS:
            return guardado[1], guardado[0]
    datos = {"posiciones": [], "sectores": {}, "ratios": {}, "operacion": {}}
    completo = False
    try:
        fondo = t.funds_data
        posiciones = fondo.top_holdings
        if posiciones is not None and not posiciones.empty:
            datos["posiciones"] = [
                {"symbol": str(simbolo), "name": str(fila.get("Name") or ""), "weight": _numero(fila.get("Holding Percent"))}
                for simbolo, fila in posiciones.iterrows()]
        datos["sectores"] = {str(k): _numero(v) for k, v in (fondo.sector_weightings or {}).items()}
        for nombre, tabla in (("ratios", fondo.equity_holdings), ("operacion", fondo.fund_operations)):
            if tabla is not None and not tabla.empty:
                datos[nombre] = {str(fila): _numero(tabla.iloc[i, 0]) for i, fila in enumerate(tabla.index)}
        completo = True
    except Exception:  # noqa: BLE001 — sin esto la ficha del fondo sale con lo que haya en `info`
        pass
    # Si Yahoo falló a medias o no entregó nada (fallo pasajero) no se guarda: la ficha sale
    # con lo que se alcanzó a leer y se reintenta en la próxima consulta.
    if completo and (datos["posiciones"] or datos["sectores"]):
        cache.guardar(clave, datos)
    return datos, time.time()


_SECTOR_ES = {
    "technology": "Tecnología", "communication_services": "Comunicaciones", "consumer_cyclical": "Consumo cíclico",
    "consumer_defensive": "Consumo básico", "healthcare": "Salud", "financial_services": "Financiero",
    "industrials": "Industria", "energy": "Energía", "utilities": "Servicios públicos",
    "realestate": "Inmobiliario", "basic_materials": "Materiales",
}


def _perfil_fondo(info: dict) -> dict | None:
    """Ficha de un ETF: qué tiene dentro, cuánto cuesta y cuánto ha rendido. Todo son datos
    publicados por la gestora vía Yahoo; pesos, comisión y rendimientos van como fracción
    (0.18 % = 0.0018). Yahoo da los ratios de la canasta al revés (ganancias ÷ precio)."""
    bruto = info.get("_fund")
    if not bruto:
        return None
    posiciones = [p for p in bruto.get("posiciones", []) if p.get("weight")]
    sectores = sorted(({"key": k, "name": _SECTOR_ES.get(k, k.replace("_", " ").capitalize()), "weight": v}
                       for k, v in (bruto.get("sectores") or {}).items() if v), key=lambda s: -s["weight"])
    if not posiciones and not sectores:
        return None
    ratios, operacion = bruto.get("ratios") or {}, bruto.get("operacion") or {}

    def inverso(nombre):
        valor = ratios.get(nombre)
        return round(1 / valor, 2) if valor and valor > 0 else None

    comision = operacion.get("Annual Report Expense Ratio")
    if comision is None and _numero(info.get("netExpenseRatio")) is not None:
        comision = info["netExpenseRatio"] / 100           # este campo viene en puntos porcentuales
    ytd = _numero(info.get("ytdReturn"))
    return {
        "name": info.get("longName") or info.get("shortName"),
        "family": info.get("fundFamily"),
        "category": info.get("category"),
        "expense_ratio": comision,
        "yield": _numero(info.get("yield")),
        "total_assets": _numero(info.get("totalAssets")),
        "currency": info.get("currency"),
        "pe": _numero(info.get("trailingPE")) or inverso("Price/Earnings"),
        "pb": inverso("Price/Book"),
        "ps": inverso("Price/Sales"),
        "turnover": operacion.get("Annual Holdings Turnover"),
        "returns": {"ytd": ytd / 100 if ytd is not None else None,     # en puntos porcentuales
                    "three_year": _numero(info.get("threeYearAverageReturn")),
                    "five_year": _numero(info.get("fiveYearAverageReturn"))},
        "top_holdings": posiciones[:10],
        "top_weight": round(sum(p["weight"] for p in posiciones[:10]), 4) if posiciones else None,
        "sectors": sectores,
    }


def _fetch_info(ticker: str, force: bool = False) -> dict:
    import yfinance as yf

    t = yf.Ticker(ticker)
    info, info_en = _resumen(t, ticker, force)
    info["_fetched"] = {"info": info_en}
    # Los fondos/ETFs no tienen analistas cubriéndolos ni estados financieros
    # propios -- evita los round-trips extra a Yahoo cuyo resultado
    # `analyze()` descartaría de todas formas.
    if info.get("quoteType") == "EQUITY":
        with ThreadPoolExecutor(max_workers=1) as pool:     # la SEC, mientras se consulta Yahoo
            futuro = pool.submit(sec_edgar.datos, ticker, force)
            estados, estados_en = _estados(t, ticker, force)
            sec = futuro.result()
        info["_recommendations_breakdown"] = estados["recomendaciones"]
        info["_trends"] = estados["tendencias"]
        info["_annual"] = estados["anual"]
        info["_sec"] = sec
        # La conversión de moneda solo tiene sentido si Yahoo declara monedas distintas.
        otra_moneda = bool(info.get("financialCurrency") and info.get("currency")
                           and info["financialCurrency"] != info["currency"])
        info["_fcf"] = (_fcf_de_la_sec(estados["fcf"], sec, estados["anual"]) if not otra_moneda else None) \
            or _a_moneda_del_resumen(estados["fcf"], info.get("operatingCashflow") if otra_moneda else None)
        info["_fetched"]["estados"] = estados_en
    elif info.get("quoteType") in ("ETF", "MUTUALFUND"):
        info["_fund"], info["_fetched"]["fondo"] = _fondo(t, ticker, force)
    return info


def _iso(momento) -> str | None:
    return datetime.fromtimestamp(momento, timezone.utc).isoformat(timespec="seconds") if momento else None


def analyze(ticker: str, force: bool = False) -> dict:
    ticker = ticker.upper()
    now = time.monotonic()
    with _cache_lock:
        hit = _cache.get(ticker)
        if hit and not force and now - hit[0] < CACHE_TTL_SECONDS:
            return hit[1]

    try:
        info = _normalize_info(_fetch_info(ticker, force))
    except Exception as exc:  # noqa: BLE001 — un ticker roto no debe tumbar la página
        return {"ticker": ticker, "error": str(exc)}

    quote_type = info.get("quoteType", "EQUITY")
    is_fund = quote_type not in ("EQUITY",)
    price = info.get("currentPrice") or info.get("regularMarketPrice")

    from .fundamental_research import build, pe_inputs
    research = None if is_fund else build(info, ticker)
    result = {
        "research": research,
        "pe_inputs": None if is_fund else pe_inputs(info),
        "ticker": ticker,
        "error": None,
        "quote_type": quote_type,
        "is_fund": is_fund,
        "price": price,
        "sector": info.get("sector"),
        "industry": info.get("industry"),
        # Cuándo se bajó cada parte: el resumen (precio, ratios, analistas) y los estados.
        "as_of": {parte: _iso(momento) for parte, momento in (info.get("_fetched") or {}).items()},
        "checks": None if is_fund else _checks(info),
        "analysts": None if is_fund else _analysts(info),
        "blocks": [] if is_fund else _build_blocks(info),
        # Un ETF no tiene estados propios: su ficha muestra qué lleva dentro.
        "fund": _perfil_fondo(info) if is_fund else None,
    }
    with _cache_lock:
        _cache[ticker] = (time.monotonic(), result)
    return result


def clear_cache() -> None:
    """Olvida los fundamentales guardados, en memoria y en disco (no lo de la SEC)."""
    with _cache_lock:
        _cache.clear()
    cache.vaciar("info:")
    cache.vaciar("estados:")
    cache.vaciar("fondo:")
