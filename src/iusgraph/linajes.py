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


def historia_de(conn: sqlite3.Connection, aid: str) -> list[dict[str, Any]]:
    """Todas las versiones de la disposición, de la más antigua a la más reciente, crucen o no de norma (p. ej. el art. 248
    del TUO de 2019 y el art. 230 del TUO de 2026)."""
    vistos: dict[str, dict[str, Any]] = {}
    pendientes = [aid]
    while pendientes and len(vistos) < 200:
        for v in _versiones_linaje(conn, pendientes.pop()):
            if v["id"] not in vistos:
                vistos[v["id"]] = v
                pendientes += _vecinas(conn, [v["id"]], adelante=True) + _vecinas(conn, [v["id"]], adelante=False)
    return sorted(vistos.values(), key=lambda v: (str(v.get("vigente_desde") or ""), v["id"]))


def _vecinas(conn: sqlite3.Connection, ids: list[str], adelante: bool) -> list[str]:
    """Disposiciones que continúan a estas (``adelante``) o a las que estas continúan."""
    aqui, alla = ("origen_id", "destino_id") if adelante else ("destino_id", "origen_id")
    ph, tipos = ",".join("?" * len(ids)), ",".join("?" * len(TIPOS_SUCESION))
    return [r[0] for r in conn.execute(
        f"SELECT {alla} FROM aristas WHERE {aqui} IN ({ph}) AND tipo IN ({tipos}) AND estado = 'activa'",
        [*ids, *TIPOS_SUCESION],
    )]


def version_que_rige(conn: sqlite3.Connection, aid: str, fecha: str, _vistos: frozenset[str] = frozenset()) -> dict[str, Any] | None:
    """Versión que rige en ``fecha`` para la disposición ``aid``: primero en su linaje, luego en la norma que la
    reemplazó o en la que ella reemplazó (``CONTINUA_EN``/``RENUMERADO_COMO``). ``None`` si no rige ninguna."""
    versiones = _versiones_linaje(conn, aid)
    for v in versiones:
        # El estado describe el final de la versión: si tiene vigente_hasta, rigió dentro de su intervalo.
        if is_active_at_date(v.get("vigente_desde"), v.get("vigente_hasta"), fecha) and (
                v.get("vigente_hasta") or str(v.get("estado", "")).upper() not in {"DEROGADO", "INCONSTITUCIONAL"}):
            return v
    ids = [v["id"] for v in versiones] or [aid]
    vistos = _vistos | set(ids)
    for adelante in (True, False):
        for otra in _vecinas(conn, ids, adelante):
            if otra not in vistos and (v := version_que_rige(conn, otra, fecha, vistos)):
                return v
    return None
