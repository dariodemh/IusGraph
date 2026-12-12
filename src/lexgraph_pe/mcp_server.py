"""Servidor MCP y capa de consultas (FTS5 + bitemporalidad + jerarquía) para LexGraph-PE."""

from __future__ import annotations

import json
import sqlite3
from collections import deque
from pathlib import Path
from typing import Any

from .bill_evaluator import evaluate_bill
from .models import infer_jurisdiccion, is_active_at_date, resolver_antinomia_heuristica
from .proposals import (
    listar_propuestas as _listar_propuestas,
    proponer_antinomia as _proponer_antinomia,
    proponer_arista as _proponer_arista,
    proponer_articulo as _proponer_articulo,
)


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
        if (set(n.get("materias", [])) & target_materias)
        and _matches_jur(n)
        and is_active_at_date(n.get("vigente_desde"), n.get("vigente_hasta"), fecha)
    ]
    articulos = [
        a
        for (raw,) in cur.execute("SELECT payload_json FROM articulos").fetchall()
        for a in [json.loads(raw)]
        if (set(a.get("materias", [])) & target_materias)
        and _matches_jur(a)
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

    def _safe_fts_query(raw: str) -> str:
        tokens = [t.strip('"') for t in raw.strip().split() if t.strip()]
        if not tokens:
            return '""'
        return " ".join(f'"{t}"' for t in tokens)

    def _matches_jur(rec: dict[str, Any]) -> bool:
        if not jurisdiccion:
            return True
        rec_jur = rec.get("jurisdiccion") or infer_jurisdiccion(rec.get("id"))
        return rec_jur == jurisdiccion

    fts_q = _safe_fts_query(consulta)

    if tipo in ("todos", "articulos"):
        rows = cur.execute(
            """
            SELECT a.payload_json, snippet(articulos_fts, 4, '[', ']', '...', 18), bm25(articulos_fts)
            FROM articulos_fts
            JOIN articulos a ON a.id = articulos_fts.id
            WHERE articulos_fts MATCH ?
            ORDER BY bm25(articulos_fts)
            LIMIT ?
            """,
            (fts_q, limite * 5),
        ).fetchall()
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
        rows = cur.execute(
            """
            SELECT n.payload_json, snippet(normas_fts, 4, '[', ']', '...', 18), bm25(normas_fts)
            FROM normas_fts
            JOIN normas n ON n.id = normas_fts.id
            WHERE normas_fts MATCH ?
            ORDER BY bm25(normas_fts)
            LIMIT ?
            """,
            (fts_q, limite * 5),
        ).fetchall()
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
        rows = cur.execute(
            """
            SELECT j.payload_json, snippet(jurisprudencia_fts, 3, '[', ']', '...', 18), bm25(jurisprudencia_fts)
            FROM jurisprudencia_fts
            JOIN jurisprudencia j ON j.id = jurisprudencia_fts.id
            WHERE jurisprudencia_fts MATCH ?
            ORDER BY bm25(jurisprudencia_fts)
            LIMIT ?
            """,
            (fts_q, limite * 3),
        ).fetchall()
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
        "resultados": resultados,
    }


