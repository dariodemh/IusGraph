"""Compila el vault Obsidian a tablas JSONL/Parquet (Hugging Face) y SQLite con FTS5.

v0.3: además de las entidades del vault, calcula tablas DERIVADAS (reproducibles desde el texto oficial y el vault):
- aristas intra-norma y referencias a artículos (parser determinista, `derivada=1`),
- definiciones y referencias no resueltas (vacíos),
- linaje y hash de cada versión de artículo,
- índice de citas jurisprudenciales (`jur_citas`) y continuidad interpretativa (`jur_continuidad`),
- alertas de vigencia de las páginas wiki (`wiki_alertas`) y estado de anclaje de observaciones públicas.

Las observaciones LOCALES nunca pasan por aquí (viven en `~/.iusgraph/iusgraph.local.db`).
"""

from __future__ import annotations

import difflib
import json
import sqlite3
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from . import jurisdicciones, proyecto
from .busqueda import epigrafe
from .intra import PARSER_VERSION, extraer_relaciones
from .models import (
    enlace_oficial,
    hash_contenido,
    infer_jurisdiccion,
    is_active_at_date,
    linaje_de,
    separar_notas_editoriales,
)
from .observaciones import calcular_estado_anclaje
from .parser import load_vault
from .traducciones import leer as leer_traducciones
from .wiki import MOTIVOS_SUGERENCIA, calcular_alertas, extraer_dependencias, extraer_enlaces_wiki, extraer_subcapitulos

try:
    import pyarrow as pa  # type: ignore
    import pyarrow.parquet as pq  # type: ignore
except ImportError:
    pa = None
    pq = None

TABLAS_DATASET = (
    "materias",
    "normas",
    "articulos",
    "aristas",
    "antinomias",
    "jurisprudencia",
    "proyectos_ley",
    "wiki",
    "observaciones",
    "definiciones",
    "referencias_no_resueltas",
    "jur_citas",
    "jur_continuidad",
    "wiki_alertas",
    "estructura",
)
# Conteos estables (contrato con el visor y los tests): entidades del vault.
TABLAS_CONTEO = ("materias", "normas", "articulos", "aristas", "antinomias", "jurisprudencia", "proyectos_ley")

SCHEMA = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE materias (id TEXT PRIMARY KEY, nombre TEXT, padre_id TEXT, spij_materia_ref TEXT, payload_json TEXT);
CREATE TABLE normas (
  id TEXT PRIMARY KEY, jurisdiccion TEXT, titulo TEXT, tipo_dispositivo TEXT, rango_jerarquico INTEGER,
  ambito_competencial TEXT, vigente_desde TEXT, vigente_hasta TEXT, estado TEXT, fecha_ultima_modificacion TEXT,
  ultima_norma_modificatoria_id TEXT, fecha_auditoria_fuente TEXT, materias_json TEXT, payload_json TEXT
);
CREATE TABLE articulos (
  id TEXT PRIMARY KEY, jurisdiccion TEXT, norma_id TEXT, numero_articulo TEXT, titulo_articulo TEXT,
  vigente_desde TEXT, vigente_hasta TEXT, estado TEXT, materias_json TEXT, contenido_md TEXT, payload_json TEXT,
  linaje_id TEXT, hash_contenido TEXT
);
CREATE TABLE aristas (
  id TEXT PRIMARY KEY, origen_id TEXT, destino_id TEXT, tipo TEXT, nivel_confianza TEXT, justificacion TEXT,
  payload_json TEXT, alcance TEXT, derivada INTEGER, estado TEXT, subtipo TEXT, ancla_en TEXT, ancla_texto TEXT,
  fuerza TEXT, destino_fragmento TEXT, regla_parser TEXT, parser_version TEXT, requiere_clasificacion INTEGER,
  vigencia_historica INTEGER
);
CREATE TABLE antinomias (
  id TEXT PRIMARY KEY, titulo TEXT, norma_a_id TEXT, norma_b_id TEXT, tipo_antinomia TEXT, prevalece_id TEXT,
  estado TEXT, criterios_json TEXT, materias_json TEXT, payload_json TEXT
);
CREATE TABLE jurisprudencia (
  id TEXT PRIMARY KEY, organo TEXT, expediente TEXT, fecha_resolucion TEXT, es_precedente_vinculante INTEGER,
  efecto TEXT, articulos_json TEXT, materias_json TEXT, ratio_decidendi TEXT, payload_json TEXT,
  organo_codigo TEXT, fuerza_vinculante TEXT, estado_doctrina TEXT
);
CREATE TABLE proyectos_ley (
  id TEXT PRIMARY KEY, numero_pl TEXT, titulo TEXT, rango_propuesto INTEGER, estado_tramite TEXT, materias_json TEXT,
  payload_json TEXT
);
CREATE TABLE wiki (
  id TEXT PRIMARY KEY, slug TEXT, titulo TEXT, estado TEXT, estado_calculado TEXT, fecha_corte TEXT, generado_en TEXT,
  nivel_confianza TEXT, jurisdicciones_json TEXT, materias_json TEXT, alias_json TEXT, contenido_md TEXT, payload_json TEXT
);
CREATE TABLE wiki_citas (wiki_id TEXT, target_id TEXT, linaje_id TEXT, hash_citado TEXT);
CREATE TABLE wiki_alertas (wiki_id TEXT, target_id TEXT, motivo TEXT, detalle TEXT, detectado_en TEXT);
CREATE TABLE wiki_enlaces (origen_wiki_id TEXT, destino_wiki_id TEXT, relacion TEXT, nota TEXT);
CREATE TABLE observaciones (
  id TEXT PRIMARY KEY, target_id TEXT, target_tipo TEXT, linaje_id TEXT, target_fragmento TEXT, target_hash TEXT,
  tipo TEXT, autor TEXT, fecha TEXT, vigente INTEGER, visibilidad TEXT, origen TEXT, proposal_id TEXT,
  sustituye_a TEXT, ambito_desde TEXT, ambito_hasta TEXT, proceso_id TEXT, estado_anclaje TEXT,
  contenido_md TEXT, payload_json TEXT
);
CREATE TABLE definiciones (
  id TEXT PRIMARY KEY, articulo_id TEXT, norma_id TEXT, linaje_id TEXT, termino TEXT, termino_normalizado TEXT,
  variantes_json TEXT, fragmento TEXT, ambito TEXT, es_alias_normativo INTEGER, alias_destino_id TEXT,
  nivel_confianza TEXT, regla_parser TEXT
);
CREATE TABLE referencias_no_resueltas (
  id TEXT PRIMARY KEY, origen_id TEXT, norma_destino_id TEXT, texto_referencia TEXT, motivo TEXT,
  candidatos_json TEXT, regla_parser TEXT, slug_buscado TEXT
);
CREATE TABLE jur_citas (
  jur_id TEXT, articulo_version_id TEXT, linaje_id TEXT, efecto TEXT, numeracion_citada TEXT, nivel_confianza TEXT
);
CREATE TABLE jur_continuidad (
  jur_id TEXT, linaje_id TEXT, version_interpretada_id TEXT, version_posterior_id TEXT, continuidad TEXT,
  similitud REAL, nivel_confianza TEXT
);
CREATE TABLE estructura (
  id TEXT PRIMARY KEY, norma_id TEXT, nivel TEXT, rotulo TEXT, padre_id TEXT, articulos_json TEXT
);

