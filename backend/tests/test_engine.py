"""Tests del motor: MAs, cruces golden/death, brecha y estimación.

Se usan series sintéticas con períodos cortos (fast=5, slow=20) para que
los casos sean legibles; la lógica es idéntica con 50/200.
"""
import pytest

from app.engine import analyze, ema_series, find_crosses, sma_series, compute_mas
from conftest import make_bars, sine_series, trend_series

FAST, SLOW = 5, 20


def test_sma_basica():
    out = sma_series([1, 2, 3, 4, 5], 3)
    assert out[0] is None and out[1] is None
    assert out[2] == pytest.approx(2.0)
    assert out[3] == pytest.approx(3.0)
    assert out[4] == pytest.approx(4.0)


def test_ema_semilla_sma():
    # La EMA arranca como SMA de los primeros `len` valores (igual que el JS)
    closes = [10, 20, 30, 40, 50]
    out = ema_series(closes, 3)
    assert out[0] is None and out[1] is None
    assert out[2] == pytest.approx(20.0)  # (10+20+30)/3
    k = 2 / 4
    assert out[3] == pytest.approx(40 * k + 20 * (1 - k))


def test_cruce_golden():
    # Baja prolongada y luego subida fuerte: la rápida cruza hacia arriba
    closes = trend_series(60, 100, 60) + trend_series(60, 60, 140)
    bars = make_bars(closes)
    m = analyze("TEST", bars, "ema", FAST, SLOW)
    assert m.error is None
    assert m.regime == "golden"
    fast, slow = compute_mas(closes, "ema", FAST, SLOW)
    crosses = find_crosses(fast, slow, SLOW)
    assert any(c["type"] == "golden" for c in crosses)


def test_cruce_death():
    # Subida prolongada y luego caída fuerte: la rápida cruza hacia abajo
    closes = trend_series(60, 60, 140) + trend_series(60, 140, 50)
    bars = make_bars(closes)
    m = analyze("TEST", bars, "ema", FAST, SLOW)
    assert m.error is None
    assert m.regime == "death"
    assert m.cross_date is not None
    assert m.sessions_since_cross is not None


def test_sin_cruce():
    # Tendencia alcista sostenida: nunca hay cruce (fast siempre > slow)
    closes = trend_series(120, 50, 200)
    fast, slow = compute_mas(closes, "ema", FAST, SLOW)
    assert find_crosses(fast, slow, SLOW) == []
    m = analyze("TEST", make_bars(closes), "ema", FAST, SLOW)
    assert m.regime == "golden"
    assert m.cross_date is None
    assert m.sessions_since_cross is None


def test_cruce_hoy():
    # El cruce ocurre exactamente en la última barra
    closes = trend_series(80, 100, 60)
    fast, slow = compute_mas(closes, "ema", FAST, SLOW)
    # extender hasta que ocurra el cruce y cortar justo ahí
    ext = list(closes)
    while True:
        ext.append(ext[-1] * 1.05)
        fast, slow = compute_mas(ext, "ema", FAST, SLOW)
        crosses = find_crosses(fast, slow, SLOW)
        if crosses and crosses[-1]["idx"] == len(ext) - 1:
            break
        assert len(ext) < 300, "no se produjo el cruce esperado"
    m = analyze("TEST", make_bars(ext), "ema", FAST, SLOW)
    assert m.fresh_cross is True
    assert m.sessions_since_cross == 0


def test_brecha_pct():
    closes = trend_series(120, 50, 200)
    bars = make_bars(closes)
    m = analyze("TEST", bars, "ema", FAST, SLOW)
    fast, slow = compute_mas(closes, "ema", FAST, SLOW)
    n = len(closes) - 1
    esperado = (fast[n] - slow[n]) / slow[n] * 100
    assert m.gap_pct == pytest.approx(esperado)
    assert m.gap_pct > 0


def test_estimacion_convergencia():
    # Subida y luego caída suave: brecha positiva reduciéndose -> convergiendo
    # (la caída es corta y leve para que el cruce aún no ocurra)
    closes = trend_series(100, 50, 150) + trend_series(12, 150, 148)
    m = analyze("TEST", make_bars(closes), "ema", FAST, SLOW)
    assert m.converging is True
    assert m.est_sessions_to_cross is not None
    assert 0 < m.est_sessions_to_cross <= 250


