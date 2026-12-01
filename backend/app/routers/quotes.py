"""Series OHLC + medias + marcadores de cruce para el gráfico, y settings."""
import logging

from fastapi import APIRouter, Depends, HTTPException

from .. import db, engine, market
from ..auth import require_token
from ..models import ImportarAlertas, OhlcResponse, SettingsPayload

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["quotes"],
                   dependencies=[Depends(require_token)])


@router.get("/quotes/{ticker}/ohlc", response_model=OhlcResponse)
def get_ohlc(ticker: str) -> OhlcResponse:
    ticker = ticker.strip().upper()
    ma_type, fast_len, slow_len = db.get_engine_settings()
    try:
        bars = market.get_bars(ticker)
    except market.MarketError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    fast, slow, markers = engine.cross_markers(bars, ma_type, fast_len, slow_len)
    return OhlcResponse(ticker=ticker, bars=bars, ma_fast=fast,
                        ma_slow=slow, crosses=markers)


@router.get("/settings")
def get_app_settings() -> dict:
    ma_type, fast_len, slow_len = db.get_engine_settings()
    return {"ma_type": ma_type, "fast_len": fast_len, "slow_len": slow_len}


@router.put("/settings")
def update_app_settings(payload: SettingsPayload) -> dict:
    try:
        db.update_engine_settings(payload.ma_type, payload.fast_len, payload.slow_len)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return get_app_settings()


@router.get("/alerts")
def alerts():
    from .. import push, scheduler
    return {"items": db.get_alerts(), "last_scan": scheduler.last_scan(),
            "push_configured": push.push_configured(), "subscriptions": len(db.get_subscriptions())}


@router.post("/alerts/import")
def importar_alertas(payload: ImportarAlertas) -> dict:
    """Trae el historial de alertas de otra instalación (el cuerpo es el `items` de su
    GET /api/alerts). Las que ya existen se saltan; no envía notificaciones."""
    return {"imported": db.import_alerts(payload.items), "total": len(db.get_alerts())}


@router.post("/scan")
def scan_now(refresh: bool = False):
    """`refresh=true` (el botón Actualizar) vuelve a bajar los precios aunque los
    guardados sigan vigentes; al abrir la app se usan los guardados."""
    from .. import scheduler
    return scheduler.scan_watchlist(forzar=refresh)


@router.get("/radar200")
def radar_200(ma_type: str = "sma", refresh: bool = False, ticker: str | None = None):
    from concurrent.futures import ThreadPoolExecutor
    from .. import radar200
    if ma_type not in ("sma", "ema"):
        raise HTTPException(status_code=422, detail="Media inválida")

    def analyze_one(t: str) -> dict:
        try:
            return radar200.analyze(t, market.get_bars(t, force=refresh), ma_type)
        except market.MarketError as exc:
            return {"ticker": t, "error": str(exc)}

    if ticker:
        ticker = ticker.strip().upper()
        item = analyze_one(ticker)
        # Mismo campo "group" que ya lleva cada fila del modo lista -- si no,
        # el detalle de un ticker (usado por el gráfico) queda con una forma
        # distinta a la de la lista para el mismo ticker.
        row = next((r for r in db.get_watchlist() if r["ticker"] == ticker), None)
        item["group"] = row["group_name"] if row else None
        return {"ma_type": ma_type, "period": 200,
                "ma_trend_lookback": radar200.TREND_LOOKBACK, "item": item}

    # Modo lista: sin bars/series (esos solo se piden para el ticker seleccionado,
    # vía ?ticker=, evitando serializar 5 años de historia por cada fila de la lista).
    def summary(row) -> dict:
        result = analyze_one(row["ticker"])
        result = {k: v for k, v in result.items() if k not in ("bars", "series")}
        result["group"] = row["group_name"]
        return result

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(summary, db.get_watchlist()))
    return {"ma_type": ma_type, "period": 200,
            "ma_trend_lookback": radar200.TREND_LOOKBACK, "items": results}


