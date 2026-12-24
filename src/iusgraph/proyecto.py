"""Identidad de cada instalación: nombre, enlaces, repositorio y dataset. Se define en ``iusgraph.yaml``.

Así el mismo programa sirve para el grafo público y para el de cualquier otra persona o institución. El archivo se busca
desde la carpeta indicada hacia arriba; la base compilada guarda una copia, que es la que leen el visor y el MCP.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import Any

import yaml

ARCHIVO = "iusgraph.yaml"


class ProyectoInvalido(ValueError):
    pass


@dataclass(frozen=True)
class Proyecto:
    nombre: str = "IusGraph"
    descripcion: str = ""
    web_url: str = ""
    mcp_url: str = ""  # termina en /mcp
    repositorio: str = ""  # GitHub, "usuario/repo": a dónde van las propuestas
    dataset: str = ""  # Hugging Face, "usuario/dataset"
    pais_principal: str = ""  # desempata búsquedas; por defecto, el país con más normas
    aviso: str = ""  # texto al pie de la portada

    @property
    def mcp_base(self) -> str:
        return re.sub(r"/mcp/?$", "", self.mcp_url)

    def publico(self) -> dict[str, Any]:
        return asdict(self)


# El grafo público del proyecto: lo que abre el programa cuando no se le indica otro.
OFICIAL = Proyecto(
    descripcion="Normas de Perú, Colombia, Chile, España, la Unión Europea y la región andina, explicadas y conectadas: qué dice cada artículo hoy, de dónde sale y con qué choca.",
    web_url="https://iusgraph.dariomorales.com",
    mcp_url="https://mcp.iusgraph.dariomorales.com/mcp",
    repositorio="dariodemh/IusGraph",
    dataset="dariodemh/iusgraph",
    pais_principal="pe",
)
_CAMPOS = {f.name for f in fields(Proyecto)}
_actual: Proyecto = OFICIAL


def desde_datos(datos: Any, origen: str = ARCHIVO) -> Proyecto:
    if not isinstance(datos, dict):
        raise ProyectoInvalido(f"{origen}: debe ser un mapa YAML.")
    extra = set(datos) - _CAMPOS
    if extra:
        raise ProyectoInvalido(f"{origen}: campos desconocidos {sorted(extra)}. Válidos: {sorted(_CAMPOS)}.")
    p = Proyecto(**{k: str(v).strip() for k, v in datos.items() if v is not None})
    for campo in ("web_url", "mcp_url"):
        v = getattr(p, campo)
        if v and not re.match(r"^https?://[^\s\"'<>]+$", v):
            raise ProyectoInvalido(f"{origen}: `{campo}` debe empezar con http:// o https://.")
    for campo in ("repositorio", "dataset"):
        v = getattr(p, campo)
        if v and not re.fullmatch(r"[A-Za-z0-9_.\-]+/[A-Za-z0-9_.\-]+", v):
            raise ProyectoInvalido(f"{origen}: `{campo}` va como 'usuario/nombre'.")
    return p


def buscar_archivo(desde: Path) -> Path | None:
    desde = Path(desde).resolve()
    for carpeta in [desde, *list(desde.parents)[:3]]:
        if (carpeta / ARCHIVO).is_file():
            return carpeta / ARCHIVO
        if (carpeta / ".git").exists():
            break
    return None


def cargar(desde: Path) -> Proyecto:
    """Proyecto al que pertenece la carpeta y lo deja como actual. Sin ``iusgraph.yaml`` es uno sin enlaces."""
    global _actual
    f = buscar_archivo(desde)
    if f:
        try:
            datos = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError as e:
            raise ProyectoInvalido(f"{f}: YAML inválido ({e}).") from e
        _actual = desde_datos(datos, str(f))
    else:
        _actual = Proyecto()
    return _actual


def temas(desde: Path) -> list[dict[str, Any]]:
    """Temas del mapa completo (`temas.yaml`, junto a `iusgraph.yaml`). Sin ese archivo el mapa agrupa por materia."""
    f = buscar_archivo(desde)
    if not f or not (f.parent / "temas.yaml").is_file():
        return []
    try:
        datos = yaml.safe_load((f.parent / "temas.yaml").read_text(encoding="utf-8")) or []
        return [{"nombre": str(t["nombre"]), "en": str(t.get("en") or t["nombre"]), "normas": {str(k): str(v) for k, v in (t.get("normas") or {}).items()}} for t in datos]
    except (yaml.YAMLError, KeyError, TypeError, AttributeError) as e:
        raise ProyectoInvalido(f"temas.yaml: cada tema lleva `nombre` y `normas` ({e}).") from e


def cargar_db(conn: sqlite3.Connection) -> Proyecto:
    """Proyecto con el que se compiló la base (las anteriores a la 1.0 son del grafo público)."""
    global _actual
    try:
        fila = conn.execute("SELECT value FROM meta WHERE key = 'proyecto_json'").fetchone()
        _actual = desde_datos(json.loads(fila[0]), "base compilada") if fila else OFICIAL
    except (sqlite3.Error, ProyectoInvalido, json.JSONDecodeError):
        _actual = OFICIAL
    return _actual


def actual() -> Proyecto:
    """Proyecto en uso, con las variables de entorno por encima (útiles en Docker)."""
    cambios = {}
    for campo, var in (("repositorio", "IUSGRAPH_GITHUB_REPO"), ("dataset", "IUSGRAPH_HF_REPO")):
        if os.environ.get(var, "").strip():
            cambios[campo] = os.environ[var].strip()
    if os.environ.get("IUSGRAPH_URL_PUBLICA", "").strip():
        cambios["mcp_url"] = os.environ["IUSGRAPH_URL_PUBLICA"].strip().rstrip("/") + "/mcp"
    return Proyecto(**{**asdict(_actual), **cambios}) if cambios else _actual
