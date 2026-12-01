"""Guía de lectura de la ficha fundamental: seis preguntas, en orden, cada una respondida
con los datos de la empresa en una frase.

No pone nota ni dice si comprar (docs/DECISIONES.md, D11 y D15): ordena los datos que ya
están en la ficha y señala por cuál pregunta conviene empezar. Es cálculo puro: recibe la
ficha ya armada y no sale a Internet ni lee la base.
"""

from .fundamental_research import pe_nivel

_SECTOR_DEUDA_NORMAL = {
    "Financial Services": "bancos y financieras",
    "Utilities": "empresas de servicios públicos",
    "Real Estate": "inmobiliarias",
}
# Qué tan llamativo es lo que se encontró: 0 nada especial, 1 para mirar, 2 lo que decide.
NORMAL, MIRAR, DECIDE = 0, 1, 2


def _pct(valor: float, signo: bool = False) -> str:
    texto = f"{valor * 100:+.1f}%" if signo else f"{valor * 100:.1f}%"
    return texto.replace(".0%", "%")


def _metricas(ficha: dict) -> dict:
    return {m["key"]: m for bloque in ficha.get("blocks") or [] for m in bloque["metrics"]}


def _ganancias(v, texto, sector):
    margen, libre, operativo, utilidad = v("profitMargins"), v("freeCashflow"), v("operatingCashflow"), v("netIncomeToCommon")
    if margen is None:
        return NORMAL, "Sin dato de margen neto: no se puede responder con la ficha."
    if margen < 0:
        return DECIDE, f"No: pierde dinero (margen neto {_pct(margen)}). Lo que importa es cuánto le dura la caja y cuándo deja de perder."
    if sector == "Financial Services":
        roe = v("returnOnEquity")
        extra = f" y rinde {_pct(roe)} sobre su patrimonio (ROE)" if roe is not None else ""
        return NORMAL, f"Gana {_pct(margen)} de cada venta{extra}. En bancos y financieras la caja libre no se lee igual: no se usa aquí."
    if libre is None:
        return NORMAL, f"Gana {_pct(margen)} de cada venta, pero falta el dato de caja libre para confirmarlo."
    if libre < 0 and operativo is not None and operativo > 0:
        return DECIDE, (f"Gana {_pct(margen)} de cada venta, pero la caja libre es negativa ({texto('freeCashflow')}): "
                        f"invierte más de lo que genera ({texto('operatingCashflow')}). La pregunta es si esa inversión va a rendir.")
    if libre < 0:
        return DECIDE, f"En los libros gana ({_pct(margen)} de margen), pero quema caja: flujo libre {texto('freeCashflow')}."
    if utilidad and utilidad > 0 and libre < 0.6 * utilidad:
        inicio = (f"Gana {_pct(margen)} de cada venta, pero la caja libre ({texto('freeCashflow')}) es bastante menor "
                  f"que la utilidad ({texto('netIncomeToCommon')})")
        if operativo is not None and operativo >= 0.8 * utilidad:
            return MIRAR, f"{inicio}: reinvierte casi todo lo que genera ({texto('operatingCashflow')}). La pregunta es si esa inversión va a rendir."
        return MIRAR, (f"{inicio}. Conviene saber por qué: los dos datos pueden ser de fechas distintas, "
                       "o no toda la ganancia se está convirtiendo en caja.")
    return NORMAL, f"Sí: gana {_pct(margen)} de cada venta y la caja lo respalda (caja libre {texto('freeCashflow')})."


