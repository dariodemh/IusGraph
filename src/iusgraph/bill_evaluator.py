"""Evaluador de impacto normativo y técnica legislativa para Proyectos de Ley."""

from __future__ import annotations

import json
import sqlite3
from collections import deque
from pathlib import Path
from typing import Any

from .models import is_active_at_date


def _resolve_node_rank(cur: sqlite3.Cursor, node_id: str) -> int | None:
    row = cur.execute("SELECT rango_jerarquico FROM normas WHERE id = ?", (node_id,)).fetchone()
    if row and row[0] is not None:
        return int(row[0])
    art = cur.execute("SELECT norma_id FROM articulos WHERE id = ?", (node_id,)).fetchone()
    if art and art[0]:
        nrow = cur.execute("SELECT rango_jerarquico FROM normas WHERE id = ?", (art[0],)).fetchone()
        if nrow and nrow[0] is not None:
            return int(nrow[0])
    return None


def evaluate_bill_payload(
    db_path: Path,
    pl: dict[str, Any],
    fecha: str | None = None,
) -> dict[str, Any]:
    """Evalúa un diccionario de Proyecto de Ley contra la base compilada (bitemporal)."""
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()

    objetivos: list[str] = list(pl.get("articulos_objetivo", []))
    operaciones: list[dict[str, Any]] = list(pl.get("operaciones", []))
    for op in operaciones:
        obj = op.get("objetivo_id")
        if obj and obj not in objetivos:
            objetivos.append(obj)

    rango_propuesto = int(pl.get("rango_propuesto", 2))

    alertas: list[dict[str, str]] = []
    alertas_seen: set[tuple[str, str]] = set()
    dependencias: list[dict[str, Any]] = []
    dep_seen: set[str] = set()
    jurisprudencia_relevante: list[dict[str, Any]] = []
    jur_seen: set[str] = set()
    antinomias_relacionadas: list[dict[str, Any]] = []
    ant_seen: set[str] = set()

    def _add_alerta(severidad: str, tipo: str, detalle: str) -> None:
        key = (tipo, detalle)
        if key not in alertas_seen:
            alertas_seen.add(key)
            alertas.append({"severidad": severidad, "tipo": tipo, "detalle": detalle})

    all_jur = [json.loads(r[0]) for r in cur.execute("SELECT payload_json FROM jurisprudencia").fetchall()]

    for obj_id in objetivos:
        # 0. Verificar vigencia bitemporal y jerarquía del objetivo directo
        art_row = cur.execute(
            "SELECT norma_id, vigente_desde, vigente_hasta, estado FROM articulos WHERE id = ?",
            (obj_id,),
        ).fetchone()
        parent_norma_id = art_row[0] if art_row else None
        if art_row and not fecha and str(art_row[3] or "").upper() in {"SUSTITUIDO", "DEROGADO", "INCONSTITUCIONAL"}:
            _add_alerta(
                "ALTA",
                "OBJETIVO_SUSTITUIDO",
                f"El objetivo {obj_id} es una versión {str(art_row[3]).lower()} (vigente hasta {art_row[2]}); "
                "el proyecto debe dirigirse a la versión vigente de la disposición.",
            )
        if art_row and fecha and not is_active_at_date(art_row[1], art_row[2], fecha):
            _add_alerta(
                "ALTA",
                "OBJETIVO_NO_VIGENTE",
                f"El objetivo {obj_id} no se encuentra vigente en la fecha evaluada ({fecha}); revisar versión actualizada.",
            )

        target_rank = _resolve_node_rank(cur, obj_id)
        if target_rank is not None and rango_propuesto > target_rank:
            _add_alerta(
                "ALTA",
                "COLISION_JERARQUICA",
                (
                    f"El proyecto (rango {rango_propuesto}) pretende incidir sobre {obj_id} "
                    f"(rango {target_rank}), vulnerando el principio de jerarquía normativa (lex superior)."
                ),
            )

        # 1. Recorrido BFS de aristas (hasta 2 saltos) para capturar dependencias transitivas
        queue: deque[tuple[str, int]] = deque([(obj_id, 0)])
        if parent_norma_id:
            queue.append((parent_norma_id, 0))
        visited_nodes: set[str] = {obj_id}
        if parent_norma_id:
            visited_nodes.add(parent_norma_id)

        while queue:
            current_id, depth = queue.popleft()
            if depth >= 2:
                continue
            aristas = cur.execute(
                "SELECT id, origen_id, destino_id, tipo, justificacion FROM aristas WHERE origen_id = ? OR destino_id = ?",
                (current_id, current_id),
            ).fetchall()
            for ar_id, origen, destino, tipo, just in aristas:
                if ar_id not in dep_seen:
                    dep_seen.add(ar_id)
                    dependencias.append(
                        {
                            "arista_id": ar_id,
                            "origen": origen,
                            "destino": destino,
                            "tipo": tipo,
                            "salto": depth + 1,
                            "justificacion": just,
                        }
                    )
                if destino.startswith("pe/const/") and rango_propuesto > 1:
                    _add_alerta(
                        "ALTA",
                        "RIESGO_CONSTITUCIONAL",
                        (
                            f"El objetivo {obj_id} se vincula ('{tipo}') con el precepto constitucional "
                            f"{destino}; una reforma de rango {rango_propuesto} requiere control de constitucionalidad."
                        ),
                    )
                if tipo == "SISTEMATIZA_TUO" and rango_propuesto == 2:
                    _add_alerta(
                        "MEDIA",
                        "ACTUALIZACION_TUO",
                        (
                            f"Existe relación SISTEMATIZA_TUO ({origen} -> {destino}); "
                            "modificar la ley matriz puede requerir concordancia o actualización del TUO vigente."
                        ),
                    )
                neighbor = destino if origen == current_id else origen
                if neighbor not in visited_nodes:
                    visited_nodes.add(neighbor)
                    queue.append((neighbor, depth + 1))

        # 2. Jurisprudencia que interpreta el artículo o norma padre
        lookup_ids = {obj_id}
        if parent_norma_id:
            lookup_ids.add(parent_norma_id)
        # Por linaje: una sentencia sobre una versión anterior de la misma disposición también es relevante
        linaje_row = cur.execute("SELECT linaje_id FROM articulos WHERE id = ?", (obj_id,)).fetchone()
        linaje_obj = linaje_row[0] if linaje_row else None
        continuidad_por_jur: dict[str, str] = {}
        if linaje_obj:
            for jid, cont in cur.execute(
                "SELECT c.jur_id, (SELECT k.continuidad FROM jur_continuidad k WHERE k.jur_id = c.jur_id "
                "AND k.version_posterior_id = ? LIMIT 1) FROM jur_citas c WHERE c.linaje_id = ?",
                (obj_id, linaje_obj),
            ).fetchall():
                continuidad_por_jur[jid] = cont or "misma_version"
        for j in all_jur:
            vinculados = set(j.get("articulos_vinculados", []))
            if (lookup_ids & vinculados or j["id"] in continuidad_por_jur) and j["id"] not in jur_seen:
                jur_seen.add(j["id"])
                jurisprudencia_relevante.append(
                    {
                        "id": j["id"],
                        "organo": j.get("organo"),
                        "expediente": j.get("expediente"),
                        "es_precedente_vinculante": j.get("es_precedente_vinculante", False),
                        "ratio_decidendi": j.get("ratio_decidendi_resumen") or j.get("ratio_decidendi"),
                        "continuidad_interpretativa": continuidad_por_jur.get(j["id"]),
                    }
                )
                if j.get("es_precedente_vinculante"):
                    _add_alerta(
                        "ALTA",
                        "PRECEDENTE_VINCULANTE",
                        f"El precedente vinculante {j.get('expediente')} ({j.get('organo')}) incide sobre {obj_id}.",
                    )

        # 3. Antinomias registradas en el mismo artículo o norma padre
        for lid in lookup_ids:
            for a_row in cur.execute(
                "SELECT payload_json FROM antinomias WHERE norma_a_id = ? OR norma_b_id = ?",
                (lid, lid),
            ).fetchall():
                ant = json.loads(a_row[0])
                if ant["id"] not in ant_seen:
                    ant_seen.add(ant["id"])
                    antinomias_relacionadas.append(
                        {
                            "id": ant["id"],
                            "titulo": ant.get("titulo"),
                            "estado": ant.get("estado"),
                            "criterios": ant.get("criterios_aplicables", []),
                        }
                    )

    # 4. Checklist de técnica legislativa
    if not pl.get("derogacion_expresa_incluida"):
        _add_alerta(
            "MEDIA",
            "TECNICA_LEGISLATIVA",
            "No incluye cláusula de derogación expresa; riesgo de generar derogaciones tácitas o antinomias.",
        )
    if pl.get("vacatio_legis_dias", 0) == 0:
        _add_alerta(
            "BAJA",
            "VACATIO_LEGIS",
            "No prevé periodo de vacatio legis para adecuación reglamentaria o administrativa.",
        )

    conn.close()
    return {
        "proyecto_id": pl.get("id"),
        "numero_pl": pl.get("numero_pl"),
        "titulo": pl.get("titulo"),
        "fecha_evaluacion": fecha,
        "articulos_objetivo": objetivos,
        "alertas": alertas,
        "dependencias_en_grafo": dependencias,
        "jurisprudencia_relevante": jurisprudencia_relevante,
        "antinomias_relacionadas": antinomias_relacionadas,
    }


def evaluate_bill(db_path: Path, proyecto_id: str, fecha: str | None = None) -> dict[str, Any]:
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    row = cur.execute(
        "SELECT payload_json FROM proyectos_ley WHERE id = ?", (proyecto_id,)
    ).fetchone()
    conn.close()
    if not row:
        raise ValueError(f"Proyecto de Ley no encontrado: {proyecto_id}")
    return evaluate_bill_payload(db_path, json.loads(row[0]), fecha=fecha)
