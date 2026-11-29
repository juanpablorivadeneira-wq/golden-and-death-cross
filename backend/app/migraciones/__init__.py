"""Migraciones numeradas del esquema (ver docs/DECISIONES.md, D2).

El esquema de la base son los archivos `V00N__nombre.sql` de esta carpeta, aplicados en
orden al arrancar. Cada uno corre dentro de una transacción (o entra completo o no entra)
y queda anotado en `schema_version` con su nombre y la huella de su contenido.

Reglas:
  * Una migración ya aplicada NO se edita: un cambio nuevo es un archivo nuevo. Si el
    contenido de una aplicada cambia, la app se niega a arrancar en vez de seguir con una
    base que ya no coincide con lo que dice el código.
  * Numeración corrida desde V001, sin huecos ni repetidos.
  * El .sql no lleva BEGIN/COMMIT propios: la transacción la pone `aplicar`.
"""
import hashlib
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

CARPETA = Path(__file__).parent
_NOMBRE = re.compile(r"^V(\d{3})__([a-z0-9_]+)\.sql$")


class ErrorDeMigracion(RuntimeError):
    """La base y las migraciones del programa no cuadran: no se debe arrancar."""


@dataclass(frozen=True)
class Migracion:
    version: int
    nombre: str
    sql: str
    checksum: str


def _huella(texto: str) -> str:
    # Sin distinguir CRLF de LF: git en Windows puede cambiar los fines de línea, y el
    # mismo archivo tiene que dar la misma huella en esta PC y dentro de Docker.
    return hashlib.sha256(texto.replace("\r\n", "\n").encode("utf-8")).hexdigest()


def disponibles(carpeta: Optional[Path] = None) -> list[Migracion]:
    """Las migraciones del programa, en orden. Falla si la numeración tiene huecos."""
    carpeta = carpeta or CARPETA
    encontradas = []
    for archivo in sorted(carpeta.glob("*.sql")):
        m = _NOMBRE.match(archivo.name)
        if not m:
            raise ErrorDeMigracion(f"Nombre de migración inválido: {archivo.name} (se espera V001__nombre.sql)")
        texto = archivo.read_text(encoding="utf-8")
        encontradas.append(Migracion(int(m.group(1)), m.group(2), texto, _huella(texto)))
    versiones = [m.version for m in encontradas]
    if versiones != list(range(1, len(versiones) + 1)):
        raise ErrorDeMigracion(f"La numeración de migraciones debe ser corrida desde V001; hay {versiones}")
    return encontradas


def aplicadas(conn: sqlite3.Connection) -> dict[int, str]:
    """{versión: huella} de lo ya aplicado (vacío si la base todavía no lleva registro)."""
    existe = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_version'").fetchone()
    if not existe:
        return {}
    return {fila[0]: fila[1] for fila in conn.execute("SELECT version, checksum FROM schema_version")}


def pendientes(conn: sqlite3.Connection, carpeta: Optional[Path] = None) -> list[Migracion]:
    """Lo que falta aplicar, después de comprobar que lo ya aplicado sigue intacto."""
    todas = disponibles(carpeta)
    hechas = aplicadas(conn)
    por_version = {m.version: m for m in todas}
    for version, huella in sorted(hechas.items()):
        if version not in por_version:
            raise ErrorDeMigracion(
                f"La base está en V{version:03d} pero este programa solo conoce hasta "
                f"V{len(todas):03d}: es una versión más vieja del programa que la base.")
        if por_version[version].checksum != huella:
            raise ErrorDeMigracion(
                f"La migración V{version:03d} ya aplicada fue modificada en disco. Una migración "
                f"aplicada no se edita: deshaz el cambio y escribe una migración nueva.")
    return [m for m in todas if m.version not in hechas]


def aplicar(conn: sqlite3.Connection, carpeta: Optional[Path] = None,
            antes_de_migrar: Optional[Callable[[list[Migracion]], None]] = None) -> list[int]:
    """Aplica en orden lo pendiente y devuelve las versiones aplicadas.

    `antes_de_migrar(pendientes)` se llama una vez, antes de tocar nada, solo si hay algo
    pendiente (db.py lo usa para sacar un respaldo de una base que ya tiene datos).
    """
    por_aplicar = pendientes(conn, carpeta)
    if not por_aplicar:
        return []
    if antes_de_migrar:
        antes_de_migrar(por_aplicar)
    conn.execute("""CREATE TABLE IF NOT EXISTS schema_version (
        version    INTEGER PRIMARY KEY,
        nombre     TEXT NOT NULL,
        checksum   TEXT NOT NULL,
        aplicado_en TEXT NOT NULL)""")
    conn.commit()
    for m in por_aplicar:
        ahora = datetime.now(timezone.utc).isoformat()
        # Todo en un solo script para que el esquema y su anotación entren (o no) juntos.
        # Los valores interpolados son seguros: número, nombre validado por _NOMBRE, hex e ISO.
        script = (f"BEGIN IMMEDIATE;\n{m.sql}\n;"
                  f"INSERT INTO schema_version (version, nombre, checksum, aplicado_en) "
                  f"VALUES ({m.version}, '{m.nombre}', '{m.checksum}', '{ahora}');\nCOMMIT;")
        try:
            conn.executescript(script)
        except sqlite3.Error as exc:
            if conn.in_transaction:
                conn.rollback()
            raise ErrorDeMigracion(f"La migración V{m.version:03d}__{m.nombre} falló y no se aplicó: {exc}") from exc
    return [m.version for m in por_aplicar]
