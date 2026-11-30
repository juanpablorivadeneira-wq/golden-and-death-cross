"""Dated annual fundamentals. No model calls or background work."""
from datetime import datetime, timezone
import math
from urllib.parse import quote


def number(value):
    if isinstance(value, bool):
        return None
    try:
        result = float(value)
        return result if math.isfinite(result) else None
    except (ValueError, TypeError):
        return None


def fetch_annual(ticker):
    result = {}
    for name in ("income_stmt", "balance_sheet", "cashflow"):
        try:
            frame = getattr(ticker, name)
            result[name] = {
                str(date)[:10]: {str(row): number(frame.loc[row, date]) for row in frame.index}
                for date in frame.columns
            }
        except Exception:
            result[name] = {}
    return result


def build(info, ticker):
    annual = info.get("_annual", {})
    income = annual.get("income_stmt", {})
    balance = annual.get("balance_sheet", {})
    cash = annual.get("cashflow", {})
    dates = sorted(income)
    now = datetime.now(timezone.utc).isoformat()
    source = f"https://finance.yahoo.com/quote/{quote(ticker, safe='')}/financials/"
    financial = info.get("financialCurrency")
    quote_currency = info.get("currency")
    same_currency = bool(financial and quote_currency and financial == quote_currency)
    financial_sector = info.get("sector") == "Financial Services"

    def val(table, date, *rows):
        for row in rows:
            v = number(table.get(date, {}).get(row))
            if v is not None:
                return v
        return None

    def divide(a, b):
        return a / b if a is not None and b is not None and b > 0 else None

    def difference(a, b):
        return a - b if a is not None and b is not None else None

    def average(table, date, previous, *rows):
        a, b = val(table, date, *rows), val(table, previous, *rows)
        return (a + b) / 2 if a is not None and b is not None else None

    def annual_values(date, previous):
        revenue = val(income, date, "Total Revenue")
        profit = val(income, date, "Net Income Common Stockholders", "Net Income")
        ebit = val(income, date, "EBIT", "Operating Income")
        ebitda = val(income, date, "EBITDA")
        interest = val(income, date, "Interest Expense")
        ocf = val(cash, date, "Operating Cash Flow")
        capex = val(cash, date, "Capital Expenditure")
        fcf = ocf - abs(capex) if ocf is not None and capex is not None else None
        dividend = val(cash, date, "Common Stock Dividend Paid")
        tax = divide(val(income, date, "Tax Provision"), val(income, date, "Pretax Income"))
        capitals = [difference((val(balance, d, "Total Debt") + val(balance, d, "Stockholders Equity"))
                    if val(balance, d, "Total Debt") is not None and val(balance, d, "Stockholders Equity") is not None else None,
                    val(balance, d, "Cash And Cash Equivalents")) for d in (previous, date)]
        capital = sum(capitals) / 2 if all(v is not None and v > 0 for v in capitals) else None
        roic = divide(ebit * (1-tax), capital) if ebit is not None and tax is not None and 0 <= tax <= 1 else None
        cogs = val(income, date, "Cost Of Revenue")
        inventory = divide(average(balance, date, previous, "Inventory"), cogs)
        receivables = divide(average(balance, date, previous, "Accounts Receivable", "Receivables"), revenue)
        payables = divide(average(balance, date, previous, "Accounts Payable"), cogs)
        ccc = (inventory + receivables - payables) * 365 if all(v is not None for v in (inventory, receivables, payables)) else None
        return dict(revenue=revenue, profit=profit, fcf=fcf,
                    grossMargin=divide(val(income, date, "Gross Profit"), revenue),
                    operatingMargin=divide(val(income, date, "Operating Income"), revenue),
                    roic=roic, conversion=divide(fcf, profit),
                    debtEbitda=divide(difference(val(balance, date, "Total Debt"), val(balance, date, "Cash And Cash Equivalents")), ebitda),
                    interestCoverage=divide(ebit, abs(interest) if interest is not None else None),
                    ccc=ccc, fcfPayout=divide(abs(dividend) if dividend is not None else None, fcf),
                    buybacks=abs(val(cash, date, "Repurchase Of Capital Stock")) if val(cash, date, "Repurchase Of Capital Stock") is not None else None,
                    stockCompensation=val(cash, date, "Stock Based Compensation"))

    history = []
    for i, date in enumerate(dates):
        previous = dates[i-1] if i else ""
        # Ratios using average balances require adjacent fiscal years.
        if previous and not 330 <= (datetime.fromisoformat(date)-datetime.fromisoformat(previous)).days <= 400:
            previous = ""
        point = annual_values(date, previous)
        if financial_sector:
            for key in ("roic", "debtEbitda", "ccc", "conversion", "fcfPayout"):
                point[key] = None
        if any(v is not None for v in point.values()):
            history.append({"date": date, **point})
    dates = [point["date"] for point in history]
    latest = history[-1] if history else {}
    period = latest.get("date", "Ejercicio anual no disponible")
    metrics = []

    def metric(key, label, value, explanation, fmt="ratio", condition="Calculado", date=period, reason=None):
        value = number(value)
        status = condition if value is not None else "Sin dato"
        if reason:
            value, status = None, "No aplicable"
        display = "No aplicable" if reason else "Sin dato"
        if value is not None:
            display = (f"{value*100:.2f}%" if fmt == "pct" else f"{value:.1f} días" if fmt == "days" else f"{value:,.0f} {financial or '(moneda desconocida)'}" if fmt == "money" else f"{value:.2f}×")
        metrics.append(dict(key=key, label=label, value=value, display=display, status="none", trend=None,
                            condition=status, period=date, source=(source.replace("/financials/", "/key-statistics/") if key in ("enterpriseToEbitda", "forwardPE") else source),
                            explanation=f"{explanation} {reason or ''} Estado: {status}. Período: {date}. Fuente: Yahoo Finance. Consulta (UTC): {now[:10]}."))

    sector_reason = "Se requiere un modelo específico para empresas financieras." if financial_sector else None
    metric("enterpriseToEbitda", "EV / EBITDA", info.get("enterpriseToEbitda") if (number(info.get("enterpriseToEbitda")) or 0) > 0 else None, "Múltiplo del proveedor sobre EBITDA; no implica descuento frente a su historia.", condition="Reportado", date="TTM / cotización del proveedor", reason=sector_reason)
    metric("forwardPE", "P/E futuro", info.get("forwardPE") if (number(info.get("forwardPE")) or 0) > 0 else None, "Estimación del proveedor. Horizonte no confirmado: no se etiqueta como próximos 12 meses.", condition="Estimado", date="Horizonte del proveedor")
    cap = number(info.get("marketCap")) if same_currency else None
    fcf = latest.get("fcf")
    metric("priceFcf", "P / FCF anual", divide(cap, fcf), "Capitalización actual ÷ FCF del último ejercicio. Requiere monedas coincidentes y FCF positivo; no es un múltiplo TTM.", reason=sector_reason)
    metric("fcfYield", "FCF Yield anual", divide(fcf, cap), "FCF del último ejercicio ÷ capitalización actual. Solo se calcula con monedas coincidentes.", "pct", reason=sector_reason)
    for key, label, formula, fmt in (
        ("roic", "ROIC estimado", "EBIT × (1 − tasa efectiva anual) ÷ promedio anual de (deuda + patrimonio − efectivo). Sin ajustes de goodwill o arrendamientos; tasa válida entre 0 y 100%.", "pct"),
        ("grossMargin", "Margen bruto anual", "Beneficio bruto ÷ ingresos del mismo ejercicio.", "pct"),
        ("debtEbitda", "Deuda neta / EBITDA", "(Deuda − efectivo al cierre) ÷ EBITDA del mismo ejercicio; EBITDA debe ser positivo.", "ratio"),
        ("interestCoverage", "Cobertura de intereses", "EBIT ÷ gasto de intereses del mismo ejercicio; sin gasto positivo no se calcula.", "ratio"),
        ("ccc", "Ciclo de caja", "365 × (inventario promedio/coste de ventas + cuentas por cobrar promedio/ventas − cuentas por pagar promedio/coste de ventas). Aproximación anual.", "days"),
        ("conversion", "Conversión FCF / beneficio", "(Flujo operativo − valor absoluto del CapEx) ÷ beneficio neto anual positivo. No equivale a Owner Earnings.", "pct"),
        ("fcfPayout", "Dividendos / FCF", "Dividendos comunes pagados ÷ FCF positivo del mismo ejercicio.", "pct"),
        ("buybacks", "Recompras brutas anuales", "Efectivo gastado en recompras. No descuenta emisiones ni demuestra reducción neta de acciones.", "money"),
        ("stockCompensation", "Remuneración en acciones", "Importe del estado de flujos; puede diluir al accionista aunque no sea salida de efectivo inmediata.", "money"),
    ):
        metric(key, label, latest.get(key), formula, fmt, reason=sector_reason if key in ("roic", "debtEbitda", "ccc", "conversion", "fcfPayout") else None)
    available = sum(m["value"] is not None for m in metrics)
    return {"blocks": [{"key": "advanced", "title": "Métricas avanzadas", "metrics": metrics}],
            "history": history, "as_of": now, "source": source, "currency": financial,
            "coverage": {"available": available, "total": len(metrics)}}


