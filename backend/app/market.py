"""Descarga de datos de mercado: yfinance (primaria) o Twelve Data (si hay clave).

Los precios diarios se guardan en memoria y en disco (`cache.py`). Una descarga hecha
después del cierre sirve hasta la siguiente apertura, así que fuera del horario de
mercado la app no vuelve a salir a Internet; con el mercado abierto se renueva cada
5 minutos. Reintentos con backoff exponencial. Los errores se propagan como MarketError;
nunca deben tumbar el scheduler ni los endpoints (cada capa los captura por ticker).
"""
import re
import threading
from datetime import datetime, timedelta
from pathlib import Path
import time
import logging
from zoneinfo import ZoneInfo

import httpx

from . import cache
from .config import get_settings
from .models import Bar

logger = logging.getLogger(__name__)

CACHE_TTL_SECONDS = 300
MAX_RETRIES = 3
HISTORY_YEARS = 5       # lo que reciben gráficos y señales
DOWNLOAD_YEARS = 10     # lo que se baja y se guarda: el P/E promedio usa los 10 años

NUEVA_YORK = ZoneInfo("America/New_York")
APERTURA = (9, 30)
# Media hora después del cierre regular: para entonces la vela del día ya no cambia.
CIERRE = (16, 30)


class Barras(list):
    """Barras diarias (más antiguas primero) con los splits del mismo período:
    `splits` es [(día, proporción)] o None si la fuente no los informa."""
    splits = None


_cache: dict[str, tuple[float, Barras, list[Bar]]] = {}     # ticker -> (cuándo, todo, últimos 5 años)
_errores: dict[str, tuple[float, str]] = {}
_candados: dict[str, threading.Lock] = {}
_cache_lock = threading.Lock()
_yahoo_initialized = False


class MarketError(Exception):
    """Error al obtener datos de mercado para un ticker."""


def active_source() -> str:
    return "twelvedata" if get_settings().twelve_data_key else "yahoo"


def horario_de_nueva_york(ticker: str) -> bool:
    """Falso para lo que cotiza a otras horas: cripto (BTC-USD), divisas (EURUSD=X),
    futuros (ES=F) y bolsas de otros países (SAN.MC). BRK.B y BRK-B sí son de Nueva York."""
    return not ("=" in ticker or re.search(r"-[A-Z]{3,4}$", ticker) or re.search(r"\.[A-Z]{2,}$", ticker))


def vigente(guardado_en: float, ticker: str, ahora: float | None = None,
            ttl: float = CACHE_TTL_SECONDS) -> bool:
    """¿Sigue sirviendo lo que se bajó en `guardado_en`?

    Siempre durante `ttl` segundos. Pasado eso, solo si el mercado de Nueva York está
    cerrado y la descarga es posterior al último cierre: hasta la próxima apertura el
    dato no puede cambiar. Los feriados no se conocen; ese día simplemente se renueva
    cada `ttl`, como en una sesión normal."""
    ahora = time.time() if ahora is None else ahora
    if ahora - guardado_en < ttl:
        return True
    if not horario_de_nueva_york(ticker):
        return False
    local = datetime.fromtimestamp(ahora, NUEVA_YORK)
    hora = (local.hour, local.minute)
    if local.weekday() < 5 and APERTURA <= hora < CIERRE:
        return False
    dia = local if local.weekday() < 5 and hora >= CIERRE else local - timedelta(days=1)
    while dia.weekday() >= 5:
        dia -= timedelta(days=1)
    cierre = datetime(dia.year, dia.month, dia.day, *CIERRE, tzinfo=NUEVA_YORK)
    return guardado_en >= cierre.timestamp()


