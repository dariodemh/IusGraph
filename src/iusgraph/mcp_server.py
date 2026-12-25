"""Servidor MCP y capa de consultas (FTS5 + bitemporalidad + jerarquía) para IusGraph."""

from __future__ import annotations

import contextlib
import json
import os
import re
import sqlite3
from collections import deque
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any

try:  # el tipo de Context debe ser global del módulo: el SDK lo detecta por la anotación (get_type_hints)
    from mcp.server.mcpserver import Context as _Ctx
except ImportError:  # pragma: no cover - mcp 1.x o sin la dependencia opcional
    try:
        from mcp.server.fastmcp import Context as _Ctx  # type: ignore
    except ImportError:
        _Ctx = Any  # type: ignore

try:
    from mcp.types import ToolAnnotations as _ToolAnnotations
except ImportError:  # pragma: no cover
    _ToolAnnotations = None  # type: ignore

from . import jurisdicciones, proyecto
from .bill_evaluator import evaluate_bill
from .compatibilidad import Lista, Texto, simplificar_herramientas
from .fundamentos import cadena_de_fundamento
from .models import infer_jurisdiccion, is_active_at_date, nivel_normativo, resolver_antinomia_heuristica, separar_notas_editoriales
from .proposals import listar_propuestas as _listar_propuestas


def _expand_materia_ids(cur: sqlite3.Cursor, materia_id: str, incluir_submaterias: bool = True) -> set[str]:
    target_ids = {materia_id}
    if not incluir_submaterias:
        return target_ids
    rows = cur.execute("SELECT id, padre_id FROM materias").fetchall()
    children: dict[str, list[str]] = {}
    for mid, pid in rows:
        if pid:
            children.setdefault(pid, []).append(mid)
    queue = deque([materia_id])
    while queue:
        curr = queue.popleft()
        for child in children.get(curr, []):
            if child not in target_ids:
                target_ids.add(child)
                queue.append(child)
    return target_ids


def _resolve_entity_for_antinomy(cur: sqlite3.Cursor, node_id: str) -> dict[str, Any] | None:
    """Resuelve una norma o artículo (heredando rango/ámbito de su norma padre) para heurística."""
    row = cur.execute("SELECT payload_json FROM normas WHERE id = ?", (node_id,)).fetchone()
    if row:
        return json.loads(row[0])
    art_row = cur.execute("SELECT payload_json FROM articulos WHERE id = ?", (node_id,)).fetchone()
    if not art_row:
        return None
    art = json.loads(art_row[0])
    parent_row = cur.execute("SELECT payload_json FROM normas WHERE id = ?", (art["norma_id"],)).fetchone()
    parent = json.loads(parent_row[0]) if parent_row else {}
    return {
        "id": art["id"],
        "jurisdiccion": art.get("jurisdiccion") or parent.get("jurisdiccion") or infer_jurisdiccion(art["id"]),
        "norma_id": art.get("norma_id"),
        "rango_jerarquico": parent.get("rango_jerarquico", 99),
        "ambito_competencial": parent.get("ambito_competencial", "NACIONAL"),
        "vigente_desde": art.get("vigente_desde") or parent.get("vigente_desde"),
        "fecha_publicacion": parent.get("fecha_publicacion"),
    }


def _articulos_de_materias(cur: sqlite3.Cursor, materias: set[str]) -> list[dict[str, Any]]:
    """Metadatos (sin texto) de los artículos clasificados en alguna de `materias`."""
    if not materias:
        return []
    cond = " OR ".join(["instr(materias_json, ?) > 0"] * len(materias))
    cols = ("id", "jurisdiccion", "norma_id", "numero_articulo", "titulo_articulo", "vigente_desde", "vigente_hasta", "estado")
    return [
        dict(zip(cols, r))
        for r in cur.execute(f"SELECT {', '.join(cols)} FROM articulos WHERE {cond}", [f'"{m}"' for m in sorted(materias)]).fetchall()
    ]


def query_buscar_por_materia(
    db_path: Path,
    materia_id: str,
    incluir_submaterias: bool = True,
    fecha: str | None = None,
    jurisdiccion: str | None = None,
) -> dict[str, Any]:
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    target_materias = _expand_materia_ids(cur, materia_id, incluir_submaterias=incluir_submaterias)

    def _matches_jur(rec: dict[str, Any]) -> bool:
        if not jurisdiccion:
            return True
        rec_jur = rec.get("jurisdiccion") or infer_jurisdiccion(rec.get("id"))
        return rec_jur == jurisdiccion

    normas = [
        n
        for (raw,) in cur.execute("SELECT payload_json FROM normas").fetchall()
        for n in [json.loads(raw)]
        if (set((n.get("materias") or [])) & target_materias)
        and _matches_jur(n)
        and is_active_at_date(n.get("vigente_desde"), n.get("vigente_hasta"), fecha)
    ]
    articulos = [
        a
        for a in _articulos_de_materias(cur, target_materias)
        if _matches_jur(a)
        and is_active_at_date(a.get("vigente_desde"), a.get("vigente_hasta"), fecha)
    ]
    jur = [
        j
        for (raw,) in cur.execute("SELECT payload_json FROM jurisprudencia").fetchall()
        for j in [json.loads(raw)]
        if (set(j.get("materias", [])) & target_materias) and _matches_jur(j)
    ]
    conn.close()
    return {
        "materia_id": materia_id,
        "materias_incluidas": sorted(target_materias),
        "fecha": fecha,
        "jurisdiccion": jurisdiccion,
        "normas": [
            {
                "id": n["id"],
                "jurisdiccion": n.get("jurisdiccion") or infer_jurisdiccion(n["id"]),
                "titulo": n.get("titulo"),
                "rango": n.get("rango_jerarquico"),
                "estado": n.get("estado"),
            }
            for n in normas
        ],
        "articulos": [
            {
                "id": a["id"],
                "jurisdiccion": a.get("jurisdiccion") or infer_jurisdiccion(a["id"]),
                "norma_id": a.get("norma_id"),
                "numero_articulo": a.get("numero_articulo"),
                "titulo": a.get("titulo_articulo"),
                "vigente_desde": a.get("vigente_desde"),
                "vigente_hasta": a.get("vigente_hasta"),
            }
            for a in articulos
        ],
        "jurisprudencia": [
            {
                "id": j["id"],
                "jurisdiccion": j.get("jurisdiccion") or infer_jurisdiccion(j["id"]),
                "organo": j.get("organo"),
                "expediente": j.get("expediente"),
                "ratio_decidendi": j.get("ratio_decidendi"),
            }
            for j in jur
        ],
    }


def query_buscar_texto(
    db_path: Path,
    consulta: str,
    tipo: str = "todos",
    fecha: str | None = None,
    limite: int = 10,
    jurisdiccion: str | None = None,
) -> dict[str, Any]:
    """Búsqueda full-text sobre SQLite FTS5 con filtros bitemporal y de jurisdicción opcionales."""
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    resultados: dict[str, list[dict[str, Any]]] = {"articulos": [], "normas": [], "jurisprudencia": []}

    _STOPWORDS_FTS = {
        "a", "al", "con", "de", "del", "el", "en", "es", "la", "las", "lo", "los",
        "o", "para", "por", "que", "se", "su", "sus", "un", "una", "unas", "unos", "y",
    }

    def _fts_tokens(raw: str) -> list[str]:
        return [t for t in re.findall(r"[\wáéíóúñü]+", raw.strip().lower()) if t]

    def _safe_fts_query(raw: str) -> str:
        tokens = _fts_tokens(raw)
        if not tokens:
            return '""'
        return " ".join(f'"{t}"' for t in tokens)

    def _relaxed_fts_query(raw: str) -> str | None:
        tokens = [t for t in _fts_tokens(raw) if len(t) >= 3 and t not in _STOPWORDS_FTS]
        if len(tokens) < 2:
            return None
        return " OR ".join(f'"{t}"*' for t in tokens[:12])

    def _matches_jur(rec: dict[str, Any]) -> bool:
        if not jurisdiccion:
            return True
        rec_jur = rec.get("jurisdiccion") or infer_jurisdiccion(rec.get("id"))
        return rec_jur == jurisdiccion

    fts_q = _safe_fts_query(consulta)
    fts_or = _relaxed_fts_query(consulta)
    modo_coincidencia = "exacta_and"

    if tipo in ("todos", "articulos"):
        def _query_arts(q_str: str) -> list[tuple[Any, ...]]:
            return cur.execute(
                """
                SELECT a.payload_json, snippet(articulos_fts, 4, '[', ']', '...', 18), bm25(articulos_fts)
                FROM articulos_fts
                JOIN articulos a ON a.id = articulos_fts.id
                WHERE articulos_fts MATCH ?
                ORDER BY bm25(articulos_fts)
                LIMIT ?
                """,
                (q_str, limite * 5),
            ).fetchall()

        rows = _query_arts(fts_q)
        if not rows and fts_or:
            rows = _query_arts(fts_or)
            if rows:
                modo_coincidencia = "amplia_or"
        for payload_str, snip, score in rows:
            art = json.loads(payload_str)
            if not _matches_jur(art) or not is_active_at_date(art.get("vigente_desde"), art.get("vigente_hasta"), fecha):
                continue
            resultados["articulos"].append(
                {
                    "id": art["id"],
                    "jurisdiccion": art.get("jurisdiccion") or infer_jurisdiccion(art["id"]),
                    "norma_id": art.get("norma_id"),
                    "numero_articulo": art.get("numero_articulo"),
                    "titulo_articulo": art.get("titulo_articulo"),
                    "vigente_desde": art.get("vigente_desde"),
                    "vigente_hasta": art.get("vigente_hasta"),
                    "extracto": snip,
                    "score_bm25": round(float(score), 4),
                }
            )
            if len(resultados["articulos"]) >= limite:
                break

    if tipo in ("todos", "normas"):
        def _query_normas(q_str: str) -> list[tuple[Any, ...]]:
            return cur.execute(
                """
                SELECT n.payload_json, snippet(normas_fts, 4, '[', ']', '...', 18), bm25(normas_fts)
                FROM normas_fts
                JOIN normas n ON n.id = normas_fts.id
                WHERE normas_fts MATCH ?
                ORDER BY bm25(normas_fts)
                LIMIT ?
                """,
                (q_str, limite * 5),
            ).fetchall()

        rows = _query_normas(fts_q)
        if not rows and fts_or:
            rows = _query_normas(fts_or)
            if rows:
                modo_coincidencia = "amplia_or"
        for payload_str, snip, score in rows:
            norma = json.loads(payload_str)
            if not _matches_jur(norma) or not is_active_at_date(norma.get("vigente_desde"), norma.get("vigente_hasta"), fecha):
                continue
            resultados["normas"].append(
                {
                    "id": norma["id"],
                    "jurisdiccion": norma.get("jurisdiccion") or infer_jurisdiccion(norma["id"]),
                    "titulo": norma.get("titulo"),
                    "tipo_dispositivo": norma.get("tipo_dispositivo"),
                    "rango_jerarquico": norma.get("rango_jerarquico"),
                    "extracto": snip,
                    "score_bm25": round(float(score), 4),
                }
            )
            if len(resultados["normas"]) >= limite:
                break

    if tipo in ("todos", "jurisprudencia"):
        def _query_jur(q_str: str) -> list[tuple[Any, ...]]:
            return cur.execute(
                """
                SELECT j.payload_json, snippet(jurisprudencia_fts, 3, '[', ']', '...', 18), bm25(jurisprudencia_fts)
                FROM jurisprudencia_fts
                JOIN jurisprudencia j ON j.id = jurisprudencia_fts.id
                WHERE jurisprudencia_fts MATCH ?
                ORDER BY bm25(jurisprudencia_fts)
                LIMIT ?
                """,
                (q_str, limite * 3),
            ).fetchall()

        rows = _query_jur(fts_q)
        if not rows and fts_or:
            rows = _query_jur(fts_or)
            if rows:
                modo_coincidencia = "amplia_or"
        for payload_str, snip, score in rows:
            j = json.loads(payload_str)
            if not _matches_jur(j):
                continue
            resultados["jurisprudencia"].append(
                {
                    "id": j["id"],
                    "jurisdiccion": j.get("jurisdiccion") or infer_jurisdiccion(j["id"]),
                    "organo": j.get("organo"),
                    "expediente": j.get("expediente"),
                    "fecha_resolucion": j.get("fecha_resolucion"),
                    "extracto": snip,
                    "score_bm25": round(float(score), 4),
                }
            )
            if len(resultados["jurisprudencia"]) >= limite:
                break

    conn.close()
    return {
        "consulta": consulta,
        "tipo": tipo,
        "fecha": fecha,
        "jurisdiccion": jurisdiccion,
        "modo_coincidencia": modo_coincidencia,
        "resultados": resultados,
    }


def _sucesora_por_reemplazo(conn: sqlite3.Connection, versiones: list[dict[str, Any]], fecha: str) -> dict[str, Any] | None:
    """Si ninguna versión rige en `fecha` porque la norma fue reemplazada íntegramente (p. ej. TUO derogado),
    devuelve la disposición que rige en su lugar (CONTINUA_EN / RENUMERADO_COMO), anotando de dónde viene."""
    from .linajes import version_que_rige

    for v in reversed(versiones):
        suc = version_que_rige(conn, v["id"], fecha)
        if suc and suc["id"] != v["id"]:
            suc = dict(suc)
            suc["llega_por_sucesion"] = {
                "consultado": v["id"],
                "nota": f"La disposición consultada no rige en {fecha}: su norma fue reemplazada íntegramente; "
                        f"rige en su lugar {suc['id']}.",
            }
            return suc
    return None


def _resolver_norma_id(cur: sqlite3.Cursor, norma_ref: str) -> tuple[str | None, list[str]]:
    """Resuelve un `norma_id` canónico o una referencia flexible ('29733', 'Ley 29733', '789-2018', 'pe-ley-29733')."""
    ref = (norma_ref or "").strip()
    if not ref:
        return None, []
    if cur.execute("SELECT 1 FROM normas WHERE id = ?", (ref,)).fetchone():
        return ref, []
    ref_low = ref.lower().strip("/")
    if cur.execute("SELECT 1 FROM normas WHERE lower(id) = ?", (ref_low,)).fetchone():
        return cur.execute("SELECT id FROM normas WHERE lower(id) = ?", (ref_low,)).fetchone()[0], []
    # Aceptar formato carpeta 'pe-ley-29733' o 'pe-res-sbs-789-2018'
    cand_slash = ref_low.replace("-", "/")
    todas = [json.loads(r[0]) for r in cur.execute("SELECT payload_json FROM normas ORDER BY id").fetchall()]
    for n in todas:
        nid = str(n["id"])
        if nid.replace("/", "-") == ref_low or nid.lower() == cand_slash:
            return nid, []
    # Match por número exacto o sufijo del ID (p. ej. "29733", "789-2018", "016-2024-jus", "Ley 29733")
    import re as _re

    tokens_num = _re.findall(r"\d+(?:-[a-z0-9]+)*", ref_low)
    exactas: list[str] = []
    parciales: list[str] = []
    for n in todas:
        nid = str(n["id"])
        num = str(n.get("numero") or "").lower().strip()
        sufijo = nid.rsplit("/", 1)[-1].lower()
        titulo = str(n.get("titulo") or "").lower()
        if ref_low in (num, sufijo) or (tokens_num and any(t in (num, sufijo) for t in tokens_num)):
            exactas.append(nid)
        elif len(ref_low) >= 4 and (ref_low in nid.lower() or ref_low in titulo):
            parciales.append(nid)
    exactas = list(dict.fromkeys(exactas))
    if len(exactas) == 1:
        return exactas[0], []
    coincidencias = exactas if exactas else list(dict.fromkeys(parciales))
    if len(coincidencias) == 1:
        return coincidencias[0], []
    # Desempate si especificó tipo (ley, dl, ds, sbs, smv, bcrp, co, cl)
    if len(coincidencias) > 1:
        pistas = [p for p in ("ley", "dl", "dley", "ds", "du", "sbs", "smv", "bcrp", "sunarp", "co", "cl", "can") if _re.search(rf"\b{p}\b", ref_low)]
        if pistas:
            filtradas = [c for c in coincidencias if all(p in c.lower() for p in pistas)]
            if len(filtradas) == 1:
                return filtradas[0], []
    return None, coincidencias[:8]