# ── P/E actual contra su promedio histórico ─────────────────────────────────
PE_MIN_POINTS = 250          # ~1 año de sesiones: menos que eso no es un "promedio histórico"
PE_MAX_EPS_GROWTH = 0.60     # EPS creciendo >60 %/año: el promedio describe otra empresa
PE_MAX_EPS_DROP = -0.25      # EPS cayendo >25 %/año: el P/E de hoy está inflado por ganancias deprimidas
PE_MAX_SESGO = 0.25          # promedio a más de 25 % de la mediana: lo arrastran unos pocos días extremos
PE_BANDA = 20                # % de distancia al promedio desde la que el P/E está claramente bajo o alto

EPS_TOLERANCIA = 0.03        # diferencia admitida entre las dos fuentes en un mismo ejercicio
EPS_REDONDEO = 0.011         # ...o un centavo: el EPS se publica con dos decimales
_EPOCH = datetime(1970, 1, 1).toordinal()


def pe_nivel(compare) -> str | None:
    """«low», «high» o «near» respecto de su propio promedio; None si no hay un promedio
    comparable. Es la única regla para el color de la fila, el chip y la guía de lectura."""
    if not compare or compare.get("reliable") is False or compare.get("diff_pct") is None:
        return None
    diferencia = compare["diff_pct"]
    return "low" if diferencia <= -PE_BANDA else "high" if diferencia >= PE_BANDA else "near"