def _aguante(v, sector):
    deuda, liquidez = v("debtToEquity"), v("currentRatio")
    if deuda is None and sector == "Financial Services":
        return NORMAL, "En bancos y financieras la deuda son sobre todo los depósitos de sus clientes: este dato no se lee igual."
    if deuda is None:
        return NORMAL, "Sin dato de deuda interpretable: no se puede responder con la ficha."
    cubre = f" y sus activos de corto plazo cubren {liquidez:.1f} veces lo que debe a corto plazo" if liquidez is not None else ""
    if sector in _SECTOR_DEUDA_NORMAL:
        nivel = MIRAR if deuda > 100 else NORMAL
        return nivel, (f"Deuda de {deuda:.0f}% del patrimonio. En {_SECTOR_DEUDA_NORMAL[sector]} endeudarse es parte del "
                       "negocio: lo que hay que vigilar es cuánto le cuestan los intereses cuando suben las tasas.")
    if deuda > 200:
        return DECIDE, f"Es el punto débil: deuda de {deuda:.0f}% del patrimonio{cubre}. Un mal año la obliga a refinanciar o vender."
    if deuda > 100 or (liquidez is not None and liquidez < 0.8):
        return MIRAR, f"Con poco margen: deuda de {deuda:.0f}% del patrimonio{cubre}."
    return NORMAL, f"Sí: deuda de {deuda:.0f}% del patrimonio{cubre}."


def _crecimiento(v):
    ventas, utilidades = v("revenueGrowth"), v("earningsGrowth")
    if ventas is None:
        return NORMAL, "Sin dato de crecimiento de ventas: mira la tendencia de ingresos más abajo."
    gana = f" y utilidades {_pct(utilidades, True)}" if utilidades is not None else ""
    base = f"ventas {_pct(ventas, True)}{gana} contra el mismo trimestre del año anterior"
    if ventas < -0.02:
        return DECIDE, f"No: {base}. Lo que decide es si la caída es pasajera o el negocio se está achicando."
    if utilidades is not None and utilidades < -0.1:
        vende = "Vende más" if ventas >= 0.03 else "Vende casi lo mismo"
        return MIRAR, f"{vende} pero gana menos: {base}. Averigua si fue un trimestre raro o si los márgenes se están apretando."
    if ventas > 0.4:
        return MIRAR, f"Muy rápido: {base}. Ese ritmo no dura: piensa qué pasa con las ganancias cuando baje."
    if ventas < 0.03:
        return MIRAR, f"Casi no crece: {base}."
    if ventas >= 0.15:
        return NORMAL, f"Sí, con fuerza: {base}."
    return NORMAL, f"Sí, a ritmo moderado: {base}."


def _precio_relativo(pe, comparacion):
    """(«bajo» | «alto» | «medio», cómo decirlo). Contra su propio promedio si es comparable;
    si no, contra rangos generales (menos de 18 o más de 35 veces las ganancias)."""
    propio = pe_nivel(comparacion)
    if propio:
        nivel = {"low": "bajo", "high": "alto", "near": "medio"}[propio]
        return nivel, {"bajo": "P/E por debajo de su promedio", "alto": "P/E por encima de su promedio", "medio": "P/E cerca de su promedio"}[nivel]
    nivel = "bajo" if pe < 18 else "alto" if pe > 35 else "medio"
    return nivel, f"P/E {nivel}"


_SECTORES_CICLICOS = {"Basic Materials", "Energy", "Industrials"}
_INDUSTRIAS_CICLICAS = ("semiconductor", "auto")


def _es_ciclico(sector, industria) -> bool:
    return sector in _SECTORES_CICLICOS or any(palabra in (industria or "").lower() for palabra in _INDUSTRIAS_CICLICAS)


def _precio(v, comparacion):
    pe, ps = v("trailingPE"), v("priceToSalesTrailing12Months")
    if pe is None:
        ventas = f" Se mira el P/S: pagas {ps:.1f} veces sus ventas de un año." if ps is not None else ""
        return NORMAL, "No tiene P/E porque no hay ganancias que comparar con el precio." + ventas
    frase = f"P/E {pe:.1f}: pagas {pe:.0f} veces lo que ganó en el último año."
    if comparacion and comparacion.get("average") is not None:
        anios = max(1, round(comparacion.get("years") or 1))
        if comparacion.get("reliable") is False or comparacion.get("diff_pct") is None:
            frase += f" Su promedio de {anios} años ({comparacion['average']:.1f}) no sirve de vara: sus ganancias cambiaron demasiado."
        else:
            frase += f" Su promedio de {anios} año{'s' if anios != 1 else ''} es {comparacion['average']:.1f} ({comparacion['diff_pct']:+.0f}%)."
    return NORMAL, frase + " Por sí solo no dice caro ni barato: sigue con la 5."


