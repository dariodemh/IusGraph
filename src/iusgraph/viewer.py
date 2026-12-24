"""Visor web interactivo de IusGraph (modo servidor local offline o ligero bajo demanda + exportador estático particionado).

Arquitectura ligera (GitHub ligero + Hugging Face pesado):
- `index.json`: catálogo de normas, materias, antinomias, wikis y aristas inter-norma (sin textos de artículos ni cuerpo wiki).
- `normas/<slug>.json`: articulado completo y aristas intra-norma de UNA norma, cargado bajo demanda.
- `jur/<slug>.json`: texto completo de UNA resolución o sentencia, cargado bajo demanda.
- `wiki/<slug>.json`: página completa de UNA wiki jurídica viva, cargada bajo demanda.
- `en/`: lo mismo traducido, para el buscador en inglés (`textos.json`, `wiki/` y `jur/`).

En el sitio el visor vive en `buscar/` y `en/search/`; en la app y en `iusgraph ui` es la página principal.
"""

from __future__ import annotations

import html
import json
import os
import re
import shutil
import socketserver
import sqlite3
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .antinomias import candidatas
from .jurisdicciones import todas as todas_jurisdicciones
from .models import enlace_oficial, nivel_normativo
from .paginas import EN_PAIS, RUTAS, exportar_paginas
from .proyecto import OFICIAL, Proyecto, desde_datos
from .traducciones import de_base, textos, traducir_jur, traducir_wiki
from .wiki import MOTIVOS_SUGERENCIA, extraer_enlaces_wiki, extraer_subcapitulos

DEFAULT_REMOTE_WEB_BASE = f"https://huggingface.co/datasets/{OFICIAL.dataset}/resolve/main/web"


def norma_slug(norma_id: str) -> str:
    return norma_id.replace("/", "-")


def _ssl_context() -> ssl.SSLContext:
    try:
        import certifi  # type: ignore

        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def _tabla_existe(conn: sqlite3.Connection, nombre: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (nombre,)).fetchone() is not None


def _norma_de_dep(dep: str) -> str | None:
    if not isinstance(dep, str) or dep.startswith(("antinomia/", "wiki/", "materia/")):
        return None
    if "/jur/" in dep:
        return None
    if "/art/" in dep:
        return dep.split("/art/", 1)[0]
    if dep.count("/") == 2:
        return dep
    return None


