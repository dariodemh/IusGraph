"""Cuando la pregunta ya dice el artículo: «art. 1996 del Código Civil», «Ley 19.496, artículo 16».

Quien cita un número quiere ese artículo, no los que se le parecen. Aquí se reconoce la norma por su número o por su
nombre y se entrega el artículo exacto antes que los demás.
"""

from __future__ import annotations

import json
import re
import sqlite3
from typing import Any

from . import jurisdicciones, proyecto
from .busqueda import formas_pais
from .jurisdicciones import sin_tildes
from .models import is_active_at_date

_ART = re.compile(r"\b(?:articulos?|arts?)\b\.?\s*(?:n[°º.]*\s*)?((?:\d[\d.]*|[ivxl]+\b)(?:\s*[°º])?(?:\s*-\s*[a-z]\b|\s+(?:bis|ter|quater)\b)?(?:\s*(?:,|y|e)\s*\d[\d.]*)*)")
_ORD = r"(?:primera|segunda|tercera|cuarta|quinta|sexta|septima|setima|octava|novena|decima|undecima|duodecima|unica)"
_DISP = re.compile(rf"\b{_ORD}(?:\s+{_ORD})?\s+disposicion(?:\s+(?:complementaria|final|transitoria|modificatoria|derogatoria|adicional))+")
_NUMERO = re.compile(r"\b(?:ley|decreto legislativo|decreto supremo|decreto ley|decreto|real decreto|decision|resolucion|circular|dl|ds|dfl|d\.l\.|d\.s\.|d\.leg\.|r\.d\.)\b"
                     r"[^\d,;]{0,25}?(\d[\d.]*)(?:\s*(?:-|/|de|del ano)\s*(\d{4}))?")
_GENERICOS = {"ley", "codigo", "reglamento", "decreto", "norma", "resolucion", "tuo", "circular", "constitucion"}


def _plano(s: str) -> str:
    return re.sub(r"\s+", " ", sin_tildes(s).lower()).strip()


def nombres(titulo: str) -> list[str]:
    """Los nombres por los que se conoce una norma, sacados de su título: «DFL 3 (Chile) — Ley General de Bancos» -> los dos."""
    paises = {x for j in jurisdicciones.todas() for x in formas_pais(j)}
    out = []
    for parte in re.split(r"\s*(?:—|–|/|\(|\))\s*", titulo):
        p = re.sub(r"\s+\d{4}\s+de la\b", " de la", _plano(parte)).strip(" .,-")
        p = re.sub(r"^(?:tuo|texto unico ordenado) (?:de la|del) ", "", p)
        p = re.sub(r"(\d)\.(\d)", r"\1\2", p)
        for q in {p, re.sub(rf"\s+(?:de |del )?(?:{'|'.join(map(re.escape, sorted(paises, key=len, reverse=True)))})$", "", p)} if paises else {p}:
            # Un nombre de una sola palabra («Colombia», «MILA») no identifica una norma
            if q not in paises and q not in _GENERICOS and len(q) >= 8 and " " in q:
                out.append(q)
    return out


def _normas(conn: sqlite3.Connection, plano: str, paises: list[str] | None, fecha: str) -> list[str]:
    sin_puntos = re.sub(r"(\d)\.(\d)", r"\1\2", plano)
    pares = [(m.group(1).replace(".", ""), m.group(2)) for m in _NUMERO.finditer(plano)]
    principal = proyecto.actual().pais_principal
    alias: dict[str, int] = {}
    for j in jurisdicciones.todas():
        for a, nid in {**j.alias, **j.siglas}.items():
            if re.search(rf"\b{re.escape(a)}\b", sin_puntos):
                alias[nid.rstrip("-")] = max(len(a), alias.get(nid.rstrip("-"), 0))
    halladas, ordena = [], []
    for nid, titulo, pj, desde, hasta in conn.execute("SELECT id, titulo, payload_json, vigente_desde, vigente_hasta FROM normas"):
        pais = nid.split("/")[0]
        if paises and pais not in paises:
            continue
        numero = re.sub(r"[^\d-].*$", "", nid.rsplit("/", 1)[-1])
        largo = 0
        for n, anio in pares:
            solo, _, a = numero.partition("-")
            if solo.lstrip("0") == n.lstrip("0") and (not anio or not a or a == anio):
                largo = max(largo, 60 + (20 if anio and a == anio else 0))
        d = json.loads(pj)
        for nombre in nombres(titulo or "") + nombres(d.get("nombre_corto") or ""):
            if re.search(rf"\b{re.escape(nombre)}\b", sin_puntos):
                largo = max(largo, len(nombre))
        largo = max([largo, *(n for a, n in alias.items() if nid == a or nid.startswith(a + "-"))])
        if d.get("tuo_de"):
            ordena.append((nid, d["tuo_de"], is_active_at_date(desde, hasta, fecha) and str(d.get("estado", "VIGENTE")).upper() == "VIGENTE"))
        if not largo:
            continue
        rige = is_active_at_date(desde, hasta, fecha) and str(d.get("estado", "VIGENTE")).upper() == "VIGENTE"
        halladas.append((not rige, -largo, not d.get("tuo_de"), pais != principal, nid))
    if not halladas:
        return []
    halladas.sort()
    mejor = max(-h[1] for h in halladas)
    elegidas = [h[4] for h in halladas if -h[1] >= mejor - 1][:3]
    # Con un texto único ordenado en vigor se muestran los dos: su numeración puede ser distinta de la de la ley
    tuos = [n for n, base, rige in ordena if rige and n not in elegidas and set([base] if isinstance(base, str) else base) & set(elegidas)]
    return elegidas + tuos if any(x[0] for x in pares) else tuos + elegidas


