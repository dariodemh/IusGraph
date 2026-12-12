"""De dónde nace una norma: su cadena de fundamento hacia las normas superiores (y lo que nace de ella).

Se recorre solo lo que el propio texto declara:
- ``SE_FUNDAMENTA_EN``: la disposición superior que la norma invoca en su encabezado (cita literal en ``ancla_texto``);
- ``REGLAMENTA``: el reglamento nace de la ley que reglamenta;
- ``SISTEMATIZA_TUO``: el TUO ordena la norma base y conserva su rango.
Los fundamentos que no están en el corpus se informan desde ``fundamentos_externos`` de cada norma.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from .models import nivel_normativo

TIPOS_DERIVACION = ("SE_FUNDAMENTA_EN", "REGLAMENTA", "SISTEMATIZA_TUO")
VERBOS = {
    "SE_FUNDAMENTA_EN": "se dicta al amparo de",
    "REGLAMENTA": "reglamenta a",
    "SISTEMATIZA_TUO": "ordena (TUO) a",
}
VIAS = {
    "competencia_constitucional": "competencia atribuida por la Constitución",
    "delegacion_facultades": "delegación de facultades legislativas (ley autoritativa)",
    "potestad_reglamentaria": "potestad reglamentaria",
    "atribucion_legal": "atribución conferida por ley",
    "autorizacion_tuo": "autorización para aprobar el Texto Único Ordenado",
    "complementa_norma_comunitaria": "complementa una norma comunitaria andina",
    "desarrolla_mandato": "desarrolla un mandato de la norma superior",
}


def _norma(cur: sqlite3.Cursor, nid: str) -> dict[str, Any] | None:
    r = cur.execute("SELECT payload_json FROM normas WHERE id = ?", (nid,)).fetchone()
    return json.loads(r[0]) if r else None


def _norma_de_nodo(cur: sqlite3.Cursor, nodo_id: str) -> str | None:
    if _norma(cur, nodo_id):
        return nodo_id
    r = cur.execute("SELECT norma_id FROM articulos WHERE id = ?", (nodo_id,)).fetchone()
    return r[0] if r else None


def _resumen_norma(n: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": n["id"],
        "nombre": n.get("nombre_corto") or n.get("titulo"),
        "nivel": nivel_normativo(n),
        "rango_jerarquico": n.get("rango_jerarquico"),
        "estado": n.get("estado"),
    }


def _aristas(cur: sqlite3.Cursor, norma_id: str, hacia_arriba: bool) -> list[dict[str, Any]]:
    campo = "origen_id" if hacia_arriba else "destino_id"
    marcas = ",".join("?" * len(TIPOS_DERIVACION))
    rows = cur.execute(
        f"SELECT payload_json FROM aristas WHERE tipo IN ({marcas}) AND COALESCE(estado, 'activa') = 'activa' "
        f"AND ({campo} = ? OR {campo} LIKE ?)",
        (*TIPOS_DERIVACION, norma_id, f"{norma_id}/art/%"),
    ).fetchall()
    return [json.loads(r[0]) for r in rows]


def cadena_de_fundamento(conn: sqlite3.Connection, nodo_id: str, profundidad: int = 5) -> dict[str, Any]:
    """Cadena ascendente (de dónde nace) y descendente (qué nace de ella) de la norma de ``nodo_id``."""
    cur = conn.cursor()
    norma_id = _norma_de_nodo(cur, nodo_id)
    raiz = _norma(cur, norma_id) if norma_id else None
    if not raiz:
        return {"error": f"Nodo no encontrado: {nodo_id}"}

    pasos: list[dict[str, Any]] = []
    externos: list[dict[str, Any]] = []
    vistos = {norma_id}
    frontera = [(norma_id, 1)]
    while frontera:
        actual, nivel = frontera.pop(0)
        n_act = _norma(cur, actual) or {}
        for fe in n_act.get("fundamentos_externos") or []:
            externos.append({"norma_que_lo_invoca": actual, "fundamento": fe.get("norma"), "cita": fe.get("cita")})
        if nivel > profundidad:
            continue
        for ar in _aristas(cur, actual, hacia_arriba=True):
            destino_norma = _norma_de_nodo(cur, ar["destino_id"])
            n_dest = _norma(cur, destino_norma) if destino_norma else None
            pasos.append({
                "grado": nivel,
                "norma": actual,
                "relacion": ar["tipo"],
                "verbo": VERBOS.get(ar["tipo"], ar["tipo"]),
                "via": ar.get("via"),
                "como": VIAS.get(ar.get("via") or ""),
                "destino_id": ar["destino_id"],
                "destino_norma": _resumen_norma(n_dest) if n_dest else {"id": destino_norma},
                "cita_literal": ar.get("ancla_texto"),
                "explicacion": ar.get("justificacion"),
                "arista_id": ar["id"],
            })
            if destino_norma and destino_norma not in vistos:
                vistos.add(destino_norma)
                frontera.append((destino_norma, nivel + 1))

    nacen: list[dict[str, Any]] = []
    # Consultado un artículo (p. ej. Const. art. 104), solo lo que nace de ese artículo, en cualquiera de sus versiones
    prefijo = nodo_id.split("@")[0] + "@" if nodo_id != norma_id else None
    for ar in _aristas(cur, norma_id, hacia_arriba=False):
        if prefijo and not str(ar["destino_id"]).startswith(prefijo):
            continue
        origen_norma = _norma_de_nodo(cur, ar["origen_id"])
        n_or = _norma(cur, origen_norma) if origen_norma else None
        nacen.append({
            "norma": _resumen_norma(n_or) if n_or else {"id": origen_norma},
            "relacion": ar["tipo"],
            "verbo": VERBOS.get(ar["tipo"], ar["tipo"]),
            "via": ar.get("via"),
            "a_traves_de": ar["destino_id"],
            "cita_literal": ar.get("ancla_texto"),
        })

    sin_fundamento = not pasos and not externos and raiz.get("tipo_dispositivo") not in {"CONSTITUCION", "DECISION_CAN", "TRATADO"}
    return {
        "norma": _resumen_norma(raiz),
        "de_donde_nace": pasos,
        "fundamentos_fuera_del_corpus": externos,
        "normas_que_nacen_de_ella": nacen,
        "nota": (
            "Solo se informan los fundamentos que el texto declara (cita literal). "
            + ("Esta norma no invoca en su texto un fundamento concreto (p. ej. una ley del Congreso, que ejerce su "
               "competencia general del art. 102.1 de la Constitución)." if sin_fundamento else "")
        ).strip(),
    }