CREATE INDEX idx_materias_padre ON materias(padre_id);
CREATE INDEX idx_normas_jurisdiccion ON normas(jurisdiccion);
CREATE INDEX idx_normas_rango ON normas(rango_jerarquico);
CREATE INDEX idx_normas_vigencia ON normas(vigente_desde, vigente_hasta);
CREATE INDEX idx_articulos_jurisdiccion ON articulos(jurisdiccion);
CREATE INDEX idx_articulos_norma_num ON articulos(norma_id, numero_articulo);
CREATE INDEX idx_articulos_vigencia ON articulos(vigente_desde, vigente_hasta);
CREATE INDEX idx_articulos_linaje ON articulos(linaje_id);
CREATE INDEX idx_aristas_origen ON aristas(origen_id);
CREATE INDEX idx_aristas_destino ON aristas(destino_id);
CREATE INDEX idx_aristas_tipo ON aristas(tipo);
CREATE INDEX idx_aristas_alcance ON aristas(alcance, tipo);
CREATE INDEX idx_antinomias_a ON antinomias(norma_a_id);
CREATE INDEX idx_antinomias_b ON antinomias(norma_b_id);
CREATE INDEX idx_obs_target ON observaciones(target_id);
CREATE INDEX idx_obs_linaje ON observaciones(linaje_id);
CREATE INDEX idx_def_norma ON definiciones(norma_id, termino_normalizado);
CREATE INDEX idx_refnr_origen ON referencias_no_resueltas(origen_id);
CREATE INDEX idx_refnr_motivo ON referencias_no_resueltas(motivo);
CREATE INDEX idx_jurcitas_linaje ON jur_citas(linaje_id);
CREATE INDEX idx_jurcitas_version ON jur_citas(articulo_version_id);
CREATE INDEX idx_wikicitas_target ON wiki_citas(target_id);
CREATE INDEX idx_wikienlaces_origen ON wiki_enlaces(origen_wiki_id);
CREATE INDEX idx_wikienlaces_destino ON wiki_enlaces(destino_wiki_id);