def _query_wikis_index(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    if not _tabla_existe(conn, "wiki"):
        return []
    alertas_por_wiki: dict[str, int] = {}
    if _tabla_existe(conn, "wiki_alertas"):
        for wid, cnt in conn.execute("SELECT wiki_id, COUNT(*) FROM wiki_alertas WHERE motivo NOT IN ('norma_sin_citar', 'jurisprudencia_sin_citar') GROUP BY wiki_id").fetchall():
            alertas_por_wiki[str(wid)] = int(cnt)
    wikis: list[dict[str, Any]] = []
    for r in conn.execute(
        "SELECT id, slug, titulo, estado, estado_calculado, fecha_corte, generado_en, "
        "jurisdicciones_json, materias_json, alias_json, contenido_md, payload_json FROM wiki ORDER BY titulo"
    ).fetchall():
        p = json.loads(r["payload_json"] or "{}")
        cuerpo = r["contenido_md"] or ""
        deps = list(p.get("dependencias") or [])
        dep_normas = sorted({n for d in deps if (n := _norma_de_dep(d))})
        dep_antis = sorted({d for d in deps if isinstance(d, str) and d.startswith("antinomia/")})
        subcaps = p.get("subcapitulos") or extraer_subcapitulos(cuerpo)
        rel_wikis = extraer_enlaces_wiki(cuerpo, p.get("wikis_relacionadas"), propia_id=r["id"])
        wikis.append(
            {
                "id": r["id"],
                "slug": r["slug"],
                "titulo": r["titulo"],
                "estado": r["estado"],
                "estado_calculado": r["estado_calculado"] or r["estado"],
                "fecha_corte": r["fecha_corte"],
                "generado_en": r["generado_en"],
                "jurisdicciones": json.loads(r["jurisdicciones_json"] or "[]"),
                "materias": json.loads(r["materias_json"] or "[]"),
                "alias": json.loads(r["alias_json"] or "[]"),
                "subcapitulos": subcaps,
                "wikis_relacionadas": rel_wikis,
                "colaboradores": p.get("colaboradores") or [],
                "dependencias_count": len(deps),
                "dependencias_normas": dep_normas,
                "antinomias_ids": dep_antis,
                "pregunta": p.get("pregunta"),
                "orden": p.get("orden"),
                "alertas_count": alertas_por_wiki.get(r["id"], 0),
            }
        )
    return wikis


def _query_normas_base(conn: sqlite3.Connection) -> tuple[dict[str, str], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    meta = {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM meta").fetchall()}
    materias = [dict(r) for r in conn.execute("SELECT id, nombre, padre_id FROM materias ORDER BY id").fetchall()]

    art_counts = {
        r[0]: int(r[1])
        for r in conn.execute("SELECT norma_id, COUNT(*) FROM articulos GROUP BY norma_id").fetchall()
    }
    intra_counts: dict[str, int] = {}
    for origen_id, cnt in conn.execute(
        "SELECT substr(origen_id, 1, instr(origen_id, '/art/') - 1) AS nid, COUNT(*) "
        "FROM aristas WHERE alcance = 'intra_norma' AND estado = 'activa' AND instr(origen_id, '/art/') > 0 GROUP BY nid"
    ).fetchall():
        if origen_id:
            intra_counts[origen_id] = int(cnt)

    normas = []
    for r in conn.execute(
        "SELECT id, jurisdiccion, titulo, tipo_dispositivo, rango_jerarquico, vigente_desde, vigente_hasta, "
        "estado, fecha_ultima_modificacion, ultima_norma_modificatoria_id, fecha_auditoria_fuente, materias_json, payload_json "
        "FROM normas ORDER BY jurisdiccion, rango_jerarquico, id"
    ).fetchall():
        p = json.loads(r["payload_json"] or "{}")
        nid = r["id"]
        normas.append(
            {
                "id": nid,
                "slug": norma_slug(nid),
                "jurisdiccion": r["jurisdiccion"],
                "titulo": r["titulo"],
                "nombre_corto": p.get("nombre_corto"),
                "nivel": nivel_normativo({**p, "id": nid, "jurisdiccion": r["jurisdiccion"],
                                          "tipo_dispositivo": r["tipo_dispositivo"], "rango_jerarquico": r["rango_jerarquico"]}),
                "tuo_de": p.get("tuo_de"),
                "fundamentos_externos": p.get("fundamentos_externos") or [],
                "tipo_dispositivo": r["tipo_dispositivo"],
                "rango_jerarquico": r["rango_jerarquico"],
                "vigente_desde": r["vigente_desde"],
                "vigente_hasta": r["vigente_hasta"],
                "estado": r["estado"],
                "fecha_ultima_modificacion": r["fecha_ultima_modificacion"],
                "ultima_norma_modificatoria_id": r["ultima_norma_modificatoria_id"],
                "fecha_auditoria_fuente": r["fecha_auditoria_fuente"],
                "fuente_oficial": p.get("fuente_oficial"),
                "url_oficial": enlace_oficial(p),
                "id_spij": p.get("id_spij"),
                "id_suin": p.get("id_suin"),
                "materias": json.loads(r["materias_json"] or "[]"),
                "articulos_count": art_counts.get(nid, 0),
                "intra_count": intra_counts.get(nid, 0),
                "resumen": (p.get("contenido_md") or "")[:900],
            }
        )

    aristas = [
        dict(r)
        for r in conn.execute(
            "SELECT id, origen_id, destino_id, tipo, nivel_confianza, justificacion, ancla_texto, ancla_en, fuerza, "
            "alcance, vigencia_historica, json_extract(payload_json, '$.via') AS via FROM aristas "
            "WHERE NOT (alcance = 'intra_norma' AND derivada = 1) AND estado = 'activa' ORDER BY id"
        ).fetchall()
    ]
    antinomias = []
    for r in conn.execute(
        "SELECT id, titulo, norma_a_id, norma_b_id, tipo_antinomia, prevalece_id, estado, criterios_json, payload_json "
        "FROM antinomias ORDER BY id"
    ).fetchall():
        p = json.loads(r["payload_json"] or "{}")
        antinomias.append(
            {
                "id": r["id"],
                "titulo": r["titulo"],
                "norma_a_id": r["norma_a_id"],
                "norma_b_id": r["norma_b_id"],
                "tipo_antinomia": r["tipo_antinomia"],
                "prevalece_id": r["prevalece_id"],
                "estado": r["estado"],
                "criterios": json.loads(r["criterios_json"] or "[]"),
                "analisis_md": p.get("contenido_md") or "",
            }
        )
    wikis = _query_wikis_index(conn)
    return meta, materias, normas, aristas, antinomias, wikis


def _query_jurisprudencia(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Resoluciones y sentencias sin su texto (va en `jur/<slug>.json`), con lo que interpretan y si eso cambió después."""
    if not _tabla_existe(conn, "jurisprudencia"):
        return []
    citas: dict[str, list[dict[str, Any]]] = {}
    if _tabla_existe(conn, "jur_citas"):
        cont = {(r[0], r[1], r[2] or ""): (r[3], r[4]) for r in conn.execute(
            "SELECT jur_id, linaje_id, version_interpretada_id, continuidad, version_posterior_id FROM jur_continuidad ORDER BY version_posterior_id")}
        for jid, vid, lin, num in conn.execute(
            "SELECT DISTINCT jur_id, articulo_version_id, linaje_id, numeracion_citada FROM jur_citas WHERE linaje_id IS NOT NULL ORDER BY linaje_id"):
            estado, posterior = cont.get((jid, lin, vid or ""), (None, None))
            citas.setdefault(jid, []).append({"articulo_id": vid or posterior, "linaje_id": lin, "numeracion_citada": num,
                                              "continuidad": estado, "version_actual_id": posterior})
    out = []
    for r in conn.execute("SELECT id, payload_json, estado_doctrina FROM jurisprudencia ORDER BY fecha_resolucion DESC, id"):
        p = json.loads(r[1] or "{}")
        m = re.search(r"^#\s+(.+)$", str(p.get("contenido_md") or ""), re.MULTILINE)
        vinculados = [str(x) for x in p.get("articulos_vinculados") or []]
        propias = citas.get(r[0], [])
        normas = {x.split("/art/", 1)[0] for x in vinculados} | {str(c["linaje_id"]).split("/prov/", 1)[0] for c in propias}
        out.append({
            "id": r[0], "slug": norma_slug(r[0]), "titulo": m.group(1).strip() if m else (p.get("resolucion") or p.get("expediente") or r[0]),
            "organo": p.get("organo"), "expediente": p.get("expediente"), "resolucion": p.get("resolucion"),
            "fecha": p.get("fecha_resolucion"), "fecha_publicacion": p.get("fecha_publicacion"),
            "vinculante": p.get("es_precedente_vinculante") in (True, 1, "true", "True"), "fuerza": p.get("fuerza_vinculante"),
            "estado_doctrina": r[2] or "vigente", "ratio": _corta(str(p.get("ratio_decidendi_resumen") or p.get("ratio_decidendi") or "").strip(), 700),
            **({"literal": True} if p.get("ratio_nivel_confianza") == "texto_oficial" else {}),
            "materias": p.get("materias") or [], "fuente": p.get("fuente_oficial"), "url": p.get("url_oficial"),
            "normas": sorted(normas), "citas": propias,
        })
    return out


def _ligera(j: dict[str, Any]) -> dict[str, Any]:
    """Lo que hace falta para listar y buscar. Las frases citadas van en `jur/<slug>.json`: con miles de sentencias la portada pesaría el doble."""
    r = j["ratio"] if not j.get("literal") else _corta(j["ratio"], 260)
    return {k: v for k, v in {**j, "ratio": r, "citas": [{"linaje_id": c["linaje_id"]} for c in j["citas"]]}.items() if v not in (None, [], "")}


def _corta(t: str, maximo: int) -> str:
    return t if len(t) <= maximo else t[:maximo].rsplit(None, 1)[0].rstrip(" ,;:") + " […]"


def _textos_jur(conn: sqlite3.Connection) -> dict[str, dict[str, Any]]:
    """Texto y artículos citados de cada resolución o sentencia, por su nombre de archivo."""
    citas = {j["id"]: j["citas"] for j in _query_jurisprudencia(conn)}
    return {norma_slug(i): {"id": i, "contenido_md": json.loads(p or "{}").get("contenido_md") or "", "citas": citas.get(i, [])}
            for i, p in conn.execute("SELECT id, payload_json FROM jurisprudencia")}


def build_jur_bundle(db_path: Path, slug: str) -> dict[str, Any] | None:
    """Texto de UNA resolución o sentencia."""
    conn = sqlite3.connect(db_path)
    textos = _textos_jur(conn)
    conn.close()
    return textos.get(slug)


def _sitio(meta: dict[str, str]) -> Proyecto:
    return desde_datos(json.loads(meta["proyecto_json"])) if meta.get("proyecto_json") else OFICIAL


def _paises(meta: dict[str, str]) -> list[dict[str, Any]]:
    """Fichas con que se compiló la base; las bases anteriores a la 1.0 usan las incluidas."""
    from .jurisdicciones import PaisInvalido, desde_ficha

    if not meta.get("jurisdicciones_json"):
        return [j.publica() for j in todas_jurisdicciones()]
    out = []
    for ficha in json.loads(meta["jurisdicciones_json"]):
        try:
            out.append(desde_ficha(ficha).publica())
        except PaisInvalido:
            continue
    return sorted(out, key=lambda p: (p["orden"], p["codigo"]))


def build_index_snapshot(db_path: Path) -> dict[str, Any]:
    """Índice ligero sin textos de artículos ni cuerpo wiki: permite abrir el visor y explorar norma por norma."""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    meta, materias, normas, aristas, antinomias, wikis = _query_normas_base(conn)
    total_arts = int(conn.execute("SELECT COUNT(*) FROM articulos").fetchone()[0])
    total_aristas = int(conn.execute("SELECT COUNT(*) FROM aristas").fetchone()[0])  # el índice no lista las internas de cada norma
    posibles = candidatas(conn)
    jurisprudencia = _query_jurisprudencia(conn)
    conn.close()
    return {
        "partitioned": True,
        "sitio": _sitio(meta).publico(),
        "jurisdicciones": _paises(meta),
        "meta": {k: x for k, x in meta.items() if k not in ("jurisdicciones_json", "proyecto_json", "temas_json")},
        "counts": {
            "materias": len(materias),
            "normas": len(normas),
            "articulos": total_arts,
            "aristas": total_aristas,
            "antinomias": len(antinomias),
            "wikis": len(wikis),
            "jurisprudencia": len(jurisprudencia),
        },
        "jurisprudencia": [_ligera(j) for j in jurisprudencia],
        "materias": materias,
        "normas": normas,
        "articulos": [],
        "aristas": aristas,
        "antinomias": antinomias,
        "posibles_conflictos": posibles,
        "wikis": wikis,
    }


def build_search_index(db_path: Path) -> dict[str, Any]:
    """Números y títulos de los artículos vigentes, para buscar en todo el corpus sin descargar el texto de cada norma.

    Formato compacto: `{"normas": {<norma_id>: [[<slug@fecha>, <número>, <título>], ...]}}`."""
    conn = sqlite3.connect(db_path)
    normas: dict[str, list[list[str]]] = {}
    for aid, nid, num, titulo in conn.execute(
        "SELECT id, norma_id, numero_articulo, titulo_articulo FROM articulos "
        "WHERE vigente_hasta IS NULL AND estado NOT IN ('DEROGADO', 'SUSTITUIDO', 'INCONSTITUCIONAL') ORDER BY norma_id, id"
    ):
        t = str(titulo or "").strip()
        if t.lower() in (f"artículo {num}".lower(), f"articulo {num}".lower(), str(num).lower()):
            t = ""  # se encuentra por su número
        normas.setdefault(nid, []).append([str(aid).split("/art/", 1)[-1], str(num), t[:140]])
    conn.close()
    return {"normas": normas}


def build_norma_bundle(db_path: Path, norma_id: str, max_article_chars: int = 12000) -> dict[str, Any]:
    """Paquete compacto de UNA sola norma: sus artículos (versiones) y aristas intra-norma activas."""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    articulos = []
    for r in conn.execute(
        "SELECT id, jurisdiccion, norma_id, numero_articulo, titulo_articulo, vigente_desde, vigente_hasta, "
        "estado, materias_json, contenido_md, json_extract(payload_json, '$.requiere_cotejo') AS cotejo, "
        "json_extract(payload_json, '$.nota_vigencia') AS nota FROM articulos WHERE norma_id = ? ORDER BY numero_articulo, vigente_desde",
        (norma_id,),
    ).fetchall():
        articulos.append(
            {
                "id": r["id"],
                "jurisdiccion": r["jurisdiccion"],
                "norma_id": r["norma_id"],
                "numero_articulo": r["numero_articulo"],
                "titulo_articulo": r["titulo_articulo"],
                "vigente_desde": r["vigente_desde"],
                "vigente_hasta": r["vigente_hasta"],
                "estado": r["estado"],
                "materias": json.loads(r["materias_json"] or "[]"),
                "contenido_md": (r["contenido_md"] or "")[:max_article_chars],
                **({"cotejo": True} if r["cotejo"] else {}),
                **({"nota": r["nota"]} if r["nota"] else {}),
            }
        )
    aristas_intra = [
        dict(r)
        for r in conn.execute(
            "SELECT id, origen_id, destino_id, tipo, nivel_confianza, justificacion, ancla_texto, ancla_en, fuerza, "
            "alcance, vigencia_historica, json_extract(payload_json, '$.via') AS via FROM aristas "
            "WHERE alcance = 'intra_norma' AND estado = 'activa' AND origen_id LIKE ? ORDER BY id",
            (f"{norma_id}/%",),
        ).fetchall()
    ]
    conn.close()
    return {
        "norma_id": norma_id,
        "slug": norma_slug(norma_id),
        "articulos": articulos,
        "aristas_intra": aristas_intra,
    }


def build_wiki_bundle(db_path: Path, slug: str) -> dict[str, Any] | None:
    """Paquete completo de UNA página wiki jurídica (contenido Markdown + subcapítulos + red de wikis + alertas)."""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    if not _tabla_existe(conn, "wiki"):
        conn.close()
        return None
    r = conn.execute(
        "SELECT id, slug, titulo, estado, estado_calculado, fecha_corte, generado_en, nivel_confianza, "
        "jurisdicciones_json, materias_json, alias_json, contenido_md, payload_json FROM wiki WHERE slug = ? OR id = ?",
        (slug, slug),
    ).fetchone()
    if not r:
        conn.close()
        return None
    alertas = []
    if _tabla_existe(conn, "wiki_alertas"):
        alertas = [
            dict(a)
            for a in conn.execute(
                "SELECT target_id, motivo, detalle, detectado_en FROM wiki_alertas WHERE wiki_id = ?",
                (r["id"],),
            ).fetchall()
        ]
    titulos_wiki = {
        str(row["id"]): {"slug": row["slug"], "titulo": row["titulo"]}
        for row in conn.execute("SELECT id, slug, titulo FROM wiki").fetchall()
    }
    enlazada_desde: list[dict[str, Any]] = []
    if _tabla_existe(conn, "wiki_enlaces"):
        for row in conn.execute(
            "SELECT origen_wiki_id, relacion, nota FROM wiki_enlaces WHERE destino_wiki_id = ?",
            (r["id"],),
        ).fetchall():
            oid = str(row["origen_wiki_id"])
            info = titulos_wiki.get(oid)
            if info:
                enlazada_desde.append(
                    {
                        "id": oid,
                        "slug": info["slug"],
                        "titulo": info["titulo"],
                        "relacion": row["relacion"] or "relacionada",
                        "nota": row["nota"] or "",
                    }
                )
        enlazada_desde.sort(key=lambda x: x["titulo"])
    conn.close()
    p = json.loads(r["payload_json"] or "{}")
    cuerpo = r["contenido_md"] or ""
    deps = list(p.get("dependencias") or [])
    subcaps = p.get("subcapitulos") or extraer_subcapitulos(cuerpo)
    rel_raw = extraer_enlaces_wiki(cuerpo, p.get("wikis_relacionadas"), propia_id=r["id"])
    wikis_rel = []
    for e in rel_raw:
        wid = e["id"]
        info = titulos_wiki.get(wid)
        slug_dest = info["slug"] if info else wid.replace("wiki/", "")
        wikis_rel.append(
            {
                "id": wid,
                "slug": slug_dest,
                "titulo": info["titulo"] if info else slug_dest.replace("-", " ").capitalize(),
                "existe": info is not None,
                "relacion": e.get("relacion") or "relacionada",
                "nota": e.get("nota") or "",
            }
        )
    return {
        "id": r["id"],
        "slug": r["slug"],
        "titulo": r["titulo"],
        "estado": r["estado"],
        "estado_calculado": r["estado_calculado"] or r["estado"],
        "fecha_corte": r["fecha_corte"],
        "generado_en": r["generado_en"],
        "nivel_confianza": r["nivel_confianza"],
        "jurisdicciones": json.loads(r["jurisdicciones_json"] or "[]"),
        "materias": json.loads(r["materias_json"] or "[]"),
        "alias": json.loads(r["alias_json"] or "[]"),
        "subcapitulos": subcaps,
        "wikis_relacionadas": wikis_rel,
        "enlazada_desde": enlazada_desde,
        "colaboradores": p.get("colaboradores") or [],
        "dependencias": deps,
        "dependencias_normas": sorted({n for d in deps if (n := _norma_de_dep(d))}),
        "antinomias_ids": sorted({d for d in deps if isinstance(d, str) and d.startswith("antinomia/")}),
        "alertas": [a for a in alertas if a["motivo"] not in MOTIVOS_SUGERENCIA],
        "sugerencias": [a for a in alertas if a["motivo"] in MOTIVOS_SUGERENCIA],
        "contenido_md": cuerpo,
        "citas": p.get("citas") or [],
    }


def build_web_snapshot(db_path: Path, max_article_chars: int = 2200) -> dict[str, Any]:
    """Snapshot monolítico (conservado por compatibilidad con tests/exportadores antiguos)."""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    meta, materias, normas, aristas, antinomias, wikis = _query_normas_base(conn)
    articulos = []
    for r in conn.execute(
        "SELECT id, jurisdiccion, norma_id, numero_articulo, titulo_articulo, vigente_desde, vigente_hasta, "
        "estado, materias_json, contenido_md FROM articulos ORDER BY norma_id, numero_articulo"
    ).fetchall():
        articulos.append(
            {
                "id": r["id"],
                "jurisdiccion": r["jurisdiccion"],
                "norma_id": r["norma_id"],
                "numero_articulo": r["numero_articulo"],
                "titulo_articulo": r["titulo_articulo"],
                "vigente_desde": r["vigente_desde"],
                "vigente_hasta": r["vigente_hasta"],
                "estado": r["estado"],
                "materias": json.loads(r["materias_json"] or "[]"),
                "contenido_md": (r["contenido_md"] or "")[:max_article_chars],
            }
        )
    conn.close()
    return {
        "partitioned": False,
        "meta": meta,
        "counts": {
            "materias": len(materias),
            "normas": len(normas),
            "articulos": len(articulos),
            "aristas": len(aristas),
            "antinomias": len(antinomias),
            "wikis": len(wikis),
        },
        "materias": materias,
        "normas": normas,
        "articulos": articulos,
        "aristas": aristas,
        "antinomias": antinomias,
        "wikis": wikis,
    }


_VIEWER_HTML = r"""<!DOCTYPE html>
<html lang="‹es¦en›" data-theme="concreto">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>__NOMBRE__ — ‹¿Qué dice la ley?¦What does the law say?›</title>
<meta name="description" content="__DESCRIPCION__">
<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Archivo:wdth,wght@62..125,300..900&display=swap" rel="stylesheet">
<script src="https://cdnjs.cloudflare.com/ajax/libs/cytoscape/3.30.2/cytoscape.min.js"></script>
<style>
/* Concreto visto: superficies de hormigón, losas oscuras que cargan la estructura, color solo para codificar datos
   (jurisdicción) o para alertar (antinomia). Sin sombras, sin radios, sin degradados. */
:root{--bg:#C3C0B9;--panel:#DDDBD5;--act:#CDCAC3;--ink:#121211;--sec:#4F4D48;--line:rgba(18,18,17,.2);--slab:#262624;--onslab:#DDDBD5;--anti:#E2231A;
 --sans:'Archivo',Arial,sans-serif;--code:ui-monospace,Consolas,monospace}
[data-theme=noche]{--bg:#1B1B1A;--panel:#232321;--act:#2F2F2C;--ink:#EAE8E3;--sec:#A29F98;--line:rgba(234,232,227,.18);--slab:#8D8A83;--onslab:#151514;--anti:#FF4A3D}
*{box-sizing:border-box;margin:0;padding:0;border-radius:0}
html,body{height:100%}
[hidden]{display:none!important}
body{background:var(--bg);color:var(--ink);font:14px/1.45 var(--sans);display:grid;grid-template-columns:minmax(0,1fr);grid-template-rows:64px 46px 1fr;height:100vh;overflow:hidden;font-variant-numeric:tabular-nums}
button,input{font:inherit;color:inherit;background:none;border:0;outline:0}
button{cursor:pointer}
:focus-visible{outline:3px solid var(--ink);outline-offset:-3px}
header{display:flex;align-items:stretch;background:var(--slab);color:var(--onslab)}
.brand{color:inherit;text-decoration:none}.brand svg{fill:currentColor;flex:none}
.brand{display:flex;align-items:center;gap:12px;padding:0 22px;font:900 26px/1 var(--sans);font-stretch:125%;letter-spacing:-.02em;border-right:3px solid var(--bg)}
.modeSw{display:flex;align-items:stretch;border-right:3px solid var(--bg)}
.modeSw button{padding:0 18px;font:800 13px var(--sans);letter-spacing:.02em;color:var(--onslab);opacity:.72;border-right:1px solid rgba(255,255,255,.16);transition:background .12s}
.modeSw button:last-child{border-right:0}
.modeSw button:hover{opacity:1;background:rgba(255,255,255,.08)}
.modeSw button.on{background:var(--panel);color:var(--ink);opacity:1}
.masPag{display:flex}.masPag a{display:flex;align-items:center;padding:0 16px;font:800 13px var(--sans);letter-spacing:.02em;color:var(--onslab);text-decoration:none;white-space:nowrap;border-right:1px solid rgba(255,255,255,.16)}
.masPag a:hover{background:rgba(255,255,255,.12)}
@media(max-width:1180px){body:has(.masPag){grid-template-rows:auto 46px 1fr}header:has(.masPag){flex-wrap:wrap;height:auto}header:has(.masPag) #theme{margin-left:auto}header:has(.masPag) .counts{display:none}header:has(.masPag) .brand,header:has(.masPag) .modeSw{min-height:56px}.masPag{order:5;flex:1 1 100%;overflow-x:auto;border-top:1px solid rgba(255,255,255,.16)}.masPag a{min-height:46px;flex:1 0 auto;justify-content:center;padding:0 12px}}
/* Lo que no cabe pasa a una segunda línea, que no se ve: nada queda cortado a la mitad */
.counts{display:flex;flex-wrap:wrap;align-content:flex-start;gap:0 22px;flex:1;height:64px;padding:0 22px;font:500 14px/64px var(--sans);white-space:nowrap;overflow:hidden}
.counts b{font:800 20px/1 var(--sans);font-stretch:110%;margin-right:5px}
.counts .x b{color:var(--anti)}
.badge{margin-left:auto;padding:4px 10px;border:1px solid currentColor;font:700 11px var(--sans);letter-spacing:.04em;text-transform:uppercase;opacity:.85}
#theme{padding:0 22px;border-left:3px solid var(--bg);font:600 13px var(--sans);color:var(--onslab);opacity:.7}#theme:hover{opacity:1}
.ctl{display:flex;background:var(--panel);border-bottom:3px solid var(--ink)}
.ctl>*{border-right:1px solid var(--line);height:43px}
#q{flex:1;min-width:120px;padding:0 18px;font:500 15px var(--sans)}
#q::placeholder{color:var(--sec)}
.seg{display:flex}.seg button{padding:0 14px;font:700 13px var(--sans);border-right:1px solid var(--line)}.seg button:last-child{border:0}
.seg button.on,.tabs button.on{background:var(--ink);color:var(--panel)}
.ctl label{display:flex;align-items:center;gap:8px;padding:0 14px;font:500 13px var(--sans);color:var(--sec)}
#date{font:600 13px var(--sans);color:var(--ink);color-scheme:light}
[data-theme=noche] #date{color-scheme:dark}
#clear{padding:0 18px;font:600 13px var(--sans);border-right:0}#clear:hover,.tools button:hover{background:var(--act)}
main{display:grid;grid-template-columns:290px 1fr 420px;min-height:0;transition:grid-template-columns .15s}
main.wide{grid-template-columns:280px 28% 1fr}
main.solo{grid-template-columns:300px 1fr}
main.solo #stage{display:none}
main.solo #ins{border-left:0;background:var(--bg)}
main.wide #ins{background:var(--bg)}
.doc-shell{width:100%;min-height:100%;background:var(--panel);display:flex;flex-direction:column}
.doc-shell>*{flex-shrink:0}
main.wide .doc-shell{max-width:860px;margin:0 auto;border-left:2px solid var(--ink);border-right:2px solid var(--ink)}
main.solo .doc-shell{max-width:1140px;margin:0 auto;border-left:2px solid var(--ink);border-right:2px solid var(--ink)}
main.solo .doc-shell.narrow{max-width:880px}
.wiki-grid{display:block}
.wiki-rail{display:none}
main.solo .wiki-grid.has-rail{display:grid;grid-template-columns:minmax(0,1fr) 275px;align-items:start}
main.solo .wiki-grid.has-rail .wiki-rail{display:block;position:sticky;top:0;max-height:calc(100vh - 116px);overflow:auto;border-left:2px solid var(--ink);background:var(--act);padding-bottom:24px}
main.solo .wiki-grid.has-rail .toc-inline{display:none}
main.solo .wiki-grid.has-rail .red-inline{display:none}
.wiki-rail .rt{padding:14px 16px 8px;font:800 11px var(--sans);text-transform:uppercase;letter-spacing:.05em;color:var(--sec);border-top:2px solid var(--ink)}
.wiki-rail .rt:first-child{border-top:0}
.wiki-rail ol{margin:0;padding:0 16px 14px 32px;font:600 12.5px/1.55 var(--sans)}
.wiki-rail ol a{color:var(--ink);text-decoration:none;cursor:pointer;display:block;padding:2px 0}
.wiki-rail ol a:hover{text-decoration:underline;text-decoration-thickness:2px}
.wiki-rail .wcard{margin:0 12px 8px;padding:8px 10px;background:var(--panel)}
.wiki-cards{display:grid;grid-template-columns:repeat(auto-fill,minmax(310px,1fr));gap:14px;padding:22px 24px 40px}
.wHomeCard{background:var(--act);border:2px solid var(--ink);padding:16px 18px;display:flex;flex-direction:column;gap:8px;cursor:pointer}
.wHomeCard:hover{background:var(--bg)}
.wHomeCard .wht{font:800 17px/1.22 var(--sans)}
.wHomeCard .whm{font:600 11.5px var(--sans);color:var(--sec);text-transform:uppercase;letter-spacing:.03em}
.wHomeCard .whc{margin:4px 0 0;padding-left:16px;font:500 12.5px/1.5 var(--sans);color:var(--ink)}
.wHomeCard .whf{margin-top:auto;padding-top:8px;border-top:1px solid var(--line);font:600 11.5px var(--sans);color:var(--sec);display:flex;justify-content:space-between;gap:8px}
aside,#ins{min-height:0;background:var(--panel);display:flex;flex-direction:column}
aside{border-right:3px solid var(--ink)}
.tabs{display:grid;grid-auto-flow:column;grid-auto-columns:auto;border-bottom:3px solid var(--ink);font:700 12px var(--sans)}
.tabs button{height:40px;border-right:1px solid var(--line);display:flex;flex-direction:column;align-items:center;justify-content:center;padding:0 4px;line-height:1.15}.tabs button:last-child{border:0}
.tabs .tc:empty{display:none}.tabs .tc{font:600 10.5px var(--sans);opacity:.65}
.tabs button.on .tc{opacity:.85}
#list{overflow:auto;flex:1}
.row{display:grid;grid-template-columns:44px 1fr;gap:12px;padding:11px 14px;border-bottom:1px solid var(--line);cursor:pointer;align-items:start}
.row:hover{background:var(--act)}.row.on{background:var(--ink);color:var(--panel)}.row.on .m{color:inherit;opacity:.7}
.jc{font:800 11px/1 var(--sans);color:#fff;text-align:center;padding:5px 0;align-self:start}
.jc.wk{background:var(--ink);color:var(--panel)}
.row.on .jc.wk{background:var(--panel);color:var(--ink)}
.t{font:600 14px/1.3 var(--sans);display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.m{font:400 12px var(--sans);color:var(--sec);margin-top:3px}
.more{padding:12px 14px;font:500 13px var(--sans);color:var(--sec)}
#stage{position:relative;min-width:0;background:var(--bg) repeating-linear-gradient(180deg,transparent 0 55px,var(--line) 55px 56px)}
#cy{position:absolute;inset:0}
#emptyBoard{position:absolute;inset:0;display:none;align-items:center;justify-content:center;pointer-events:none;z-index:1;padding:24px}
#emptyBoard.show{display:flex}
#emptyBoard .box{max-width:620px;max-height:100%;overflow:auto;padding:22px 24px;background:var(--panel);border:3px solid var(--ink);pointer-events:auto}
#emptyBoard h4{font:800 16px var(--sans);margin-bottom:8px}
#emptyBoard p{font:400 13.5px/1.5 var(--sans);color:var(--sec)}
#emptyBoard .quick{display:flex;flex-wrap:wrap;gap:6px;margin-top:14px}
#emptyBoard .quick button{padding:6px 10px;border:2px solid var(--ink);background:var(--act);font:700 12px var(--sans)}
#emptyBoard .quick button:hover{background:var(--ink);color:var(--panel)}
#scopeBar{display:none;align-items:center;background:var(--panel);border:3px solid var(--ink);min-width:0;max-width:100%}
#scopeBar.show{display:flex}
#scopeBar button{height:32px;padding:0 11px;font:700 12px var(--sans);border-right:1px solid var(--line);white-space:nowrap}
#scopeBar button:hover{background:var(--act)}
#scopeBar button.on{background:var(--ink);color:var(--panel)}
#scopeBar .st{padding:0 12px;font:700 12px var(--sans);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.stageTop{position:absolute;top:14px;left:14px;right:14px;display:flex;justify-content:space-between;align-items:flex-start;gap:8px;flex-wrap:wrap;z-index:3;pointer-events:none}
.stageTop>*{pointer-events:auto}
.tools{position:relative;display:flex;margin-left:auto;border:3px solid var(--ink);background:var(--panel);font:700 12px var(--sans)}
.tools .mas{position:absolute;top:35px;right:-3px;display:none;flex-direction:column;min-width:230px;border:3px solid var(--ink);background:var(--panel)}
.tools .mas.show{display:flex}
.tools .mas button{height:36px;text-align:left;border-right:0;border-bottom:1px solid var(--line)}.tools .mas button:last-child{border-bottom:0}
.tools button{height:32px;padding:0 10px;border-right:1px solid var(--line)}.tools button:last-child{border:0}.tools button.on{background:var(--ink);color:var(--panel)}
.legend{position:absolute;left:14px;bottom:14px;display:flex;gap:14px;padding:8px 12px;background:var(--panel);border:3px solid var(--ink);font:700 12px var(--sans);z-index:2}
.legend i{display:inline-block;width:12px;height:12px;margin-right:6px;vertical-align:-2px}
#ins{border-left:3px solid var(--ink);overflow:auto}#ins>*{flex-shrink:0}
.ih{padding:20px 24px 18px;border-bottom:3px solid var(--ink)}
.kick{font:600 13px var(--sans);color:var(--sec);margin-bottom:8px}
.ih h2{font:800 24px/1.14 var(--sans);font-stretch:96%;letter-spacing:-.015em}
.ctaRow{display:flex;border-bottom:3px solid var(--ink)}
.cta{display:flex;align-items:center;justify-content:space-between;gap:8px;width:100%;padding:11px 18px;background:var(--ink);color:var(--panel);font:700 12.5px var(--sans);text-align:left;border-right:1px solid var(--bg)}
.cta:last-child{border-right:0}
.cta:hover{opacity:.88}
.cta.sec{background:var(--act);color:var(--ink);border-right:1px solid var(--line)}
.back{display:block;width:100%;text-align:left;padding:12px 24px;border-bottom:1px solid var(--line);font:600 13px var(--sans)}.back:hover{background:var(--act)}
table.kv{width:100%;border-collapse:collapse;font:400 13px/1.45 var(--sans)}
.kv th,.kv td{padding:8px 24px 8px 0;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}
.kv th{padding-left:24px;width:34%;font-weight:500;color:var(--sec)}.kv th.j{width:auto;white-space:nowrap}
.kv td{word-break:break-word;font-weight:500}.kv a,.lk{color:var(--ink);text-decoration:underline;text-decoration-thickness:2px;text-underline-offset:3px;cursor:pointer}
.kv code,.id{font:12px var(--code)}
h3{font:800 16px var(--sans);padding:20px 24px 10px;border-top:3px solid var(--ink);display:flex;justify-content:space-between;align-items:baseline}
h3 span:last-child{font-weight:600;color:var(--sec)}
.sum{font:400 15px/1.6 var(--sans);padding:0 24px 20px}
.rel{padding:22px 24px 20px;border-bottom:3px solid var(--ink)}
.rel .end{font:800 20px/1.2 var(--sans);cursor:pointer}.rel .end:hover{text-decoration:underline}
.rel .sub{font:400 13px/1.4 var(--sans);color:var(--sec);margin-top:4px}
.rel .verb{font:800 14px var(--sans);margin:14px 0;padding:7px 12px;background:var(--ink);color:var(--panel);display:inline-block}
.nace{margin:0 24px 12px;padding:10px 14px;border-left:6px solid var(--ink);background:var(--act);font:600 14px/1.4 var(--sans);cursor:pointer}
.nace:hover{background:var(--bg)}
.nace .v{display:block;font:500 12px var(--sans);color:var(--sec);margin-bottom:3px}
.nace q{quotes:none;display:block;margin-top:6px;font:400 13.5px/1.5 var(--sans);color:var(--sec)}.nace.ext{cursor:default;border-left:6px solid var(--sec);background:none;outline:1px dashed var(--sec);outline-offset:-1px}
.quote{margin:0 24px 20px;padding:12px 16px;border-left:6px solid var(--ink);font:400 16px/1.55 var(--sans);background:var(--act)}
.quote .src{display:block;font:500 12px var(--sans);color:var(--sec);margin-bottom:6px}
.hint{font:400 14px/1.5 var(--sans);color:var(--sec);padding:0 24px 16px}
.prose{font:400 15.5px/1.7 var(--sans);padding:20px 26px 44px;max-width:100%}
main.solo .prose{padding:24px 34px 52px;font-size:16px;line-height:1.72}
main.wide .prose{padding:22px 30px 48px}
.prose p,.sum p{margin-bottom:.85em}
.prose h2{font:800 19px/1.25 var(--sans);margin:1.5em 0 .6em;padding-top:.8em;border-top:2px solid var(--ink)}
.prose h3{font:800 16px/1.3 var(--sans);margin:1.2em 0 .5em;padding:0;border:0;display:block}
.prose h4{font:800 14.5px var(--sans);margin:1.1em 0 .4em}
.prose ul,.prose ol{padding-left:1.35em;margin-bottom:.9em}
.prose li{margin-bottom:.35em}
.prose blockquote{margin:12px 0;padding:10px 14px;border-left:5px solid var(--ink);background:var(--act);font-size:14.5px}
.prose code{font:12.5px var(--code);background:var(--act);padding:1px 4px}
.prose .idlk{font:600 12px var(--code);background:var(--act);padding:1px 5px;border-bottom:2px solid var(--ink);cursor:pointer;display:inline-block}
.prose .idlk:hover{background:var(--ink);color:var(--panel)}
.prose .wlk{font-weight:700;border-bottom:2px solid var(--ink);cursor:pointer;padding:0 2px}
.prose .wlk:hover{background:var(--ink);color:var(--panel)}
.prose .wlk.miss{border-bottom-style:dashed;color:var(--sec);cursor:default}
.prose .wlk.miss:hover{background:none;color:var(--sec)}
.prose .citaBox{margin:14px 0;padding:12px 16px;border-left:5px solid var(--ink);background:var(--act)}
.prose .citaBox .ch{font:700 11.5px var(--sans);color:var(--sec);margin-bottom:6px;display:flex;justify-content:space-between;gap:8px}
.prose details.fold{margin:12px 0;border:2px solid var(--ink);background:var(--act)}
.prose details.fold summary{padding:9px 12px;font:700 13px var(--sans);cursor:pointer;list-style:none}
.prose details.fold summary::before{content:'▸ ';font-weight:800}
.prose details.fold[open] summary::before{content:'▾ '}
.prose details.fold .tblwrap{margin:0;border:0;border-top:2px solid var(--ink)}
.toc{margin:14px 24px 0;padding:12px 16px;border:2px solid var(--ink);background:var(--act)}
.toc .tt{font:800 11.5px var(--sans);text-transform:uppercase;letter-spacing:.05em;color:var(--sec);margin-bottom:8px}
.toc ol{margin:0;padding-left:18px;font:600 13px/1.6 var(--sans)}
.toc a{color:var(--ink);text-decoration:none;cursor:pointer}
.toc a:hover{text-decoration:underline;text-decoration-thickness:2px}
.wcard{margin:0 24px 10px;padding:10px 14px;border-left:5px solid var(--ink);background:var(--act);cursor:pointer}
.wcard:hover{background:var(--bg)}
.wcard.miss{cursor:default;border-left-style:dashed;opacity:.75}
.wcard .wr{font:700 11px var(--sans);text-transform:uppercase;letter-spacing:.04em;color:var(--sec);margin-bottom:3px}
.wcard .wt{font:700 14px/1.3 var(--sans)}
.wcard .wn{font:400 12.5px/1.45 var(--sans);color:var(--sec);margin-top:4px}
.navBar{display:flex;align-items:center;justify-content:space-between;border-bottom:2px solid var(--ink);background:var(--act)}
.navBar button{padding:8px 16px;font:700 12px var(--sans)}
.navBar button:hover{background:var(--ink);color:var(--panel)}
.prose .tblwrap{overflow-x:auto;margin:14px 0;border:2px solid var(--ink)}
.prose table.mdt{width:100%;border-collapse:collapse;font:400 13px/1.45 var(--sans)}
.prose table.mdt th,.prose table.mdt td{padding:7px 10px;border-bottom:1px solid var(--line);border-right:1px solid var(--line);text-align:left;vertical-align:top}
.prose table.mdt th{background:var(--ink);color:var(--panel);font-weight:700}
.sugBox{margin:14px 24px 0;border:2px solid var(--ink);background:var(--act);font:500 13px/1.45 var(--sans)}
.sugBox summary{padding:10px 14px;font-weight:700;cursor:pointer}
.sugBox .mini{padding:7px 14px;grid-template-columns:1fr}
.sugBox .mini span:last-child{white-space:normal}
.citasW{margin:28px 24px 0;border-top:3px solid var(--ink)}
.citasW summary{padding:12px 0;font:700 14px/1.4 var(--sans);cursor:pointer}
.citasW>div{padding:10px 0 4px;border-top:1px solid var(--ink);font-size:13px}
.citasW blockquote{margin:6px 0 10px;padding-left:12px;border-left:4px solid var(--ink);line-height:1.5}
.citasW p{margin:0 0 10px;font-size:13px}
details.tec{border-top:3px solid var(--ink)}
.aviYa{margin:22px 0 0;padding:12px 14px;border-left:6px solid var(--ink)}
details.avi{border-top:3px solid var(--ink);border-bottom:3px solid var(--ink);margin-top:26px}
details.avi>summary{padding:14px 24px;font:800 15px var(--sans);cursor:pointer;background:var(--act)}
details.avi form{padding:16px 24px 22px;display:grid;gap:14px;max-width:70ch}
details.avi p{margin:0;font:400 14px/1.5 var(--sans)}
details.avi label{display:grid;gap:5px;font:700 13px/1.4 var(--sans)}
details.avi label small{font-weight:400;color:var(--sec)}
details.avi select,details.avi textarea,details.avi input{font:400 15px/1.45 var(--sans);padding:9px 10px;border:2px solid var(--ink);background:var(--panel);color:var(--ink);width:100%;box-sizing:border-box;border-radius:0}
details.avi textarea{resize:vertical}
details.avi .trampa{position:absolute;left:-9999px;width:1px;height:1px}
details.avi button{justify-self:start;width:auto;border:0;cursor:pointer}
details.avi ul{margin:0;padding:0;list-style:none;display:grid;gap:6px;font:400 14px/1.45 var(--sans)}
details.avi li{padding-left:12px;border-left:6px solid var(--line)}details.avi li.falta{border-color:var(--anti)}details.avi li.bien{border-color:var(--ink)}
details.tec>summary{padding:14px 24px;font:700 13px var(--sans);cursor:pointer;color:var(--sec)}
details.tec>summary:hover{background:var(--act)}
.lead{font:500 16px/1.5 var(--sans);padding:16px 24px;border-bottom:1px solid var(--line)}
.lead b{font-weight:800}
.lead a{color:inherit;text-underline-offset:3px}
/* Portada: una pregunta escrita en grande y los temas como losas cuyo largo es su número de normas */
#home{display:none;grid-row:2/-1;overflow:auto;background:var(--bg)}
body.home #home{display:block}
body.enapp{grid-template-rows:0 46px 1fr}
body.enapp header{visibility:hidden;height:0;overflow:hidden}
body.home .ctl,body.home main{display:none}
.hq{padding:clamp(28px,6vh,72px) clamp(18px,5vw,76px) clamp(20px,3.4vh,40px);background:var(--panel);border-bottom:3px solid var(--ink)}
.hq label{display:block;font:900 clamp(30px,5vw,74px)/1 var(--sans);font-stretch:118%;letter-spacing:-.03em}
.hq input{display:block;width:100%;margin-top:.18em;padding:.06em 0 .1em;border-bottom:6px solid var(--ink);font:900 clamp(30px,5vw,74px)/1.1 var(--sans);font-stretch:118%;letter-spacing:-.03em}
.hq input::placeholder{color:var(--sec);opacity:.55}
.hq input:focus-visible{outline:0;background:var(--act)}
.hq p{margin-top:16px;max-width:70ch;font:500 15.5px/1.5 var(--sans);color:var(--sec)}
.hcols{display:grid;grid-template-columns:minmax(0,1.05fr) minmax(0,1fr);border-bottom:3px solid var(--ink)}
.hcols>section{padding:26px clamp(18px,5vw,76px) 34px}
.hcols>section+section{border-left:3px solid var(--ink);padding-left:34px}
#home h2{font:800 20px/1.2 var(--sans);margin-bottom:14px}
.hp{display:block;width:100%;padding:15px 0;border-top:2px solid var(--ink);text-align:left;font:700 clamp(17px,1.5vw,21px)/1.25 var(--sans)}
.hp:last-child{border-bottom:2px solid var(--ink)}
.hp small{display:block;margin-top:3px;font:500 13px var(--sans);color:var(--sec)}
.hp:hover{background:var(--ink);color:var(--panel);padding-left:12px}.hp:hover small{color:inherit}
.viga{display:flex;align-items:center;gap:12px;width:100%;margin-bottom:5px;text-align:left;font:700 14px var(--sans)}
.viga i{flex:none;height:34px;background:var(--slab)}
.viga span{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.viga em{font:600 13px var(--sans);color:var(--sec)}
.viga:hover i{background:var(--ink)}.viga:hover span{text-decoration:underline;text-decoration-thickness:2px;text-underline-offset:3px}
.hx{display:block;width:100%;margin-bottom:10px;padding:12px 16px;border-left:8px solid var(--anti);background:var(--panel);text-align:left;font:600 14.5px/1.4 var(--sans)}
.hx:hover{background:var(--act)}
.hx small{display:block;margin-top:4px;font:500 13px var(--sans);color:var(--sec)}
.hfoot{padding:24px clamp(18px,5vw,76px) 40px;font:500 13.5px/1.6 var(--sans);color:var(--sec);max-width:110ch}
.copia{display:flex;margin:12px 0 14px;border:3px solid var(--ink);background:var(--panel)}
.copia code{flex:1;min-width:0;padding:10px 12px;overflow:auto;white-space:nowrap;font:13px var(--code)}
.copia button{flex:none;padding:0 16px;background:var(--ink);color:var(--panel);font:700 13px var(--sans)}
.res{padding:20px clamp(18px,5vw,76px) 50px}
.res h2{margin-top:22px}
.res .row{max-width:980px;background:var(--panel);border:0;border-bottom:1px solid var(--line)}.res .row:hover{background:var(--act)}
.nota{margin:14px 24px 0;font:400 13px/1.5 var(--sans);opacity:.8}
.alertBox{margin:14px 24px 0;padding:10px 14px;border:2px solid var(--anti);background:var(--act);font:500 13px/1.45 var(--sans)}
#aq{display:block;width:calc(100% - 48px);margin:0 24px 8px;padding:8px 0;border-bottom:2px solid var(--ink);font:500 14px var(--sans)}
#aq::placeholder{color:var(--sec)}
.mini{display:grid;grid-template-columns:minmax(76px,auto) 1fr;gap:10px;padding:7px 24px;border-bottom:1px solid var(--line);font:600 13px var(--sans);cursor:pointer}
.mini:hover{background:var(--act)}
.fallo{padding:11px 24px;border-bottom:1px solid var(--line);font:600 14px/1.4 var(--sans);cursor:pointer}.fallo:hover{background:var(--act)}.fallo .v{display:block;margin-bottom:3px;font:500 12px/1.4 var(--sans);color:var(--sec)}.fallo q{display:block;margin-top:4px;quotes:none;font:400 13px/1.45 var(--sans)}
#home .lk{font:700 14px var(--sans)}.mini.rl{grid-template-columns:160px 1fr}.mini span:last-child{font-weight:400;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
#al{max-height:280px;overflow:auto}
.vs{display:grid;grid-template-columns:1fr 1fr;border-bottom:3px solid var(--ink)}
.vs>div{padding:16px 18px 18px 24px;cursor:pointer}.vs>div:first-child{border-right:3px solid var(--ink)}.vs>div:hover{background:var(--act)}
.vs .t{-webkit-line-clamp:4;margin-top:6px}.vs .p{margin-top:10px;display:inline-block;padding:3px 8px;font:800 12px var(--sans);background:var(--anti);color:#fff}
.crit{padding:0 24px 16px;font:400 13px/1.6 var(--sans);list-style:none}.crit li{border-bottom:1px solid var(--line);padding:6px 0}
@media(max-width:1180px){main,main.wide{grid-template-columns:290px 1fr;grid-template-rows:1fr 46vh}#ins{grid-column:1/-1;border-left:0;border-top:3px solid var(--ink)}main.solo{grid-template-columns:260px 1fr;grid-template-rows:1fr}main.solo #ins{grid-column:auto;border-top:0}main.solo .wiki-grid.has-rail{display:block}main.solo .wiki-grid.has-rail .wiki-rail{display:none}main.solo .wiki-grid.has-rail .toc-inline,main.solo .wiki-grid.has-rail .red-inline{display:block}body{overflow:auto;height:auto;min-height:100vh}main{height:calc(100vh - 110px + 46vh)}main.solo{height:calc(100vh - 110px)}}
@media(max-width:900px){.hcols{grid-template-columns:1fr}.hcols>section+section{border-left:0;border-top:3px solid var(--ink);padding-left:clamp(18px,5vw,76px)}}
@media(max-width:760px){.counts{display:none}.masPag{display:grid;grid-template-columns:repeat(3,auto)}.masPag a{min-height:44px;padding:0 8px;font-size:13px}body:has(#main.solo) .ctl{display:none}.brand{font-size:20px;padding:0 14px;gap:8px}.modeSw{flex:1}.modeSw button{flex:1;padding:0 8px;font-size:13px}#theme{padding:0 14px}.ctl{flex-wrap:wrap;height:auto}.ctl>*{border-bottom:1px solid var(--line)}#q{flex-basis:100%}.seg{flex:1 1 100%;overflow-x:auto}.seg button{flex:1;padding:0 8px}.ctl label{flex:1}body{display:block;overflow:auto;height:auto}header{height:56px}main,main.wide{grid-template-columns:1fr;grid-template-rows:62vh auto auto;height:auto}main:not(.solo) aside{order:3;height:60vh;border-right:0;border-top:3px solid var(--ink)}main:not(.solo) #stage{order:1}main:not(.solo) #ins{order:2}main.solo{grid-template-columns:1fr;grid-template-rows:auto auto;height:auto}main.solo aside{order:2;height:60vh;border-right:0;border-top:3px solid var(--ink)}#ins{overflow:visible}.legend{display:none}main.wide .doc-shell,main.solo .doc-shell{border-left:0;border-right:0}.wiki-cards{grid-template-columns:1fr;padding:16px}.prose,main.solo .prose{padding:18px 18px 40px}.viga i{height:28px}.tools button{padding:0 8px}.hq label,.hq input{font-size:clamp(24px,7.6vw,46px)}}
@media(max-width:480px){.brand{font-size:0;gap:0}.modeSw button{padding:0 6px}}
</style>
</head>
<body>
<header>
  __ABRE_MARCA__<svg width="24" height="24" viewBox="0 0 16 16" aria-hidden="true"><rect x="0" y="1" width="16" height="3"/><rect x="2" y="5" width="12" height="3"/><rect x="4.5" y="9" width="7" height="2.5"/><rect x="7" y="12" width="2" height="4"/></svg><span id="marca">__NOMBRE__</span>__CIERRA_MARCA__
  <div class="modeSw" id="modeSw" role="tablist" aria-label="‹Modo de trabajo¦View›"><button data-mode="inicio" class="on" role="tab">‹Buscar¦Search›</button><button data-mode="wiki" role="tab">Wiki</button><button data-mode="grafo" role="tab">‹Mapa¦Map›</button></div>
  __ENLACES__
  <div class="counts" id="counts"></div>
  <button id="theme"></button>
</header>
<div class="ctl">
  <input id="q" placeholder="‹Filtra por nombre, tema o número (tecla /)¦Filter by name, topic or number (press /)›" aria-label="‹Filtrar¦Filter›" autocomplete="off">
  <div class="seg" id="seg"></div>
  <label title="‹Muestra solo lo que regía en esa fecha¦Shows only what was in force on that date›">‹Vigente al¦In force on› <input type="date" id="date"></label>
  <button id="clear">‹Limpiar¦Clear›</button>
</div>
<div id="home"></div>
<main id="main">
  <aside><div class="tabs" id="tabs"><button data-tab="normas" class="on">‹Normas¦Laws›<span class="tc" id="tc-normas"></span></button><button data-tab="articulos">‹Artículos¦Articles›<span class="tc" id="tc-articulos"></span></button><button data-tab="antinomias" title="‹Antinomias: normas que se contradicen¦Laws that contradict each other›">‹Conflictos¦Conflicts›<span class="tc" id="tc-antinomias"></span></button><button data-tab="fallos" title="‹Jurisprudencia: cómo aplicaron las normas los tribunales y las autoridades¦Case law: how courts and authorities applied the laws›">‹Fallos¦Rulings›<span class="tc" id="tc-fallos"></span></button><button data-tab="wiki">Wiki<span class="tc" id="tc-wiki"></span></button></div><div id="list"></div></aside>
  <section id="stage">
    <div id="cy"></div>
    <div id="emptyBoard"><div class="box"><h4>‹¿Qué mapa quieres ver?¦Which map do you want to see?›</h4><p>‹Elige un tema o una página de la wiki y verás solo sus normas, ordenadas de la Constitución hacia abajo. También puedes tocar cualquier norma de la lista.¦Choose a topic or a wiki page and you will see only its laws, ordered from the Constitution down. You can also pick any law from the list.›</p><div class="quick" id="boardQuick"></div></div></div>
    <div class="stageTop">
    <div id="scopeBar">
      <button id="btnBackMap">‹← Otro mapa¦← Another map›</button>
      <button id="btnScopeAll" title="‹Mostrar solo artículos conectados o todos¦Show only connected articles or all of them›">‹Solo conectados¦Connected only›</button>
      <span class="st" id="scopeTitle"></span>
    </div>
    <div class="tools">
      <button data-a="citas" title="‹Muestra también cuando una norma solo menciona a otra¦Also shows when a law merely mentions another›">‹Ver citas¦Show citations›</button>
      <button data-a="fit">‹Ver todo¦Fit›</button>
      <button data-a="in" aria-label="‹Acercar¦Zoom in›">+</button>
      <button data-a="out" aria-label="‹Alejar¦Zoom out›">−</button>
      <button data-a="mas" aria-haspopup="true" aria-expanded="false">‹Más¦More›</button>
      <div class="mas" id="masOpc">
        <button data-a="niv" class="on" title="‹Cada norma en el piso de su nivel¦Each law on the floor of its rank›">‹Ordenar por jerarquía¦Arrange by rank›</button>
        <button data-a="cose" title="‹Agrupa por relaciones¦Groups by relations›">‹Ordenar como red¦Arrange as a network›</button>
        <button data-a="conn" title="‹Oculta normas sin relaciones visibles¦Hides laws with no visible relations›">‹Ocultar normas sueltas¦Hide unconnected laws›</button>
        <button data-a="fund" title="‹Solo de dónde nace cada norma, reglamentos y TUO¦Only the legal basis of each law, regulations and consolidated texts›">‹Solo de dónde nace cada norma¦Legal basis only›</button>
        <button data-a="board" title="‹Arma un mapa a mano con + Pizarra¦Build a map by hand with + Board›">‹Pizarra en blanco¦Blank board›</button>
        <button data-a="todo">‹Todas las normas a la vez¦Every law at once›</button>
      </div>
    </div>
    </div>
    <div class="legend" id="leyenda"></div>
  </section>
  <div id="ins"></div>
</main>
<script>
const $=s=>document.querySelector(s);
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const nz=s=>String(s??'').normalize('NFD').replace(/[\u0300-\u036f]/g,'').toLowerCase();
const css=v=>getComputedStyle(document.documentElement).getPropertyValue(v).trim();
// En inglés, `en/textos.json` pone encima de index.json los nombres, títulos y resúmenes traducidos; la ley queda en su idioma
const RAIZ='__RAIZ__',DOCS='‹¦en/›',NOMTRAD=__NOMTRAD__;
let TX=null,GLOS=[];
// Países y datos del sitio: los trae index.json; estos son los de respaldo
let PAISES=__PAISES__,SITIO=__SITIO__,NOMJ={},JRE,IDRE;
function ponerPaises(l){
  l=l.map(p=>NOMTRAD[p.codigo]?{...p,nombre:NOMTRAD[p.codigo]}:p);
  PAISES=l;NOMJ=Object.fromEntries(l.map(p=>[p.codigo,p.nombre]));
  const alt=l.map(p=>p.codigo).sort((a,b)=>b.length-a.length).join('|')||'-';
  JRE=new RegExp('^('+alt+')[-_:./]','i');
  IDRE=new RegExp('`((?:'+alt+')\\/[a-z0-9\\-]+\\/[a-z0-9\\-]+(?:\\/[a-z0-9\\-]+)?(?:@\\d{4}-\\d{2}-\\d{2})?|antinomia\\/[a-z0-9\\-]+)`','g');
  const vars=k=>l.map(p=>`--j-${p.codigo}:${p[k]}`).join(';');
  let st=document.getElementById('jcss');if(!st){st=document.createElement('style');st.id='jcss';document.head.appendChild(st)}
  st.textContent=`:root{${vars('color')}}[data-theme=noche]{${vars('color_oscuro')}}`;
}
ponerPaises(PAISES);
const jk=j=>{j=String(j||'').toLowerCase();return NOMJ[j]?j:''};
const jcol=j=>jk(j)?`var(--j-${jk(j)})`:'var(--sec)';
const corto=j=>NOMJ[j].length<=10?NOMJ[j]:j.toUpperCase();
const conNormas=()=>PAISES.map(p=>p.codigo).filter(j=>D.normas.some(n=>n.jurisdiccion===j));
const enLista=l=>l.length<2?l.join(''):l.slice(0,-1).join(', ')+' ‹y¦and› '+l[l.length-1];
function pintarPaises(){
  const js=conNormas();
  $('#seg').innerHTML='<button data-j="todas" class="on">‹Todas¦All›</button>'+js.map(j=>`<button data-j="${j}" title="${esc(NOMJ[j])}">${esc(corto(j))}</button>`).join('');
  $('#seg').style.display=js.length>1?'':'none';
  $('#leyenda').innerHTML=js.length>1?js.map(j=>`<span><i style="background:var(--j-${j})"></i>${esc(corto(j))}</span>`).join(''):'';
}
const fmt=n=>Number(n||0).toLocaleString('en-US');
const rige=x=>x.vigente_desde?(x.vigente_hasta?`‹del¦from› ${fecha(x.vigente_desde)} ‹al¦to› ${fecha(x.vigente_hasta)}`:`‹desde el¦since› ${fecha(x.vigente_desde)}`):'—';
const per=x=>`${x.vigente_desde||'—'}${x.vigente_hasta?' / '+x.vigente_hasta:''}`;
const slugOf=id=>String(id||'').replace(/\//g,'-');
const MAT=new Map(),N=new Map(),A=new Map(),X=new Map(),E=new Map(),ART=new Map(),INTRA=new Map(),G=new Map(),W=new Map(),WFULL=new Map(),J=new Map();
const LOADED=new Set(),LOADING=new Map(),WLOADING=new Map();
if(new URLSearchParams(location.search).has('app'))document.body.classList.add('enapp');
let D,cy;
const HIST=[];
const S0=()=>({mode:'inicio',tab:'normas',j:'todas',q:'',date:'',sel:null,scope:null,scopeAll:false,board:new Set(),boardLabel:'',foco:null,citas:false,onlyConn:false,onlyFund:false,wide:false,solo:true});
let S=S0();
const MESES=‹['ene','feb','mar','abr','may','jun','jul','ago','set','oct','nov','dic']¦['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec']›;
const fecha=d=>{const m=String(d||'').match(/^(\d{4})-(\d\d)-(\d\d)/);return m?`${+m[3]} ${MESES[+m[2]-1]} ${m[1]}`:''};
const RELWIKI={relacionada:'‹Relacionada¦Related›',subtema:'‹Subtema¦Subtopic›',marco_general:'‹Marco general¦General framework›',contrasta_con:'‹Contrasta con¦Contrasts with›',complementa:'‹Complementa¦Complements›'};
const AB={decreto:'DEC',ley:'LEY',resolucion:'RES',legislativo:'LEG',supremo:'SUP',circular:'CIRC',codigo:'COD',constitucion:'CONST',const:'CONST',reglamento:'REG',acuerdo:'ACU',externa:'EXT',organica:'ORG',estatutaria:'EST',ds:'DS',dl:'DL',dley:'DLEY',ncg:'NCG',res:'RES',sbs:'SBS',smv:'SMV',conasev:'CONASEV',mou:'MOU',de:'',del:'',la:'',el:'',y:''};
function short(id,j){
  const m=String(id).match(JRE),J=(jk(j)||(m?m[1]:'')).toUpperCase();
  const a=[],n=[];String(id).slice(m?m[0].length:0).split(/[-_.\s/]+/).filter(Boolean).forEach(x=>{const k=nz(x);if(/\d/.test(x))n.push(x.toUpperCase());else if(k in AB){AB[k]&&a.push(AB[k])}else a.push(x.slice(0,4).toUpperCase())});
  return(J+' · '+[a.slice(0,2).join(' '),n.join('-')].filter(Boolean).join(' ')).slice(0,30);
}
const TIPOS={
 REMITE_A:['‹remite a¦refers to›','‹La disposición de origen envía expresamente a la de destino para completar su regulación.¦The source provision expressly sends the reader to the target to complete its rules.›'],
 APLICA_SUPLETORIAMENTE:['‹se aplica supletoriamente a¦fills the gaps in›','‹La disposición de origen rige en todo lo que la de destino no regula expresamente.¦The source provision governs whatever the target does not expressly regulate.›'],
 EXCEPCIONA:['‹establece una excepción a¦sets an exception to›','‹La disposición de origen excluye ciertos supuestos de la regla de destino.¦The source provision takes certain cases out of the target rule.›'],
 DESARROLLA:['‹desarrolla¦develops›','‹La disposición de origen concreta o detalla lo que establece la de destino.¦The source provision spells out in detail what the target establishes.›'],
 SE_FUNDAMENTA_EN:['‹se dicta al amparo de¦is issued under›','‹De dónde nace la norma de origen: invoca en su encabezado a la de destino como fundamento.¦Where the source law gets its authority: its preamble cites the target as its legal basis.›'],
 REGLAMENTA:['‹reglamenta¦implements›','‹Norma reglamentaria que desarrolla la ley de destino por mandato o habilitación de esta.¦A regulation that develops the target law because that law orders or allows it.›'],
 MODIFICA:['‹modifica¦amends›','‹La norma de origen cambió el texto de la de destino.¦The source law changed the text of the target.›'],
 DEROGA_EXPRESAMENTE:['‹deroga expresamente¦expressly repeals›','‹La norma de origen dejó sin efecto, de forma expresa, a la de destino.¦The source law expressly ended the effect of the target.›'],
 DEROGA_TACITAMENTE:['‹deroga tácitamente¦impliedly repeals›','‹La norma de origen es incompatible con la de destino o regula íntegramente su materia.¦The source law is incompatible with the target or regulates its whole subject.›'],
 SISTEMATIZA_TUO:['‹sistematiza (TUO)¦consolidates›','‹Texto Único Ordenado: compila en un solo texto la ley de destino con sus modificaciones.¦Consolidated text (TUO): gathers the target law and its amendments in one document.›'],
 CONTINUA_EN:['‹continúa en¦continues in›','‹La norma de origen fue reemplazada íntegramente; esta disposición sigue regulada en la de destino.¦The source law was replaced in full; this provision is now found in the target.›'],
 RENUMERADO_COMO:['‹fue renumerado como¦was renumbered as›','‹La misma disposición cambió de número en un nuevo texto ordenado.¦The same provision got a new number in a new consolidated text.›'],
 EQUIVALENTE_FUNCIONAL:['‹equivale funcionalmente a¦plays the same role as›','‹Cumple la misma función en otra jurisdicción.¦It does the same job in another jurisdiction.›'],
 ARMONIZA_CON:['‹armoniza con¦is harmonised with›','‹Ambas normas adoptan reglas compatibles por un compromiso de integración.¦Both laws adopt compatible rules because of an integration commitment.›'],
 IMPLEMENTA_ACUERDO:['‹implementa¦carries out›','‹La norma ejecuta un acuerdo o compromiso internacional o regional.¦The law carries out an international or regional agreement.›'],
 INCORPORA:['‹incorpora¦adds›','‹La norma de origen añadió la disposición de destino.¦The source law added the target provision.›'],
 DECLARA_INCONSTITUCIONAL:['‹declara inconstitucional¦declares unconstitutional›','‹Sentencia que expulsa la disposición de destino del ordenamiento.¦A judgment that strikes the target provision from the legal system.›'],
 INTERPRETA:['‹interpreta¦interprets›','‹Fija el sentido en que debe entenderse la disposición de destino.¦Sets how the target provision must be understood.›'],
 FIJA_PRECEDENTE:['‹fija precedente sobre¦sets a precedent on›','‹La sentencia establece una regla vinculante sobre la disposición de destino.¦The judgment lays down a binding rule on the target provision.›'],
 DEFINE_TERMINO:['‹define un término de¦defines a term used in›','‹La disposición de origen define un término que emplea la de destino.¦The source provision defines a term the target uses.›'],
 MODULA_APLICACION:['‹modula la aplicación de¦conditions the application of›','‹Condiciona cuándo o cómo se aplica la disposición de destino (vigencia, suspensión, régimen transitorio).¦Sets when or how the target provision applies (entry into force, suspension, transitional rules).›'],
 DELIMITA_AMBITO:['‹delimita el ámbito de¦sets the scope of›','‹Precisa a quiénes o a qué supuestos se aplica la disposición de destino.¦Says to whom or to which cases the target provision applies.›'],
 ENCARGA_REGLAMENTACION:['‹encarga reglamentar¦orders regulations on›','‹Ordena dictar normas reglamentarias sobre la materia de destino.¦Orders regulations to be issued on the target subject.›'],
 CITA:['‹cita¦mentions›','‹Menciona la disposición de destino sin establecer una relación normativa más fuerte.¦Mentions the target provision without creating a stronger legal relation.›'],
 REITERA:['‹reitera¦repeats›','‹Repite el criterio de la de destino.¦Repeats the criterion of the target.›'],
 APARTA_PRECEDENTE:['‹se aparta de¦departs from›','‹Se aparta del criterio fijado en la de destino.¦Departs from the criterion set in the target.›'],
 CONDICIONA_INTERPRETACION:['‹condiciona la interpretación de¦limits the interpretation of›','‹Declara que la disposición de destino solo es válida entendida en cierto sentido.¦Declares the target provision valid only if understood in a certain way.›'],
 INAPLICA_CONTROL_DIFUSO:['‹inaplica (control difuso)¦sets aside (judicial review)›','‹Un juez dejó de aplicar la disposición de destino en un caso concreto.¦A judge declined to apply the target provision in a specific case.›'],
 ANTINOMIA:['‹antinomia con¦conflicts with›','‹Conflicto normativo entre ambas disposiciones.¦The two provisions contradict each other.›']};
const verbo=t=>(TIPOS[String(t||'').toUpperCase()]||[String(t||'').toLowerCase().replace(/_/g,' ')])[0];
const CONF={verificado_humano:'‹Verificada por una persona¦Checked by a person›',parser:'‹Detectada automáticamente desde el texto oficial (sin revisión humana)¦Detected automatically from the official text (no human review)›',llm:'‹Propuesta por un agente de IA (pendiente de revisión humana)¦Proposed by an AI agent (awaiting human review)›'};
const DISP={dte:'‹disposición transitoria especial¦special transitional provision›',dcft:'‹disposición complementaria, transitoria y final¦complementary, transitional and final provision›',df:'‹disposición final¦final provision›',dcf:'‹disposición complementaria final¦complementary final provision›',dt:'‹disposición transitoria¦transitional provision›',dct:'‹disposición complementaria transitoria¦complementary transitional provision›',dft:'‹disposición final y transitoria¦final and transitional provision›',dcm:'‹disposición complementaria modificatoria¦complementary amending provision›',dcd:'‹disposición complementaria derogatoria¦complementary repealing provision›'};
const an=x=>{x=String(x??'');if(x==='unico')return'‹artículo único¦sole article›';const d=x.match(/^([a-z]+)-(\d+|u)$/);if(d&&DISP[d[1]])return DISP[d[1]]+(d[2]==='u'?'':' '+d[2]);return/^\d|^[IVXLCDM]+\b|^[ÚU]nico/.test(x)?'art. '+x:x};
const AN=x=>{const t=an(x);return t[0].toUpperCase()+t.slice(1)};
const nm=id=>{const n=N.get(id);return n?(n.nombre_corto||n.titulo||id):id};
const lbl=id=>{const a=A.get(id);if(a)return `${nm(a.norma_id)}, ${an(a.numero_articulo)}`;if(N.has(id))return nm(id);const m=String(id||'').match(/^(.*)\/art\/([^@]+)@/);return m?`${nm(m[1])}, ${an(m[2])}`:String(id||'')};
const live=x=>!S.date||((!x.vigente_desde||x.vigente_desde<=S.date)&&(!x.vigente_hasta||x.vigente_hasta>=S.date));
const pass=(x,j,txt)=>(S.j==='todas'||jk(j)===S.j)&&live(x)&&(!S.q||nz(txt).includes(S.q));
const normOf=id=>N.has(id)?id:(A.get(id)?.norma_id||(String(id||'').includes('/art/')?String(id).split('/art/')[0]:id));
function inlineMd(s){
  let h=esc(s);
  // Enlaces entre wikis: [[wiki/slug|Etiqueta]] o [[wiki/slug]]
  h=h.replace(/\[\[wiki\/([a-z0-9\-]+)(?:\|([^\]]+))?\]\]/g,(_,slug,label)=>{
    const w=W.get(slug), txt=label||(w?w.titulo:slug.replace(/-/g,' '));
    return w?`<span class="wlk" data-t="w" data-id="${slug}">${txt}</span>`:`<span class="wlk miss" title="‹Página wiki aún no creada¦This wiki page does not exist yet›">${txt}</span>`;
  });
  // Wikilinks internos del vault hacia normas/artículos -> mostrar solo la etiqueta limpia
  h=h.replace(/\[\[[^\]|]+\|([^\]]+)\]\]/g,'$1').replace(/\[\[([^\]]+)\]\]/g,'$1');
  // IDs canónicos entre backticks -> enlaces clickeables (wiki, antinomia, artículo o norma)
  h=h.replace(/`wiki\/([a-z0-9\-]+)`/g,(_,slug)=>{
    const w=W.get(slug);
    return w?`<span class="idlk" data-t="w" data-id="${slug}">wiki/${slug}</span>`:`<code>wiki/${slug}</code>`;
  });
  h=h.replace(IDRE,(m,id)=>{
    const t=id.startsWith('antinomia/')?'x':(id.includes('/art/')?'a':(id.includes('/jur/')?'j':'n'));
    return`<span class="idlk" data-t="${t}" data-id="${id}">${id}</span>`;
  });
  h=h.replace(/`([^`\n]+)`/g,'<code>$1</code>');
  h=h.replace(/\*\*(.+?)\*\*/g,'<b>$1</b>');
  h=h.replace(/(^|[^*])\*([^*\n]+)\*/g,'$1<i>$2</i>');
  return h;
}
function md(raw,opts={}){
  let s=String(raw||'').replace(/<!--[\s\S]*?-->/g,'');
  const lines=s.split(/\r?\n/);
  const toc=[];
  let out='',i=0,curH2='';
  while(i<lines.length){
    const ln=lines[i];
    if(!ln.trim()){i++;continue}
    // Tabla Markdown
    if(ln.trim().startsWith('|')&&i+1<lines.length&&/^\s*\|?[\s:|-]+\|[\s:|-]*$/.test(lines[i+1])){
      const splitRow=r=>r.trim().replace(/^\|/,'').replace(/\|$/,'').split('|').map(c=>c.trim());
      const head=splitRow(ln); i+=2;
      const rows=[];
      while(i<lines.length&&lines[i].trim().startsWith('|')){rows.push(splitRow(lines[i]));i++}
      const tbl='<div class="tblwrap"><table class="mdt"><thead><tr>'+head.map(c=>`<th>${inlineMd(c)}</th>`).join('')+'</tr></thead><tbody>'+rows.map(r=>'<tr>'+r.map(c=>`<td>${inlineMd(c)}</td>`).join('')+'</tr>').join('')+'</tbody></table></div>';
      if(opts.foldEvol&&/‹evoluci[oó]n¦how the law has changed›/i.test(curH2)&&rows.length>8){
        out+=`<details class="fold"><summary>‹Ver cronología completa¦See the full timeline› (${rows.length} ‹hitos¦entries›)</summary>${tbl}</details>`;
      }else out+=tbl;
      continue;
    }
    const hm=ln.match(/^(#{1,4})\s+(.*)/);
    if(hm){
      const lvl=hm[1].length;
      if(lvl===1){i++;continue}
      const txt=hm[2].replace(/_/g,' ').trim();
      const tag=lvl===2?'h2':(lvl===3?'h3':'h4');
      if(lvl===2){
        curH2=txt;
        const hid='sec-'+toc.length;
        toc.push({id:hid,title:txt});
        out+=`<h2 id="${hid}">${inlineMd(txt)}</h2>`;
      }else out+=`<${tag}>${inlineMd(txt)}</${tag}>`;
      i++;continue;
    }
    // Cita oficial verificada: > [!cita] <id>
    const cm=ln.match(/^\s*>\s*\[!cita\]\s*(\S+)\s*$/i);
    if(cm){
      const cid=cm[1]; i++;
      const ql=[];
      while(i<lines.length&&lines[i].trim().startsWith('>')){ql.push(lines[i].replace(/^\s*>\s?/,''));i++}
      const t=cid.includes('/art/')?'a':'n';
      out+=`<div class="citaBox"><div class="ch"><span>‹Cita oficial verificada¦Checked against the official text›</span><span class="idlk" data-t="${t}" data-id="${esc(cid)}">${esc(cid)}</span></div><div>${ql.map(inlineMd).join('<br>')}</div></div>`;
      continue;
    }
    if(ln.trim().startsWith('>')){
      const ql=[];
      while(i<lines.length&&lines[i].trim().startsWith('>')){ql.push(lines[i].replace(/^\s*>\s?/,''));i++}
      out+='<blockquote>'+ql.map(inlineMd).join('<br>')+'</blockquote>';continue;
    }
    if(/^\s*[-*]\s+/.test(ln)){
      const it=[];
      while(i<lines.length&&/^\s*[-*]\s+/.test(lines[i])){it.push(lines[i].replace(/^\s*[-*]\s+/,''));i++}
      out+='<ul>'+it.map(x=>`<li>${inlineMd(x)}</li>`).join('')+'</ul>';continue;
    }
    if(/^\s*\d+\.\s+/.test(ln)){
      const it=[];
      while(i<lines.length&&/^\s*\d+\.\s+/.test(lines[i])){it.push(lines[i].match(/^\s*(\d+)\.\s+(.*)/).slice(1));i++}
      // El número es parte del texto legal: se muestra el que trae, no el que contaría la lista
      out+='<ol>'+it.map(([k,x])=>`<li value="${+k}">${inlineMd(x)}</li>`).join('')+'</ol>';continue;
    }
    const pl=[];
    while(i<lines.length&&lines[i].trim()&&!/^(#{1,4}\s|\s*[-*]\s|\s*\d+\.\s|\s*>|\s*\|)/.test(lines[i])){pl.push(lines[i]);i++}
    out+='<p>'+pl.map(inlineMd).join('<br>')+'</p>';
  }
  return opts.withToc?{html:out,toc}:out;
}
async function loadNorma(nid){
  if(!nid||!N.has(nid))return null;
  if(LOADED.has(nid)||!D.partitioned)return{articulos:ART.get(nid)||[],aristas_intra:INTRA.get(nid)||[]};
  if(LOADING.has(nid))return LOADING.get(nid);
  const p=fetch(RAIZ+'normas/'+slugOf(nid)+'.json').then(r=>{
    if(!r.ok)throw new Error('HTTP '+r.status);
    return r.json();
  }).then(b=>{
    const arts=b.articulos||[], intra=b.aristas_intra||[];
    ART.set(nid,arts);
    INTRA.set(nid,intra);
    arts.forEach(a=>{if(!A.has(a.id)){A.set(a.id,a);D.articulos.push(a)}});
    intra.forEach(e=>{if(!E.has(e.id))E.set(e.id,e)});
    LOADED.add(nid);
    LOADING.delete(nid);
    return b;
  }).catch(err=>{LOADING.delete(nid);throw err});
  LOADING.set(nid,p);
  return p;
}
async function loadWiki(slug){
  if(WFULL.has(slug))return WFULL.get(slug);
  if(WLOADING.has(slug))return WLOADING.get(slug);
  const p=fetch(RAIZ+DOCS+'wiki/'+encodeURIComponent(slug)+'.json').then(r=>{
    if(!r.ok)throw new Error('HTTP '+r.status);
    return r.json();
  }).then(w=>{WFULL.set(slug,w);WLOADING.delete(slug);return w}).catch(err=>{WLOADING.delete(slug);throw err});
  WLOADING.set(slug,p);
  return p;
}
function style(){
  const c={ink:css('--ink'),bg:css('--bg'),sec:css('--sec'),anti:css('--anti'),slab:css('--slab'),onslab:css('--onslab')};PAISES.forEach(p=>c['j-'+p.codigo]=css('--j-'+p.codigo));
  const lblSt={label:'data(verbo)','font-family':'Archivo','font-weight':700,'font-size':10,color:c.ink,'text-background-color':c.bg,'text-background-opacity':1,'text-background-padding':3,'text-rotation':'autorotate',opacity:1};
  return[
    {selector:'node',style:{width:22,height:22,shape:'rectangle','background-color':e=>c['j-'+e.data('j')]||c.sec,'border-width':2,'border-color':c.ink,label:'data(label)','font-family':'Archivo','font-weight':600,'font-size':13,'min-zoomed-font-size':7,color:c.ink,'text-valign':'bottom','text-margin-y':6,'text-wrap':'wrap','text-max-width':170,'text-background-color':c.bg,'text-background-opacity':.92,'text-background-padding':2,'text-background-shape':'rectangle','overlay-opacity':0}},
    {selector:'node.art',style:{width:20,height:20,'font-size':15,'text-max-width':150}},
    {selector:'node.extnorm',style:{width:28,height:28,shape:'diamond','border-width':3,'font-weight':800,'font-size':15}},
    {selector:'edge',style:{width:1.3,'line-color':c.sec,'target-arrow-color':c.sec,'target-arrow-shape':'triangle','arrow-scale':.8,'curve-style':'bezier',label:'',opacity:.7,'overlay-opacity':0}},
    {selector:'edge.deriva',style:{width:3,'line-color':c.ink,'target-arrow-color':c.ink,opacity:.85}},
    {selector:'edge.anti',style:{'line-color':c.anti,'target-arrow-shape':'none','line-style':'dashed','line-dash-pattern':[8,4],width:3,opacity:1}},
    {selector:'edge.excep',style:{'line-color':c.anti,'target-arrow-color':c.anti,width:2.4,opacity:.95}},
    {selector:'edge.show,edge.hl,edge:selected',style:lblSt},
    {selector:'node.focus',style:{width:30,height:30,'border-width':4,'font-weight':800,'font-size':13}},
    {selector:'.faded',style:{opacity:.13}},
    {selector:'.off',style:{display:'none'}},
    {selector:'node.slab',style:{shape:'rectangle','background-color':c.slab,'border-width':0,width:'data(w)',height:14,label:'data(label)','font-family':'Archivo','font-weight':800,'font-size':17,color:c.ink,'text-valign':'top','text-halign':'center','text-margin-y':-5,'text-wrap':'none','text-background-opacity':1,'text-background-color':c.bg,'text-background-padding':3,events:'no'}},
    {selector:'node.slab.hide',style:{display:'none'}}
  ];
}
const COSE={name:'cose',animate:false,randomize:true,nodeRepulsion:()=>60000,idealEdgeLength:()=>230,edgeElasticity:()=>140,gravity:.12,padding:50,nodeOverlap:60,componentSpacing:180,numIter:2500};
const COSE_ART={name:'cose',animate:false,randomize:true,nodeRepulsion:()=>18000,idealEdgeLength:()=>110,edgeElasticity:()=>100,gravity:.25,padding:40,nodeOverlap:24,componentSpacing:60,numIter:1200};
const setLayoutBtn=a=>{document.querySelectorAll('.tools button[data-a="niv"],.tools button[data-a="cose"]').forEach(b=>b.classList.toggle('on',b.dataset.a===a))};
const syncToolToggles=()=>{
  document.querySelector('.tools button[data-a="citas"]')?.classList.toggle('on',S.citas);
  document.querySelector('.tools button[data-a="conn"]')?.classList.toggle('on',S.onlyConn);
  document.querySelector('.tools button[data-a="fund"]')?.classList.toggle('on',S.onlyFund);
};
const run=l=>{cy.nodes('.slab').addClass('hide');const vis=enMapa().union(aristasEnMapa());if(vis.nonempty())vis.layout(l).run();setLayoutBtn('cose')};
const NIVELES=[['SUPRANACIONAL','‹Derecho comunitario¦Community law›'],['CONSTITUCIONAL','‹Constitución¦Constitution›'],['LEGAL','‹Rango de ley (incluye TUO)¦Statutes (including consolidated texts)›'],['REGLAMENTARIO','‹Reglamentos¦Regulations›'],['ADMINISTRATIVO','‹Resoluciones de reguladores¦Decisions of regulators›'],['INTEGRACION','‹Acuerdos de integración¦Integration agreements›']];
function niveles(){
  if(S.scope){gridArticulos();return}
  const vis=enMapa(),piso=new Map(),DX=205,DY=104,COL=Math.max(2,Math.min(vis.length>60?12:7,Math.floor((cy.width()-24)/(vis.length>60?70:DX*.82))));
  vis.forEach(n=>{const k=N.get(n.id())?.nivel||'ADMINISTRATIVO';(piso.get(k)||piso.set(k,[]).get(k)).push(n)});
  const pos={};let y=0;
  NIVELES.forEach(([k,t])=>{const f=piso.get(k),slab=cy.$id('slab:'+k);slab.toggleClass('hide',!f);if(!f)return;
    f.sort((a,b)=>(a.data('j')+a.id()).localeCompare(b.data('j')+b.id()));
    const filas=Math.ceil(f.length/COL),ancho=Math.min(COL,f.length);
    pos['slab:'+k]={x:0,y};slab.data({w:ancho*DX+60,label:t+' · '+f.length});
    f.forEach((n,i)=>{const r=Math.floor(i/COL),c=i%COL,enFila=Math.min(COL,f.length-r*COL);pos[n.id()]={x:DX*(c-(enFila-1)/2),y:y+44+r*DY}});
    y+=44+filas*DY+62});
  const toLayout=enMapa().union(cy.nodes('.slab').not('.hide'));
  if(toLayout.nonempty())toLayout.layout({name:'preset',positions:n=>pos[n.id()]||n.position(),fit:true,padding:36}).run();
  encuadrar(toLayout);
  setLayoutBtn('niv');
}
// Un mapa que no se puede leer no sirve: si no cabe a tamaño legible, se muestra desde arriba y se recorre arrastrando
function encuadrar(els){
  if(S.board===null&&!S.foco||els.empty())return;
  const z=Math.max(.82,Math.min(1.05,cy.zoom()));
  const bb=els.boundingBox();cy.zoom(z);
  const cabe=bb.h*z<=cy.height()-170;
  cy.pan({x:cy.width()/2-(bb.x1+bb.w/2)*z,y:cabe?cy.height()/2-(bb.y1+bb.h/2)*z+30:116-bb.y1*z});
}
function gridArticulos(){
  const arts=cy.nodes('.art').not('.off'), exts=cy.nodes('.extnorm').not('.off'), COL=8, DX=140, DY=85, pos={};
  arts.forEach((n,i)=>{const r=Math.floor(i/COL),c=i%COL;pos[n.id()]={x:c*DX,y:r*DY}});
  exts.forEach((n,i)=>{pos[n.id()]={x:COL*DX+140,y:i*95}});
  const vis=enMapa();
  if(vis.nonempty())vis.layout({name:'preset',positions:n=>pos[n.id()]||n.position(),fit:true,padding:36}).run();
  setLayoutBtn('niv');
}
// Normas en pantalla. No se usa `:visible`: cytoscape lo recalcula un cuadro después de cambiar clases
const enMapa=()=>cy.nodes().not('.slab').not('.off');
const aristasEnMapa=()=>cy.edges().not('.off').filter(e=>!e.source().hasClass('off')&&!e.target().hasClass('off'));
function reset(){if(cy)cy.elements().not('.slab').removeClass('faded hl focus show')}
function ego(n){reset();cy.elements().not('.slab').addClass('faded');const v=n.closedNeighborhood();v.removeClass('faded');(v.edges().not('.off').length<=8?v:v.nodes()).addClass('hl');n.addClass('focus')}
const nl=n=>{const c=(n.nombre_corto||'').replace(/\s*\(.*?\)\s*/g,' ').trim();return c?(c.length>44?c.slice(0,43)+'…':c):short(n.id,n.jurisdiccion)};
function buildMacroElements(){
  G.clear();
  const els=D.normas.map(n=>({data:{id:n.id,label:nl(n),j:jk(n.jurisdiccion),kind:'n'}}));
  const grp=new Map();
  D.aristas.forEach(e=>{const s=normOf(e.origen_id),t=normOf(e.destino_id);if(!(N.has(s)&&N.has(t)&&s!==t))return;const k=s+'|'+t+'|'+e.tipo;(grp.get(k)||grp.set(k,{s,t,tipo:e.tipo,ids:[]}).get(k)).ids.push(e.id)});
  grp.forEach((g,k)=>{const n=g.ids.length;if(n>1)G.set('g:'+k,g);const T=String(g.tipo||'').toUpperCase();els.push({data:{id:n>1?'g:'+k:'e:'+g.ids[0],source:g.s,target:g.t,tipo:T,verbo:verbo(g.tipo)+(n>1?' ×'+n:''),ref:n>1?'g:'+k:g.ids[0],n},classes:DERIVA.includes(T)?'deriva':'',style:n>1&&!DERIVA.includes(T)?{width:Math.min(1.3+Math.log2(n),5)}:{}})});
  D.antinomias.forEach(a=>{const s=normOf(a.norma_a_id),t=normOf(a.norma_b_id);if(N.has(s)&&N.has(t)&&s!==t)els.push({data:{id:'x:'+a.id,source:s,target:t,tipo:'ANTINOMIA',verbo:'‹antinomia¦conflict›',ref:a.id},classes:'anti'})});
  NIVELES.forEach(([k,t])=>els.push({data:{id:'slab:'+k,label:t,w:100},classes:'slab hide',selectable:false,grabbable:false}));
  return els;
}
function mountCy(els){
  if(cy)cy.destroy();
  cy=cytoscape({container:$('#cy'),elements:els,style:style(),layout:{name:'preset'},minZoom:.15,maxZoom:3.2,wheelSensitivity:.25});
  cy.on('tap','node',e=>{
    if(e.target.hasClass('slab'))return;
    const kind=e.target.data('kind')||'n';
    if(kind==='a')open('a',e.target.id());
    else if(kind==='extnorm')enterNormaGraph(e.target.id());
    else open('n',e.target.id());
  });
  cy.on('tap','edge',e=>{const d=e.target.data();open(e.target.hasClass('anti')?'x':(G.has(d.ref)?'g':'e'),d.ref)});
  cy.on('tap',e=>{if(e.target===cy){reset();S.sel=null;cy.$(':selected').unselect();if(S.scope)showNorma(N.get(S.scope));else if(S.foco)volverMapa();else summary();renderList()}});
  cy.on('mouseover','node',e=>e.target.connectedEdges().addClass('show'));
  cy.on('mouseover','edge',e=>e.target.addClass('show'));
  cy.on('mouseout','node,edge',()=>cy.edges().removeClass('show'));
}
function initGraph(){mountCy(buildMacroElements())}
function updateScopeBar(){
  const sb=$('#scopeBar'), eb=$('#emptyBoard');
  if(S.scope){
    sb.classList.add('show');$('#btnScopeAll').style.display='';eb.classList.remove('show');
    return;
  }
  if(S.foco){
    sb.classList.add('show');$('#btnScopeAll').style.display='none';eb.classList.remove('show');
    const k=enMapa().length-1;
    $('#scopeTitle').textContent=nl(N.get(S.foco))+' · '+(k===1?'‹1 norma vinculada¦1 related law›':k+' ‹normas vinculadas¦related laws›');
    return;
  }
  if(S.board===null){
    sb.classList.add('show');$('#btnScopeAll').style.display='none';eb.classList.remove('show');
    $('#scopeTitle').textContent='‹Todas¦All› · '+enMapa().length+' ‹normas¦laws›';
    return;
  }
  const empty=S.board.size===0;
  eb.classList.toggle('show',empty);
  if(!empty){
    sb.classList.add('show');$('#btnScopeAll').style.display='none';
    $('#scopeTitle').textContent=(S.boardLabel||'‹Tu pizarra¦Your board›')+' · '+S.board.size+(S.board.size===1?' ‹norma¦law›':' ‹normas¦laws›');
    return;
  }
  const bq=$('#boardQuick');
  bq.innerHTML=temas().slice(0,10).map(t=>`<button data-qt="${esc(t.id)}">${esc(t.nombre)} · ${t.normas.length}</button>`).join('')
    +(D.wikis||[]).map(w=>`<button data-quick-wiki="${esc(w.slug)}">Wiki: ${esc(sinPais(w.titulo))}</button>`).join('');
  bq.onclick=e=>{
    const wb=e.target.closest('[data-quick-wiki]'),tb=e.target.closest('[data-qt]');
    if(wb){const w=W.get(wb.dataset.quickWiki);if(w){enterBoard(w.dependencias_normas||[],sinPais(w.titulo));open('w',w.slug)}}
    else if(tb)mapaTema(tb.dataset.qt);
  };
  sb.classList.remove('show');
}
async function enterNormaGraph(nid){
  const n=N.get(nid);if(!n)return;
  S.foco=null;syncToolToggles();
  $('#scopeBar').classList.add('show');$('#btnScopeAll').style.display='';$('#emptyBoard').classList.remove('show');
  $('#scopeTitle').textContent='‹Cargando grafo de¦Loading the graph of› '+nm(nid)+'…';
  try{await loadNorma(nid)}catch(err){$('#scopeTitle').textContent='‹Error cargando¦Could not load› '+nm(nid);return}
  S.scope=nid;
  setWide(false);
  renderNormaGraph(nid);
  showNorma(n);
  renderList();
}
function renderNormaGraph(nid){
  const n=N.get(nid), arts=(ART.get(nid)||[]).filter(a=>live(a));
  const byNum=new Map();
  arts.forEach(a=>{const prev=byNum.get(a.numero_articulo);if(!prev||(!a.vigente_hasta&&prev.vigente_hasta)||(String(a.vigente_desde||'')>String(prev.vigente_desde||'')))byNum.set(a.numero_articulo,a)});
  const chosen=Array.from(byNum.values()), chosenIds=new Set(chosen.map(a=>a.id));
  const intra=(INTRA.get(nid)||[]).filter(e=>chosenIds.has(e.origen_id)&&chosenIds.has(e.destino_id)&&e.origen_id!==e.destino_id);
  const connected=new Set();
  intra.forEach(e=>{connected.add(e.origen_id);connected.add(e.destino_id)});
  const extEdges=D.aristas.filter(e=>{const s=normOf(e.origen_id),t=normOf(e.destino_id);return(s===nid&&t!==nid&&N.has(t))||(t===nid&&s!==nid&&N.has(s))});
  extEdges.forEach(e=>{if(chosenIds.has(e.origen_id))connected.add(e.origen_id);if(chosenIds.has(e.destino_id))connected.add(e.destino_id)});
  let showArts=(!S.scopeAll&&connected.size>5)?chosen.filter(a=>connected.has(a.id)):chosen;
  if(showArts.length>220)showArts=showArts.slice(0,220);
  const visIds=new Set(showArts.map(a=>a.id));
  const els=[];
  showArts.forEach(a=>els.push({data:{id:a.id,label:AN(a.numero_articulo),j:jk(a.jurisdiccion||n.jurisdiccion),kind:'a'},classes:'art'}));
  intra.forEach(e=>{
    if(!visIds.has(e.origen_id)||!visIds.has(e.destino_id))return;
    const T=String(e.tipo||'').toUpperCase();
    els.push({data:{id:'e:'+e.id,source:e.origen_id,target:e.destino_id,tipo:T,verbo:verbo(T),ref:e.id},classes:T==='EXCEPCIONA'?'excep':(T==='MODULA_APLICACION'?'deriva':'')});
  });
  const vecinos=new Set();
  extEdges.forEach(e=>{
    const s=normOf(e.origen_id),t=normOf(e.destino_id),otro=s===nid?t:s;
    const artLocal=s===nid?e.origen_id:e.destino_id;
    if(!visIds.has(artLocal))return;
    if(!vecinos.has(otro)){vecinos.add(otro);const vn=N.get(otro);els.push({data:{id:otro,label:nl(vn),j:jk(vn.jurisdiccion),kind:'extnorm'},classes:'extnorm'})}
    const T=String(e.tipo||'').toUpperCase();
    els.push({data:{id:'e:'+e.id,source:s===nid?artLocal:otro,target:s===nid?otro:artLocal,tipo:T,verbo:verbo(T),ref:e.id},classes:DERIVA.includes(T)?'deriva':''});
  });
  $('#scopeBar').classList.add('show');$('#btnScopeAll').style.display='';
  $('#btnScopeAll').textContent=S.scopeAll?'‹Solo los conectados¦Connected only›':'‹Ver todos¦Show all›';
  $('#btnScopeAll').style.display=!S.scopeAll&&showArts.length===chosen.length?'none':'';
  $('#scopeTitle').textContent=`${nm(nid)} · ${showArts.length===chosen.length?chosen.length:showArts.length+' ‹de¦of› '+chosen.length} ‹artículos¦articles›`;
  mountCy(els);
  intra.length>0?run(COSE_ART):gridArticulos();
}
function exitScopeOrBoard(){
  volverMapa();
}
// Un paso atrás en el mapa: de los artículos a la norma, de la norma a su tema, del tema a elegir otro mapa
function volverMapa(){
  if(S.scope){const n=S.scope;S.scope=null;S.scopeAll=false;initGraph();S.sel=null;verVecinas(n);open('n',n,false,true);return}
  S.sel=null;history.replaceState(null,'','#mapa');
  if(S.foco)S.foco=null;else{S.board=new Set();S.boardLabel=''}
  syncToolToggles();reset();apply();relayout();summary();
}
function verVecinas(nid){
  S.foco=nid;syncToolToggles();applyGraph();relayout();
  const nodo=cy.getElementById(nid);if(nodo.nonempty())ego(nodo);
}
function verMapa(fn){if(S.mode!=='grafo')setMode('grafo',{keepSel:true,sinDibujar:true});if(!cy)initGraph();fn()}
function mapaTema(id){const t=tema(id);if(t)verMapa(()=>{S.sel=null;enterBoard(t.normas.map(n=>n.id),t.nombre);showTema(t);history.replaceState(null,'','#t='+encodeURIComponent(id)+'&mapa=1')})}
function enterBoard(normaIds,label='‹Tu pizarra¦Your board›'){
  if(S.scope){S.scope=null;S.scopeAll=false;initGraph()}
  S.foco=null;
  S.board=new Set((normaIds||[]).filter(id=>N.has(id)));
  S.boardLabel=label;
  syncToolToggles();apply();relayout();
}
function toggleBoardNorma(nid){
  S.foco=null;
  if(S.board===null)S.board=new Set([nid]);
  else if(S.board.has(nid))S.board.delete(nid);
  else S.board.add(nid);
  syncToolToggles();apply();relayout();
  if(S.sel&&S.sel.t==='n'&&S.sel.id===nid)showNorma(N.get(nid));
}
function setWide(v){S.wide=!!v&&!S.solo;$('#main').classList.toggle('wide',S.wide);setTimeout(()=>{if(cy&&!S.solo)cy.resize()},180)}
const modoVisible=()=>S.mode==='wiki'&&S.tab!=='wiki'?'inicio':S.mode;
function marcarModo(){
  const m=modoVisible();
  document.querySelectorAll('#modeSw button').forEach(b=>{const on=b.dataset.mode===m;b.classList.toggle('on',on);b.setAttribute('aria-selected',on)});
  try{if(window.parent!==window)window.parent.postMessage({type:'iusgraph:modeChanged',mode:m},'*')}catch(_){}
}
function setMode(mode,opts={}){
  if(!['inicio','wiki','grafo'].includes(mode))mode='inicio';
  S.mode=mode;S.solo=mode!=='grafo';
  if(S.solo)S.wide=false;
  document.body.classList.toggle('home',mode==='inicio');
  $('#main').classList.toggle('solo',S.solo);
  $('#main').classList.toggle('wide',S.wide);
  marcarModo();
  if(mode==='inicio'){S.sel=null;HIST.length=0;history.replaceState(null,'',location.pathname);showHome();return}
  if(mode==='wiki'){
    if(opts.leer)return;
    selectTab('wiki');
    if(S.sel&&S.sel.t==='w'){showWiki(W.get(S.sel.id));history.replaceState(null,'','#w='+encodeURIComponent(S.sel.id)+'&solo=1')}
    else{S.sel=null;history.replaceState(null,'','#wiki');showWikiHome()}
    return;
  }
  if(!cy)initGraph();
  if(opts.sinDibujar){cy.resize();return}
  if(S.tab==='wiki'&&!opts.keepTab)selectTab('normas');
  if(S.sel&&S.sel.t==='w'){const w=W.get(S.sel.id);S.foco=null;S.scope=null;enterBoard(w.dependencias_normas||[],sinPais(w.titulo));showWiki(w)}
  else if(S.sel&&S.sel.t==='m'){mapaTema(S.sel.id);return}
  else if(S.sel&&['n','a'].includes(S.sel.t)){const s0=S.sel;S.sel=null;open(s0.t,s0.id,false,true)}
  else{S.sel=null;summary();history.replaceState(null,'','#mapa')}
  cy.resize();renderList();applyGraph();relayout();
}
// ---------------------------------------------------------------- portada, temas y búsqueda en lenguaje común
const sinPais=t=>{const m=String(t||'').match(/^(.*?)\s*\(([^()]+)\)\s*$/);return m&&conNormas().some(j=>NOMJ[j]===m[2])?m[1]:String(t||'')};
let TEMAS=null,IDX=null,IDXP=null;
function temas(){
  if(TEMAS)return TEMAS;
  const m=new Map();
  D.normas.forEach(n=>new Set((n.materias||[]).map(x=>x.split('/').slice(0,2).join('/'))).forEach(id=>(m.get(id)||m.set(id,[]).get(id)).push(n)));
  return TEMAS=[...m].map(([id,normas])=>({id,normas,nombre:(MAT.get(id)||id.replace('materia/','')).replace(/^Derecho del? /,'').replace(/^Derecho /,'').replace(/^./,c=>c.toUpperCase())})).sort((a,b)=>b.normas.length-a.normas.length);
}
const tema=id=>temas().find(t=>t.id===id);
const HUECAS=new Set('‹que como cual cuales cuando donde quien para por con sin una uno unos unas los las del desde hasta entre sobre segun esta este esto estos estas puede puedo pueden debe debo deben tiene tener tengo hay ser son fue mas muy todo toda dice ley leyes norma normas articulo articulos art quiero necesito hacer saber mis sus¦what which who whom when where why how can could may must should the and for with without from into about over under between this that these those are was were does did has have had been being not say says said law laws legal rule rules article articles want need know get make your their his her its any all there it is›'.split(' '));
const raiz=w=>/\d/.test(w)?w:w.slice(0,6);
function tokens(q){const t=nz(sinMiles(q)).split(/[^a-z0-9ñ]+/).filter(w=>w.length>2||/\d/.test(w));const u=t.filter(w=>!HUECAS.has(w));return[...new Set((u.length?u:t).map(raiz))]}
// Lo que se escribe en inglés, dicho como lo dice la ley en español; «a/b» son dos formas de decir lo mismo
const tiene=(x,t)=>t.split('/').some(p=>x.includes(' '+p));
function enLaLey(q){
  let x=' '+nz(q).replace(/[^a-z0-9ñ]+/g,' ')+' ';const r=[];
  GLOS.forEach(([en,es])=>{if(x.includes(' '+en)){r.push(es);x=x.replace(new RegExp(' '+en+'[a-z]*','g'),' ')}});
  return r.length?[...new Set((r.join(' ')+' '+(x.match(/\S*\d\S*/g)||[]).join(' ')).split(' ').filter(Boolean).map(w=>w.split('/').map(raiz).join('/')))]:null;
}
const tokensArts=q=>enLaLey(q)||tokens(q);
// Cuántas palabras de la pregunta empiezan alguna palabra del texto
const sinMiles=t=>t.replace(/(\d)\.(?=\d{3}(?!\d))/g,'$1');
function puntos(txt,ts){const x=' '+nz(sinMiles(txt)).replace(/[^a-z0-9ñ]+/g,' ');let p=0;ts.forEach(t=>{if(tiene(x,t))p++});return p}
function cargarIndice(){
  return IDXP||(IDXP=fetch(RAIZ+'buscar.json').then(r=>r.ok?r.json():null).then(d=>{
    IDX=[];Object.entries(d?.normas||{}).forEach(([nid,arts])=>{if(N.has(nid))arts.forEach(a=>IDX.push({id:nid+'/art/'+a[0],nid,num:a[1],t:a[2],z:' '+nz(a[2]).replace(/[^a-z0-9ñ]+/g,' ')}))});
  }).catch(()=>{IDX=[]}));
}
function buscarArts(ts,max){
  if(!IDX||!ts.length)return[];
  const min=Math.max(1,Math.ceil(ts.length*.6)),out=[];
  IDX.forEach(a=>{if(!a.t)return;let p=0;ts.forEach(t=>{if(tiene(a.z,t))p++});if(p>=min)out.push([p-a.z.length/400+(N.get(a.nid).jurisdiccion===SITIO.pais_principal?.1:0),a])});
  return out.sort((x,y)=>y[0]-x[0]).slice(0,max).map(x=>x[1]);
}
// «artículo 2.21.1.3.13 decreto 2555», «art. 1361 del código civil»: el número manda y lo demás dice de qué norma
const numN=x=>nz(x).replace(/[^a-z0-9ñ]+/g,'-').replace(/^-+|-+$/g,'');
function numeroPedido(q){
  const m=q.match(/\b(?:art[íi]culos?|arts?\.?|articles?)\s*(?:n[°º.]*\s*)?(\d+(?:[.\-]\d+)*(?:[°º])?(?:\s*-?\s*(?:bis|ter|qu[aá]ter|quinquies|[a-z])(?![\wáéíóúñ]))?)/i)||q.match(/(?:^|\s)(\d+(?:\.\d+){2,})(?=\s|$)/);
  return m?{num:numN(m[1]),resto:(q.slice(0,m.index)+' '+q.slice(m.index+m[0].length)).trim()}:null;
}
function porNumero(q){
  const p=numeroPedido(q);if(!p||!IDX)return[];
  const ts=tokens(p.resto),l=IDX.filter(a=>numN(a.num)===p.num),v=new Map();
  if(!ts.length)return l.slice(0,30);
  const de=nid=>{if(!v.has(nid)){const n=N.get(nid);v.set(nid,puntos([n.titulo,n.nombre_corto,nid.replace(/\//g,' ')].join(' '),ts))}return v.get(nid)};
  const mejor=Math.max(0,...l.map(a=>de(a.nid)));
  return mejor?l.filter(a=>de(a.nid)===mejor).slice(0,14):[];
}
function buscarTodo(q){
  const ts=tokens(q);if(!ts.length)return null;
  const exactos=porNumero(q),pedido=numeroPedido(q);
  const formas=[ts,enLaLey(q)].filter(Boolean),pasa=(txt,l)=>{const p=puntos(txt,l);return p>=Math.max(1,Math.ceil(l.length*.6))?p/l.length:0};
  const orden=(l,f)=>l.map(x=>[Math.max(...formas.map(w=>pasa(f(x),w))),x]).filter(x=>x[0]).sort((a,b)=>b[0]-a[0]).map(x=>x[1]);
  if(exactos.length)return{ts,exactos,wikis:[],conflictos:[],fallos:[],arts:[],
    normas:orden(D.normas.filter(n=>exactos.some(a=>a.nid===n.id)),n=>n.titulo).concat(D.normas.filter(n=>pedido.resto&&exactos.some(a=>a.nid===n.id))).filter((n,i,l)=>l.indexOf(n)===i).slice(0,4)};
  return{ts,exactos,falta:pedido&&IDX?pedido.num:'',
    wikis:orden(D.wikis||[],w=>[w.titulo,(w.alias||[]).join(' '),(w.subcapitulos||[]).map(c=>c.titulo).join(' '),w.pregunta||''].join(' ')).slice(0,4),
    normas:orden(D.normas,n=>[n.titulo,n.nombre_corto,n.id.replace(/\//g,' '),(n.materias||[]).map(m=>MAT.get(m)).join(' ')].join(' ')).slice(0,8),
    conflictos:orden(D.antinomias,x=>x.titulo).slice(0,4),
    fallos:orden(D.jur,textoJur).slice(0,5),
    arts:buscarArts(tokensArts(q),14)};
}
function showResultados(q){
  const r=buscarTodo(q),el=$('#homeBody');
  if(!r){showHomeBody();return}
  if(!IDX)cargarIndice().then(()=>{if(S.mode==='inicio'&&ultimaQ===q)showResultados(q)});
  const g=(t,h)=>h?`<h2>${t}</h2>${h}`:'';
  const fila=a=>row('a',a.id,N.get(a.nid).jurisdiccion,a.t||AN(a.num),nm(a.nid)+' · '+an(a.num));
  const h=(r.falta?`<p>‹No encontramos ese número de artículo. Esto es lo que más se parece:¦We could not find that article number. These are the closest results:›</p>`:'')
    +g(r.exactos.length===1?'‹El artículo que buscas¦The article you want›':'‹Artículos con ese número¦Articles with that number›',r.exactos.map(fila).join(''))
    +g('‹Explicado en la wiki¦Explained in the wiki›',r.wikis.map(w=>row('w',w.slug,'',sinPais(w.titulo),(w.subcapitulos||[]).slice(0,3).map(c=>c.titulo).join(' · '))).join(''))
    +g('‹Conflictos entre normas¦Conflicts between laws›',r.conflictos.map(x=>row('x',x.id,N.get(normOf(x.norma_a_id))?.jurisdiccion,x.titulo,'‹Antinomia¦Conflict› · '+est(x.estado))).join(''))
    +g('‹Normas¦Laws›',r.normas.map(n=>row('n',n.id,n.jurisdiccion,n.nombre_corto||n.titulo,n.nombre_corto?n.titulo:(NIVTXT[n.nivel]||''))).join(''))
    +g('‹Cómo lo han resuelto¦How it has been decided›',r.fallos.map(rowJur).join(''))
    +g('‹Artículos¦Articles›',r.arts.map(fila).join(''));
  el.innerHTML=`<div class="res">${h||(IDX?`<h2>‹Nada con¦Nothing for› «${esc(q)}»</h2><p style="max-width:60ch">‹Prueba con menos palabras o con el número de la norma. Si falta una norma, puedes proponerla desde Claude o ChatGPT con IusGraph conectado.¦Try fewer words, the number of the law, or the Spanish term. If a law is missing, you can propose it from Claude or ChatGPT with IusGraph connected.›</p>`:'<h2>‹Buscando…¦Searching…›</h2>')}</div>`;
}
function showHomeBody(){
  const T=temas(),max=T[0]?.normas.length||1;
  const preg=(D.wikis||[]).slice().sort((a,b)=>Boolean(b.pregunta)-Boolean(a.pregunta)||(a.orden||99)-(b.orden||99)).slice(0,7);
  const c=D.counts;
  $('#homeBody').innerHTML=`<div class="hcols"><section><h2>${preg.length?'‹Empieza por una pregunta¦Start with a question›':'‹Empieza por una norma¦Start with a law›'}</h2>${preg.length?'':D.normas.slice().sort((a,b)=>(b.articulos_vigentes||0)-(a.articulos_vigentes||0)).slice(0,6).map(n=>`<button class="hp" data-t="n" data-id="${esc(n.id)}">${esc(nm(n.id))}<small>${esc(NOMJ[n.jurisdiccion]||'')}</small></button>`).join('')||'<p>‹Todavía no hay normas cargadas.¦No laws loaded yet.›</p>'}${preg.map(w=>`<button class="hp" data-t="w" data-id="${esc(w.slug)}">${esc(w.pregunta||sinPais(w.titulo))}<small>${esc(sinPais(w.titulo))}${w.fecha_corte?' · ‹al¦as of› '+fecha(w.fecha_corte):''}</small></button>`).join('')}</section>
  <section><h2>‹O por un tema¦Or with a topic›</h2>${T.slice(0,12).map(t=>`<button class="viga" data-t="m" data-id="${esc(t.id)}" aria-label="${esc(t.nombre)}, ${t.normas.length} ‹normas¦laws›"><i style="width:${Math.max(3,Math.round(t.normas.length/max*46))}%"></i><span>${esc(t.nombre)}</span><em>${t.normas.length}</em></button>`).join('')}</section></div>
  <div class="hcols"${D.antinomias.length||SITIO.mcp_url?'':' hidden'}><section><h2>‹Normas que se contradicen¦Laws that contradict each other›</h2>${D.antinomias.map(x=>`<button class="hx" data-t="x" data-id="${esc(x.id)}">${esc(x.titulo)}<small>${x.estado==='resuelta'?'‹Resuelta¦Settled›':'‹En debate¦Still debated›'}</small></button>`).join('')||'<p>‹Todavía no hay ninguna registrada.¦None recorded yet.›</p>'}</section>
  ${SITIO.mcp_url?`<section><h2>‹Pregúntale desde Claude o ChatGPT¦Ask it from Claude or ChatGPT›</h2><p>‹Añade esta dirección como conector (MCP) y pregunta con tus palabras. Responde citando el artículo vigente y también puede proponer normas o correcciones.¦Add this address as a connector (MCP) and ask in your own words, in English if you like. It answers quoting the article in force, and it can also propose laws or corrections.›</p><div class="copia"><code>${esc(SITIO.mcp_url)}</code><button id="copiaMcp">‹Copiar¦Copy›</button></div>
  <p>‹En Claude: Ajustes → Conectores → Añadir conector personalizado.¦In Claude: Settings → Connectors → Add custom connector.›</p></section>`:'<section></section>'}</div>
  ${D.jur.length?`<div class="hcols"><section style="grid-column:1/-1"><h2>‹Cómo lo han resuelto¦How it has been decided›</h2>${D.jur.slice(0,4).map(j=>`<button class="hp" data-t="j" data-id="${esc(j.id)}">${esc(tituloJur(j))}<small>${esc(organo(j))} · ${fecha(j.fecha)}${j.vinculante?' · ‹Precedente obligatorio¦Binding precedent›':''}</small></button>`).join('')}<p style="margin-top:14px"><button class="lk" data-tab-ir="fallos">‹Ver las¦See all› ${D.jur.length} ‹resoluciones y sentencias¦decisions and judgments›</button></p></section></div>`:''}
  <div class="hfoot">${fmt(c.normas??D.normas.length)} ${(c.normas??D.normas.length)===1?'‹norma¦law›':'‹normas¦laws›'} ‹y¦and› ${fmt(c.articulos??0)} ‹versiones de artículos de¦article versions from› ${esc(enLista(conNormas().map(j=>NOMJ[j])))}.${DATOS_AL?' ‹Datos al¦Data as of› '+DATOS_AL+'.':''} ${esc(SITIO.aviso||SITIO.nombre+' ‹es un proyecto abierto: sirve para orientarte y llegar a la fuente oficial, no reemplaza a un abogado.¦is an open project: it helps you find your way to the official source and does not replace a lawyer.›')}</div>`;
  if($('#copiaMcp'))$('#copiaMcp').onclick=e=>navigator.clipboard?.writeText(SITIO.mcp_url).then(()=>{e.target.textContent='‹Copiado¦Copied›';setTimeout(()=>e.target.textContent='‹Copiar¦Copy›',1500)}).catch(()=>{});
}
let DATOS_AL='',ultimaQ='';
function showHome(){
  const h=$('#home');
  h.innerHTML=`<div class="hq"><label for="hq">‹¿Qué dice la ley sobre¦What does the law say about›</label><input id="hq" autocomplete="off" spellcheck="false" placeholder="‹cláusulas abusivas?¦unfair terms?›"></div><div id="homeBody"></div>`;
  const i=$('#hq');i.value=ultimaQ;
  let tm;
  i.onfocus=()=>cargarIndice();
  i.oninput=()=>{ultimaQ=i.value;clearTimeout(tm);tm=setTimeout(()=>{showResultados(ultimaQ);cargarIndice().then(()=>{if(S.mode==='inicio')showResultados(ultimaQ)})},90)};
  i.onkeydown=e=>{if(e.key==='Enter'){clearTimeout(tm);showResultados(ultimaQ=i.value);$('#homeBody .row')?.click()}else if(e.key==='Escape'){i.value=ultimaQ='';showHomeBody()}};
  ultimaQ?showResultados(ultimaQ):showHomeBody();
  if(matchMedia('(min-width:900px)').matches)i.focus({preventScroll:true});
}
function showTema(t){
  setWide(false);
  const ids=new Set(t.normas.map(n=>n.id)),wk=(D.wikis||[]).filter(w=>(w.materias||[]).some(m=>m===t.id||m.startsWith(t.id+'/')));
  const xs=D.antinomias.filter(x=>ids.has(normOf(x.norma_a_id))||ids.has(normOf(x.norma_b_id)));
  const niv=NIVELES.map(x=>x[0]);
  const porJ=Object.keys(NOMJ).map(j=>[j,t.normas.filter(n=>jk(n.jurisdiccion)===j&&(S.j==='todas'||S.j===j)).sort((a,b)=>niv.indexOf(a.nivel)-niv.indexOf(b.nivel))]).filter(x=>x[1].length);
  $('#ins').innerHTML=`<div class="doc-shell narrow">${navBarHtml('t='+encodeURIComponent(t.id))}<div class="ih" style="border-top:10px solid var(--ink)"><div class="kick">‹Tema¦Topic›</div><h2>${esc(t.nombre)}</h2></div>
  ${S.solo?`<div class="ctaRow"><button class="cta" id="btnTemaMapa"><span>‹Ver el mapa de este tema¦See the map of this topic›</span></button></div>`:''}
  ${wk.length?`<h3><span>‹Explicado en la wiki¦Explained in the wiki›</span><span>${wk.length}</span></h3>${wk.map(w=>`<div class="mini" data-t="w" data-id="${esc(w.slug)}"><span>WIKI</span><span>${esc(sinPais(w.titulo))}</span></div>`).join('')}`:''}
  ${xs.length?`<h3><span>‹Normas que se contradicen¦Laws that contradict each other›</span><span>${xs.length}</span></h3>${xs.map(x=>`<div class="mini" data-t="x" data-id="${esc(x.id)}"><span style="color:var(--anti)">${x.estado==='resuelta'?'‹resuelta¦settled›':'‹en debate¦debated›'}</span><span>${esc(x.titulo)}</span></div>`).join('')}`:''}
  ${jurHtml(D.jur.filter(j=>(S.j==='todas'||j.id.split('/')[0]===S.j)&&(j.materias||[]).some(m=>m===t.id||m.startsWith(t.id+'/'))),'‹Cómo lo han resuelto¦How it has been decided›')}
  ${porJ.map(([j,l])=>`<h3><span>${NOMJ[j]}</span><span>${l.length}</span></h3>${l.map(n=>row('n',n.id,j,n.nombre_corto||n.titulo,NIVTXT[n.nivel]||'')).join('')}`).join('')}</div>`;
  bindNavBar('t='+encodeURIComponent(t.id));
  if($('#btnTemaMapa'))$('#btnTemaMapa').onclick=()=>mapaTema(t.id);
}
function filteredWikis(){
  return (D.wikis||[]).filter(w=>{
    const jurOk=S.j==='todas'||(w.jurisdicciones||[]).some(x=>jk(x)===S.j);
    const subTxt=(w.subcapitulos||[]).map(x=>x.titulo).join(' ');
    return jurOk&&(!S.q||nz(w.titulo+' '+w.slug+' '+(w.alias||[]).join(' ')+' '+subTxt).includes(S.q));
  });
}
function fmtColab(c){
  if(!c||!c.nombre)return'';
  const nom=esc(c.nombre);
  const href=c.url&&/^https?:\/\//.test(c.url)?c.url:(c.github&&/^[A-Za-z0-9-]+$/.test(c.github)?'https://github.com/'+c.github:'');
  const main=href?`<a href="${esc(href)}" target="_blank" rel="noopener">${nom}</a>`:nom;
  const gh=c.github&&/^[A-Za-z0-9-]+$/.test(c.github)&&c.url?` (<a href="https://github.com/${esc(c.github)}" target="_blank" rel="noopener">@${esc(c.github)}</a>)`:'';
  const rol=c.rol?` <span style="color:var(--sec)">(${esc(c.rol)})</span>`:'';
  return main+gh+rol;
}
function showWikiHome(){
  const list=filteredWikis();
  const cards=list.map(w=>{
    const caps=w.subcapitulos||[];
    const st=w.estado_calculado==='requiere_revision'?'‹Requiere revisión¦Needs review›':'‹Sin cambios desde el¦No changes since› '+fecha(w.fecha_corte);
    const jurs=(w.jurisdicciones||[]).map(x=>x.toUpperCase()).join(' · ');
    const mats=(w.materias||[]).slice(0,2).map(m=>MAT.get(m)||m.replace(/^materia\//,'')).join(' · ');
    const capHtml=caps.length?`<ol class="whc">${caps.slice(0,3).map(c=>`<li>${esc(c.titulo)}</li>`).join('')}${caps.length>3?`<li style="color:var(--sec)">‹y¦and› ${caps.length-3} ‹capítulo(s) más…¦more chapters…›</li>`:''}</ol>`:'';
    return`<div class="wHomeCard" data-t="w" data-id="${esc(w.slug)}"><div class="whm">${esc(jurs)}${mats?' · '+esc(mats):''}</div><div class="wht">${esc(w.titulo)}</div>${capHtml}<div class="whf"><span>${esc(st)}</span><span>${(w.dependencias_normas||[]).length} ‹normas¦laws› · ${(w.wikis_relacionadas||[]).length} ‹enlaces¦links›</span></div></div>`;
  }).join('');
  const colMap=new Map();
  (D.wikis||[]).forEach(w=>(w.colaboradores||[]).forEach(c=>{const k=(c.github||c.nombre||'').toLowerCase();if(k&&!colMap.has(k))colMap.set(k,c)}));
  const cols=Array.from(colMap.values());
  const colHtml=cols.length?`<h3><span>‹Colaboradores de la Wiki¦Wiki contributors›</span><span>${cols.length}</span></h3><div class="hint" style="padding-top:10px">${cols.map(fmtColab).filter(Boolean).join(' · ')}</div>`:'';
  $('#ins').innerHTML=`<div class="doc-shell"><div class="ih" style="border-top:10px solid var(--ink)"><h2>‹Wiki jurídica¦Legal wiki›</h2></div>
  <div class="hint" style="padding-top:16px">‹Cada página explica una institución completa: qué es, qué exige la ley hoy, cómo ha cambiado y dónde hay dudas. Todo enlaza al artículo que lo dice.¦Each page explains one legal institution in full: what it is, what the law requires today, how it has changed and where there are doubts. Everything links to the article that says it.›</div>
  ${cards?`<div class="wiki-cards">${cards}</div>`:'<div class="more">‹Ninguna página wiki coincide con el filtro actual.¦No wiki page matches the current filter.›</div>'}${colHtml}</div>`;
}
function applyGraph(){
  if(!cy)return;
  if(S.scope){
    cy.nodes('.art').forEach(n=>{const a=A.get(n.id());n.toggleClass('faded',!!(S.q&&a&&!nz(a.numero_articulo+' '+a.titulo_articulo+' '+a.contenido_md).includes(S.q)))});
    return;
  }
  if(!cy)return;
  const esCita=e=>['REMITE_A','CITA'].includes(e.data('tipo'));
  let vecinas=null,conCitas=S.citas;
  if(S.foco){
    const n=cy.getElementById(S.foco),ed=n.connectedEdges();
    if(ed.filter(e=>!esCita(e)).empty())conCitas=true; // si solo la citan, eso es lo que hay que mostrar
    vecinas=new Set([S.foco]);ed.forEach(e=>{if(conCitas||!esCita(e)){vecinas.add(e.source().id());vecinas.add(e.target().id())}});
  }
  cy.edges().forEach(e=>{
    const tapa=(!conCitas&&esCita(e))||(S.onlyFund&&!e.hasClass('deriva')&&!e.hasClass('anti'))||(S.foco&&e.source().id()!==S.foco&&e.target().id()!==S.foco);
    e.toggleClass('off',!!tapa);
  });
  cy.nodes().not('.slab').forEach(n=>{
    const x=N.get(n.id());
    const inBoard=vecinas?vecinas.has(n.id()):(S.board===null||S.board.has(n.id()));
    const ok=inBoard&&(S.j==='todas'||jk(x.jurisdiccion)===S.j||n.id()===S.foco)&&live(x);
    n.toggleClass('off',!ok);
  });
  if(S.onlyConn){
    enMapa().forEach(n=>{
      const hasEdge=n.connectedEdges().not('.off').some(e=>!e.source().hasClass('off')&&!e.target().hasClass('off'));
      if(!hasEdge)n.addClass('off');
    });
  }
  updateScopeBar();
  if(!S.sel){reset();if(S.q)enMapa().forEach(n=>{const x=N.get(n.id());n.toggleClass('faded',!nz(x.id+' '+x.titulo).includes(S.q))})}
}
function row(t,id,j,title,meta,extraCls=''){const on=S.sel&&S.sel.t===t&&S.sel.id===id?' on':'';const jc=t==='w'?'<span class="jc wk">WIKI</span>':`<span class="jc" style="background:${jcol(j)}">${esc((jk(j)||'—').toUpperCase())}</span>`;return`<div class="row${on}${extraCls}" data-t="${t}" data-id="${esc(id)}">${jc}<div><div class="t">${esc(title)}</div><div class="m">${esc(meta)}</div></div></div>`}
function updateTabCounts(){
  const nCnt=D.normas.filter(n=>pass(n,n.jurisdiccion,n.id+' '+n.titulo+' '+n.tipo_dispositivo)).length;
  const aCnt=D.articulos.filter(a=>pass(a,a.jurisdiccion,a.id+' '+a.numero_articulo+' '+a.titulo_articulo+' '+a.norma_id)).length;
  const xCnt=D.antinomias.filter(a=>(S.j==='todas'||[a.norma_a_id,a.norma_b_id].some(i=>jk(N.get(normOf(i))?.jurisdiccion)===S.j))&&(!S.q||nz(a.id+' '+a.titulo).includes(S.q))).length;
  const wCnt=(D.wikis||[]).filter(w=>{
    const jurOk=S.j==='todas'||(w.jurisdicciones||[]).some(x=>jk(x)===S.j);
    const subTxt=(w.subcapitulos||[]).map(x=>x.titulo).join(' ');
    return jurOk&&(!S.q||nz(w.titulo+' '+w.slug+' '+(w.alias||[]).join(' ')+' '+subTxt).includes(S.q));
  }).length;
  const show=Boolean(S.q||S.j!=='todas'||S.date);
  $('#tc-normas').textContent=show?nCnt:'';
  $('#tc-articulos').textContent=show&&aCnt?aCnt:'';
  $('#tc-antinomias').textContent=show?xCnt:'';
  $('#tc-fallos').textContent=show?fallosFiltrados().length:'';
  $('#tc-wiki').textContent=show?wCnt:'';
}
function renderList(){
  updateTabCounts();
  let h='',k=0,c=0;
  if(S.tab==='normas')D.normas.forEach(n=>{if(pass(n,n.jurisdiccion,n.id+' '+n.titulo+' '+n.tipo_dispositivo)){const tag='';h+=row('n',n.id,n.jurisdiccion,n.nombre_corto||n.titulo,(NIVTXT[n.nivel]||'')+' · '+(n.articulos_count||0)+' ‹arts¦arts›'+tag)}});
  else if(S.tab==='articulos'){
    const ts=tokensArts(S.q);
    if(D.partitioned&&ts.length){
      if(!IDX){h='<div class="more">‹Buscando…¦Searching…›</div>';cargarIndice().then(()=>{if(S.tab==='articulos')renderList()})}
      else buscarArts(ts,400).filter(a=>S.j==='todas'||jk(N.get(a.nid).jurisdiccion)===S.j).slice(0,150).forEach(a=>{h+=row('a',a.id,N.get(a.nid).jurisdiccion,a.t,nm(a.nid)+' · '+an(a.num))});
    }else if(D.partitioned&&!D.articulos.length){
      h='<div class="more">‹Escribe arriba para buscar entre todos los artículos, o abre una norma para ver los suyos.¦Type above to search every article, or open a law to see its own.›</div>';
    }else{
      D.articulos.forEach(a=>{if(pass(a,a.jurisdiccion,a.id+' '+a.numero_articulo+' '+a.titulo_articulo+' '+a.norma_id)){c++;if(k++<400)h+=row('a',a.id,a.jurisdiccion,(a.titulo_articulo||AN(a.numero_articulo)),nm(a.norma_id)+' · '+an(a.numero_articulo))}});
      if(D.partitioned)h='<div class="more">‹Artículos de las normas que has abierto. Escribe arriba para buscar entre todos.¦Articles of the laws you have opened. Type above to search all of them.›</div>'+h;
    }
  }
  else if(S.tab==='wiki'){
    (D.wikis||[]).forEach(w=>{
      const jurOk=S.j==='todas'||(w.jurisdicciones||[]).some(x=>jk(x)===S.j);
      const subTxt=(w.subcapitulos||[]).map(x=>x.titulo).join(' ');
      const qOk=!S.q||nz(w.titulo+' '+w.slug+' '+(w.alias||[]).join(' ')+' '+subTxt).includes(S.q);
      if(jurOk&&qOk){
        const st=w.estado_calculado==='requiere_revision'?'‹requiere revisión¦needs review›':'‹al¦as of› '+fecha(w.fecha_corte);
        const caps=(w.subcapitulos||[]).length;
        h+=row('w',w.slug,'',w.titulo,`${st}${caps?' · '+caps+' ‹cap.¦ch.›':''} · ${w.dependencias_normas.length} ‹normas¦laws›`);
      }
    });
    if(!h)h='<div class="more">‹Sin páginas wiki para este filtro.¦No wiki pages for this filter.›</div>';
  }
  else if(S.tab==='fallos'){h=fallosFiltrados().map(rowJur).join('')||`<div class="more">${D.jur.length?'‹Ninguna resolución coincide con el filtro.¦No decision matches the filter.›':'‹Todavía no hay resoluciones ni sentencias cargadas.¦No decisions or judgments loaded yet.›'}</div>`}
  else D.antinomias.forEach(a=>{const j=N.get(normOf(a.norma_a_id))?.jurisdiccion;if((S.j==='todas'||[a.norma_a_id,a.norma_b_id].some(i=>jk(N.get(normOf(i))?.jurisdiccion)===S.j))&&(!S.q||nz(a.id+' '+a.titulo).includes(S.q)))h+=row('x',a.id,j,a.titulo,a.estado==='resuelta'?'‹resuelta¦settled›':'‹en debate¦debated›')});
  if(S.tab==='antinomias'){
    const ps=(D.posibles||[]).filter(p=>E.has(p.arista_id)&&(S.j==='todas'||jk(p.norma_a_id.split('/')[0])===S.j)&&(!S.q||nz(p.norma_a+' '+p.norma_b).includes(S.q)));
    if(ps.length)h+=`<div class="more"><b>‹Posibles, sin revisar.¦Possible, not reviewed.›</b> ‹Un artículo exceptúa o modula a otro de otra norma. Nadie ha confirmado que se contradigan.¦An article sets an exception to, or conditions, an article of another law. Nobody has confirmed that they contradict each other.›</div>`+ps.map(p=>row('e',p.arista_id,p.norma_a_id.split('/')[0],lbl(p.norma_a_id)+' ↔ '+lbl(p.norma_b_id),p.relacion==='EXCEPCIONA'?'‹posible · exceptúa¦possible · exception›':'‹posible · modula¦possible · condition›')).join('');
  }
  if(c>400)h+=`<div class="more">${fmt(c-400)} ‹más. Escribe en el buscador para acotar.¦more. Type in the search box to narrow it down.›</div>`;
  $('#list').innerHTML=h||'<div class="more">‹Nada coincide con la búsqueda o los filtros.¦Nothing matches the search or the filters.›</div>';
}
const kv=rows=>'<table class="kv">'+rows.filter(r=>r[1]!==''&&r[1]!=null).map(r=>`<tr><th>${r[0]}</th><td>${r[2]?r[1]:esc(r[1])}</td></tr>`).join('')+'</table>';
const lk=(t,id,txt)=>`<span class="lk" data-t="${t}" data-id="${esc(id)}">${esc(txt)}</span>`;
function summary(){
  setWide(false);
  if(S.mode==='inicio')return;
  if(S.solo){showWikiHome();return}
  const g={};conNormas().forEach(j=>g[j]={n:0,a:0,v:0});
  D.normas.forEach(n=>{const j=jk(n.jurisdiccion);if(g[j]){g[j].n++;g[j].a+=(n.articulos_count||0);if(/vigente/i.test(n.estado||''))g[j].v++}});
  $('#ins').innerHTML=`<div class="doc-shell"><div class="ih"><h2>${fmt(D.normas.length)} ‹normas de¦laws from› ${Object.values(g).filter(x=>x.n).length} ‹ordenamientos¦legal systems›</h2></div>
  <div class="hint" style="padding-top:16px">‹Toca una norma, en la lista o en el mapa, para ver con cuáles se conecta y qué dice. Cuanto más arriba está en el mapa, más rango tiene.¦Pick a law, in the list or on the map, to see which ones it connects to and what it says. The higher it sits on the map, the higher its rank.›</div>
  <table class="kv"><tr><th></th><td style="color:var(--sec)">‹Normas · artículos · vigentes¦Laws · articles · in force›</td></tr>${Object.entries(g).filter(([,x])=>x.n).map(([j,x])=>`<tr><th class="j"><span class="jc" style="background:var(--j-${j});display:inline-block;width:40px;margin-right:8px">${j.toUpperCase()}</span>${NOMJ[j]}</th><td>${fmt(x.n)} · ${fmt(x.a)} · ${fmt(x.v)}</td></tr>`).join('')}</table>
  ${(D.wikis||[]).length?`<h3><span>‹Explicado en la wiki¦Explained in the wiki›</span><span>${D.wikis.length}</span></h3>${D.wikis.map(w=>`<div class="mini" data-t="w" data-id="${esc(w.slug)}"><span>WIKI</span><span>${esc(w.titulo)}</span></div>`).join('')}`:''}
  ${D.antinomias.length?`<h3><span>‹Normas que se contradicen¦Laws that contradict each other›</span><span>${D.antinomias.length}</span></h3>${D.antinomias.map(a=>`<div class="mini" data-t="x" data-id="${esc(a.id)}"><span style="color:var(--anti)">${a.estado==='resuelta'?'‹resuelta¦settled›':'‹en debate¦debated›'}</span><span>${esc(a.titulo)}</span></div>`).join('')}`:''}</div>`;
}
function artRows(nid,q){
  if(D.partitioned&&!LOADED.has(nid))return'<div class="more">‹Cargando articulado de esta norma…¦Loading the articles of this law…›</div>';
  return(ART.get(nid)||[]).filter(a=>!q||nz(a.numero_articulo+' '+a.titulo_articulo+' '+a.contenido_md).includes(q)).slice(0,300).map(a=>`<div class="mini" data-t="a" data-id="${esc(a.id)}"><span>${esc(/^\d/.test(a.numero_articulo)?'Art. '+a.numero_articulo:String(a.numero_articulo).replace(/ Disposición Complementaria /,' D.C. ').replace(/ Disposición /,' D. '))}</span><span>${esc(a.titulo_articulo||'')}</span></div>`).join('')||'<div class="more">‹Ningún artículo coincide.¦No article matches.›</div>';
}
const EST={vigente:'‹vigente¦in force›',modificado:'‹modificado¦amended›',sustituido:'‹sustituido¦replaced›',derogado:'‹derogado¦repealed›',en_debate:'‹en debate¦debated›',resuelta:'‹resuelta¦settled›','parcial-parcial':'‹parcial-parcial¦partial-partial›'};
const est=x=>{x=String(x||'').toLowerCase();return EST[x]||x.replace(/_/g,' ')};
const DERIVA=['SE_FUNDAMENTA_EN','REGLAMENTA','SISTEMATIZA_TUO'];
const tipoTxt=(t,j)=>{const x=TX?.tipos[t]||PAISES.find(p=>p.codigo===j)?.tipos?.[t]||String(t||'').toLowerCase().replace(/_/g,' ');return x&&x[0].toLowerCase()+x.slice(1)};
const VIA={competencia_constitucional:'‹competencia atribuida por la Constitución¦power granted by the Constitution›',delegacion_facultades:'‹delegación de facultades (ley autoritativa)¦delegated legislative powers (enabling act)›',potestad_reglamentaria:'‹potestad reglamentaria¦regulatory power›',atribucion_legal:'‹atribución conferida por ley¦power granted by statute›',autorizacion_tuo:'‹autorización para aprobar el TUO¦authorisation to approve the consolidated text›',complementa_norma_comunitaria:'‹complementa una norma comunitaria andina¦complements an Andean Community rule›',desarrolla_mandato:'‹desarrolla un mandato superior¦develops a mandate from a higher law›'};
const NIVTXT={SUPRANACIONAL:'‹Supranacional¦Supranational›',CONSTITUCIONAL:'‹Constitucional¦Constitutional›',LEGAL:'‹Rango de ley¦Statute›',REGLAMENTARIO:'‹Reglamentario¦Regulation›',ADMINISTRATIVO:'‹Administrativo / regulador¦Administrative / regulator›',INTEGRACION:'‹Acuerdo de integración¦Integration agreement›'};
function nace(n){
  const up=D.aristas.filter(e=>DERIVA.includes(String(e.tipo).toUpperCase())&&normOf(e.origen_id)===n.id&&normOf(e.destino_id)!==n.id);
  const down=D.aristas.filter(e=>DERIVA.includes(String(e.tipo).toUpperCase())&&normOf(e.destino_id)===n.id&&normOf(e.origen_id)!==n.id);
  const it=(e,otro)=>`<div class="nace" data-t="e" data-id="${esc(e.id)}"><span class="v">${esc(verbo(e.tipo))}${e.via&&VIA[e.via]?' · '+esc(VIA[e.via]):''}</span>${esc(lbl(otro))}${e.ancla_texto?`<q>«${esc(e.ancla_texto)}»</q>`:''}</div>`;
  const ext=(n.fundamentos_externos||[]).map(f=>`<div class="nace ext"><span class="v">‹Fundamento que aún no está en IusGraph¦Legal basis not yet in IusGraph›</span>${esc(f.norma||'')}${f.cita?`<q>«${esc(f.cita)}»</q>`:''}</div>`).join('');
  let h='';
  if(up.length||ext)h+=`<h3><span>‹De dónde nace¦Legal basis›</span><span>${up.length+(n.fundamentos_externos||[]).length}</span></h3>${[...new Set(up.map(e=>it(e,e.destino_id)))].join('')}${ext}`;
  else if(!['CONSTITUCIONAL','SUPRANACIONAL'].includes(n.nivel))h+=`<h3><span>‹De dónde nace¦Legal basis›</span><span>—</span></h3><div class="hint">‹Su texto no invoca un fundamento concreto.¦Its text does not cite a specific legal basis.›</div>`;
  if(down.length)h+=`<h3><span>‹Normas que nacen de ella¦Laws based on it›</span><span>${down.length}</span></h3>${down.map(e=>`<div class="nace" data-t="e" data-id="${esc(e.id)}"><span class="v">${esc(verbo(e.tipo))} ${esc(normOf(e.destino_id)===e.destino_id?'‹esta norma¦this law›':an(A.get(e.destino_id)?.numero_articulo||String(e.destino_id).split('/art/')[1]?.split('@')[0]||''))}${e.via&&VIA[e.via]?' · '+esc(VIA[e.via]):''}</span>${esc(lbl(e.origen_id))}</div>`).join('')}`;
  return h;
}
function navBarHtml(hashParam){
  const prev=HIST.length?HIST[HIST.length-1]:null;
  const backBtn=prev?`<button id="btnHistBack">← ${esc(prev.label.length>32?prev.label.slice(0,31)+'…':prev.label)}</button>`:(S.solo?`<button id="btnWikiHomeTop">← ${S.tab==='wiki'&&!ultimaQ?'‹Todas las páginas¦All pages›':(ultimaQ?'‹Resultados¦Results›':'‹Inicio¦Search›')}</button>`:'<span></span>');
  const copyBtn=hashParam?`<button id="btnCopyLink" title="‹Copiar enlace directo¦Copy a direct link›">‹Copiar enlace¦Copy link›</button>`:'';
  return (prev||S.solo||hashParam)?`<div class="navBar">${backBtn}${copyBtn}</div>`:'';
}
function bindNavBar(hashParam){
  const bb=$('#btnHistBack');
  if(bb)bb.onclick=()=>{const prev=HIST.pop();if(prev)open(prev.t,prev.id,true,true)};
  const wh=$('#btnWikiHomeTop');
  if(wh)wh.onclick=()=>setModeLimpio(S.tab==='wiki'&&!ultimaQ?'wiki':'inicio');
  const cb=$('#btnCopyLink');
  if(cb&&hashParam)cb.onclick=()=>{
    const url=location.origin+location.pathname+'#'+hashParam;
    navigator.clipboard?.writeText(url).then(()=>{cb.textContent='‹Copiado¦Copied›';setTimeout(()=>{cb.textContent='‹Copiar enlace¦Copy link›'},1400)}).catch(()=>{location.hash=hashParam});
  };
}
function setModeLimpio(m){S.sel=null;HIST.length=0;setMode(m)}
function wikisDeNorma(nid){return (D.wikis||[]).filter(w=>(w.dependencias_normas||[]).includes(nid))}
function wikisDeAnti(aid){return (D.wikis||[]).filter(w=>(w.antinomias_ids||[]).includes(aid))}
// La constancia de auditoría va en los datos técnicos; aquí interesa de qué trata la norma
const resumen=n=>String(n.resumen||'').replace(/^\s*(#[^\n]*\n+)*/,'').replace(/^Texto (oficial|íntegro)[^.]*?(auditado|verificado|obtenido)[^.]*\.\s*/i,'');
function showNorma(n){
  setWide(false);
  const src=/^https?:\/\//.test(n.url_oficial||'')?`<a href="${esc(n.url_oficial)}" target="_blank" rel="noopener">${esc(n.fuente_oficial&&!/^https?:/.test(n.fuente_oficial)?n.fuente_oficial:n.url_oficial.replace(/^https?:\/\//,'').split('/')[0])}</a>`:esc(n.fuente_oficial||'');
  const mod=n.ultima_norma_modificatoria_id?esc(n.fecha_ultima_modificacion||'')+' · '+(N.has(n.ultima_norma_modificatoria_id)?lk('n',n.ultima_norma_modificatoria_id,short(n.ultima_norma_modificatoria_id)):esc(n.ultima_norma_modificatoria_id)):esc(n.fecha_ultima_modificacion||'');
  const rel=[];
  D.aristas.forEach(e=>{const s=normOf(e.origen_id),t=normOf(e.destino_id);if(s===n.id&&t!==n.id)rel.push(['e',e.id,verbo(e.tipo)+' →',t,e]);else if(t===n.id&&s!==n.id)rel.push(['e',e.id,'← '+verbo(e.tipo),s,e])});
  D.antinomias.forEach(a=>{const sa=normOf(a.norma_a_id),sb=normOf(a.norma_b_id);if(sa===n.id||sb===n.id)rel.push(['x',a.id,'‹antinomia¦conflict›',sa===n.id?sb:sa])});
  const totalArts=LOADED.has(n.id)?(ART.get(n.id)||[]).length:(n.articulos_count||0);
  const intraN=LOADED.has(n.id)?(INTRA.get(n.id)||[]).length:(n.intra_count||0);
  const inBoard=S.board!==null&&S.board.has(n.id);
  const wList=wikisDeNorma(n.id);
  const btnGraph=S.scope===n.id
    ?`<button class="cta sec" id="btnScopeToggle"><span>‹← Volver al mapa¦← Back to the map›</span></button>`
    :`${S.solo?'<button class="cta" id="btnVecinas"><span>‹Ver con qué normas se conecta¦See which laws it connects to›</span></button>':''}<button class="cta sec" id="btnScopeToggle"><span>‹Mapa de sus artículos¦Map of its articles›</span></button>`;
  const btnBoard=S.solo?'':`<button class="cta sec" id="btnBoardNorma" style="width:auto;white-space:nowrap">${inBoard?'‹− Pizarra¦− Board›':'‹+ Pizarra¦+ Board›'}</button>`;
  const hp='n='+encodeURIComponent(n.id);
  $('#ins').innerHTML=`<div class="doc-shell narrow">${navBarHtml(hp)}<div class="ih" style="border-top:10px solid ${jcol(n.jurisdiccion)}"><div class="kick">${esc(NIVTXT[n.nivel]||'')}${n.tipo_dispositivo&&n.nivel!=='CONSTITUCIONAL'?' · '+esc(tipoTxt(n.tipo_dispositivo,n.jurisdiccion)):''}</div><h2>${esc(n.titulo)}</h2></div>
  <div class="ctaRow">${btnGraph}${btnBoard}</div>
<div class="lead"><b>${esc(NOMJ[jk(n.jurisdiccion)]||'')}</b> · ${/vigente|modificado/i.test(n.estado||'')&&!n.vigente_hasta?'‹Vigente desde el¦In force since› '+(fecha(n.vigente_desde)||'—'):esc(est(n.estado))+(n.vigente_hasta?' ‹el¦on› '+fecha(n.vigente_hasta):'')}${src&&/^<a/.test(src)?' · '+src.replace(/>[^<]*<\/a>$/,'>‹Texto oficial¦Official text›</a>'):''}</div>
  ${wList.length?`<h3><span>‹En las wikis¦In the wiki›</span><span>${wList.length}</span></h3>${wList.map(w=>`<div class="mini" data-t="w" data-id="${esc(w.slug)}"><span>WIKI</span><span>${esc(w.titulo)}</span></div>`).join('')}`:''}
  ${resumen(n)?`<h3><span>‹De qué trata¦What it is about (in Spanish)›</span></h3><div class="sum">${md(resumen(n))}</div>`:''}
  ${nace(n)}
  ${jurHtml(D.jur.filter(j=>(j.normas||[]).includes(n.id)),'‹Cómo la han aplicado¦How it has been applied›')}
  <h3><span>‹Artículos y versiones¦Articles and versions›</span><span>${fmt(totalArts)}</span></h3><input id="aq" placeholder="‹Filtrar por número o palabra¦Filter by number or word›" autocomplete="off"><div id="al">${artRows(n.id,'')}</div>
  <h3><span>‹Todas sus relaciones¦All its relations›</span><span>${rel.length}</span></h3>${rel.slice(0,300).map(r=>`<div class="mini rl" data-t="${r[0]}" data-id="${esc(r[1])}"><span style="${r[0]==='x'?'color:var(--anti)':''}">${esc(r[2])}</span><span>${esc(r[4]?lbl(r[2].startsWith('←')?r[4].origen_id:r[4].destino_id):nm(r[3]))}</span></div>`).join('')||'<div class="more">—</div>'}${avisoHtml(n.id,n.url_oficial,false)}<details class="tec"><summary>‹Datos técnicos y fuente¦Technical data and source›</summary>${kv([['‹Estado¦Status›',est(n.estado)],['‹Vigencia¦In force›',per(n)],['‹Rango¦Rank›',n.tuo_de?'‹El de la norma que ordena¦That of the law it consolidates›':''],['‹Última modificación¦Last amended›',mod,1],['‹Fuente¦Source›',src,1],['SPIJ',n.id_spij],['SUIN',n.id_suin],['‹Revisada contra la fuente¦Checked against the source›',n.fecha_auditoria_fuente],['‹Materias¦Topics›',(n.materias||[]).map(m=>MAT.get(m)||m.replace(/^materia\//,'')).join(' · ')],['Identificador',`<code>${esc(n.id)}</code>`,1]])}</details></div>`;
  bindNavBar(hp);
  $('#btnScopeToggle').onclick=()=>verMapa(()=>{S.scope===n.id?volverMapa():enterNormaGraph(n.id)});
  if($('#btnVecinas'))$('#btnVecinas').onclick=()=>verMapa(()=>open('n',n.id,false,true));
  if($('#btnBoardNorma'))$('#btnBoardNorma').onclick=()=>toggleBoardNorma(n.id);
  $('#aq').oninput=e=>$('#al').innerHTML=artRows(n.id,nz(e.target.value));
  if(D.partitioned&&!LOADED.has(n.id)){
    loadNorma(n.id).then(()=>{
      if(S.sel&&S.sel.t==='n'&&S.sel.id===n.id){$('#al').innerHTML=artRows(n.id,nz($('#aq')?.value||''));renderList()}
    }).catch(()=>{$('#al')&&($('#al').innerHTML='<div class="more">‹No se pudo descargar el paquete de esta norma.¦This law could not be downloaded.›</div>')});
  }
}
// ---------------------------------------------------------------- jurisprudencia
const FUERZA={precedente_observancia_obligatoria:'‹Precedente de observancia obligatoria¦Mandatory precedent›',precedente_vinculante:'‹Precedente vinculante¦Binding precedent›',doctrina_jurisprudencial:'‹Doctrina jurisprudencial¦Settled case law›',criterio_relevante:'‹Criterio relevante, no obligatorio¦Relevant criterion, not binding›'};
const CONT={texto_identico:'‹El artículo dice hoy lo mismo que cuando se decidió.¦The article says the same today as when this was decided.›',cambio_menor:'‹El artículo tuvo después un cambio menor.¦The article had a minor change afterwards.›',cambio_sustancial:'‹El artículo cambió bastante después: verifica si el criterio todavía sirve.¦The article changed a good deal afterwards: check whether the criterion still holds.›',derogado:'‹El artículo ya no está vigente.¦The article is no longer in force.›',version_interpretada_no_ingestada:'‹El artículo cambió después de esta decisión y la redacción anterior no está aquí: compara con el texto actual.¦The article changed after this decision and the earlier wording is not here: compare it with the current text.›',sin_comprobar:'‹Falta comprobar si el artículo cambió después de esta decisión.¦Whether the article changed after this decision has not been checked yet.›'};
// El tema va entre paréntesis en el título; si ahí solo hay una fecha, se usa lo que decidió
const tituloJur=j=>{const p=j.literal&&String(j.titulo||'').match(/, asunto [^,]+, ([^()]+)/);if(p)return p[1].trim();const m=String(j.titulo||'').match(/\((.+)\)\s*$/);if(m&&!/^(\d{1,2} (de )?\w+ (de )?|\w+ \d{1,2}, )\d{4}$/.test(m[1]))return m[1];
  const r=String(j.ratio||'').replace(/\s+/g,' ').replace(/^(?:\d+\)|(?:primero|único)\b)[\s.:°º-]*/i,'').split(/(?<=[a-záéíóú]{3})(?<!\b(?:arts?|incs?|n[uú]ms?|exp|res|párr|lit|disp))\. /i)[0];return r?(r.length>110?r.slice(0,r.lastIndexOf(' ',109))+'…':r):(j.titulo||j.id)};
const organo=j=>TX?.organos[j.organo]||j.organo||'';
// Aviso cuando la traducción falta o el original cambió después
const avisoTrad=x=>x.traduccion?`<div class="alertBox" style="border-color:var(--ink)">${x.traduccion==='falta'?'‹Esta página todavía no está traducida.¦Not translated yet: what follows is in Spanish.›':'‹El original cambió después de esta traducción.¦The Spanish original has changed since this translation was made.›'}</div>`:'';
const numJur=j=>j.resolucion?'Res. '+j.resolucion:(j.expediente?'Exp. '+j.expediente:'');
const textoJur=j=>[j.titulo,j.organo,j.expediente,j.resolucion,j.ratio,(j.materias||[]).map(m=>MAT.get(m)).join(' '),(j.normas||[]).map(nm).join(' ')].join(' ');
const fallosFiltrados=()=>D.jur.filter(j=>(S.j==='todas'||j.id.split('/')[0]===S.j)&&(!S.date||!j.fecha||j.fecha<=S.date)&&(!S.q||nz(textoJur(j)).includes(S.q)));
const rowJur=j=>row('j',j.id,j.id.split('/')[0],tituloJur(j),[numJur(j),fecha(j.fecha),j.vinculante?'‹precedente obligatorio¦binding precedent›':''].filter(Boolean).join(' · '));
// Linaje de un artículo: la misma disposición aunque haya cambiado de versión
const linDe=id=>String(id).replace('/art/','/prov/').split('@')[0];
const jurDeArt=a=>D.jur.filter(j=>(j.citas||[]).some(c=>c.articulo_id===a.id||c.version_actual_id===a.id||c.linaje_id===(a.linaje_id||linDe(a.id))));
const jurHtml=(l,t)=>l.length?`<h3><span>${t}</span><span>${l.length}</span></h3>${l.slice(0,60).map(j=>`<div class="fallo" data-t="j" data-id="${esc(j.id)}"><span class="v">${esc(numJur(j))} · ${esc(fecha(j.fecha))}${j.vinculante?' · <b>‹Obligatorio¦Binding›</b>':''}</span>${esc(tituloJur(j))}</div>`).join('')}`:'';
const JTXT=new Map();
function showJur(j){
  setWide(false);
  const cod=j.id.split('/')[0],hp='j='+encodeURIComponent(j.id);
  const url=/^https?:\/\//.test(j.url||'')?`<a href="${esc(j.url)}" target="_blank" rel="noopener">‹Texto oficial¦Official text›</a>`:'';
  const citas=(j.citas||[]).map(c=>`<div class="fallo" data-t="a" data-id="${esc(c.articulo_id||String(c.linaje_id).replace('/prov/','/art/')+'@')}"><span class="v">${esc(nm(normOf(String(c.linaje_id).split('/prov/')[0])))}${c.numeracion_citada?' · ‹citado como¦cited as› '+esc(an(c.numeracion_citada)):''}</span>${esc(AN(String(c.linaje_id).split('/prov/')[1]||''))}${CONT[c.continuidad]?`<q>${CONT[c.continuidad]}</q>`:''}</div>`).join('');
  const conCita=new Set((j.citas||[]).map(c=>String(c.linaje_id).split('/prov/')[0]));
  const otras=(j.normas||[]).filter(n=>!conCita.has(n)&&N.has(n));
  $('#ins').innerHTML=`<div class="doc-shell narrow">${navBarHtml(hp)}<div class="ih" style="border-top:10px solid ${jcol(cod)}"><div class="kick">${esc(organo(j))}</div><h2>${esc(tituloJur(j))}</h2></div>
  <div class="lead">${[numJur(j),fecha(j.fecha),FUERZA[j.fuerza]||'',url].filter(Boolean).map(x=>x===url?x:esc(x)).join(' · ')}</div>
  ${j.estado_doctrina&&j.estado_doctrina!=='vigente'?`<div class="alertBox"><b>‹Este criterio ya no se sigue¦This criterion is no longer followed›</b> (${esc(est(j.estado_doctrina))}).</div>`:''}
  ${j.ratio&&!j.literal?`<h3><span>‹Qué decidió¦What it decided›</span></h3><div class="sum">${md(j.ratio)}</div>`:''}
  ${citas?`<h3><span>‹Artículos que aplicó¦Articles it applied›</span><span>${j.citas.length}</span></h3>${citas}`:''}
  ${otras.length?`<h3><span>${citas?'‹Otras normas¦Other laws›':'‹Normas que aplicó¦Laws it applied›'}</span><span>${otras.length}</span></h3>${otras.map(n=>`<div class="mini" data-t="n" data-id="${esc(n)}"><span>‹NORMA¦LAW›</span><span>${esc(nm(n))}</span></div>`).join('')}`:''}
  <h3><span>${j.literal?'‹Lo que decidió, con las palabras del tribunal¦What it decided, in the court’s own words›':'‹Resumen del caso¦Summary of the case›'}</span></h3><div class="prose" id="jtxt">${JTXT.has(j.id)?md(JTXT.get(j.id)):'‹Cargando…¦Loading…›'}</div>
  <details class="tec"><summary>‹Datos técnicos y fuente¦Technical data and source›</summary>${kv([['‹Expediente¦Case file›',j.expediente],['‹Resolución¦Decision›',j.resolucion],['‹Publicada¦Published›',fecha(j.fecha_publicacion)],['‹Fuente¦Source›',j.fuente],['‹Materias¦Topics›',(j.materias||[]).map(m=>MAT.get(m)||m).join(' · ')],['‹Identificador¦Identifier›',`<code>${esc(j.id)}</code>`,1]])}</details></div>`;
  bindNavBar(hp);
  if(!JTXT.has(j.id))fetch(RAIZ+DOCS+'jur/'+encodeURIComponent(j.slug)+'.json').then(r=>{if(!r.ok)throw 0;return r.json()}).then(b=>{JTXT.set(j.id,b.contenido_md||'');j.traduccion=b.traduccion;if(b.citas?.length){j.citas=b.citas;if(S.sel?.id===j.id){showJur(j);if(b.traduccion)$('#jtxt').insertAdjacentHTML('beforebegin',avisoTrad(b));return}}if(S.sel?.id===j.id&&b.traduccion&&$('#jtxt'))$('#jtxt').insertAdjacentHTML('beforebegin',avisoTrad(b));if(S.sel?.id===j.id&&$('#jtxt'))$('#jtxt').innerHTML=md(b.contenido_md)}).catch(()=>{if($('#jtxt'))$('#jtxt').textContent='‹No se pudo cargar el resumen. El enlace al texto oficial está arriba.¦The summary could not be loaded. The link to the official text is above.›'});
}
// Corregir sin cuenta ni IA: el servidor lo coteja al momento y responde qué falta
const misAvisos=()=>{try{return JSON.parse(localStorage.getItem('avisos')||'{}')}catch(_){return{}}};
const avisoYa=id=>{const v=misAvisos()[id];return v&&/^https:\/\/github\.com\/[\w.\/-]+$/.test(v.u||'')?`<p class="aviYa">‹Avisaste de un error aquí el¦You reported a mistake here on› ${fecha(v.f)}. <a href="${esc(v.u)}" target="_blank" rel="noopener">‹Ver cómo va¦See its progress›</a></p>`:''};
const avisoHtml=(id,url,art)=>SITIO.mcp_url?`${avisoYa(id)}<details class="avi"><summary>${art?'‹Corregir este artículo¦Correct this article›':'‹Avisar de un error o de un artículo que falta¦Report a mistake or a missing article›'}</summary><form data-aviso="${esc(id)}">
  <p>‹No necesitas cuenta. Copia de la fuente oficial la frase que demuestra el error y pégala aquí. Tu aviso será público.¦You do not need an account. Copy the sentence that proves the mistake from the official source and paste it here. Your report will be public.›</p>
  <label>‹¿Qué está mal?¦What is wrong?›<select name="que">${art?'<option value="texto">‹El texto no coincide con la fuente¦The text does not match the source›</option>':''}<option value="falta">‹Falta un artículo o una parte¦An article or part of one is missing›</option><option value="vigencia">‹Ya no rige o cambió¦No longer in force, or changed›</option><option value="fecha">‹La fecha está mal¦The date is wrong›</option><option value="otro">‹Otra cosa¦Something else›</option></select></label>
  ${art?`<label>‹Lo que dice aquí y está mal¦What it says here that is wrong› <small>‹Si falta algo, déjalo vacío.¦If something is missing, leave this empty.›</small><textarea name="dice_aqui" rows="2" maxlength="3000"></textarea></label>`:''}
  <label>‹Lo que dice la fuente oficial¦What the official source says› <small>‹La oración completa, o el título o la parte que falta, copiada tal cual.¦The whole sentence, or the heading or part that is missing, copied exactly.›</small><textarea name="dice_fuente" rows="4" maxlength="6000"></textarea></label>
  <label>‹Enlace a la fuente oficial¦Link to the official source›<input name="enlace" type="url" maxlength="500" value="${esc(url||'')}"></label>
  <label>‹Algo más que debamos saber¦Anything else we should know› <small>‹Opcional¦Optional›</small><textarea name="explicacion" rows="2" maxlength="2000"></textarea></label>
  <label>‹Tu nombre, si quieres firmar¦Your name, if you want to sign› <small>‹Opcional¦Optional›</small><input name="nombre" maxlength="80" autocomplete="name"></label>
  <input class="trampa" name="web" tabindex="-1" autocomplete="off" aria-hidden="true">
  <button class="cta" type="submit">‹Enviar¦Send›</button><div role="status"></div></form></details>`:'';
document.addEventListener('mousedown',e=>{ // si alguien marcó una frase antes de abrir el formulario, ya va escrita
  const s=e.target.closest('details.avi>summary');if(!s)return;
  const t=String(getSelection()||'').trim(),c=s.parentNode.querySelector('[name=dice_aqui]');if(c&&!c.value&&t.length>8)c.value=t});
document.addEventListener('submit',async e=>{
  const f=e.target.closest('form[data-aviso]');if(!f)return;e.preventDefault();
  const b=f.querySelector('button'),r=f.querySelector('[role=status]'),d=Object.fromEntries(new FormData(f));d.objeto_id=f.dataset.aviso;
  const di=t=>{r.innerHTML='<p></p>';r.firstChild.textContent=t};
  b.disabled=true;di('‹Comparando con el texto guardado…¦Comparing with the stored text…›');
  try{
    const q=await fetch(SITIO.mcp_url.replace(/\/mcp\/?$/,'')+'/avisos',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(d)}),x=await q.json();
    if(q.status===429)di('‹Llegaron muchos avisos desde tu conexión. Vuelve a intentarlo en una hora.¦Many reports came from your connection. Try again in an hour.›');
    else if(!q.ok||x.error)di('‹No se pudo enviar ahora. Lo que escribiste sigue aquí: vuelve a intentarlo en un rato.¦It could not be sent right now. What you wrote is still here: try again in a while.›');
    else{
      const en=document.documentElement.lang==='en',li=(x.puntos||[]).map(p=>`<li class="${esc(p.estado)}">${esc(en?p.en:p.es)}</li>`).join('');
      const u=/^https:\/\/github\.com\/[\w.\/-]+$/.test(x.pull_request||'')?x.pull_request:'';
      r.innerHTML=`<p><b>${x.enviado?'‹Recibido. Gracias.¦Received. Thank you.›':x.valido?'‹Todo en orden, pero no se pudo enviar.¦Everything checks out, but it could not be sent.›':'‹Todavía no se envió. Falta esto:¦Not sent yet. This is missing:›'}</b></p><ul>${li}</ul>${u?`<p>‹Antes de cambiar el texto, alguien compara tu aviso con la fuente oficial. Puedes ver qué respondió en¦Before the text changes, someone compares your report with the official source. You can see the answer on› <a href="${esc(u)}" target="_blank" rel="noopener">‹la página de tu aviso¦the page of your report›</a>‹, sin cuenta. Está en GitHub, donde se guarda el proyecto. El enlace también queda en este artículo si vuelves desde este navegador.¦, without an account. It is on GitHub, where the project is kept. The link also stays on this article if you come back in this browser.›</p>`:''}`;
      if(x.enviado){b.hidden=true;f.querySelectorAll('input,textarea,select').forEach(c=>c.disabled=true);
        if(u)try{localStorage.setItem('avisos',JSON.stringify({...misAvisos(),[d.objeto_id]:{u,f:new Date().toISOString().slice(0,10)}}))}catch(_){}}
    }
  }catch(_){di('‹No se pudo conectar. Lo que escribiste sigue aquí: vuelve a intentarlo en un rato.¦Could not connect. What you wrote is still here: try again in a while.›')}
  b.disabled=false});
function showArt(a){
  setWide(false);
  const intra=(INTRA.get(a.norma_id)||[]).filter(e=>e.origen_id===a.id||e.destino_id===a.id),u=N.get(a.norma_id)?.url_oficial,oficial=/^https?:/.test(u||'')?u:'';
  $('#ins').innerHTML=`<div class="doc-shell narrow">${navBarHtml('')}${HIST.length&&HIST[HIST.length-1].id===a.norma_id?'':`<button class="back" data-t="n" data-id="${esc(a.norma_id)}">← ${esc(nm(a.norma_id))}</button>`}<div class="ih" style="border-top:10px solid ${jcol(a.jurisdiccion)}"><div class="kick">${esc(AN(a.numero_articulo))}</div><h2>${esc(a.titulo_articulo||AN(a.numero_articulo))}</h2></div>
  ${kv([['‹Estado¦Status›',est(a.estado)],['‹Esta versión rige¦This version in force›',rige(a)],...(oficial?[['‹Texto oficial¦Official text›',`<a href="${esc(oficial)}" target="_blank" rel="noopener">‹Abrir la fuente¦Open the source›</a>`,1]]:[]),['‹Código en IusGraph¦Code in IusGraph›',`<code>${esc(a.id)}</code>`,1]])}${a.cotejo?`<div class="alertBox"><b>‹Por comprobar.¦Not checked yet.›</b> ${a.nota?esc(a.nota):'‹Un programa armó esta redacción con las notas de la fuente. Compárala con el texto oficial antes de citarla.¦A program put this wording together from the notes of the source. Compare it with the official text before you quote it.›'}</div>`:a.nota?`<p class="nota">‹Sobre la fecha¦About the date›: ${esc(a.nota)}</p>`:''}<div class="prose">${md(a.contenido_md)}</div>
  ${avisoHtml(a.id,N.get(a.norma_id)?.url_oficial,true)}
  ${jurHtml(jurDeArt(a),'‹Cómo lo han aplicado¦How it has been applied›')}
  ${intra.length?`<h3><span>‹Relaciones internas¦Relations inside this law›</span><span>${intra.length}</span></h3>${intra.slice(0,80).map(e=>{const out=e.origen_id===a.id;return`<div class="mini rl" data-t="e" data-id="${esc(e.id)}"><span style="${e.tipo==='EXCEPCIONA'?'color:var(--anti)':''}">${esc(out?verbo(e.tipo)+' →':'← '+verbo(e.tipo))}</span><span>${esc(lbl(out?e.destino_id:e.origen_id))}</span></div>`}).join('')}`:''}</div>`;
  bindNavBar('');
}
async function showWiki(meta){
  if(!meta)return;
  const hp='w='+encodeURIComponent(meta.slug)+(S.solo?'&solo=1':'');
  $('#ins').innerHTML=`<div class="doc-shell">${navBarHtml(hp)}<div class="ih" style="border-top:10px solid var(--ink)"><div class="kick">‹Wiki jurídica · cargando…¦Legal wiki · loading…›</div><h2>${esc(meta.titulo)}</h2></div><div class="more">‹Cargando página wiki…¦Loading the wiki page…›</div></div>`;
  bindNavBar(hp);
  let w;
  try{w=await loadWiki(meta.slug)}catch(err){$('#ins').innerHTML=`<div class="doc-shell">${navBarHtml('')}<div class="ih" style="border-top:10px solid var(--anti)"><h2>‹No se pudo cargar la wiki¦The wiki page could not be loaded›</h2></div><div class="more">${esc(String(err.message||err))}</div></div>`;bindNavBar('');return}
  if(!S.sel||S.sel.t!=='w'||S.sel.id!==meta.slug)return;
  const st=w.estado_calculado==='requiere_revision'?'‹Requiere revisión¦Needs review›':'‹Sin cambios en lo que cita¦No changes in what it cites›';
  const alertasHtml=(w.alertas||[]).length?`<div class="alertBox"><b>‹Algo cambió desde que se escribió esta página¦Something changed since this page was written› (${w.alertas.length}):</b><ul>${w.alertas.map(a=>`<li><code>${esc(a.target_id)}</code> — ${esc(TX?lbl(a.target_id):a.detalle||a.motivo)}</li>`).join('')}</ul></div>`:'';
  const sug=w.sugerencias||[];
  const sugHtml=sug.length?`<details class="sugBox"><summary>${sug.length===1?'‹1 norma o sentencia del tema no está citada aquí¦1 law or judgment on this topic is not cited here›':sug.length+' ‹normas o sentencias del tema no están citadas aquí¦laws or judgments on this topic are not cited here›'}</summary>${sug.slice(0,40).map(a=>`<div class="mini"${N.has(a.target_id)?` data-t="n" data-id="${esc(a.target_id)}"`:''}><span>${esc(TX?lbl(a.target_id):a.detalle)}</span></div>`).join('')}</details>`:'';
  const parsed=md(w.contenido_md,{withToc:true,foldEvol:true});
  const tocItems=parsed.toc.map(x=>`<li><a data-jump="${x.id}">${esc(x.title)}</a></li>`).join('');
  const tocHtml=parsed.toc.length>2?`<div class="toc toc-inline"><div class="tt">‹Contenido¦Contents›</div><ol>${tocItems}</ol></div>`:'';
  const relW=w.wikis_relacionadas||[];
  const backW=w.enlazada_desde||[];
  const renderWCard=x=>`<div class="wcard${x.existe===false?' miss':''}"${x.existe===false?'':` data-t="w" data-id="${esc(x.slug)}"`}><div class="wr">${esc(RELWIKI[x.relacion]||x.relacion||'‹Relacionada¦Related›')}</div><div class="wt">${esc(x.titulo)}</div>${x.nota?`<div class="wn">${esc(x.nota)}</div>`:''}</div>`;
  const redWikiHtml=(relW.length?`<h3><span>‹Wikis relacionadas¦Related pages›</span><span>${relW.length}</span></h3>${relW.map(renderWCard).join('')}`:'')
    +(backW.length?`<h3><span>‹Enlazada desde¦Linked from›</span><span>${backW.length}</span></h3>${backW.map(renderWCard).join('')}`:'');
  const hasRail=parsed.toc.length>2||relW.length>0||backW.length>0;
  const railHtml=hasRail?`<aside class="wiki-rail">${parsed.toc.length>2?`<div class="rt">‹Contenido¦Contents›</div><ol>${tocItems}</ol>`:''}${relW.length?`<div class="rt">‹Wikis relacionadas¦Related pages› (${relW.length})</div>${relW.map(renderWCard).join('')}`:''}${backW.length?`<div class="rt">‹Enlazada desde¦Linked from› (${backW.length})</div>${backW.map(renderWCard).join('')}`:''}</aside>`:'';
  const secBtns=S.solo
    ?`<button class="cta sec" id="btnWikiHome" style="width:auto;white-space:nowrap">‹Todas las wikis¦All pages›</button>`
    :`<button class="cta sec" id="btnWikiSolo" style="width:auto;white-space:nowrap" title="‹Leer sin el mapa¦Read without the map›">‹Leer sin mapa¦Read without map›</button><button class="cta sec" id="btnWikiWide" style="width:auto;white-space:nowrap">${S.wide?'‹Vista normal¦Normal view›':'‹Ampliar¦Widen›'}</button>`;
  const porArt=new Map();(w.citas||[]).forEach(c=>porArt.set(c.articulo_id,[...(porArt.get(c.articulo_id)||[]),c.frase]));
  const citasHtml=porArt.size?`<details class="citasW"><summary>‹Las frases de la ley en que se apoya esta página¦The passages of the law this page relies on› (${(w.citas||[]).length})</summary>${TX?'<p>Laws are shown in their official language.</p>':''}${[...porArt].map(([id,fs])=>`<div><b>${lk('a',id,lbl(id))}</b>${fs.map(f=>`<blockquote lang="es">${esc(f)}</blockquote>`).join('')}</div>`).join('')}</details>`:'';
  const colsHtml=(w.colaboradores||[]).map(fmtColab).filter(Boolean).join(' · ');
  $('#ins').innerHTML=`<div class="doc-shell">${navBarHtml(hp)}<div class="ih" style="border-top:10px solid ${w.estado_calculado==='requiere_revision'?'var(--anti)':'var(--ink)'}"><div class="kick">Wiki · ${esc(st)} · ‹escrita al¦written as of› ${esc(fecha(w.fecha_corte)||'—')}</div><h2>${esc(w.titulo)}</h2></div>
  <div class="ctaRow">
    <button class="cta" id="btnWikiGraph"><span>‹Ver el mapa de sus¦See the map of its› ${(w.dependencias_normas||[]).length} ‹normas¦laws›</span></button>
    ${secBtns}
  </div>
  ${avisoTrad(w)}${alertasHtml}${sugHtml}
  ${kv([['‹Jurisdicciones¦Jurisdictions›',(w.jurisdicciones||[]).map(x=>x.toUpperCase()).join(' · ')],['‹Materias¦Topics›',(w.materias||[]).map(m=>MAT.get(m)||m.replace(/^materia\//,'')).join(' · ')],['‹Colaboradores¦Contributors›',colsHtml,1],['‹Normas citadas¦Laws cited›',(w.dependencias_normas||[]).map(id=>lk('n',id,nm(id))).join(' · '),1]])}
  <div class="wiki-grid${hasRail?' has-rail':''}">
    <div class="wiki-main">
      ${tocHtml}
      <div class="prose">${parsed.html}</div>
      ${citasHtml}
      ${redWikiHtml?`<div class="red-inline">${redWikiHtml}</div>`:''}
    </div>
    ${railHtml}
  </div></div>`;
  bindNavBar(hp);
  $('#btnWikiGraph').onclick=()=>{
    verMapa(()=>{enterBoard(w.dependencias_normas||[],sinPais(w.titulo));open('w',w.slug,false,true)});
  };
  if($('#btnWikiWide'))$('#btnWikiWide').onclick=()=>{setWide(!S.wide);$('#btnWikiWide').textContent=S.wide?'‹Vista normal¦Normal view›':'‹Ampliar¦Widen›'};
  if($('#btnWikiSolo'))$('#btnWikiSolo').onclick=()=>setMode('wiki');
  if($('#btnWikiHome'))$('#btnWikiHome').onclick=()=>{S.sel=null;history.replaceState(null,'','#wiki');renderList();showWikiHome()};
  document.querySelectorAll('a[data-jump]').forEach(a=>{a.onclick=()=>{const el=document.getElementById(a.dataset.jump);if(el)el.scrollIntoView({behavior:'smooth',block:'start'})}});
}
const CRIT={lex_superior:'‹La norma de mayor rango prevalece (lex superior)¦The higher-ranking law prevails (lex superior)›',lex_specialis:'‹La norma especial prevalece sobre la general (lex specialis)¦The special law prevails over the general one (lex specialis)›',lex_posterior:'‹La norma más reciente prevalece (lex posterior)¦The more recent law prevails (lex posterior)›',competencia:'‹Decide a qué autoridad le toca regular (competencia)¦It depends on which authority has the power to regulate›',ponderacion_principios:'‹Se pesan los principios en juego (ponderación)¦The principles at stake are weighed against each other›'};
function showAnti(x){
  setWide(false);
  const wList=wikisDeAnti(x.id);
  const side=id=>{const nid=normOf(id),n=N.get(nid),a=A.get(id);const art=a?`${AN(a.numero_articulo)} · ${per(a)}`:'';return`<div data-t="${a?'a':'n'}" data-id="${esc(a?id:nid)}" style="border-top:8px solid ${jcol(n?.jurisdiccion)}"><div class="kick">${esc(art)}</div><div class="t">${esc(n?(n.nombre_corto||n.titulo):id)}</div>${a?`<div class="t" style="opacity:.75">${esc(a.titulo_articulo||'')}</div>`:''}${x.prevalece_id===id?'<div class="p">‹Prevalece¦Prevails›</div>':''}</div>`};
  $('#ins').innerHTML=`<div class="doc-shell narrow">${navBarHtml('')}<div class="ih" style="border-top:10px solid var(--anti)"><div class="kick">‹Normas que se contradicen¦Laws that contradict each other›</div><h2>${esc(x.titulo)}</h2></div><div class="vs">${side(x.norma_a_id)}${side(x.norma_b_id)}</div>
  ${kv([['‹Estado¦Status›',x.estado==='resuelta'?'‹Resuelta¦Settled›':'‹En debate¦Still debated›'],['‹Prevalece¦Prevails›',x.prevalece_id?lk('n',x.prevalece_id,lbl(x.prevalece_id)):'‹Sin definir¦Not settled›',1]])}
  ${wList.length?`<h3><span>‹En las wikis¦In the wiki›</span><span>${wList.length}</span></h3>${wList.map(w=>`<div class="mini" data-t="w" data-id="${esc(w.slug)}"><span>WIKI</span><span>${esc(w.titulo)}</span></div>`).join('')}`:''}
  <div class="hint" style="padding-top:14px">‹Una antinomia aparece cuando dos normas vigentes dan respuestas distintas al mismo caso.¦A conflict appears when two laws in force give different answers to the same case.› ${x.estado==='resuelta'?'‹Aquí hay una regla que indica cuál se aplica.¦Here a rule says which one applies.›':'‹Aquí todavía se discute cuál se aplica.¦Here it is still debated which one applies.›'}</div>
  <h3><span>‹Criterios de solución¦Ways to settle it›</span><span>${(x.criterios||[]).length}</span></h3><ul class="crit">${(x.criterios||[]).map(c=>`<li>${esc(typeof c==='string'?(CRIT[c]||c.replace(/_/g,' ')):JSON.stringify(c))}</li>`).join('')}</ul>
  ${avisoTrad(x)}<h3><span>‹Análisis¦Analysis›</span></h3><div class="prose">${md(x.analisis_md)}</div><details class="tec"><summary>‹Datos técnicos¦Technical data›</summary>${kv([['‹Tipo¦Type›',esc(est(x.tipo_antinomia)),1],['‹Identificador¦Identifier›',`<code>${esc(x.id)}</code>`,1]])}</details></div>`;
  bindNavBar('');
}
function showEdge(e){
  setWide(false);
  const T=TIPOS[String(e.tipo||'').toUpperCase()]||[verbo(e.tipo),''];
  const fin=id=>{const a=A.get(id),n=N.get(normOf(id));const t=a||String(id).includes('/art/')?'a':'n',ref=t==='a'?id:normOf(id);
    const sub=a?[a.titulo_articulo,'‹vigente¦in force› '+per(a)+(a.estado&&!/vigente/i.test(a.estado)?' · '+est(a.estado):'')].filter(Boolean).join(' · '):(n?n.titulo:'');
    return`<div class="end" data-t="${t}" data-id="${esc(ref)}" style="color:${jcol(n?.jurisdiccion)}">${esc(lbl(id))}</div><div class="sub">${esc(sub)}</div>`};
  const anclaEn=e.ancla_en==='destino'?e.destino_id:e.origen_id;
  const cita=e.ancla_texto?`<h3><span>‹Dónde lo dice¦Where it says so›</span></h3><div class="quote"><span class="src">‹Texto de¦Text of› ${esc(lbl(anclaEn))}</span>«${esc(e.ancla_texto)}»</div>`
    :(e.ancla_en==='ninguna'?`<h3><span>‹Dónde lo dice¦Where it says so›</span></h3><div class="hint">‹Relación implícita: no hay una remisión expresa en el texto; se sustenta en la explicación de abajo.¦Implied relation: the text has no express reference; it rests on the explanation below.›</div>`:'');
  $('#ins').innerHTML=`<div class="doc-shell narrow">${navBarHtml('')}${e.vigencia_historica?'<div class="ih"><div class="kick" style="margin:0">‹Relación histórica: describe una versión que ya no rige.¦Historical relation: it describes a version no longer in force.›</div></div>':''}
  <div class="rel">${fin(e.origen_id)}<div class="verb">${esc(T[0])} ↓</div>${fin(e.destino_id)}</div>
  ${T[1]?`<h3><span>‹Qué significa¦What this means:› «${esc(T[0])}»</span></h3><div class="hint">${esc(T[1])}</div>`:''}
  ${cita}
  ${e.justificacion?`<h3><span>‹Explicación¦Explanation (in Spanish)›</span></h3><div class="sum">${md(e.justificacion)}</div>`:''}
  ${kv([['‹Quién la estableció¦Who established it›',CONF[e.nivel_confianza]||e.nivel_confianza],['‹Vía¦By way of›',e.via&&VIA[e.via]?VIA[e.via]:''],['‹Identificador¦Identifier›',`<code>${esc(e.id)}</code>`,1]])}</div>`;
  bindNavBar('');
}
function showGrupo(g){
  setWide(false);
  const T=TIPOS[String(g.tipo||'').toUpperCase()]||[verbo(g.tipo),''];
  $('#ins').innerHTML=`<div class="doc-shell narrow">${navBarHtml('')}<div class="ih"><div class="kick" style="margin:0">${g.ids.length} ‹relaciones del mismo tipo entre estas dos normas¦relations of the same kind between these two laws›</div></div>
  <div class="rel"><div class="end" data-t="n" data-id="${esc(g.s)}" style="color:${jcol(N.get(g.s)?.jurisdiccion)}">${esc(nm(g.s))}</div><div class="verb">${esc(T[0])} ↓</div><div class="end" data-t="n" data-id="${esc(g.t)}" style="color:${jcol(N.get(g.t)?.jurisdiccion)}">${esc(nm(g.t))}</div></div>
  ${T[1]?`<h3><span>‹Qué significa¦What this means:› «${esc(T[0])}»</span></h3><div class="hint">${esc(T[1])}</div>`:''}
  <h3><span>‹Artículo por artículo¦Article by article›</span><span>${g.ids.length}</span></h3>${[...g.ids].map(i=>{const e=E.get(i);
    return`<div class="mini rl" data-t="e" data-id="${esc(i)}"><span>${esc(lbl(e.origen_id))} →</span><span>${esc(lbl(e.destino_id))}</span></div>`}).join('')}</div>`;
  bindNavBar('');
}
function histLabel(sel){
  if(!sel)return'';
  if(sel.t==='w')return W.get(sel.id)?.titulo||sel.id;
  if(sel.t==='n')return nm(sel.id);
  if(sel.t==='a')return lbl(sel.id);
  if(sel.t==='x')return X.get(sel.id)?.titulo||'‹Antinomia¦Conflict›';
  if(sel.t==='j')return J.has(sel.id)?tituloJur(J.get(sel.id)):'‹Resolución¦Decision›';
  if(sel.t==='m')return tema(sel.id)?.nombre||'‹Tema¦Topic›';
  return '‹Relación¦Relation›';
}
const TABDE={w:'wiki',x:'antinomias',j:'fallos'};
async function open(t,id,center,skipHist){
  if(t==='a'&&!A.has(id)&&String(id).includes('/art/')){
    const nid=normOf(id);
    if(N.has(nid)){try{await loadNorma(nid)}catch(_){}}
    if(!A.has(id)){
      const slug=String(id).split('/art/')[1]?.split('@')[0];
      const match=(ART.get(nid)||[]).find(x=>x.id.startsWith(nid+'/art/'+slug+'@')&&!x.vigente_hasta)||(ART.get(nid)||[]).find(x=>x.id.startsWith(nid+'/art/'+slug+'@'));
      if(match)id=match.id;
    }
  }
  const map={n:N,a:A,x:X,e:E,g:G,w:W,j:J},o=t==='m'?tema(id):map[t]?.get(id);if(!o)return;
  if(S.mode==='inicio'){setMode('wiki',{leer:true});selectTab(TABDE[t]||'normas')}
  if(!skipHist&&S.sel&&(S.sel.t!==t||S.sel.id!==id)){
    HIST.push({t:S.sel.t,id:S.sel.id,label:histLabel(S.sel)});
    if(HIST.length>25)HIST.shift();
  }
  S.sel={t,id};if(cy)cy.$(':selected').unselect();
  if(t==='w')history.replaceState(null,'','#w='+encodeURIComponent(id)+(S.solo?'&solo=1':''));
  else if(['n','a','x','m','j'].includes(t))history.replaceState(null,'','#'+(t==='m'?'t':t)+'='+encodeURIComponent(id)+(S.solo?'':'&mapa=1'));
  let node;
  if(t==='w'){showWiki(o);renderList();$('#ins').scrollTop=0;return}
  if(t==='m'){S.solo?showTema(o):mapaTema(id);renderList();$('#ins').scrollTop=0;return}
  if(t==='j'&&!S.solo){showJur(o);renderList();$('#ins').scrollTop=0;return}
  if(S.solo){({n:showNorma,a:showArt,x:showAnti,e:showEdge,g:showGrupo,j:showJur})[t](o);$('#ins').scrollTop=0;if(matchMedia('(max-width:760px)').matches)scrollTo(0,0);renderList();return}
  if(t==='n'&&!S.scope&&S.foco!==id){showNorma(o);verVecinas(id);$('#ins').scrollTop=0;renderList();return}
  if(t==='n'){showNorma(o);node=cy.getElementById(id)}
  else if(t==='a'){showArt(o);node=S.scope?cy.getElementById(id):cy.getElementById(o.norma_id)}
  else{t==='x'?showAnti(o):t==='g'?showGrupo(o):showEdge(o);const ed=cy.getElementById(t==='g'?id:(t==='x'?'x:':'e:')+id);if(ed.nonempty()){reset();cy.elements().not('.slab').addClass('faded');ed.union(ed.connectedNodes()).removeClass('faded').addClass('hl');ed.select()}}
  if(!S.solo&&node&&node.nonempty()&&!node.hasClass('off')){ego(node);if(center)cy.animate({center:{eles:node},duration:260})}
  $('#ins').scrollTop=0;renderList();
}
function apply(){renderList();if(S.mode==='inicio')return;if(!S.solo)applyGraph();else if(!S.sel)showWikiHome();else if(S.sel.t==='m')showTema(tema(S.sel.id))}
function counts(){const c=D.counts||{},n=(k,v,s,p)=>v?`<span${k?' class="x"':''}><b>${fmt(v)}</b>${v===1?s:p}</span>`:'';$('#counts').innerHTML=n(0,c.normas??D.normas.length,'‹norma¦law›','‹normas¦laws›')+n(0,c.aristas??D.aristas.length,'‹relación¦relation›','‹relaciones¦relations›')+(DATOS_AL?`<span>‹Datos al¦Data as of› ${DATOS_AL}</span>`:'')}
function theme(t){document.documentElement.dataset.theme=t;$('#theme').textContent=t==='noche'?'‹Día¦Day›':'‹Noche¦Night›';localStorage.setItem('lx-theme',t);if(cy)cy.style(style())}
theme(localStorage.getItem('lx-theme')==='noche'?'noche':'concreto');
$('#theme').onclick=()=>theme(document.documentElement.dataset.theme==='noche'?'concreto':'noche');
$('#q').oninput=e=>{S.q=nz(e.target.value.trim());apply()};
$('#date').onchange=e=>{S.date=e.target.value;if(S.scope)renderNormaGraph(S.scope);else{apply();relayout()}};
function relayout(){if(S.solo||!cy)return;if(S.scope){document.querySelector('.tools button[data-a="cose"].on')?run(COSE_ART):gridArticulos();return}document.querySelector('.tools button[data-a="cose"].on')?run(COSE):niveles()}
$('#seg').onclick=e=>{const b=e.target.closest('button');if(!b)return;S.j=b.dataset.j;document.querySelectorAll('#seg button').forEach(x=>x.classList.toggle('on',x===b));apply();if(!S.scope)relayout()};
$('#modeSw').onclick=e=>{const b=e.target.closest('button');if(b)b.dataset.mode==='inicio'?(ultimaQ='',setModeLimpio('inicio')):setMode(b.dataset.mode)};
$('#tabs').onclick=e=>{const b=e.target.closest('button');if(!b)return;selectTab(b.dataset.tab)};
function selectTab(tab){S.tab=tab;marcarModo();document.querySelectorAll('#tabs button').forEach(x=>x.classList.toggle('on',x.dataset.tab===tab));renderList();$('#list').scrollTop=0}
window.addEventListener('keydown',e=>{
  if(e.key==='/'&&document.activeElement.tagName!=='INPUT'){e.preventDefault();const i=S.mode==='inicio'?$('#hq'):$('#q');i.focus();i.select()}
  else if(e.key==='Escape'&&document.activeElement===$('#q')){$('#q').value='';S.q='';apply();$('#q').blur()}
});
let modoPendiente='';
// Dentro de la app, los enlaces externos se abren en el navegador del usuario
if(new URLSearchParams(location.search).has('app')&&window.parent!==window)document.addEventListener('click',e=>{const a=e.target.closest?.('a[target="_blank"]');if(!a||!/^https?:/.test(a.href))return;e.preventDefault();window.parent.postMessage({type:'iusgraph:abrir',url:a.href},'*')});
window.addEventListener('message',e=>{
  const msg=e.data;if(!msg||typeof msg!=='object')return;
  if(msg.type==='iusgraph:theme'){theme(document.documentElement.dataset.theme==='noche'?'concreto':'noche');return}
  if(!D){modoPendiente=msg.mode||modoPendiente;return}
  if(msg.type==='iusgraph:mode'&&msg.mode){if(msg.mode!==modoVisible())msg.mode==='inicio'?setModeLimpio('inicio'):setMode(msg.mode);return}
  if(msg.type==='iusgraph:tab'&&msg.tab){
    if(msg.tab==='wiki')setMode('wiki');
    else{if(S.mode!=='grafo')setMode('grafo',{keepTab:true});selectTab(msg.tab)}
  }
});
$('#clear').onclick=()=>{
  const m=S.mode;HIST.length=0;
  S={...S0(),tab:m==='wiki'?'wiki':'normas'};
  $('#q').value='';$('#date').value='';
  document.querySelectorAll('#seg button').forEach(x=>x.classList.toggle('on',x.dataset.j==='todas'));
  document.querySelectorAll('#tabs button').forEach(x=>x.classList.toggle('on',x.dataset.tab===S.tab));
  syncToolToggles();if(cy){cy.destroy();cy=null}
  setMode(m);if(m==='grafo')renderList();
};
$('#btnBackMap').onclick=()=>volverMapa();
$('#home').onclick=e=>{const ir=e.target.closest('[data-tab-ir]');if(ir){setMode('wiki',{leer:true});selectTab(ir.dataset.tabIr);if(D.jur[0])open('j',D.jur[0].id);return}const r=e.target.closest('[data-t]');if(r)open(r.dataset.t,r.dataset.id,true)};
$('#btnScopeAll').onclick=()=>{S.scopeAll=!S.scopeAll;if(S.scope)renderNormaGraph(S.scope)};
$('#list').onclick=e=>{const r=e.target.closest('[data-t]');if(r)open(r.dataset.t,r.dataset.id,true)};
$('#ins').onclick=e=>{const r=e.target.closest('[data-t]');if(r)open(r.dataset.t,r.dataset.id,true)};
const menuMas=v=>{$('#masOpc').classList.toggle('show',v);document.querySelector('[data-a="mas"]').setAttribute('aria-expanded',v)};
document.addEventListener('click',e=>{if(!e.target.closest('.tools'))menuMas(false)});
document.querySelector('.tools').onclick=e=>{
  const a=e.target.closest('button')?.dataset.a;if(!a)return;
  if(a==='mas'){menuMas(!$('#masOpc').classList.contains('show'));return}
  menuMas(false);
  if(a==='fit'){const vis=enMapa().union(cy.nodes('.slab').not('.hide'));if(vis.nonempty())cy.animate({fit:{eles:vis,padding:40},duration:260})}
  else if(a==='cose')run(S.scope?COSE_ART:COSE);
  else if(a==='niv')niveles();
  else if(a==='citas'){S.citas=!S.citas;syncToolToggles();if(!S.scope){applyGraph();relayout()}}
  else if(a==='todo'){if(S.scope){S.scope=null;initGraph()}S.foco=null;S.sel=null;S.board=null;reset();apply();relayout();summary()}
  else if(a==='board'){const n=S.sel&&S.sel.t==='n'?[S.sel.id]:[];S.foco=null;enterBoard(n,'‹Tu pizarra¦Your board›')}
  else if(a==='conn'){S.onlyConn=!S.onlyConn;syncToolToggles();applyGraph();relayout()}
  else if(a==='fund'){S.onlyFund=!S.onlyFund;syncToolToggles();applyGraph();relayout()}
  else cy.zoom({level:cy.zoom()*(a==='in'?1.25:.8),renderedPosition:{x:cy.width()/2,y:cy.height()/2}});
};
const fetchIndex=()=>fetch(RAIZ+'index.json').then(r=>r.ok?r.json():fetch(RAIZ+'graph_data.json').then(r2=>{if(!r2.ok)throw new Error(r2.status);return r2.json()}));
const fetchTextos=()=>DOCS?fetch(RAIZ+DOCS+'textos.json').then(r=>r.ok?r.json():null).catch(()=>null):null;
function traducir(d,x){
  TX=x;GLOS=Object.entries(x.busqueda).sort((a,b)=>b[0].length-a[0].length);
  d.materias.forEach(m=>m.nombre=x.materias[m.id]||m.nombre);
  (d.wikis||[]).forEach(w=>{const t=x.wikis[w.slug];if(t)Object.assign(w,t,{alias:[...(w.alias||[]),w.titulo,w.pregunta||'']})});
  (d.antinomias||[]).forEach(a=>Object.assign(a,x.antinomias[a.id]));
  (d.jurisprudencia||[]).forEach(j=>{const t=x.jur[j.slug];if(t){j.titulo=t.titulo||j.titulo;j.ratio=t.ratio||j.ratio}});
}
function irAlEnlace(){
  const rawHash=location.hash.slice(1),hs=new URLSearchParams(rawHash);
  const va=(t,id)=>{if(hs.get('mapa')==='1')setMode('grafo');else setMode('wiki',{leer:true});selectTab(TABDE[t]||'normas');open(t,id,true,true)};
  if(hs.get('q'))ultimaQ=hs.get('q');
  if(rawHash==='wiki'||hs.get('mode')==='wiki')setMode('wiki');
  else if(hs.has('mapa')&&!hs.get('mapa')||hs.has('red')||hs.get('mode')==='grafo')setMode('grafo');
  else if(W.has(hs.get('w')))va('w',hs.get('w'));
  else if(N.has(hs.get('g')))verMapa(()=>enterNormaGraph(hs.get('g')));
  else if(N.has(hs.get('n')))va('n',hs.get('n'));
  else if(hs.get('a'))va('a',hs.get('a'));
  else if(X.has(hs.get('x')))va('x',hs.get('x'));
  else if(J.has(hs.get('j')))va('j',hs.get('j'));
  else if(tema(hs.get('t')))hs.get('mapa')==='1'?mapaTema(hs.get('t')):va('m',hs.get('t'));
  else setMode(modoPendiente||'inicio');
}
const enlIdioma=$('#idioma');if(enlIdioma){const h=enlIdioma.getAttribute('href');enlIdioma.onclick=()=>{enlIdioma.href=h+location.hash}}
Promise.all([fetchIndex(),fetchTextos(),document.fonts.ready]).then(([d,x])=>{
  if(x)traducir(d,x);
  DATOS_AL=fecha(d.meta?.compiled_at_utc);
  D={partitioned:Boolean(d.partitioned),counts:d.counts||{},normas:d.normas||[],articulos:d.articulos||[],aristas:d.aristas||[],antinomias:d.antinomias||[],posibles:d.posibles_conflictos||[],wikis:d.wikis||[],jur:d.jurisprudencia||[]};
  if(d.sitio)SITIO=d.sitio;
  if(d.jurisdicciones?.length)ponerPaises(d.jurisdicciones);
  document.title=SITIO.nombre+' — ‹¿Qué dice la ley?¦What does the law say?›';$('#marca').textContent=SITIO.nombre;
  if(!SITIO.pais_principal){const k={};D.normas.forEach(n=>k[n.jurisdiccion]=(k[n.jurisdiccion]||0)+1);SITIO.pais_principal=Object.keys(k).sort((a,b)=>k[b]-k[a])[0]||''}
  D.jur.forEach(j=>J.set(j.id,j));pintarPaises();document.querySelector('[data-tab="fallos"]').style.display=D.jur.length?'':'none';
  (d.materias||[]).forEach(x=>MAT.set(x.id,x.nombre));
  D.normas.forEach(n=>N.set(n.id,n));
  (D.wikis||[]).forEach(w=>W.set(w.slug,w));
  D.articulos.forEach(a=>{A.set(a.id,a);(ART.get(a.norma_id)||ART.set(a.norma_id,[]).get(a.norma_id)).push(a)});
  if(!D.partitioned)D.normas.forEach(n=>LOADED.add(n.id));
  D.antinomias.forEach(x=>X.set(x.id,x));D.aristas.forEach(e=>E.set(e.id,e));
  counts();syncToolToggles();
  irAlEnlace();
  addEventListener('hashchange',irAlEnlace);
}).catch(err=>{document.body.classList.add('home');$('#home').innerHTML=`<div class="ih" style="border-top:10px solid var(--anti)"><h2>‹No se pudieron cargar los datos¦The data could not be loaded›</h2></div><div class="hint" style="padding-top:16px">${esc(String(err.message||err))}</div>`});
</script>
</body>
</html>
"""


def _enlaces(clave: str, en: bool) -> str:
    raiz = "../" * RUTAS[clave][en].count("/")
    otros = "".join(f'<a href="{raiz}{RUTAS[k][en]}">{(a, b)[en]}</a>' for k, a, b in (
        ("inicio", "Inicio", "Home"), ("mapa", "El grafo completo", "Full graph"), ("debates", "Debates", "Debates"), ("fuentes", "Fuentes", "Sources"), ("participa", "Participa", "Contribute")))
    return (f'<nav class="masPag" aria-label="{("Más páginas", "More pages")[en]}">{otros}<a id="idioma" href="{raiz}{RUTAS[clave][not en]}" lang="{("en", "es")[en]}" '
            f'hreflang="{("en", "es")[en]}">{("English", "Español")[en]}</a></nav>')


def html_del_visor(sitio: Proyecto = OFICIAL, con_paginas: bool = False, en: bool = False) -> str:
    """La página con el nombre del sitio y los países incluidos (los de la base llegan en `index.json`).

    `con_paginas`: es el buscador de un sitio con inicio, mapa completo, Participa y fuentes; sin ellas, los enlaces no
    aparecen. Cada texto se escribe una vez como `‹español¦inglés›`."""
    paises = json.dumps([j.publica() for j in todas_jurisdicciones()], ensure_ascii=False).replace("</", "<\\/")
    datos = json.dumps(sitio.publico(), ensure_ascii=False).replace("</", "<\\/")
    raiz = "../" * RUTAS["buscar"][en].count("/") if con_paginas else "./"
    descripcion = f"{sitio.nombre} links laws to each other and to their official source." if en else sitio.descripcion
    pagina = re.sub("‹([^‹›¦]*)¦([^‹›¦]*)›", lambda m: m.group(2 if en else 1), _VIEWER_HTML)
    return (pagina.replace("__ABRE_MARCA__", f'<a class="brand" href="{raiz}{RUTAS["inicio"][en]}">' if con_paginas else '<div class="brand">')
            .replace("__CIERRA_MARCA__", "</a>" if con_paginas else "</div>").replace("__RAIZ__", raiz)
            .replace("__NOMTRAD__", json.dumps(EN_PAIS if en else {}, ensure_ascii=False))
            .replace("__NOMBRE__", html.escape(sitio.nombre)).replace("__DESCRIPCION__", html.escape(descripcion))
            .replace("__PAISES__", paises).replace("__SITIO__", datos).replace("__ENLACES__", _enlaces("buscar", en) if con_paginas else ""))


VIEWER_HTML = html_del_visor()


def export_static_web(db_path: Path, out_dir: Path, cname: str | None = None) -> dict[str, Any]:
    """Genera un sitio web 100% estático particionado (`index.json` + `normas/<slug>.json` + `wiki/<slug>.json`)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    normas_dir = out_dir / "normas"
    wiki_dir = out_dir / "wiki"
    normas_dir.mkdir(parents=True, exist_ok=True)
    wiki_dir.mkdir(parents=True, exist_ok=True)
    for old in normas_dir.glob("*.json"):
        old.unlink()
    for old in wiki_dir.glob("*.json"):
        old.unlink()

    jur_dir = out_dir / "jur"
    jur_dir.mkdir(exist_ok=True)
    for old in jur_dir.glob("*.json"):
        old.unlink()

    index_data = build_index_snapshot(db_path)
    sitio = desde_datos(index_data["sitio"])
    for en in (False, True):
        (out_dir / RUTAS["buscar"][en]).mkdir(parents=True, exist_ok=True)
        (out_dir / RUTAS["buscar"][en] / "index.html").write_text(html_del_visor(sitio, con_paginas=True, en=en), encoding="utf-8")
    paginas = exportar_paginas(db_path, out_dir, sitio, index_data)
    conn = sqlite3.connect(db_path)
    trad = de_base(conn)
    textos_jur = _textos_jur(conn)
    conn.close()
    wikis_en = []
    for sub in ("wiki", "jur"):
        shutil.rmtree(out_dir / "en" / sub, ignore_errors=True)
        (out_dir / "en" / sub).mkdir(parents=True)

    def escribe(rel: str, x: Any) -> None:
        (out_dir / rel).write_text(json.dumps(x, ensure_ascii=False), encoding="utf-8")

    for j in index_data["jurisprudencia"]:
        b = textos_jur[j["slug"]]
        escribe(f"jur/{j['slug']}.json", b)
        escribe(f"en/jur/{j['slug']}.json", traducir_jur(b, j, trad))
    (out_dir / "index.json").write_text(json.dumps(index_data, ensure_ascii=False), encoding="utf-8")

    (out_dir / "buscar.json").write_text(json.dumps(build_search_index(db_path), ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

    norma_files: list[str] = []
    for n in index_data["normas"]:
        bundle = build_norma_bundle(db_path, n["id"])
        rel = f"normas/{n['slug']}.json"
        (out_dir / rel).write_text(json.dumps(bundle, ensure_ascii=False), encoding="utf-8")
        norma_files.append(rel)

    wiki_files: list[str] = []
    for w in index_data.get("wikis") or []:
        wb = build_wiki_bundle(db_path, w["slug"])
        if wb:
            rel = f"wiki/{w['slug']}.json"
            escribe(rel, wb)
            wiki_files.append(rel)
            wikis_en.append(traducir_wiki(wb, trad))
            escribe("en/" + rel, wikis_en[-1])
    escribe("en/textos.json", textos(index_data, wikis_en, trad))

    if cname:
        (out_dir / "CNAME").write_text(cname.strip() + "\n", encoding="utf-8")
    return {
        "out_dir": str(out_dir),
        "index_bytes": (out_dir / "index.json").stat().st_size,
        "normas_exported": len(norma_files),
        "wikis_exported": len(wiki_files),
        "jurisprudencia_exported": len(index_data["jurisprudencia"]),
        "files": ["index.html", "index.json", "buscar.json", *paginas] + (["CNAME"] if cname else []),
        "counts": index_data["counts"],
    }


# Segundos durante los que un archivo ya comprobado contra el servidor se sirve sin volver a preguntar
REVALIDAR_S = 120


class _ServidorLocal(ThreadingHTTPServer):
    """El de Python averigua el nombre del equipo en la red al arrancar; en macOS eso hace aparecer el permiso «encontrar
    dispositivos en la red local», que aquí no hace falta."""

    allow_reuse_address = os.name != "nt"  # en Windows dejaría que dos programas usaran el mismo puerto sin avisar

    def server_bind(self) -> None:
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = str(self.server_address[0]), int(self.server_address[1])


class _OnDemandCache:
    """Caché local bajo demanda desde Hugging Face (`web/index.json` + `web/normas/*.json` + `web/wiki/*.json`)."""

    def __init__(self, remote_base: str, cache_dir: Path) -> None:
        self.remote_base = remote_base.rstrip("/")
        self.cache_dir = cache_dir
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        (self.cache_dir / "normas").mkdir(parents=True, exist_ok=True)
        (self.cache_dir / "wiki").mkdir(parents=True, exist_ok=True)
        self._ctx = _ssl_context()
        self._visto: dict[str, float] = {}

    def _fetch_bytes(self, rel_path: str, *, use_etag: bool = False) -> bytes | None:
        """Sirve la copia local si sigue siendo la última. Con `use_etag` se pregunta al servidor (una respuesta 304 no
        descarga nada); lo ya comprobado hace menos de `REVALIDAR_S` no se vuelve a preguntar, y sin red se usa la copia."""
        local = self.cache_dir / rel_path
        etag_file = local.with_suffix(local.suffix + ".etag")
        url = f"{self.remote_base}/{rel_path}"
        hay_copia = local.exists() and local.stat().st_size > 2

        if hay_copia and (not use_etag or time.monotonic() - self._visto.get(rel_path, -1e9) < REVALIDAR_S):
            return local.read_bytes()

        headers = {"User-Agent": "IusGraph-Viewer/1.0"}
        if hay_copia and etag_file.exists():
            headers["If-None-Match"] = etag_file.read_text(encoding="utf-8").strip()

        req = urllib.request.Request(url, headers=headers)
        try:
            # Con copia local no se hace esperar a nadie por una red lenta: se muestra lo que hay
            with urllib.request.urlopen(req, context=self._ctx, timeout=6 if hay_copia else 30) as resp:
                raw = resp.read()
                etag = resp.headers.get("ETag") or resp.headers.get("X-Linked-Etag")
                local.parent.mkdir(parents=True, exist_ok=True)
                tmp = local.with_name(f"{local.name}.{threading.get_ident()}.tmp")
                tmp.write_bytes(raw)
                tmp.replace(local)
                if etag:
                    etag_file.write_text(etag, encoding="utf-8")
                else:
                    etag_file.unlink(missing_ok=True)
                self._visto[rel_path] = time.monotonic()
                return raw
        except urllib.error.HTTPError as exc:
            if exc.code == 304:
                self._visto[rel_path] = time.monotonic()
            return local.read_bytes() if hay_copia else None
        except Exception:
            self._visto[rel_path] = time.monotonic()  # sin red: no insistir en cada clic
            return local.read_bytes() if hay_copia else None

    def get_index(self) -> bytes | None:
        return self._fetch_bytes("index.json", use_etag=True)

    def get_busqueda(self) -> bytes | None:
        return self._fetch_bytes("buscar.json", use_etag=True)

    def get_norma(self, slug: str) -> bytes | None:
        if not slug or "/" in slug or "\\" in slug or ".." in slug:
            return None
        return self._fetch_bytes(f"normas/{slug}.json", use_etag=True)

    def get_jur(self, slug: str) -> bytes | None:
        if not re.fullmatch(r"[a-z0-9\-]+", slug or ""):
            return None
        return self._fetch_bytes(f"jur/{slug}.json", use_etag=True)

    def get_wiki(self, slug: str) -> bytes | None:
        if not slug or "/" in slug or "\\" in slug or ".." in slug:
            return None
        return self._fetch_bytes(f"wiki/{slug}.json", use_etag=True)


def serve_local_viewer(
    db_path: Path | None = None,
    host: str = "127.0.0.1",
    port: int = 8766,
    open_browser: bool = True,
    remote_base: str | None = None,
    cache_dir: Path | None = None,
    on_demand: bool = False,
) -> None:
    """Inicia el visor web local interactivo (bajo demanda desde HF por defecto si `on_demand=True` o falta `db_path`, u offline si existe `db_path`)."""
    use_local_db = (not on_demand) and bool(db_path and db_path.exists() and db_path.stat().st_size >= 4096)

    slug_to_norma_id: dict[str, str] = {}
    index_bytes_local: bytes | None = None
    norma_mem_cache: dict[str, bytes] = {}
    wiki_mem_cache: dict[str, bytes] = {}
    remote_cache: _OnDemandCache | None = None

    if use_local_db and db_path is not None:
        idx = build_index_snapshot(db_path)
        slug_to_norma_id = {n["slug"]: n["id"] for n in idx["normas"]}
        index_bytes_local = json.dumps(idx, ensure_ascii=False).encode("utf-8")
        mode_payload = json.dumps({"mode": "offline", "db": str(db_path)}).encode("utf-8")
    else:
        base = (remote_base or DEFAULT_REMOTE_WEB_BASE).rstrip("/")
        cdir = cache_dir or ((db_path.parent / "web_cache") if db_path else (Path.home() / ".iusgraph" / "web_cache"))
        remote_cache = _OnDemandCache(base, cdir)
        mode_payload = json.dumps({"mode": "ondemand", "remote_base": base, "cache_dir": str(cdir)}).encode("utf-8")

    html_bytes = (html_del_visor(desde_datos(json.loads(index_bytes_local)["sitio"])) if index_bytes_local else VIEWER_HTML).encode("utf-8")

    class Handler(BaseHTTPRequestHandler):
        def _send(self, code: int, body: bytes, ctype: str = "application/json; charset=utf-8") -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path).path
            if parsed in ("/", "/index.html"):
                self._send(200, html_bytes, "text/html; charset=utf-8")
            elif parsed == "/api/mode":
                self._send(200, mode_payload)
            elif parsed in ("/index.json", "/graph_data.json"):
                if use_local_db and index_bytes_local is not None:
                    self._send(200, index_bytes_local)
                elif remote_cache is not None:
                    raw = remote_cache.get_index()
                    if raw:
                        self._send(200, raw)
                    else:
                        self._send(503, json.dumps({"error": "No se pudo obtener index.json desde Hugging Face."}).encode("utf-8"))
                else:
                    self._send(404, b"{}")
            elif parsed == "/buscar.json":
                raw = None
                if use_local_db and db_path is not None:
                    if "buscar" not in norma_mem_cache:
                        norma_mem_cache["buscar"] = json.dumps(build_search_index(db_path), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
                    raw = norma_mem_cache["buscar"]
                elif remote_cache is not None:
                    raw = remote_cache.get_busqueda()
                self._send(200 if raw else 404, raw or b"{}")
            elif parsed.startswith("/normas/") and parsed.endswith(".json"):
                slug = parsed[len("/normas/") : -len(".json")]
                if use_local_db and db_path is not None:
                    nid = slug_to_norma_id.get(slug)
                    if not nid:
                        self._send(404, b'{"error":"Norma no encontrada"}')
                        return
                    if slug not in norma_mem_cache:
                        norma_mem_cache[slug] = json.dumps(build_norma_bundle(db_path, nid), ensure_ascii=False).encode("utf-8")
                    self._send(200, norma_mem_cache[slug])
                elif remote_cache is not None:
                    raw = remote_cache.get_norma(slug)
                    if raw:
                        self._send(200, raw)
                    else:
                        self._send(404, b'{"error":"Paquete de norma no disponible"}')
                else:
                    self._send(404, b"{}")
            elif parsed.startswith("/jur/") and parsed.endswith(".json"):
                slug = urllib.parse.unquote(parsed[len("/jur/") : -len(".json")])
                if use_local_db and db_path is not None:
                    jb = build_jur_bundle(db_path, slug)
                    raw = json.dumps(jb, ensure_ascii=False).encode("utf-8") if jb else None
                else:
                    raw = remote_cache.get_jur(slug) if remote_cache is not None else None
                self._send(200 if raw else 404, raw or b'{"error":"Resoluci\xc3\xb3n no disponible"}')
            elif parsed.startswith("/wiki/") and parsed.endswith(".json"):
                slug = urllib.parse.unquote(parsed[len("/wiki/") : -len(".json")])
                if use_local_db and db_path is not None:
                    if slug not in wiki_mem_cache:
                        wb = build_wiki_bundle(db_path, slug)
                        if not wb:
                            self._send(404, b'{"error":"Wiki no encontrada"}')
                            return
                        wiki_mem_cache[slug] = json.dumps(wb, ensure_ascii=False).encode("utf-8")
                    self._send(200, wiki_mem_cache[slug])
                elif remote_cache is not None:
                    raw = remote_cache.get_wiki(slug)
                    if raw:
                        self._send(200, raw)
                    else:
                        self._send(404, b'{"error":"Wiki no disponible"}')
                else:
                    self._send(404, b"{}")
            else:
                self.send_response(404)
                self.end_headers()

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

    try:
        server = _ServidorLocal((host, port), Handler)
    except OSError as e:
        raise SystemExit(f"No se pudo abrir el visor en el puerto {port}: quizá ya lo usa otro programa. Prueba con --port {port + 1}. ({e})") from e
    url = f"http://{host}:{port}"
    modo_txt = f"offline ({db_path})" if use_local_db else f"ligero bajo demanda ({DEFAULT_REMOTE_WEB_BASE})"
    print(f"IusGraph Viewer activo en {url} [modo: {modo_txt}] (Ctrl+C para salir)", flush=True)
    if open_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
