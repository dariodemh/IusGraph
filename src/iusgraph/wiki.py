"""Wiki jurídica viva (pilar 1): esqueleto determinista, escritura con secciones protegidas y detección de vigencia.

Reglas (docs/ARQUITECTURA_V0.3.md §4):
- El servidor arma las secciones factuales desde la base (marco normativo, evolución, jurisprudencia, antinomias).
  La síntesis la escribe el agente MCP y queda marcada `origen="llm"`.
- Secciones delimitadas por `<!-- iusgraph:section … -->`. El writer solo reescribe secciones gestionadas cuyo hash
  coincide con el registrado; si un humano las editó, NO las pisa: devuelve la versión nueva como conflicto.
- `managed="false"` (notas libres) y todo texto fuera de marcadores se preserva byte a byte.
- Citas literales `> [!cita] <id>` deben ser subcadena exacta del texto oficial citado (lo verifica el validador).
- Generar o actualizar una wiki es SIEMPRE opt-in: solo vía `wiki_preparar` + `confirmar_revision`.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import yaml

from .models import hash_contenido, is_active_at_date, normalizar_texto, separar_notas_editoriales

SECCION_RE = re.compile(
    r"<!--\s*iusgraph:section\s+(?P<attrs>[^>]*?)-->\n?(?P<body>.*?)<!--\s*/iusgraph:section\s*-->",
    re.DOTALL,
)
ATTR_RE = re.compile(r'(\w+)="([^"]*)"')
ID_CANONICO_RE = re.compile(
    r"`((?:pe|co|cl|mx|mila|can|int)/[a-z0-9\-]+/[a-z0-9\-]+(?:/(?:art|jur|prov)/[a-z0-9\-]+)?(?:/[a-z0-9\-]+)?(?:@\d{4}-\d{2}-\d{2})?|antinomia/[a-z0-9\-]+)`"
)
CITA_LITERAL_RE = re.compile(r"^>\s*\[!cita\]\s*(?P<id>\S+)\s*\n(?P<cuerpo>(?:>.*(?:\n|$))+)", re.MULTILINE)

SECCIONES_HISTORICAS = {"evolucion"}
ORDEN_SECCIONES = ["sintesis", "marco-normativo", "evolucion", "jurisprudencia", "antinomias", "observaciones", "notas-libres"]
TITULOS = {
    "sintesis": "Síntesis",
    "marco-normativo": "Marco normativo vigente",
    "evolucion": "Evolución normativa",
    "jurisprudencia": "Jurisprudencia y criterios",
    "antinomias": "Antinomias y tensiones interpretativas",
    "observaciones": "Observaciones (humanas)",
    "notas-libres": "Notas del autor",
}
PLACEHOLDER_SINTESIS = "_Pendiente: la síntesis la redacta el agente (nivel_confianza: llm) y la revisa un humano._"


def _hash(texto: str) -> str:
    return "sha256:" + hashlib.sha256(normalizar_texto(texto).encode("utf-8")).hexdigest()[:24]


# --------------------------------------------------------------------------------------------------------------
# Parseo / render de secciones
# --------------------------------------------------------------------------------------------------------------
def parsear_secciones(body: str) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for m in SECCION_RE.finditer(body):
        attrs = dict(ATTR_RE.findall(m.group("attrs")))
        out[attrs.get("id", f"_{len(out)}")] = {"attrs": attrs, "body": m.group("body"), "span": m.span()}
    return out


def _attrs_str(attrs: dict[str, str]) -> str:
    return " ".join(f'{k}="{v}"' for k, v in attrs.items())


def _reconstruir(attrs: dict[str, str], body: str) -> str:
    return f"<!-- iusgraph:section {_attrs_str(attrs)} -->\n{body}<!-- /iusgraph:section -->"


def render_seccion(sid: str, contenido: str, managed: str, origen: str) -> str:
    contenido = contenido.strip("\n") + "\n"
    attrs = f'id="{sid}" managed="{managed}" origen="{origen}"'
    if managed != "false":
        attrs += f' hash="{_hash(contenido)}"'
    return f"<!-- iusgraph:section {attrs} -->\n{contenido}<!-- /iusgraph:section -->"


def extraer_dependencias(body: str) -> list[str]:
    ids: list[str] = []
    for sid, sec in parsear_secciones(body).items():
        if sec["attrs"].get("managed") == "false" or sid in SECCIONES_HISTORICAS:
            continue  # la evolución cita versiones pasadas a propósito: no son dependencias vigentes
        for m in ID_CANONICO_RE.finditer(sec["body"]):
            ids.append(m.group(1))
        for m in CITA_LITERAL_RE.finditer(sec["body"]):
            ids.append(m.group("id"))
    return list(dict.fromkeys(ids))


def extraer_citas_literales(body: str) -> list[tuple[str, str]]:
    out = []
    for m in CITA_LITERAL_RE.finditer(body):
        cuerpo = "\n".join(l.lstrip(">").strip() for l in m.group("cuerpo").splitlines())
        out.append((m.group("id"), cuerpo.strip()))
    return out


def verificar_cita_literal(cita: str, texto_oficial: str) -> bool:
    normativo, _ = separar_notas_editoriales(texto_oficial)
    cita_n = normalizar_texto(cita.strip().strip("“”\"…").rstrip("."))
    return bool(cita_n) and cita_n in normalizar_texto(normativo)


# --------------------------------------------------------------------------------------------------------------
# Esqueleto determinista desde la base compilada
# --------------------------------------------------------------------------------------------------------------
def _rows(cur: sqlite3.Cursor, sql: str, params: tuple = ()) -> list[dict[str, Any]]:
    return [json.loads(r[0]) for r in cur.execute(sql, params).fetchall()]


def _tabla_existe(cur: sqlite3.Cursor, nombre: str) -> bool:
    return cur.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (nombre,)).fetchone() is not None


def _wikilink(rec: dict[str, Any], etiqueta: str) -> str:
    src = rec.get("_source_file")
    return f"[[{src[:-3]}|{etiqueta}]]" if isinstance(src, str) and src.endswith(".md") else etiqueta


def _fts_query(texto: str) -> str:
    toks = [t for t in re.findall(r"[\wáéíóúñü]+", texto.lower()) if len(t) > 3]
    return " OR ".join(f'"{t}"' for t in toks[:12])


def construir_esqueleto(
    db_path: Path,
    *,
    materias: list[str] | None = None,
    consulta: str | None = None,
    jurisdicciones: list[str] | None = None,
    fecha_corte: str | None = None,
    articulos_ids: list[str] | None = None,
    max_articulos: int = 25,
) -> dict[str, Any]:
    """Selecciona normas/artículos vigentes a `fecha_corte` y arma las secciones factuales (sin LLM)."""
    fecha_corte = fecha_corte or date.today().isoformat()
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    candidatos: dict[str, dict[str, Any]] = {}

    def _ok(a: dict[str, Any]) -> bool:
        if jurisdicciones and a.get("jurisdiccion") not in jurisdicciones:
            return False
        return is_active_at_date(a.get("vigente_desde"), a.get("vigente_hasta"), fecha_corte) and str(a.get("estado", "")).upper() not in {"SUSTITUIDO", "DEROGADO", "INCONSTITUCIONAL"}

    for aid in articulos_ids or []:
        for a in _rows(cur, "SELECT payload_json FROM articulos WHERE id = ?", (aid,)):
            candidatos[a["id"]] = a
    for mid in materias or []:
        for a in _rows(cur, "SELECT payload_json FROM articulos WHERE materias_json LIKE ?", (f'%"{mid}%',)):
            if _ok(a):
                candidatos.setdefault(a["id"], a)
    if consulta and len(candidatos) < max_articulos:
        q = _fts_query(consulta)
        if q:
            for (aid,) in cur.execute("SELECT id FROM articulos_fts WHERE articulos_fts MATCH ? ORDER BY rank LIMIT ?", (q, max_articulos * 3)).fetchall():
                for a in _rows(cur, "SELECT payload_json FROM articulos WHERE id = ?", (aid,)):
                    if _ok(a):
                        candidatos.setdefault(a["id"], a)
    articulos = list(candidatos.values())[:max_articulos]
    norma_ids = sorted({a["norma_id"] for a in articulos})
    normas = {n["id"]: n for nid in norma_ids for n in _rows(cur, "SELECT payload_json FROM normas WHERE id = ?", (nid,))}
    linajes = {a.get("linaje_id") or f"{a['norma_id']}/prov/{a['id'].split('/art/')[1].split('@')[0]}" for a in articulos}

    # Marco normativo
    marco: list[str] = []
    for nid in norma_ids:
        n = normas.get(nid, {"titulo": nid})
        marco.append(f"### {n.get('titulo', nid)} (`{nid}`)")
        for a in sorted((x for x in articulos if x["norma_id"] == nid), key=lambda x: x["id"]):
            etiqueta = f"Art. {a.get('numero_articulo')} — {a.get('titulo_articulo') or ''}".strip(" —")
            marco.append(f"- {_wikilink(a, etiqueta)} · `{a['id']}` · vigente desde {a.get('vigente_desde')}")
        marco.append("")

    # Evolución: versiones por linaje + aristas que modifican/derogan/sistematizan
    eventos: list[tuple[str, str, str]] = []
    if _tabla_existe(cur, "articulos") and linajes:
        ph = ",".join("?" * len(linajes))
        try:
            for a in _rows(cur, f"SELECT payload_json FROM articulos WHERE linaje_id IN ({ph})", tuple(linajes)):
                hito = f"Versión del art. {a.get('numero_articulo')} ({a.get('estado')})"
                if a.get("vigente_hasta"):
                    hito += f", vigente hasta {a['vigente_hasta']}"
                eventos.append((str(a.get("vigente_desde")), hito, a["id"]))
        except sqlite3.OperationalError:
            pass
    objetivos = set(norma_ids) | {a["id"] for a in articulos}
    for ar in _rows(cur, "SELECT payload_json FROM aristas WHERE tipo IN ('MODIFICA','DEROGA_EXPRESAMENTE','DEROGA_TACITAMENTE','SISTEMATIZA_TUO','INCORPORA','DECLARA_INCONSTITUCIONAL')"):
        if ar.get("destino_id") in objetivos:
            org = _rows(cur, "SELECT payload_json FROM normas WHERE id = ?", (ar["origen_id"],))
            f = (org[0].get("fecha_publicacion") or org[0].get("vigente_desde")) if org else ""
            eventos.append((str(f or "s/f"), f"{ar['tipo']}: {ar.get('justificacion', '')}".strip(), ar["origen_id"]))
    evol = ["| Fecha | Hito | ID |", "|---|---|---|"] + [f"| {f} | {h} | `{i}` |" for f, h, i in sorted(set(eventos))]

    # Jurisprudencia
    jur: dict[str, dict[str, Any]] = {}
    if _tabla_existe(cur, "jur_citas") and linajes:
        ph = ",".join("?" * len(linajes))
        for (jid,) in cur.execute(f"SELECT DISTINCT jur_id FROM jur_citas WHERE linaje_id IN ({ph})", tuple(linajes)).fetchall():
            for j in _rows(cur, "SELECT payload_json FROM jurisprudencia WHERE id = ?", (jid,)):
                jur[j["id"]] = j
    for mid in materias or []:
        for j in _rows(cur, "SELECT payload_json FROM jurisprudencia WHERE materias_json LIKE ?", (f'%"{mid}%',)):
            jur.setdefault(j["id"], j)
    jur_lines = []
    for j in sorted(jur.values(), key=lambda x: str(x.get("fecha_resolucion"))):
        ratio = j.get("ratio_decidendi_resumen") or j.get("ratio_decidendi") or ""
        jur_lines.append(
            f"- **{j.get('organo')} — Exp. {j.get('expediente')}** ({j.get('fecha_resolucion')}) · `{j['id']}` · "
            f"fuerza: {j.get('fuerza_vinculante') or ('precedente vinculante' if j.get('es_precedente_vinculante') else 's/d')}\n"
            f"  - Resumen (no es texto oficial): {ratio}"
        )

    # Antinomias
    ant_lines = []
    for ant in _rows(cur, "SELECT payload_json FROM antinomias"):
        if {ant.get("norma_a_id"), ant.get("norma_b_id")} & (objetivos | set(norma_ids)) or any(
            str(ant.get(k, "")).startswith(tuple(f"{n}/" for n in norma_ids)) for k in ("norma_a_id", "norma_b_id")
        ):
            ant_lines.append(f"- **{ant.get('titulo')}** · `{ant['id']}` · estado: {ant.get('estado')} · criterios: {', '.join(ant.get('criterios_aplicables', []))}")

    # Observaciones públicas sobre las dependencias
    obs_lines = []
    if _tabla_existe(cur, "observaciones"):
        ids = list(objetivos | linajes)
        ph = ",".join("?" * len(ids))
        for o in _rows(cur, f"SELECT payload_json FROM observaciones WHERE vigente = 1 AND (target_id IN ({ph}) OR linaje_id IN ({ph}))", tuple(ids) * 2):
            obs_lines.append(f"- [{o.get('tipo')}] {o.get('contenido_md', '').strip()[:400]} — *{o.get('autor')}*, {str(o.get('fecha'))[:10]} · `{o['target_id']}`")
    conn.close()

    return {
        "fecha_corte": fecha_corte,
        "articulos": [a["id"] for a in articulos],
        "normas": norma_ids,
        "jurisprudencia": list(jur),
        "secciones": {
            "marco-normativo": "\n".join(marco).strip() or "_Sin artículos vigentes seleccionados._",
            "evolucion": "\n".join(evol) if eventos else "_Sin hitos registrados en el grafo._",
            "jurisprudencia": "\n".join(jur_lines) or "_Sin jurisprudencia vinculada en el grafo._",
            "antinomias": "\n".join(ant_lines) or "_Sin antinomias registradas._",
            "observaciones": "\n".join(obs_lines) or "_Sin observaciones públicas. Las observaciones locales se consultan vía MCP._",
        },
    }


# --------------------------------------------------------------------------------------------------------------
# Writer con preservación
# --------------------------------------------------------------------------------------------------------------
def _split_frontmatter(raw: str) -> tuple[dict[str, Any], str]:
    if raw.startswith("---"):
        parts = raw.split("---", 2)
        if len(parts) >= 3:
            return yaml.safe_load(parts[1]) or {}, parts[2].lstrip("\n")
    return {}, raw


def componer_pagina(
    *,
    slug: str,
    titulo: str,
    secciones: dict[str, str],
    sintesis: dict[str, str] | None = None,
    meta_extra: dict[str, Any] | None = None,
    existente: str | None = None,
    revision_id: str | None = None,
    hashes_dependencias: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Devuelve {'contenido', 'conflictos', 'capturas_observaciones', 'dependencias'} sin escribir nada."""
    sintesis = sintesis or {}
    meta_prev, body_prev = _split_frontmatter(existente) if existente else ({}, "")
    previas = parsear_secciones(body_prev)
    nuevas: dict[str, tuple[str, str, str]] = {}  # sid -> (contenido, managed, origen)
    for sid in ORDEN_SECCIONES:
        if sid == "sintesis":
            nuevas[sid] = (sintesis.get("sintesis") or PLACEHOLDER_SINTESIS, "true", "llm")
        elif sid == "notas-libres":
            nuevas[sid] = ("", "false", "humano")
        elif sid == "observaciones":
            nuevas[sid] = (secciones.get(sid, ""), "render", "parser")
        else:
            nuevas[sid] = (secciones.get(sid, ""), "true", "parser")
    for extra, contenido in sintesis.items():  # secciones extra del agente (p. ej. "practica")
        if extra != "sintesis" and extra not in nuevas:
            nuevas[extra] = (contenido, "true", "llm")

    conflictos: list[dict[str, Any]] = []
    capturas: list[str] = []
    bloques: list[str] = []
    for sid, (contenido, managed, origen) in nuevas.items():
        prev = previas.get(sid)
        cuerpo = f"## {TITULOS.get(sid, sid.replace('-', ' ').capitalize())}\n\n{contenido.strip()}\n" if managed != "false" else ""
        if prev is not None:
            pa = prev["attrs"]
            editada = pa.get("managed") != "false" and pa.get("hash") and pa["hash"] != _hash(prev["body"])
            if pa.get("managed") == "false":
                bloques.append(_reconstruir(pa, prev["body"]))
                continue
            if editada and pa.get("managed") == "render":
                capturas.append(prev["body"])  # texto humano escrito dentro del render: se convierte en observación
            elif editada:
                conflictos.append({"seccion": sid, "actual": prev["body"], "propuesta": cuerpo})
                bloques.append(_reconstruir(pa, prev["body"]))
                continue
            if sid == "sintesis" and not sintesis.get("sintesis") and pa.get("origen") == "llm":
                bloques.append(_reconstruir(pa, prev["body"]))
                continue  # no se borra una síntesis existente si el agente no envió una nueva
        if managed == "false":
            cuerpo = f"## {TITULOS['notas-libres']}\n\n"
        bloques.append(render_seccion(sid, cuerpo, managed, origen))
    # Secciones previas desconocidas (p. ej. creadas por humanos con marcadores): se conservan
    for sid, prev in previas.items():
        if sid not in nuevas:
            bloques.append(_reconstruir(prev["attrs"], prev["body"]))

    # Texto libre fuera de marcadores (antes de la primera sección) se preserva
    preambulo = body_prev[: min((s["span"][0] for s in previas.values()), default=len(body_prev))].strip() if existente else f"# {titulo}"
    cuerpo_final = (preambulo + "\n\n" if preambulo else "") + "\n\n".join(bloques) + "\n"
    deps = extraer_dependencias(cuerpo_final)

    meta = dict(meta_prev)
    meta.update(
        {
            "entity_type": "wiki",
            "id": f"wiki/{slug}",
            "slug": slug,
            "titulo": meta_prev.get("titulo") or titulo,
            "estado": "publicada" if meta_prev.get("estado") in (None, "requiere_revision") else meta_prev["estado"],
            "nivel_confianza": "llm" if any(o == "llm" for _, _, o in nuevas.values()) else "parser",
            "generado_en": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "revision_id": revision_id,
        }
    )
    meta.update(meta_extra or {})
    meta["dependencias"] = deps
    hashes_dependencias = hashes_dependencias or {}
    meta["dependencias_hash"] = [{"target_id": d, "hash": hashes_dependencias[d]} for d in deps if d in hashes_dependencias]
    fm = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True).strip()
    return {
        "contenido": f"---\n{fm}\n---\n\n{cuerpo_final}",
        "conflictos": conflictos,
        "capturas_observaciones": capturas,
        "dependencias": deps,
    }