def _dia(fecha):
    return datetime.fromisoformat(fecha[:10]).toordinal() - _EPOCH


def pe_inputs(info):
    """EPS diluido por cierre de ejercicio (más el EPS de los últimos 12 meses) para
    que el router, que es quien tiene las barras de precio, calcule el promedio.
    `sec_eps` es la historia larga de SEC EDGAR, todavía sin ajustar por splits."""
    income = info.get("_annual", {}).get("income_stmt", {})
    sec_eps = (info.get("_sec") or {}).get("eps") or []
    # Estados en otra moneda que la de cotización (TSM en TWD, BABA en CNY): el EPS anual
    # no se puede dividir contra precios en dólares. Sin EPS anual no hay comparativo.
    financial, quote_currency = info.get("financialCurrency"), info.get("currency")
    if financial and quote_currency and financial != quote_currency:
        income, sec_eps = {}, []
    eps = {}
    for date, rows in income.items():
        value = number(rows.get("Diluted EPS"))
        if value is None:
            value = number(rows.get("Basic EPS"))
        if value is not None:
            eps[date] = value
    result = {"eps": eps, "trailing_eps": number(info.get("trailingEps")),
              "trailing_pe": number(info.get("trailingPE"))}
    if sec_eps:
        result["sec_eps"] = sec_eps
    return result


def eps_historico(eps, sec_eps, splits, primer_dia=None):
    """Alarga el EPS anual de Yahoo (3–4 ejercicios) con el de SEC EDGAR (10 o más).

    El de la SEC viene como se presentó en su día: lo anterior a un split hay que
    dividirlo por la proporción de cada split posterior a esa presentación. Como
    comprobación, en los ejercicios que están en las dos fuentes el resultado debe
    coincidir; si no coincide (o no hay ninguno en común) se devuelve solo el de Yahoo.
    Devuelve (eps por fecha de cierre, días de cierre que salen de la SEC)."""
    eps = dict(eps or {})
    if not eps or not sec_eps or splits is None:
        return eps, set()
    ajustado = {}
    for hecho in sec_eps:
        try:
            presentado, valor = _dia(hecho["filed"]), float(hecho["val"])
            # Un split anterior a los precios guardados no se conoce: ese ejercicio no se usa.
            if primer_dia is not None and presentado < primer_dia:
                continue
            for dia, proporcion in splits:
                if dia > presentado and proporcion > 0:
                    valor /= proporcion
            ajustado[_dia(hecho["fin"])] = (hecho["fin"][:10], valor)
        except (KeyError, TypeError, ValueError):
            continue
    comunes = 0
    for fecha, valor in eps.items():
        cerca = [v for dia, (_, v) in ajustado.items() if abs(dia - _dia(fecha)) <= 7]
        if cerca:
            comunes += 1
            if abs(cerca[0] - valor) > max(EPS_TOLERANCIA * abs(valor), EPS_REDONDEO):
                return eps, set()
    if not comunes:
        return eps, set()
    propios = [_dia(fecha) for fecha in eps]
    largo = {fecha: valor for dia, (fecha, valor) in ajustado.items()
             if all(abs(dia - d) > 7 for d in propios)}
    de_la_sec = {_dia(fecha) for fecha in largo}
    largo.update(eps)
    return largo, de_la_sec