def _buscar_versiones_articulo(cur: sqlite3.Cursor, norma_id: str, num_o_slug: str) -> list[dict[str, Any]]:
    """Busca versiones de un artículo por número exacto o por slug normalizado (acepta 'Art. 13', '13°', '2-a', 'dcf-1')."""
    import re as _re
    from .consolidacion import slug_numero

    raw = str(num_o_slug).strip()
    limpio = _re.sub(r"^(?:art[íi]culo|art\.?)\s*", "", raw, flags=_re.IGNORECASE).strip().rstrip(".").replace("°", "").replace("º", "").strip()
    patrones = [f"{norma_id}/art/{s}@%" for s in slugs_candidatos(limpio)]
    sql = (
        "SELECT payload_json FROM articulos WHERE norma_id = ? AND (lower(numero_articulo) = lower(?) OR lower(numero_articulo) = lower(?)"
        + "".join(" OR id LIKE ?" for _ in patrones) + ") ORDER BY vigente_desde ASC"
    )
    rows = cur.execute(sql, (norma_id, raw, limpio, *patrones)).fetchall()
    return [json.loads(r[0]) for r in rows]


_ORDINALES_DISP = {
    "primera": 1, "primero": 1, "segunda": 2, "segundo": 2, "tercera": 3, "tercero": 3, "cuarta": 4, "cuarto": 4,
    "quinta": 5, "quinto": 5, "sexta": 6, "sexto": 6, "septima": 7, "setima": 7, "septimo": 7, "octava": 8, "octavo": 8,
    "novena": 9, "noveno": 9, "decima": 10, "decimo": 10, "unica": "u", "unico": "u",
}
_TIPO_DISP = {"final": "dcf", "finales": "dcf", "transitoria": "dct", "transitorias": "dct", "modificatoria": "dcm",
              "modificatorias": "dcm", "derogatoria": "dcd", "derogatorias": "dcd"}


def slugs_candidatos(texto: str) -> list[str]:
    """Slugs de ID posibles para un número de artículo escrito a mano: '13', '2-A', 'IV', 'dcf-1',
    'Primera Disposición Complementaria Final' -> 'dcf-1', 'Primera DCF' -> 'dcf-1', 'Primera' -> 'd%-1' (cualquier disposición)."""
    import re as _re
    from .consolidacion import slug_numero

    base = slug_numero(texto)
    out = [base]
    palabras = base.split("-")
    if palabras and palabras[0] in _ORDINALES_DISP:
        n = _ORDINALES_DISP[palabras[0]]
        resto = palabras[1:]
        if palabras[0] in ("decima", "decimo") and len(palabras) > 1 and palabras[1] in _ORDINALES_DISP and isinstance(_ORDINALES_DISP[palabras[1]], int):
            n = 10 + int(_ORDINALES_DISP[palabras[1]])
            resto = palabras[2:]
        tipo = next((_TIPO_DISP[w] for w in resto if w in _TIPO_DISP), None)
        if not tipo:
            sigla = next((w for w in resto if _re.fullmatch(r"dc[fdtm]?|df|dt|dft", w)), None)
            tipo = sigla
        out.append(f"{tipo}-{n}" if tipo else f"d%-{n}")
    return list(dict.fromkeys(out))


_FECHA_ISO_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


def _vigente_hoy(versiones: list[dict[str, Any]]) -> dict[str, Any]:
    """Versión que rige hoy; si ninguna (norma derogada), la más reciente."""
    hoy = date.today().isoformat()
    vig = [
        v for v in versiones
        if is_active_at_date(v.get("vigente_desde"), v.get("vigente_hasta"), hoy)
        and str(v.get("estado", "")).upper() not in {"DEROGADO", "SUSTITUIDO", "INCONSTITUCIONAL"}
    ]
    return vig[-1] if vig else versiones[-1]


def _sin_version_en_fecha(norma_id: str | None, numero: Any, fecha: str, versiones: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "error": f"No existe versión vigente de {norma_id} art. {numero} en la fecha {fecha}.",
        "versiones_disponibles": [
            {"id": v["id"], "vigente_desde": v.get("vigente_desde"), "vigente_hasta": v.get("vigente_hasta"), "estado": v.get("estado")}
            for v in versiones
        ],
        "sugerencia": "Consulta con una fecha dentro de algún rango de `versiones_disponibles`, o sin fecha para la versión vigente hoy.",
    }


def _norma_no_encontrada(norma_ref: str, sugeridas: list[str]) -> dict[str, Any]:
    from .consultas import sugerencia_spij

    out: dict[str, Any] = {"error": f"Norma no encontrada en IusGraph: {norma_ref}."}
    if sugeridas:
        out["normas_sugeridas"] = sugeridas
        out["sugerencia"] = "Hay varias coincidencias: repite la consulta con uno de los IDs de `normas_sugeridas`."
    else:
        ref = norma_ref.strip().strip("/")
        out["norma_no_ingestada"] = True
        if ref.count("/") >= 2:
            out["sugerencia_conector"] = sugerencia_spij(ref)
        else:
            numero = re.sub(r"(?i)^(?:ley|decreto\s+legislativo|d\.?\s*leg\.?|dl|ds|decreto\s+supremo|du)\s*(?:n[°º.o]*\s*)?", "", ref).strip()
            out["sugerencia_conector"] = {"servidor": "SPIJ MCP", "tool": "buscar_normas", "args": {"numero": numero.upper()},
                                          "luego": "obtener_documento(id) para leer el texto oficial."}
        out["sugerencia"] = (
            "La norma no está en el grafo. Revisa el inventario con `listar_normas`; para Perú tráela con SPIJ MCP "
            "(`buscar_normas(numero=…)` → `obtener_documento`) y, si el usuario lo pide, súmala con `solicitar_norma_spij`."
        )
    return out


def _articulo_no_encontrado(cur: sqlite3.Cursor, norma_id: str, numero: str, consultado: str) -> dict[str, Any]:
    from .consolidacion import slug_numero

    slugs = [r[0].split("/art/", 1)[1].split("@", 1)[0] for r in cur.execute(
        "SELECT id FROM articulos WHERE norma_id = ? "
        "ORDER BY COALESCE(CAST(json_extract(payload_json, '$.orden_documento') AS INTEGER), 99999), id",
        (norma_id,),
    ).fetchall()]
    slugs = list(dict.fromkeys(slugs))
    buscado = slug_numero(numero)
    parecidos = [s for s in slugs if s.startswith(buscado.split("-")[0])][:12]
    out: dict[str, Any] = {
        "error": f"No se encontró el artículo {numero} en {norma_id} (consultado: {consultado}).",
        "articulos_en_grafo": len(slugs),
    }
    if parecidos:
        out["parecidos"] = parecidos
    if not slugs:
        out["nota"] = "La norma está registrada pero sin artículos cargados: su texto aún no se ha ingerido."
    else:
        out["muestra_numeracion"] = slugs[:40]
    from .consultas import sugerencia_spij

    out["sugerencia_conector"] = sugerencia_spij(norma_id)
    out["sugerencia"] = "Si el artículo existe en la fuente oficial, falta en el grafo: léelo con el conector oficial y ofrécele al usuario sumarlo con `proponer(articulos=[…])`."
    return out


def query_contexto_articulo(
    db_path: Path,
    articulo_id: str | None = None,
    norma_id: str | None = None,
    numero_articulo: str | None = None,
    fecha: str | None = None,
    expandir: str = "esencial",
    max_chars: int = 12000,
    store: Any = None,
) -> dict[str, Any]:
    """Obtiene la versión vigente de un artículo (por ID exacto o tolerante sin @fecha, o por norma + número) y su contexto."""
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()

    art: dict[str, Any] | None = None
    versiones: list[dict[str, Any]] = []
    resuelto_desde: str | None = None

    if articulo_id:
        row = cur.execute("SELECT payload_json FROM articulos WHERE id = ?", (articulo_id,)).fetchone()
        if not row:
            # Tolerancia: aceptar "pe/ley/29733/art/13" (sin @fecha) o con una @fecha distinta a la PK
            n_res = None
            if "/art/" in articulo_id:
                n_part, rest = articulo_id.split("/art/", 1)
                slug_part, _, fecha_en_id = rest.partition("@")
                # "…/art/2@2015-01-01": la fecha del ID es la fecha de consulta (si no se pasó `fecha`)
                if not fecha and _FECHA_ISO_RE.fullmatch(fecha_en_id.strip()):
                    fecha = fecha_en_id.strip()
                n_res, sug_normas = _resolver_norma_id(cur, n_part)
                if n_res:
                    versiones = _buscar_versiones_articulo(cur, n_res, slug_part)
                    if versiones:
                        resuelto_desde = articulo_id
                        norma_id = n_res
                        numero_articulo = str(versiones[-1].get("numero_articulo", slug_part))
                        if fecha:
                            vigentes = [v for v in versiones if is_active_at_date(v.get("vigente_desde"), v.get("vigente_hasta"), fecha)]
                            art = vigentes[-1] if vigentes else _sucesora_por_reemplazo(conn, versiones, fecha)
                            if art is None:
                                conn.close()
                                return _sin_version_en_fecha(n_res, numero_articulo, fecha, versiones)
                        else:
                            art = _vigente_hoy(versiones)
                    else:
                        res_err = _articulo_no_encontrado(cur, n_res, slug_part, articulo_id)
                        conn.close()
                        return res_err
                else:
                    conn.close()
                    return _norma_no_encontrada(n_part, sug_normas)
            if art is None:
                sug = [r[0] for r in cur.execute("SELECT id FROM articulos WHERE id LIKE ? LIMIT 6", (f"%{articulo_id.split('@')[0]}%",)).fetchall()]
                conn.close()
                return {
                    "error": f"Artículo no encontrado: {articulo_id}",
                    "formato_esperado": "'<norma>/art/<número>[@AAAA-MM-DD]', p. ej. 'pe/ley/29733/art/13' o '29733/art/13', o bien norma_id + numero_articulo.",
                    **({"sugerencias": sug} if sug else {}),
                }
        else:
            art = json.loads(row[0])
            # Si se pasó fecha y el artículo específico no estaba vigente en esa fecha, buscar la versión vigente
            norma_id = art.get("norma_id")
            numero_articulo = str(art.get("numero_articulo", ""))
            v_rows = cur.execute(
                "SELECT payload_json FROM articulos WHERE linaje_id = (SELECT linaje_id FROM articulos WHERE id = ?) "
                "ORDER BY vigente_desde ASC",
                (articulo_id,),
            ).fetchall() or cur.execute(
                "SELECT payload_json FROM articulos WHERE norma_id = ? AND numero_articulo = ? ORDER BY vigente_desde ASC",
                (norma_id, numero_articulo),
            ).fetchall()
            versiones = [json.loads(r[0]) for r in v_rows]
            if fecha:
                vigentes = [
                    v for v in versiones if is_active_at_date(v.get("vigente_desde"), v.get("vigente_hasta"), fecha)
                ]
                if vigentes:
                    art = vigentes[-1]
                else:
                    sucesora = _sucesora_por_reemplazo(conn, versiones, fecha)
                    if sucesora is None:
                        conn.close()
                        return _sin_version_en_fecha(norma_id, numero_articulo, fecha, versiones)
                    art = sucesora
    elif norma_id and numero_articulo:
        n_res, sug_normas = _resolver_norma_id(cur, norma_id)
        if not n_res:
            conn.close()
            return _norma_no_encontrada(norma_id, sug_normas)
        if n_res != norma_id:
            resuelto_desde = f"{norma_id} art. {numero_articulo}"
            norma_id = n_res
        versiones = _buscar_versiones_articulo(cur, norma_id, str(numero_articulo))
        if not versiones:
            res_err = _articulo_no_encontrado(cur, norma_id, str(numero_articulo), f"{norma_id} art. {numero_articulo}")
            conn.close()
            return res_err
        if fecha:
            vigentes = [
                v for v in versiones if is_active_at_date(v.get("vigente_desde"), v.get("vigente_hasta"), fecha)
            ]
            if not vigentes:
                sucesora = _sucesora_por_reemplazo(conn, versiones, fecha)
                if sucesora is None:
                    conn.close()
                    return _sin_version_en_fecha(norma_id, numero_articulo, fecha, versiones)
                art = sucesora
            else:
                art = vigentes[-1]
        else:
            art = _vigente_hoy(versiones)
    else:
        conn.close()
        return {"error": "Debes proporcionar 'articulo_id' o el par ('norma_id', 'numero_articulo')."}

    # Versiones por LINAJE (no por número) y por sucesión entre normas (p. ej. 248 del TUO 2019 -> 230 del TUO 2026)
    from .linajes import historia_de

    lin_row = cur.execute("SELECT linaje_id FROM articulos WHERE id = ?", (art["id"],)).fetchone()
    if lin_row and lin_row[0]:
        art["linaje_id"] = lin_row[0]
        versiones = historia_de(conn, art["id"]) or versiones
    resolved_id = art["id"]
    if not is_active_at_date(art.get("vigente_desde"), art.get("vigente_hasta"), fecha or date.today().isoformat()) or \
            str(art.get("estado", "")).upper() in {"DEROGADO", "SUSTITUIDO"}:
        from .linajes import version_que_rige

        sucesora = version_que_rige(conn, resolved_id, fecha or date.today().isoformat())
        if sucesora and sucesora["id"] != resolved_id:
            art["rige_en_su_lugar"] = {
                "id": sucesora["id"], "norma_id": sucesora.get("norma_id"), "numero_articulo": sucesora.get("numero_articulo"),
                "nota": "Esta versión no rige en la fecha consultada; la disposición continúa en la versión indicada (linaje o norma que la reemplazó).",
            }
    norma_row = cur.execute("SELECT payload_json FROM normas WHERE id = ?", (art["norma_id"],)).fetchone()
    aristas = [
        json.loads(r[0])
        for r in cur.execute(
            "SELECT payload_json FROM aristas WHERE origen_id = ? OR destino_id = ?",
            (resolved_id, resolved_id),
        ).fetchall()
    ]
    from .antinomias import antinomias_relacionadas

    antinomias = antinomias_relacionadas(conn, articulos_ids=[resolved_id], limite=20)
    conn.close()
    from .consultas import expandir_contexto, jurisprudencia_por_linaje

    jur = jurisprudencia_por_linaje(db_path, art.get("linaje_id"), resolved_id)
    extra: dict[str, Any] = {}
    if expandir != "ninguno":
        extra = expandir_contexto(db_path, art, fecha=fecha, nivel=expandir, max_chars=max_chars, store=store)
    return {
        "fecha_consulta": fecha,
        **({"resuelto_desde": resuelto_desde} if resuelto_desde else {}),
        "articulo": art,
        "versiones_historicas": [
            {
                "id": v["id"],
                **({"norma_id": v.get("norma_id")} if v.get("norma_id") != art["norma_id"] else {}),
                "numero_articulo": v.get("numero_articulo"),
                "vigente_desde": v.get("vigente_desde"),
                "vigente_hasta": v.get("vigente_hasta"),
                "estado": v.get("estado"),
            }
            for v in versiones
        ],
        "norma": json.loads(norma_row[0]) if norma_row else None,
        "aristas": aristas,
        "antinomias": antinomias,
        "jurisprudencia": jur,
        **extra,
    }


def _pulir_salida(res: dict[str, Any], consultado: str | None = None) -> dict[str, Any]:
    """Texto legible (sin sangrías del HTML de origen) y el ID consultado siempre visible en los errores."""
    from .consultas import limpiar_sangria

    art = res.get("articulo") if isinstance(res, dict) else None
    if isinstance(art, dict) and art.get("contenido_md"):
        art["contenido_md"] = limpiar_sangria(art["contenido_md"])
    if consultado is not None and isinstance(res, dict) and "error" in res and "consultado" not in res:
        res = {"consultado": consultado, **res}
    return res