def _mercado(v, comparacion, sector=None, industria=None):
    pe, ventas = v("trailingPE"), v("revenueGrowth")
    if pe is None:
        return MIRAR, "Sin ganancias, el precio se apoya entero en lo que se espera que gane más adelante."
    nivel, dicho = _precio_relativo(pe, comparacion)
    ciclico = _es_ciclico(sector, industria)
    if ventas is None:
        return NORMAL, f"{dicho}; falta el crecimiento de ventas para saber qué está suponiendo el mercado."
    if nivel == "bajo" and ventas >= 0.15:
        pico = " En negocios cíclicos el P/E más bajo suele darse en el pico de ganancias." if ciclico else ""
        return DECIDE, f"{dicho} en una empresa que crece: el mercado no cree que esas ganancias duren. Averigua si tiene razón.{pico}"
    if nivel == "bajo" and ventas < -0.02:
        return DECIDE, f"{dicho} con ventas cayendo: el mercado espera que sigan cayendo. Solo es barato si la caída se detiene."
    if nivel == "bajo":
        return NORMAL, f"{dicho} y crece poco: el mercado espera poco de ella. Pregúntate qué ve para pagar menos."
    if nivel == "alto" and ventas < 0.10:
        fondo = " En negocios cíclicos el P/E más alto suele darse cuando las ganancias tocan fondo." if ciclico else ""
        return DECIDE, f"{dicho} con poco crecimiento: el precio ya da por hecha una mejora. Si no llega, no hay margen.{fondo}"
    if nivel == "alto":
        return MIRAR, f"{dicho}: el precio da por hecho que seguirá creciendo así. Cualquier tropiezo pesa más de lo normal."
    return NORMAL, f"{dicho} para su crecimiento: el mercado no descuenta ni un salto ni una caída."


def _analistas(analistas, precio):
    a = analistas or {}
    alto, bajo, medio = a.get("target_high"), a.get("target_low"), a.get("target")
    if not medio or not alto or not bajo or bajo <= 0:
        return NORMAL, "Sin precios objetivo de analistas para comparar."
    veces = alto / bajo
    fuerte = ("no hay acuerdo ni en la dirección: incertidumbre alta" if precio and bajo < precio < alto
              else "desacuerdo fuerte: incertidumbre alta")
    acuerdo = fuerte if veces >= 2.5 else "desacuerdo normal" if veces >= 1.6 else "bastante acuerdo entre ellos"
    frase = f"Objetivos entre {bajo:.2f} y {alto:.2f} (el más alto es {veces:.1f} veces el más bajo): {acuerdo}."
    if precio and medio < precio:
        frase += f" El promedio ({medio:.2f}) está por debajo del precio de hoy."
    return (MIRAR if veces >= 2.5 else NORMAL), frase


def _armar(respuestas, cierre=None) -> dict:
    items = [{"n": i, "key": clave, "question": pregunta, "reading": lectura, "level": nivel}
             for i, (clave, pregunta, (nivel, lectura)) in enumerate(respuestas, 1)]
    mayor = max(item["level"] for item in items)
    foco = next(item["key"] for item in items if item["level"] == mayor) if mayor > NORMAL else None
    guia = {"items": items, "focus": foco}
    if cierre:
        guia["closing"] = cierre
    return guia


# ── ETF y fondos: lo que importa es qué llevan dentro y cuánto cuestan ──────────────────

def _fondo_contenido(fondo):
    posiciones, peso = fondo.get("top_holdings") or [], fondo.get("top_weight")
    if not posiciones or not peso:
        return NORMAL, "Sin el detalle de sus posiciones: no se puede ver qué lleva dentro."
    mayores = ", ".join(p["symbol"] for p in posiciones[:3])
    base = f"Sus 10 mayores posiciones suman {_pct(peso)} del fondo"
    if peso >= 0.40:
        return MIRAR, f"{base}: está concentrado. Lo que pase con {mayores} pesa mucho más que el resto."
    if peso >= 0.20:
        return NORMAL, f"{base}: reparto intermedio, con {mayores} a la cabeza."
    return NORMAL, f"{base}: muy repartido. Ninguna empresa lo mueve por sí sola."


