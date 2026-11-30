"""Motor de cálculo: medias móviles, detección de cruces y métricas.

Portado exactamente del prototipo cross_monitor_v3.html (JavaScript).
La EMA usa semilla SMA de los primeros `length` valores, igual que el JS.
"""
import math
from datetime import datetime, timezone
from typing import Optional

from .models import Bar, CrossMarker, TickerMetrics


def clamp(value, lo, hi):
    return max(lo, min(hi, value))


def ratio_to_score10(ratio: float) -> int:
    """Convierte un ratio -1..1 (ej. señales netas / total evaluadas) a una
    escala 1-10 -- compartido por fundamentals.py y technical.py para que
    "Salud Fundamental" y "Análisis Técnico" usen la misma conversión."""
    return int(clamp(round((ratio + 1) / 2 * 10), 1, 10))


def sma_series(closes: list[float], length: int) -> list[Optional[float]]:
    """SMA rolling; None hasta tener `length` valores."""
    out: list[Optional[float]] = [None] * len(closes)
    total = 0.0
    for i, c in enumerate(closes):
        total += c
        if i >= length:
            total -= closes[i - length]
        if i >= length - 1:
            out[i] = total / length
    return out


def ema_series(closes: list[float], length: int) -> list[Optional[float]]:
    """EMA con semilla SMA de los primeros `length` valores (idéntica al JS)."""
    out: list[Optional[float]] = [None] * len(closes)
    k = 2 / (length + 1)
    ema: Optional[float] = None
    seed = 0.0
    for i, c in enumerate(closes):
        if i < length - 1:
            seed += c
            continue
        if i == length - 1:
            ema = (seed + c) / length
            out[i] = ema
            continue
        ema = c * k + ema * (1 - k)
        out[i] = ema
    return out


def compute_mas(closes: list[float], ma_type: str, fast_len: int, slow_len: int):
    fn = ema_series if ma_type == "ema" else sma_series
    return fn(closes, fast_len), fn(closes, slow_len)


def trend_direction(current: Optional[float], previous: Optional[float]) -> Optional[str]:
    """'up'/'down'/'flat' comparando el mismo valor en dos momentos distintos."""
    if current is None or previous is None:
        return None
    if current > previous:
        return "up"
    if current < previous:
        return "down"
    return "flat"


def find_crosses(fast: list[Optional[float]], slow: list[Optional[float]],
                 slow_len: int) -> list[dict]:
    """Cambio de signo de fast-slow entre barras consecutivas, ignorando MAs nulas."""
    crosses = []
    for i in range(slow_len, len(fast)):
        if fast[i] is None or slow[i] is None or fast[i - 1] is None or slow[i - 1] is None:
            continue
        now_above = fast[i] > slow[i]
        prev_above = fast[i - 1] > slow[i - 1]
        if now_above != prev_above:
            crosses.append({"idx": i, "type": "golden" if now_above else "death"})
    return crosses


# ── Probabilidad de que el cruce pendiente ocurra en 20 sesiones ────────────
# Medida con historial (63 activos, 1962-2026, más de 550.000 días por tipo de media)
# y calibrada fuera de muestra: con los coeficientes de la primera mitad, la segunda
# dio (% predicho -> % real) EMA 9->8, 22->20, 39->39, 60->61, 78->80, 92->95 y
# SMA 9->8, 22->23, 40->43, 60->62, 78->78, 96->96. Ordena mejor que la extrapolación
# lineal de `est_sessions_to_cross` (AUC 0,94 en EMA y 0,98 en SMA, contra 0,87).
# Solo vale para medias 50/200 diarias, que es donde se midió.
# Importante: predice el CRUCE, no el retorno posterior (que no resultó distinto
# de un día cualquiera).
CROSS_PROB_HORIZON = 20
CROSS_PROB_ATR = 14
_CROSS_PROB_COEF = {  # (a, b) de p = 1 / (1 + e^-(a + b·margen)), según media y cruce pendiente
    ("ema", "golden"): (0.469, 0.919), ("ema", "death"): (0.002, 0.870),
    ("sma", "golden"): (0.379, 0.945), ("sma", "death"): (-0.106, 0.920),
}