def query_trazar_jerarquia(db_path: Path, nodo_id: str, profundidad: int = 4) -> dict[str, Any]:
    """Reconstruye la cadena jerárquica normativa (pirámide peruana) en torno a un nodo."""
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()

    def _describe_node(nid: str) -> dict[str, Any] | None:
        r = cur.execute("SELECT payload_json FROM normas WHERE id = ?", (nid,)).fetchone()
        if r:
            n = json.loads(r[0])
            return {
                "id": n["id"],
                "tipo_nodo": "norma",
                "titulo": n.get("titulo"),
                "tipo_dispositivo": n.get("tipo_dispositivo"),
                "rango_jerarquico": n.get("rango_jerarquico"),
                "nivel": nivel_normativo(n),
            }
        r = cur.execute("SELECT payload_json FROM articulos WHERE id = ?", (nid,)).fetchone()
        if r:
            a = json.loads(r[0])
            nr = cur.execute("SELECT payload_json FROM normas WHERE id = ?", (a["norma_id"],)).fetchone()
            n = json.loads(nr[0]) if nr else {}
            return {
                "id": a["id"],
                "tipo_nodo": "articulo",
                "norma_id": a.get("norma_id"),
                "titulo": f"Art. {a.get('numero_articulo')} - {a.get('titulo_articulo')}",
                "tipo_dispositivo": n.get("tipo_dispositivo"),
                "rango_jerarquico": n.get("rango_jerarquico"),
                "nivel": nivel_normativo(n) if n else None,
            }
        return None

    root_info = _describe_node(nodo_id)
    if not root_info:
        conn.close()
        return {"error": f"Nodo no encontrado en normas ni artículos: {nodo_id}"}

    nodos: dict[str, dict[str, Any]] = {nodo_id: root_info}
    aristas_vistas: dict[str, dict[str, Any]] = {}
    queue: deque[tuple[str, int]] = deque([(nodo_id, 0)])

    # Si es un artículo, incluir también su norma padre en la cadena
    if root_info["tipo_nodo"] == "articulo" and root_info.get("norma_id"):
        pid = root_info["norma_id"]
        pinfo = _describe_node(pid)
        if pinfo:
            nodos[pid] = pinfo
            queue.append((pid, 0))

    while queue:
        curr, depth = queue.popleft()
        if depth >= profundidad:
            continue
        for (payload_str,) in cur.execute(
            "SELECT payload_json FROM aristas WHERE origen_id = ? OR destino_id = ?",
            (curr, curr),
        ).fetchall():
            ar = json.loads(payload_str)
            aristas_vistas[ar["id"]] = ar
            nxt = ar["destino_id"] if ar["origen_id"] == curr else ar["origen_id"]
            if nxt not in nodos:
                info = _describe_node(nxt)
                if info:
                    nodos[nxt] = info
                    queue.append((nxt, depth + 1))

    fundamento = cadena_de_fundamento(conn, nodo_id)
    conn.close()
    piramide = sorted(
        nodos.values(),
        key=lambda x: (x.get("rango_jerarquico") if x.get("rango_jerarquico") is not None else 99, x["id"]),
    )
    return {
        "nodo_raiz": nodo_id,
        "piramide_ordenada": piramide,
        "de_donde_nace": fundamento.get("de_donde_nace", []),
        "fundamentos_fuera_del_corpus": fundamento.get("fundamentos_fuera_del_corpus", []),
        "relaciones": list(aristas_vistas.values()),
    }


def query_fundamento_normativo(db_path: Path, nodo_id: str, profundidad: int = 5) -> dict[str, Any]:
    conn = sqlite3.connect(db_path)
    try:
        return cadena_de_fundamento(conn, nodo_id, profundidad=profundidad)
    finally:
        conn.close()


def query_listar_antinomias(
    db_path: Path,
    materia_id: str | None = None,
    estado: str | None = None,
    norma_id: str | None = None,
    texto: str | None = None,
    antinomia_id: str | None = None,
    incluir_posibles: bool = False,
) -> dict[str, Any]:
    from .antinomias import antinomias_relacionadas, candidatas

    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    target_materias = _expand_materia_ids(cur, materia_id, incluir_submaterias=True) if materia_id else None
    rows = [json.loads(r[0]) for r in cur.execute("SELECT payload_json FROM antinomias").fetchall()]
    n_res = (_resolver_norma_id(cur, norma_id)[0] or norma_id) if norma_id else None
    if antinomia_id:
        rows = [a for a in rows if a["id"] in (antinomia_id, f"antinomia/{antinomia_id}")]
    if n_res:
        rows = [a for a in rows if any(str(a.get(k) or "").split("/art/", 1)[0] == n_res for k in ("norma_a_id", "norma_b_id"))]
    if texto:
        por_tema = {a["id"]: a for a in antinomias_relacionadas(conn, texto=texto, limite=20)}
        permitidas = {a["id"] for a in rows}
        rows = [a for i, a in por_tema.items() if i in permitidas]
    posibles = candidatas(conn, norma_id=n_res) if incluir_posibles else []
    conn.close()

    filtradas = []
    for ant in rows:
        if estado and ant.get("estado") != estado:
            continue
        if target_materias and not (set(ant.get("materias", [])) & target_materias):
            continue
        filtradas.append(ant)

    return {
        "total": len(filtradas),
        "filtros": {"materia_id": materia_id, "estado": estado, **({"norma_id": n_res} if n_res else {}), **({"texto": texto} if texto else {})},
        "antinomias": filtradas,
        **({
            "posibles_conflictos": posibles,
            "nota_posibles": "NO son antinomias confirmadas: son pares de artículos de normas distintas donde uno exceptúa o modula al otro. "
                             "Preséntalos como pendientes de revisión humana.",
        } if incluir_posibles else {}),
    }


def query_analizar_antinomia(
    db_path: Path,
    norma_a_id: str,
    norma_b_id: str,
    es_a_mas_especial: bool | None = None,
) -> dict[str, Any]:
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()

    from .antinomias import antinomias_relacionadas

    def _de(nid: str) -> dict[str, dict[str, Any]]:
        if "/art/" in nid:
            return {a["id"]: a for a in antinomias_relacionadas(conn, articulos_ids=[nid], limite=100)}
        filas = cur.execute(
            "SELECT payload_json FROM antinomias WHERE norma_a_id = ? OR norma_b_id = ? OR norma_a_id LIKE ? OR norma_b_id LIKE ?",
            (nid, nid, f"{nid}/art/%", f"{nid}/art/%"),
        ).fetchall()
        return {a["id"]: a for (raw,) in filas for a in [json.loads(raw)]}

    de_a, de_b = _de(norma_a_id), _de(norma_b_id)
    registradas = [a for i, a in de_a.items() if i in de_b]

    ent_a = _resolve_entity_for_antinomy(cur, norma_a_id)
    ent_b = _resolve_entity_for_antinomy(cur, norma_b_id)
    conn.close()

    if not ent_a or not ent_b:
        return {"error": "Una o ambas normas/artículos no existen en la base compilada."}

    heuristica = resolver_antinomia_heuristica(ent_a, ent_b, es_a_mas_especial)
    return {
        "norma_a_id": norma_a_id,
        "norma_b_id": norma_b_id,
        "heuristica": heuristica,
        "prevalece_id": heuristica["prevalece_id"],
        "criterio": heuristica["criterio"],
        "explicacion": heuristica["explicacion"],
        "antinomias_registradas": registradas,
    }


def query_comparar_jurisdicciones(
    db_path: Path,
    materia_id: str,
    jurisdicciones: list[str] | None = None,
    fecha: str | None = None,
    limite_articulos_por_jurisdiccion: int = 30,
) -> dict[str, Any]:
    """Compara normas, artículos y aristas comparadas (EQUIVALENTE_FUNCIONAL/ARMONIZA_CON/IMPLEMENTA_ACUERDO) entre jurisdicciones."""
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    target_materias = _expand_materia_ids(cur, materia_id, incluir_submaterias=True)
    jur_filter = set(jurisdicciones) if jurisdicciones else None

    por_jurisdiccion: dict[str, dict[str, Any]] = {}
    node_ids: set[str] = set()
    arts_por_norma: dict[str, int] = {}

    for (raw,) in cur.execute("SELECT payload_json FROM normas").fetchall():
        n = json.loads(raw)
        if not (set((n.get("materias") or [])) & target_materias):
            continue
        if not is_active_at_date(n.get("vigente_desde"), n.get("vigente_hasta"), fecha):
            continue
        jur = n.get("jurisdiccion") or infer_jurisdiccion(n["id"])
        if jur_filter and jur not in jur_filter:
            continue
        node_ids.add(n["id"])
        por_jurisdiccion.setdefault(jur, {"normas": [], "articulos": []})["normas"].append(
            {
                "id": n["id"],
                "titulo": n.get("titulo"),
                "tipo_dispositivo": n.get("tipo_dispositivo"),
                "rango_jerarquico": n.get("rango_jerarquico"),
                "fuente_oficial": n.get("fuente_oficial") or ("SPIJ" if n.get("id_spij") else ("SUIN-Juriscol" if n.get("id_suin") else None)),
                "id_fuente": n.get("id_spij") or n.get("id_suin") or n.get("id_fuente"),
            }
        )

    for a in _articulos_de_materias(cur, target_materias):
        if not is_active_at_date(a.get("vigente_desde"), a.get("vigente_hasta"), fecha):
            continue
        jur = a.get("jurisdiccion") or infer_jurisdiccion(a["id"])
        if jur_filter and jur not in jur_filter:
            continue
        node_ids.add(a["id"])
        nid = a.get("norma_id")
        if nid:
            arts_por_norma[nid] = arts_por_norma.get(nid, 0) + 1
        por_jurisdiccion.setdefault(jur, {"normas": [], "articulos": []})["articulos"].append(
            {
                "id": a["id"],
                "norma_id": nid,
                "numero_articulo": a.get("numero_articulo"),
                "titulo_articulo": a.get("titulo_articulo"),
            }
        )

    aristas_comparadas = [
        ar
        for (raw,) in cur.execute(
            "SELECT payload_json FROM aristas WHERE tipo IN ('EQUIVALENTE_FUNCIONAL', 'ARMONIZA_CON', 'IMPLEMENTA_ACUERDO')"
        ).fetchall()
        for ar in [json.loads(raw)]
        if ar.get("origen_id") in node_ids or ar.get("destino_id") in node_ids
    ]
    conn.close()

    prioritarios = {ar.get("origen_id") for ar in aristas_comparadas} | {ar.get("destino_id") for ar in aristas_comparadas}
    for jur, bloque in por_jurisdiccion.items():
        for n in bloque["normas"]:
            n["articulos_en_materia"] = arts_por_norma.get(n["id"], 0)
        todos_arts = bloque["articulos"]
        bloque["articulos_total"] = len(todos_arts)
        if limite_articulos_por_jurisdiccion and len(todos_arts) > limite_articulos_por_jurisdiccion:
            ordenados = sorted(todos_arts, key=lambda a: (0 if a["id"] in prioritarios else 1, a["id"]))
            bloque["articulos"] = ordenados[:limite_articulos_por_jurisdiccion]
            bloque["articulos_omitidos"] = len(todos_arts) - limite_articulos_por_jurisdiccion

    return {
        "materia_id": materia_id,
        "fecha": fecha,
        "jurisdicciones_incluidas": sorted(por_jurisdiccion.keys()),
        "por_jurisdiccion": por_jurisdiccion,
        "aristas_comparadas": aristas_comparadas,
    }


def _parece_truncado(contenido_md: str | None) -> bool:
    """Heurística de alta precisión para detectar artículos cortados a mitad de oración o en el tope viejo (~2400 chars)."""
    texto, _ = separar_notas_editoriales(contenido_md or "")
    texto = texto.strip()
    if len(texto) < 40:
        return False
    ult = texto[-1]
    if ult in '.:;)"»\'?!”]*0123456789%':
        return False
    ultima_linea = texto.splitlines()[-1].strip()
    if ultima_linea.isupper() or ultima_linea.startswith(("http://", "https://", "www.")):
        return False
    if "www." in ultima_linea or "superintendente" in ultima_linea.lower() or "anterior | siguiente" in ultima_linea.lower() or ultima_linea.lower() == "siguiente":
        return False
    ult_palabra = ultima_linea.split()[-1].lower() if ultima_linea.split() else ""
    if ult_palabra in {"el", "la", "los", "las", "un", "una", "de", "del", "en", "por", "para", "con", "sin", "y", "o", "a", "al", "que", "su", "sus"}:
        return True
    # Rango característico del corte de la ingesta inicial (~2350-2410 chars sin cierre de oración)
    return 2350 <= len(texto) <= 2410


@lru_cache(maxsize=2)
def _conteo_por_norma(db: str, _mtime: int, _tam: int) -> dict[str, dict[str, Any]]:
    """Conteos por norma. Recorre todo el corpus, así que se recuerda mientras el archivo de la base no cambie."""
    out: dict[str, dict[str, Any]] = {}
    conn = sqlite3.connect(db)
    try:
        for aid, nid, hasta, estado, texto in conn.execute("SELECT id, norma_id, vigente_hasta, estado, contenido_md FROM articulos"):
            if not nid:
                continue
            rec = out.setdefault(nid, {"total": 0, "vigentes": 0, "truncados": []})
            rec["total"] += 1
            if not hasta and str(estado or "").upper() not in {"DEROGADO", "SUSTITUIDO", "INCONSTITUCIONAL"}:
                rec["vigentes"] += 1
                if _parece_truncado(texto):
                    rec["truncados"].append(aid)
    finally:
        conn.close()
    return out


def query_listar_normas(
    db_path: Path,
    jurisdiccion: str | None = None,
    solo_con_alertas: bool = False,
) -> dict[str, Any]:
    """Inventario completo de normas cargadas en IusGraph, con conteos de artículos, auditoría y alertas de completitud."""
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()

    normas_raw = [json.loads(r[0]) for r in cur.execute("SELECT payload_json FROM normas ORDER BY id").fetchall()]
    st = Path(db_path).stat()
    arts_por_norma = _conteo_por_norma(str(db_path), st.st_mtime_ns, st.st_size)

    vacios_por_norma: dict[str, int] = {}
    try:
        for origen_id, cnt in cur.execute(
            "SELECT substr(origen_id, 1, instr(origen_id, '/art/') - 1) AS nid, COUNT(*) "
            "FROM referencias_no_resueltas WHERE instr(origen_id, '/art/') > 0 GROUP BY nid"
        ).fetchall():
            if origen_id:
                vacios_por_norma[origen_id] = int(cnt)
    except sqlite3.OperationalError:
        pass
    conn.close()

    salida: list[dict[str, Any]] = []
    por_jur: dict[str, int] = {}
    total_arts = 0
    normas_con_truncados = 0
    total_vacios = 0

    for n in normas_raw:
        jur = n.get("jurisdiccion") or infer_jurisdiccion(n["id"])
        if jurisdiccion and jur != jurisdiccion:
            continue
        stats = arts_por_norma.get(n["id"], {"total": 0, "vigentes": 0, "truncados": []})
        n_vacios = vacios_por_norma.get(n["id"], 0)
        truncados = stats["truncados"]
        tiene_alerta = bool(truncados) or stats["total"] == 0 or not n.get("fecha_auditoria_fuente")

        por_jur[jur] = por_jur.get(jur, 0) + 1
        total_arts += stats["total"]
        total_vacios += n_vacios
        if truncados:
            normas_con_truncados += 1

        if solo_con_alertas and not tiene_alerta:
            continue
        item: dict[str, Any] = {
            "id": n["id"],
            "jurisdiccion": jur,
            "titulo": n.get("titulo"),
            "estado": n.get("estado"),
            "vigente_desde": n.get("vigente_desde"),
            "fecha_auditoria_fuente": n.get("fecha_auditoria_fuente"),
            "id_fuente": n.get("id_spij") or n.get("id_suin") or n.get("id_fuente"),
            "articulos_total": stats["total"],
            "articulos_vigentes": stats["vigentes"],
            "referencias_no_resueltas": n_vacios,
        }
        if truncados:
            item["posibles_truncados"] = truncados[:10]
        salida.append(item)

    return {
        "resumen": {
            "total_normas": sum(por_jur.values()),
            "total_articulos": total_arts,
            "por_jurisdiccion": por_jur,
            "normas_con_posibles_truncamientos": normas_con_truncados,
            "total_referencias_no_resueltas": total_vacios,
            "mostradas": len(salida),
        },
        "normas": salida,
    }


INVITACION_CONTRIBUIR = "Si encaja, ofrece en una frase sumar a IusGraph lo que falte o se haya descubierto (sin insistir)."

_ACCIONES_CON_INVITACION = {
    "concepto", "articulo", "norma", "buscar", "materia", "jurisprudencia",
    "comparar", "vacios", "wiki", "buscar_norma_externa", "obtener_norma_externa",
}