def _fondo_sectores(fondo):
    sectores = fondo.get("sectors") or []
    if not sectores:
        return NORMAL, "Sin el reparto por sectores."
    mayor = sectores[0]
    if mayor["weight"] >= 0.40:
        return MIRAR, (f"{_pct(mayor['weight'])} está en {mayor['name'].lower()}: más que «el mercado», "
                       "es una apuesta a ese sector. Si ya tienes acciones de ese sector, se suman.")
    segundo = f" y {sectores[1]['name'].lower()} ({_pct(sectores[1]['weight'])})" if len(sectores) > 1 else ""
    return NORMAL, f"Repartido: lo que más pesa es {mayor['name'].lower()} ({_pct(mayor['weight'])}){segundo}."


def _fondo_costo(fondo):
    comision = fondo.get("expense_ratio")
    if comision is None:
        return NORMAL, "Sin dato de la comisión anual."
    base = f"Comisión de {comision * 100:.2f}% al año: {comision * 1000:.2f} por cada 1000 invertidos, se gane o se pierda"
    if comision > 0.006:
        return MIRAR, f"{base}. Es alta para un ETF: compárala con fondos parecidos."
    if comision > 0.002:
        return NORMAL, f"{base}. Está en la zona media."
    return NORMAL, f"{base}. Es baja."


def _fondo_precio(fondo):
    pe = fondo.get("pe")
    if not pe:
        return NORMAL, "Sin P/E de la canasta."
    return NORMAL, (f"P/E de la canasta {pe:.1f}: pagas {pe:.0f} veces lo que ganan en un año las empresas que contiene. "
                    "Es un promedio: dentro hay empresas mucho más caras y más baratas.")


def construir_fondo(fondo: dict) -> dict:
    """Cuatro preguntas para un ETF o fondo. Mismo formato que `construir`."""
    return _armar([
        ("contenido", "¿Qué estás comprando?", _fondo_contenido(fondo)),
        ("sectores", "¿En qué sectores está?", _fondo_sectores(fondo)),
        ("costo", "¿Cuánto pagas por tenerlo?", _fondo_costo(fondo)),
        ("precio", "¿Qué tan caro está lo que lleva dentro?", _fondo_precio(fondo)),
    ], "Un ETF no se analiza como una empresa: lo que decides es si quieres esa canasta, con ese reparto y a ese costo.")


def construir(ficha: dict) -> dict | None:
    """Devuelve {"items": [...], "focus": clave o None}. Cada ítem: n, key, question, reading
    y level (0 normal, 1 para mirar, 2 lo que decide). `focus` es la pregunta por la que
    conviene empezar: la de mayor nivel y, si empatan, la primera en el orden de lectura.
    Para un ETF o fondo las preguntas son otras (`construir_fondo`)."""
    if ficha.get("error"):
        return None
    if ficha.get("fund"):
        return construir_fondo(ficha["fund"])
    if ficha.get("is_fund") or not ficha.get("blocks"):
        return None
    metricas = _metricas(ficha)

    def v(clave):
        valor = (metricas.get(clave) or {}).get("value")
        return valor if isinstance(valor, (int, float)) and not isinstance(valor, bool) else None

    def texto(clave):
        return (metricas.get(clave) or {}).get("display") or "sin dato"

    sector = ficha.get("sector")
    comparacion = (metricas.get("trailingPE") or {}).get("compare")
    respuestas = [
        ("ganancias", "¿Gana dinero de verdad?", _ganancias(v, texto, sector)),
        ("aguante", "¿Aguanta un mal año?", _aguante(v, sector)),
        ("crecimiento", "¿Crece, y puede seguir así?", _crecimiento(v)),
        ("precio", "¿Cuánto pagas por eso?", _precio(v, comparacion)),
        ("mercado", "¿Qué está suponiendo el mercado?", _mercado(v, comparacion, sector, ficha.get("industry"))),
        ("analistas", "¿Qué tan de acuerdo están los analistas?", _analistas(ficha.get("analysts"), ficha.get("price"))),
    ]
    return _armar(respuestas)