def cross_probability(bars: list[Bar], fast_now: float, slow_now: float, ma_type: str,
                      fast_len: int, slow_len: int) -> tuple[Optional[float], Optional[float]]:
    """(probabilidad 0-1, precio necesario) o (None, None) si no aplica.

    El "precio necesario" es el cierre que, sostenido, llevaría las dos medias a
    cruzarse en exactamente 20 sesiones (álgebra exacta de cada tipo de media). La
    probabilidad sale del margen del cierre de hoy sobre ese precio, en ATRs."""
    k = CROSS_PROB_HORIZON
    if (ma_type, "golden") not in _CROSS_PROB_COEF or (fast_len, slow_len) != (50, 200) or len(bars) < slow_len:
        return None, None
    ranges = []
    for prev, bar in zip(bars[-CROSS_PROB_ATR - 1:-1], bars[-CROSS_PROB_ATR:]):
        ranges.append(max(bar.h - bar.l, abs(bar.h - prev.c), abs(bar.l - prev.c)))
    atr = sum(ranges) / len(ranges)
    if atr <= 0:
        return None, None
    gap = fast_now - slow_now
    if ma_type == "ema":
        decay_fast = (1 - 2 / (fast_len + 1)) ** k
        decay_slow = (1 - 2 / (slow_len + 1)) ** k
        needed = slow_now - gap * decay_fast / (decay_slow - decay_fast)
    else:
        # En 20 sesiones cada SMA conserva sus cierres más recientes (30 y 180) y suma 20 nuevos.
        kept_fast = sum(b.c for b in bars[-(fast_len - k):])
        kept_slow = sum(b.c for b in bars[-(slow_len - k):])
        needed = (kept_slow / slow_len - kept_fast / fast_len) / (k * (1 / fast_len - 1 / slow_len))
    pending = "golden" if gap < 0 else "death"
    side = 1 if pending == "golden" else -1
    margin = side * (bars[-1].c - needed) / atr
    a, b = _CROSS_PROB_COEF[(ma_type, pending)]
    prob = 1 / (1 + math.exp(-max(-40.0, min(40.0, a + b * margin))))
    return prob, needed


def analyze(ticker: str, bars: list[Bar], ma_type: str,
            fast_len: int, slow_len: int) -> TickerMetrics:
    """Métricas completas de un ticker: régimen, cruce, brecha, convergencia."""
    closes = [b.c for b in bars]
    if len(closes) < slow_len + 10:
        return TickerMetrics(ticker=ticker, error="Historial insuficiente")

    fast, slow = compute_mas(closes, ma_type, fast_len, slow_len)
    n = len(bars) - 1
    if fast[n] is None or slow[n] is None:
        return TickerMetrics(ticker=ticker, error="Medias no disponibles")

    regime = "golden" if fast[n] > slow[n] else "death"
    crosses = find_crosses(fast, slow, slow_len)
    last = crosses[-1] if crosses else None

    gap = fast[n] - slow[n]
    gap_pct = gap / slow[n] * 100

    # Convergencia: pendiente de la brecha en las últimas 5 barras
    converging = None
    est_days = None
    if fast[n - 5] is not None and slow[n - 5] is not None:
        gap_prev = fast[n - 5] - slow[n - 5]
        daily_conv = (gap_prev - gap) / 5
        converging = (gap > 0 and daily_conv > 0) or (gap < 0 and daily_conv < 0)
        if converging and abs(daily_conv) > 1e-9:
            est_days = abs(gap) / abs(daily_conv)
            if est_days > 250:
                est_days = None

    cross_prob, cross_price = cross_probability(bars, fast[n], slow[n], ma_type, fast_len, slow_len)

    cross_date = None
    if last:
        cross_date = datetime.fromtimestamp(bars[last["idx"]].t, tz=timezone.utc).strftime("%Y-%m-%d")

    return TickerMetrics(
        ticker=ticker,
        bar_date=datetime.fromtimestamp(bars[n].t, tz=timezone.utc).strftime("%Y-%m-%d"),
        price=closes[n],
        change_pct=(closes[n] / closes[n - 1] - 1) * 100 if n > 0 and closes[n - 1] else None,
        ma_fast=fast[n],
        ma_slow=slow[n],
        regime=regime,
        cross_date=cross_date,
        history_start=datetime.fromtimestamp(bars[0].t, tz=timezone.utc).strftime("%Y-%m-%d"),
        sessions_since_cross=(n - last["idx"]) if last else None,
        fresh_cross=bool(last and last["idx"] == n),
        gap_pct=gap_pct,
        converging=converging,
        est_sessions_to_cross=est_days,
        cross_prob=cross_prob,
        cross_price=cross_price,
    )


def cross_markers(bars: list[Bar], ma_type: str, fast_len: int, slow_len: int):
    """Series de MAs y marcadores de cruce para el gráfico."""
    closes = [b.c for b in bars]
    fast, slow = compute_mas(closes, ma_type, fast_len, slow_len)
    markers = [CrossMarker(t=bars[c["idx"]].t, type=c["type"])
               for c in find_crosses(fast, slow, slow_len)]
    return fast, slow, markers
