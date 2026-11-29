"""Configuración de la aplicación vía variables de entorno."""
import os
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# Token de conveniencia para los lanzadores locales de un solo usuario
# (scripts/run_local.py, desktop/app_entry.py) cuando no hay .env. Vive aquí
# para que ambos lo importen en vez de tener cada uno su propia copia.
DEV_AUTH_TOKEN = "dev-token"


def carpeta_datos_local() -> Path:
    """Dónde viven los datos cuando la app corre en una PC (lanzador local y .exe).

    Fuera de la carpeta del proyecto a propósito: esa carpeta la sincroniza Synology
    Drive, y una base SQLite abierta no debe sincronizarse archivo por archivo (se puede
    corromper, y dos equipos con la misma carpeta terminarían pisándose). Lo que sí va a
    la carpeta sincronizada son los respaldos, que son archivos cerrados.
    """
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / ".local" / "share")
    return Path(base) / "CrossMonitor"


class Settings(BaseSettings):
    # Token compartido: el frontend lo envía en el header X-Auth-Token
    auth_token: str = "cambiar-este-token"

    # Claves Web Push (generar con scripts/generate_vapid.py)
    vapid_public_key: str = ""
    vapid_private_key: str = ""
    vapid_claim_email: str = "admin@example.com"

    # Fuente de datos alternativa (opcional)
    twelve_data_key: str = ""

    # SEC EDGAR: estados financieros oficiales de las empresas de EE. UU. (gratis, sin clave).
    # La SEC pide que cada programa se identifique; no hace falta poner datos personales.
    sec_edgar: bool = True
    sec_user_agent: str = "CrossMonitor/1.0 (uso personal)"

    # Escaneo periódico
    scan_daily: bool = True
    scan_interval_min: int = 0
    scan_market_hours_only: bool = False

    # Ruta de la base de datos (volumen Docker en producción)
    db_path: str = "/data/monitor.db"

    # Respaldos: carpeta (vacío = "respaldos" junto a la base) y cuántos días conservar.
    # Pocos a propósito: son para volver atrás tras un daño reciente, no un archivo histórico.
    backup_dir: str = ""
    backup_keep: int = 2

    # Parámetros por defecto del motor
    default_ma_type: str = "ema"
    default_fast_len: int = 50
    default_slow_len: int = 200

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


@lru_cache
def get_settings() -> Settings:
    return Settings()
