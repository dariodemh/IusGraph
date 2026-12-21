"""Contrato común de los conectores y utilidades de red."""

from __future__ import annotations

import re
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Iterable

from ..fuentes_vivo import FuenteNoDisponible

UA = "Mozilla/5.0 (compatible; IusGraph)"
MAX_BYTES = 80_000_000


@dataclass
class ArticuloFuente:
    numero: str
    texto: str
    titulo: str = ""
    estado: str = "VIGENTE"  # VIGENTE | DEROGADO
    vigente_desde: str | None = None  # AAAA-MM-DD
    vigente_hasta: str | None = None  # último día en que rigió
    clave: str = ""  # une las versiones de una misma disposición; por defecto, su número
    notas: list[str] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class NormaFuente:
    """Una norma tal como la entrega la fuente. Varias versiones de un artículo van como varios ``ArticuloFuente``."""

    jurisdiccion: str
    titulo: str
    articulos: list[ArticuloFuente]
    norma_id: str | None = None
    tipo: str | None = None  # como lo escribe la fuente; la ficha del país lo traduce
    numero: str | None = None
    fecha_publicacion: str | None = None
    vigente_desde: str | None = None
    version_a: str | None = None  # fecha del texto consolidado
    derogada: bool = False
    emisor: str | None = None
    fuente: str = ""
    fuente_oficial: str = ""
    materias: list[str] = field(default_factory=list)
    con_historial: bool = False  # la fuente trae las versiones anteriores
    extra: dict[str, Any] = field(default_factory=dict)


class Conector:
    nombre = ""
    descripcion = ""
    opciones: dict[str, str] = {}
    oficial = False  # consulta una fuente oficial fija (sin direcciones que decida quien pregunta)

    @property
    def puede_buscar(self) -> bool:
        return type(self).buscar is not Conector.buscar

    def buscar(self, **opciones: Any) -> dict[str, Any]:
        raise ValueError(f"El conector '{self.nombre}' no tiene búsqueda.")

    def obtener(self, **opciones: Any) -> Iterable[NormaFuente]:
        raise NotImplementedError


def descargar(url: str, acepta: str = "*/*", timeout: int = 60, cabeceras: dict[str, str] | None = None) -> bytes:
    if urllib.parse.urlsplit(url).scheme not in ("http", "https"):
        raise ValueError(f"Dirección no admitida: {url!r} (solo http o https).")
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": acepta, **(cabeceras or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            datos = r.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as e:
        raise FuenteNoDisponible(f"{url} respondió {e.code}.") from e
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
        raise FuenteNoDisponible(f"No se pudo conectar con {url}: {e}") from e
    if len(datos) > MAX_BYTES:
        raise FuenteNoDisponible(f"{url} pesa más de {MAX_BYTES // 1_000_000} MB.")
    return datos


def leer_xml(datos: bytes) -> ET.Element:
    if b"<!ENTITY" in datos[:20_000]:
        raise ValueError("El XML declara entidades propias; por seguridad no se lee.")
    try:
        return ET.fromstring(datos)
    except ET.ParseError as e:
        raise ValueError(f"XML inválido: {e}") from e


def local(e: ET.Element) -> str:
    """Nombre del elemento sin su espacio de nombres."""
    return e.tag.rsplit("}", 1)[-1] if isinstance(e.tag, str) else ""


def limpiar(s: str | None) -> str:
    return re.sub(r"\s+", " ", (s or "").replace("\xa0", " ")).strip()


def iso(valor: Any, formato: str | None = None) -> str | None:
    """Fecha en AAAA-MM-DD, o None si no es una fecha real ('99999999' es "sin fecha" en varias bases)."""
    if valor in (None, ""):
        return None
    if isinstance(valor, datetime):
        return valor.date().isoformat()
    if isinstance(valor, date):
        return valor.isoformat()
    s = str(valor).strip()
    for f in [formato] if formato else ["%Y-%m-%d", "%Y%m%d"]:
        try:
            d = datetime.strptime(s if formato else (s[:10] if "-" in s else s[:8]), f).date()
            return d.isoformat() if d.year < 9000 else None
        except ValueError:
            continue
    return None
