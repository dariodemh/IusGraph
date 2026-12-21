"""Bases en forma de tabla: CSV, JSON, SQLite, cualquier base SQL y conjuntos de datos de Hugging Face.

Un archivo de mapeo dice qué columna es qué. Cada fila puede ser un artículo, o una norma entera que se parte sola.
"""

from __future__ import annotations

import csv
import io
import json
import os
import re
import sqlite3
import urllib.parse
from pathlib import Path
from typing import Any, Iterable, Iterator

import yaml

from .base import ArticuloFuente, Conector, NormaFuente, descargar, iso, limpiar

CAMPOS = {"norma_id", "tipo", "numero", "titulo", "fecha_publicacion", "emisor", "url", "materias", "articulo", "epigrafe", "texto",
          "vigente_desde", "vigente_hasta", "estado"}
_FUERA = {"derogado", "derogada", "repealed", "revoked", "revogado", "abrogado", "abrogada", "no vigente"}
_MAPEO = {"origen", "consulta", "formato", "columnas", "fijos", "pais", "formato_fecha", "segmentar", "limite", "separador", "codificacion",
          "dataset", "config", "split", "fuente"}


def leer_mapeo(ruta: str | Path) -> dict[str, Any]:
    ruta = Path(ruta)
    m = yaml.safe_load(ruta.read_text(encoding="utf-8")) or {}
    if not isinstance(m, dict):
        raise ValueError(f"{ruta}: el mapeo debe ser un mapa YAML.")
    extra = set(m) - _MAPEO
    if extra:
        raise ValueError(f"{ruta}: campos desconocidos {sorted(extra)}. Válidos: {sorted(_MAPEO)}.")
    o = str(m.get("origen") or "")
    if o and "://" not in o and "$" not in o and not Path(o).is_absolute():
        m["origen"] = str(ruta.parent / o)  # las rutas son relativas al archivo de mapeo
    return m


def _filas_sql(url: str, consulta: str) -> Iterator[dict[str, Any]]:
    try:
        import sqlalchemy
    except ImportError as e:
        raise ValueError("Para esta base instala SQLAlchemy y su controlador: pip install \"iusgraph[sql]\" psycopg") from e
    motor = sqlalchemy.create_engine(url)
    try:
        with motor.connect() as c:
            for r in c.execute(sqlalchemy.text(consulta)).mappings():
                yield dict(r)
    finally:
        motor.dispose()