def test_estimacion_divergencia():
    # Tendencia alcista acelerando: la brecha crece -> divergen, sin estimación
    closes = [50 * (1.01 ** i) for i in range(150)]
    m = analyze("TEST", make_bars(closes), "ema", FAST, SLOW)
    assert m.converging is False
    assert m.est_sessions_to_cross is None


def test_historial_insuficiente():
    m = analyze("TEST", make_bars([100.0] * 25), "ema", FAST, SLOW)
    assert m.error is not None


def test_sma_vs_ema_distintas():
    closes = sine_series(120, 100, 20, 40)
    ema_f, _ = compute_mas(closes, "ema", FAST, SLOW)
    sma_f, _ = compute_mas(closes, "sma", FAST, SLOW)
    assert ema_f[-1] != pytest.approx(sma_f[-1])


# ── Probabilidad de cruce en 20 sesiones ─────────────────────────────────────
from app.engine import cross_probability  # noqa: E402


def _emas_now(closes):
    fast, slow = compute_mas(closes, "ema", 50, 200)
    return fast[-1], slow[-1]


def test_precio_necesario_produce_el_cruce_en_20_sesiones():
    # Death (EMA 50 bajo EMA 200): si el cierre se sostiene en el "precio
    # necesario", las dos EMAs deben igualarse exactamente en la sesión 20.
    closes = trend_series(300, 200, 100)
    fast, slow = _emas_now(closes)
    assert fast < slow
    _, needed = cross_probability(make_bars(closes), fast, slow, "ema", 50, 200)
    for _ in range(20):
        fast += (needed - fast) * 2 / 51
        slow += (needed - slow) * 2 / 201
    assert fast == pytest.approx(slow, rel=1e-9)


def test_probabilidad_sube_cuando_el_precio_se_acerca_al_cruce():
    base = trend_series(300, 200, 100)
    fast, slow = _emas_now(base)
    lejos = cross_probability(make_bars(base[:-1] + [100.0]), fast, slow, "ema", 50, 200)[0]
    cerca = cross_probability(make_bars(base[:-1] + [200.0]), fast, slow, "ema", 50, 200)[0]
    assert 0 <= lejos < cerca <= 1
    assert lejos < 0.05 and cerca > 0.95


def test_probabilidad_con_margen_cero_es_la_del_coeficiente():
    closes = trend_series(300, 100, 200)          # Golden: el cruce pendiente es Death
    fast, slow = _emas_now(closes)
    _, needed = cross_probability(make_bars(closes), fast, slow, "ema", 50, 200)
    prob, _ = cross_probability(make_bars(closes[:-1] + [needed]), fast, slow, "ema", 50, 200)
    assert prob == pytest.approx(1 / (1 + 2.718281828459045 ** -0.002), abs=1e-6)


def test_sma_precio_necesario_produce_el_cruce_en_20_sesiones():
    closes = trend_series(300, 200, 100)
    fast, slow = compute_mas(closes, "sma", 50, 200)
    assert fast[-1] < slow[-1]
    prob, needed = cross_probability(make_bars(closes), fast[-1], slow[-1], "sma", 50, 200)
    after = closes + [needed] * 20
    assert sum(after[-50:]) / 50 == pytest.approx(sum(after[-200:]) / 200, rel=1e-9)
    assert 0 <= prob <= 1


def test_probabilidad_solo_con_medias_50_200():
    closes = trend_series(300, 200, 100)
    fast, slow = _emas_now(closes)
    bars = make_bars(closes)
    assert cross_probability(bars, fast, slow, "ema", 20, 100) == (None, None)
    assert cross_probability(bars, fast, slow, "wma", 50, 200) == (None, None)
    assert analyze("X", bars, "ema", 20, 100).cross_prob is None
    assert 0 <= analyze("X", bars, "ema", 50, 200).cross_prob <= 1
    assert 0 <= analyze("X", bars, "sma", 50, 200).cross_prob <= 1


def test_cambio_del_dia():
    closes = trend_series(120, 50, 200)[:-1] + [210.0]
    m = analyze("TEST", make_bars(closes), "ema", FAST, SLOW)
    assert m.change_pct == pytest.approx((210.0 / closes[-2] - 1) * 100)