CREATE VIRTUAL TABLE normas_fts USING fts5(id UNINDEXED, titulo, tipo_dispositivo, sector, contenido_md, tokenize = 'unicode61 remove_diacritics 2');
CREATE VIRTUAL TABLE articulos_fts USING fts5(id UNINDEXED, norma_id UNINDEXED, numero_articulo, titulo_articulo, contenido_md, rotulos, tokenize = 'unicode61 remove_diacritics 2');
CREATE VIRTUAL TABLE jurisprudencia_fts USING fts5(id UNINDEXED, organo, expediente, ratio_decidendi, contenido_md, tokenize = 'unicode61 remove_diacritics 2');
CREATE VIRTUAL TABLE wiki_fts USING fts5(id UNINDEXED, titulo, alias, contenido_md, tokenize = 'unicode61 remove_diacritics 2');
"""


# ----------------------------------------------------------------------------------------------------------------
# Parquet / JSONL
# ----------------------------------------------------------------------------------------------------------------
def _flatten_for_parquet(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Asegura tipos homogéneos por columna para serialización estable a Apache Parquet."""
    all_keys: list[str] = []
    seen: set[str] = set()
    for rec in records:
        for key in rec:
            if key not in seen:
                seen.add(key)
                all_keys.append(key)

    complex_cols: set[str] = set()
    mixed_cols: set[str] = set()
    for key in all_keys:
        types = {type(rec.get(key)) for rec in records if rec.get(key) is not None}
        if any(t in (list, dict) for t in types):
            complex_cols.add(key)
        elif len(types) > 1:
            mixed_cols.add(key)

    normalized: list[dict[str, Any]] = []
    for rec in records:
        row: dict[str, Any] = {}
        for key in all_keys:
            val = rec.get(key)
            if val is None:
                row[key] = None
            elif key in complex_cols:
                row[key] = json.dumps(val, ensure_ascii=False)
            elif key in mixed_cols:
                row[key] = str(val)
            else:
                row[key] = val
        normalized.append(row)
    return normalized