def _filas(m: dict[str, Any]) -> Iterator[dict[str, Any]]:
    origen = os.path.expandvars(str(m.get("origen") or ""))
    if not origen:
        raise ValueError("El mapeo necesita `origen`.")
    if "$" in origen:
        raise ValueError("Falta definir la variable de entorno que usa `origen`.")
    consulta = m.get("consulta")
    esquema = urllib.parse.urlsplit(origen).scheme.lower()
    formato = str(m.get("formato") or "").lower() or Path(urllib.parse.urlsplit(origen).path).suffix.lstrip(".").lower()
    if len(esquema) > 1 and esquema not in ("http", "https", "file"):
        if not consulta:
            raise ValueError("Una base SQL necesita `consulta` (un SELECT).")
        yield from _filas_sql(origen, str(consulta))
        return
    if formato in ("db", "sqlite", "sqlite3"):
        if not consulta:
            raise ValueError("Una base SQLite necesita `consulta` (un SELECT).")
        conn = sqlite3.connect(f"{Path(origen).resolve().as_uri()}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        try:
            for r in conn.execute(str(consulta)):
                yield dict(r)
        finally:
            conn.close()
        return
    datos = descargar(origen) if esquema in ("http", "https") else Path(origen).read_bytes()
    if formato == "parquet":
        try:
            import pyarrow.parquet as pq
        except ImportError as e:
            raise ValueError("Para leer Parquet instala pyarrow: pip install \"iusgraph[hf]\"") from e
        yield from pq.read_table(io.BytesIO(datos)).to_pylist()
        return
    texto = datos.decode(str(m.get("codificacion") or "utf-8-sig"))
    if formato in ("jsonl", "ndjson"):
        yield from (json.loads(x) for x in texto.splitlines() if x.strip())
    elif formato == "json":
        j = json.loads(texto)
        if isinstance(j, dict):  # {"data": [...]} y similares
            j = next((v for v in j.values() if isinstance(v, list)), [j])
        yield from j
    elif formato in ("csv", "tsv", "txt"):
        csv.field_size_limit(50_000_000)
        yield from csv.DictReader(io.StringIO(texto), delimiter=str(m.get("separador") or ("\t" if formato == "tsv" else ",")))
    else:
        raise ValueError(f"No sé leer '{origen}'. Indica `formato`: csv, tsv, json, jsonl, parquet o sqlite.")


def segmentar(texto: str, pais: str) -> list[tuple[str, str, str]]:
    """Parte el texto de una norma en (número, epígrafe, texto) por los rótulos al inicio de línea."""
    from ..intra.gramatica import gramatica_para

    g = gramatica_para(pais)
    # Mayúscula inicial: "artículo 5" al comienzo de una línea partida es una remisión, no un rótulo
    rotulo = re.compile(rf"^[ \t#*]*(?i:{g.palabra_articulo})\s*(?P<num>(?i:{g.num}|[úu]nico))\s*[°ºª]?\s*(?:[.:)\-–—*]+|$)[ \t]*(?P<resto>.*)$", re.MULTILINE)
    cortes = [m for m in rotulo.finditer(texto) if m.group(0).lstrip(" \t#*")[:1].isupper() or not m.group(0).lstrip(" \t#*")[:1].isalpha()]
    out = []
    for i, m in enumerate(cortes):
        cuerpo = texto[m.end():cortes[i + 1].start() if i + 1 < len(cortes) else len(texto)].strip()
        resto = m.group("resto").strip().strip("*").strip()
        # Epígrafe: una línea corta que termina; si la siguiente sigue en minúscula, era la primera frase del artículo
        if cuerpo and 0 < len(resto) <= 160 and not re.search(r"[;,:]$", resto) and not cuerpo[:1].islower():
            out.append((limpiar(m.group("num")), resto.rstrip("."), cuerpo))
        else:
            out.append((limpiar(m.group("num")), "", "\n\n".join(x for x in (resto, cuerpo) if x)))
    return out


def normas_desde_filas(filas: Iterable[dict[str, Any]], m: dict[str, Any], fuente: str) -> list[NormaFuente]:
    from ..jurisdicciones import obtener
    from ..spij_ingest import slugify

    columnas, fijos = dict(m.get("columnas") or {}), dict(m.get("fijos") or {})
    malos = (set(columnas) | set(fijos)) - CAMPOS
    if malos:
        raise ValueError(f"Campos desconocidos en el mapeo: {sorted(malos)}. Válidos: {sorted(CAMPOS)}.")
    pais = str(m.get("pais") or "").strip().lower()
    j = obtener(pais)
    if j is None:
        raise ValueError(f"El país '{pais}' no está registrado. Crea paises/{pais or 'xx'}.yaml (ver docs/PAISES.md).")
    if "texto" not in columnas:
        raise ValueError("El mapeo necesita `columnas.texto`.")
    if not ({"norma_id", "numero", "titulo"} & (set(columnas) | set(fijos))):
        raise ValueError("El mapeo necesita al menos norma_id, numero o titulo para saber de qué norma es cada fila.")
    fmt, limite = m.get("formato_fecha"), m.get("limite")
    normas: dict[str, NormaFuente] = {}
    for i, fila in enumerate(filas):
        if limite and i >= int(limite):
            break
        if i == 0:
            faltan = [c for c in columnas.values() if c not in fila]
            if faltan:
                raise ValueError(f"La fuente no tiene las columnas {faltan}. Tiene: {sorted(map(str, fila))}.")
        v = {c: fijos.get(c) for c in CAMPOS} | {c: fila.get(col) for c, col in columnas.items() if fila.get(col) not in (None, "")}
        s = lambda c: limpiar(str(v[c])) if v.get(c) not in (None, "") else ""  # noqa: E731, B023
        texto = str(v.get("texto") or "").replace("\r\n", "\n").strip()
        if not texto:
            continue
        nid = s("norma_id").lower()
        if not nid:
            disp = j.tipo_desde(s("tipo"))
            if s("tipo") and not disp:
                raise ValueError(f"El tipo '{s('tipo')}' no está en la ficha de {j.nombre}. Agrégalo en tipos_dispositivo o como sinónimo.")
            nid = f"{pais}/{j.segmento_de(disp or next(iter(j.piramide)))}/{slugify(s('numero') or s('titulo')[:60])}"
        elif "/" not in nid:
            nid = f"{pais}/{(j.segmento_de(j.tipo_desde(s('tipo')) or next(iter(j.piramide))))}/{slugify(nid)}"
        pub = iso(v.get("fecha_publicacion"), fmt)
        desde = iso(v.get("vigente_desde"), fmt) or pub
        n = normas.get(nid)
        if n is None:
            mats = v.get("materias") or []
            n = normas[nid] = NormaFuente(
                jurisdiccion=pais, titulo=s("titulo") or nid, articulos=[], norma_id=nid, tipo=s("tipo") or None, numero=s("numero") or None,
                fecha_publicacion=pub, vigente_desde=desde, emisor=s("emisor") or None, fuente=str(m.get("fuente") or fuente),
                fuente_oficial=s("url"), materias=[x.strip() for x in mats.split(",")] if isinstance(mats, str) else list(mats))
        fuera = s("estado").lower() in _FUERA
        comun = {"estado": "DEROGADO" if fuera else "VIGENTE", "vigente_desde": desde, "vigente_hasta": iso(v.get("vigente_hasta"), fmt)}
        partes = segmentar(texto, pais) if not s("articulo") and m.get("segmentar", True) else []
        if partes:
            n.articulos += [ArticuloFuente(numero=a, titulo=e, texto=t, **comun) for a, e, t in partes]
        else:
            n.articulos.append(ArticuloFuente(numero=s("articulo") or "Texto", titulo=s("epigrafe"), texto=texto, **comun))
    for n in normas.values():
        n.con_historial = any(a.vigente_hasta for a in n.articulos)
    return list(normas.values())


class Tabla(Conector):
    nombre = "tabla"
    descripcion = "CSV, JSON, Parquet, SQLite o cualquier base SQL, con un archivo de mapeo"
    opciones = {"mapeo": "archivo YAML que dice qué columna es qué (docs/CONECTORES.md)", "origen": "reemplaza el del mapeo",
                "pais": "reemplaza el del mapeo", "limite": "máximo de filas"}

    def obtener(self, mapeo: Any = None, **o: Any) -> Iterable[NormaFuente]:
        m = dict(mapeo) if isinstance(mapeo, dict) else leer_mapeo(mapeo) if mapeo else {}
        m.update({k: v for k, v in o.items() if k in _MAPEO and v not in (None, "")})
        return normas_desde_filas(_filas(m), m, "Base importada")


class HuggingFace(Conector):
    nombre = "huggingface"
    descripcion = "Un conjunto de datos público de Hugging Face, con un archivo de mapeo"
    opciones = {"mapeo": "archivo YAML con `dataset`, `config`, `split` y `columnas`", "dataset": "usuario/nombre", "limite": "máximo de filas"}
    API = "https://datasets-server.huggingface.co"

    def _pagina(self, **q: Any) -> dict[str, Any]:
        token = os.environ.get("HF_TOKEN", "").strip()
        return json.loads(descargar(f"{self.API}/rows?{urllib.parse.urlencode(q)}", "application/json",
                                    cabeceras={"Authorization": f"Bearer {token}"} if token else None))

    def _filas(self, m: dict[str, Any]) -> Iterator[dict[str, Any]]:
        desde, total = 0, None
        while total is None or desde < total:
            p = self._pagina(dataset=m["dataset"], config=m.get("config") or "default", split=m.get("split") or "train", offset=desde, length=100)
            filas, total = p.get("rows") or [], int(p.get("num_rows_total") or 0)
            if not filas:
                break
            yield from (f["row"] for f in filas)
            desde += len(filas)

    def obtener(self, mapeo: Any = None, **o: Any) -> Iterable[NormaFuente]:
        m = dict(mapeo) if isinstance(mapeo, dict) else leer_mapeo(mapeo) if mapeo else {}
        m.update({k: v for k, v in o.items() if k in _MAPEO and v not in (None, "")})
        if not m.get("dataset"):
            raise ValueError("Indica `dataset` (usuario/nombre).")
        return normas_desde_filas(self._filas(m), m, f"Hugging Face · {m['dataset']}")
