"""Linajes que cruzan normas.

Un linaje (``<norma>/prov/<n>``) sigue a una disposición a través de sus versiones dentro de la misma norma. Cuando
una norma es reemplazada íntegramente por otra (p. ej. un TUO nuevo que deroga el anterior y renumera, o una ley
que sustituye por completo a otra), la disposición continúa en la norma nueva: eso se registra con aristas de
evento ``CONTINUA_EN`` (o ``RENUMERADO_COMO``) y este módulo las sigue para responder «¿qué rige hoy en lugar de
esto?».
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from .models import is_active_at_date

TIPOS_SUCESION = ("CONTINUA_EN", "RENUMERADO_COMO")


def _payload(conn: sqlite3.Connection, aid: str) -> dict[str, Any] | None:
    r = conn.execute("SELECT payload_json FROM articulos WHERE id = ?", (aid,)).fetchone()
    return json.loads(r[0]) if r else None


def _versiones_linaje(conn: sqlite3.Connection, aid: str) -> list[dict[str, Any]]:
    row = conn.execute("SELECT linaje_id FROM articulos WHERE id = ?", (aid,)).fetchone()
    if not row or not row[0]:
        p = _payload(conn, aid)
        return [p] if p else []
    vs = [json.loads(r[0]) for r in conn.execute("SELECT payload_json FROM articulos WHERE linaje_id = ?", (row[0],)).fetchall()]
    return sorted(vs, key=lambda v: str(v.get("vigente_desde") or ""), reverse=True)


def version_que_rige(conn: sqlite3.Connection, aid: str, fecha: str, _profundidad: int = 0) -> dict[str, Any] | None:
    """Versión que rige en ``fecha`` para la disposición ``aid``: primero en su linaje, luego en la norma que la
    reemplazó (siguiendo ``CONTINUA_EN``/``RENUMERADO_COMO``). Devuelve ``None`` si no rige ninguna."""
    versiones = _versiones_linaje(conn, aid)
    for v in versiones:
        # El estado describe el final de la versión: si tiene vigente_hasta, rigió dentro de su intervalo.
        if is_active_at_date(v.get("vigente_desde"), v.get("vigente_hasta"), fecha) and (
                v.get("vigente_hasta") or str(v.get("estado", "")).upper() not in {"DEROGADO", "INCONSTITUCIONAL"}):
            return v
    if _profundidad >= 5:
        return None
    ids = [v["id"] for v in versiones] or [aid]
    ph = ",".join("?" * len(ids))
    tipos = ",".join("?" * len(TIPOS_SUCESION))
    for (destino,) in conn.execute(
        f"SELECT destino_id FROM aristas WHERE origen_id IN ({ph}) AND tipo IN ({tipos}) AND estado = 'activa'",
        [*ids, *TIPOS_SUCESION],
    ).fetchall():
        v = version_que_rige(conn, destino, fecha, _profundidad + 1)
        if v:
            return v
    return None
