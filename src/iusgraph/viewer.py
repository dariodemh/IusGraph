"""Visor web interactivo de IusGraph (modo servidor local offline o ligero bajo demanda + exportador estático particionado).

Arquitectura ligera (GitHub ligero + Hugging Face pesado):
- `index.json`: catálogo de normas, materias, antinomias, wikis y aristas inter-norma (sin textos de artículos ni cuerpo wiki).
- `normas/<slug>.json`: articulado completo y aristas intra-norma de UNA norma, cargado bajo demanda.
- `jur/<slug>.json`: texto completo de UNA resolución o sentencia, cargado bajo demanda.
- `wiki/<slug>.json`: página completa de UNA wiki jurídica viva, cargada bajo demanda.
- `en/`: lo mismo traducido, para el buscador en inglés (`textos.json`, `wiki/` y `jur/`).

En el sitio el visor vive en `es/buscar/` y `en/search/`; en la app y en `iusgraph ui` es la página principal.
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

from . import buscar_web
from .antinomias import candidatas
from .jurisdicciones import todas as todas_jurisdicciones
from .models import enlace_oficial, nivel_normativo
from .paginas import EN_PAIS, RUTAS, WEB, al_otro_idioma, exportar_paginas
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


_VIEWER_HTML = (WEB / "visor.html").read_text(encoding="utf-8")


def _enlaces(clave: str, en: bool) -> str:
    raiz = "../" * RUTAS[clave][en].count("/")
    otros = "".join(f'<a href="{raiz}{RUTAS[k][en]}">{(a, b)[en]}</a>' for k, a, b in (
        ("inicio", "Inicio", "Home"), ("mapa", "El grafo completo", "Full graph"), ("debates", "Debates", "Debates"), ("fuentes", "Fuentes", "Sources"), ("participa", "Participa", "Contribute")))
    return (f'<nav class="masPag" aria-label="{("Más páginas", "More pages")[en]}">{otros}<a id="idioma" href="{raiz}{RUTAS[clave][not en]}" lang="{("en", "es")[en]}" '
            f'hreflang="{("en", "es")[en]}" {al_otro_idioma(en)}>{("English", "Español")[en]}</a></nav>')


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

        def do_POST(self) -> None:  # noqa: N802
            # Con la base en esta computadora, lo que se pregunta no sale de aquí
            if self.path != "/buscar" or not use_local_db or db_path is None:
                self._send(404, b"{}")
                return
            try:
                pregunta = buscar_web.leer(self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 5000)))
            except ValueError:
                self._send(400, b'{"error":"invalido"}')
                return
            self._send(200, json.dumps(buscar_web.buscar(db_path, pregunta), ensure_ascii=False).encode("utf-8"))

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