def pe_vs_average(inputs, bars, splits=None):
    """Promedio del P/E diario (cierre ÷ EPS interpolado entre cierres de ejercicio) y
    cuánto se aleja el P/E de hoy. Solo cuenta el tramo reciente con ganancias: si hubo
    un ejercicio con pérdidas, el promedio empieza después. None si no hay P/E hoy o no
    quedan al menos 3 ejercicios. Con EPS creciendo o cayendo muy rápido, o con un
    promedio arrastrado por pocos días extremos, se entrega con `reliable: False`.

    `splits` (los de `bars`) permite alargar el EPS con el de la SEC hasta 10 años. Si
    ese promedio largo no es fiable y el corto (solo Yahoo) sí, se entrega el corto:
    diez años de una empresa que era otra no dicen más que cuatro de la de hoy."""
    current = (inputs or {}).get("trailing_pe")
    if current is None or current <= 0 or not bars:
        return None
    eps, de_la_sec = eps_historico(inputs.get("eps"), inputs.get("sec_eps"), splits, bars[0].t // 86400)
    largo = _pe_promedio(inputs, bars, eps, de_la_sec)
    if de_la_sec and not (largo and largo["reliable"]):
        corto = _pe_promedio(inputs, bars, inputs.get("eps") or {}, set())
        if corto and (corto["reliable"] or not largo):
            return corto
    return largo


def _pe_promedio(inputs, bars, eps, de_la_sec):
    current = inputs["trailing_pe"]
    if len(eps) < 3:
        return None
    anchors = sorted((_dia(d), v) for d, v in eps.items())
    last_day = bars[-1].t // 86400
    trailing = inputs.get("trailing_eps")
    if trailing is not None and last_day > anchors[-1][0]:
        anchors.append((last_day, trailing))
    perdidas = [i for i, (_, v) in enumerate(anchors) if v <= 0]
    if perdidas:
        anchors = anchors[perdidas[-1] + 1:]
    if len(anchors) < 3:
        return None
    values, i, first, last = [], 0, None, None
    for bar in bars:
        day = bar.t // 86400
        if day < anchors[0][0] or day > anchors[-1][0]:
            continue
        while i < len(anchors) - 2 and day > anchors[i + 1][0]:
            i += 1
        (d0, e0), (d1, e1) = anchors[i], anchors[i + 1]
        values.append(bar.c / (e0 + (e1 - e0) * (day - d0) / (d1 - d0)))
        first, last = day if first is None else first, day
    if len(values) < PE_MIN_POINTS:
        return None
    years = (last - first) / 365.25
    if years < 1:
        return None
    # El crecimiento se mide sobre el mismo tramo que se promedia.
    inicio = next((a for a in reversed(anchors) if a[0] <= first), anchors[0])
    growth = (anchors[-1][1] / inicio[1]) ** (365.25 / max(anchors[-1][0] - inicio[0], 1)) - 1
    average = sum(values) / len(values)
    median = sorted(values)[len(values) // 2]
    reliable = PE_MAX_EPS_DROP <= growth <= PE_MAX_EPS_GROWTH and abs(average / median - 1) <= PE_MAX_SESGO
    return {"average": round(average, 2), "diff_pct": round((current / average - 1) * 100, 1),
            "years": round(years, 1), "reliable": reliable,
            "source": "Yahoo + SEC EDGAR" if any(d >= inicio[0] for d in de_la_sec) else "Yahoo"}
