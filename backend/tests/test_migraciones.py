"""Migraciones numeradas, adopción de bases anteriores y respaldos (docs/DECISIONES.md D2–D4)."""
import importlib.util
import os
import sqlite3
from datetime import date
from pathlib import Path

import pytest

from app import migraciones, respaldo

# El esquema tal como lo creaba db.py antes de numerar las migraciones, en su versión más
# vieja (sin la columna group_name ni la tabla de grupos).
ESQUEMA_ANTIGUO = """
    CREATE TABLE watchlist (ticker TEXT PRIMARY KEY, current_regime TEXT, last_cross_date TEXT, added_at TEXT NOT NULL);
    CREATE TABLE push_subscriptions (endpoint TEXT PRIMARY KEY, keys_json TEXT NOT NULL, created_at TEXT NOT NULL);
    CREATE TABLE alerts (id INTEGER PRIMARY KEY AUTOINCREMENT, ticker TEXT NOT NULL, regime TEXT NOT NULL,
        cross_date TEXT NOT NULL, ma_type TEXT NOT NULL, fast_len INTEGER NOT NULL, slow_len INTEGER NOT NULL,
        price REAL NOT NULL, created_at TEXT NOT NULL, UNIQUE(ticker, regime, cross_date, ma_type, fast_len, slow_len));
    CREATE TABLE alert_deliveries (alert_id INTEGER NOT NULL, endpoint TEXT NOT NULL, PRIMARY KEY(alert_id, endpoint));
    CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""
TABLAS = {"watchlist", "watchlist_groups", "alerts", "alert_deliveries", "push_subscriptions", "settings", "schema_version"}


def tablas(conn):
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}


@pytest.fixture
def db_en(tmp_path, monkeypatch):
    """Apunta la app a una base en tmp_path SIN inicializarla (cada prueba decide cómo nace)."""
    from app.config import get_settings
    archivo = tmp_path / "monitor.db"
    monkeypatch.setenv("DB_PATH", str(archivo))
    monkeypatch.delenv("BACKUP_DIR", raising=False)
    get_settings.cache_clear()
    from app import db
    yield db, archivo
    get_settings.cache_clear()


def tickers_en(archivo):
    # Cerrando la conexión: en Windows un archivo abierto no se puede reemplazar.
    conn = sqlite3.connect(archivo)
    try:
        return [r[0] for r in conn.execute("SELECT ticker FROM watchlist")]
    finally:
        conn.close()


def carpeta_con(tmp_path, **archivos):
    carpeta = tmp_path / "migs"
    carpeta.mkdir()
    for nombre, sql in archivos.items():
        (carpeta / f"{nombre}.sql").write_text(sql, encoding="utf-8")
    return carpeta


# ── Migraciones ───────────────────────────────────────────

def test_base_nueva_queda_en_la_ultima_version(db_en):
    db, archivo = db_en
    db.init_db()
    conn = sqlite3.connect(archivo)
    assert tablas(conn) == TABLAS
    versiones = [r[0] for r in conn.execute("SELECT version FROM schema_version ORDER BY version")]
    assert versiones == [m.version for m in migraciones.disponibles()]
    assert len(db.get_watchlist()) == len(db.SEED_TICKERS)
    assert not (archivo.parent / "respaldos").exists()   # una base vacía no necesita respaldo previo


def test_arrancar_dos_veces_no_reaplica_ni_duplica(db_en):
    db, archivo = db_en
    db.init_db()
    db.remove_ticker("QQQ")
    db.init_db()
    conn = sqlite3.connect(archivo)
    assert conn.execute("SELECT COUNT(*) FROM schema_version").fetchone()[0] == len(migraciones.disponibles())
    assert "QQQ" not in [r["ticker"] for r in db.get_watchlist()]   # la semilla no revive lo borrado


def test_base_anterior_se_adopta_sin_perder_datos_y_con_respaldo(db_en):
    db, archivo = db_en
    conn = sqlite3.connect(archivo)
    conn.executescript(ESQUEMA_ANTIGUO)
    conn.execute("INSERT INTO watchlist VALUES ('NVDA', 'golden', '2026-01-05', '2026-01-01T00:00:00+00:00')")
    conn.execute("INSERT INTO settings VALUES ('seeded', '1'), ('ma_type', 'sma'), ('fast_len', '50'), ('slow_len', '200')")
    conn.execute("INSERT INTO alerts (ticker, regime, cross_date, ma_type, fast_len, slow_len, price, created_at) "
                 "VALUES ('NVDA', 'golden', '2026-01-05', 'sma', 50, 200, 100.0, 'x')")
    conn.commit()
    conn.close()

    db.init_db()

    filas = db.get_watchlist()
    assert [r["ticker"] for r in filas] == ["NVDA"]                 # ni se pierde ni se siembra encima
    assert filas[0]["group_name"] is None                           # columna agregada
    assert filas[0]["current_regime"] is None                       # corrección de referencia intradía
    assert db.get_engine_settings() == ("sma", 50, 200)             # los ajustes del usuario se respetan
    assert len(db.get_alerts()) == 1
    assert db.create_group("ETF") and db.set_ticker_group("NVDA", "ETF")
    assert tablas(sqlite3.connect(archivo)) == TABLAS
    # Antes de tocar una base con datos queda una copia con el estado original.
    copia = archivo.parent / "respaldos" / f"monitor-{date.today().isoformat()}-antes-de-V001.db"
    original = sqlite3.connect(copia)
    assert "schema_version" not in tablas(original)
    assert "group_name" not in [c[1] for c in original.execute("PRAGMA table_info(watchlist)")]   # copia de ANTES de tocarla
    assert original.execute("SELECT current_regime FROM watchlist").fetchone()[0] == "golden"


def test_base_ya_migrada_conserva_la_referencia_de_cruces(db_en):
    db, _ = db_en
    db.init_db()
    db.update_regime("QQQ", "golden", "2026-02-02")
    db.init_db()
    assert next(r for r in db.get_watchlist() if r["ticker"] == "QQQ")["current_regime"] == "golden"


def test_migracion_nueva_se_aplica_una_vez_y_en_orden(tmp_path):
    carpeta = carpeta_con(tmp_path, V001__base="CREATE TABLE a (x INTEGER);")
    conn = sqlite3.connect(tmp_path / "t.db")
    assert migraciones.aplicar(conn, carpeta) == [1]
    (carpeta / "V002__mas.sql").write_text("ALTER TABLE a ADD COLUMN y TEXT; -- comentario final", encoding="utf-8")
    avisos = []
    assert migraciones.aplicar(conn, carpeta, antes_de_migrar=avisos.append) == [2]
    assert [m.version for m in avisos[0]] == [2]
    assert migraciones.aplicar(conn, carpeta, antes_de_migrar=avisos.append) == [] and len(avisos) == 1
    assert [c[1] for c in conn.execute("PRAGMA table_info(a)")] == ["x", "y"]
    assert [r[0] for r in conn.execute("SELECT nombre FROM schema_version ORDER BY version")] == ["base", "mas"]


def test_migracion_que_falla_no_deja_nada_a_medias(tmp_path):
    carpeta = carpeta_con(tmp_path, V001__base="CREATE TABLE a (x INTEGER);",
                          V002__rota="CREATE TABLE b (x INTEGER); INSERT INTO no_existe VALUES (1);")
    conn = sqlite3.connect(tmp_path / "t.db")
    with pytest.raises(migraciones.ErrorDeMigracion, match="V002"):
        migraciones.aplicar(conn, carpeta)
    assert "b" not in tablas(conn)                                   # se deshizo completa
    assert [r[0] for r in conn.execute("SELECT version FROM schema_version")] == [1]   # V001 sí quedó
    (carpeta / "V002__rota.sql").write_text("CREATE TABLE b (x INTEGER);", encoding="utf-8")
    assert migraciones.aplicar(conn, carpeta) == [2]                 # corregida, entra


def test_editar_una_migracion_aplicada_impide_arrancar(tmp_path):
    carpeta = carpeta_con(tmp_path, V001__base="CREATE TABLE a (x INTEGER);")
    conn = sqlite3.connect(tmp_path / "t.db")
    migraciones.aplicar(conn, carpeta)
    (carpeta / "V001__base.sql").write_text("CREATE TABLE a (x INTEGER, y TEXT);", encoding="utf-8")
    with pytest.raises(migraciones.ErrorDeMigracion, match="no se edita"):
        migraciones.aplicar(conn, carpeta)


def test_la_huella_no_depende_de_los_fines_de_linea(tmp_path):
    carpeta = carpeta_con(tmp_path, V001__base="CREATE TABLE a (\n  x INTEGER\n);\n")
    conn = sqlite3.connect(tmp_path / "t.db")
    migraciones.aplicar(conn, carpeta)
    (carpeta / "V001__base.sql").write_bytes(b"CREATE TABLE a (\r\n  x INTEGER\r\n);\r\n")   # git en Windows
    assert migraciones.aplicar(conn, carpeta) == []


def test_numeracion_con_huecos_o_nombres_raros_se_rechaza(tmp_path):
    carpeta = carpeta_con(tmp_path, V001__base="CREATE TABLE a (x INTEGER);", V003__salto="CREATE TABLE c (x INTEGER);")
    with pytest.raises(migraciones.ErrorDeMigracion, match="corrida"):
        migraciones.disponibles(carpeta)
    (carpeta / "V003__salto.sql").rename(carpeta / "cambio.sql")
    with pytest.raises(migraciones.ErrorDeMigracion, match="inválido"):
        migraciones.disponibles(carpeta)


def test_base_mas_nueva_que_el_programa_se_rechaza(tmp_path):
    carpeta = carpeta_con(tmp_path, V001__base="CREATE TABLE a (x INTEGER);", V002__mas="CREATE TABLE b (x INTEGER);")
    conn = sqlite3.connect(tmp_path / "t.db")
    migraciones.aplicar(conn, carpeta)
    (carpeta / "V002__mas.sql").unlink()
    with pytest.raises(migraciones.ErrorDeMigracion, match="más vieja"):
        migraciones.aplicar(conn, carpeta)


# ── Respaldos ─────────────────────────────────────────────

def test_respaldo_del_dia_es_una_copia_que_se_puede_abrir(tmp_db, tmp_path):
    tmp_db.add_ticker("TSLA")
    destino = respaldo.respaldar()
    assert destino == tmp_path / "respaldos" / f"monitor-{date.today().isoformat()}.db"
    assert "TSLA" in tickers_en(destino)
    tmp_db.add_ticker("UBER")
    respaldo.respaldar()                                            # el del día se refresca, no se acumula
    assert "UBER" in tickers_en(destino)
    assert [p.name for p in destino.parent.iterdir()] == [destino.name]


def test_respaldo_conserva_solo_los_ultimos_dias(tmp_db, tmp_path, monkeypatch):
    from app.config import get_settings
    monkeypatch.setenv("BACKUP_KEEP", "3")
    monkeypatch.setenv("BACKUP_DIR", str(tmp_path / "otra"))
    get_settings.cache_clear()
    carpeta = tmp_path / "otra"
    carpeta.mkdir()
    for dia in ("2020-01-01", "2020-01-02", "2020-01-03", "2020-01-04"):
        (carpeta / f"monitor-{dia}.db").write_bytes(b"viejo")
    (carpeta / "monitor-2020-01-01-antes-de-V002.db").write_bytes(b"previo")
    (carpeta / "notas.txt").write_text("no es un respaldo")
    respaldo.respaldar()
    nombres = sorted(p.name for p in carpeta.iterdir())
    assert nombres == ["monitor-2020-01-01-antes-de-V002.db", "monitor-2020-01-03.db", "monitor-2020-01-04.db",
                       f"monitor-{date.today().isoformat()}.db", "notas.txt"]


def test_respaldo_que_falla_no_tumba_la_app(tmp_db, tmp_path, monkeypatch):
    from app.config import get_settings
    estorbo = tmp_path / "estorbo"
    estorbo.write_text("soy un archivo, no una carpeta")
    monkeypatch.setenv("BACKUP_DIR", str(estorbo / "dentro"))
    get_settings.cache_clear()
    respaldo.respaldar_sin_fallar()                                  # no lanza
    assert (tmp_path / "respaldos" / f"monitor-{date.today().isoformat()}.db").exists()   # cae junto a la base


def test_sin_base_no_hay_respaldo(db_en):
    assert respaldo.respaldar() is None


# ── Lanzador local: la base sale de la carpeta sincronizada ─

def test_lanzador_trae_la_base_anterior_una_sola_vez(tmp_path, monkeypatch):
    ruta = Path(__file__).resolve().parents[2] / "scripts" / "run_local.py"
    spec = importlib.util.spec_from_file_location("run_local_prueba", ruta)
    run_local = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(run_local)

    proyecto, datos = tmp_path / "proyecto", tmp_path / "appdata" / "CrossMonitor"
    (proyecto / "data").mkdir(parents=True)
    vieja = sqlite3.connect(proyecto / "data" / "monitor.db")
    vieja.executescript("PRAGMA journal_mode=WAL; CREATE TABLE watchlist (ticker TEXT); INSERT INTO watchlist VALUES ('NVDA');")
    vieja.close()
    monkeypatch.setattr(run_local, "ROOT", str(proyecto))
    monkeypatch.setattr(run_local, "carpeta_datos_local", lambda: datos)
    # prepare_data escribe en os.environ: se fija un valor antes de borrarlo para que
    # monkeypatch tenga qué restaurar y la variable no se quede puesta para otras pruebas.
    for variable in ("DB_PATH", "BACKUP_DIR"):
        monkeypatch.setenv(variable, "")
        monkeypatch.delenv(variable)

    run_local.prepare_data()
    assert os.environ["DB_PATH"] == str(datos / "monitor.db")
    assert os.environ["BACKUP_DIR"] == str(proyecto / "data" / "respaldos")
    assert sqlite3.connect(datos / "monitor.db").execute("SELECT ticker FROM watchlist").fetchall() == [("NVDA",)]
    assert (proyecto / "data" / "monitor.db").exists()               # la anterior se copia, no se borra

    # Segunda vez: la base nueva manda aunque la vieja siga ahí con otro contenido.
    nueva = sqlite3.connect(datos / "monitor.db")
    nueva.execute("INSERT INTO watchlist VALUES ('TSLA')")
    nueva.commit()
    nueva.close()
    monkeypatch.delenv("DB_PATH")
    run_local.prepare_data()
    assert sqlite3.connect(datos / "monitor.db").execute("SELECT COUNT(*) FROM watchlist").fetchone()[0] == 2


def test_respaldo_tras_escaneo_no_se_repite_en_cada_carga(tmp_db, tmp_path, monkeypatch):
    hechos = []
    monkeypatch.setattr(respaldo, "respaldar", lambda *a, **k: hechos.append(1))
    monkeypatch.setattr(respaldo, "_ultimo_intento", 0.0)
    reloj = [10_000.0]
    monkeypatch.setattr(respaldo.time, "monotonic", lambda: reloj[0])
    respaldo.respaldar_sin_fallar(espera_minima=3600)
    respaldo.respaldar_sin_fallar(espera_minima=3600)      # otra carga de la página, segundos después
    assert len(hechos) == 1
    reloj[0] += 3601
    respaldo.respaldar_sin_fallar(espera_minima=3600)
    assert len(hechos) == 2
    respaldo.respaldar_sin_fallar()                         # el del arranque no espera
    assert len(hechos) == 3


def test_backup_keep_cero_no_acumula_sin_limite(tmp_db, tmp_path, monkeypatch):
    from app.config import get_settings
    monkeypatch.setenv("BACKUP_KEEP", "0")
    get_settings.cache_clear()
    carpeta = tmp_path / "respaldos"
    carpeta.mkdir()
    for dia in ("2020-01-01", "2020-01-02"):
        (carpeta / f"monitor-{dia}.db").write_bytes(b"viejo")
    respaldo.respaldar()
    assert [p.name for p in carpeta.iterdir()] == [f"monitor-{date.today().isoformat()}.db"]


def test_db_path_vacio_no_se_toma_por_una_base(monkeypatch, tmp_path):
    from app.config import get_settings
    monkeypatch.setenv("DB_PATH", "")
    monkeypatch.chdir(tmp_path)
    get_settings.cache_clear()
    try:
        assert respaldo.respaldar() is None
        assert not (tmp_path / "respaldos").exists()
    finally:
        get_settings.cache_clear()
