"""Visor web interactivo de IusGraph (modo servidor local offline o ligero bajo demanda + exportador estático particionado).

Arquitectura ligera (GitHub ligero + Hugging Face pesado):
- `index.json`: catálogo de normas, materias, antinomias, wikis y aristas inter-norma (sin textos de artículos ni cuerpo wiki).
- `normas/<slug>.json`: articulado completo y aristas intra-norma de UNA norma, cargado bajo demanda.
- `wiki/<slug>.json`: página completa de UNA wiki jurídica viva, cargada bajo demanda.
"""

from __future__ import annotations

import json
import sqlite3
import ssl
import threading
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .models import nivel_normativo
from .wiki import extraer_enlaces_wiki, extraer_subcapitulos

DEFAULT_REMOTE_WEB_BASE = "https://huggingface.co/datasets/dariodemh/iusgraph/resolve/main/web"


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
        for wid, cnt in conn.execute("SELECT wiki_id, COUNT(*) FROM wiki_alertas GROUP BY wiki_id").fetchall():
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


def build_index_snapshot(db_path: Path) -> dict[str, Any]:
    """Índice ligero sin textos de artículos ni cuerpo wiki: permite abrir el visor y explorar norma por norma."""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    meta, materias, normas, aristas, antinomias, wikis = _query_normas_base(conn)
    total_arts = int(conn.execute("SELECT COUNT(*) FROM articulos").fetchone()[0])
    conn.close()
    return {
        "partitioned": True,
        "meta": meta,
        "counts": {
            "materias": len(materias),
            "normas": len(normas),
            "articulos": total_arts,
            "aristas": len(aristas),
            "antinomias": len(antinomias),
            "wikis": len(wikis),
        },
        "materias": materias,
        "normas": normas,
        "articulos": [],
        "aristas": aristas,
        "antinomias": antinomias,
        "wikis": wikis,
    }


