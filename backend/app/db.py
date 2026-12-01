"""SQLite: arranque de la base (migraciones + semilla) y helpers de acceso.

El esquema NO vive aquí: son los archivos numerados de `migraciones/`.
"""
import logging
import os
import sqlite3
import threading
from datetime import datetime, timezone

from . import migraciones, respaldo
from .config import get_settings
from .synchronization import serialized

SEED_TICKERS = ["QQQ", "META", "GOOGL", "AAPL", "MSFT", "AMD"]

logger = logging.getLogger(__name__)

_lock = threading.Lock()


def _connect() -> sqlite3.Connection:
    settings = get_settings()
    os.makedirs(os.path.dirname(settings.db_path) or ".", exist_ok=True)
    conn = sqlite3.connect(settings.db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def _tiene_tabla(conn: sqlite3.Connection, nombre: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (nombre,)).fetchone() is not None


def init_db() -> None:
    settings = get_settings()
    with _lock, _connect() as conn:
        # Base heredada: creada cuando el esquema vivía en este archivo, sin registro de
        # migraciones. V001 la adopta tal cual; aquí solo se le pone lo que V001 da por hecho.
        heredada = _tiene_tabla(conn, "watchlist") and not _tiene_tabla(conn, "schema_version")
        con_datos = heredada or bool(migraciones.aplicadas(conn))

        def respaldo_previo(pendientes):
            # Una base que ya tiene datos se copia antes de cambiarle el esquema. Junto a
            # la base y no en la carpeta configurada: si no se puede copiar, no se migra.
            if con_datos:
                destino = respaldo.respaldar(f"antes-de-V{pendientes[0].version:03d}", respaldo.carpeta_local())
                logger.info("Respaldo antes de migrar: %s", destino)
            if heredada:   # después de la copia, para que esta guarde el estado original
                cols = {row["name"] for row in conn.execute("PRAGMA table_info(watchlist)")}
                if "group_name" not in cols:
                    conn.execute("ALTER TABLE watchlist ADD COLUMN group_name TEXT")
                    conn.commit()

        hechas = migraciones.aplicar(conn, antes_de_migrar=respaldo_previo)
        if hechas:
            logger.info("Migraciones aplicadas: %s", ", ".join(f"V{v:03d}" for v in hechas))

        # Semilla de watchlist solo en la primera ejecución
        count = conn.execute("SELECT COUNT(*) FROM watchlist").fetchone()[0]
        seeded = conn.execute("SELECT value FROM settings WHERE key='seeded'").fetchone()
        if count == 0 and seeded is None:
            now = datetime.now(timezone.utc).isoformat()
            conn.executemany(
                "INSERT INTO watchlist (ticker, added_at) VALUES (?, ?)",
                [(t, now) for t in SEED_TICKERS],
            )
            conn.execute("INSERT INTO settings (key, value) VALUES ('seeded', '1')")
        # Corrección de datos de bases heredadas: la referencia antigua podía incluir una
        # vela intradía. Las bases nuevas nacen sin referencia, así que no la necesitan.
        if not conn.execute("SELECT 1 FROM settings WHERE key='closed_baseline_v1'").fetchone():
            if heredada:
                conn.execute("UPDATE watchlist SET current_regime=NULL, last_cross_date=NULL")
            conn.execute("INSERT INTO settings VALUES ('closed_baseline_v1', '1')")
        # Valores por defecto del motor
        defaults = {
            "ma_type": settings.default_ma_type,
            "fast_len": str(settings.default_fast_len),
            "slow_len": str(settings.default_slow_len),
        }
        for k, v in defaults.items():
            conn.execute("INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)", (k, v))
        conn.commit()


# ── Watchlist ──────────────────────────────────────────────

def get_watchlist() -> list[dict]:
    with _lock, _connect() as conn:
        rows = conn.execute("SELECT * FROM watchlist ORDER BY added_at").fetchall()
        return [dict(r) for r in rows]


def add_ticker(ticker: str) -> bool:
    with _lock, _connect() as conn:
        try:
            conn.execute(
                "INSERT INTO watchlist (ticker, added_at) VALUES (?, ?)",
                (ticker, datetime.now(timezone.utc).isoformat()),
            )
            conn.commit()
            return True
        except sqlite3.IntegrityError:
            return False


def remove_ticker(ticker: str) -> bool:
    with _lock, _connect() as conn:
        cur = conn.execute("DELETE FROM watchlist WHERE ticker = ?", (ticker,))
        conn.commit()
        return cur.rowcount > 0


def update_regime(ticker: str, regime: str, cross_date: str | None) -> None:
    with _lock, _connect() as conn:
        conn.execute(
            "UPDATE watchlist SET current_regime = ?, last_cross_date = ? WHERE ticker = ?",
            (regime, cross_date, ticker),
        )
        conn.commit()


# ── Grupos de watchlist ───────────────────────────────────
# Los grupos son solo una forma de organizar visualmente la misma watchlist
# compartida (Cross Monitor / Radar / Análisis Fundamental) -- no cambian qué
# tickers hay ni el motor de cruces, solo cómo se muestran agrupados.

def list_groups() -> list[str]:
    with _lock, _connect() as conn:
        rows = conn.execute("SELECT name FROM watchlist_groups ORDER BY sort_order").fetchall()
        return [r["name"] for r in rows]


def create_group(name: str) -> bool:
    with _lock, _connect() as conn:
        top = conn.execute("SELECT COALESCE(MAX(sort_order), -1) FROM watchlist_groups").fetchone()[0]
        try:
            conn.execute("INSERT INTO watchlist_groups (name, sort_order) VALUES (?, ?)", (name, top + 1))
            conn.commit()
            return True
        except sqlite3.IntegrityError:
            return False


def rename_group(old_name: str, new_name: str) -> bool:
    with _lock, _connect() as conn:
        try:
            cur = conn.execute("UPDATE watchlist_groups SET name = ? WHERE name = ?", (new_name, old_name))
            if cur.rowcount == 0:
                return False
            conn.execute("UPDATE watchlist SET group_name = ? WHERE group_name = ?", (new_name, old_name))
            conn.commit()
            return True
        except sqlite3.IntegrityError:
            return False


def delete_group(name: str) -> bool:
    with _lock, _connect() as conn:
        cur = conn.execute("DELETE FROM watchlist_groups WHERE name = ?", (name,))
        if cur.rowcount == 0:
            return False
        conn.execute("UPDATE watchlist SET group_name = NULL WHERE group_name = ?", (name,))
        conn.commit()
        return True


def move_group(name: str, direction: str) -> bool:
    """direction: 'up' o 'down' -- intercambia sort_order con el vecino inmediato."""
    with _lock, _connect() as conn:
        rows = conn.execute("SELECT name, sort_order FROM watchlist_groups ORDER BY sort_order").fetchall()
        names = [r["name"] for r in rows]
        if name not in names:
            return False
        idx = names.index(name)
        swap_idx = idx - 1 if direction == "up" else idx + 1
        if swap_idx < 0 or swap_idx >= len(names):
            return False
        a, b = rows[idx], rows[swap_idx]
        conn.execute("UPDATE watchlist_groups SET sort_order = ? WHERE name = ?", (b["sort_order"], a["name"]))
        conn.execute("UPDATE watchlist_groups SET sort_order = ? WHERE name = ?", (a["sort_order"], b["name"]))
        conn.commit()
        return True


def set_ticker_group(ticker: str, group_name: str | None) -> bool:
    with _lock, _connect() as conn:
        if group_name is not None:
            exists = conn.execute("SELECT 1 FROM watchlist_groups WHERE name = ?", (group_name,)).fetchone()
            if not exists:
                return False
        cur = conn.execute("UPDATE watchlist SET group_name = ? WHERE ticker = ?", (group_name, ticker))
        conn.commit()
        return cur.rowcount > 0


# ── Settings ──────────────────────────────────────────────

def get_setting(key: str, default: str | None = None) -> str | None:
    with _lock, _connect() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default


def set_setting(key: str, value: str) -> None:
    with _lock, _connect() as conn:
        conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
        conn.commit()


def get_engine_settings() -> tuple[str, int, int]:
    """(ma_type, fast_len, slow_len) actuales."""
    s = get_settings()
    return (
        get_setting("ma_type", s.default_ma_type),
        int(get_setting("fast_len", str(s.default_fast_len))),
        int(get_setting("slow_len", str(s.default_slow_len))),
    )


# ── Suscripciones push ────────────────────────────────────

def save_subscription(endpoint: str, keys_json: str) -> None:
    with _lock, _connect() as conn:
        conn.execute(
            "INSERT INTO push_subscriptions (endpoint, keys_json, created_at) VALUES (?, ?, ?) "
            "ON CONFLICT(endpoint) DO UPDATE SET keys_json = excluded.keys_json",
            (endpoint, keys_json, datetime.now(timezone.utc).isoformat()),
        )
        conn.commit()


def get_subscriptions() -> list[dict]:
    with _lock, _connect() as conn:
        rows = conn.execute("SELECT * FROM push_subscriptions").fetchall()
        return [dict(r) for r in rows]


def delete_subscription(endpoint: str) -> None:
    with _lock, _connect() as conn:
        conn.execute("DELETE FROM push_subscriptions WHERE endpoint = ?", (endpoint,))
        conn.commit()


@serialized
def update_engine_settings(ma_type=None, fast_len=None, slow_len=None):
    """Validar y guardar los parámetros juntos, reiniciando la referencia de alertas."""
    with _lock, _connect() as conn:
        values = dict(conn.execute("SELECT key, value FROM settings").fetchall())
        ma = ma_type if ma_type is not None else values["ma_type"]
        fast = fast_len if fast_len is not None else int(values["fast_len"])
        slow = slow_len if slow_len is not None else int(values["slow_len"])
        if ma not in ("ema", "sma") or not 2 <= fast < slow <= 500:
            raise ValueError("Usa EMA o SMA y períodos 2 <= rápida < lenta <= 500")
        changed = (ma, fast, slow) != (values["ma_type"], int(values["fast_len"]), int(values["slow_len"]))
        if changed:
            conn.executemany("UPDATE settings SET value=? WHERE key=?",
                             [(ma, "ma_type"), (str(fast), "fast_len"), (str(slow), "slow_len")])
            conn.execute("UPDATE watchlist SET current_regime=NULL, last_cross_date=NULL")


def save_alert(metrics, ma_type, fast_len, slow_len):
    with _lock, _connect() as conn:
        cur = conn.execute("""INSERT OR IGNORE INTO alerts
            (ticker,regime,cross_date,ma_type,fast_len,slow_len,price,created_at)
            VALUES (?,?,?,?,?,?,?,?)""", (metrics.ticker, metrics.regime, metrics.cross_date,
            ma_type, fast_len, slow_len, metrics.price, datetime.now(timezone.utc).isoformat()))
        return cur.rowcount > 0


def import_alerts(items) -> int:
    """Copia al historial alertas que vienen de otra instalación (la PC, al mudarse al NAS).
    Conserva la fecha en que se registraron y no duplica las que ya están. Devuelve cuántas
    entraron. No dispara notificaciones: son señales viejas, ya conocidas."""
    nuevas = 0
    with _lock, _connect() as conn:
        for a in items:
            cur = conn.execute("""INSERT OR IGNORE INTO alerts
                (ticker,regime,cross_date,ma_type,fast_len,slow_len,price,created_at)
                VALUES (?,?,?,?,?,?,?,?)""", (a.ticker, a.regime, a.cross_date, a.ma_type, a.fast_len,
                a.slow_len, a.price, a.created_at or datetime.now(timezone.utc).isoformat()))
            nuevas += cur.rowcount
    return nuevas


def get_alerts():
    with _lock, _connect() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM alerts ORDER BY id DESC LIMIT 100")]


def alert_delivered(alert_id, endpoint):
    with _lock, _connect() as conn:
        return conn.execute("SELECT 1 FROM alert_deliveries WHERE alert_id=? AND endpoint=?", (alert_id, endpoint)).fetchone() is not None


def mark_delivered(alert_id, endpoint):
    with _lock, _connect() as conn:
        conn.execute("INSERT OR IGNORE INTO alert_deliveries VALUES (?,?)", (alert_id, endpoint))
