"""Respaldos de la base (ver docs/DECISIONES.md, D4).

Una copia por día (`monitor-AAAA-MM-DD.db`, se refresca si ya existe la de hoy) y una
copia aparte antes de cada migración. Se copian con el mecanismo de respaldo de SQLite,
que da un archivo consistente aunque la app esté escribiendo en ese momento.
"""
import logging
import os
import re
import sqlite3
import time
from datetime import date
from pathlib import Path
from typing import Optional

from .config import get_settings

logger = logging.getLogger(__name__)

_DIARIO = re.compile(r"^monitor-\d{4}-\d{2}-\d{2}\.db$")
_ETIQUETADO = re.compile(r"^monitor-\d{4}-\d{2}-\d{2}-.+\.db$")
CONSERVAR_ETIQUETADOS = 1   # solo la copia previa a la última migración


def carpeta_local() -> Path:
    """Junto a la base: siempre disponible, aunque la carpeta configurada no lo esté."""
    return Path(get_settings().db_path).parent / "respaldos"


def carpeta() -> Path:
    configurada = get_settings().backup_dir
    return Path(configurada) if configurada else carpeta_local()


def copiar_base(origen: Path, destino: Path) -> None:
    """Copia consistente de una base SQLite, verificada antes de ocupar su nombre final."""
    destino.parent.mkdir(parents=True, exist_ok=True)
    temporal = destino.with_name(destino.name + ".tmp")
    if temporal.exists():
        temporal.unlink()
    src = sqlite3.connect(str(origen))
    dst = sqlite3.connect(str(temporal))
    try:
        src.backup(dst)
        estado = dst.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        dst.close()
        src.close()
    if estado != "ok":
        temporal.unlink(missing_ok=True)
        raise sqlite3.DatabaseError(f"La copia de {origen} no pasó la verificación: {estado}")
    os.replace(temporal, destino)


def _podar(donde: Path, conservar: int) -> None:
    for patron, cuantos in ((_DIARIO, conservar), (_ETIQUETADO, CONSERVAR_ETIQUETADOS)):
        archivos = sorted(p for p in donde.iterdir() if patron.match(p.name))
        for viejo in archivos[:-max(1, cuantos)]:   # siempre queda al menos el más reciente
            viejo.unlink(missing_ok=True)


def respaldar(etiqueta: Optional[str] = None, donde: Optional[Path] = None) -> Optional[Path]:
    """Deja una copia de la base y devuelve su ruta (None si todavía no hay base).

    Sin etiqueta es la copia del día. Con etiqueta ("antes-de-V002") es una copia aparte
    que no se pisa: si ya existe una con ese nombre, se conserva la primera.
    """
    settings = get_settings()
    origen = Path(settings.db_path)
    if not origen.is_file():   # "" es el directorio actual: existe, pero no es una base
        return None
    donde = donde or carpeta()
    hoy = date.today().isoformat()
    destino = donde / (f"monitor-{hoy}-{etiqueta}.db" if etiqueta else f"monitor-{hoy}.db")
    if etiqueta and destino.exists():
        return destino
    copiar_base(origen, destino)
    _podar(donde, settings.backup_keep)
    return destino


_ultimo_intento = 0.0


def respaldar_sin_fallar(espera_minima: float = 0) -> None:
    """La copia del día, para llamar desde el arranque y el escaneo: un respaldo que no
    se pudo hacer se anota en el log, pero nunca tumba la app.

    `espera_minima` (segundos) evita repetirlo: la pantalla principal pide un escaneo en
    cada carga, y reescribir el archivo cada vez llenaría de versiones la carpeta sincronizada."""
    global _ultimo_intento
    if espera_minima and time.monotonic() - _ultimo_intento < espera_minima:
        return
    _ultimo_intento = time.monotonic()
    try:
        destino = respaldar()
        if destino:
            logger.info("Respaldo del día: %s", destino)
    except Exception:  # noqa: BLE001
        logger.exception("No se pudo hacer el respaldo en %s; se intenta junto a la base", carpeta())
        try:
            respaldar(donde=carpeta_local())
        except Exception:  # noqa: BLE001
            logger.exception("Tampoco se pudo hacer el respaldo junto a la base")