def _fetch_yfinance(ticker: str) -> list[Bar]:
    import yfinance as yf

    global _yahoo_initialized
    with _cache_lock:
        if not _yahoo_initialized:
            cache_dir = Path(get_settings().db_path).parent / "yfinance-cache"
            yf.set_tz_cache_location(str(cache_dir))
            _yahoo_initialized = True

    df = yf.Ticker(ticker).history(period=f"{DOWNLOAD_YEARS}y", interval="1d",
                                   auto_adjust=False)
    if df is None or df.empty:
        raise MarketError(f"Sin datos de Yahoo para {ticker}")
    bars = Barras()
    bars.splits = []
    for idx, row in df.iterrows():
        proporcion = row.get("Stock Splits")
        if proporcion and proporcion == proporcion and proporcion > 0:
            bars.splits.append((int(idx.timestamp()) // 86400, float(proporcion)))
        if row.isna().any():
            continue
        bars.append(Bar(
            t=int(idx.timestamp()),
            o=float(row["Open"]), h=float(row["High"]),
            l=float(row["Low"]), c=float(row["Close"]),
            v=float(row["Volume"]) if "Volume" in row else None,
        ))
    return bars


def _fetch_twelvedata(ticker: str) -> list[Bar]:
    key = get_settings().twelve_data_key
    url = ("https://api.twelvedata.com/time_series"
           f"?symbol={ticker}&interval=1day&outputsize=1300&apikey={key}")
    resp = httpx.get(url, timeout=15)
    resp.raise_for_status()
    data = resp.json()
    if data.get("status") == "error" or "values" not in data:
        raise MarketError(data.get("message", f"Sin datos de Twelve Data para {ticker}"))
    bars = []
    # Twelve Data entrega del más reciente al más antiguo
    for v in reversed(data["values"]):
        ts = int(time.mktime(time.strptime(v["datetime"], "%Y-%m-%d")))
        bars.append(Bar(t=ts, o=float(v["open"]), h=float(v["high"]),
                        l=float(v["low"]), c=float(v["close"]),
                        v=float(v["volume"]) if v.get("volume") not in (None, "") else None))
    return bars


def _recordar(ticker: str, cuando: float, todo: list[Bar]) -> tuple[float, Barras, list[Bar]]:
    if not isinstance(todo, Barras):
        todo, splits = Barras(todo), getattr(todo, "splits", None)
        todo.splits = splits
    desde = todo[-1].t - HISTORY_YEARS * 366 * 86400 if todo else 0
    entrada = (cuando, todo, [b for b in todo if b.t >= desde])
    with _cache_lock:
        _cache[ticker] = entrada
    return entrada


def _de_disco(ticker: str):
    guardado = cache.leer(f"barras:{ticker}")
    if not guardado:
        return None
    try:
        todo = Barras(Bar(t=t, o=o, h=h, l=l, c=c, v=v) for t, o, h, l, c, v in guardado[1]["b"])
        splits = guardado[1].get("s")
        todo.splits = None if splits is None else [(int(d), float(p)) for d, p in splits]
    except (KeyError, TypeError, ValueError):
        return None
    return _recordar(ticker, guardado[0], todo)


def _historial(ticker: str, force: bool) -> tuple[float, Barras, list[Bar]]:
    ticker = ticker.upper()
    inicio = time.time()

    def servible(entrada):
        if not entrada:
            return False
        if entrada[0] >= inicio:     # lo bajó otra petición mientras esta esperaba: sirve aunque se pida forzar
            return True
        return not force and vigente(entrada[0], ticker)

    with _cache_lock:
        hit = _cache.get(ticker)
        candado = _candados.setdefault(ticker, threading.Lock())
    if servible(hit):
        return hit
    # Una sola descarga por ticker a la vez: al abrir la app varias pantallas piden el
    # mismo a la vez, y las demás esperan a la primera en vez de repetirla.
    with candado:
        with _cache_lock:
            hit = _cache.get(ticker)
            fallo = _errores.get(ticker)
        if servible(hit):
            return hit
        if fallo and fallo[0] >= inicio:
            raise MarketError(fallo[1])
        if not force and not hit:
            hit = _de_disco(ticker)
            if servible(hit):
                return hit

        fetch = _fetch_twelvedata if get_settings().twelve_data_key else _fetch_yfinance
        last_err: Exception | None = None
        for attempt in range(MAX_RETRIES):
            try:
                bars = fetch(ticker)
                if len(bars) < 60:
                    raise MarketError(f"Historial insuficiente para {ticker}")
                entrada = _recordar(ticker, time.time(), bars)
                cache.guardar(f"barras:{ticker}", {
                    "b": [[b.t, b.o, b.h, b.l, b.c, b.v] for b in entrada[1]],
                    "s": entrada[1].splits}, ahora=entrada[0])
                return entrada
            except Exception as exc:  # noqa: BLE001 — reintenta ante cualquier fallo
                last_err = exc
                wait = 2 ** attempt
                logger.warning("Fallo al obtener %s (intento %d/%d): %s",
                               ticker, attempt + 1, MAX_RETRIES, exc)
                if attempt < MAX_RETRIES - 1:
                    time.sleep(wait)
        with _cache_lock:
            _errores[ticker] = (time.time(), str(last_err))
        raise MarketError(str(last_err))


def get_bars(ticker: str, force: bool = False) -> list[Bar]:
    """Barras OHLC diarias de los últimos 5 años. `force` vuelve a bajarlas sí o sí."""
    return _historial(ticker, force)[2]


def get_history(ticker: str, force: bool = False) -> Barras:
    """Todo lo guardado (hasta 10 años) con sus splits. Lo usa el P/E promedio."""
    return _historial(ticker, force)[1]


def fetched_at(ticker: str) -> float | None:
    """Cuándo se bajaron los precios que hay en memoria (time.time()), o None."""
    with _cache_lock:
        hit = _cache.get(ticker.upper())
    return hit[0] if hit else None


# Intradía: solo lo usa la pestaña David Trullás. Yahoo limita el histórico
# (1m ≈ 7 días, 5m ≈ 60 días), suficiente para una SMA 200 en esas velas.
INTRADAY_INTERVALS = {"5m": ("60d", "5min"), "1m": ("7d", "1min")}
INTRADAY_TTL_SECONDS = 60
_intraday_cache: dict[tuple[str, str], tuple[float, list[Bar]]] = {}


def _fetch_intraday_yfinance(ticker: str, interval: str) -> list[Bar]:
    import yfinance as yf
    df = yf.Ticker(ticker).history(period=INTRADAY_INTERVALS[interval][0],
                                   interval=interval, auto_adjust=False)
    if df is None or df.empty:
        raise MarketError(f"Sin datos intradía de Yahoo para {ticker}")
    return [Bar(t=int(idx.timestamp()), o=float(row["Open"]), h=float(row["High"]),
                l=float(row["Low"]), c=float(row["Close"]),
                v=float(row["Volume"]) if "Volume" in row else None)
            for idx, row in df.iterrows() if not row.isna().any()]


def _fetch_intraday_twelvedata(ticker: str, interval: str) -> list[Bar]:
    from datetime import datetime, timezone
    key = get_settings().twelve_data_key
    resp = httpx.get("https://api.twelvedata.com/time_series", timeout=20, params={
        "symbol": ticker, "interval": INTRADAY_INTERVALS[interval][1],
        "outputsize": 5000, "timezone": "UTC", "apikey": key})
    resp.raise_for_status()
    data = resp.json()
    if data.get("status") == "error" or "values" not in data:
        raise MarketError(data.get("message", f"Sin datos intradía de Twelve Data para {ticker}"))
    bars = []
    for v in reversed(data["values"]):
        ts = int(datetime.strptime(v["datetime"], "%Y-%m-%d %H:%M:%S")
                 .replace(tzinfo=timezone.utc).timestamp())
        bars.append(Bar(t=ts, o=float(v["open"]), h=float(v["high"]),
                        l=float(v["low"]), c=float(v["close"]),
                        v=float(v["volume"]) if v.get("volume") not in (None, "") else None))
    return bars


def get_intraday_bars(ticker: str, interval: str, force: bool = False) -> list[Bar]:
    """Velas de 5m/1m con caché corta (60 s). Sin reintentos: si falla, la
    pestaña lo informa y el usuario puede volver al diario."""
    if interval not in INTRADAY_INTERVALS:
        raise MarketError(f"Intervalo no soportado: {interval}")
    ticker = ticker.upper()
    key = (ticker, interval)
    with _cache_lock:
        hit = _intraday_cache.get(key)
        if hit and not force and time.monotonic() - hit[0] < INTRADAY_TTL_SECONDS:
            return hit[1]
    fetch = _fetch_intraday_twelvedata if get_settings().twelve_data_key else _fetch_intraday_yfinance
    try:
        bars = fetch(ticker, interval)
    except MarketError:
        raise
    except Exception as exc:  # noqa: BLE001 — cualquier fallo del proveedor se informa igual
        raise MarketError(str(exc)) from exc
    # Los proveedores a veces repiten la vela en curso: Lightweight Charts
    # exige tiempos únicos y ascendentes, así que se deja la última de cada uno.
    bars = sorted({b.t: b for b in bars}.values(), key=lambda b: b.t)
    if len(bars) < 60:
        raise MarketError(f"Historial intradía insuficiente para {ticker}")
    with _cache_lock:
        _intraday_cache[key] = (time.monotonic(), bars)
    return bars


def clear_cache() -> None:
    """Olvida los precios guardados, en memoria y en disco."""
    with _cache_lock:
        _cache.clear()
        _errores.clear()
        _intraday_cache.clear()
    cache.vaciar("barras:")


def closed_bars(bars, now=None):
    """Acciones USA: excluir sesión actual hasta las 17:00 de Nueva York.

    Margen conservador de una hora tras el cierre regular; cierres anticipados
    se confirman también a las 17:00. No sintetiza barras en días sin sesión.
    """
    from datetime import datetime
    from zoneinfo import ZoneInfo
    now = now or datetime.now(ZoneInfo("America/New_York"))
    now = now.astimezone(ZoneInfo("America/New_York"))
    return [b for b in bars if datetime.fromtimestamp(b.t, ZoneInfo("UTC")).date() < now.date()
            or (datetime.fromtimestamp(b.t, ZoneInfo("UTC")).date() == now.date() and now.hour >= 17)]