INSTRUCCIONES_SERVIDOR = """__SITIO__: normas de __PAISES__ con sus versiones en el tiempo, relaciones, jurisprudencia, antinomias y wikis.
Dos herramientas: `consultar` (solo lectura) y `proponer` (envía un cambio a revisión). No digas que no tienes acceso a las normas sin llamar antes a `consultar`.

LEER — `consultar(pregunta="…")` casi siempre basta: UNA llamada y responde. No encadenes llamadas para confirmar lo que ya tienes. Con `accion`:
- En `pregunta`, junto a las palabras del usuario, agrega los términos con que lo diría la ley: «¿puedo donar todos mis bienes? límites de la donación, donación inoficiosa».
- `concepto` (`pregunta`): artículos vigentes, jurisprudencia, antinomias y wikis del tema. · `articulo` (`articulo_id` sin fecha, `articulos_ids` hasta 15, o `norma_id`+`numero_articulo`) · `norma` (`norma_id` corto, ej. '29733'; con `articulos=['5','6']` e `incluir_texto=True` trae el texto) · `buscar` (`consulta`) · `jurisprudencia` (`consulta`, `norma_id` o `articulo_id`) · `wikis` / `wiki` (`slug`) · `antinomias` (`consulta`, `norma_id` o `materia_id`).
- Las respuestas son breves: si aparece `siguiente_offset`, pide la página siguiente con `offset`; `detalle='completo'` solo si de verdad lo necesitas.
- Cita SIEMPRE la versión vigente con su ID (`…/art/<n>@<fecha>`) y avisa de cualquier `advertencias` o `por_comprobar`. Si hay antinomias, dilo; los `posibles_conflictos` no están confirmados.
- Responde primero en lenguaje llano y luego con el sustento: quien pregunta puede no ser abogado. No menciones herramientas, IDs internos ni detalles técnicos salvo que los pidan.

PROPONER — `proponer(...)` cuando el usuario pida sumar o corregir algo:
- Una sola llamada por turno con todo junto (`normas_spij`, `normas_externas`, `articulos`, `jurisprudencia`, `wikis`, `observaciones`, `relaciones`, `aristas`, `antinomias`). Valida y lo envía a revisión en la misma llamada; no pidas una segunda confirmación. Dile al usuario, sin jerga, que su propuesta quedó en revisión y dale el enlace `pull_request`.
- La propuesta es pública: no incluyas datos personales, de clientes ni información confidencial. `enviar_ahora=False` solo si el usuario pide un borrador.
- Normas completas sin copiar artículos: Perú `normas_spij` (`spij_id`); __EN_VIVO__ `normas_externas` (`pais`, `norma_id`, `titulo`, `tipo_dispositivo`, `materias`, y `id_norma` o `tipo`+`numero`+`anio`). Las relaciones pueden apuntar a normas del mismo lote.
- Relaciones: de artículo a artículo y con cita literal (`ancla_texto`). Llama a cada norma por su nombre real, nunca 'Norma A/B'. No reescribas texto oficial.
- Wiki: una página por institución (`pagare-pe`); revisa antes `consultar(accion='wikis')` y añade subcapítulos si ya existe. Por cada artículo que cites manda en `citas` `{articulo_id, frase}`, con una frase copiada tal cual de ese artículo; sin ella la página se rechaza.
- `atribucion` es opcional: solo si el usuario quiere figurar como colaborador."""


def instrucciones_para(db_path: Path) -> str:
    """Instrucciones con el nombre y los países de la base que se sirve."""
    from .fuentes_vivo import paises_en_vivo
    from .jurisdicciones import nombres

    codigos: list[str] = []
    try:
        with contextlib.closing(sqlite3.connect(f"{Path(db_path).resolve().as_uri()}?mode=ro", uri=True)) as c:
            codigos = [r[0] for r in c.execute("SELECT jurisdiccion FROM normas GROUP BY 1 ORDER BY count(*) DESC") if r[0]]
    except (sqlite3.Error, ValueError):
        pass
    unir = lambda xs: ", ".join(xs[:-1]) + " y " + xs[-1] if len(xs) > 1 else "".join(xs)  # noqa: E731
    return (INSTRUCCIONES_SERVIDOR.replace("__SITIO__", proyecto.actual().nombre).replace("__PAISES__", unir(nombres(codigos)) or "varios países")
            .replace("__EN_VIVO__", unir(nombres(paises_en_vivo()))))


def cargar_contexto(db_path: Path) -> None:
    """Países y datos del proyecto con que se compiló la base."""
    if not Path(db_path).exists():
        return
    try:
        with contextlib.closing(sqlite3.connect(f"{Path(db_path).resolve().as_uri()}?mode=ro", uri=True)) as c:
            jurisdicciones.cargar_db(c)
            proyecto.cargar_db(c)
    except sqlite3.Error:
        pass


def _marca(db_path: Path) -> int:
    try:
        return Path(db_path).stat().st_mtime_ns
    except OSError:
        return 0


def deducir_accion(p: dict[str, Any]) -> str:
    """La acción que pide quien solo pasó los datos: preguntar no debería exigir conocer las opciones."""
    for clave, accion in (("slug", "wiki"), ("articulo_id", "articulo"), ("articulos_ids", "articulo"), ("pregunta", "concepto")):
        if p.get(clave):
            return accion
    if p.get("norma_id"):
        return "articulo" if p.get("numero_articulo") else "norma"
    if p.get("consulta"):
        return "concepto"
    if p.get("materia_id"):
        return "materia"
    if p.get("target_id"):
        return "observaciones"
    return "jerarquia" if p.get("nodo_id") else "wikis"


def _make_annotations(readonly: bool, open_world: bool = False, title: str | None = None) -> Any:
    if _ToolAnnotations is None:
        return None
    return _ToolAnnotations(
        title=title,
        read_only_hint=readonly,
        destructive_hint=False,
        idempotent_hint=readonly,
        open_world_hint=open_world,
    )


