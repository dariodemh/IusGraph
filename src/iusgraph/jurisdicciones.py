"""Registro de jurisdicciones: cada país (o sistema supranacional) es un archivo YAML, no código.

Los países incluidos viven en ``iusgraph/paises/*.yaml``. Un proyecto agrega los suyos, o ajusta uno incluido,
dejando archivos con el mismo formato en su carpeta ``paises/`` (junto a ``vault/``). La base compilada guarda las
fichas que usó, así que el visor y el MCP las conocen aunque solo reciban ``iusgraph.db``.

El formato está documentado en ``docs/PAISES.md``.
"""

from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

import yaml

DIR_INCLUIDOS = Path(__file__).resolve().parent / "paises"
CODIGO_RE = re.compile(r"^[a-z]{2,8}(?:-[a-z0-9]{1,8})?$")
PREFIJOS_RESERVADOS = {"materia", "wiki", "antinomia", "arista", "obs", "ref", "def"}
FRANJAS = ("SUPRANACIONAL", "CONSTITUCIONAL", "LEGAL", "REGLAMENTARIO", "ADMINISTRATIVO", "INTEGRACION")
_CAMPOS = {"codigo", "nombre", "gentilicio", "idioma", "orden", "color", "constitucion", "franja", "tipos_dispositivo",
           "gramatica", "citas", "alias", "siglas", "refundidas", "miembros", "tuo_y_reglamentos", "fuentes", "notas", "jurisprudencia"}
_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")


class PaisInvalido(ValueError):
    """La ficha del país no cumple el formato."""


