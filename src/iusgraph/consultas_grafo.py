"""Consultas sobre la base: búsqueda FTS5, versiones por fecha, jerarquía, antinomias e inventario."""

from __future__ import annotations

import json
import re
import sqlite3
from collections import deque
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any

from .fundamentos import cadena_de_fundamento
from .jurisdicciones import obtener as obtener_jurisdiccion
from .models import infer_jurisdiccion, is_active_at_date, nivel_normativo, resolver_antinomia_heuristica, separar_notas_editoriales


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
    import re as _re

    # Aceptar formato carpeta 'pe-ley-29733' o 'pe-res-sbs-789-2018'
    cand_slash = ref_low.replace("-", "/")
    todas = [json.loads(r[0]) for r in cur.execute("SELECT payload_json FROM normas ORDER BY id").fetchall()]
    for n in todas:
        nid = str(n["id"])
        if nid.replace("/", "-") == ref_low or nid.lower() == cand_slash:
            return nid, []
    # «cl/dfl/1-2003» nombra un país y un tipo: si no está, no vale la norma de otro país que tenga el mismo número
    partes = _re.split(r"[/-]", ref_low, maxsplit=1)
    if len(partes) == 2 and obtener_jurisdiccion(partes[0]):
        todas = [n for n in todas if str(n["id"]).split("/")[0] == partes[0]]
        tipo = ref_low.split("/")[1] if "/" in ref_low else ""
        if any(str(n["id"]).split("/")[1] == tipo for n in todas):
            todas = [n for n in todas if str(n["id"]).split("/")[1] == tipo]
    # Match por número exacto o sufijo del ID (p. ej. "29733", "789-2018", "016-2024-jus", "Ley 29733")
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
