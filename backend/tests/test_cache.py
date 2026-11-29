"""Copia en disco de lo descargado (cache.py) y vigencia de los precios (market.vigente)."""
import threading
import time
from datetime import datetime
from unittest.mock import patch

import pytest

from app import cache, market
from conftest import make_bars, trend_series

NY = market.NUEVA_YORK


def ny(dia, hora, minuto=0):
    """Enero de 2024: el 5 es viernes, el 6 sábado y el 8 lunes."""
    return datetime(2024, 1, dia, hora, minuto, tzinfo=NY).timestamp()


@pytest.fixture(autouse=True)
def memoria_limpia():
    market.clear_cache()
    yield
    market.clear_cache()


# ── cache.py ────────────────────────────────────────────────────────────────
def test_lo_guardado_se_lee_con_su_fecha(tmp_db):
    cache.guardar("a:1", {"x": [1, 2.5, None]}, ahora=1000.0)
    assert cache.leer("a:1") == (1000.0, {"x": [1, 2.5, None]})
    cache.guardar("a:1", {"x": 2}, ahora=2000.0)        # guardar de nuevo reemplaza
    assert cache.leer("a:1") == (2000.0, {"x": 2})
    assert cache.leer("no-existe") is None


def test_la_copia_va_en_un_archivo_aparte_de_la_base(tmp_db, tmp_path):
    cache.guardar("a", 1)
    assert cache.ruta() == tmp_path / "cache.db" and cache.ruta().is_file()
    # La base de verdad no se entera: lo regenerable no entra en sus respaldos.
    import sqlite3
    conn = sqlite3.connect(tmp_path / "test.db")
    try:
        assert conn.execute("SELECT 1 FROM sqlite_master WHERE name='cache'").fetchone() is None
    finally:
        conn.close()


def test_vaciar_por_prefijo(tmp_db):
    for clave in ("barras:AAPL", "barras:MSFT", "info:AAPL"):
        cache.guardar(clave, 1)
    cache.vaciar("barras:")
    assert cache.leer("barras:AAPL") is None and cache.leer("barras:MSFT") is None
    assert cache.leer("info:AAPL") is not None
    cache.vaciar()
    assert cache.leer("info:AAPL") is None


def test_sin_base_configurada_no_hay_copia_y_nada_falla(monkeypatch):
    from app.config import get_settings
    monkeypatch.setenv("DB_PATH", "")
    get_settings.cache_clear()
    try:
        assert cache.ruta() is None
        cache.guardar("a", 1)
        assert cache.leer("a") is None
        cache.vaciar()
    finally:
        get_settings.cache_clear()


def test_un_archivo_danado_se_rehace_solo(tmp_db, tmp_path):
    cache.guardar("a", 1)
    (tmp_path / "cache.db").write_bytes(b"esto no es una base de datos" * 50)
    for sufijo in ("-wal", "-shm"):
        (tmp_path / f"cache.db{sufijo}").unlink(missing_ok=True)
    assert cache.leer("a") is None            # se perdió lo guardado, que se puede volver a bajar
    cache.guardar("a", 2)
    assert cache.leer("a")[1] == 2


def test_una_copia_ocupada_no_se_borra(tmp_db, tmp_path, monkeypatch):
    import sqlite3
    cache.guardar("a", 1)
    abrir = cache._abrir

    def ocupada(archivo):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(cache, "_abrir", ocupada)
    assert cache.leer("a") is None              # esta vez no se pudo leer...
    cache.guardar("b", 2)                       # ...ni escribir, sin que nada falle
    monkeypatch.setattr(cache, "_abrir", abrir)
    assert cache.leer("a")[1] == 1              # ...pero lo guardado sigue ahí


def test_cambiar_el_formato_descarta_lo_anterior(tmp_db, monkeypatch):
    cache.guardar("a", 1)
    monkeypatch.setattr(cache, "FORMATO", cache.FORMATO + 1)
    assert cache.leer("a") is None
    cache.guardar("a", 2)
    assert cache.leer("a")[1] == 2


def test_lo_que_no_se_puede_escribir_no_rompe(tmp_db):
    cache.guardar("a", {"x": float("nan")})                 # NaN de Yahoo: se guarda igual
    assert cache.leer("a")[1]["x"] != cache.leer("a")[1]["x"]
    cache.guardar("b", {"fecha": datetime(2024, 1, 1)})     # tipos raros van como texto
    assert cache.leer("b")[1]["fecha"].startswith("2024-01-01")


# ── Vigencia según el reloj del mercado ─────────────────────────────────────
def test_lo_bajado_tras_el_cierre_vale_hasta_la_proxima_apertura():
    viernes_tarde = ny(5, 17)
    assert market.vigente(viernes_tarde, "AAPL", ahora=ny(6, 12))        # sábado
    assert market.vigente(viernes_tarde, "AAPL", ahora=ny(8, 8))         # lunes antes de abrir
    assert not market.vigente(viernes_tarde, "AAPL", ahora=ny(8, 10))    # lunes con el mercado abierto


def test_lo_bajado_durante_la_sesion_caduca_al_cierre():
    assert not market.vigente(ny(5, 15), "AAPL", ahora=ny(5, 18))
    # Entre las 16:00 y las 16:30 la vela del día todavía puede moverse.
    assert not market.vigente(ny(5, 16, 10), "AAPL", ahora=ny(5, 20))
    assert market.vigente(ny(5, 16, 31), "AAPL", ahora=ny(5, 20))


