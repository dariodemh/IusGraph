"""Búsqueda de antinomias: por linaje (cualquier versión del artículo), por norma y por tema; y candidatas a revisar.

Una antinomia se registra contra una versión concreta (`…/art/140@2017-01-01`). Quien consulta la versión de hoy, u otra
norma del mismo conflicto, también debe verla: por eso se compara el linaje y no el ID exacto.
"""

from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from typing import Any, Iterable

_VACIAS = {
    "para", "como", "cual", "cuales", "cuando", "donde", "desde", "hasta", "entre", "sobre", "segun", "ante", "bajo", "esta",
    "este", "esto", "estos", "estas", "puede", "pueden", "debe", "deben", "tiene", "tienen", "hacer", "sera", "seria", "sido",
    "pero", "porque", "tambien", "otra", "otro", "otros", "otras", "todo", "toda", "todos", "todas", "caso", "cosa", "algun",
    "alguna", "mismo", "misma", "norma", "normas", "articulo", "articulos", "derecho", "legal", "legales", "juridico", "juridica",
    "peru", "peruano", "peruana", "colombia", "chile", "decreto", "numero", "respecto", "quien", "aplica", "aplicar",
    "antinomia", "antinomias", "conflicto", "conflictos", "sin", "con", "del", "las", "los", "una", "uno", "que", "por", "hay",
    "son", "fue", "ser", "sus", "inc", "lit", "literal", "inciso", "art", "arts", "ley", "leyes",
}


def raices(texto: str) -> set[str]:
    """Raíces cortas sin tildes («abusivas» y «abusiva» coinciden) para comparar temas sin diccionario."""
    t = unicodedata.normalize("NFD", str(texto or "").lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return {w[:6] for w in re.findall(r"[a-z]{3,}", t) if w not in _VACIAS}


def _extremo(conn: sqlite3.Connection, nid: str) -> tuple[str | None, str]:
    """(linaje, norma) de un extremo; si es una norma entera, (None, norma)."""
    if "/art/" not in str(nid):
        return None, str(nid)
    r = conn.execute("SELECT linaje_id, norma_id FROM articulos WHERE id = ?", (nid,)).fetchone()
    if not r:
        base = str(nid).split("@", 1)[0]
        r = conn.execute("SELECT linaje_id, norma_id FROM articulos WHERE id >= ? AND id < ? LIMIT 1", (base + "@", base + "A")).fetchone()
    return (r[0], r[1]) if r else (None, str(nid).split("/art/", 1)[0])


def _todas(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    try:
        return [json.loads(r[0]) for r in conn.execute("SELECT payload_json FROM antinomias ORDER BY id").fetchall()]
    except sqlite3.OperationalError:
        return []


def antinomias_relacionadas(
    conn: sqlite3.Connection,
    *,
    articulos_ids: Iterable[str] = (),
    normas_ids: Iterable[str] = (),
    texto: str | None = None,
    jurisdicciones: list[str] | None = None,
    limite: int = 5,
) -> list[dict[str, Any]]:
    """Antinomias registradas que tocan estos artículos (en cualquier versión), estas normas o este tema.

    Cada una lleva `coincide_por`: `mismo_articulo`, `misma_norma` (registrada contra la norma entera) o `tema`."""
    linajes: set[str] = set()
    normas = set(normas_ids)
    for aid in articulos_ids:
        lin, nor = _extremo(conn, aid)
        if lin:
            linajes.add(lin)
        normas.add(nor)
    pregunta = raices(texto) if texto else set()
    halladas: list[tuple[float, dict[str, Any]]] = []
    for ant in _todas(conn):
        extremos = [_extremo(conn, str(ant.get(k) or "")) for k in ("norma_a_id", "norma_b_id")]
        if jurisdicciones and not any(str(ant.get(k) or "").split("/", 1)[0] in jurisdicciones for k in ("norma_a_id", "norma_b_id")):
            continue
        if any(lin and lin in linajes for lin, _ in extremos):
            halladas.append((100.0, {**ant, "coincide_por": "mismo_articulo"}))
            continue
        if any(lin is None and nor in normas for lin, nor in extremos):
            halladas.append((50.0, {**ant, "coincide_por": "misma_norma"}))
            continue
        if pregunta:
            comunes = pregunta & raices(f"{ant.get('titulo')} {ant.get('conflicto_deontico')}")
            en_analisis = (pregunta - comunes) & raices(ant.get("contenido_md"))
            puntos = len(comunes) + 0.5 * len(en_analisis) + (0.5 if any(nor in normas for _, nor in extremos) else 0)
            if len(comunes) >= 2 and puntos >= min(2.5, 0.75 * len(pregunta)):
                halladas.append((puntos, {**ant, "coincide_por": "tema"}))
    halladas.sort(key=lambda x: (-x[0], x[1]["id"]))
    return [a for _, a in halladas[:limite]]


def candidatas(conn: sqlite3.Connection, *, norma_id: str | None = None, limite: int = 50) -> list[dict[str, Any]]:
    """POSIBLES conflictos: un artículo de una norma exceptúa o modula a otro de OTRA norma y nadie ha registrado la antinomia.

    No son antinomias: una excepción bien construida no lo es. Son pares con cita literal para que una persona decida."""
    registradas = {frozenset(x for x in (_extremo(conn, str(a.get("norma_a_id")))[0], _extremo(conn, str(a.get("norma_b_id")))[0]) if x) for a in _todas(conn)}
    out: list[dict[str, Any]] = []
    vistos: set[frozenset[str]] = set()
    try:
        filas = conn.execute(
            "SELECT e.id, e.origen_id, e.destino_id, e.tipo, e.nivel_confianza, e.ancla_texto, o.linaje_id, d.linaje_id, o.norma_id, d.norma_id, no.titulo, nd.titulo "
            "FROM aristas e JOIN articulos o ON o.id = e.origen_id JOIN articulos d ON d.id = e.destino_id "
            "JOIN normas no ON no.id = o.norma_id JOIN normas nd ON nd.id = d.norma_id "
            "WHERE e.tipo IN ('EXCEPCIONA', 'MODULA_APLICACION') AND e.estado = 'activa' AND o.norma_id <> d.norma_id "
            "AND o.vigente_hasta IS NULL AND d.vigente_hasta IS NULL ORDER BY e.id"
        ).fetchall()
    except sqlite3.OperationalError:
        return out
    for eid, a, b, tipo, conf, ancla, la, lb, na, nb, ta, tb in filas:
        par = frozenset((la, lb))
        if par in registradas or par in vistos or (norma_id and norma_id not in (na, nb)):
            continue
        vistos.add(par)
        out.append({
            "arista_id": eid, "norma_a_id": a, "norma_b_id": b, "norma_a": ta, "norma_b": tb, "relacion": tipo,
            "cita_literal": ancla, "nivel_confianza": conf, "estado": "posible_sin_revisar",
        })
        if len(out) >= limite:
            break
    return out
