"""Modelos de dominio (pydantic) compartidos entre routers y motor."""
from typing import Literal, Optional

from pydantic import BaseModel, Field


class AlertaImportada(BaseModel):
    """Una alerta del historial de otra instalación, tal como la entrega GET /api/alerts."""
    ticker: str = Field(pattern=r"^[A-Z0-9.\-]{1,10}$")
    regime: Literal["golden", "death"]
    cross_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    ma_type: Literal["ema", "sma"]
    fast_len: int = Field(gt=0, le=1000)
    slow_len: int = Field(gt=0, le=1000)
    price: float = Field(gt=0)
    created_at: Optional[str] = Field(default=None, max_length=40)


class ImportarAlertas(BaseModel):
    items: list[AlertaImportada] = Field(max_length=500)


class Bar(BaseModel):
    """Barra OHLC diaria; t en segundos Unix (UTC, medianoche).

    `v` (volumen) es opcional: índices, forex y algunos proveedores no lo
    informan, y ningún cálculo previo lo necesitaba.
    """
    t: int
    o: float
    h: float
    l: float
    c: float
    v: Optional[float] = None


class TickerMetrics(BaseModel):
    """Resultado del análisis de un ticker (equivale al analyze() del prototipo)."""
    ticker: str
    bar_date: Optional[str] = None
    price: Optional[float] = None
    change_pct: Optional[float] = None      # variación del último cierre contra el anterior, en %
    ma_fast: Optional[float] = None
    ma_slow: Optional[float] = None
    regime: Optional[str] = None            # "golden" | "death"
    cross_date: Optional[str] = None        # ISO yyyy-mm-dd del último cruce
    history_start: Optional[str] = None     # ISO yyyy-mm-dd de la barra más antigua disponible
    sessions_since_cross: Optional[int] = None
    fresh_cross: bool = False               # el cruce ocurrió en la última barra
    gap_pct: Optional[float] = None         # (fast-slow)/slow*100
    converging: Optional[bool] = None
    est_sessions_to_cross: Optional[float] = None  # null si divergen o >250
    cross_prob: Optional[float] = None      # 0-1: prob. histórica de cruce en 20 sesiones (solo medias 50/200)
    cross_price: Optional[float] = None     # cierre que, sostenido, produce el cruce en 20 sesiones
    error: Optional[str] = None
    group: Optional[str] = None             # nombre del grupo (None = sin agrupar)


class WatchlistResponse(BaseModel):
    ma_type: str
    fast_len: int
    slow_len: int
    tickers: list[TickerMetrics]


class GroupsResponse(BaseModel):
    groups: list[str]


class CreateGroupPayload(BaseModel):
    name: str


class SetTickerGroupPayload(BaseModel):
    group: Optional[str] = None


class MoveGroupPayload(BaseModel):
    direction: str  # "up" | "down"


class CrossMarker(BaseModel):
    t: int
    type: str  # "golden" | "death"


class OhlcResponse(BaseModel):
    ticker: str
    bars: list[Bar]
    ma_fast: list[Optional[float]]
    ma_slow: list[Optional[float]]
    crosses: list[CrossMarker]


class SettingsPayload(BaseModel):
    ma_type: Optional[str] = None   # "ema" | "sma"
    fast_len: Optional[int] = None
    slow_len: Optional[int] = None


class PushSubscription(BaseModel):
    endpoint: str
    keys: dict


class HealthResponse(BaseModel):
    scan_daily: bool = False
    status: str
    last_scan: Optional[str] = None
    data_source: str
    scan_interval_min: int