def _write_jsonl_and_parquet(records: list[dict[str, Any]], out_dir: Path, name: str) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    with (out_dir / f"{name}.jsonl").open("w", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
    parquet_path = out_dir / f"{name}.parquet"
    if pa is not None and pq is not None:
        if records:
            pq.write_table(pa.Table.from_pylist(_flatten_for_parquet(records)), parquet_path)
        elif parquet_path.exists():
            parquet_path.unlink()


# ----------------------------------------------------------------------------------------------------------------
# Derivación (todo determinista)
# ----------------------------------------------------------------------------------------------------------------
def _norma_de(node_id: str | None) -> str | None:
    if not isinstance(node_id, str):
        return None
    if "/art/" in node_id:
        return node_id.split("/art/", 1)[0]
    if "/estr/" in node_id:
        return node_id.split("/estr/", 1)[0]
    return node_id


def alcance_de_arista(origen: str | None, destino: str | None) -> str:
    if any(isinstance(x, str) and "/jur/" in x for x in (origen, destino)):
        return "jurisprudencial"
    if any(isinstance(x, str) and x.startswith("wiki/") for x in (origen, destino)):
        return "wiki"
    no, nd = _norma_de(origen), _norma_de(destino)
    return "intra_norma" if no and no == nd and (origen != no or destino != nd) else "inter_norma"


def _continuidad(interpretada: dict[str, Any], posterior: dict[str, Any]) -> tuple[str, float, str]:
    if hash_contenido(interpretada.get("contenido_md") or "") == hash_contenido(posterior.get("contenido_md") or ""):
        return "texto_identico", 1.0, "parser"
    a, _ = separar_notas_editoriales(interpretada.get("contenido_md") or "")
    b, _ = separar_notas_editoriales(posterior.get("contenido_md") or "")
    sim = difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()
    return ("cambio_menor" if sim >= 0.9 else "cambio_sustancial"), round(sim, 4), "llm" if sim >= 0.9 else "parser"


def _desde_que_se_resolvio(versiones: list[dict[str, Any]], hoy: dict[str, Any], fecha: str) -> tuple[str, float | None, str]:
    """Cuando no consta qué redacción interpretó el tribunal: si el artículo cambió desde el día en que resolvió."""
    entonces = next((v for v in versiones if fecha and is_active_at_date(v.get("vigente_desde"), v.get("vigente_hasta"), fecha)), None)
    if hoy.get("requiere_cotejo") or (entonces or {}).get("requiere_cotejo"):
        return "sin_comprobar", None, "parser"
    if entonces is None:
        return "version_interpretada_no_ingestada", None, "parser"
    return ("texto_identico", 1.0, "parser") if entonces is hoy else _continuidad(entonces, hoy)


def derivar_tablas(data: Any) -> dict[str, list[dict[str, Any]]]:
    hoy = date.today().isoformat()

    # Artículos: jurisdicción, linaje, hash
    for n in data.normas:
        n["jurisdiccion"] = n.get("jurisdiccion") or infer_jurisdiccion(n["id"])
    for a in data.articulos:
        a["jurisdiccion"] = a.get("jurisdiccion") or infer_jurisdiccion(a["id"])
        a["linaje_id"] = linaje_de(a)
        a["hash_contenido"] = hash_contenido(a.get("contenido_md") or "")
    art_por_id = {a["id"]: a for a in data.articulos}
    por_linaje: dict[str, list[dict[str, Any]]] = {}
    for a in data.articulos:
        por_linaje.setdefault(a["linaje_id"], []).append(a)
    for vs in por_linaje.values():
        vs.sort(key=lambda r: str(r.get("vigente_desde") or ""))

    # Aristas manuales (vault) + derivadas (parser)
    manuales = []
    for ar in data.aristas:
        ar = dict(ar)
        ar.setdefault("alcance", ar.get("alcance_declarado") or alcance_de_arista(ar.get("origen_id"), ar.get("destino_id")))
        ar.setdefault("derivada", False)
        ar.setdefault("estado", "activa")
        manuales.append(ar)
    intra = extraer_relaciones(data.articulos, [n["id"] for n in data.normas], manuales, data.supresiones, normas=data.normas)
    ids_manuales = {a["id"] for a in manuales}
    aristas = manuales + [a for a in intra["aristas"] if a["id"] not in ids_manuales]

    # Estructura (desde ruta_estructural cuando el parser/curador la declaró)
    from .intra.definiciones import normalizar_termino

    estructura: dict[str, dict[str, Any]] = {}
    for a in data.articulos:
        tramo: list[str] = []
        padre = None
        for nodo in a.get("ruta_estructural") or []:
            nivel_norm = normalizar_termino(str(nodo.get("nivel", "")))
            nid_norm = str(nodo.get("id", "")).lower()
            tramo.append(f"{nivel_norm}-{nid_norm}")
            eid = f"{a['norma_id']}/estr/{'/'.join(tramo)}"
            e = estructura.setdefault(eid, {"id": eid, "norma_id": a["norma_id"], "nivel": nivel_norm, "rotulo": nodo.get("rotulo"), "padre_id": padre, "articulos": []})
            if a["id"] not in e["articulos"]:
                e["articulos"].append(a["id"])
            padre = eid

    # Jurisprudencia: citas y continuidad (priorizar citas_articulos y evitar duplicar con articulos_vinculados)
    jur_citas: list[dict[str, Any]] = []
    for j in data.jurisprudencia:
        j.setdefault("ratio_decidendi_resumen", j.get("ratio_decidendi"))
        # La que leyó un programa o resumió un agente no se muestra como revisada por una persona
        quien = {"texto_oficial": "parser", "llm": "llm"}.get(str(j.get("ratio_nivel_confianza")), "verificado_humano")
        cubiertos: set[tuple[str | None, str | None]] = set()
        for c in j.get("citas_articulos", []) or []:
            vid = c.get("articulo_version_id")
            lin = c.get("linaje_id") or (art_por_id[vid]["linaje_id"] if vid in art_por_id else None)
            jur_citas.append({"jur_id": j["id"], "articulo_version_id": vid, "linaje_id": lin,
                              "efecto": c.get("efecto") or j.get("efecto"), "numeracion_citada": c.get("numeracion_citada"), "nivel_confianza": c.get("nivel_confianza", "parser")})
            if lin:
                cubiertos.add((lin, vid))
                cubiertos.add((lin, None))
        for ref in j.get("articulos_vinculados", []) or []:
            art = art_por_id.get(ref)
            vid = ref if art else None
            lin = art["linaje_id"] if art else None
            if lin and ((lin, vid) in cubiertos or (lin, None) in cubiertos):
                continue
            jur_citas.append({"jur_id": j["id"], "articulo_version_id": vid, "linaje_id": lin,
                              "efecto": j.get("efecto"), "numeracion_citada": None, "nivel_confianza": quien})
    # Lo que se dijo de un artículo de la ley alcanza al artículo del TUO que lo ordena, y sigue si ese TUO fue reemplazado
    herederos: dict[str, set[str]] = {}
    for a in aristas:
        o, d = art_por_id.get(a.get("origen_id")), art_por_id.get(a.get("destino_id"))
        if o and d and a.get("tipo") in ("SISTEMATIZA_TUO", "CONTINUA_EN"):
            de, a_ = (d, o) if a["tipo"] == "SISTEMATIZA_TUO" else (o, d)
            if de["linaje_id"] != a_["linaje_id"]:
                herederos.setdefault(de["linaje_id"], set()).add(a_["linaje_id"])
    for c in list(jur_citas):
        vistos_lin, cola = {c["linaje_id"]}, [c["linaje_id"]]
        while cola:
            for lin in sorted(herederos.get(cola.pop() or "", ())):
                if lin not in vistos_lin:
                    vistos_lin.add(lin)
                    cola.append(lin)
                    if not any(x["jur_id"] == c["jur_id"] and x["linaje_id"] == lin for x in jur_citas):
                        jur_citas.append({**c, "linaje_id": lin, "nivel_confianza": "parser"})
    jur_continuidad: list[dict[str, Any]] = []
    resuelta = {j["id"]: str(j.get("fecha_resolucion") or "") for j in data.jurisprudencia}
    for c in jur_citas:
        versiones = por_linaje.get(c["linaje_id"] or "", [])
        interpretada = art_por_id.get(c["articulo_version_id"] or "")
        for v in versiones:
            if interpretada is None:
                if is_active_at_date(v.get("vigente_desde"), v.get("vigente_hasta"), hoy):
                    cont, sim, conf = _desde_que_se_resolvio(versiones, v, resuelta.get(c["jur_id"], ""))
                    jur_continuidad.append({"jur_id": c["jur_id"], "linaje_id": c["linaje_id"], "version_interpretada_id": None, "version_posterior_id": v["id"],
                                            "continuidad": cont, "similitud": sim, "nivel_confianza": conf})
                continue
            if v["id"] == interpretada["id"] or str(v.get("vigente_desde")) <= str(interpretada.get("vigente_desde")):
                continue
            cont, sim, conf = _continuidad(interpretada, v)
            jur_continuidad.append({"jur_id": c["jur_id"], "linaje_id": c["linaje_id"], "version_interpretada_id": interpretada["id"],
                                    "version_posterior_id": v["id"], "continuidad": cont, "similitud": sim, "nivel_confianza": conf})
        if interpretada is not None and versiones and not any(is_active_at_date(v.get("vigente_desde"), v.get("vigente_hasta"), hoy) for v in versiones):
            jur_continuidad.append({"jur_id": c["jur_id"], "linaje_id": c["linaje_id"], "version_interpretada_id": interpretada["id"],
                                    "version_posterior_id": None, "continuidad": "derogado", "similitud": None, "nivel_confianza": "parser"})
    aparta = {a["destino_id"] for a in aristas if a.get("tipo") == "APARTA_PRECEDENTE"}
    for j in data.jurisprudencia:
        j["estado_doctrina"] = j.get("estado_doctrina") or ("apartada" if j["id"] in aparta else "vigente")
    jur_por_linaje: dict[str, list[dict[str, Any]]] = {}
    jur_por_id = {j["id"]: j for j in data.jurisprudencia}
    for c in jur_citas:
        if c["linaje_id"] and c["jur_id"] in jur_por_id:
            jur_por_linaje.setdefault(c["linaje_id"], []).append(jur_por_id[c["jur_id"]])

    # Observaciones públicas: estado de anclaje
    ids_existentes = (
        {n["id"] for n in data.normas} | set(art_por_id) | {j["id"] for j in data.jurisprudencia}
        | {a["id"] for a in aristas} | {x["id"] for x in data.antinomias} | {w.get("id") for w in data.wiki}
        | set(por_linaje) | set(estructura) | {m["id"] for m in data.materias}
    )

    def info_target(tid: str) -> dict[str, Any] | None:
        if tid not in ids_existentes:
            return None
        art = art_por_id.get(tid)
        versiones = por_linaje.get(tid) or (por_linaje.get(art["linaje_id"]) if art else None) or []
        vigente = next((v["id"] for v in reversed(versiones) if is_active_at_date(v.get("vigente_desde"), v.get("vigente_hasta"), hoy)), None)
        return {"existe": True, "hash": art["hash_contenido"] if art else None, "version_vigente_id": vigente}

    for o in data.observaciones:
        o.setdefault("visibilidad", "publica")
        o["estado_anclaje"] = calcular_estado_anclaje(o, info_target(o.get("target_id", "")))

    # Wiki: dependencias, enlaces cruzados, subcapítulos y alertas
    wiki_citas: list[dict[str, Any]] = []
    wiki_alertas: list[dict[str, Any]] = []
    for w in data.wiki:
        cuerpo = w.get("contenido_md") or ""
        deps = extraer_dependencias(cuerpo) or list(w.get("dependencias") or [])
        w["dependencias"] = deps
        w["wikis_relacionadas"] = extraer_enlaces_wiki(cuerpo, w.get("wikis_relacionadas"), propia_id=w["id"])
        w["subcapitulos"] = extraer_subcapitulos(cuerpo)
        hashes = {d.get("target_id"): d.get("hash") for d in w.get("dependencias_hash", []) or [] if isinstance(d, dict)}
        for d in deps:
            art = art_por_id.get(d)
            wiki_citas.append({"wiki_id": w["id"], "target_id": d, "linaje_id": art["linaje_id"] if art else None, "hash_citado": hashes.get(d)})
        alertas = calcular_alertas(w, art_por_id, por_linaje, ids_existentes, jur_por_linaje, data.antinomias, data.observaciones, hashes, hoy, normas=data.normas)
        for al in alertas:
            al["detectado_en"] = hoy
        wiki_alertas.extend(alertas)
        w["estado_calculado"] = "requiere_revision" if any(a["motivo"] not in MOTIVOS_SUGERENCIA for a in alertas) else (w.get("estado") or "publicada")

    return {
        "materias": data.materias,
        "normas": data.normas,
        "articulos": data.articulos,
        "aristas": aristas,
        "antinomias": data.antinomias,
        "jurisprudencia": data.jurisprudencia,
        "proyectos_ley": data.proyectos_ley,
        "wiki": data.wiki,
        "observaciones": [o for o in data.observaciones if o.get("visibilidad") == "publica"],
        "definiciones": intra["definiciones"],
        "referencias_no_resueltas": intra["no_resueltas"],
        "jur_citas": jur_citas,
        "jur_continuidad": jur_continuidad,
        "wiki_alertas": wiki_alertas,
        "estructura": list(estructura.values()),
    }


# ----------------------------------------------------------------------------------------------------------------
# SQLite
# ----------------------------------------------------------------------------------------------------------------
def _j(v: Any) -> str:
    return json.dumps(v if v is not None else [], ensure_ascii=False, default=str)


def _payload(rec: dict[str, Any]) -> str:
    return json.dumps(rec, ensure_ascii=False, default=str)


def _as_list(v: Any) -> Any:
    if isinstance(v, str) and v[:1] in "[{":
        try:
            return json.loads(v)
        except json.JSONDecodeError:
            return v
    return v


def poblar_db(db_path: Path, tablas: dict[str, list[dict[str, Any]]], temas: list[dict[str, Any]] | None = None,
              traducciones: dict[str, Any] | None = None) -> dict[str, int]:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        db_path.unlink()
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    cur.execute("PRAGMA synchronous = OFF")
    cur.execute("PRAGMA temp_store = MEMORY")
    cur.executescript(SCHEMA)
    T = {k: tablas.get(k, []) for k in TABLAS_DATASET}

    for m in T["materias"]:
        cur.execute("INSERT INTO materias VALUES (?,?,?,?,?)", (m["id"], m.get("nombre"), m.get("padre_id"), m.get("spij_materia_ref"), _payload(m)))
    for n in T["normas"]:
        if enlace := enlace_oficial(n):
            n = {**n, "url_oficial": enlace}
        cur.execute("INSERT INTO normas VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
            n["id"], n.get("jurisdiccion") or infer_jurisdiccion(n["id"]), n.get("titulo"), n.get("tipo_dispositivo"), n.get("rango_jerarquico"),
            n.get("ambito_competencial"), n.get("vigente_desde"), n.get("vigente_hasta"), n.get("estado"), n.get("fecha_ultima_modificacion"),
            n.get("ultima_norma_modificatoria_id"), n.get("fecha_auditoria_fuente"), _j(_as_list(n.get("materias"))), _payload(n)))
        cur.execute("INSERT INTO normas_fts VALUES (?,?,?,?,?)", (n["id"], n.get("titulo") or "", n.get("tipo_dispositivo") or "", n.get("sector") or "", n.get("contenido_md") or ""))
    for a in T["articulos"]:
        cur.execute("INSERT INTO articulos VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", (
            a["id"], a.get("jurisdiccion") or infer_jurisdiccion(a["id"]), a.get("norma_id"), str(a.get("numero_articulo", "")), a.get("titulo_articulo"),
            a.get("vigente_desde"), a.get("vigente_hasta"), a.get("estado"), _j(_as_list(a.get("materias"))), a.get("contenido_md", ""), _payload(a),
            a.get("linaje_id") or linaje_de(a), a.get("hash_contenido") or hash_contenido(a.get("contenido_md") or "")))
        cur.execute("INSERT INTO articulos_fts VALUES (?,?,?,?,?,?)", (a["id"], a.get("norma_id") or "", str(a.get("numero_articulo", "")), epigrafe(a.get("titulo_articulo"), a.get("contenido_md")), a.get("contenido_md") or "",
                                                                         " . ".join(str(n.get("rotulo") or "") for n in a.get("ruta_estructural") or [])))
    for ar in T["aristas"]:
        cur.execute("INSERT OR REPLACE INTO aristas VALUES (" + ",".join("?" * 19) + ")", (
            ar["id"], ar.get("origen_id"), ar.get("destino_id"), ar.get("tipo"), ar.get("nivel_confianza"), ar.get("justificacion"), _payload(ar),
            ar.get("alcance") or alcance_de_arista(ar.get("origen_id"), ar.get("destino_id")), 1 if ar.get("derivada") else 0, ar.get("estado") or "activa",
            ar.get("subtipo"), ar.get("ancla_en"), ar.get("ancla_texto"), ar.get("fuerza"), ar.get("destino_fragmento"), ar.get("regla_parser"),
            ar.get("parser_version"), 1 if ar.get("requiere_clasificacion") else 0, 1 if ar.get("vigencia_historica") else 0))
    for x in T["antinomias"]:
        cur.execute("INSERT INTO antinomias VALUES (?,?,?,?,?,?,?,?,?,?)", (
            x["id"], x.get("titulo"), x.get("norma_a_id"), x.get("norma_b_id"), x.get("tipo_antinomia"), x.get("prevalece_id"), x.get("estado"),
            _j(_as_list(x.get("criterios_aplicables"))), _j(_as_list(x.get("materias"))), _payload(x)))
    for j in T["jurisprudencia"]:
        ratio = j.get("ratio_decidendi_resumen") or j.get("ratio_decidendi")
        cur.execute("INSERT INTO jurisprudencia VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", (
            j["id"], j.get("organo"), j.get("expediente"), j.get("fecha_resolucion"), 1 if j.get("es_precedente_vinculante") in (True, 1, "True", "true") else 0,
            j.get("efecto"), _j(_as_list(j.get("articulos_vinculados"))), _j(_as_list(j.get("materias"))), ratio, _payload(j),
            j.get("organo_codigo"), j.get("fuerza_vinculante"), j.get("estado_doctrina")))
        cur.execute("INSERT INTO jurisprudencia_fts VALUES (?,?,?,?,?)", (j["id"], j.get("organo") or "", j.get("expediente") or "", ratio or "", j.get("contenido_md") or ""))
    for pl in T["proyectos_ley"]:
        cur.execute("INSERT INTO proyectos_ley VALUES (?,?,?,?,?,?,?)", (
            pl["id"], pl.get("numero_pl"), pl.get("titulo"), pl.get("rango_propuesto"), pl.get("estado_tramite"), _j(_as_list(pl.get("materias"))), _payload(pl)))
    for w in T["wiki"]:
        cur.execute("INSERT INTO wiki VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", (
            w["id"], w.get("slug"), w.get("titulo"), w.get("estado"), w.get("estado_calculado"), w.get("fecha_corte"), str(w.get("generado_en") or ""),
            w.get("nivel_confianza"), _j(_as_list(w.get("jurisdicciones"))), _j(_as_list(w.get("materias"))), _j(_as_list(w.get("alias_consulta"))),
            w.get("contenido_md"), _payload(w)))
        cur.execute("INSERT INTO wiki_fts VALUES (?,?,?,?)", (w["id"], w.get("titulo") or "", " ".join([*(_as_list(w.get("alias_consulta")) or []), str(w.get("pregunta") or "")]).strip(), w.get("contenido_md") or ""))
    from .observaciones import INSERT_OBS, fila_observacion

    for o in T["observaciones"]:
        o = {k: _as_list(v) for k, v in o.items()}
        cur.execute(INSERT_OBS, fila_observacion(o, o.get("estado_anclaje")))
    for d in T["definiciones"]:
        cur.execute("INSERT OR REPLACE INTO definiciones VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", (
            d["id"], d.get("articulo_id"), d.get("norma_id"), d.get("linaje_id"), d.get("termino"), d.get("termino_normalizado"),
            _j(_as_list(d.get("variantes"))), d.get("fragmento"), d.get("ambito"), 1 if d.get("es_alias_normativo") else 0, d.get("alias_destino_id"),
            d.get("nivel_confianza"), d.get("regla_parser")))
    for r in T["referencias_no_resueltas"]:
        cur.execute("INSERT OR REPLACE INTO referencias_no_resueltas VALUES (?,?,?,?,?,?,?,?)", (
            r["id"], r.get("origen_id"), r.get("norma_destino_id"), r.get("texto_referencia"), r.get("motivo"), _j(_as_list(r.get("candidatos"))),
            r.get("regla_parser"), r.get("slug_buscado")))
    cur.executemany("INSERT INTO jur_citas VALUES (?,?,?,?,?,?)", [
        (c["jur_id"], c.get("articulo_version_id"), c.get("linaje_id"), c.get("efecto"), c.get("numeracion_citada"), c.get("nivel_confianza")) for c in T["jur_citas"]])
    cur.executemany("INSERT INTO jur_continuidad VALUES (?,?,?,?,?,?,?)", [
        (c["jur_id"], c.get("linaje_id"), c.get("version_interpretada_id"), c.get("version_posterior_id"), c.get("continuidad"), c.get("similitud"), c.get("nivel_confianza"))
        for c in T["jur_continuidad"]])
    cur.executemany("INSERT INTO wiki_alertas VALUES (?,?,?,?,?)", [
        (a["wiki_id"], a.get("target_id"), a.get("motivo"), a.get("detalle"), a.get("detectado_en")) for a in T["wiki_alertas"]])
    lin = {a["id"]: a.get("linaje_id") for a in T["articulos"]}
    for w in T["wiki"]:
        hashes = {d.get("target_id"): d.get("hash") for d in _as_list(w.get("dependencias_hash")) or [] if isinstance(d, dict)}
        cur.executemany("INSERT INTO wiki_citas VALUES (?,?,?,?)", [(w["id"], d, lin.get(d), hashes.get(d)) for d in _as_list(w.get("dependencias")) or []])
        enlaces = extraer_enlaces_wiki(w.get("contenido_md") or "", _as_list(w.get("wikis_relacionadas")), propia_id=w["id"])
        cur.executemany(
            "INSERT INTO wiki_enlaces VALUES (?,?,?,?)",
            [(w["id"], e["id"], e.get("relacion", "relacionada"), e.get("nota", "")) for e in enlaces],
        )
    for e in T["estructura"]:
        cur.execute("INSERT OR REPLACE INTO estructura VALUES (?,?,?,?,?,?)", (
            e["id"], e.get("norma_id"), e.get("nivel"), e.get("rotulo"), e.get("padre_id"), _j(_as_list(e.get("articulos")))))

    counts = {name: len(T[name]) for name in TABLAS_CONTEO}
    derivados = {
        "aristas_derivadas": sum(1 for a in T["aristas"] if a.get("derivada") in (True, 1, "True", "true")),
        "definiciones": len(T["definiciones"]),
        "referencias_no_resueltas": len(T["referencias_no_resueltas"]),
        "wiki": len(T["wiki"]),
        "observaciones_publicas": len(T["observaciones"]),
        "wiki_alertas": len(T["wiki_alertas"]),
    }
    cur.execute("INSERT INTO meta VALUES (?, ?)", ("compiled_at_utc", datetime.now(timezone.utc).isoformat()))
    cur.execute("INSERT INTO meta VALUES (?, ?)", ("counts_json", json.dumps(counts, ensure_ascii=False)))
    cur.execute("INSERT INTO meta VALUES (?, ?)", ("derivados_json", json.dumps(derivados, ensure_ascii=False)))
    cur.execute("INSERT INTO meta VALUES (?, ?)", ("parser_version", PARSER_VERSION))
    # Las fichas de los países que aparecen en la base viajan con ella: el visor y el MCP no necesitan nada más.
    usados = {str(n["id"]).split("/", 1)[0] for n in T["normas"]} | {str(j["id"]).split("/", 1)[0] for j in T["jurisprudencia"]}
    fichas = [j.ficha for j in jurisdicciones.todas() if j.codigo in usados]
    cur.execute("INSERT INTO meta VALUES (?, ?)", ("jurisdicciones_json", json.dumps(fichas, ensure_ascii=False)))
    cur.execute("INSERT INTO meta VALUES (?, ?)", ("proyecto_json", json.dumps(proyecto.actual().publico(), ensure_ascii=False)))
    cur.execute("INSERT INTO meta VALUES (?, ?)", ("temas_json", json.dumps(temas or [], ensure_ascii=False)))
    cur.execute("INSERT INTO meta VALUES (?, ?)", ("traducciones_json", json.dumps(traducciones or {}, ensure_ascii=False)))
    conn.commit()
    conn.close()
    return counts