def test_con_el_mercado_abierto_vale_cinco_minutos():
    assert market.vigente(ny(8, 10), "AAPL", ahora=ny(8, 10, 4))
    assert not market.vigente(ny(8, 10), "AAPL", ahora=ny(8, 10, 6))


def test_lo_que_no_cotiza_en_horario_de_nueva_york_nunca_se_congela():
    viernes_tarde, sabado = ny(5, 17), ny(6, 12)
    for ticker in ("BTC-USD", "EURUSD=X", "ES=F", "SAN.MC"):
        assert not market.vigente(viernes_tarde, ticker, ahora=sabado), ticker
    for ticker in ("BRK-B", "BRK.B", "QQQ"):
        assert market.vigente(viernes_tarde, ticker, ahora=sabado), ticker


# ── Precios: disco, 10 años y una sola descarga a la vez ────────────────────
def barras(n=250, splits=None):
    todo = market.Barras(make_bars(trend_series(n, 50, 100)))
    todo.splits = splits
    return todo


def test_tras_reiniciar_los_precios_salen_del_disco(tmp_db):
    with patch.object(market, "_fetch_yfinance", return_value=barras(splits=[(19000, 4.0)])) as descarga:
        antes = market.get_history("QQQ")
    with market._cache_lock:
        market._cache.clear()                   # como si la app se hubiera cerrado
    despues = market.get_history("QQQ")         # la descarga real está bloqueada en las pruebas
    assert descarga.call_count == 1
    assert [b.c for b in despues] == [b.c for b in antes] and len(despues) == 250
    assert despues.splits == [(19000, 4.0)]
    assert market.fetched_at("QQQ") == pytest.approx(time.time(), abs=5)


def test_lo_guardado_vencido_se_vuelve_a_bajar(tmp_db, monkeypatch):
    with patch.object(market, "_fetch_yfinance", return_value=barras()) as descarga:
        market.get_bars("QQQ")
        with market._cache_lock:
            market._cache.clear()
        monkeypatch.setattr(market, "vigente", lambda *a, **k: False)
        market.get_bars("QQQ")
        assert descarga.call_count == 2


def test_graficos_reciben_5_anos_y_el_pe_promedio_los_10():
    with patch.object(market, "_fetch_yfinance", return_value=barras(n=8 * 366)):
        cortas, largas = market.get_bars("QQQ"), market.get_history("QQQ")
    assert len(largas) == 8 * 366
    assert len(cortas) == 5 * 366 + 1 and cortas[-1].t == largas[-1].t
    assert largas.splits is None                # una fuente sin splits (Twelve Data) lo dice así


def test_varias_pantallas_pidiendo_lo_mismo_bajan_una_sola_vez():
    llamadas = []

    def lenta(ticker):
        llamadas.append(ticker)
        time.sleep(0.15)
        return barras()

    with patch.object(market, "_fetch_yfinance", side_effect=lenta):
        hilos = [threading.Thread(target=market.get_bars, args=("QQQ",)) for _ in range(6)]
        hilos.append(threading.Thread(target=market.get_bars, args=("QQQ", True)))      # incluso forzando
        for h in hilos:
            h.start()
        for h in hilos:
            h.join()
    assert llamadas == ["QQQ"]


def test_un_fallo_no_se_repite_por_cada_pantalla_que_esperaba(monkeypatch):
    monkeypatch.setattr(market.time, "sleep", lambda s: None)
    intentos, errores = [], []

    def caida(ticker):
        intentos.append(ticker)
        raise ConnectionError("Yahoo no responde")

    def pedir():
        try:
            market.get_bars("QQQ")
        except market.MarketError as exc:
            errores.append(str(exc))

    with patch.object(market, "_fetch_yfinance", side_effect=caida):
        candado = market._candados.setdefault("QQQ", threading.Lock())
        with candado:                           # todas llegan mientras otra está descargando
            hilos = [threading.Thread(target=pedir) for _ in range(4)]
            for h in hilos:
                h.start()
            threading.Event().wait(0.2)      # (time.sleep está anulado en esta prueba)
        for h in hilos:
            h.join()
    assert len(errores) == 4
    assert len(intentos) == market.MAX_RETRIES   # los reintentos de una sola, no de las cuatro


# ── La revisión ya no baja todo en cada carga ───────────────────────────────
def test_abrir_la_app_no_vuelve_a_bajar_los_precios(tmp_db):
    from app import push, scheduler
    n = len(tmp_db.get_watchlist())
    with patch.object(market, "_fetch_yfinance", return_value=barras()) as descarga, patch.object(push, "deliver_alerts"):
        scheduler.scan_watchlist()
        scheduler.scan_watchlist()
        assert descarga.call_count == n
        scheduler.scan_watchlist(forzar=True)   # el botón «Actualizar»
        assert descarga.call_count == 2 * n


def test_el_boton_actualizar_fuerza_la_descarga(tmp_db):
    from fastapi.testclient import TestClient
    from app import push, scheduler
    from app.main import app
    cabecera = {"X-Auth-Token": "test-token"}
    with patch.object(scheduler, "scan_watchlist", return_value={}) as revision, patch.object(push, "deliver_alerts"):
        cliente = TestClient(app)
        cliente.post("/api/scan", headers=cabecera)
        cliente.post("/api/scan?refresh=true", headers=cabecera)
    assert [llamada.kwargs for llamada in revision.call_args_list] == [{"forzar": False}, {"forzar": True}]