def _menciones(plano: str) -> list[tuple[list[str], str, str]]:
    """Cada grupo de números con lo que va después y antes, donde se dice de qué norma son."""
    ms = sorted([*_ART.finditer(plano), *_DISP.finditer(plano)], key=lambda m: m.start())
    out = []
    for k, m in enumerate(ms):
        despues = plano[m.end(): ms[k + 1].start() if k + 1 < len(ms) else len(plano)]
        antes = plano[ms[k - 1].end() if k else 0: m.start()]
        numeros = [m.group(0)] if m.re is _DISP else [x.strip(" .") for x in re.split(r"\s*(?:,|\by\b|\be\b)\s*", m.group(1)) if x.strip(" .")]
        out.append((numeros, despues, antes))
    return out


def _version(conn: sqlite3.Connection, nid: str, numero: str, fecha: str) -> dict[str, Any] | None:
    from .consultas_grafo import slugs_candidatos

    limpio = re.sub(r"[°º]", "", numero)
    pedidos = [limpio] + ([limpio.split(".")[0]] if re.fullmatch(r"\d+(?:\.\d+)+", limpio) else [])  # «artículo 1.1» es el numeral 1 del artículo 1
    for slug in dict.fromkeys(s for p in pedidos for s in slugs_candidatos(p) if "%" not in s):
        versiones = [json.loads(r[0]) for r in conn.execute("SELECT payload_json FROM articulos WHERE id LIKE ? ORDER BY vigente_desde DESC", (f"{nid}/art/{slug}@%",))]
        if versiones:
            return next((a for a in versiones if is_active_at_date(a.get("vigente_desde"), a.get("vigente_hasta"), fecha)), versiones[0])
    return None


def aviso_ausentes(conn: sqlite3.Connection, pregunta: str, paises: list[str] | None, fecha: str, hallados: list[dict[str, Any]], hay_otros: bool) -> str | None:
    """Qué decirle a quien pregunta por algo que no está: mejor eso que otro artículo como si fuera el pedido."""
    con_normas = [r[0] for r in conn.execute("SELECT DISTINCT jurisdiccion FROM normas")]
    if paises and not set(paises) & set(con_normas):
        return f"IusGraph todavía no tiene normas de {', '.join(jurisdicciones.nombres(paises))}. Tiene de: {', '.join(jurisdicciones.nombres(con_normas))}."
    plano = _plano(pregunta)
    for numeros, despues, antes in _menciones(plano):
        normas = _normas(conn, despues, paises, fecha) or _normas(conn, antes, paises, fecha) or _normas(conn, plano, paises, fecha)
        if not normas and _NUMERO.search(plano):
            return f"IusGraph no tiene la norma que se cita ({_NUMERO.search(plano).group(0)}). Los artículos de esta respuesta son de otras normas: dilo, y no los presentes como el artículo pedido."
        if normas and not hallados:
            return f"IusGraph no tiene el artículo {', '.join(numeros)} de {normas[0]}. Los artículos de esta respuesta son otros: dilo."
    return None if hay_otros else "No se encontró ningún artículo. Prueba con las palabras que usaría la ley o con el nombre de la norma."


def articulos_citados(conn: sqlite3.Connection, pregunta: str, paises: list[str] | None, fecha: str, maximo: int = 6) -> list[dict[str, Any]]:
    """Los artículos que la pregunta nombra por número, en la versión que rige en `fecha`."""
    plano = _plano(pregunta)
    out: dict[str, dict[str, Any]] = {}
    for numeros, despues, antes in _menciones(plano):
        normas = _normas(conn, despues, paises, fecha) or _normas(conn, antes, paises, fecha) or _normas(conn, plano, paises, fecha)
        for numero in numeros:
            for nid in normas:
                if a := _version(conn, nid, numero, fecha):
                    out.setdefault(a["id"], a)
    return list(out.values())[:maximo]
