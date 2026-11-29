"""Copia en disco de lo que se baja de Internet (precios, fundamentales, SEC).

Va en un archivo aparte de la base (`cache.db`, junto a ella) a propósito: todo lo de aquí
se puede volver a bajar. Por eso no entra en los respaldos ni lleva migraciones — si el
formato cambia o el archivo se daña, se borra y se vuelve a llenar solo.

Nunca lanza errores: si el disco falla, la app sigue como si no hubiera copia.
"""
import json
import logging
import sqlite3
import threading
import time
from pathlib import Path

from .config import get_settings

logger = logging.getLogger(__name__)

# Subir este número cuando cambie la forma de lo guardado: descarta todo lo anterior.
FORMATO = 1

_lock = threading.Lock()


def ruta() -> Path | None:
    """Dónde está la copia, o None si no hay base configurada (pruebas sin disco)."""
    base = get_settings().db_path
    return Path(base).parent / "cache.db" if base else None


def _abrir(archivo: Path) -> sqlite3.Connection:
    archivo.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(archivo, timeout=10)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        if conn.execute("PRAGMA user_version").fetchone()[0] != FORMATO:
            conn.execute("DROP TABLE IF EXISTS cache")
            conn.execute(f"PRAGMA user_version = {FORMATO}")
        conn.execute("CREATE TABLE IF NOT EXISTS cache ("
                     "clave TEXT PRIMARY KEY, guardado_en REAL NOT NULL, datos TEXT NOT NULL)")
        conn.commit()
    except BaseException:
        conn.close()
        raise
    return conn


def _con_la_copia(operacion):
    """Ejecuta `operacion(conn)`. Si el archivo está dañado lo borra y reintenta una vez."""
    archivo = ruta()
    if archivo is None:
        return None
    with _lock:
        for intento in (1, 2):
            conn = None
            try:
                conn = _abrir(archivo)
                with conn:
                    return operacion(conn)
            except sqlite3.OperationalError as exc:
                # Ocupada por otro proceso o disco lleno: el archivo está sano, no se toca.
                logger.warning("No se pudo usar la copia en disco: %s", exc)
                return None
            except sqlite3.DatabaseError as exc:
                logger.warning("Copia en disco ilegible (%s)%s", exc, "; se rehace" if intento == 1 else "")
                if conn is not None:
                    conn.close()
                    conn = None
                if intento == 1:
                    try:
                        for sufijo in ("", "-wal", "-shm"):
                            Path(str(archivo) + sufijo).unlink(missing_ok=True)
                    except OSError as borrado:
                        logger.warning("No se pudo rehacer la copia en disco: %s", borrado)
                        return None
            except OSError as exc:
                logger.warning("No se pudo usar la copia en disco: %s", exc)
                return None
            finally:
                if conn is not None:
                    conn.close()
    return None


def leer(clave: str):
    """(cuándo se guardó, datos) o None. `cuándo` es time.time() del momento de guardar."""
    def operacion(conn):
        return conn.execute("SELECT guardado_en, datos FROM cache WHERE clave = ?", (clave,)).fetchone()
    fila = _con_la_copia(operacion)
    if not fila:
        return None
    try:
        return fila[0], json.loads(fila[1])     # fuera del candado: puede ser grande
    except ValueError:      # JSON cortado: se trata como si no estuviera
        return None


def guardar(clave: str, datos, ahora: float | None = None) -> None:
    try:
        texto = json.dumps(datos, separators=(",", ":"), default=str)
    except (TypeError, ValueError) as exc:
        logger.warning("No se pudo guardar %s en la copia: %s", clave, exc)
        return
    momento = time.time() if ahora is None else ahora
    _con_la_copia(lambda conn: conn.execute(
        "INSERT INTO cache (clave, guardado_en, datos) VALUES (?, ?, ?) "
        "ON CONFLICT(clave) DO UPDATE SET guardado_en = excluded.guardado_en, datos = excluded.datos",
        (clave, momento, texto)))


def vaciar(prefijo: str = "") -> None:
    """Olvida lo guardado cuya clave empieza por `prefijo` (todo, si no se da)."""
    _con_la_copia(lambda conn: conn.execute(
        "DELETE FROM cache WHERE substr(clave, 1, ?) = ?", (len(prefijo), prefijo)))
