"""Estados financieros oficiales de SEC EDGAR (empresas que presentan en EE. UU.).

Se toman dos cosas, las que Yahoo da cortas o incompletas (docs/DECISIONES.md, D13):
- el EPS diluido de cada ejercicio, para el P/E promedio de 10 años;
- el flujo de caja operativo y la inversión (capex) de los últimos 12 meses.
El resto de la ficha sigue saliendo de Yahoo. Las empresas extranjeras (formulario 20-F,
normas IFRS) no se leen: no presentan trimestres.

La API es gratuita y sin clave. La SEC pide que el programa se identifique con un
User-Agent y no pase de 10 consultas por segundo.
"""
import logging
import time
from datetime import date

import httpx

from . import cache
from .config import get_settings

logger = logging.getLogger(__name__)

TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"
VIGENCIA_DATOS = 24 * 3600           # los estados cambian cuatro veces al año
VIGENCIA_TICKERS = 30 * 24 * 3600    # la lista ticker -> empresa casi no cambia

ANUAL = (350, 380)                   # días de un ejercicio (los hay de 52 y de 53 semanas)
FORMULARIOS_ANUALES = ("10-K", "20-F", "40-F")
EPS = ("EarningsPerShareDiluted", "EarningsPerShareBasicAndDiluted", "EarningsPerShareBasic")
OPERATIVO = ("NetCashProvidedByUsedInOperatingActivities",
             "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations")
CAPEX = ("PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets",
         "PaymentsToAcquireOtherPropertyPlantAndEquipment", "PaymentsForCapitalImprovements")


# ── Lectura de los hechos XBRL (sin red: se prueba con datos fijos) ─────────
def _dias(desde: str, hasta: str) -> int:
    return (date.fromisoformat(hasta) - date.fromisoformat(desde)).days


def _periodos(gaap: dict, etiqueta: str, unidad: str, solo_ejercicios: bool = False) -> list[dict]:
    """Un valor por período (inicio, fin): el de la presentación más reciente, que es el
    que la empresa dejó corregido (por un split, por ejemplo). Con `solo_ejercicios`,
    solo los ejercicios completos de los informes anuales."""
    ultimo = {}
    for hecho in gaap.get(etiqueta, {}).get("units", {}).get(unidad, []):
        try:
            if solo_ejercicios and not (str(hecho.get("form") or "").startswith(FORMULARIOS_ANUALES)
                                        and ANUAL[0] <= _dias(hecho["start"], hecho["end"]) <= ANUAL[1]):
                continue
            clave = (hecho["start"], hecho["end"])
            if clave not in ultimo or hecho["filed"] >= ultimo[clave]["filed"]:
                ultimo[clave] = {"ini": hecho["start"], "fin": hecho["end"], "val": float(hecho["val"]),
                                 "filed": hecho["filed"], "form": hecho.get("form") or "",
                                 "dias": _dias(hecho["start"], hecho["end"])}
        except (KeyError, TypeError, ValueError):
            continue
    return list(ultimo.values())


def eps_por_ejercicio(gaap: dict) -> list[dict]:
    """EPS de cada ejercicio tal como lo dice el último informe anual que lo incluye:
    [{"fin", "val", "filed"}], del más antiguo al más reciente. `filed` hace falta para
    saber qué splits posteriores todavía no están descontados."""
    por_fin = {}
    for etiqueta in EPS:    # en orden de preferencia: el diluido manda
        mejores = {}
        for periodo in _periodos(gaap, etiqueta, "USD/shares", solo_ejercicios=True):
            if periodo["fin"] not in mejores or periodo["filed"] > mejores[periodo["fin"]]["filed"]:
                mejores[periodo["fin"]] = periodo
        for fin, periodo in mejores.items():
            por_fin.setdefault(fin, {"fin": fin, "val": periodo["val"], "filed": periodo["filed"]})
    return [por_fin[fin] for fin in sorted(por_fin)]


def _doce_meses(periodos: list[dict], fin: str | None = None) -> float | None:
    """Valor de los 12 meses que terminan en `fin` (por defecto, el último presentado).

    Los flujos de un trimestral vienen acumulados desde el inicio del ejercicio, así que
    12 meses = ejercicio anterior + acumulado de este año − el mismo acumulado un año antes.
    Algunas empresas (Amazon) ya presentan los 12 meses directamente."""
    if not periodos:
        return None
    fin = fin or max(p["fin"] for p in periodos)
    del_fin = [p for p in periodos if p["fin"] == fin and p["dias"] <= ANUAL[1]]
    if not del_fin:
        return None
    acumulado = max(del_fin, key=lambda p: p["dias"])
    if acumulado["dias"] >= ANUAL[0]:
        return acumulado["val"]
    anterior = next((p for p in periodos if ANUAL[0] <= p["dias"] <= ANUAL[1]
                     and abs(_dias(p["fin"], acumulado["ini"]) - 1) <= 3), None)
    if anterior is None:
        return None
    previo = next((p for p in periodos if abs(_dias(p["ini"], anterior["ini"])) <= 3
                   and abs(p["dias"] - acumulado["dias"]) <= 10), None)
    if previo is None:
        return None
    return anterior["val"] + acumulado["val"] - previo["val"]