def build_norma_bundle(db_path: Path, norma_id: str, max_article_chars: int = 12000) -> dict[str, Any]:
    """Paquete compacto de UNA sola norma: sus artículos (versiones) y aristas intra-norma activas."""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    articulos = []
    for r in conn.execute(
        "SELECT id, jurisdiccion, norma_id, numero_articulo, titulo_articulo, vigente_desde, vigente_hasta, "
        "estado, materias_json, contenido_md FROM articulos WHERE norma_id = ? ORDER BY numero_articulo, vigente_desde",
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
        "alertas": alertas,
        "contenido_md": cuerpo,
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


VIEWER_HTML = r"""<!DOCTYPE html>
<html lang="es" data-theme="concreto">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>IUSGRAPH</title>
<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Archivo:wdth,wght@62..125,300..900&display=swap" rel="stylesheet">
<script src="https://cdnjs.cloudflare.com/ajax/libs/cytoscape/3.30.2/cytoscape.min.js"></script>
<style>
/* Concreto visto: superficies de hormigón, losas oscuras que cargan la estructura, color solo para codificar datos
   (jurisdicción) o para alertar (antinomia). Sin sombras, sin radios, sin degradados. */
:root{--bg:#C3C0B9;--panel:#DDDBD5;--act:#CDCAC3;--ink:#121211;--sec:#4F4D48;--line:rgba(18,18,17,.2);--slab:#262624;--onslab:#DDDBD5;
 --pe:#C0182B;--co:#E0B000;--cl:#1D4FA3;--mila:#00747C;--can:#1F7A45;--anti:#E2231A;
 --sans:'Archivo',Arial,sans-serif;--code:ui-monospace,Consolas,monospace}
[data-theme=noche]{--bg:#1B1B1A;--panel:#232321;--act:#2F2F2C;--ink:#EAE8E3;--sec:#A29F98;--line:rgba(234,232,227,.18);--slab:#8D8A83;--onslab:#151514;
 --pe:#F0445A;--co:#F2C232;--cl:#6E98E6;--mila:#2FB3B9;--can:#4FB879;--anti:#FF4A3D}
*{box-sizing:border-box;margin:0;padding:0;border-radius:0}
html,body{height:100%}
body{background:var(--bg);color:var(--ink);font:14px/1.45 var(--sans);display:grid;grid-template-rows:64px 46px 1fr;height:100vh;overflow:hidden;font-variant-numeric:tabular-nums}
button,input{font:inherit;color:inherit;background:none;border:0;outline:0}
button{cursor:pointer}
:focus-visible{outline:3px solid var(--ink);outline-offset:-3px}
header{display:flex;align-items:stretch;background:var(--slab);color:var(--onslab)}
.brand svg{fill:currentColor;flex:none}
.brand{display:flex;align-items:center;gap:12px;padding:0 22px;font:900 26px/1 var(--sans);font-stretch:125%;letter-spacing:-.02em;border-right:3px solid var(--bg)}
.modeSw{display:flex;align-items:stretch;border-right:3px solid var(--bg)}
.modeSw button{padding:0 18px;font:800 13px var(--sans);letter-spacing:.02em;color:var(--onslab);opacity:.72;border-right:1px solid rgba(255,255,255,.16);transition:background .12s}
.modeSw button:last-child{border-right:0}
.modeSw button:hover{opacity:1;background:rgba(255,255,255,.08)}
.modeSw button.on{background:var(--panel);color:var(--ink);opacity:1}
.counts{display:flex;align-items:center;gap:22px;flex:1;padding:0 22px;font:500 14px var(--sans);white-space:nowrap;overflow:hidden}
.counts b{font:800 20px var(--sans);font-stretch:110%;margin-right:5px}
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
main{display:grid;grid-template-columns:330px 1fr 450px;min-height:0;transition:grid-template-columns .15s}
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
.tabs{display:grid;grid-template-columns:repeat(4,1fr);border-bottom:3px solid var(--ink);font:700 12px var(--sans)}
.tabs button{height:40px;border-right:1px solid var(--line);display:flex;align-items:center;justify-content:center;gap:4px;padding:0 4px}.tabs button:last-child{border:0}
.tabs .tc{font:600 10.5px var(--sans);opacity:.65}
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
#emptyBoard .box{max-width:460px;padding:22px 24px;background:var(--panel);border:3px solid var(--ink);pointer-events:auto}
#emptyBoard h4{font:800 16px var(--sans);margin-bottom:8px}
#emptyBoard p{font:400 13.5px/1.5 var(--sans);color:var(--sec)}
#emptyBoard .quick{display:flex;flex-wrap:wrap;gap:6px;margin-top:14px}
#emptyBoard .quick button{padding:6px 10px;border:2px solid var(--ink);background:var(--act);font:700 12px var(--sans)}
#emptyBoard .quick button:hover{background:var(--ink);color:var(--panel)}
#scopeBar{position:absolute;top:14px;left:14px;display:none;align-items:center;background:var(--panel);border:3px solid var(--ink);padding:0;z-index:3;max-width:calc(100% - 390px)}
#scopeBar.show{display:flex}
#scopeBar button{height:32px;padding:0 11px;font:700 12px var(--sans);border-right:1px solid var(--line);white-space:nowrap}
#scopeBar button:hover{background:var(--act)}
#scopeBar button.on{background:var(--ink);color:var(--panel)}
#scopeBar .st{padding:0 12px;font:700 12px var(--sans);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.tools{position:absolute;top:14px;right:14px;display:flex;border:3px solid var(--ink);background:var(--panel);font:700 12px var(--sans);z-index:2;flex-wrap:wrap}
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
.alertBox{margin:14px 24px 0;padding:10px 14px;border:2px solid var(--anti);background:var(--act);font:500 13px/1.45 var(--sans)}
#aq{display:block;width:calc(100% - 48px);margin:0 24px 8px;padding:8px 0;border-bottom:2px solid var(--ink);font:500 14px var(--sans)}
#aq::placeholder{color:var(--sec)}
.mini{display:grid;grid-template-columns:minmax(76px,auto) 1fr;gap:10px;padding:7px 24px;border-bottom:1px solid var(--line);font:600 13px var(--sans);cursor:pointer}
.mini:hover{background:var(--act)}.mini.rl{grid-template-columns:160px 1fr}.mini span:last-child{font-weight:400;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
#al{max-height:280px;overflow:auto}
.vs{display:grid;grid-template-columns:1fr 1fr;border-bottom:3px solid var(--ink)}
.vs>div{padding:16px 18px 18px 24px;cursor:pointer}.vs>div:first-child{border-right:3px solid var(--ink)}.vs>div:hover{background:var(--act)}
.vs .t{-webkit-line-clamp:4;margin-top:6px}.vs .p{margin-top:10px;display:inline-block;padding:3px 8px;font:800 12px var(--sans);background:var(--anti);color:#fff}
.crit{padding:0 24px 16px;font:400 13px/1.6 var(--sans);list-style:none}.crit li{border-bottom:1px solid var(--line);padding:6px 0}
@media(max-width:1180px){main,main.wide{grid-template-columns:290px 1fr;grid-template-rows:1fr 46vh}#ins{grid-column:1/-1;border-left:0;border-top:3px solid var(--ink)}main.solo{grid-template-columns:260px 1fr;grid-template-rows:1fr}main.solo #ins{grid-column:auto;border-top:0}main.solo .wiki-grid.has-rail{display:block}main.solo .wiki-grid.has-rail .wiki-rail{display:none}main.solo .wiki-grid.has-rail .toc-inline,main.solo .wiki-grid.has-rail .red-inline{display:block}body{overflow:auto;height:auto;min-height:100vh}main{height:calc(100vh - 110px + 46vh)}main.solo{height:calc(100vh - 110px)}}
@media(max-width:760px){.counts span:nth-child(n+3){display:none}.brand{font-size:20px;padding:0 14px}.modeSw button{padding:0 12px;font-size:12px}.ctl{flex-wrap:wrap;height:auto}.ctl>*{border-bottom:1px solid var(--line)}#q{flex-basis:100%}body{grid-template-rows:56px auto auto}main,main.wide{grid-template-columns:1fr;grid-template-rows:40vh 58vh auto;height:auto}main.solo{grid-template-columns:1fr;grid-template-rows:34vh auto;height:auto}#stage{border-top:3px solid var(--ink)}.legend{display:none}main.wide .doc-shell,main.solo .doc-shell{border-left:0;border-right:0}}
</style>
</head>
<body>
<header>
  <div class="brand"><svg width="24" height="24" viewBox="0 0 16 16" aria-hidden="true"><rect x="0" y="1" width="16" height="3"/><rect x="2" y="5" width="12" height="3"/><rect x="4.5" y="9" width="7" height="2.5"/><rect x="7" y="12" width="2" height="4"/></svg>IusGraph</div>
  <div class="modeSw" id="modeSw" role="tablist" aria-label="Modo de trabajo"><button data-mode="grafo" class="on" role="tab">Grafo</button><button data-mode="wiki" role="tab">Solo Wiki</button></div>
  <div class="counts" id="counts"></div>
  <button id="theme"></button>
</header>
<div class="ctl">
  <input id="q" placeholder="Buscar norma, artículo, wiki o número (pulsa /)" autocomplete="off">
  <div class="seg" id="seg"><button data-j="todas" class="on">Todas</button><button data-j="pe">PE</button><button data-j="co">CO</button><button data-j="cl">CL</button><button data-j="mila">MILA</button><button data-j="can">CAN</button></div>
  <label>Vigente al <input type="date" id="date"></label>
  <button id="clear">Reiniciar</button>
</div>
<main id="main">
  <aside><div class="tabs" id="tabs"><button data-tab="normas" class="on">Normas<span class="tc" id="tc-normas"></span></button><button data-tab="articulos">Artículos<span class="tc" id="tc-articulos"></span></button><button data-tab="antinomias">Antinomias<span class="tc" id="tc-antinomias"></span></button><button data-tab="wiki">Wiki<span class="tc" id="tc-wiki"></span></button></div><div id="list"></div></aside>
  <section id="stage">
    <div id="cy"></div>
    <div id="emptyBoard"><div class="box"><h4>Pizarra limpia</h4><p>El lienzo está vacío. Selecciona normas en la lista izquierda y usa <b>+ Pizarra</b>, o arranca al instante con el mapa de una página de la <b>Wiki</b>:</p><div class="quick" id="boardQuick"></div></div></div>
    <div id="scopeBar">
      <button id="btnBackMap">← Mapa completo</button>
      <button id="btnScopeAll" title="Mostrar solo artículos conectados o todos">Solo conectados</button>
      <span class="st" id="scopeTitle"></span>
    </div>
    <div class="tools">
      <button data-a="niv" class="on" title="Cada norma en el piso de su nivel">Niveles</button>
      <button data-a="cose" title="Agrupa por relaciones">Red</button>
      <button data-a="board" title="Vaciar el lienzo y armar un grafo limpio solo con las normas que elijas">Pizarra limpia</button>
      <button data-a="conn" title="Ocultar normas sueltas sin relaciones visibles">Conectadas</button>
      <button data-a="fund" title="Mostrar solo vigas de fundamento, reglamento y TUO">Fundamentos</button>
      <button data-a="fit">Ajustar</button>
      <button data-a="in" aria-label="Acercar">+</button>
      <button data-a="out" aria-label="Alejar">−</button>
    </div>
    <div class="legend"><span><i style="background:var(--pe)"></i>Perú</span><span><i style="background:var(--co)"></i>Colombia</span><span><i style="background:var(--cl)"></i>Chile</span><span><i style="background:var(--mila)"></i>MILA</span><span><i style="background:var(--can)"></i>CAN</span></div>
  </section>
  <div id="ins"></div>
</main>
<script>
const $=s=>document.querySelector(s);
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const nz=s=>String(s??'').normalize('NFD').replace(/[\u0300-\u036f]/g,'').toLowerCase();
const css=v=>getComputedStyle(document.documentElement).getPropertyValue(v).trim();
const jk=j=>{j=String(j||'').toLowerCase();return['pe','co','cl','mila','can'].includes(j)?j:''};
const jcol=j=>jk(j)?`var(--${jk(j)})`:'var(--sec)';
const fmt=n=>Number(n||0).toLocaleString('en-US');
const per=x=>`${x.vigente_desde||'—'}${x.vigente_hasta?' / '+x.vigente_hasta:''}`;
const slugOf=id=>String(id||'').replace(/\//g,'-');
const MAT=new Map(),N=new Map(),A=new Map(),X=new Map(),E=new Map(),ART=new Map(),INTRA=new Map(),G=new Map(),W=new Map(),WFULL=new Map();
const LOADED=new Set(),LOADING=new Map(),WLOADING=new Map();
let D,cy,MODE_LABEL='';
const HIST=[];
let S={tab:'normas',j:'todas',q:'',date:'',sel:null,scope:null,scopeAll:false,board:null,boardLabel:'',onlyConn:false,onlyFund:false,wide:false,solo:false};
const RELWIKI={relacionada:'Relacionada',subtema:'Subtema',marco_general:'Marco general',contrasta_con:'Contrasta con',complementa:'Complementa'};
const AB={decreto:'DEC',ley:'LEY',resolucion:'RES',legislativo:'LEG',supremo:'SUP',circular:'CIRC',codigo:'COD',constitucion:'CONST',const:'CONST',reglamento:'REG',acuerdo:'ACU',externa:'EXT',organica:'ORG',estatutaria:'EST',ds:'DS',dl:'DL',dley:'DLEY',ncg:'NCG',res:'RES',sbs:'SBS',smv:'SMV',conasev:'CONASEV',mou:'MOU',de:'',del:'',la:'',el:'',y:''};
function short(id,j){
  const m=String(id).match(/^(pe|co|cl|mila|can)[-_:./]/i),J=(jk(j)||(m?m[1]:'')).toUpperCase();
  const a=[],n=[];String(id).slice(m?m[0].length:0).split(/[-_.\s/]+/).filter(Boolean).forEach(x=>{const k=nz(x);if(/\d/.test(x))n.push(x.toUpperCase());else if(k in AB){AB[k]&&a.push(AB[k])}else a.push(x.slice(0,4).toUpperCase())});
  return(J+' · '+[a.slice(0,2).join(' '),n.join('-')].filter(Boolean).join(' ')).slice(0,30);
}
const TIPOS={
 REMITE_A:['remite a','La disposición de origen envía expresamente a la de destino para completar su regulación.'],
 APLICA_SUPLETORIAMENTE:['se aplica supletoriamente a','La disposición de origen rige en todo lo que la de destino no regula expresamente.'],
 EXCEPCIONA:['establece una excepción a','La disposición de origen excluye ciertos supuestos de la regla de destino.'],
 DESARROLLA:['desarrolla','La disposición de origen concreta o detalla lo que establece la de destino.'],
 SE_FUNDAMENTA_EN:['se dicta al amparo de','De dónde nace la norma de origen: invoca en su encabezado a la de destino como fundamento.'],
 REGLAMENTA:['reglamenta','Norma reglamentaria que desarrolla la ley de destino por mandato o habilitación de esta.'],
 MODIFICA:['modifica','La norma de origen cambió el texto de la de destino.'],
 DEROGA_EXPRESAMENTE:['deroga expresamente','La norma de origen dejó sin efecto, de forma expresa, a la de destino.'],
 DEROGA_TACITAMENTE:['deroga tácitamente','La norma de origen es incompatible con la de destino o regula íntegramente su materia.'],
 SISTEMATIZA_TUO:['sistematiza (TUO)','Texto Único Ordenado: compila en un solo texto la ley de destino con sus modificaciones.'],
 CONTINUA_EN:['continúa en','La norma de origen fue reemplazada íntegramente; esta disposición sigue regulada en la de destino.'],
 RENUMERADO_COMO:['fue renumerado como','La misma disposición cambió de número en un nuevo texto ordenado.'],
 EQUIVALENTE_FUNCIONAL:['equivale funcionalmente a','Cumple la misma función en otra jurisdicción.'],
 ARMONIZA_CON:['armoniza con','Ambas normas adoptan reglas compatibles por un compromiso de integración.'],
 IMPLEMENTA_ACUERDO:['implementa','La norma ejecuta un acuerdo o compromiso internacional o regional.'],
 INCORPORA:['incorpora','La norma de origen añadió la disposición de destino.'],
 DECLARA_INCONSTITUCIONAL:['declara inconstitucional','Sentencia que expulsa la disposición de destino del ordenamiento.'],
 INTERPRETA:['interpreta','Fija el sentido en que debe entenderse la disposición de destino.'],
 FIJA_PRECEDENTE:['fija precedente sobre','La sentencia establece una regla vinculante sobre la disposición de destino.'],
 DEFINE_TERMINO:['define un término de','La disposición de origen define un término que emplea la de destino.'],
 MODULA_APLICACION:['modula la aplicación de','Condiciona cuándo o cómo se aplica la disposición de destino (vigencia, suspensión, régimen transitorio).'],
 DELIMITA_AMBITO:['delimita el ámbito de','Precisa a quiénes o a qué supuestos se aplica la disposición de destino.'],
 ENCARGA_REGLAMENTACION:['encarga reglamentar','Ordena dictar normas reglamentarias sobre la materia de destino.'],
 CITA:['cita','Menciona la disposición de destino sin establecer una relación normativa más fuerte.'],
 REITERA:['reitera','Repite el criterio de la de destino.'],
 APARTA_PRECEDENTE:['se aparta de','Se aparta del criterio fijado en la de destino.'],
 CONDICIONA_INTERPRETACION:['condiciona la interpretación de','Declara que la disposición de destino solo es válida entendida en cierto sentido.'],
 INAPLICA_CONTROL_DIFUSO:['inaplica (control difuso)','Un juez dejó de aplicar la disposición de destino en un caso concreto.'],
 ANTINOMIA:['antinomia con','Conflicto normativo entre ambas disposiciones.']};
const verbo=t=>(TIPOS[String(t||'').toUpperCase()]||[String(t||'').toLowerCase().replace(/_/g,' ')])[0];
const CONF={verificado_humano:'Verificada por una persona',parser:'Detectada automáticamente desde el texto oficial (sin revisión humana)',llm:'Propuesta por un agente de IA (pendiente de revisión humana)'};
const an=x=>{x=String(x??'');return/^\d|^[IVXLCDM]+\b|^[ÚU]nico/.test(x)?'art. '+x:x};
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
    return w?`<span class="wlk" data-t="w" data-id="${slug}">${txt}</span>`:`<span class="wlk miss" title="Página wiki aún no creada">${txt}</span>`;
  });
  // Wikilinks internos del vault hacia normas/artículos -> mostrar solo la etiqueta limpia
  h=h.replace(/\[\[[^\]|]+\|([^\]]+)\]\]/g,'$1').replace(/\[\[([^\]]+)\]\]/g,'$1');
  // IDs canónicos entre backticks -> enlaces clickeables (wiki, antinomia, artículo o norma)
  h=h.replace(/`wiki\/([a-z0-9\-]+)`/g,(_,slug)=>{
    const w=W.get(slug);
    return w?`<span class="idlk" data-t="w" data-id="${slug}">wiki/${slug}</span>`:`<code>wiki/${slug}</code>`;
  });
  h=h.replace(/`((?:pe|co|cl|mx|mila|can|int)\/[a-z0-9\-]+\/[a-z0-9\-]+(?:\/art\/[a-z0-9\-]+(?:@\d{4}-\d{2}-\d{2})?)?|antinomia\/[a-z0-9\-]+)`/g,(_,id)=>{
    const t=id.startsWith('antinomia/')?'x':(id.includes('/art/')?'a':'n');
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
      if(opts.foldEvol&&/evoluci[oó]n/i.test(curH2)&&rows.length>8){
        out+=`<details class="fold"><summary>Ver cronología completa (${rows.length} hitos)</summary>${tbl}</details>`;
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
      out+=`<div class="citaBox"><div class="ch"><span>Cita oficial verificada</span><span class="idlk" data-t="${t}" data-id="${esc(cid)}">${esc(cid)}</span></div><div>${ql.map(inlineMd).join('<br>')}</div></div>`;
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
      while(i<lines.length&&/^\s*\d+\.\s+/.test(lines[i])){it.push(lines[i].replace(/^\s*\d+\.\s+/,''));i++}
      out+='<ol>'+it.map(x=>`<li>${inlineMd(x)}</li>`).join('')+'</ol>';continue;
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
  const p=fetch('./normas/'+slugOf(nid)+'.json').then(r=>{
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
  const p=fetch('./wiki/'+encodeURIComponent(slug)+'.json').then(r=>{
    if(!r.ok)throw new Error('HTTP '+r.status);
    return r.json();
  }).then(w=>{WFULL.set(slug,w);WLOADING.delete(slug);return w}).catch(err=>{WLOADING.delete(slug);throw err});
  WLOADING.set(slug,p);
  return p;
}
function style(){
  const c={ink:css('--ink'),bg:css('--bg'),sec:css('--sec'),anti:css('--anti'),slab:css('--slab'),onslab:css('--onslab'),pe:css('--pe'),co:css('--co'),cl:css('--cl'),mila:css('--mila'),can:css('--can')};
  const lblSt={label:'data(verbo)','font-family':'Archivo','font-weight':700,'font-size':10,color:c.ink,'text-background-color':c.bg,'text-background-opacity':1,'text-background-padding':3,'text-rotation':'autorotate',opacity:1};
  return[
    {selector:'node',style:{width:22,height:22,shape:'rectangle','background-color':e=>c[e.data('j')]||c.sec,'border-width':2,'border-color':c.ink,label:'data(label)','font-family':'Archivo','font-weight':600,'font-size':12,color:c.ink,'text-valign':'bottom','text-margin-y':6,'text-wrap':'wrap','text-max-width':170,'text-background-color':c.bg,'text-background-opacity':.92,'text-background-padding':2,'text-background-shape':'rectangle','overlay-opacity':0}},
    {selector:'node.art',style:{width:18,height:18,'font-size':11,'text-max-width':110}},
    {selector:'node.extnorm',style:{width:26,height:26,shape:'diamond','border-width':3,'font-weight':800}},
    {selector:'edge',style:{width:1.3,'line-color':c.sec,'target-arrow-color':c.sec,'target-arrow-shape':'triangle','arrow-scale':.8,'curve-style':'bezier',label:'',opacity:.7,'overlay-opacity':0}},
    {selector:'edge.deriva',style:{width:3,'line-color':c.ink,'target-arrow-color':c.ink,opacity:.85}},
    {selector:'edge.anti',style:{'line-color':c.anti,'target-arrow-shape':'none','line-style':'dashed','line-dash-pattern':[8,4],width:3,opacity:1}},
    {selector:'edge.excep',style:{'line-color':c.anti,'target-arrow-color':c.anti,width:2.4,opacity:.95}},
    {selector:'edge.show,edge.hl,edge:selected',style:lblSt},
    {selector:'node.focus',style:{width:30,height:30,'border-width':4,'font-weight':800,'font-size':13}},
    {selector:'.faded',style:{opacity:.13}},
    {selector:'.off',style:{display:'none'}},
    {selector:'node.slab',style:{shape:'rectangle','background-color':c.slab,'border-width':0,width:'data(w)',height:14,label:'data(label)','font-family':'Archivo','font-weight':800,'font-size':17,color:c.ink,'text-valign':'center','text-halign':'left','text-margin-x':-16,'text-wrap':'wrap','text-max-width':190,'text-justification':'right','text-background-opacity':0,events:'no'}},
    {selector:'node.slab.hide',style:{display:'none'}}
  ];
}
const COSE={name:'cose',animate:false,randomize:true,nodeRepulsion:()=>60000,idealEdgeLength:()=>230,edgeElasticity:()=>140,gravity:.12,padding:50,nodeOverlap:60,componentSpacing:180,numIter:2500};
const COSE_ART={name:'cose',animate:false,randomize:true,nodeRepulsion:()=>18000,idealEdgeLength:()=>110,edgeElasticity:()=>100,gravity:.25,padding:40,nodeOverlap:24,componentSpacing:60,numIter:1200};
const setLayoutBtn=a=>{document.querySelectorAll('.tools button[data-a="niv"],.tools button[data-a="cose"]').forEach(b=>b.classList.toggle('on',b.dataset.a===a))};
const syncToolToggles=()=>{
  document.querySelector('.tools button[data-a="board"]')?.classList.toggle('on',S.board!==null);
  document.querySelector('.tools button[data-a="conn"]')?.classList.toggle('on',S.onlyConn);
  document.querySelector('.tools button[data-a="fund"]')?.classList.toggle('on',S.onlyFund);
};
const run=l=>{cy.nodes('.slab').addClass('hide');const vis=cy.elements(':visible').not('.slab');if(vis.nonempty())vis.layout(l).run();setLayoutBtn('cose')};
const NIVELES=[['SUPRANACIONAL','Derecho comunitario andino'],['CONSTITUCIONAL','Constitución'],['LEGAL','Rango de ley (incluye TUO)'],['REGLAMENTARIO','Reglamentos'],['ADMINISTRATIVO','Resoluciones de reguladores'],['INTEGRACION','Acuerdos de integración (MILA)']];
function niveles(){
  if(S.scope){gridArticulos();return}
  const vis=cy.nodes(':visible').not('.slab'),piso=new Map(),COL=7,DX=210,DY=110;
  vis.forEach(n=>{const k=N.get(n.id())?.nivel||'ADMINISTRATIVO';(piso.get(k)||piso.set(k,[]).get(k)).push(n)});
  const pos={};let y=0;
  NIVELES.forEach(([k,t])=>{const f=piso.get(k),slab=cy.$id('slab:'+k);slab.toggleClass('hide',!f);if(!f)return;
    f.sort((a,b)=>(a.data('j')+a.id()).localeCompare(b.data('j')+b.id()));
    const filas=Math.ceil(f.length/COL),ancho=Math.min(COL,f.length);
    pos['slab:'+k]={x:0,y};slab.data({w:ancho*DX+60,label:t+' · '+f.length});
    f.forEach((n,i)=>{const r=Math.floor(i/COL),c=i%COL,enFila=Math.min(COL,f.length-r*COL);pos[n.id()]={x:DX*(c-(enFila-1)/2),y:y+44+r*DY}});
    y+=44+filas*DY+40});
  const toLayout=cy.nodes(':visible').union(cy.nodes('.slab').not('.hide'));
  if(toLayout.nonempty())toLayout.layout({name:'preset',positions:n=>pos[n.id()]||n.position(),fit:true,padding:36}).run();
  setLayoutBtn('niv');
}
function gridArticulos(){
  const arts=cy.nodes('.art:visible'), exts=cy.nodes('.extnorm:visible'), COL=8, DX=140, DY=85, pos={};
  arts.forEach((n,i)=>{const r=Math.floor(i/COL),c=i%COL;pos[n.id()]={x:c*DX,y:r*DY}});
  exts.forEach((n,i)=>{pos[n.id()]={x:COL*DX+140,y:i*95}});
  const vis=cy.nodes(':visible');
  if(vis.nonempty())vis.layout({name:'preset',positions:n=>pos[n.id()]||n.position(),fit:true,padding:36}).run();
  setLayoutBtn('niv');
}
function reset(){cy.elements().not('.slab').removeClass('faded hl focus show')}
function ego(n){reset();cy.elements().not('.slab').addClass('faded');n.closedNeighborhood().removeClass('faded').addClass('hl');n.addClass('focus')}
const nl=n=>{const c=(n.nombre_corto||'').replace(/\s*\(.*?\)\s*/g,' ').trim();return c?(c.length>44?c.slice(0,43)+'…':c):short(n.id,n.jurisdiccion)};
function buildMacroElements(){
  G.clear();
  const els=D.normas.map(n=>({data:{id:n.id,label:nl(n),j:jk(n.jurisdiccion),kind:'n'}}));
  const grp=new Map();
  D.aristas.forEach(e=>{const s=normOf(e.origen_id),t=normOf(e.destino_id);if(!(N.has(s)&&N.has(t)&&s!==t))return;const k=s+'|'+t+'|'+e.tipo;(grp.get(k)||grp.set(k,{s,t,tipo:e.tipo,ids:[]}).get(k)).ids.push(e.id)});
  grp.forEach((g,k)=>{const n=g.ids.length;if(n>1)G.set('g:'+k,g);const T=String(g.tipo||'').toUpperCase();els.push({data:{id:n>1?'g:'+k:'e:'+g.ids[0],source:g.s,target:g.t,tipo:T,verbo:verbo(g.tipo)+(n>1?' ×'+n:''),ref:n>1?'g:'+k:g.ids[0],n},classes:DERIVA.includes(T)?'deriva':'',style:n>1&&!DERIVA.includes(T)?{width:Math.min(1.3+Math.log2(n),5)}:{}})});
  D.antinomias.forEach(a=>{const s=normOf(a.norma_a_id),t=normOf(a.norma_b_id);if(N.has(s)&&N.has(t)&&s!==t)els.push({data:{id:'x:'+a.id,source:s,target:t,tipo:'ANTINOMIA',verbo:'antinomia',ref:a.id},classes:'anti'})});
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
  cy.on('tap',e=>{if(e.target===cy){reset();S.sel=null;cy.$(':selected').unselect();S.scope?showNorma(N.get(S.scope)):summary();renderList()}});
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
  if(S.board!==null){
    sb.classList.add('show');$('#btnScopeAll').style.display='none';
    const label=S.boardLabel||'Pizarra limpia';
    $('#scopeTitle').textContent=`${label} · ${S.board.size} norma(s)`;
    const empty=S.board.size===0;
    eb.classList.toggle('show',empty);
    if(empty){
      const bq=$('#boardQuick');
      if(bq){
        bq.innerHTML=(D.wikis||[]).slice(0,5).map(w=>`<button data-quick-wiki="${esc(w.slug)}">${esc(w.titulo.replace(/\s*\(Perú\)$/i,''))}</button>`).join('')
          +`<button data-quick-map="1">Volver al mapa completo</button>`;
        bq.onclick=e=>{
          const wb=e.target.closest('[data-quick-wiki]');
          if(wb){const w=W.get(wb.dataset.quickWiki);if(w){enterBoard(w.dependencias_normas||[],'Wiki: '+w.titulo.slice(0,32));open('w',w.slug)}}
          else if(e.target.closest('[data-quick-map]'))exitScopeOrBoard();
        };
      }
    }
    return;
  }
  sb.classList.remove('show');eb.classList.remove('show');
}
async function enterNormaGraph(nid){
  const n=N.get(nid);if(!n)return;
  S.board=null;S.boardLabel='';syncToolToggles();
  $('#scopeBar').classList.add('show');$('#btnScopeAll').style.display='';$('#emptyBoard').classList.remove('show');
  $('#scopeTitle').textContent='Cargando grafo de '+nm(nid)+'…';
  try{await loadNorma(nid)}catch(err){$('#scopeTitle').textContent='Error cargando '+nm(nid);return}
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
  let showArts=(!S.scopeAll&&connected.size>0&&chosen.length>80)?chosen.filter(a=>connected.has(a.id)):chosen;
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
  $('#btnScopeAll').textContent=S.scopeAll?'Mostrando todos':'Solo conectados';
  $('#btnScopeAll').classList.toggle('on',S.scopeAll);
  $('#scopeTitle').textContent=`${nm(nid)} · ${showArts.length}/${chosen.length} arts · ${intra.length} rel. internas`;
  mountCy(els);
  intra.length>0?run(COSE_ART):gridArticulos();
}
function exitScopeOrBoard(){
  S.scope=null;S.scopeAll=false;S.board=null;S.boardLabel='';
  syncToolToggles();updateScopeBar();
  initGraph();apply();niveles();
  if(S.sel&&S.sel.t==='n'&&N.has(S.sel.id))open('n',S.sel.id,true);
  else if(!S.sel)summary();
}
function enterBoard(normaIds,label='Pizarra limpia'){
  if(S.scope){S.scope=null;S.scopeAll=false;initGraph()}
  S.board=new Set((normaIds||[]).filter(id=>N.has(id)));
  S.boardLabel=label;
  syncToolToggles();apply();relayout();
}
function toggleBoardNorma(nid){
  if(S.board===null)S.board=new Set([nid]);
  else if(S.board.has(nid))S.board.delete(nid);
  else S.board.add(nid);
  syncToolToggles();apply();relayout();
  if(S.sel&&S.sel.t==='n'&&S.sel.id===nid)showNorma(N.get(nid));
}
function setWide(v){S.wide=!!v&&!S.solo;$('#main').classList.toggle('wide',S.wide);setTimeout(()=>{if(cy&&!S.solo)cy.resize()},180)}
function setMode(mode,opts={}){
  const wantSolo=mode==='wiki';
  S.solo=wantSolo;
  if(wantSolo)S.wide=false;
  $('#main').classList.toggle('solo',S.solo);
  $('#main').classList.toggle('wide',S.wide);
  document.querySelectorAll('#modeSw button').forEach(b=>b.classList.toggle('on',b.dataset.mode===(S.solo?'wiki':'grafo')));
  try{if(window.parent!==window)window.parent.postMessage({type:'iusgraph:modeChanged',mode:S.solo?'wiki':'grafo'},'*')}catch(_){}
  if(S.solo){
    selectTab('wiki');
    if(S.sel&&S.sel.t==='w'){showWiki(W.get(S.sel.id));history.replaceState(null,'','#w='+encodeURIComponent(S.sel.id)+'&solo=1')}
    else if(opts.keepSel&&S.sel){
      if(S.sel.t==='n')showNorma(N.get(S.sel.id));
      else if(S.sel.t==='a')showArt(A.get(S.sel.id));
      else if(S.sel.t==='x')showAnti(X.get(S.sel.id));
      else{S.sel=null;showWikiHome()}
    }else{S.sel=null;history.replaceState(null,'','#wiki');showWikiHome()}
  }else{
    if(S.sel&&S.sel.t==='w'){showWiki(W.get(S.sel.id));history.replaceState(null,'','#w='+encodeURIComponent(S.sel.id))}
    else if(opts.keepSel&&S.sel){
      if(S.sel.t==='n')showNorma(N.get(S.sel.id));
      else if(S.sel.t==='a')showArt(A.get(S.sel.id));
      else if(S.sel.t==='x')showAnti(X.get(S.sel.id));
    }else{if(S.tab==='wiki'&&!opts.keepTab)selectTab('normas');summary();history.replaceState(null,'',location.pathname)}
    setTimeout(()=>{if(cy){applyGraph();cy.resize();relayout()}},180);
  }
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
    const st=w.estado_calculado==='requiere_revision'?'⚠ Requiere revisión':'Al día';
    const jurs=(w.jurisdicciones||[]).map(x=>x.toUpperCase()).join(' · ');
    const mats=(w.materias||[]).slice(0,2).map(m=>MAT.get(m)||m.replace(/^materia\//,'')).join(' · ');
    const capHtml=caps.length?`<ol class="whc">${caps.slice(0,3).map(c=>`<li>${esc(c.titulo)}</li>`).join('')}${caps.length>3?`<li style="color:var(--sec)">y ${caps.length-3} capítulo(s) más…</li>`:''}</ol>`:'';
    return`<div class="wHomeCard" data-t="w" data-id="${esc(w.slug)}"><div class="whm">${esc(jurs)}${mats?' · '+esc(mats):''}</div><div class="wht">${esc(w.titulo)}</div>${capHtml}<div class="whf"><span>${esc(st)}</span><span>${(w.dependencias_normas||[]).length} normas · ${(w.wikis_relacionadas||[]).length} enlaces</span></div></div>`;
  }).join('');
  const colMap=new Map();
  (D.wikis||[]).forEach(w=>(w.colaboradores||[]).forEach(c=>{const k=(c.github||c.nombre||'').toLowerCase();if(k&&!colMap.has(k))colMap.set(k,c)}));
  const cols=Array.from(colMap.values());
  const colHtml=cols.length?`<h3><span>Colaboradores de la Wiki</span><span>${cols.length}</span></h3><div class="hint" style="padding-top:10px">${cols.map(fmtColab).filter(Boolean).join(' · ')}</div>`:'';
  $('#ins').innerHTML=`<div class="doc-shell"><div class="ih" style="border-top:10px solid var(--ink)"><div class="kick">Modo Solo Wiki · Enciclopedia jurídica conectada al grafo</div><h2>${list.length} ${list.length===1?'página':'páginas'} en la Wiki jurídica</h2></div>
  <div class="hint" style="padding-top:16px">Lee cada institución jurídica con sus subcapítulos, citas literales verificadas y enlaces entre temas —sin necesidad de abrir el grafo. Cuando quieras ver el mapa de relaciones de una página, pulsa <b>Ver mapa en el grafo</b>.</div>
  ${cards?`<div class="wiki-cards">${cards}</div>`:'<div class="more">Ninguna página wiki coincide con el filtro actual.</div>'}${colHtml}</div>`;
}
function applyGraph(){
  if(S.scope){
    cy.nodes('.art').forEach(n=>{const a=A.get(n.id());n.toggleClass('faded',!!(S.q&&a&&!nz(a.numero_articulo+' '+a.titulo_articulo+' '+a.contenido_md).includes(S.q)))});
    return;
  }
  cy.edges().forEach(e=>{
    const hideFund=S.onlyFund&&!e.hasClass('deriva')&&!e.hasClass('anti');
    e.toggleClass('off',hideFund);
  });
  cy.nodes().not('.slab').forEach(n=>{
    const x=N.get(n.id());
    const inBoard=S.board===null||S.board.has(n.id());
    const ok=inBoard&&(S.j==='todas'||jk(x.jurisdiccion)===S.j)&&live(x);
    n.toggleClass('off',!ok);
  });
  if(S.onlyConn){
    cy.nodes(':visible').not('.slab').forEach(n=>{
      const hasEdge=n.connectedEdges(':visible').some(e=>!e.source().hasClass('off')&&!e.target().hasClass('off'));
      if(!hasEdge)n.addClass('off');
    });
  }
  updateScopeBar();
  if(!S.sel){reset();if(S.q)cy.nodes(':visible').not('.slab').forEach(n=>{const x=N.get(n.id());n.toggleClass('faded',!nz(x.id+' '+x.titulo).includes(S.q))})}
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
  $('#tc-wiki').textContent=show?wCnt:(D.wikis?.length||'');
}
function renderList(){
  updateTabCounts();
  let h='',k=0,c=0;
  if(S.tab==='normas')D.normas.forEach(n=>{if(pass(n,n.jurisdiccion,n.id+' '+n.titulo+' '+n.tipo_dispositivo)){const tag=(LOADED.has(n.id)?' · ✓':'')+(S.board&&S.board.has(n.id)?' · en pizarra':'');h+=row('n',n.id,n.jurisdiccion,n.nombre_corto||n.titulo,(NIVTXT[n.nivel]||'')+' · '+(n.articulos_count||0)+' arts'+tag)}});
  else if(S.tab==='articulos'){
    if(D.partitioned&&!D.articulos.length){
      h='<div class="more">Modo ligero activo: abre una norma en la pestaña <b>Normas</b> para cargar su articulado bajo demanda sin descargar todo el grafo.</div>';
    }else{
      D.articulos.forEach(a=>{if(pass(a,a.jurisdiccion,a.id+' '+a.numero_articulo+' '+a.titulo_articulo+' '+a.norma_id)){c++;if(k++<400)h+=row('a',a.id,a.jurisdiccion,(a.titulo_articulo||AN(a.numero_articulo)),nm(a.norma_id)+' · '+an(a.numero_articulo))}});
      if(D.partitioned)h=`<div class="more">Artículos cargados de ${LOADED.size} norma(s). Abre otra norma para sumar su articulado.</div>`+h;
    }
  }
  else if(S.tab==='wiki'){
    (D.wikis||[]).forEach(w=>{
      const jurOk=S.j==='todas'||(w.jurisdicciones||[]).some(x=>jk(x)===S.j);
      const subTxt=(w.subcapitulos||[]).map(x=>x.titulo).join(' ');
      const qOk=!S.q||nz(w.titulo+' '+w.slug+' '+(w.alias||[]).join(' ')+' '+subTxt).includes(S.q);
      if(jurOk&&qOk){
        const st=w.estado_calculado==='requiere_revision'?'⚠ requiere revisión':'al día';
        const caps=(w.subcapitulos||[]).length;
        h+=row('w',w.slug,'',w.titulo,`${st}${caps?' · '+caps+' cap.':''} · ${w.dependencias_normas.length} normas`);
      }
    });
    if(!h)h='<div class="more">Sin páginas wiki para este filtro.</div>';
  }
  else D.antinomias.forEach(a=>{const j=N.get(normOf(a.norma_a_id))?.jurisdiccion;if((S.j==='todas'||[a.norma_a_id,a.norma_b_id].some(i=>jk(N.get(normOf(i))?.jurisdiccion)===S.j))&&(!S.q||nz(a.id+' '+a.titulo).includes(S.q)))h+=row('x',a.id,j,a.titulo,String(a.tipo_antinomia||'').toLowerCase()+' · '+String(a.estado||'').toLowerCase())});
  if(c>400)h+=`<div class="more">${fmt(c-400)} más. Escribe en el buscador para acotar.</div>`;
  $('#list').innerHTML=h||'<div class="more">Nada coincide con la búsqueda o los filtros.</div>';
}
const kv=rows=>'<table class="kv">'+rows.filter(r=>r[1]!==''&&r[1]!=null).map(r=>`<tr><th>${r[0]}</th><td>${r[2]?r[1]:esc(r[1])}</td></tr>`).join('')+'</table>';
const lk=(t,id,txt)=>`<span class="lk" data-t="${t}" data-id="${esc(id)}">${esc(txt)}</span>`;
function summary(){
  setWide(false);
  if(S.solo){showWikiHome();return}
  const g={};['pe','co','cl','mila','can'].forEach(j=>g[j]={n:0,a:0,v:0});
  D.normas.forEach(n=>{const j=jk(n.jurisdiccion);if(g[j]){g[j].n++;g[j].a+=(n.articulos_count||0);if(/vigente/i.test(n.estado||''))g[j].v++}});
  const NOMJ={pe:'Perú',co:'Colombia',cl:'Chile',mila:'MILA',can:'Comunidad Andina'};
  $('#ins').innerHTML=`<div class="doc-shell"><div class="ih"><h2>${fmt(D.normas.length)} normas de ${Object.values(g).filter(x=>x.n).length} ordenamientos</h2></div>
  <div class="hint" style="padding-top:16px">Explora <b>norma por norma</b> sin descargar todo el corpus, limpia el lienzo con <b>Pizarra limpia</b> o pasa a <b>Solo Wiki</b> arriba si prefieres leer directamente la enciclopedia jurídica.</div>
  <table class="kv"><tr><th></th><td style="color:var(--sec)">Normas · artículos · vigentes</td></tr>${Object.entries(g).filter(([,x])=>x.n).map(([j,x])=>`<tr><th class="j"><span class="jc" style="background:var(--${j});display:inline-block;width:40px;margin-right:8px">${j.toUpperCase()}</span>${NOMJ[j]}</th><td>${fmt(x.n)} · ${fmt(x.a)} · ${fmt(x.v)}</td></tr>`).join('')}</table>
  ${(D.wikis||[]).length?`<h3><span>Wiki jurídica</span><span>${D.wikis.length}</span></h3>${D.wikis.map(w=>`<div class="mini" data-t="w" data-id="${esc(w.slug)}"><span>WIKI</span><span>${esc(w.titulo)}</span></div>`).join('')}`:''}
  ${D.antinomias.length?`<h3><span>Antinomias</span><span>${D.antinomias.length}</span></h3>${D.antinomias.map(a=>`<div class="mini" data-t="x" data-id="${esc(a.id)}"><span style="color:var(--anti)">${esc(String(a.tipo_antinomia||'').toLowerCase())}</span><span>${esc(a.titulo)}</span></div>`).join('')}`:''}</div>`;
}
function artRows(nid,q){
  if(D.partitioned&&!LOADED.has(nid))return'<div class="more">Cargando articulado de esta norma…</div>';
  return(ART.get(nid)||[]).filter(a=>!q||nz(a.numero_articulo+' '+a.titulo_articulo+' '+a.contenido_md).includes(q)).slice(0,300).map(a=>`<div class="mini" data-t="a" data-id="${esc(a.id)}"><span>${esc(/^\d/.test(a.numero_articulo)?'Art. '+a.numero_articulo:String(a.numero_articulo).replace(/ Disposición Complementaria /,' D.C. ').replace(/ Disposición /,' D. '))}</span><span>${esc(a.titulo_articulo||'')}</span></div>`).join('')||'<div class="more">Ningún artículo coincide.</div>';
}
const DERIVA=['SE_FUNDAMENTA_EN','REGLAMENTA','SISTEMATIZA_TUO'];
const TIPOTXT={LEY:'ley',DECRETO_LEGISLATIVO:'decreto legislativo',DECRETO_SUPREMO:'decreto supremo',DECRETO_LEY:'decreto ley',DECRETO:'decreto',RESOLUCION_SBS:'resolución SBS',RESOLUCION_SMV:'resolución SMV',RESOLUCION:'resolución',DECISION:'decisión andina',DECISION_CAN:'decisión andina',CIRCULAR:'circular',ACUERDO:'acuerdo',MEMORANDO:'memorando de entendimiento',NORMA_CARACTER_GENERAL:'norma de carácter general',DECRETO_UNICO:'decreto único reglamentario',DECRETO_REGLAMENTARIO:'decreto reglamentario',LEY_MARCO:'ley marco',CONVENIO_INTEGRACION:'convenio de integración',MEMORANDO_ENTENDIMIENTO:'memorando de entendimiento'};
const tipoTxt=t=>TIPOTXT[String(t||'').toUpperCase()]||String(t||'').toLowerCase().replace(/_/g,' ');
const VIA={competencia_constitucional:'competencia atribuida por la Constitución',delegacion_facultades:'delegación de facultades (ley autoritativa)',potestad_reglamentaria:'potestad reglamentaria',atribucion_legal:'atribución conferida por ley',autorizacion_tuo:'autorización para aprobar el TUO',complementa_norma_comunitaria:'complementa una norma comunitaria andina',desarrolla_mandato:'desarrolla un mandato superior'};
const NIVTXT={SUPRANACIONAL:'Supranacional (comunitario andino)',CONSTITUCIONAL:'Constitucional',LEGAL:'Rango de ley',REGLAMENTARIO:'Reglamentario',ADMINISTRATIVO:'Administrativo / regulador',INTEGRACION:'Acuerdo de integración'};
function nace(n){
  const up=D.aristas.filter(e=>DERIVA.includes(String(e.tipo).toUpperCase())&&normOf(e.origen_id)===n.id&&normOf(e.destino_id)!==n.id);
  const down=D.aristas.filter(e=>DERIVA.includes(String(e.tipo).toUpperCase())&&normOf(e.destino_id)===n.id&&normOf(e.origen_id)!==n.id);
  const it=(e,otro)=>`<div class="nace" data-t="e" data-id="${esc(e.id)}"><span class="v">${esc(verbo(e.tipo))}${e.via&&VIA[e.via]?' · '+esc(VIA[e.via]):''}</span>${esc(lbl(otro))}${e.ancla_texto?`<q>«${esc(e.ancla_texto)}»</q>`:''}</div>`;
  const ext=(n.fundamentos_externos||[]).map(f=>`<div class="nace ext"><span class="v">Fundamento que aún no está en IusGraph</span>${esc(f.norma||'')}${f.cita?`<q>«${esc(f.cita)}»</q>`:''}</div>`).join('');
  let h='';
  if(up.length||ext)h+=`<h3><span>De dónde nace</span><span>${up.length+(n.fundamentos_externos||[]).length}</span></h3>${up.map(e=>it(e,e.destino_id)).join('')}${ext}`;
  else if(!['CONSTITUCIONAL','SUPRANACIONAL'].includes(n.nivel))h+=`<h3><span>De dónde nace</span><span>—</span></h3><div class="hint">Su texto no invoca un fundamento concreto.</div>`;
  if(down.length)h+=`<h3><span>Normas que nacen de ella</span><span>${down.length}</span></h3>${down.map(e=>`<div class="nace" data-t="e" data-id="${esc(e.id)}"><span class="v">${esc(verbo(e.tipo))} ${esc(normOf(e.destino_id)===e.destino_id?'esta norma':an(A.get(e.destino_id)?.numero_articulo||String(e.destino_id).split('/art/')[1]?.split('@')[0]||''))}${e.via&&VIA[e.via]?' · '+esc(VIA[e.via]):''}</span>${esc(lbl(e.origen_id))}</div>`).join('')}`;
  return h;
}
function navBarHtml(hashParam){
  const prev=HIST.length?HIST[HIST.length-1]:null;
  const backBtn=prev?`<button id="btnHistBack">← ${esc(prev.label.length>32?prev.label.slice(0,31)+'…':prev.label)}</button>`:(S.solo?`<button id="btnWikiHomeTop">← Portada Wiki</button>`:'<span></span>');
  const copyBtn=hashParam?`<button id="btnCopyLink" title="Copiar enlace directo">Copiar enlace</button>`:'';
  return (prev||S.solo||hashParam)?`<div class="navBar">${backBtn}${copyBtn}</div>`:'';
}
function bindNavBar(hashParam){
  const bb=$('#btnHistBack');
  if(bb)bb.onclick=()=>{const prev=HIST.pop();if(prev)open(prev.t,prev.id,true,true)};
  const wh=$('#btnWikiHomeTop');
  if(wh)wh.onclick=()=>{S.sel=null;history.replaceState(null,'','#wiki');renderList();showWikiHome()};
  const cb=$('#btnCopyLink');
  if(cb&&hashParam)cb.onclick=()=>{
    const url=location.origin+location.pathname+'#'+hashParam;
    navigator.clipboard?.writeText(url).then(()=>{cb.textContent='Copiado';setTimeout(()=>{cb.textContent='Copiar enlace'},1400)}).catch(()=>{location.hash=hashParam});
  };
}
function wikisDeNorma(nid){return (D.wikis||[]).filter(w=>(w.dependencias_normas||[]).includes(nid))}
function wikisDeAnti(aid){return (D.wikis||[]).filter(w=>(w.antinomias_ids||[]).includes(aid))}
function showNorma(n){
  setWide(false);
  const src=/^https?:\/\//.test(n.fuente_oficial||'')?`<a href="${esc(n.fuente_oficial)}" target="_blank" rel="noopener">${esc(n.fuente_oficial.replace(/^https?:\/\//,'').slice(0,42))}</a>`:esc(n.fuente_oficial||'');
  const mod=n.ultima_norma_modificatoria_id?esc(n.fecha_ultima_modificacion||'')+' · '+(N.has(n.ultima_norma_modificatoria_id)?lk('n',n.ultima_norma_modificatoria_id,short(n.ultima_norma_modificatoria_id)):esc(n.ultima_norma_modificatoria_id)):esc(n.fecha_ultima_modificacion||'');
  const rel=[];
  D.aristas.forEach(e=>{const s=normOf(e.origen_id),t=normOf(e.destino_id);if(s===n.id&&t!==n.id)rel.push(['e',e.id,verbo(e.tipo)+' →',t,e]);else if(t===n.id&&s!==n.id)rel.push(['e',e.id,'← '+verbo(e.tipo),s,e])});
  D.antinomias.forEach(a=>{const sa=normOf(a.norma_a_id),sb=normOf(a.norma_b_id);if(sa===n.id||sb===n.id)rel.push(['x',a.id,'antinomia',sa===n.id?sb:sa])});
  const totalArts=LOADED.has(n.id)?(ART.get(n.id)||[]).length:(n.articulos_count||0);
  const intraN=LOADED.has(n.id)?(INTRA.get(n.id)||[]).length:(n.intra_count||0);
  const inBoard=S.board!==null&&S.board.has(n.id);
  const wList=wikisDeNorma(n.id);
  const btnGraph=S.scope===n.id
    ?`<button class="cta sec" id="btnScopeToggle"><span>← Volver al mapa</span></button>`
    :`<button class="cta" id="btnScopeToggle"><span>Grafo interno (${fmt(totalArts)} arts · ${fmt(intraN)} rel.)</span></button>`;
  const btnBoard=`<button class="cta sec" id="btnBoardNorma" style="width:auto;white-space:nowrap">${inBoard?'− Quitar de pizarra':'+ Pizarra'}</button>`;
  const hp='n='+encodeURIComponent(n.id);
  $('#ins').innerHTML=`<div class="doc-shell narrow">${navBarHtml(hp)}<div class="ih" style="border-top:10px solid ${jcol(n.jurisdiccion)}"><div class="kick">${esc(NIVTXT[n.nivel]||'')}${tipoTxt(n.tipo_dispositivo)&&n.nivel!=='CONSTITUCIONAL'?' · '+esc(tipoTxt(n.tipo_dispositivo)):''}</div><h2>${esc(n.titulo)}</h2></div>
  <div class="ctaRow">${btnGraph}${btnBoard}</div>
  ${kv([['Estado',String(n.estado||'').toLowerCase()],['Vigencia',per(n)],['Rango',n.tuo_de?'El de la norma que ordena':''],['Última modificación',mod,1],['Fuente',src,1],['SPIJ',n.id_spij],['SUIN',n.id_suin],['Revisada contra la fuente',n.fecha_auditoria_fuente],['Materias',(n.materias||[]).map(m=>MAT.get(m)||m.replace(/^materia\//,'')).join(' · ')],['Identificador',`<code>${esc(n.id)}</code>`,1]])}
  ${wList.length?`<h3><span>En las wikis</span><span>${wList.length}</span></h3>${wList.map(w=>`<div class="mini" data-t="w" data-id="${esc(w.slug)}"><span>WIKI</span><span>${esc(w.titulo)}</span></div>`).join('')}`:''}
  ${n.resumen?`<h3><span>Resumen</span></h3><div class="sum">${md(n.resumen)}</div>`:''}
  ${nace(n)}
  <h3><span>Artículos y versiones</span><span>${fmt(totalArts)}</span></h3><input id="aq" placeholder="Filtrar por número o palabra" autocomplete="off"><div id="al">${artRows(n.id,'')}</div>
  <h3><span>Todas sus relaciones</span><span>${rel.length}</span></h3>${rel.slice(0,300).map(r=>`<div class="mini rl" data-t="${r[0]}" data-id="${esc(r[1])}"><span style="${r[0]==='x'?'color:var(--anti)':''}">${esc(r[2])}</span><span>${esc(r[4]?lbl(r[2].startsWith('←')?r[4].origen_id:r[4].destino_id):nm(r[3]))}</span></div>`).join('')||'<div class="more">—</div>'}</div>`;
  bindNavBar(hp);
  $('#btnScopeToggle').onclick=()=>{if(S.solo)setMode('grafo',{keepSel:true});S.scope===n.id?exitScopeOrBoard():enterNormaGraph(n.id)};
  $('#btnBoardNorma').onclick=()=>{if(S.solo)setMode('grafo',{keepSel:true});toggleBoardNorma(n.id)};
  $('#aq').oninput=e=>$('#al').innerHTML=artRows(n.id,nz(e.target.value));
  if(D.partitioned&&!LOADED.has(n.id)){
    loadNorma(n.id).then(()=>{
      if(S.sel&&S.sel.t==='n'&&S.sel.id===n.id){$('#al').innerHTML=artRows(n.id,nz($('#aq')?.value||''));renderList()}
    }).catch(()=>{$('#al')&&($('#al').innerHTML='<div class="more">No se pudo descargar el paquete de esta norma.</div>')});
  }
}
function showArt(a){
  setWide(false);
  const intra=(INTRA.get(a.norma_id)||[]).filter(e=>e.origen_id===a.id||e.destino_id===a.id);
  $('#ins').innerHTML=`<div class="doc-shell narrow">${navBarHtml('')}<button class="back" data-t="n" data-id="${esc(a.norma_id)}">← ${esc(nm(a.norma_id))}</button><div class="ih" style="border-top:10px solid ${jcol(a.jurisdiccion)}"><div class="kick">${esc(AN(a.numero_articulo))}</div><h2>${esc(a.titulo_articulo||AN(a.numero_articulo))}</h2></div>
  ${kv([['Estado',String(a.estado||'').toLowerCase()],['Esta versión rige',per(a)],['Identificador',`<code>${esc(a.id)}</code>`,1]])}<div class="prose">${md(a.contenido_md)}</div>
  ${intra.length?`<h3><span>Relaciones internas</span><span>${intra.length}</span></h3>${intra.slice(0,80).map(e=>{const out=e.origen_id===a.id;return`<div class="mini rl" data-t="e" data-id="${esc(e.id)}"><span style="${e.tipo==='EXCEPCIONA'?'color:var(--anti)':''}">${esc(out?verbo(e.tipo)+' →':'← '+verbo(e.tipo))}</span><span>${esc(lbl(out?e.destino_id:e.origen_id))}</span></div>`}).join('')}`:''}</div>`;
  bindNavBar('');
}
async function showWiki(meta){
  if(!meta)return;
  const hp='w='+encodeURIComponent(meta.slug)+(S.solo?'&solo=1':'');
  $('#ins').innerHTML=`<div class="doc-shell">${navBarHtml(hp)}<div class="ih" style="border-top:10px solid var(--ink)"><div class="kick">Wiki jurídica · cargando…</div><h2>${esc(meta.titulo)}</h2></div><div class="more">Cargando página wiki…</div></div>`;
  bindNavBar(hp);
  let w;
  try{w=await loadWiki(meta.slug)}catch(err){$('#ins').innerHTML=`<div class="doc-shell">${navBarHtml('')}<div class="ih" style="border-top:10px solid var(--anti)"><h2>No se pudo cargar la wiki</h2></div><div class="more">${esc(String(err.message||err))}</div></div>`;bindNavBar('');return}
  if(!S.sel||S.sel.t!=='w'||S.sel.id!==meta.slug)return;
  const st=w.estado_calculado==='requiere_revision'?'Requiere revisión':'Publicada · al día';
  const alertasHtml=(w.alertas||[]).length?`<div class="alertBox"><b>Alertas de vigencia (${w.alertas.length}):</b><ul>${w.alertas.map(a=>`<li><code>${esc(a.target_id)}</code> — ${esc(a.detalle||a.motivo)}</li>`).join('')}</ul></div>`:'';
  const parsed=md(w.contenido_md,{withToc:true,foldEvol:true});
  const tocItems=parsed.toc.map(x=>`<li><a data-jump="${x.id}">${esc(x.title)}</a></li>`).join('');
  const tocHtml=parsed.toc.length>2?`<div class="toc toc-inline"><div class="tt">Contenido</div><ol>${tocItems}</ol></div>`:'';
  const relW=w.wikis_relacionadas||[];
  const backW=w.enlazada_desde||[];
  const renderWCard=x=>`<div class="wcard${x.existe===false?' miss':''}"${x.existe===false?'':` data-t="w" data-id="${esc(x.slug)}"`}><div class="wr">${esc(RELWIKI[x.relacion]||x.relacion||'Relacionada')}</div><div class="wt">${esc(x.titulo)}</div>${x.nota?`<div class="wn">${esc(x.nota)}</div>`:''}</div>`;
  const redWikiHtml=(relW.length?`<h3><span>Wikis relacionadas</span><span>${relW.length}</span></h3>${relW.map(renderWCard).join('')}`:'')
    +(backW.length?`<h3><span>Enlazada desde</span><span>${backW.length}</span></h3>${backW.map(renderWCard).join('')}`:'');
  const hasRail=parsed.toc.length>2||relW.length>0||backW.length>0;
  const railHtml=hasRail?`<aside class="wiki-rail">${parsed.toc.length>2?`<div class="rt">Contenido</div><ol>${tocItems}</ol>`:''}${relW.length?`<div class="rt">Wikis relacionadas (${relW.length})</div>${relW.map(renderWCard).join('')}`:''}${backW.length?`<div class="rt">Enlazada desde (${backW.length})</div>${backW.map(renderWCard).join('')}`:''}</aside>`:'';
  const secBtns=S.solo
    ?`<button class="cta sec" id="btnWikiHome" style="width:auto;white-space:nowrap">Todas las wikis</button>`
    :`<button class="cta sec" id="btnWikiSolo" style="width:auto;white-space:nowrap" title="Ocultar el grafo y operar solo en la Wiki">Solo Wiki</button><button class="cta sec" id="btnWikiWide" style="width:auto;white-space:nowrap">${S.wide?'Vista normal':'Ampliar'}</button>`;
  const colsHtml=(w.colaboradores||[]).map(fmtColab).filter(Boolean).join(' · ');
  $('#ins').innerHTML=`<div class="doc-shell">${navBarHtml(hp)}<div class="ih" style="border-top:10px solid ${w.estado_calculado==='requiere_revision'?'var(--anti)':'var(--ink)'}"><div class="kick">Wiki jurídica · ${esc(st)} · corte ${esc(w.fecha_corte||'—')}</div><h2>${esc(w.titulo)}</h2></div>
  <div class="ctaRow">
    <button class="cta" id="btnWikiGraph"><span>Ver mapa de esta wiki en el grafo (${(w.dependencias_normas||[]).length} normas)</span></button>
    ${secBtns}
  </div>
  ${alertasHtml}
  ${kv([['Jurisdicciones',(w.jurisdicciones||[]).map(x=>x.toUpperCase()).join(' · ')],['Materias',(w.materias||[]).map(m=>MAT.get(m)||m.replace(/^materia\//,'')).join(' · ')],['Colaboradores',colsHtml,1],['Normas citadas',(w.dependencias_normas||[]).map(id=>lk('n',id,nm(id))).join(' · '),1]])}
  <div class="wiki-grid${hasRail?' has-rail':''}">
    <div class="wiki-main">
      ${tocHtml}
      <div class="prose">${parsed.html}</div>
      ${redWikiHtml?`<div class="red-inline">${redWikiHtml}</div>`:''}
    </div>
    ${railHtml}
  </div></div>`;
  bindNavBar(hp);
  $('#btnWikiGraph').onclick=()=>{
    const label='Wiki: '+(w.titulo.length>38?w.titulo.slice(0,37)+'…':w.titulo);
    if(S.solo)setMode('grafo',{keepSel:true});
    enterBoard(w.dependencias_normas||[],label);
  };
  if($('#btnWikiWide'))$('#btnWikiWide').onclick=()=>{setWide(!S.wide);$('#btnWikiWide').textContent=S.wide?'Vista normal':'Ampliar'};
  if($('#btnWikiSolo'))$('#btnWikiSolo').onclick=()=>setMode('wiki');
  if($('#btnWikiHome'))$('#btnWikiHome').onclick=()=>{S.sel=null;history.replaceState(null,'','#wiki');renderList();showWikiHome()};
  document.querySelectorAll('a[data-jump]').forEach(a=>{a.onclick=()=>{const el=document.getElementById(a.dataset.jump);if(el)el.scrollIntoView({behavior:'smooth',block:'start'})}});
}
function showAnti(x){
  setWide(false);
  const wList=wikisDeAnti(x.id);
  const side=id=>{const nid=normOf(id),n=N.get(nid),a=A.get(id);const art=a?`${AN(a.numero_articulo)} · ${per(a)}`:'';return`<div data-t="${a?'a':'n'}" data-id="${esc(a?id:nid)}" style="border-top:8px solid ${jcol(n?.jurisdiccion)}"><div class="kick">${esc(art)}</div><div class="t">${esc(n?(n.nombre_corto||n.titulo):id)}</div>${a?`<div class="t" style="opacity:.75">${esc(a.titulo_articulo||'')}</div>`:''}${x.prevalece_id===id?'<div class="p">Prevalece</div>':''}</div>`};
  $('#ins').innerHTML=`<div class="doc-shell narrow">${navBarHtml('')}<div class="ih" style="border-top:10px solid var(--anti)"><div class="kick">Antinomia ${esc(String(x.tipo_antinomia||'').toLowerCase())}</div><h2>${esc(x.titulo)}</h2></div><div class="vs">${side(x.norma_a_id)}${side(x.norma_b_id)}</div>
  ${kv([['Estado',String(x.estado||'').toLowerCase()],['Prevalece',x.prevalece_id?lk('n',x.prevalece_id,lbl(x.prevalece_id)):'—',1],['Identificador',`<code>${esc(x.id)}</code>`,1]])}
  ${wList.length?`<h3><span>En las wikis</span><span>${wList.length}</span></h3>${wList.map(w=>`<div class="mini" data-t="w" data-id="${esc(w.slug)}"><span>WIKI</span><span>${esc(w.titulo)}</span></div>`).join('')}`:''}
  <h3><span>Criterios de solución</span><span>${(x.criterios||[]).length}</span></h3><ul class="crit">${(x.criterios||[]).map(c=>`<li>${esc(typeof c==='string'?c:JSON.stringify(c))}</li>`).join('')}</ul>
  <h3><span>Análisis</span></h3><div class="prose">${md(x.analisis_md)}</div></div>`;
  bindNavBar('');
}
function showEdge(e){
  setWide(false);
  const T=TIPOS[String(e.tipo||'').toUpperCase()]||[verbo(e.tipo),''];
  const fin=id=>{const a=A.get(id),n=N.get(normOf(id));const t=a||String(id).includes('/art/')?'a':'n',ref=t==='a'?id:normOf(id);
    const sub=a?[a.titulo_articulo,'vigente '+per(a)+(a.estado&&!/vigente/i.test(a.estado)?' · '+a.estado:'')].filter(Boolean).join(' · '):(n?n.titulo:'');
    return`<div class="end" data-t="${t}" data-id="${esc(ref)}" style="color:${jcol(n?.jurisdiccion)}">${esc(lbl(id))}</div><div class="sub">${esc(sub)}</div>`};
  const anclaEn=e.ancla_en==='destino'?e.destino_id:e.origen_id;
  const cita=e.ancla_texto?`<h3><span>Dónde lo dice</span></h3><div class="quote"><span class="src">Texto de ${esc(lbl(anclaEn))}</span>«${esc(e.ancla_texto)}»</div>`
    :(e.ancla_en==='ninguna'?`<h3><span>Dónde lo dice</span></h3><div class="hint">Relación implícita: no hay una remisión expresa en el texto; se sustenta en la explicación de abajo.</div>`:'');
  $('#ins').innerHTML=`<div class="doc-shell narrow">${navBarHtml('')}${e.vigencia_historica?'<div class="ih"><div class="kick" style="margin:0">Relación histórica: describe una versión que ya no rige.</div></div>':''}
  <div class="rel">${fin(e.origen_id)}<div class="verb">${esc(T[0])} ↓</div>${fin(e.destino_id)}</div>
  ${T[1]?`<h3><span>Qué significa «${esc(T[0])}»</span></h3><div class="hint">${esc(T[1])}</div>`:''}
  ${cita}
  ${e.justificacion?`<h3><span>Explicación</span></h3><div class="sum">${md(e.justificacion)}</div>`:''}
  ${kv([['Quién la estableció',CONF[e.nivel_confianza]||e.nivel_confianza],['Vía',e.via&&VIA[e.via]?VIA[e.via]:''],['Identificador',`<code>${esc(e.id)}</code>`,1]])}</div>`;
  bindNavBar('');
}
function showGrupo(g){
  setWide(false);
  const T=TIPOS[String(g.tipo||'').toUpperCase()]||[verbo(g.tipo),''];
  $('#ins').innerHTML=`<div class="doc-shell narrow">${navBarHtml('')}<div class="ih"><div class="kick" style="margin:0">${g.ids.length} relaciones del mismo tipo entre estas dos normas</div></div>
  <div class="rel"><div class="end" data-t="n" data-id="${esc(g.s)}" style="color:${jcol(N.get(g.s)?.jurisdiccion)}">${esc(nm(g.s))}</div><div class="verb">${esc(T[0])} ↓</div><div class="end" data-t="n" data-id="${esc(g.t)}" style="color:${jcol(N.get(g.t)?.jurisdiccion)}">${esc(nm(g.t))}</div></div>
  ${T[1]?`<h3><span>Qué significa «${esc(T[0])}»</span></h3><div class="hint">${esc(T[1])}</div>`:''}
  <h3><span>Artículo por artículo</span><span>${g.ids.length}</span></h3>${[...g.ids].map(i=>{const e=E.get(i);
    return`<div class="mini rl" data-t="e" data-id="${esc(i)}"><span>${esc(lbl(e.origen_id))} →</span><span>${esc(lbl(e.destino_id))}</span></div>`}).join('')}</div>`;
  bindNavBar('');
}
function histLabel(sel){
  if(!sel)return'';
  if(sel.t==='w')return W.get(sel.id)?.titulo||sel.id;
  if(sel.t==='n')return nm(sel.id);
  if(sel.t==='a')return lbl(sel.id);
  if(sel.t==='x')return X.get(sel.id)?.titulo||'Antinomia';
  return 'Relación';
}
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
  const map={n:N,a:A,x:X,e:E,g:G,w:W},o=map[t]?.get(id);if(!o)return;
  if(!skipHist&&S.sel&&(S.sel.t!==t||S.sel.id!==id)){
    HIST.push({t:S.sel.t,id:S.sel.id,label:histLabel(S.sel)});
    if(HIST.length>25)HIST.shift();
  }
  S.sel={t,id};cy.$(':selected').unselect();
  if(t==='w')history.replaceState(null,'','#w='+encodeURIComponent(id)+(S.solo?'&solo=1':''));
  else if(t==='n'&&!S.solo)history.replaceState(null,'','#n='+encodeURIComponent(id));
  let node;
  if(t==='w'){showWiki(o);renderList();$('#ins').scrollTop=0;return}
  if(t==='n'){showNorma(o);node=cy.getElementById(id)}
  else if(t==='a'){showArt(o);node=S.scope?cy.getElementById(id):cy.getElementById(o.norma_id)}
  else{t==='x'?showAnti(o):t==='g'?showGrupo(o):showEdge(o);const ed=cy.getElementById(t==='g'?id:(t==='x'?'x:':'e:')+id);if(ed.nonempty()){reset();cy.elements().not('.slab').addClass('faded');ed.union(ed.connectedNodes()).removeClass('faded').addClass('hl');ed.select()}}
  if(!S.solo&&node&&node.nonempty()&&!node.hasClass('off')){ego(node);if(center)cy.animate({center:{eles:node},duration:260})}
  $('#ins').scrollTop=0;renderList();
}
function apply(){renderList();if(!S.solo)applyGraph();else if(!S.sel)showWikiHome()}
function counts(){const c=D.counts||{},an=c.antinomias??D.antinomias.length,wk=c.wikis??(D.wikis||[]).length;$('#counts').innerHTML=`<span><b>${fmt(c.normas??D.normas.length)}</b>normas</span><span><b>${fmt(c.articulos??D.articulos.length)}</b>artículos</span><span><b>${fmt(c.aristas??D.aristas.length)}</b>relaciones</span>${wk?`<span><b>${fmt(wk)}</b>wikis</span>`:''}${an?`<span class="x"><b>${fmt(an)}</b>${an===1?'antinomia':'antinomias'}</span>`:''}${MODE_LABEL?`<span class="badge">${esc(MODE_LABEL)}</span>`:''}`}
function theme(t){document.documentElement.dataset.theme=t;$('#theme').textContent=t==='noche'?'Concreto':'Noche';localStorage.setItem('lx-theme',t);if(cy)cy.style(style())}
theme(localStorage.getItem('lx-theme')==='noche'?'noche':'concreto');
$('#theme').onclick=()=>theme(document.documentElement.dataset.theme==='noche'?'concreto':'noche');
$('#q').oninput=e=>{S.q=nz(e.target.value.trim());apply()};
$('#date').onchange=e=>{S.date=e.target.value;if(S.scope)renderNormaGraph(S.scope);else{apply();relayout()}};
function relayout(){if(S.solo||!cy)return;if(S.scope){document.querySelector('.tools button[data-a="cose"].on')?run(COSE_ART):gridArticulos();return}document.querySelector('.tools button[data-a="cose"].on')?run(COSE):niveles()}
$('#seg').onclick=e=>{const b=e.target.closest('button');if(!b)return;S.j=b.dataset.j;document.querySelectorAll('#seg button').forEach(x=>x.classList.toggle('on',x===b));if(S.scope)exitScopeOrBoard();else{apply();relayout()}};
$('#modeSw').onclick=e=>{const b=e.target.closest('button');if(b)setMode(b.dataset.mode)};
$('#tabs').onclick=e=>{const b=e.target.closest('button');if(!b)return;selectTab(b.dataset.tab)};
function selectTab(tab){S.tab=tab;document.querySelectorAll('#tabs button').forEach(x=>x.classList.toggle('on',x.dataset.tab===tab));renderList();$('#list').scrollTop=0}
window.addEventListener('keydown',e=>{
  if(e.key==='/'&&document.activeElement.tagName!=='INPUT'){e.preventDefault();$('#q').focus();$('#q').select()}
  else if(e.key==='Escape'&&document.activeElement===$('#q')){$('#q').value='';S.q='';apply();$('#q').blur()}
});
window.addEventListener('message',e=>{
  const msg=e.data;if(!msg||typeof msg!=='object')return;
  if(msg.type==='iusgraph:mode'&&msg.mode){setMode(msg.mode);return}
  if(msg.type==='iusgraph:tab'&&msg.tab){
    if(msg.tab==='wiki')setMode('wiki');
    else{if(S.solo)setMode('grafo',{keepTab:true});selectTab(msg.tab)}
  }
});
$('#clear').onclick=()=>{
  const keepSolo=S.solo;
  HIST.length=0;
  S={tab:keepSolo?'wiki':S.tab,j:'todas',q:'',date:'',sel:null,scope:null,scopeAll:false,board:null,boardLabel:'',onlyConn:false,onlyFund:false,wide:false,solo:keepSolo};
  $('#q').value='';$('#date').value='';
  document.querySelectorAll('#seg button').forEach(x=>x.classList.toggle('on',x.dataset.j==='todas'));
  syncToolToggles();updateScopeBar();
  if(keepSolo){history.replaceState(null,'','#wiki');renderList();showWikiHome()}
  else{setWide(false);history.replaceState(null,'',location.pathname);initGraph();apply();reset();summary();niveles()}
};
$('#btnBackMap').onclick=()=>exitScopeOrBoard();
$('#btnScopeAll').onclick=()=>{S.scopeAll=!S.scopeAll;if(S.scope)renderNormaGraph(S.scope)};
$('#list').onclick=e=>{const r=e.target.closest('[data-t]');if(r)open(r.dataset.t,r.dataset.id,true)};
$('#ins').onclick=e=>{const r=e.target.closest('[data-t]');if(r)open(r.dataset.t,r.dataset.id,true)};
document.querySelector('.tools').onclick=e=>{
  const a=e.target.closest('button')?.dataset.a;if(!a)return;
  if(a==='fit'){const vis=cy.elements(':visible');if(vis.nonempty())cy.animate({fit:{eles:vis,padding:40},duration:260})}
  else if(a==='cose')run(S.scope?COSE_ART:COSE);
  else if(a==='niv')niveles();
  else if(a==='board'){
    if(S.board!==null)exitScopeOrBoard();
    else enterBoard(S.sel&&S.sel.t==='n'?[S.sel.id]:[],'Pizarra limpia');
  }
  else if(a==='conn'){S.onlyConn=!S.onlyConn;syncToolToggles();applyGraph();relayout()}
  else if(a==='fund'){S.onlyFund=!S.onlyFund;syncToolToggles();applyGraph();relayout()}
  else cy.zoom({level:cy.zoom()*(a==='in'?1.25:.8),renderedPosition:{x:cy.width()/2,y:cy.height()/2}});
};
const fetchIndex=()=>fetch('./index.json').then(r=>r.ok?r.json():fetch('./graph_data.json').then(r2=>{if(!r2.ok)throw new Error(r2.status);return r2.json()}));
const fetchMode=()=>fetch('./api/mode').then(r=>r.ok?r.json():{}).catch(()=>({}));
Promise.all([fetchIndex(),fetchMode(),document.fonts.ready]).then(([d,m])=>{
  MODE_LABEL=m&&m.mode==='ondemand'?'Bajo demanda (HF)':(m&&m.mode==='offline'?'Base local offline':'');
  D={partitioned:Boolean(d.partitioned),counts:d.counts||{},normas:d.normas||[],articulos:d.articulos||[],aristas:d.aristas||[],antinomias:d.antinomias||[],wikis:d.wikis||[]};
  (d.materias||[]).forEach(x=>MAT.set(x.id,x.nombre));
  D.normas.forEach(n=>N.set(n.id,n));
  (D.wikis||[]).forEach(w=>W.set(w.slug,w));
  D.articulos.forEach(a=>{A.set(a.id,a);(ART.get(a.norma_id)||ART.set(a.norma_id,[]).get(a.norma_id)).push(a)});
  if(!D.partitioned)D.normas.forEach(n=>LOADED.add(n.id));
  D.antinomias.forEach(x=>X.set(x.id,x));D.aristas.forEach(e=>E.set(e.id,e));
  counts();initGraph();apply();summary();
  const rawHash=location.hash.slice(1);
  const hs=new URLSearchParams(rawHash);
  hs.has('red')?run(COSE):niveles();
  if(rawHash==='wiki'||hs.get('mode')==='wiki'){setMode('wiki')}
  else if(hs.get('w')&&W.has(hs.get('w'))){
    selectTab('wiki');
    if(hs.get('solo')==='1')setMode('wiki');
    open('w',hs.get('w'),true);
  }
  else if(hs.get('g')&&N.has(hs.get('g')))enterNormaGraph(hs.get('g'));
  else if(hs.get('n')&&N.has(hs.get('n')))open('n',hs.get('n'),true);
}).catch(err=>{$('#ins').innerHTML=`<div class="ih" style="border-top:10px solid var(--anti)"><h2>No se pudieron cargar los datos</h2></div><div class="hint" style="padding-top:16px">${esc(String(err.message||err))}</div>`});
</script>
</body>
</html>
"""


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

    index_data = build_index_snapshot(db_path)
    (out_dir / "index.html").write_text(VIEWER_HTML, encoding="utf-8")
    (out_dir / "index.json").write_text(json.dumps(index_data, ensure_ascii=False), encoding="utf-8")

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
            (out_dir / rel).write_text(json.dumps(wb, ensure_ascii=False), encoding="utf-8")
            wiki_files.append(rel)

    if cname:
        (out_dir / "CNAME").write_text(cname.strip() + "\n", encoding="utf-8")
    return {
        "out_dir": str(out_dir),
        "index_bytes": (out_dir / "index.json").stat().st_size,
        "normas_exported": len(norma_files),
        "wikis_exported": len(wiki_files),
        "files": ["index.html", "index.json"] + (["CNAME"] if cname else []),
        "counts": index_data["counts"],
    }


class _OnDemandCache:
    """Caché local bajo demanda desde Hugging Face (`web/index.json` + `web/normas/*.json` + `web/wiki/*.json`)."""

    def __init__(self, remote_base: str, cache_dir: Path) -> None:
        self.remote_base = remote_base.rstrip("/")
        self.cache_dir = cache_dir
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        (self.cache_dir / "normas").mkdir(parents=True, exist_ok=True)
        (self.cache_dir / "wiki").mkdir(parents=True, exist_ok=True)
        self._ctx = _ssl_context()

    def _fetch_bytes(self, rel_path: str, *, use_etag: bool = False) -> bytes | None:
        local = self.cache_dir / rel_path
        etag_file = local.with_suffix(local.suffix + ".etag")
        url = f"{self.remote_base}/{rel_path}"

        if local.exists() and local.stat().st_size > 2 and not use_etag:
            return local.read_bytes()

        headers = {"User-Agent": "IusGraph-Viewer/0.5"}
        if use_etag and local.exists() and etag_file.exists():
            headers["If-None-Match"] = etag_file.read_text(encoding="utf-8").strip()

        req = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(req, context=self._ctx, timeout=30) as resp:
                raw = resp.read()
                etag = resp.headers.get("ETag") or resp.headers.get("X-Linked-Etag")
                local.parent.mkdir(parents=True, exist_ok=True)
                local.write_bytes(raw)
                if etag:
                    etag_file.write_text(etag, encoding="utf-8")
                return raw
        except urllib.error.HTTPError as exc:
            if exc.code == 304 and local.exists():
                return local.read_bytes()
            if local.exists():
                return local.read_bytes()
            return None
        except Exception:
            if local.exists():
                return local.read_bytes()
            return None

    def get_index(self) -> bytes | None:
        return self._fetch_bytes("index.json", use_etag=True)

    def get_norma(self, slug: str) -> bytes | None:
        if not slug or "/" in slug or "\\" in slug or ".." in slug:
            return None
        return self._fetch_bytes(f"normas/{slug}.json", use_etag=False)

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
    html_bytes = VIEWER_HTML.encode("utf-8")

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

    server = ThreadingHTTPServer((host, port), Handler)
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