# --------------------------------------------------------------------------------------------------------------
# Vigencia: alertas `requiere_revision` (se calculan al compilar; no escriben en vault/)
# --------------------------------------------------------------------------------------------------------------
def calcular_alertas(
    wiki: dict[str, Any],
    articulos_por_id: dict[str, dict[str, Any]],
    articulos_por_linaje: dict[str, list[dict[str, Any]]],
    ids_existentes: set[str],
    jur_por_linaje: dict[str, list[dict[str, Any]]],
    antinomias: list[dict[str, Any]],
    observaciones_publicas: list[dict[str, Any]],
    hashes_registrados: dict[str, str] | None = None,
    hoy: str | None = None,
) -> list[dict[str, Any]]:
    hoy = hoy or date.today().isoformat()
    fecha_corte = str(wiki.get("fecha_corte") or str(wiki.get("generado_en", ""))[:10] or hoy)
    generado = str(wiki.get("generado_en") or fecha_corte)[:10]
    deps = list(wiki.get("dependencias") or [])
    hashes_registrados = hashes_registrados or {d.get("target_id"): d.get("hash") for d in wiki.get("dependencias_hash", []) if isinstance(d, dict)}
    alertas: list[dict[str, Any]] = []

    def add(target: str, motivo: str, detalle: str) -> None:
        alertas.append({"wiki_id": wiki["id"], "target_id": target, "motivo": motivo, "detalle": detalle})

    for dep in deps:
        if dep not in ids_existentes:
            add(dep, "target_inexistente", "El ID citado ya no existe en el grafo.")
            continue
        art = articulos_por_id.get(dep)
        if not art:
            continue
        linaje = art.get("linaje_id") or f"{art['norma_id']}/prov/{dep.split('/art/')[1].split('@')[0]}"
        posteriores = [
            v for v in articulos_por_linaje.get(linaje, [])
            if str(v.get("vigente_desde")) > str(art.get("vigente_desde"))
            and str(v.get("vigente_desde")) <= hoy
            and v["id"] != dep
        ]
        if posteriores:
            add(dep, "version_nueva", f"Existe una versión posterior del mismo linaje: {posteriores[-1]['id']}.")
        elif art.get("vigente_hasta") and str(art["vigente_hasta"]) <= hoy:
            add(dep, "derogado", f"La versión citada dejó de estar vigente el {art['vigente_hasta']} y no tiene sucesora.")
        registrado = hashes_registrados.get(dep)
        if registrado and registrado != hash_contenido(art.get("contenido_md") or ""):
            add(dep, "hash_distinto", "El texto del artículo cambió desde que se escribió la página (corrección o fe de erratas).")
        for j in jur_por_linaje.get(linaje, []):
            if str(j.get("fecha_resolucion") or "") > generado and j["id"] not in deps:
                add(dep, "nueva_jurisprudencia", f"{j['id']} ({j.get('fecha_resolucion')}) se vincula a este artículo.")
            if j.get("estado_doctrina") == "apartada" and j["id"] in deps:
                add(j["id"], "precedente_apartado", "El precedente citado fue apartado.")
    dep_set = set(deps)
    for ant in antinomias:
        if {ant.get("norma_a_id"), ant.get("norma_b_id")} & dep_set and ant["id"] not in dep_set:
            add(ant["id"], "nueva_antinomia", f"Antinomia no citada en la página: {ant.get('titulo')}.")
    for o in observaciones_publicas:
        if o.get("tipo") == "alerta_vigencia" and o.get("vigente", True) and (o.get("target_id") in dep_set or o.get("target_id") == wiki["id"]):
            add(o["target_id"], "observacion_alerta_vigencia", o.get("contenido_md", "")[:200])
    return alertas