def query_contexto_articulo(
    db_path: Path,
    articulo_id: str | None = None,
    norma_id: str | None = None,
    numero_articulo: str | None = None,
    fecha: str | None = None,
) -> dict[str, Any]:
    """Obtiene la versión vigente de un artículo (por ID o por norma + número + fecha) y su contexto completo."""
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()

    art: dict[str, Any] | None = None
    versiones: list[dict[str, Any]] = []

    if articulo_id:
        row = cur.execute("SELECT payload_json FROM articulos WHERE id = ?", (articulo_id,)).fetchone()
        if not row:
            conn.close()
            return {"error": f"Artículo no encontrado: {articulo_id}"}
        art = json.loads(row[0])
        # Si se pasó fecha y el artículo específico no estaba vigente en esa fecha, buscar la versión vigente
        norma_id = art.get("norma_id")
        numero_articulo = str(art.get("numero_articulo", ""))
        v_rows = cur.execute(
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
                conn.close()
                return {
                    "error": f"No existe versión vigente de {norma_id} art. {numero_articulo} en la fecha {fecha}.",
                    "versiones_disponibles": [
                        {"id": v["id"], "vigente_desde": v.get("vigente_desde"), "vigente_hasta": v.get("vigente_hasta")}
                        for v in versiones
                    ],
                }
    elif norma_id and numero_articulo:
        v_rows = cur.execute(
            "SELECT payload_json FROM articulos WHERE norma_id = ? AND numero_articulo = ? ORDER BY vigente_desde ASC",
            (norma_id, str(numero_articulo)),
        ).fetchall()
        versiones = [json.loads(r[0]) for r in v_rows]
        if not versiones:
            conn.close()
            return {"error": f"No se encontró el artículo {numero_articulo} en {norma_id}."}
        if fecha:
            vigentes = [
                v for v in versiones if is_active_at_date(v.get("vigente_desde"), v.get("vigente_hasta"), fecha)
            ]
            if not vigentes:
                conn.close()
                return {
                    "error": f"No existe versión vigente de {norma_id} art. {numero_articulo} en la fecha {fecha}.",
                    "versiones_disponibles": [
                        {"id": v["id"], "vigente_desde": v.get("vigente_desde"), "vigente_hasta": v.get("vigente_hasta")}
                        for v in versiones
                    ],
                }
            art = vigentes[-1]
        else:
            art = versiones[-1]
    else:
        conn.close()
        return {"error": "Debes proporcionar 'articulo_id' o el par ('norma_id', 'numero_articulo')."}

    resolved_id = art["id"]
    norma_row = cur.execute("SELECT payload_json FROM normas WHERE id = ?", (art["norma_id"],)).fetchone()
    aristas = [
        json.loads(r[0])
        for r in cur.execute(
            "SELECT payload_json FROM aristas WHERE origen_id = ? OR destino_id = ?",
            (resolved_id, resolved_id),
        ).fetchall()
    ]
    antinomias = [
        json.loads(r[0])
        for r in cur.execute(
            "SELECT payload_json FROM antinomias WHERE norma_a_id = ? OR norma_b_id = ?",
            (resolved_id, resolved_id),
        ).fetchall()
    ]
    jur = [
        json.loads(r[0])
        for r in cur.execute("SELECT payload_json FROM jurisprudencia").fetchall()
        if resolved_id in json.loads(r[0]).get("articulos_vinculados", [])
    ]
    conn.close()
    return {
        "fecha_consulta": fecha,
        "articulo": art,
        "versiones_historicas": [
            {
                "id": v["id"],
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
    }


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

    conn.close()
    piramide = sorted(
        nodos.values(),
        key=lambda x: (x.get("rango_jerarquico") if x.get("rango_jerarquico") is not None else 99, x["id"]),
    )
    return {
        "nodo_raiz": nodo_id,
        "piramide_ordenada": piramide,
        "relaciones": list(aristas_vistas.values()),
    }


def query_listar_antinomias(
    db_path: Path,
    materia_id: str | None = None,
    estado: str | None = None,
) -> dict[str, Any]:
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    target_materias = _expand_materia_ids(cur, materia_id, incluir_submaterias=True) if materia_id else None
    rows = [json.loads(r[0]) for r in cur.execute("SELECT payload_json FROM antinomias").fetchall()]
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
        "filtros": {"materia_id": materia_id, "estado": estado},
        "antinomias": filtradas,
    }


def query_analizar_antinomia(
    db_path: Path,
    norma_a_id: str,
    norma_b_id: str,
    es_a_mas_especial: bool | None = None,
) -> dict[str, Any]:
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()

    registradas = [
        json.loads(r[0])
        for r in cur.execute(
            """
            SELECT payload_json FROM antinomias
            WHERE (norma_a_id = ? AND norma_b_id = ?) OR (norma_a_id = ? AND norma_b_id = ?)
            """,
            (norma_a_id, norma_b_id, norma_b_id, norma_a_id),
        ).fetchall()
    ]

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
) -> dict[str, Any]:
    """Compara normas, artículos y aristas comparadas (EQUIVALENTE_FUNCIONAL/ARMONIZA_CON/IMPLEMENTA_ACUERDO) entre jurisdicciones."""
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    target_materias = _expand_materia_ids(cur, materia_id, incluir_submaterias=True)
    jur_filter = set(jurisdicciones) if jurisdicciones else None

    por_jurisdiccion: dict[str, dict[str, list[dict[str, Any]]]] = {}
    node_ids: set[str] = set()

    for (raw,) in cur.execute("SELECT payload_json FROM normas").fetchall():
        n = json.loads(raw)
        if not (set(n.get("materias", [])) & target_materias):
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

    for (raw,) in cur.execute("SELECT payload_json FROM articulos").fetchall():
        a = json.loads(raw)
        if not (set(a.get("materias", [])) & target_materias):
            continue
        if not is_active_at_date(a.get("vigente_desde"), a.get("vigente_hasta"), fecha):
            continue
        jur = a.get("jurisdiccion") or infer_jurisdiccion(a["id"])
        if jur_filter and jur not in jur_filter:
            continue
        node_ids.add(a["id"])
        por_jurisdiccion.setdefault(jur, {"normas": [], "articulos": []})["articulos"].append(
            {
                "id": a["id"],
                "norma_id": a.get("norma_id"),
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
    return {
        "materia_id": materia_id,
        "fecha": fecha,
        "jurisdicciones_incluidas": sorted(por_jurisdiccion.keys()),
        "por_jurisdiccion": por_jurisdiccion,
        "aristas_comparadas": aristas_comparadas,
    }


def create_mcp_server(db_path: Path, proposals_dir: Path | None = None):
    try:
        from mcp.server.mcpserver import MCPServer as _ServerClass
    except ImportError:
        try:
            from mcp.server.fastmcp import FastMCP as _ServerClass  # type: ignore
        except ImportError as exc:
            raise RuntimeError(
                "Instala la dependencia opcional MCP con: pip install -e '.[mcp]'"
            ) from exc

    staging_dir = proposals_dir if proposals_dir is not None else Path("proposals")
    mcp = _ServerClass("lexgraph")

    @mcp.tool()
    def buscar_por_materia(
        materia_id: str,
        incluir_submaterias: bool = True,
        fecha: str | None = None,
        jurisdiccion: str | None = None,
    ) -> dict[str, Any]:
        """Devuelve normas, artículos y jurisprudencia clasificados bajo una materia (filtrable por fecha y jurisdicción, ej. 'pe', 'co', 'mila')."""
        return query_buscar_por_materia(
            db_path,
            materia_id,
            incluir_submaterias=incluir_submaterias,
            fecha=fecha,
            jurisdiccion=jurisdiccion,
        )

    @mcp.tool()
    def buscar_texto(
        consulta: str,
        tipo: str = "todos",
        fecha: str | None = None,
        limite: int = 10,
        jurisdiccion: str | None = None,
    ) -> dict[str, Any]:
        """Búsqueda de texto completo (SQLite FTS5) en artículos, normas y jurisprudencia con filtros bitemporal y de jurisdicción opcionales."""
        return query_buscar_texto(
            db_path,
            consulta,
            tipo=tipo,
            fecha=fecha,
            limite=limite,
            jurisdiccion=jurisdiccion,
        )

    @mcp.tool()
    def obtener_contexto_articulo(
        articulo_id: str | None = None,
        norma_id: str | None = None,
        numero_articulo: str | None = None,
        fecha: str | None = None,
    ) -> dict[str, Any]:
        """Devuelve un artículo (vigente a `fecha` si se indica) con sus versiones históricas, norma padre, aristas, antinomias y jurisprudencia."""
        return query_contexto_articulo(
            db_path,
            articulo_id=articulo_id,
            norma_id=norma_id,
            numero_articulo=numero_articulo,
            fecha=fecha,
        )

    @mcp.tool()
    def trazar_jerarquia(nodo_id: str, profundidad: int = 4) -> dict[str, Any]:
        """Reconstruye la cadena normativa alrededor de una norma o artículo según la pirámide jurídica peruana."""
        return query_trazar_jerarquia(db_path, nodo_id, profundidad=profundidad)

    @mcp.tool()
    def listar_antinomias(
        materia_id: str | None = None,
        estado: str | None = None,
    ) -> dict[str, Any]:
        """Lista conflictos normativos registrados en el grafo, filtrables por materia o estado."""
        return query_listar_antinomias(db_path, materia_id=materia_id, estado=estado)

    @mcp.tool()
    def analizar_antinomia(
        norma_a_id: str,
        norma_b_id: str,
        es_a_mas_especial: bool | None = None,
    ) -> dict[str, Any]:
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
    ) -> dict[str, Any]:
        """Compara normas, artículos y equivalencias funcionales/armonización MILA entre jurisdicciones (ej. ['pe', 'co', 'mila'])."""
        return query_comparar_jurisdicciones(
            db_path,
            materia_id,
            jurisdicciones=jurisdicciones,
            fecha=fecha,
        )

    @mcp.tool()
    def proponer_articulo(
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
    ) -> dict[str, Any]:
        """Propone un artículo nuevo o versión bitemporal (se valida y guarda en staging `proposals/` para revisión humana/PR, sin alterar `vault/` directamente)."""
        return _proponer_articulo(
            db_path,
            staging_dir,
            articulo_id=articulo_id,
            norma_id=norma_id,
            numero_articulo=numero_articulo,
            titulo_articulo=titulo_articulo,
            vigente_desde=vigente_desde,
            contenido_md=contenido_md,
            materias=materias,
            fuente_oficial=fuente_oficial,
            propuesto_por=propuesto_por,
            vigente_hasta=vigente_hasta,
            estado=estado,
            id_fuente=id_fuente,
            justificacion=justificacion,
        )

    @mcp.tool()
    def proponer_arista(
        arista_id: str,
        origen_id: str,
        destino_id: str,
        tipo: str,
        justificacion: str,
        fuente_oficial: str,
        propuesto_por: str = "agente-mcp",
    ) -> dict[str, Any]:
        """Propone una relación jurídica (ej. MODIFICA, REGLAMENTA, EQUIVALENTE_FUNCIONAL, ARMONIZA_CON) en staging `proposals/` con nivel_confianza='llm'."""
        return _proponer_arista(
            db_path,
            staging_dir,
            arista_id=arista_id,
            origen_id=origen_id,
            destino_id=destino_id,
            tipo=tipo,
            justificacion=justificacion,
            fuente_oficial=fuente_oficial,
            propuesto_por=propuesto_por,
        )

    @mcp.tool()
    def proponer_antinomia(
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
        """Propone una nueva antinomia para revisión humana en `proposals/` (nivel_confianza='llm')."""
        return _proponer_antinomia(
            db_path,
            staging_dir,
            antinomia_id=antinomia_id,
            titulo=titulo,
            norma_a_id=norma_a_id,
            norma_b_id=norma_b_id,
            tipo_antinomia=tipo_antinomia,
            criterios_aplicables=criterios_aplicables,
            materias=materias,
            analisis_md=analisis_md,
            fuente_oficial=fuente_oficial,
            prevalece_id=prevalece_id,
            estado=estado,
            propuesto_por=propuesto_por,
        )

    @mcp.tool()
    def listar_propuestas(
        estado: str | None = None,
        tipo: str | None = None,
    ) -> dict[str, Any]:
        """Lista las propuestas de agentes registradas en `proposals/` (filtrables por estado o tipo)."""
        return _listar_propuestas(staging_dir, estado=estado, tipo=tipo)

    return mcp
