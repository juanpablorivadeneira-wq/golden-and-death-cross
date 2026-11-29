-- V001 · Esquema con el que ya funcionaba Cross Monitor antes de numerar las migraciones.
--
-- Usa IF NOT EXISTS a propósito: las bases creadas por las versiones anteriores (cuando el
-- esquema vivía dentro de db.py) ya tienen estas tablas, y esta migración las adopta sin
-- tocar sus datos. Las migraciones siguientes NO deben usar IF NOT EXISTS.

-- Lista de seguimiento, compartida por todas las pestañas.
CREATE TABLE IF NOT EXISTS watchlist (
    ticker          TEXT PRIMARY KEY,
    current_regime  TEXT,              -- 'golden' | 'death' | NULL (aún sin referencia)
    last_cross_date TEXT,              -- AAAA-MM-DD del último cruce confirmado
    added_at        TEXT NOT NULL,
    group_name      TEXT               -- nombre en watchlist_groups, o NULL = sin categoría
);

-- Grupos con los que el usuario ordena la lista (FANGS, ETF…).
CREATE TABLE IF NOT EXISTS watchlist_groups (
    name       TEXT PRIMARY KEY,
    sort_order INTEGER NOT NULL
);

-- Cruces confirmados: uno por ticker, fecha y configuración de medias.
CREATE TABLE IF NOT EXISTS alerts (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    ticker     TEXT NOT NULL,
    regime     TEXT NOT NULL,
    cross_date TEXT NOT NULL,
    ma_type    TEXT NOT NULL,
    fast_len   INTEGER NOT NULL,
    slow_len   INTEGER NOT NULL,
    price      REAL NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(ticker, regime, cross_date, ma_type, fast_len, slow_len)
);

-- Dispositivos suscritos a notificaciones y qué alerta ya recibió cada uno.
CREATE TABLE IF NOT EXISTS push_subscriptions (
    endpoint   TEXT PRIMARY KEY,
    keys_json  TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS alert_deliveries (
    alert_id INTEGER NOT NULL,
    endpoint TEXT NOT NULL,
    PRIMARY KEY(alert_id, endpoint)
);

-- Ajustes clave/valor (tipo y períodos de las medias, marcas internas).
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