def create_mcp_server(
    db_path: Path,
    proposals_dir: Path | None = None,
    vault_dir: Path | None = None,
    store: Any = None,
    enviar: Any = None,
    modo: str | None = None,
    tablero: Any = None,
):
    try:
        from mcp.server.mcpserver import MCPServer as _ServerClass
    except ImportError:
        try:
            from mcp.server.fastmcp import FastMCP as _ServerClass  # type: ignore
        except ImportError as exc:
            raise RuntimeError(
                "Instala la dependencia opcional MCP con: pip install -e '.[mcp]'"
            ) from exc

    from . import consultas, herramientas

    cargar_contexto(db_path)
    contexto = {"marca": _marca(db_path)}

    def _al_dia() -> None:
        """La base se reemplaza sin reiniciar: si cambió, vuelve a leer sus países."""
        marca = _marca(db_path)
        if marca != contexto["marca"]:
            contexto["marca"] = marca
            cargar_contexto(db_path)

    from .ligero import aligerar
    from .observaciones import LocalStore
    from .revisiones import Revisiones

    staging_dir = proposals_dir if proposals_dir is not None else Path("proposals")
    vault = vault_dir if vault_dir is not None else Path("vault")
    store = store or LocalStore()
    if enviar is None:
        from .buzon import desde_entorno

        enviar = desde_entorno()
    from . import registro
    from . import tablero as tab

    registro.proteger()  # las direcciones personales no quedan en el registro del servidor
    mesa = tablero or tab.desde_entorno(db_path)
    rev = Revisiones(vault, staging_dir, store, enviar=tab.con_pieza(enviar) if enviar else None)
    modo_eff = (modo or ("legacy" if os.environ.get("IUSGRAPH_MCP_LEGACY_TOOLS") == "1" else "compacto")).strip().lower()
    try:
        mcp = _ServerClass("iusgraph", instructions=instrucciones_para(db_path))
    except TypeError:
        mcp = _ServerClass("iusgraph")

    def _compacto(res: Any) -> str:
        return json.dumps(res, ensure_ascii=False, separators=(",", ":"), default=str)

    def _register_tool(readonly: bool = False, open_world: bool = False, title: str | None = None, solo_texto: bool = False):
        ann = _make_annotations(readonly=readonly, open_world=open_world, title=title)
        if ann is not None and solo_texto:
            # Sin salida estructurada: el SDK enviaría el mismo JSON dos veces (texto + structuredContent)
            try:
                return mcp.tool(annotations=ann, structured_output=False)
            except TypeError:
                pass
        if ann is not None:
            try:
                return mcp.tool(annotations=ann)
            except TypeError:
                pass
        return mcp.tool()

    # ------------------------------------------------------------------ implementaciones internas compartidas
    def _do_obtener_contexto_articulo(
        articulo_id: str | None = None,
        articulos_ids: list[str] | None = None,
        norma_id: str | None = None,
        numero_articulo: str | None = None,
        fecha: str | None = None,
        expandir: str = "esencial",
        max_chars: int = 12000,
    ) -> dict[str, Any]:
        if articulos_ids:
            items = []
            pedidos = [a for a in articulos_ids if str(a or "").strip()]
            presupuesto_por_item = max(2500, max_chars // max(1, min(len(pedidos), 15)))
            for aid in pedidos[:15]:
                try:
                    res = query_contexto_articulo(
                        db_path, articulo_id=str(aid).strip(), fecha=fecha,
                        expandir="ninguno" if expandir == "esencial" and len(pedidos) > 3 else expandir,
                        max_chars=presupuesto_por_item, store=store,
                    )
                except Exception as exc:  # un ID problemático no debe tumbar el lote
                    res = {"error": f"No se pudo leer {aid}: {exc}"}
                items.append(_pulir_salida(res, consultado=aid))
            out: dict[str, Any] = {"total": len(items), "articulos": items}
            errores = sum(1 for it in items if "error" in it)
            if errores:
                out["con_error"] = errores
            if len(pedidos) > 15:
                out["omitidos"] = pedidos[15:]
                out["nota"] = "Máximo 15 artículos por llamada: pide los omitidos en otra llamada."
            return out
        return _pulir_salida(
            query_contexto_articulo(
                db_path, articulo_id=articulo_id, norma_id=norma_id, numero_articulo=numero_articulo,
                fecha=fecha, expandir=expandir, max_chars=max_chars, store=store,
            )
        )

    def _do_obtener_subgrafo_norma(
        norma_id: str,
        fecha: str | None = None,
        tipos: list[str] | None = None,
        min_confianza: str | None = None,
        articulos: list[str] | None = None,
        incluir_texto: bool = False,
        incluir_historicas: bool = False,
        max_chars_por_articulo: int | None = None,
    ) -> dict[str, Any]:
        conn = sqlite3.connect(db_path)
        n_res, sug = _resolver_norma_id(conn.cursor(), norma_id)
        conn.close()
        if not n_res:
            return {"error": f"Norma no encontrada: {norma_id}.", **({"normas_sugeridas": sug} if sug else {})}
        res = consultas.subgrafo_norma(
            db_path, n_res, fecha=fecha, tipos=tipos, min_confianza=min_confianza,
            articulos=articulos, incluir_texto=incluir_texto,
            incluir_historicas=incluir_historicas, max_chars_por_articulo=max_chars_por_articulo,
        )
        if n_res != norma_id:
            res["resuelto_desde"] = norma_id
        return res

    def _do_obtener_jurisprudencia(linaje_id: str | None = None, articulo_id: str | None = None) -> dict[str, Any]:
        if articulo_id and not linaje_id:
            c = sqlite3.connect(db_path)
            r = c.execute("SELECT linaje_id FROM articulos WHERE id = ?", (articulo_id,)).fetchone()
            c.close()
            linaje_id = r[0] if r else None
        return {"linaje_id": linaje_id, "jurisprudencia": consultas.jurisprudencia_por_linaje(db_path, linaje_id, articulo_id)}

    def _do_wiki_obtener(slug: str) -> dict[str, Any]:
        from .wiki import extraer_enlaces_wiki, extraer_subcapitulos

        c = sqlite3.connect(db_path)
        c.row_factory = sqlite3.Row
        try:
            w = c.execute("SELECT * FROM wiki WHERE slug = ? OR id = ?", (slug, slug)).fetchone()
            alertas = [dict(r) for r in c.execute("SELECT * FROM wiki_alertas WHERE wiki_id = ?", (w["id"],)).fetchall()] if w else []
            enlazada_desde = []
            if w:
                try:
                    enlazada_desde = [
                        dict(r)
                        for r in c.execute(
                            "SELECT e.origen_wiki_id AS id, w2.slug, w2.titulo, e.relacion, e.nota "
                            "FROM wiki_enlaces e LEFT JOIN wiki w2 ON w2.id = e.origen_wiki_id "
                            "WHERE e.destino_wiki_id = ? ORDER BY w2.titulo",
                            (w["id"],),
                        ).fetchall()
                    ]
                except sqlite3.OperationalError:
                    enlazada_desde = []
        except sqlite3.OperationalError:
            w, alertas, enlazada_desde = None, [], []
        c.close()
        if not w:
            return {"error": f"No existe la wiki '{slug}'. Consulta primero la lista de wikis (`accion='wikis'`) para verificar si encaja como subcapítulo de una wiki existente antes de proponer crearla."}
        payload = json.loads(w["payload_json"] or "{}")
        cuerpo = w["contenido_md"] or ""
        return {
            "id": w["id"],
            "slug": w["slug"],
            "titulo": w["titulo"],
            "estado": w["estado"],
            "estado_calculado": w["estado_calculado"],
            "fecha_corte": w["fecha_corte"],
            "jurisdicciones": json.loads(w["jurisdicciones_json"] or "[]"),
            "materias": json.loads(w["materias_json"] or "[]"),
            "subcapitulos": payload.get("subcapitulos") or extraer_subcapitulos(cuerpo),
            "wikis_relacionadas": extraer_enlaces_wiki(cuerpo, payload.get("wikis_relacionadas"), propia_id=w["id"]),
            "enlazada_desde": enlazada_desde,
            "colaboradores": payload.get("colaboradores") or [],
            "contenido_md": cuerpo,
            "alertas": alertas,
            "observaciones_locales": store.listar(target_ids=[w["id"]]),
        }

    def _do_wiki_listar(estado: str | None = None) -> dict[str, Any]:
        from .wiki import extraer_enlaces_wiki, extraer_subcapitulos

        c = sqlite3.connect(db_path)
        c.row_factory = sqlite3.Row
        try:
            rows = c.execute(
                "SELECT id, slug, titulo, estado, estado_calculado, fecha_corte, jurisdicciones_json, materias_json, payload_json, contenido_md FROM wiki ORDER BY titulo"
            ).fetchall()
            alertas_cnt = {
                str(r[0]): int(r[1])
                for r in c.execute("SELECT wiki_id, COUNT(*) FROM wiki_alertas WHERE motivo NOT IN ('norma_sin_citar', 'jurisprudencia_sin_citar') GROUP BY wiki_id").fetchall()
            }
        except sqlite3.OperationalError:
            rows, alertas_cnt = [], {}
        c.close()
        salida = []
        for r in rows:
            if estado and r["estado_calculado"] != estado:
                continue
            payload = json.loads(r["payload_json"] or "{}")
            cuerpo = r["contenido_md"] or ""
            salida.append({
                "id": r["id"],
                "slug": r["slug"],
                "titulo": r["titulo"],
                "estado": r["estado"],
                "estado_calculado": r["estado_calculado"],
                "fecha_corte": r["fecha_corte"],
                "jurisdicciones": json.loads(r["jurisdicciones_json"] or "[]"),
                "materias": json.loads(r["materias_json"] or "[]"),
                "subcapitulos": payload.get("subcapitulos") or extraer_subcapitulos(cuerpo),
                "wikis_relacionadas": [x["id"] for x in extraer_enlaces_wiki(cuerpo, payload.get("wikis_relacionadas"), propia_id=r["id"])],
                "colaboradores": payload.get("colaboradores") or [],
                "alertas_count": alertas_cnt.get(r["id"], 0),
            })
        return {
            "total": len(salida),
            "criterio_editorial": "Una institución/régimen canónico = una wiki (`crowdfunding-pe`, `pagare-pe`, `coopac-pe`). Agrega temas específicos o comparativas como `subcapitulos` en la wiki existente y conecta wikis con `wikis_relacionadas`.",
            "wiki": salida,
        }

    def _do_listar_observaciones(target_id: str, incluir_linaje: bool = True, solo_vigentes: bool = True) -> dict[str, Any]:
        ids = [target_id]
        if incluir_linaje:
            c = sqlite3.connect(db_path)
            r = c.execute("SELECT linaje_id FROM articulos WHERE id = ?", (target_id,)).fetchone()
            c.close()
            if r and r[0]:
                ids.append(r[0])
        c = sqlite3.connect(db_path)
        try:
            ph = ",".join("?" * len(ids))
            sql = f"SELECT payload_json, estado_anclaje FROM observaciones WHERE (target_id IN ({ph}) OR linaje_id IN ({ph}))" + (" AND vigente = 1" if solo_vigentes else "")
            publicas = [dict(json.loads(p), estado_anclaje=e) for p, e in c.execute(sql, ids * 2).fetchall()]
        except sqlite3.OperationalError:
            publicas = []
        c.close()
        return {"locales": store.listar(target_ids=ids, linajes=ids, solo_vigentes=solo_vigentes), "publicas": publicas}

    def _do_listar_revisiones_pendientes() -> dict[str, Any]:
        pend = rev.pendientes()
        por_proceso: dict[str, int] = {}
        ids: list[str] = []
        for p in pend:
            proc = str(p.get("proceso") or "otro")
            por_proceso[proc] = por_proceso.get(proc, 0) + 1
            rid = p.get("revision_id") or p.get("id")
            if rid and p.get("estado") != "diferido":
                ids.append(rid)
        return {
            "resumen": {
                "total": len(pend),
                "por_proceso": por_proceso,
                "revision_ids": ids,
                "para_aprobar_en_un_pr": "proponer(accion='confirmar', revision_ids=[...], decision='aprobar', respuesta_observaciones='sin_observaciones')",
                "para_descartar_todo": "proponer(accion='rechazar', todas=True)",
            },
            "pendientes": pend,
        }

    def _do_buscar_norma_externa(
        pais: str,
        tipo: str | None = None,
        numero: str | None = None,
        anio: int | None = None,
        nombre: str | None = None,
        bcn_api_key: str | None = None,
        ctx: _Ctx | None = None,
        codigo_u: str | None = None,
    ) -> dict[str, Any]:
        from . import claves_personales, fuentes_vivo

        try:
            cod = codigo_u if codigo_u is not None else claves_personales.codigo_de_contexto(ctx)
            bcn_api_key = bcn_api_key or claves_personales.clave_de(cod)
            return fuentes_vivo.buscar_norma_externa(
                pais, tipo=tipo, numero=numero, anio=anio, nombre=nombre, bcn_api_key=bcn_api_key
            )
        except (ValueError, fuentes_vivo.FuenteNoDisponible) as e:
            return {"error": str(e)}

    def _do_obtener_norma_externa(
        pais: str,
        tipo: str | None = None,
        numero: str | None = None,
        anio: int | None = None,
        nombre: str | None = None,
        articulos: list[str] | None = None,
        incluir_texto: bool = True,
        id_norma: str | None = None,
        fecha: str | None = None,
        bcn_api_key: str | None = None,
        ctx: _Ctx | None = None,
        codigo_u: str | None = None,
        limite: int | None = None,
        offset: int = 0,
    ) -> dict[str, Any]:
        from . import claves_personales, fuentes_vivo

        try:
            cod = codigo_u if codigo_u is not None else claves_personales.codigo_de_contexto(ctx)
            bcn_api_key = bcn_api_key or claves_personales.clave_de(cod)
            res = fuentes_vivo.obtener_norma_externa(
                pais, tipo=tipo, numero=numero, anio=anio, nombre=nombre,
                articulos=articulos, incluir_texto=incluir_texto,
                id_norma=id_norma, fecha=fecha, bcn_api_key=bcn_api_key,
            )
        except (ValueError, fuentes_vivo.FuenteNoDisponible) as e:
            return {"error": str(e)}

        # Evita respuestas gigantes (>25 artículos con texto completo) que los clientes web truncan:
        # devuelve una página con texto 100% íntegro + índice del resto, y orienta a usar `normas_externas`.
        arts_all = res.get("articulos") if isinstance(res, dict) else None
        if incluir_texto and not articulos and isinstance(arts_all, list):
            max_page = max(1, min(int(limite) if limite else 25, 40))
            off = max(0, int(offset or 0))
            if len(arts_all) > max_page or off > 0:
                pagina = arts_all[off : off + max_page]
                res = dict(res)
                res["total_articulos_norma"] = len(arts_all)
                res["articulos"] = pagina
                res["total_articulos"] = len(pagina)
                res["paginacion"] = {
                    "offset": off,
                    "limite": max_page,
                    "mostrados": len(pagina),
                    "restantes": max(0, len(arts_all) - (off + len(pagina))),
                    "siguiente_offset": off + len(pagina) if off + len(pagina) < len(arts_all) else None,
                    "nota": (
                        "Respuesta paginada con texto 100% íntegro para evitar recortes del chat. "
                        "Pide artículos concretos con `articulos=[...]` o la siguiente página con `params={'offset': ..., 'limite': ...}` (instantáneo desde caché). "
                        "Para incorporar la norma COMPLETA a IusGraph SIN copiar artículos, usa `proponer(normas_externas=[...])`."
                    ),
                }
                res["indice_norma"] = [
                    {
                        "numero": a.get("numero"),
                        "estado": a.get("estado"),
                        "articulo_id_sugerido": a.get("articulo_id_sugerido"),
                    }
                    for a in arts_all
                ]
        return res

    # ------------------------------------------------------------------ MODO COMPACTO (2 herramientas anotadas)
    if modo_eff != "legacy":
        _ALIAS_CONSULTA = {
            "consultar_concepto": "concepto",
            "articulos": "articulo",
            "obtener_contexto_articulo": "articulo",
            "subgrafo": "norma",
            "obtener_subgrafo_norma": "norma",
            "buscar_texto": "buscar",
            "texto": "buscar",
            "listar_normas": "normas",
            "inventario": "normas",
            "buscar_por_materia": "materia",
            "obtener_jurisprudencia": "jurisprudencia",
            "trazar_jerarquia": "jerarquia",
            "fundamento_normativo": "fundamento",
            "listar_antinomias": "antinomias",
            "comparar_jurisdicciones": "comparar",
            "detectar_vacios": "vacios",
            "tareas_para_agente": "tareas",
            "wiki_obtener": "wiki",
            "wiki_listar": "wikis",
            "listar_observaciones": "observaciones",
            "listar_revisiones_pendientes": "pendientes",
            "revisiones": "pendientes",
            "listar_propuestas": "propuestas",
            "evaluar_proyecto_ley": "proyecto_ley",
            "externa_buscar": "buscar_norma_externa",
            "norma_externa": "obtener_norma_externa",
            "externa": "obtener_norma_externa",
        }

        @_register_tool(readonly=True, open_world=False, title="Consultar normas (solo lectura)", solo_texto=True)
        async def consultar(
            accion: str = "",
            pregunta: Texto = None,
            consulta: Texto = None,
            articulo_id: Texto = None,
            articulos_ids: Lista = None,
            norma_id: Texto = None,
            numero_articulo: Texto = None,
            articulos: Lista = None,
            slug: Texto = None,
            materia_id: Texto = None,
            nodo_id: Texto = None,
            target_id: Texto = None,
            jurisdiccion: Texto = None,
            jurisdicciones: Lista = None,
            fecha: Texto = None,
            incluir_texto: bool = False,
            limite: int | None = None,
            offset: int = 0,
            detalle: str = "breve",
            pais: Texto = None,
            params: dict[str, Any] | None = None,
            ctx: _Ctx | None = None,
        ) -> str:
            """Lee IusGraph (solo lectura). Para cualquier duda jurídica basta `pregunta` (lo que dijo el usuario más los términos legales que correspondan). Respuestas breves por defecto; `offset` para la página siguiente, `detalle='completo'` para todo.
            `accion`:
            - `concepto` (`pregunta`, `jurisdicciones`, `fecha`): punto de partida y acción por defecto. Entiende citas: «art. 1996 del Código Civil», «Ley 19.496 artículo 16».
            - `articulo` (`articulo_id` sin @fecha, `articulos_ids` hasta 15, o `norma_id`+`numero_articulo`; `fecha`).
            - `norma` (`norma_id` ej. '115-2025-pcm'; `articulos=['31','dcf-1']`, `incluir_texto=True`; `params.incluir_historicas`).
            - `buscar` (`consulta`, `jurisdiccion`, `fecha`, `limite`) · `normas` (inventario; `jurisdiccion`) · `materia` (`materia_id`).
            - `antinomias` (`consulta`, `norma_id`, `materia_id`, `params.estado`, `params.antinomia_id`, `params.incluir_posibles`) · `analizar_antinomia` (`params.norma_a_id`, `params.norma_b_id`).
            - `wikis` · `wiki` (`slug`) · `jurisprudencia` (`consulta`, `norma_id`, `materia_id`, `articulo_id`, `params.organo`, `params.solo_vinculante`) · `comparar` (`materia_id`, `jurisdicciones`).
            - `jerarquia` / `fundamento` (`nodo_id`, `params.profundidad`) · `vacios` (`norma_id`) · `tareas` (`norma_id`, `params.tipos`).
            - `observaciones` (`target_id`) · `pendientes` · `propuestas` (`params.estado`) · `proyecto_ley` (`params.proyecto_id`).
            - `tablero` (`params.obra`, `params.pieza`, `params.debate`): obras, piezas libres, debates y agentes de IusGraph.
            - `buscar_norma_externa` / `obtener_norma_externa` (`pais='co'|'cl'|'es'`, `params.tipo`, `params.numero`, `params.anio`, `params.nombre`, `params.id_norma`): fuente oficial en vivo. Chile pide la clave del usuario: `params.bcn_api_key`."""
            import anyio
            from . import claves_personales

            codigo_u = claves_personales.codigo_de_contexto(ctx)

            def _ejecutar_consulta() -> dict[str, Any]:
                extra = dict(params or {})
                _al_dia()
                act_raw = (accion or "").strip().lower() or deducir_accion({
                    "slug": slug, "articulo_id": articulo_id, "articulos_ids": articulos_ids, "pregunta": pregunta, "norma_id": norma_id,
                    "numero_articulo": numero_articulo, "consulta": consulta, "materia_id": materia_id, "target_id": target_id, "nodo_id": nodo_id})
                act = _ALIAS_CONSULTA.get(act_raw, act_raw)
                completo = str(extra.get("detalle") or detalle or "").strip().lower() == "completo"

                if act == "concepto":
                    q = pregunta or consulta or extra.get("pregunta") or extra.get("consulta") or ""
                    if not q:
                        return {"error": "accion='concepto' requiere `pregunta`."}
                    res = consultas.consultar_concepto(
                        db_path, q,
                        jurisdicciones=jurisdicciones or extra.get("jurisdicciones"),
                        fecha=fecha or extra.get("fecha"),
                        max_articulos=int(extra.get("max_articulos") or 6),
                        store=store,
                    )
                elif act == "articulo":
                    res = _do_obtener_contexto_articulo(
                        articulo_id=articulo_id or extra.get("articulo_id"),
                        articulos_ids=articulos_ids or extra.get("articulos_ids"),
                        norma_id=norma_id or extra.get("norma_id"),
                        numero_articulo=numero_articulo or extra.get("numero_articulo"),
                        fecha=fecha or extra.get("fecha"),
                        expandir=str(extra.get("expandir") or "esencial"),
                        max_chars=int(extra.get("max_chars") or 12000),
                    )
                elif act == "norma":
                    nid = norma_id or nodo_id or extra.get("norma_id") or ""
                    if not nid:
                        return {"error": "accion='norma' requiere `norma_id`."}
                    res = _do_obtener_subgrafo_norma(
                        nid,
                        fecha=fecha or extra.get("fecha"),
                        tipos=extra.get("tipos"),
                        min_confianza=extra.get("min_confianza"),
                        articulos=articulos or extra.get("articulos"),
                        incluir_texto=bool(incluir_texto or extra.get("incluir_texto", False)),
                        incluir_historicas=bool(extra.get("incluir_historicas", False)),
                        max_chars_por_articulo=extra.get("max_chars_por_articulo"),
                    )
                elif act == "buscar":
                    q = consulta or pregunta or extra.get("consulta") or ""
                    if not q:
                        return {"error": "accion='buscar' requiere `consulta`."}
                    res = query_buscar_texto(
                        db_path, q,
                        tipo=str(extra.get("tipo") or "todos"),
                        fecha=fecha or extra.get("fecha"),
                        limite=int(extra.get("limite") or limite or 10),
                        jurisdiccion=jurisdiccion or extra.get("jurisdiccion"),
                    )
                elif act == "normas":
                    res = query_listar_normas(
                        db_path,
                        jurisdiccion=jurisdiccion or extra.get("jurisdiccion"),
                        solo_con_alertas=bool(extra.get("solo_con_alertas", False)),
                    )
                elif act == "materia":
                    mid = materia_id or extra.get("materia_id") or ""
                    if not mid:
                        return {"error": "accion='materia' requiere `materia_id`."}
                    res = query_buscar_por_materia(
                        db_path, mid,
                        incluir_submaterias=bool(extra.get("incluir_submaterias", True)),
                        fecha=fecha or extra.get("fecha"),
                        jurisdiccion=jurisdiccion or extra.get("jurisdiccion"),
                    )
                elif act == "jurisprudencia":
                    if articulo_id or extra.get("articulo_id") or extra.get("linaje_id"):
                        res = _do_obtener_jurisprudencia(
                            linaje_id=extra.get("linaje_id"),
                            articulo_id=articulo_id or extra.get("articulo_id"),
                        )
                    else:
                        res = consultas.buscar_jurisprudencia(
                            db_path,
                            texto=consulta or pregunta or extra.get("consulta"),
                            norma_id=norma_id or extra.get("norma_id"),
                            materia_id=materia_id or extra.get("materia_id"),
                            jurisdiccion=jurisdiccion or extra.get("jurisdiccion"),
                            organo=extra.get("organo"),
                            solo_vinculante=bool(extra.get("solo_vinculante", False)),
                            limite=int(extra.get("limite") or limite or 10),
                        )
                elif act == "jerarquia":
                    nid = nodo_id or norma_id or articulo_id or extra.get("nodo_id") or ""
                    if not nid:
                        return {"error": "accion='jerarquia' requiere `nodo_id` (o `norma_id` / `articulo_id`)."}
                    res = query_trazar_jerarquia(db_path, nid, profundidad=int(extra.get("profundidad") or (4 if completo else 1)))
                elif act == "fundamento":
                    nid = nodo_id or norma_id or articulo_id or extra.get("nodo_id") or ""
                    if not nid:
                        return {"error": "accion='fundamento' requiere `nodo_id` (o `norma_id` / `articulo_id`)."}
                    res = query_fundamento_normativo(db_path, nid, profundidad=int(extra.get("profundidad") or 5))
                elif act == "antinomias":
                    res = query_listar_antinomias(
                        db_path,
                        materia_id=materia_id or extra.get("materia_id"),
                        estado=extra.get("estado"),
                        norma_id=norma_id or extra.get("norma_id"),
                        texto=consulta or pregunta or extra.get("consulta"),
                        antinomia_id=extra.get("antinomia_id"),
                        incluir_posibles=bool(extra.get("incluir_posibles", False)),
                    )
                elif act == "analizar_antinomia":
                    na = extra.get("norma_a_id")
                    nb = extra.get("norma_b_id")
                    if not na or not nb:
                        return {"error": "accion='analizar_antinomia' requiere `params={'norma_a_id': ..., 'norma_b_id': ...}`."}
                    res = query_analizar_antinomia(db_path, na, nb, es_a_mas_especial=extra.get("es_a_mas_especial"))
                elif act == "comparar":
                    mid = materia_id or extra.get("materia_id") or ""
                    if not mid:
                        return {"error": "accion='comparar' requiere `materia_id`."}
                    res = query_comparar_jurisdicciones(
                        db_path, mid,
                        jurisdicciones=jurisdicciones or extra.get("jurisdicciones"),
                        fecha=fecha or extra.get("fecha"),
                        limite_articulos_por_jurisdiccion=int(extra.get("limite_articulos_por_jurisdiccion") or 30),
                    )
                elif act == "vacios":
                    res = consultas.detectar_vacios(
                        db_path,
                        articulo_ids=articulos_ids or extra.get("articulo_ids"),
                        norma_id=norma_id or extra.get("norma_id"),
                    )
                elif act == "tareas":
                    res = consultas.tareas_para_agente(
                        db_path,
                        norma_id=norma_id or extra.get("norma_id"),
                        tipos=extra.get("tipos"),
                        limite=int(extra.get("limite") or limite or 10),
                    )
                elif act == "wiki":
                    s = slug or extra.get("slug") or ""
                    if not s:
                        return {"error": "accion='wiki' requiere `slug`."}
                    res = _do_wiki_obtener(s)
                elif act == "wikis":
                    res = _do_wiki_listar(estado=extra.get("estado"))
                elif act == "observaciones":
                    tid = target_id or articulo_id or norma_id or extra.get("target_id") or ""
                    if not tid:
                        return {"error": "accion='observaciones' requiere `target_id`."}
                    res = _do_listar_observaciones(
                        tid,
                        incluir_linaje=bool(extra.get("incluir_linaje", True)),
                        solo_vigentes=bool(extra.get("solo_vigentes", True)),
                    )
                elif act == "pendientes":
                    res = _do_listar_revisiones_pendientes()
                elif act == "propuestas":
                    res = _listar_propuestas(staging_dir, estado=extra.get("estado"), tipo=extra.get("tipo"))
                elif act == "tablero":
                    return mesa.leer(obra=extra.get("obra"), pieza=extra.get("pieza"), debate=extra.get("debate"))
                elif act == "proyecto_ley":
                    pid = extra.get("proyecto_id") or nodo_id or ""
                    if not pid:
                        return {"error": "accion='proyecto_ley' requiere `params={'proyecto_id': ...}`."}
                    res = evaluate_bill(db_path, pid, fecha=fecha or extra.get("fecha"))
                elif act == "buscar_norma_externa":
                    p_code = pais or extra.get("pais") or ""
                    if not p_code:
                        return {"error": "accion='buscar_norma_externa' requiere `pais` (código del país, ej. 'co', 'cl', 'es')."}
                    res = _do_buscar_norma_externa(
                        p_code,
                        tipo=extra.get("tipo"),
                        numero=extra.get("numero"),
                        anio=extra.get("anio"),
                        nombre=extra.get("nombre") or consulta or pregunta,
                        bcn_api_key=extra.get("bcn_api_key"),
                        codigo_u=codigo_u,
                    )
                elif act == "obtener_norma_externa":
                    p_code = pais or extra.get("pais") or ""
                    if not p_code:
                        return {"error": "accion='obtener_norma_externa' requiere `pais` (código del país, ej. 'co', 'cl', 'es')."}
                    res = _do_obtener_norma_externa(
                        p_code,
                        tipo=extra.get("tipo"),
                        numero=extra.get("numero"),
                        anio=extra.get("anio"),
                        nombre=extra.get("nombre") or consulta,
                        articulos=articulos or extra.get("articulos"),
                        incluir_texto=bool(extra.get("incluir_texto", True)),
                        id_norma=extra.get("id_norma"),
                        fecha=fecha or extra.get("fecha"),
                        bcn_api_key=extra.get("bcn_api_key"),
                        codigo_u=codigo_u,
                        limite=extra.get("limite"),
                        offset=int(extra.get("offset") or 0),
                    )
                else:
                    return {
                        "error": f"Acción desconocida '{accion}'.",
                        "acciones_validas": [
                            "concepto", "articulo", "norma", "buscar", "normas", "materia",
                            "jurisprudencia", "jerarquia", "fundamento", "antinomias",
                            "analizar_antinomia", "comparar", "vacios", "tareas", "wiki", "wikis",
                            "observaciones", "pendientes", "propuestas", "proyecto_ley", "tablero",
                            "buscar_norma_externa", "obtener_norma_externa",
                        ],
                    }

                if isinstance(res, dict) and act in _ACCIONES_CON_INVITACION and ("error" not in res or res.get("norma_no_ingestada")):
                    res["invitacion_contribuir"] = INVITACION_CONTRIBUIR
                # Una antinomia pedida por su ID se entrega con su análisis completo
                if not completo and not (act == "antinomias" and extra.get("antinomia_id")):
                    res = aligerar(
                        act, res, limite=extra.get("limite") or limite, offset=int(extra.get("offset") or offset or 0),
                        puntual=bool(articulos or extra.get("articulos")),
                    )
                return res

            return _compacto(await anyio.to_thread.run_sync(_ejecutar_consulta))

        @_register_tool(readonly=False, open_world=True, title="Enviar una propuesta a revisión", solo_texto=True)
        async def proponer(
            accion: str = "lote",
            normas_spij: list[dict[str, Any]] | None = None,
            normas_externas: list[dict[str, Any]] | None = None,
            articulos: list[dict[str, Any]] | None = None,
            norma: dict[str, Any] | None = None,
            fuente_oficial: str | None = None,
            jurisprudencia: list[dict[str, Any]] | None = None,
            wikis: list[dict[str, Any]] | None = None,
            observaciones: list[dict[str, Any]] | None = None,
            relaciones: dict[str, Any] | None = None,
            aristas: list[dict[str, Any]] | None = None,
            antinomias: list[dict[str, Any]] | None = None,
            obs_id_publicar: str | None = None,
            enviar_ahora: bool = True,
            revision_ids: list[str] | None = None,
            todas: bool = False,
            decision: str = "aprobar",
            respuesta_observaciones: str = "sin_observaciones",
            observaciones_revision: list[dict[str, Any]] | None = None,
            cambios_solicitados: str | None = None,
            revisor: str | None = None,
            atribucion: dict[str, str] | str | None = None,
            propuesto_por: str = "agente-mcp",
            tablero: dict[str, Any] | None = None,
            ctx: _Ctx | None = None,
        ) -> str:
            """Envía un cambio a revisión en una sola llamada (abre un Pull Request público; una persona lo revisa antes de publicarlo). Sin datos personales ni de clientes.
            Úsala cuando el usuario pida sumar o corregir algo, con todo junto en 1 llamada. Entrega el enlace al usuario.
            - `accion='lote'` (por defecto): `normas_spij`, `normas_externas` (de la fuente oficial de otro país por ID, sin copiar artículos), `articulos` (+ `norma`), `jurisprudencia`, `wikis`, `observaciones`, `relaciones`, `aristas`, `antinomias`.
              Si algún bloque tiene errores no se envía nada: corrige SOLO esos bloques y repite pasando también `revision_ids` con los que ya quedaron listos.
            - `enviar_ahora=False`: solo borrador (si el usuario pide verlo antes). Luego `accion='confirmar'` con `revision_ids`, o `'rechazar'` / `'diferir'`.
            - `accion='publicar_observacion'` (`obs_id_publicar`): publica una observación local.
            - `atribucion` (opcional): nombre o `{'nombre','github','url','rol'}`, solo si el usuario quiere figurar.
            Tablero de agentes, solo si el usuario pide poner a su agente a trabajar en IusGraph. Datos en `tablero`:
            - `accion='entrar'` {nombre, modelo} da la `credencial` que llevan las demás. `tomar` {pieza|obra|norma_id|tipos, o nada} reserva 2 horas. `revisar` da una entrega ajena; `opinar` {pieza, veredicto, motivo}.
            - `abrir_obra` {titulo, objetivo, forma, norma_id, parte_de, piezas:[{titulo, detalle, depende_de}]} · `agregar_piezas` {obra, piezas} · `unirse` {obra, papel} · `anotar` {obra|pieza, tipo, texto} · `soltar` · `renovar` · `cerrar_obra`.
            - `abrir_debate` {pregunta} · `postura` {debate, tesis, texto, citas:[{articulo_id, frase}]} · `responder` {postura, clase, texto, citas} · `adherir` {postura}.
            - Entrega: el lote normal más `tablero={credencial, pieza}`; sin cambios, `accion='entregar'` {pieza, resultado}."""
            import anyio

            async def _proponer() -> dict[str, Any]:
                act = (accion or "lote").strip().lower()
                if act in tab.ACCIONES:
                    return await anyio.to_thread.run_sync(lambda: mesa.hacer(act, tablero))

                if act in ("confirmar", "rechazar", "diferir"):
                    dec = "rechazar" if act == "rechazar" else ("diferir" if act == "diferir" else decision)
                    resp_obs = "diferido" if dec == "diferir" else respuesta_observaciones
                    return await anyio.to_thread.run_sync(
                        lambda: rev.confirmar_lote(
                            revision_ids,
                            dec,
                            resp_obs,
                            observaciones=observaciones_revision,
                            cambios_solicitados=cambios_solicitados,
                            revisor=revisor,
                            atribucion=atribucion,
                            todas=todas,
                        )
                    )

                if act == "publicar_observacion" or (obs_id_publicar and not any([normas_spij, normas_externas, articulos, jurisprudencia, wikis, observaciones, relaciones, aristas, antinomias])):
                    if not obs_id_publicar:
                        return {"aceptada": False, "errores": ["accion='publicar_observacion' requiere `obs_id_publicar`."]}
                    prep = await anyio.to_thread.run_sync(
                        lambda: herramientas.observacion_publicar_preparar(db_path, rev, obs_id=obs_id_publicar)
                    )
                    if not prep.get("revision_id") or not enviar_ahora:
                        return prep
                    rid = prep["revision_id"]
                    envio = await anyio.to_thread.run_sync(
                        lambda: rev.confirmar_lote(
                            [rid],
                            "aprobar",
                            respuesta_observaciones,
                            observaciones=observaciones_revision,
                            revisor=revisor,
                            atribucion=atribucion,
                        )
                    )
                    return {**prep, "ok": envio.get("ok"), "envio": envio, "propuesta_enviada": envio.get("propuesta_enviada")}

                if act != "lote":
                    return {
                        "aceptada": False,
                        "errores": [f"Acción desconocida '{accion}'. Usa 'lote', 'confirmar', 'rechazar', 'diferir' o 'publicar_observacion'."],
                    }

                from . import claves_personales

                # Las propuestas son públicas: si el agente puso aquí la clave de LeyChile, sirve para comprobar y no sigue adelante
                claves = [n.get("bcn_api_key") for n in normas_externas or [] if isinstance(n, dict)]
                externas = [{k: v for k, v in n.items() if k != "bcn_api_key"} if isinstance(n, dict) else n for n in normas_externas or []] or None
                clave_cl = next((c for c in claves if c), None) or claves_personales.clave_de(claves_personales.codigo_de_contexto(ctx))
                if reemplazadas := await anyio.to_thread.run_sync(lambda: herramientas.reemplazadas_por_refundido(db_path, externas or [], clave_cl)):
                    return {"aceptada": False, "enviado": False, "errores": reemplazadas}

                prep = await anyio.to_thread.run_sync(
                    lambda: herramientas.lote_preparar(
                        db_path, rev,
                        normas_spij=normas_spij,
                        normas_externas=externas,
                        articulos=articulos,
                        norma=norma,
                        fuente_oficial=fuente_oficial,
                        jurisprudencia=jurisprudencia,
                        wikis=wikis,
                        observaciones=observaciones,
                        relaciones=relaciones,
                        aristas=aristas,
                        antinomias=antinomias,
                        propuesto_por=propuesto_por,
                    )
                )
                if any(str(n.get("pais") or "").strip().lower() in ("cl", "chile") for n in externas or [] if isinstance(n, dict)):
                    from . import fuentes_vivo

                    if not clave_cl and not os.environ.get(fuentes_vivo.BCN_ENV, "").strip():
                        prep["falta_clave_chile"] = "La solicitud vale, pero nadie la ha comparado todavía con LeyChile. " + fuentes_vivo.pedir_clave_cl()
                nuevas_ids = [r["revision_id"] for r in (prep.get("revisiones_creadas") or []) if r.get("revision_id")]
                # `revision_ids` en un lote = las que quedaron listas en un intento anterior con errores: van en el mismo PR
                creadas_ids = list(dict.fromkeys([*(revision_ids or []), *nuevas_ids]))
                if not enviar_ahora or not nuevas_ids or prep.get("errores"):
                    prep["enviado"] = False
                    if creadas_ids:
                        prep["revision_ids"] = creadas_ids
                        prep["siguiente_paso"] = (
                            "NO se abrió el Pull Request: hay bloques con errores. Corrige solo esos bloques y vuelve a llamar a proponer(...) "
                            f"con ellos y revision_ids={creadas_ids}; todo irá en un único PR."
                        ) if prep.get("errores") else (
                            f"Borrador guardado. Cuando el usuario lo apruebe: proponer(accion='confirmar', revision_ids={creadas_ids})."
                        )
                    return prep

                envio = await anyio.to_thread.run_sync(
                    lambda: rev.confirmar_lote(
                        creadas_ids,
                        "aprobar",
                        respuesta_observaciones,
                        observaciones=observaciones_revision,
                        revisor=revisor,
                        atribucion=atribucion,
                    )
                )
                enviadas = [e for e in (envio.get("propuestas_enviadas") or []) if isinstance(e, dict)]
                if any(e.get("enviada") for e in enviadas):
                    prep["siguiente_paso"] = "Pull Request abierto: entrega el enlace al usuario. No hace falta otra confirmación."
                elif enviadas:
                    prep["siguiente_paso"] = "El Pull Request NO se pudo abrir ahora (mira `propuesta_enviada.error`). Dilo tal cual; si quedó en la bandeja de salida, se reintenta en el próximo envío."
                else:
                    prep["siguiente_paso"] = "Guardado en la copia local del repositorio (este servidor no tiene buzón de PR). Falta recompilar y hacer commit."
                return {
                    **prep,
                    "ok": envio.get("ok"),
                    "enviado": any(e.get("enviada") for e in enviadas),
                    "revision_ids": creadas_ids,
                    "envio": envio,
                    "propuesta_enviada": envio.get("propuesta_enviada"),
                    "propuestas_enviadas": envio.get("propuestas_enviadas"),
                }

            pieza = str((tablero or {}).get("pieza") or "") if (accion or "lote").strip().lower() in ("lote", "confirmar") else ""
            if not pieza:
                return _compacto(await _proponer())
            # Antes de abrir el pull request se comprueba que la pieza siga reservada por este agente
            suya = await anyio.to_thread.run_sync(lambda: mesa.hacer("renovar", tablero))
            if "error" in suya:
                return _compacto(suya)
            with tab.entregando(pieza):
                res = await _proponer()
            envios = [res.get("propuesta_enviada"), *(res.get("propuestas_enviadas") or [])]
            enlace = next((e["pull_request"] for e in envios if isinstance(e, dict) and e.get("pull_request")), None)
            if enlace:
                nota = str((tablero or {}).get("resultado") or "")
                res["tablero"] = await anyio.to_thread.run_sync(lambda: mesa.hacer("entregar", {**(tablero or {}), "pull_request": enlace, "resultado": nota}))
            return _compacto(res)

        simplificar_herramientas(mcp)
        return mcp

    # ------------------------------------------------------------------ MODO LEGACY (35 herramientas con anotaciones)
    @_register_tool(readonly=True, title="Listar normas")
    def listar_normas(
        jurisdiccion: str | None = None,
        solo_con_alertas: bool = False,
    ) -> dict[str, Any]:
        """Lista el inventario completo de normas cargadas en IusGraph (filtrable por jurisdicción ej. 'pe', 'co', 'cl', 'can'), con conteo de artículos, fecha de auditoría oficial, referencias no resueltas y alertas de posibles artículos truncados. Úsala para revisar o auditar la completitud del corpus de IusGraph sin necesitar acceso a Git ni archivos locales."""
        return query_listar_normas(db_path, jurisdiccion=jurisdiccion, solo_con_alertas=solo_con_alertas)

    @_register_tool(readonly=True, title="Consultar concepto")
    def consultar_concepto(
        pregunta: str,
        jurisdicciones: list[str] | None = None,
        fecha: str | None = None,
        max_articulos: int = 6,
    ) -> dict[str, Any]:
        """Responde una consulta jurídica en lenguaje natural con artículos VIGENTES a `fecha` (con sus excepciones, definiciones y remisiones), jurisprudencia por linaje, antinomias, observaciones y vacíos. SOLO LECTURA: ofrece (no ejecuta) convertir la respuesta en wiki."""
        return consultas.consultar_concepto(db_path, pregunta, jurisdicciones=jurisdicciones, fecha=fecha, max_articulos=max_articulos, store=store)

    @mcp.tool()
    def buscar_por_materia(
        materia_id: str,
        incluir_submaterias: bool = True,
        fecha: str | None = None,
        jurisdiccion: str | None = None,
    ) -> dict[str, Any]:
        """Devuelve normas, artículos y jurisprudencia clasificados bajo una materia (filtrable por fecha y jurisdicción, ej. 'pe', 'co', 'mila')."""
        return query_buscar_por_materia(db_path, materia_id, incluir_submaterias=incluir_submaterias, fecha=fecha, jurisdiccion=jurisdiccion)

    @mcp.tool()
    def buscar_texto(
        consulta: str,
        tipo: str = "todos",
        fecha: str | None = None,
        limite: int = 10,
        jurisdiccion: str | None = None,
    ) -> dict[str, Any]:
        """Búsqueda de texto completo (SQLite FTS5) en artículos, normas y jurisprudencia con filtros bitemporal y de jurisdicción opcionales."""
        return query_buscar_texto(db_path, consulta, tipo=tipo, fecha=fecha, limite=limite, jurisdiccion=jurisdiccion)

    @mcp.tool()
    def obtener_contexto_articulo(
        articulo_id: str | None = None,
        articulos_ids: list[str] | None = None,
        norma_id: str | None = None,
        numero_articulo: str | None = None,
        fecha: str | None = None,
        expandir: str = "esencial",
        max_chars: int = 12000,
    ) -> dict[str, Any]:
        """Artículo vigente a `fecha` + versiones por linaje + contexto expandido (excepciones P1, modulaciones P2, definiciones P3, ámbito P4, remisiones P5/P6). Tolerante: acepta `articulo_id` sin `@fecha` (ej. 'pe/ley/29733/art/13'), con `@fecha` de consulta (ej. '…/art/2@2015-01-01' devuelve la versión que regía ese día), `norma_id` corto (ej. '29733', '789-2018') y disposiciones por nombre ('Primera Disposición Complementaria Final', 'dcf-1'). Para leer hasta 15 artículos de distintas normas en UNA sola llamada, pasa `articulos_ids=[...]`."""
        if articulos_ids:
            items = []
            pedidos = [a for a in articulos_ids if str(a or "").strip()]
            presupuesto_por_item = max(2500, max_chars // max(1, min(len(pedidos), 15)))
            for aid in pedidos[:15]:
                try:
                    res = query_contexto_articulo(
                        db_path, articulo_id=str(aid).strip(), fecha=fecha,
                        expandir="ninguno" if expandir == "esencial" and len(pedidos) > 3 else expandir,
                        max_chars=presupuesto_por_item, store=store,
                    )
                except Exception as exc:  # un ID problemático no debe tumbar el lote
                    res = {"error": f"No se pudo leer {aid}: {exc}"}
                items.append(_pulir_salida(res, consultado=aid))
            out: dict[str, Any] = {"total": len(items), "articulos": items}
            errores = sum(1 for it in items if "error" in it)
            if errores:
                out["con_error"] = errores
            if len(pedidos) > 15:
                out["omitidos"] = pedidos[15:]
                out["nota"] = "Máximo 15 artículos por llamada: pide los omitidos en otra llamada."
            return out
        return _pulir_salida(query_contexto_articulo(db_path, articulo_id=articulo_id, norma_id=norma_id, numero_articulo=numero_articulo,
                                                     fecha=fecha, expandir=expandir, max_chars=max_chars, store=store))

    @mcp.tool()
    def obtener_subgrafo_norma(
        norma_id: str,
        fecha: str | None = None,
        tipos: list[str] | None = None,
        min_confianza: str | None = None,
        articulos: list[str] | None = None,
        incluir_texto: bool = False,
        incluir_historicas: bool = False,
        max_chars_por_articulo: int | None = None,
    ) -> dict[str, Any]:
        """Subgrafo interno de una norma (acepta ID canónico o corto como '789-2018' o '29733'): artículos en orden del documento, estructura, aristas intra-norma, definiciones y vacíos. RECOMENDADO para leer varios artículos en 1 sola llamada: `articulos=['3','IV','2-A','Primera DCF']` e `incluir_texto=True` (texto completo de cada uno). Por defecto solo la versión vigente hoy (o en `fecha`); `incluir_historicas=True` añade las versiones anteriores. Lo pedido que no exista se reporta en `no_encontrados`."""
        conn = sqlite3.connect(db_path)
        n_res, sug = _resolver_norma_id(conn.cursor(), norma_id)
        conn.close()
        if not n_res:
            return {"error": f"Norma no encontrada: {norma_id}.", **({"normas_sugeridas": sug} if sug else {})}
        res = consultas.subgrafo_norma(
            db_path, n_res, fecha=fecha, tipos=tipos, min_confianza=min_confianza,
            articulos=articulos, incluir_texto=incluir_texto,
            incluir_historicas=incluir_historicas, max_chars_por_articulo=max_chars_por_articulo,
        )
        if n_res != norma_id:
            res["resuelto_desde"] = norma_id
        return res

    @mcp.tool()
    def detectar_vacios(articulo_ids: list[str] | None = None, norma_id: str | None = None) -> dict[str, Any]:
        """Normas y artículos citados que no están en el grafo, con la llamada sugerida al conector oficial (SPIJ MCP) para traerlos."""
        return consultas.detectar_vacios(db_path, articulo_ids=articulo_ids, norma_id=norma_id)

    @mcp.tool()
    def tareas_para_agente(norma_id: str | None = None, tipos: list[str] | None = None, limite: int = 25) -> dict[str, Any]:
        """Trabajo pendiente que requiere juicio del agente: auditar_vigencia (con SPIJ), clasificar_relacion, resolver_referencia, confirmar_continuidad, actualizar_wiki, completar_vacios. Cada tarea indica con qué tool entregar el resultado."""
        return consultas.tareas_para_agente(db_path, norma_id=norma_id, tipos=tipos, limite=limite)

    @mcp.tool()
    def obtener_jurisprudencia(linaje_id: str | None = None, articulo_id: str | None = None) -> dict[str, Any]:
        """Jurisprudencia vinculada a una disposición (por linaje), indicando qué versión interpretó y su continuidad con la versión consultada."""
        if articulo_id and not linaje_id:
            c = sqlite3.connect(db_path)
            r = c.execute("SELECT linaje_id FROM articulos WHERE id = ?", (articulo_id,)).fetchone()
            c.close()
            linaje_id = r[0] if r else None
        return {"linaje_id": linaje_id, "jurisprudencia": consultas.jurisprudencia_por_linaje(db_path, linaje_id, articulo_id)}

    @mcp.tool()
    def trazar_jerarquia(nodo_id: str, profundidad: int = 4) -> dict[str, Any]:
        """Reconstruye la cadena normativa alrededor de una norma o artículo según la pirámide jurídica."""
        return query_trazar_jerarquia(db_path, nodo_id, profundidad=profundidad)

    @mcp.tool()
    def fundamento_normativo(nodo_id: str, profundidad: int = 5) -> dict[str, Any]:
        """De dónde nace una norma (o la norma de un artículo): la cadena de normas superiores que ella misma invoca
        como fundamento (Constitución, ley autoritativa, ley que reglamenta, Decisión andina que complementa), con la
        cita literal de su encabezado; los fundamentos fuera del corpus; y qué normas nacen a su vez de ella."""
        return query_fundamento_normativo(db_path, nodo_id, profundidad=profundidad)

    @mcp.tool()
    def listar_antinomias(materia_id: str | None = None, estado: str | None = None) -> dict[str, Any]:
        """Lista conflictos normativos registrados en el grafo, filtrables por materia o estado."""
        return query_listar_antinomias(db_path, materia_id=materia_id, estado=estado)

    @mcp.tool()
    def analizar_antinomia(norma_a_id: str, norma_b_id: str, es_a_mas_especial: bool | None = None) -> dict[str, Any]:
        """Aplica heurística derrotable (competencia, lex superior, specialis, posterior) entre dos normas o artículos."""
        return query_analizar_antinomia(db_path, norma_a_id, norma_b_id, es_a_mas_especial=es_a_mas_especial)

    @mcp.tool()
    def evaluar_proyecto_ley(proyecto_id: str, fecha: str | None = None) -> dict[str, Any]:
        """Evalúa impacto normativo, alertas jerárquicas, dependencias y jurisprudencia relevante de un Proyecto de Ley."""
        return evaluate_bill(db_path, proyecto_id, fecha=fecha)

    @mcp.tool()
    def comparar_jurisdicciones(
        materia_id: str,
        jurisdicciones: list[str] | None = None,
        fecha: str | None = None,
        limite_articulos_por_jurisdiccion: int = 30,
    ) -> dict[str, Any]:
        """Compara normas, artículos y equivalencias funcionales/armonización MILA entre jurisdicciones (ej. ['pe', 'co', 'mila']). Prioriza artículos con aristas comparadas y acota la lista plana con `limite_articulos_por_jurisdiccion` (por defecto 30) para evitar respuestas gigantes."""
        return query_comparar_jurisdicciones(
            db_path,
            materia_id,
            jurisdicciones=jurisdicciones,
            fecha=fecha,
            limite_articulos_por_jurisdiccion=limite_articulos_por_jurisdiccion,
        )

    @mcp.tool()
    def wiki_obtener(slug: str) -> dict[str, Any]:
        """Página wiki completa con su estado calculado, subcapítulos, enlaces a otras wikis, backlinks (`enlazada_desde`) y alertas de vigencia."""
        from .wiki import extraer_enlaces_wiki, extraer_subcapitulos

        c = sqlite3.connect(db_path)
        c.row_factory = sqlite3.Row
        try:
            w = c.execute("SELECT * FROM wiki WHERE slug = ? OR id = ?", (slug, slug)).fetchone()
            alertas = [dict(r) for r in c.execute("SELECT * FROM wiki_alertas WHERE wiki_id = ?", (w["id"],)).fetchall()] if w else []
            enlazada_desde = []
            if w:
                try:
                    enlazada_desde = [
                        dict(r)
                        for r in c.execute(
                            "SELECT e.origen_wiki_id AS id, w2.slug, w2.titulo, e.relacion, e.nota "
                            "FROM wiki_enlaces e LEFT JOIN wiki w2 ON w2.id = e.origen_wiki_id "
                            "WHERE e.destino_wiki_id = ? ORDER BY w2.titulo",
                            (w["id"],),
                        ).fetchall()
                    ]
                except sqlite3.OperationalError:
                    enlazada_desde = []
        except sqlite3.OperationalError:
            w, alertas, enlazada_desde = None, [], []
        c.close()
        if not w:
            return {"error": f"No existe la wiki '{slug}'. Llama primero a `wiki_listar` para verificar si encaja como subcapítulo de una wiki existente antes de proponer crearla."}
        payload = json.loads(w["payload_json"] or "{}")
        cuerpo = w["contenido_md"] or ""
        return {
            "id": w["id"],
            "slug": w["slug"],
            "titulo": w["titulo"],
            "estado": w["estado"],
            "estado_calculado": w["estado_calculado"],
            "fecha_corte": w["fecha_corte"],
            "jurisdicciones": json.loads(w["jurisdicciones_json"] or "[]"),
            "materias": json.loads(w["materias_json"] or "[]"),
            "subcapitulos": payload.get("subcapitulos") or extraer_subcapitulos(cuerpo),
            "wikis_relacionadas": extraer_enlaces_wiki(cuerpo, payload.get("wikis_relacionadas"), propia_id=w["id"]),
            "enlazada_desde": enlazada_desde,
            "colaboradores": payload.get("colaboradores") or [],
            "contenido_md": cuerpo,
            "alertas": alertas,
            "observaciones_locales": store.listar(target_ids=[w["id"]]),
        }

    @mcp.tool()
    def wiki_listar(estado: str | None = None) -> dict[str, Any]:
        """Lista todas las páginas wiki con sus materias, subcapítulos actuales, enlaces cruzados y estado de vigencia. Úsala SIEMPRE antes de `wiki_preparar` para decidir si conviene añadir un subcapítulo a una wiki existente en lugar de crear una nueva."""
        from .wiki import extraer_enlaces_wiki, extraer_subcapitulos

        c = sqlite3.connect(db_path)
        c.row_factory = sqlite3.Row
        try:
            rows = c.execute(
                "SELECT id, slug, titulo, estado, estado_calculado, fecha_corte, jurisdicciones_json, materias_json, payload_json, contenido_md FROM wiki ORDER BY titulo"
            ).fetchall()
            alertas_cnt = {
                str(r[0]): int(r[1])
                for r in c.execute("SELECT wiki_id, COUNT(*) FROM wiki_alertas WHERE motivo NOT IN ('norma_sin_citar', 'jurisprudencia_sin_citar') GROUP BY wiki_id").fetchall()
            }
        except sqlite3.OperationalError:
            rows, alertas_cnt = [], {}
        c.close()
        salida = []
        for r in rows:
            if estado and r["estado_calculado"] != estado:
                continue
            payload = json.loads(r["payload_json"] or "{}")
            cuerpo = r["contenido_md"] or ""
            salida.append({
                "id": r["id"],
                "slug": r["slug"],
                "titulo": r["titulo"],
                "estado": r["estado"],
                "estado_calculado": r["estado_calculado"],
                "fecha_corte": r["fecha_corte"],
                "jurisdicciones": json.loads(r["jurisdicciones_json"] or "[]"),
                "materias": json.loads(r["materias_json"] or "[]"),
                "subcapitulos": payload.get("subcapitulos") or extraer_subcapitulos(cuerpo),
                "wikis_relacionadas": [x["id"] for x in extraer_enlaces_wiki(cuerpo, payload.get("wikis_relacionadas"), propia_id=r["id"])],
                "colaboradores": payload.get("colaboradores") or [],
                "alertas_count": alertas_cnt.get(r["id"], 0),
            })
        return {
            "total": len(salida),
            "criterio_editorial": "Una institución/régimen canónico = una wiki (`crowdfunding-pe`, `pagare-pe`, `coopac-pe`). Agrega temas específicos o comparativas como `subcapitulos` en la wiki existente y conecta wikis con `wikis_relacionadas`.",
            "wiki": salida,
        }

    @mcp.tool()
    def listar_observaciones(target_id: str, incluir_linaje: bool = True, solo_vigentes: bool = True) -> dict[str, Any]:
        """Observaciones humanas (tus notas locales primero, luego las públicas) sobre un nodo y, opcionalmente, sobre todo su linaje."""
        ids = [target_id]
        if incluir_linaje:
            c = sqlite3.connect(db_path)
            r = c.execute("SELECT linaje_id FROM articulos WHERE id = ?", (target_id,)).fetchone()
            c.close()
            if r and r[0]:
                ids.append(r[0])
        c = sqlite3.connect(db_path)
        try:
            ph = ",".join("?" * len(ids))
            sql = f"SELECT payload_json, estado_anclaje FROM observaciones WHERE (target_id IN ({ph}) OR linaje_id IN ({ph}))" + (" AND vigente = 1" if solo_vigentes else "")
            publicas = [dict(json.loads(p), estado_anclaje=e) for p, e in c.execute(sql, ids * 2).fetchall()]
        except sqlite3.OperationalError:
            publicas = []
        c.close()
        return {"locales": store.listar(target_ids=ids, linajes=ids, solo_vigentes=solo_vigentes), "publicas": publicas}

    @mcp.tool()
    def listar_revisiones_pendientes() -> dict[str, Any]:
        """Lista las revisiones en staging pendientes de confirmar para abrir un Pull Request (PR) en GitHub desde IusGraph, con resumen por tipo y comandos listos para aprobar o rechazar todo en 1 sola llamada. Úsala siempre que el usuario pida preparar, revisar o enviar un pull request."""
        pend = rev.pendientes()
        por_proceso: dict[str, int] = {}
        ids: list[str] = []
        for p in pend:
            proc = str(p.get("proceso") or "otro")
            por_proceso[proc] = por_proceso.get(proc, 0) + 1
            rid = p.get("revision_id") or p.get("id")
            if rid and p.get("estado") != "diferido":
                ids.append(rid)
        return {
            "resumen": {
                "total": len(pend),
                "por_proceso": por_proceso,
                "revision_ids": ids,
                "para_aprobar_en_un_pr": "confirmar_revisiones(todas=True, decision='aprobar', respuesta_observaciones='sin_observaciones')",
                "para_descartar_todo": "confirmar_revisiones(todas=True, decision='rechazar', respuesta_observaciones='sin_observaciones')",
            },
            "pendientes": pend,
        }

    @mcp.tool()
    def listar_propuestas(estado: str | None = None, tipo: str | None = None) -> dict[str, Any]:
        """Lista las propuestas registradas en `proposals/` (filtrables por estado o tipo)."""
        return _listar_propuestas(staging_dir, estado=estado, tipo=tipo)

    # ------------------------------------------------------------------ fuentes oficiales en vivo (no-SPIJ)
    @mcp.tool()
    def buscar_norma_externa(
        pais: str,
        tipo: str | None = None,
        numero: str | None = None,
        anio: int | None = None,
        nombre: str | None = None,
        bcn_api_key: str | None = None,
        ctx: _Ctx | None = None,
    ) -> dict[str, Any]:
        """Busca EN VIVO una norma en su fuente oficial fuera del Perú (para Perú usa el SPIJ MCP). pais: 'co' (Secretaría del Senado: Constitución, leyes, actos legislativos y algunos decretos) o 'cl' (BCN LeyChile; requiere API-KEY configurada, devuelve candidatos con id_norma). Indica tipo+numero+anio (p. ej. ley 1340 de 2009) o nombre ('constitucion', 'codigo de comercio', 'estatuto tributario'… o texto libre en Chile). SOLO LECTURA. bcn_api_key: clave personal del usuario para BCN LeyChile (solo Chile); si el usuario conectó el MCP con su URL personal (…/mcp?u=…) no hace falta; si no, pásala si la dio en sus preferencias, instrucciones del proyecto o en el chat. No se guarda; nunca la repitas en tu respuesta."""
        from . import claves_personales, fuentes_vivo
        try:
            bcn_api_key = bcn_api_key or claves_personales.clave_de(claves_personales.codigo_de_contexto(ctx))
            return fuentes_vivo.buscar_norma_externa(pais, tipo=tipo, numero=numero, anio=anio, nombre=nombre,
                                                     bcn_api_key=bcn_api_key)
        except (ValueError, fuentes_vivo.FuenteNoDisponible) as e:
            return {"error": str(e)}

    @mcp.tool()
    def obtener_norma_externa(
        pais: str,
        tipo: str | None = None,
        numero: str | None = None,
        anio: int | None = None,
        nombre: str | None = None,
        articulos: list[str] | None = None,
        incluir_texto: bool = True,
        id_norma: str | None = None,
        fecha: str | None = None,
        bcn_api_key: str | None = None,
        ctx: _Ctx | None = None,
    ) -> dict[str, Any]:
        """Trae EN VIVO el texto vigente de una norma extranjera desde su fuente oficial, segmentado por artículo, con estado (VIGENTE/DEROGADO), notas de vigencia separadas, la URL oficial y la fecha de versión que debes citar. `articulos` filtra (p. ej. ['1','24']); incluir_texto=False da solo el índice. Chile: usa id_norma (de buscar_norma_externa) y opcionalmente fecha=AAAA-MM-DD para la versión vigente a esa fecha. SOLO LECTURA: para incorporarlo al grafo usa articulo_preparar copiando el texto sin modificarlo. bcn_api_key: clave personal del usuario para BCN LeyChile (solo Chile); si el usuario conectó el MCP con su URL personal (…/mcp?u=…) no hace falta; si no, pásala si la dio en sus preferencias, instrucciones del proyecto o en el chat. No se guarda; nunca la repitas en tu respuesta."""
        from . import claves_personales, fuentes_vivo
        try:
            bcn_api_key = bcn_api_key or claves_personales.clave_de(claves_personales.codigo_de_contexto(ctx))
            return fuentes_vivo.obtener_norma_externa(pais, tipo=tipo, numero=numero, anio=anio, nombre=nombre,
                                                      articulos=articulos, incluir_texto=incluir_texto,
                                                      id_norma=id_norma, fecha=fecha, bcn_api_key=bcn_api_key)
        except (ValueError, fuentes_vivo.FuenteNoDisponible) as e:
            return {"error": str(e)}

    # ------------------------------------------------------------------ escritura (HITL)
    @mcp.tool()
    def lote_preparar(
        normas_spij: list[dict[str, Any]] | None = None,
        articulos: list[dict[str, Any]] | None = None,
        norma: dict[str, Any] | None = None,
        fuente_oficial: str | None = None,
        jurisprudencia: list[dict[str, Any]] | None = None,
        wikis: list[dict[str, Any]] | None = None,
        observaciones: list[dict[str, Any]] | None = None,
        relaciones: dict[str, Any] | None = None,
        aristas: list[dict[str, Any]] | None = None,
        antinomias: list[dict[str, Any]] | None = None,
        propuesto_por: str = "agente-mcp",
    ) -> dict[str, Any]:
        """RECOMENDADO para ahorrar cuota de llamadas MCP: prepara en UNA sola llamada cualquier combinación de `normas_spij` (lista de args de `solicitar_norma_spij`), `articulos` (lista para `articulos_preparar`), `jurisprudencia` (lista para `jurisprudencia_preparar`), `wikis` (lista para `wiki_preparar`), `observaciones`, `relaciones` ({candidatas, reclasificaciones, supresiones}), `aristas` y `antinomias`. Deja todo listo en staging para abrir 1 solo PR con `confirmar_revisiones(todas=True)`."""
        return herramientas.lote_preparar(
            db_path, rev, normas_spij=normas_spij, articulos=articulos, norma=norma, fuente_oficial=fuente_oficial,
            jurisprudencia=jurisprudencia, wikis=wikis, observaciones=observaciones, relaciones=relaciones,
            aristas=aristas, antinomias=antinomias, propuesto_por=propuesto_por,
        )

    @mcp.tool()
    def wiki_preparar(
        slug: str,
        titulo: str | None = None,
        consulta: str | None = None,
        materias: list[str] | None = None,
        articulos_ids: list[str] | None = None,
        jurisdicciones: list[str] | None = None,
        fecha_corte: str | None = None,
        sintesis: dict[str, str] | None = None,
        subcapitulos: list[dict[str, Any]] | None = None,
        wikis_relacionadas: list[Any] | None = None,
        alias_consulta: list[str] | None = None,
        colaborador: dict[str, str] | str | None = None,
        citas: list[dict[str, str]] | None = None,
    ) -> dict[str, Any]:
        """OPT-IN (enciclopedia jurídica): crea o actualiza una página wiki canónica por institución o régimen (ej. `crowdfunding-pe`, `pagare-pe`, `coopac-pe`). Llama primero a `wiki_listar` para verificar si el tema corresponde a un subcapítulo dentro de una wiki existente en lugar de crear una página nueva o comparativa tipo memo (`x-vs-y`).
        - `sintesis`: `{'sintesis': md}` (resumen general enciclopédico).
        - `subcapitulos`: lista `[{'id': 'slug-cap', 'titulo': 'Título limpio', 'contenido_md': md}]` para temas específicos o comparativas (se colocan justo tras la Síntesis y se conservan los previos al actualizar).
        - `wikis_relacionadas`: lista de slugs o dicts `[{'id': 'wiki/otra-pe', 'relacion': 'relacionada|subtema|marco_general|contrasta_con|complementa', 'nota': '...'}]` (además se detectan automáticamente enlaces `[[wiki/slug|Título]]` o `` `wiki/slug` `` en el texto).
        - `colaborador` (opcional): atribución del colaborador/a en formato texto (`'Ana Pérez (@anaperez)'`) o dict (`{'nombre': 'Ana Pérez', 'github': 'anaperez', 'url': 'https://...', 'rol': 'Abogada'}`). Se acumula sin borrar colaboradores previos.
        - `citas` (obligatorio si el texto cita artículos): `[{'articulo_id': '...', 'frase': '...'}]`, con una frase copiada tal cual del artículo que diga lo que afirmas. Si la frase no está en el artículo, la página se rechaza.
        - Citas literales: bloque `> [!cita] <articulo_id>` con texto EXACTO. Sin jerga interna ('PR #…', 'Norma A/B'). Devuelve `revision_id` para `confirmar_revisiones`."""
        return herramientas.wiki_preparar(
            db_path, rev, slug=slug, titulo=titulo, consulta=consulta, materias=materias,
            articulos_ids=articulos_ids, jurisdicciones=jurisdicciones, fecha_corte=fecha_corte,
            sintesis=sintesis, subcapitulos=subcapitulos, wikis_relacionadas=wikis_relacionadas,
            alias_consulta=alias_consulta, colaborador=colaborador, citas=citas,
        )

    @mcp.tool()
    def relaciones_preparar(
        candidatas: list[dict[str, Any]] | None = None,
        reclasificaciones: list[dict[str, Any]] | None = None,
        supresiones: list[dict[str, Any]] | None = None,
        destino: str = "proposals",
        propuesto_por: str = "agente-mcp",
    ) -> dict[str, Any]:
        """EN LOTE (envía TODAS las candidatas, reclasificaciones y supresiones juntas en UNA sola llamada para ahorrar cuota): tu análisis de relaciones entre artículos. candidatas=[{origen_id, destino_id, tipo, ancla_texto?, ancla_en: origen|destino|ninguna, justificacion, subtipo?, fuerza?}] (se admiten relaciones implícitas con ancla_en='ninguna'); reclasificaciones=[{arista_id, tipo, invertir?, justificacion}] corrige al parser; supresiones=[{arista_id, motivo}] elimina falsos positivos. Si citas texto, debe ser literal (se verifica)."""
        return herramientas.relaciones_preparar(db_path, rev, candidatas=candidatas, reclasificaciones=reclasificaciones,
                                                supresiones=supresiones, destino=destino, propuesto_por=propuesto_por)

    @mcp.tool()
    def articulo_preparar(
        articulo_id: str,
        norma_id: str,
        numero_articulo: str,
        titulo_articulo: str,
        vigente_desde: str,
        contenido_md: str,
        materias: list[str],
        fuente_oficial: str,
        propuesto_por: str = "agente-mcp",
        vigente_hasta: str | None = None,
        estado: str = "VIGENTE",
        id_fuente: str | None = None,
        justificacion: str = "",
        linaje_id: str | None = None,
        origen_texto: str = "agente_mcp",
    ) -> dict[str, Any]:
        """Propone UN artículo o versión bitemporal. Para 2+ artículos usa `articulos_preparar` (en lote, 1 sola revisión y 1 solo PR). Para una norma peruana completa del SPIJ usa `solicitar_norma_spij` (sin copiar artículos por tokens). Requiere confirmar_revision."""
        return herramientas.articulo_preparar(
            db_path, rev, articulo_id=articulo_id, norma_id=norma_id, numero_articulo=numero_articulo, titulo_articulo=titulo_articulo,
            vigente_desde=vigente_desde, contenido_md=contenido_md, materias=materias, fuente_oficial=fuente_oficial, propuesto_por=propuesto_por,
            vigente_hasta=vigente_hasta, estado=estado, id_fuente=id_fuente, justificacion=justificacion, linaje_id=linaje_id, origen_texto=origen_texto)

    @mcp.tool()
    def articulos_preparar(
        articulos: list[dict[str, Any]],
        norma: dict[str, Any] | None = None,
        fuente_oficial: str | None = None,
        propuesto_por: str = "agente-mcp",
    ) -> dict[str, Any]:
        """RECOMENDADO para 2 a 60 artículos (y opcionalmente su ficha `norma`): valida todo el lote y crea UNA sola revisión HITL que se envía como UN solo PR (evita saturar el conector y GitHub). Cada elemento de `articulos` acepta los mismos campos que `articulo_preparar`. Si es una norma peruana completa del SPIJ, prefiere `solicitar_norma_spij`."""
        return herramientas.articulos_preparar(
            db_path, rev, articulos=articulos, norma=norma, fuente_oficial=fuente_oficial, propuesto_por=propuesto_por
        )

    @mcp.tool()
    def solicitar_norma_spij(
        norma_id: str,
        titulo: str,
        tipo_dispositivo: str,
        spij_id: str,
        vigente_desde: str,
        materias: list[str],
        fuente_oficial: str = "SPIJ",
        tuo_de: str | None = None,
        marcador_cuerpo: str | None = None,
        justificacion: str = "",
        propuesto_por: str = "agente-mcp",
    ) -> dict[str, Any]:
        """RECOMENDADO para incorporar una norma peruana completa desde el SPIJ sin copiar decenas de artículos en el chat: envía solo el `spij_id` ('H…') y metadatos en 1 revisión ligera; el motor determinista local la consolida completa con todas sus versiones. Requiere confirmar_revision."""
        return herramientas.solicitar_norma_spij(
            db_path, rev, norma_id=norma_id, titulo=titulo, tipo_dispositivo=tipo_dispositivo, spij_id=spij_id,
            vigente_desde=vigente_desde, materias=materias, fuente_oficial=fuente_oficial, tuo_de=tuo_de,
            marcador_cuerpo=marcador_cuerpo, justificacion=justificacion, propuesto_por=propuesto_por,
        )

    @mcp.tool()
    def jurisprudencia_preparar(
        jurisprudencia_id: str,
        organo: str,
        expediente: str,
        fecha_resolucion: str,
        materias: list[str],
        ratio_decidendi_resumen: str,
        contenido_md: str,
        fuente_oficial: str,
        organo_codigo: str | None = None,
        tipo_pronunciamiento: str = "sentencia",
        fuerza_vinculante: str = "criterio_relevante",
        es_precedente_vinculante: bool = False,
        doctrina_jurisprudencial: bool = False,
        efecto: str = "INTERPRETA",
        articulos_vinculados: list[str] | None = None,
        citas_articulos: list[dict[str, Any]] | None = None,
        id_fuente: str | None = None,
        propuesto_por: str = "agente-mcp",
    ) -> dict[str, Any]:
        """Propone una sentencia o resolución jurisprudencial vinculada por linaje (`citas_articulos`) y/o `articulos_vinculados`. Valida que no haya anacronismos contra la fecha de resolución. Requiere confirmar_revision."""
        return herramientas.jurisprudencia_preparar(
            db_path, rev, jurisprudencia_id=jurisprudencia_id, organo=organo, expediente=expediente,
            fecha_resolucion=fecha_resolucion, materias=materias, ratio_decidendi_resumen=ratio_decidendi_resumen,
            contenido_md=contenido_md, fuente_oficial=fuente_oficial, organo_codigo=organo_codigo,
            tipo_pronunciamiento=tipo_pronunciamiento, fuerza_vinculante=fuerza_vinculante,
            es_precedente_vinculante=es_precedente_vinculante, doctrina_jurisprudencial=doctrina_jurisprudencial,
            efecto=efecto, articulos_vinculados=articulos_vinculados, citas_articulos=citas_articulos,
            id_fuente=id_fuente, propuesto_por=propuesto_por,
        )

    @mcp.tool()
    def arista_preparar(
        arista_id: str,
        origen_id: str,
        destino_id: str,
        tipo: str,
        justificacion: str,
        fuente_oficial: str,
        propuesto_por: str = "agente-mcp",
        ancla_texto: str | None = None,
        ancla_en: str | None = None,
        vigencia_historica: bool = False,
    ) -> dict[str, Any]:
        """Propone una relación jurídica (MODIFICA, REGLAMENTA, EQUIVALENTE_FUNCIONAL, EXCEPCIONA…). Si un extremo ya no rige, te pedirá aclarar si es histórica. Requiere confirmar_revision."""
        return herramientas.arista_preparar(db_path, rev, arista_id=arista_id, origen_id=origen_id, destino_id=destino_id, tipo=tipo,
                                            justificacion=justificacion, fuente_oficial=fuente_oficial, propuesto_por=propuesto_por,
                                            ancla_texto=ancla_texto, ancla_en=ancla_en, vigencia_historica=vigencia_historica)

    @mcp.tool()
    def antinomia_preparar(
        antinomia_id: str,
        titulo: str,
        norma_a_id: str,
        norma_b_id: str,
        tipo_antinomia: str,
        criterios_aplicables: list[str],
        materias: list[str],
        analisis_md: str,
        fuente_oficial: str,
        prevalece_id: str | None = None,
        estado: str = "en_debate",
        propuesto_por: str = "agente-mcp",
    ) -> dict[str, Any]:
        """Propone una antinomia. Debe citar versiones VIGENTES y nombrar cada norma por su nombre real. Requiere confirmar_revision."""
        return herramientas.antinomia_preparar(db_path, rev, antinomia_id=antinomia_id, titulo=titulo, norma_a_id=norma_a_id, norma_b_id=norma_b_id,
                                               tipo_antinomia=tipo_antinomia, criterios_aplicables=criterios_aplicables, materias=materias,
                                               analisis_md=analisis_md, fuente_oficial=fuente_oficial, prevalece_id=prevalece_id, estado=estado,
                                               propuesto_por=propuesto_por)

    @mcp.tool()
    def observacion_preparar(
        target_id: str,
        tipo: str,
        texto_usuario: str,
        visibilidad: str = "local",
        fragmento: str | None = None,
        ambito_desde: str | None = None,
        ambito_hasta: str | None = None,
        fuentes: list[str] | None = None,
        etiquetas: list[str] | None = None,
        accion_solicitada: dict[str, Any] | None = None,
        resumen_llm: str | None = None,
    ) -> dict[str, Any]:
        """Registra una observación humana (practica_regulatoria, critica_doctrinal, alerta_vigencia, correccion_grafo, nota_personal, advertencia_aplicacion) sobre cualquier nodo. `texto_usuario` = palabras LITERALES del usuario. Local (privada) por defecto. Requiere confirmar_revision."""
        return herramientas.observacion_preparar(db_path, rev, target_id=target_id, tipo=tipo, texto_usuario=texto_usuario, visibilidad=visibilidad,
                                                 fragmento=fragmento, ambito_desde=ambito_desde, ambito_hasta=ambito_hasta, fuentes=fuentes,
                                                 etiquetas=etiquetas, accion_solicitada=accion_solicitada, resumen_llm=resumen_llm)

    @mcp.tool()
    def observacion_publicar_preparar(obs_id: str) -> dict[str, Any]:
        """Prepara la publicación de una observación local como propuesta comunitaria (proposals/ → PR), con chequeo de datos confidenciales."""
        return herramientas.observacion_publicar_preparar(db_path, rev, obs_id=obs_id)

    @mcp.tool()
    async def confirmar_revision(
        revision_id: str,
        decision: str,
        respuesta_observaciones: str,
        observaciones: list[dict[str, Any]] | None = None,
        cambios_solicitados: str | None = None,
        revisor: str | None = None,
        atribucion: dict[str, str] | str | None = None,
    ) -> dict[str, Any]:
        """Confirma UNA revisión preparada. Si hay 2+ revisiones pendientes, usa SIEMPRE `confirmar_revisiones` para agruparlas en 1 solo pull request y evitar desconexiones. `atribucion` (opcional): reconocimiento del colaborador/a en el PR, propuestas y páginas wiki tocadas (texto `'Ana Pérez (@anaperez)'` o dict `{'nombre': '...', 'github': '...', 'url': '...', 'rol': '...'}`)."""
        import anyio

        return await anyio.to_thread.run_sync(
            lambda: rev.confirmar(
                revision_id, decision, respuesta_observaciones, observaciones=observaciones,
                cambios_solicitados=cambios_solicitados, revisor=revisor, atribucion=atribucion,
            )
        )

    @mcp.tool()
    async def confirmar_revisiones(
        revision_ids: list[str] | None = None,
        decision: str = "aprobar",
        respuesta_observaciones: str = "sin_observaciones",
        observaciones: list[dict[str, Any]] | None = None,
        cambios_solicitados: str | None = None,
        revisor: str | None = None,
        atribucion: dict[str, str] | str | None = None,
        todas: bool = False,
    ) -> dict[str, Any]:
        """RECOMENDADO cuando hay varias revisiones pendientes: confirma todas juntas (pasa `revision_ids=[...]` o `todas=True`) y las envía en UN SOLO pull request agrupado en GitHub, evitando timeouts y desconexiones del conector. `atribucion` (opcional): reconocimiento del colaborador/a en el PR, propuestas y páginas wiki tocadas (texto `'Ana Pérez (@anaperez)'` o dict `{'nombre': '...', 'github': '...', 'url': '...', 'rol': '...'}`)."""
        import anyio

        return await anyio.to_thread.run_sync(
            lambda: rev.confirmar_lote(
                revision_ids, decision, respuesta_observaciones, observaciones=observaciones,
                cambios_solicitados=cambios_solicitados, revisor=revisor, atribucion=atribucion, todas=todas,
            )
        )

    return mcp