@router.get("/trullas")
def trullas_diagnostic(interval: str = "1d", ticker: str | None = None,
                       atr_mult: float = 2.0, refresh: bool = False):
    """Pestaña David Trullás. Sin `ticker`: resumen diario de toda la watchlist
    (badge de fuerza relativa y señal). Con `ticker`: diagnóstico completo en
    el intervalo pedido, con series para el gráfico."""
    from concurrent.futures import ThreadPoolExecutor
    from .. import trullas
    if interval not in ("1d", "5m", "1m"):
        raise HTTPException(status_code=422, detail="Intervalo inválido")
    if not 0.5 <= atr_mult <= 5:
        raise HTTPException(status_code=422, detail="Multiplicador ATR fuera de rango (0.5–5)")

    def daily_or_none(symbol: str | None):
        if not symbol:
            return None
        try:
            return market.get_bars(symbol, force=refresh)
        except market.MarketError:
            return None

    def analyze_one(t: str, detail: bool) -> dict:
        try:
            daily = market.get_bars(t, force=refresh)
            bars = daily if interval == "1d" or not detail else market.get_intraday_bars(t, interval, force=refresh)
        except market.MarketError as exc:
            cls = trullas.asset_class(t)
            return {"ticker": t, "asset_class": cls,
                    "asset_class_label": trullas.ASSET_CLASS_LABEL[cls], "error": str(exc)}
        bench = trullas.benchmarks_for(t)
        return trullas.analyze(t, bars, daily=daily, market=daily_or_none(bench["market"]),
                               sector=daily_or_none(bench["sector"]), bench=bench,
                               interval=interval if detail else "1d", atr_mult=atr_mult,
                               include_series=detail)

    groups = {r["ticker"]: r["group_name"] for r in db.get_watchlist()}
    if ticker:
        ticker = ticker.strip().upper()
        item = analyze_one(ticker, True)
        item["group"] = groups.get(ticker)
        return {"interval": interval, "item": item}

    def summary(t: str) -> dict:
        result = analyze_one(t, False)
        result["group"] = groups[t]
        return result

    with ThreadPoolExecutor(max_workers=4) as pool:
        items = list(pool.map(summary, groups))
    return {"interval": "1d", "items": items}


@router.get("/fundamentals/{ticker}")
def get_fundamentals(ticker: str, refresh: bool = False) -> dict:
    from concurrent.futures import ThreadPoolExecutor
    from .. import fundamental_research, fundamentals, guia_lectura
    ticker = ticker.strip().upper()
    # fundamentals.analyze (yfinance .info/recomendaciones/estados financieros)
    # y market.get_history (10 años de cierres diarios) no dependen entre sí -- en
    # paralelo, el tiempo de espera es el máximo de los dos, no la suma.
    with ThreadPoolExecutor(max_workers=2) as pool:
        fut_result = pool.submit(fundamentals.analyze, ticker, force=refresh)
        fut_bars = pool.submit(market.get_history, ticker, force=refresh)
        result = fut_result.result()
        if result.get("error"):
            return result
        # P/E de hoy contra su promedio: necesita el precio diario, que solo está acá.
        # Es un dato de adorno: si falla (sin precios, dato raro de Yahoo) la ficha sigue sirviendo.
        try:
            historial = fut_bars.result()
            compare = fundamental_research.pe_vs_average(
                result.get("pe_inputs"), historial, getattr(historial, "splits", None))
        except market.MarketError:
            compare = None
        except Exception:  # noqa: BLE001
            logger.exception("%s: no se pudo calcular el P/E promedio", ticker)
            compare = None
        for block in result.get("blocks", []):
            for metric in block["metrics"]:
                if metric["key"] == "trailingPE":
                    # El color de la fila dice lo mismo que el chip: verde o rojo solo si está
                    # claramente bajo o sobre su promedio comparable; si no, sin color.
                    nivel = fundamental_research.pe_nivel(compare)
                    if compare is not None:
                        compare["level"] = nivel
                    metric["compare"] = compare
                    metric["status"] = {"low": "green", "high": "red"}.get(nivel, "none")
        # Las seis preguntas de lectura usan la ficha completa, comparación del P/E incluida.
        # Si algo raro en los datos la rompe, la ficha se entrega igual, sin guía.
        try:
            result["guide"] = guia_lectura.construir(result)
        except Exception:  # noqa: BLE001
            logger.exception("%s: no se pudo armar la guía de lectura", ticker)
            result["guide"] = None
    return result
