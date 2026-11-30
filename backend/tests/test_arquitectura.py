"""Reglas de estructura que deben seguir cumpliéndose aunque el código crezca
(docs/DECISIONES.md, D5). Se comprueban leyendo los `import` de cada archivo."""
import ast
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app"

# Solo estos módulos hablan con SQLite; el resto pide los datos a db.py.
CON_SQL = {"db", "migraciones", "respaldo", "cache"}
# Cálculo puro: reciben datos y devuelven números. No leen la base ni salen a Internet,
# así se pueden probar con datos fijos y un fallo de Yahoo no los alcanza.
CALCULO_PURO = {"engine", "technical", "radar200", "fundamental_research", "guia_lectura", "models"}
PROHIBIDO_EN_CALCULO = {"db", "market", "push", "scheduler", "routers", "respaldo", "migraciones",
                        "sqlite3", "httpx", "requests", "yfinance", "fastapi", "urllib.request"}


def modulos():
    for archivo in sorted(APP.rglob("*.py")):
        partes = archivo.relative_to(APP).with_suffix("").parts
        nombre = ".".join(p for p in partes if p != "__init__") or "app"
        yield nombre, archivo


def importa(archivo: Path) -> set[str]:
    """Todo lo que el archivo importa, también dentro de funciones. Los imports relativos
    se devuelven con el nombre del módulo de la app (`from . import db` -> "db")."""
    nombres = set()
    for nodo in ast.walk(ast.parse(archivo.read_text(encoding="utf-8"))):
        if isinstance(nodo, ast.Import):
            nombres.update(alias.name for alias in nodo.names)
        elif isinstance(nodo, ast.ImportFrom):
            if nodo.module:
                nombres.add(nodo.module)
            if nodo.level and not nodo.module:
                nombres.update(alias.name for alias in nodo.names)
    return nombres


def test_solo_la_capa_de_datos_usa_sqlite():
    culpables = [nombre for nombre, archivo in modulos()
                 if "sqlite3" in importa(archivo) and nombre.split(".")[0] not in CON_SQL]
    assert culpables == [], f"Estos módulos abren SQLite por su cuenta en vez de usar db.py: {culpables}"


def test_el_calculo_no_toca_base_ni_red():
    for nombre, archivo in modulos():
        if nombre in CALCULO_PURO:
            usados = {i.split(".")[0] for i in importa(archivo)} | importa(archivo)
            assert not usados & PROHIBIDO_EN_CALCULO, f"{nombre} debe ser cálculo puro y usa {usados & PROHIBIDO_EN_CALCULO}"


def test_la_capa_de_datos_no_depende_de_lo_que_la_usa():
    for nombre in ("db", "respaldo", "migraciones", "cache"):
        archivo = APP / f"{nombre}.py" if (APP / f"{nombre}.py").exists() else APP / nombre / "__init__.py"
        usados = importa(archivo)
        assert not usados & {"market", "engine", "scheduler", "push", "routers", "main", "fastapi"}, (nombre, usados)


def test_nadie_importa_las_rutas_salvo_main():
    culpables = [nombre for nombre, archivo in modulos()
                 if nombre != "main" and not nombre.startswith("routers")
                 and any(i == "routers" or i.startswith("routers.") for i in importa(archivo))]
    assert culpables == []