def sin_tildes(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


def normalizar_tipo(tipo: str) -> str:
    """'Decreto  Legislativo' -> 'DECRETO LEGISLATIVO'; 'D.Leg.' -> 'D. LEG'."""
    t = re.sub(r"\s+", " ", sin_tildes(str(tipo)).upper().strip()).rstrip(".")
    return re.sub(r"^D\.\s*", "D. ", t)


@dataclass(frozen=True)
class ReglaCita:
    """Cómo se cita una norma en este país y qué ID le corresponde."""

    patron: re.Pattern[str]
    tipos: dict[str, list[str]]
    tipo_por_defecto: str | None = None
    quitar_miles: bool = False  # "Ley 18.045" -> 18045
    sin_ceros: bool = False  # "Decreto 0019 de 2012" -> 19-2012
    completar_anio: bool = False  # si solo hay una norma "<num>-<año>" en el corpus, es esa


@dataclass(frozen=True)
class Jurisdiccion:
    codigo: str
    nombre: str
    gentilicio: str = ""
    idioma: str = "es"
    orden: int = 100
    color: str = "#5A5A55"
    color_oscuro: str = "#B9B9B2"
    constitucion: str | None = None
    franja: str | None = None
    piramide: dict[str, int] = field(default_factory=dict)
    nombres_tipo: dict[str, str] = field(default_factory=dict)
    segmentos: dict[str, str] = field(default_factory=dict)  # segmento del ID ("ley") -> tipo_dispositivo
    sinonimos: dict[str, str] = field(default_factory=dict)  # tipo escrito por una fuente -> tipo_dispositivo
    franjas_tipo: dict[str, str] = field(default_factory=dict)
    gramatica: dict[str, Any] = field(default_factory=dict)
    citas: tuple[ReglaCita, ...] = ()
    alias: dict[str, str] = field(default_factory=dict)
    siglas: dict[str, str] = field(default_factory=dict)  # cómo la llama la gente («lpag»); solo sirve para buscar, no para leer citas
    refundidas: dict[str, str] = field(default_factory=dict)  # ley -> norma que fija su texto refundido y se cita con el número de la ley
    tuo_y_reglamentos: bool = False
    fuentes: tuple[dict[str, Any], ...] = ()
    ficha: dict[str, Any] = field(default_factory=dict)

    def tipo_desde(self, texto: str | None, norma_id: str | None = None) -> str | None:
        """tipo_dispositivo para lo que escribe una fuente ('Ley Orgánica') o, si no alcanza, para el segmento del ID."""
        if texto:
            t = normalizar_tipo(texto)
            if t in self.sinonimos:
                return self.sinonimos[t]
            directo = re.sub(r"[^A-Z0-9]+", "_", t).strip("_")
            if directo in self.piramide:
                return directo
        if norma_id and norma_id.count("/") >= 2:
            return self.segmentos.get(norma_id.split("/")[1])
        return None

    def segmento_de(self, tipo_dispositivo: str) -> str:
        for seg, tipo in self.segmentos.items():
            if tipo == tipo_dispositivo:
                return seg
        return tipo_dispositivo.lower().replace("_", "-")

    def publica(self) -> dict[str, Any]:
        """Lo que necesita el visor."""
        return {"codigo": self.codigo, "nombre": self.nombre, "color": self.color, "color_oscuro": self.color_oscuro,
                "orden": self.orden, "franja": self.franja, "tipos": self.nombres_tipo}


def _patron(texto: str, donde: str) -> re.Pattern[str]:
    try:
        return re.compile(texto, re.IGNORECASE)
    except re.error as e:
        raise PaisInvalido(f"{donde}: expresión regular inválida ({e}).") from e


def _lista(v: Any) -> list[str]:
    return [str(x) for x in v] if isinstance(v, (list, tuple)) else ([str(v)] if v not in (None, "") else [])


def desde_ficha(ficha: dict[str, Any], origen: str = "ficha") -> Jurisdiccion:
    """Valida la ficha y la convierte en `Jurisdiccion`. Los errores dicen qué campo corregir."""
    if not isinstance(ficha, dict):
        raise PaisInvalido(f"{origen}: el archivo debe ser un mapa YAML.")
    extra = set(ficha) - _CAMPOS
    if extra:
        raise PaisInvalido(f"{origen}: campos desconocidos {sorted(extra)}. Válidos: {sorted(_CAMPOS)}.")
    codigo = str(ficha.get("codigo") or "")
    if not CODIGO_RE.match(codigo) or codigo in PREFIJOS_RESERVADOS:
        raise PaisInvalido(f"{origen}: `codigo` inválido {codigo!r}. Usa minúsculas, p. ej. 'mx' o 'mx-cdmx'.")
    nombre = str(ficha.get("nombre") or "").strip()
    if not nombre:
        raise PaisInvalido(f"{origen}: falta `nombre`.")
    tipos = ficha.get("tipos_dispositivo")
    if not isinstance(tipos, dict) or not tipos:
        raise PaisInvalido(f"{origen}: falta `tipos_dispositivo` (qué normas existen y su rango).")

    piramide: dict[str, int] = {}
    nombres: dict[str, str] = {}
    segmentos: dict[str, str] = {}
    sinonimos: dict[str, str] = {}
    franjas: dict[str, str] = {}
    for clave, d in tipos.items():
        if not re.fullmatch(r"[A-Z][A-Z0-9_]*", str(clave)):
            raise PaisInvalido(f"{origen}: tipo {clave!r} inválido; usa MAYUSCULAS_CON_GUION_BAJO.")
        d = {"rango": d} if isinstance(d, int) else d
        if not isinstance(d, dict) or not isinstance(d.get("rango"), int) or isinstance(d.get("rango"), bool) or not 1 <= d["rango"] <= 9:
            raise PaisInvalido(f"{origen}: {clave} necesita `rango` entre 1 (constitucional) y 9.")
        piramide[clave] = d["rango"]
        nombres[clave] = str(d.get("nombre") or clave.replace("_", " ").capitalize())
        for seg in _lista(d.get("id")):
            if not re.fullmatch(r"[a-z0-9\-]+", seg):
                raise PaisInvalido(f"{origen}: {clave}: `id` {seg!r} inválido; usa minúsculas, números y guiones.")
            segmentos.setdefault(seg, clave)
        for s in [nombres[clave], *_lista(d.get("sinonimos"))]:
            sinonimos.setdefault(normalizar_tipo(s), clave)
        if d.get("franja"):
            if d["franja"] not in FRANJAS:
                raise PaisInvalido(f"{origen}: {clave}: `franja` debe ser una de {list(FRANJAS)}.")
            franjas[clave] = d["franja"]

    franja = ficha.get("franja")
    if franja and franja not in FRANJAS:
        raise PaisInvalido(f"{origen}: `franja` debe ser una de {list(FRANJAS)}.")

    reglas = []
    for i, c in enumerate(ficha.get("citas") or [], 1):
        donde = f"{origen}: citas[{i}]"
        if not isinstance(c, dict) or not c.get("patron"):
            raise PaisInvalido(f"{donde}: falta `patron`.")
        p = _patron(str(c["patron"]), donde)
        if not {"tipo", "num"} <= set(p.groupindex):
            raise PaisInvalido(f"{donde}: el patrón debe nombrar los grupos (?P<tipo>…) y (?P<num>…); (?P<anio>…) es opcional.")
        mapa = {normalizar_tipo(k): _lista(v) for k, v in (c.get("tipos") or {}).items()}
        reglas.append(ReglaCita(p, mapa, c.get("tipo_por_defecto"), bool(c.get("quitar_miles")), bool(c.get("sin_ceros")), bool(c.get("completar_anio"))))

    color = ficha.get("color") or {}
    color = {"claro": color} if isinstance(color, str) else color
    claro, oscuro = str(color.get("claro") or "#5A5A55"), str(color.get("oscuro") or color.get("claro") or "#B9B9B2")
    if not _COLOR_RE.match(claro) or not _COLOR_RE.match(oscuro):
        raise PaisInvalido(f"{origen}: los colores van como '#RRGGBB'.")
    gram = ficha.get("gramatica") or {}
    for k in ("numero_articulo", "subdivisiones", "palabra_articulo"):
        if gram.get(k):
            _patron(str(gram[k]), f"{origen}: gramatica.{k}")
    alias = {re.sub(r"\s+", " ", sin_tildes(str(k)).lower()).strip(): str(v) for k, v in (ficha.get("alias") or {}).items()}
    siglas = {re.sub(r"\s+", " ", sin_tildes(str(k)).lower()).strip(): str(v) for k, v in (ficha.get("siglas") or {}).items()}
    for a, nid in {**alias, **siglas}.items():
        if not nid.startswith(f"{codigo}/"):
            raise PaisInvalido(f"{origen}: alias {a!r} debe apuntar a una norma de '{codigo}/…', no a {nid!r}.")
    refundidas = {str(k): str(v) for k, v in (ficha.get("refundidas") or {}).items()}
    for par in refundidas.items():
        if not all(x.startswith(f"{codigo}/") for x in par):
            raise PaisInvalido(f"{origen}: refundidas: {par[0]!r} y {par[1]!r} deben ser normas de '{codigo}/…'.")
    return Jurisdiccion(
        codigo=codigo, nombre=nombre, gentilicio=str(ficha.get("gentilicio") or ""), idioma=str(ficha.get("idioma") or "es"),
        orden=int(ficha.get("orden") or 100), color=claro, color_oscuro=oscuro, constitucion=ficha.get("constitucion"),
        franja=franja, piramide=piramide, nombres_tipo=nombres, segmentos=segmentos, sinonimos=sinonimos, franjas_tipo=franjas,
        gramatica=dict(gram), citas=tuple(reglas), alias=alias, siglas=siglas, refundidas=refundidas, tuo_y_reglamentos=bool(ficha.get("tuo_y_reglamentos")),
        fuentes=tuple(dict(f) for f in ficha.get("fuentes") or []), ficha=dict(ficha),
    )


# --------------------------------------------------------------------------------------------------- registro
_REGISTRO: dict[str, Jurisdiccion] = {}
CODIGOS: set[str] = set()  # el mismo objeto siempre: quien lo importe ve los países que se agreguen después
PIRAMIDES: dict[str, dict[str, int]] = {}
_version = 0


def registrar(j: Jurisdiccion) -> Jurisdiccion:
    global _version
    _REGISTRO[j.codigo] = j
    CODIGOS.add(j.codigo)
    PIRAMIDES[j.codigo] = j.piramide
    _version += 1
    return j


def leer_ficha(ruta: Path) -> Jurisdiccion:
    try:
        datos = yaml.safe_load(ruta.read_text(encoding="utf-8"))
    except yaml.YAMLError as e:
        raise PaisInvalido(f"{ruta.name}: YAML inválido ({e}).") from e
    return desde_ficha(datos, ruta.name)


def cargar_carpeta(carpeta: Path) -> list[str]:
    """Registra todas las fichas ``*.yaml`` de la carpeta (si existe) y devuelve sus códigos."""
    if not carpeta.is_dir():
        return []
    return [registrar(leer_ficha(f)).codigo for f in sorted([*carpeta.glob("*.yaml"), *carpeta.glob("*.yml")]) if not f.name.startswith("_")]


def cargar_proyecto(vault_dir: Path) -> list[str]:
    """Países propios del proyecto: ``<proyecto>/paises/`` o ``vault/paises/``."""
    vault_dir = Path(vault_dir).resolve()
    return cargar_carpeta(vault_dir.parent / "paises") + cargar_carpeta(vault_dir / "paises")


def cargar_db(conn: sqlite3.Connection) -> list[str]:
    """Países con los que se compiló una base (las bases anteriores a la 1.0 no los traen)."""
    try:
        fila = conn.execute("SELECT value FROM meta WHERE key = 'jurisdicciones_json'").fetchone()
    except sqlite3.Error:
        return []
    out = []
    for ficha in json.loads(fila[0]) if fila else []:
        try:
            out.append(registrar(desde_ficha(ficha, "base compilada")).codigo)
        except PaisInvalido:
            continue  # una base más nueva con campos que esta versión no conoce no debe impedir abrirla
    return out


def reiniciar() -> None:
    """Vuelve a dejar solo los países incluidos."""
    _REGISTRO.clear()
    CODIGOS.clear()
    PIRAMIDES.clear()
    cargar_carpeta(DIR_INCLUIDOS)


def obtener(codigo: str | None) -> Jurisdiccion | None:
    return _REGISTRO.get(str(codigo or ""))


def todas() -> list[Jurisdiccion]:
    return sorted(_REGISTRO.values(), key=lambda j: (j.orden, j.codigo))


def codigo_de(node_id: str | None) -> str | None:
    """'co/ley/964' -> 'co'; None si el prefijo no es un país registrado."""
    if isinstance(node_id, str) and "/" in node_id:
        pref = node_id.split("/", 1)[0]
        if pref in _REGISTRO:
            return pref
    return None


def resolver_codigo(texto: str) -> str | None:
    """Acepta el código o el nombre: 'co', 'Colombia', 'España'."""
    t = sin_tildes(str(texto or "")).strip().lower()
    if t in _REGISTRO:
        return t
    for j in _REGISTRO.values():
        if t == sin_tildes(j.nombre).lower():
            return j.codigo
    return None


def nombres(codigos: Iterable[str]) -> list[str]:
    return [(_REGISTRO[c].nombre if c in _REGISTRO else c.upper()) for c in codigos]


class PatronConPais:
    """Expresión regular con ``{jur}``: se recompila sola cuando se registra un país."""

    def __init__(self, plantilla: str, flags: int = 0):
        self._plantilla, self._flags, self._v = plantilla, flags, -1
        self._re: re.Pattern[str] | None = None

    def _actual(self) -> re.Pattern[str]:
        if self._re is None or self._v != _version:
            alternativas = "|".join(sorted(map(re.escape, CODIGOS), key=lambda c: (-len(c), c)))
            self._re = re.compile(self._plantilla.replace("{jur}", f"(?:{alternativas})"), self._flags)
            self._v = _version
        return self._re

    @property
    def pattern(self) -> str:
        return self._actual().pattern

    def __getattr__(self, nombre: str) -> Any:
        return getattr(self._actual(), nombre)


reiniciar()