def _la_mas_reciente(gaap: dict, etiquetas: tuple) -> tuple[str | None, list[dict]]:
    """Las empresas cambian de etiqueta con los años: vale la que llega más cerca de hoy."""
    series = [(etiqueta, _periodos(gaap, etiqueta, "USD")) for etiqueta in etiquetas]
    series = [s for s in series if s[1]]
    return max(series, key=lambda s: max(p["fin"] for p in s[1])) if series else (None, [])


def flujo_de_caja(gaap: dict) -> dict | None:
    """{"ocf", "capex", "hasta", "anual": {fin: {"ocf", "capex"}}} en dólares, o None.
    `capex` va en positivo (es un pago). `anual` trae los últimos ejercicios, para poder
    comprobar que estas etiquetas miden lo mismo que la otra fuente."""
    (etiqueta_ocf, operativo), (etiqueta_capex, capex) = _la_mas_reciente(gaap, OPERATIVO), _la_mas_reciente(gaap, CAPEX)
    if not operativo or not capex:
        return None
    hasta = max(p["fin"] for p in operativo)
    ocf, inversion = _doce_meses(operativo, hasta), _doce_meses(capex, hasta)
    if ocf is None or inversion is None:
        return None
    ejercicios_capex = {p["fin"]: p["val"] for p in _periodos(gaap, etiqueta_capex, "USD", solo_ejercicios=True)}
    anual = {p["fin"]: {"ocf": p["val"], "capex": abs(ejercicios_capex[p["fin"]])}
             for p in _periodos(gaap, etiqueta_ocf, "USD", solo_ejercicios=True) if p["fin"] in ejercicios_capex}
    return {"ocf": ocf, "capex": abs(inversion), "hasta": hasta,
            "anual": {fin: anual[fin] for fin in sorted(anual)[-4:]}}


def extraer(companyfacts: dict) -> dict:
    gaap = (companyfacts.get("facts") or {}).get("us-gaap") or {}
    return {"eps": eps_por_ejercicio(gaap), "flujo": flujo_de_caja(gaap)}


# ── Descarga ────────────────────────────────────────────────────────────────
def _descargar(url: str) -> dict:
    respuesta = httpx.get(url, timeout=30, headers={
        "User-Agent": get_settings().sec_user_agent, "Accept-Encoding": "gzip, deflate"})
    respuesta.raise_for_status()
    return respuesta.json()


def _cik(ticker: str) -> int | None:
    guardado = cache.leer("sec:tickers")
    if guardado and time.time() - guardado[0] < VIGENCIA_TICKERS:
        mapa = guardado[1]
    else:
        mapa = {str(fila["ticker"]).upper(): int(fila["cik_str"]) for fila in _descargar(TICKERS_URL).values()}
        cache.guardar("sec:tickers", mapa)
    return mapa.get(ticker.upper().replace(".", "-"))


def datos(ticker: str, force: bool = False) -> dict | None:
    """Lo que EDGAR tiene del ticker (ver `extraer`), o None si no presenta ahí, si la
    consulta falló o si la fuente está apagada (SEC_EDGAR=false). Nunca lanza: la ficha
    funciona igual sin esto, con lo de Yahoo."""
    if not get_settings().sec_edgar:
        return None
    ticker = ticker.upper()
    clave = f"sec:datos:{ticker}"
    guardado = cache.leer(clave)
    if guardado and not force and time.time() - guardado[0] < VIGENCIA_DATOS:
        return guardado[1] or None
    try:
        cik = _cik(ticker)
        resultado = extraer(_descargar(FACTS_URL.format(cik=cik))) if cik else {}
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code != 404:
            logger.warning("SEC EDGAR no respondió para %s: %s", ticker, exc)
            return (guardado[1] or None) if guardado else None
        resultado = {}      # está en la lista pero no tiene datos: se recuerda, como el que no presenta
    except Exception as exc:  # noqa: BLE001 — una fuente opcional nunca tumba la ficha
        logger.warning("SEC EDGAR no respondió para %s: %s", ticker, exc)
        return (guardado[1] or None) if guardado else None
    cache.guardar(clave, resultado)
    return resultado or None