def compile_vault(vault_dir: Path, dist_dir: Path) -> dict[str, int]:
    proyecto.cargar(vault_dir)
    tablas = derivar_tablas(load_vault(vault_dir))
    dataset_dir = dist_dir / "dataset"
    for name in TABLAS_DATASET:
        _write_jsonl_and_parquet(tablas[name], dataset_dir, name)
    # Las fichas de país también van con el dataset, para poder reconstruir la base desde los Parquet.
    (dataset_dir / "paises.json").write_text(
        json.dumps([j.ficha for j in jurisdicciones.todas()], ensure_ascii=False, indent=1), encoding="utf-8")
    return poblar_db(dist_dir / "iusgraph.db", tablas, proyecto.temas(vault_dir), leer_traducciones(vault_dir))


def compile_parquet_to_sqlite(parquet_dir: Path, db_path: Path) -> dict[str, int]:
    """Reconstruye `iusgraph.db` (SQLite + FTS5) directamente desde tablas Parquet (ej. descargadas de Hugging Face)."""
    if pq is None:
        raise RuntimeError("Se requiere 'pyarrow' para reconstruir SQLite desde Parquet.")
    fichas = parquet_dir / "paises.json"
    if fichas.exists():
        for ficha in json.loads(fichas.read_text(encoding="utf-8")):
            jurisdicciones.registrar(jurisdicciones.desde_ficha(ficha, "paises.json"))

    def _load_table(name: str) -> list[dict[str, Any]]:
        p = parquet_dir / f"{name}.parquet"
        if not p.exists():
            return []
        return [{k: _as_list(v) for k, v in row.items()} for row in pq.read_table(p).to_pylist()]

    return poblar_db(db_path, {name: _load_table(name) for name in TABLAS_DATASET})
