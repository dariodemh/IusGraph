"""Para el Perú manda el SPIJ: qué debe abrir ahí el asistente antes de responder con el texto de IusGraph.

IusGraph no consulta el SPIJ por nadie: un solo servidor preguntando por todos lo saturaría. Entrega el identificador de
cada norma y la consulta sale del conector SPIJ de cada persona. Quien no lo tiene, o lo encuentra caído, usa IusGraph.
"""

from __future__ import annotations

import contextlib
import json
import re
import sqlite3
from pathlib import Path
from typing import Any

from .models import enlace_oficial

MAX_NORMAS = 6
INSTRUCCION = """PERÚ: PRIMERO EL SPIJ — `consultar` ubica la norma peruana y trae en `revisar_primero` su `spij_id`. Antes de responder ábrela con el conector SPIJ del usuario (`obtener_documento`) y responde con ese texto; de IusGraph toma las relaciones, la jurisprudencia y las antinomias. Si no tienes el conector SPIJ o no responde, no insistas: responde con IusGraph y di que no pudiste revisar el SPIJ y de qué fecha es el texto."""
COMO = ("Antes de responder, abre en el conector SPIJ del usuario las normas de esta lista que vayas a citar: obtener_documento(id=spij_id); sin spij_id, "
        "buscar_normas(numero=…). En una norma larga usa `desde` y `total_caracteres` para acercarte al artículo. Tras un artículo modificado, el SPIJ pone "
        "«(*) Artículo modificado…, cuyo texto es el siguiente»: vale el último texto que ya esté vigente. Si difiere de IusGraph, manda el SPIJ: dilo y ofrece corregir IusGraph.")
SIN_ACCESO = ("Si no tienes el conector SPIJ o falla, no reintentes: responde con IusGraph y dile al usuario que no pudiste revisar el SPIJ y que el texto es "
              "el que IusGraph comprobó en la fecha `texto_iusgraph_al` (si falta, que no consta la fecha).")


def _normas_citables(accion: str, res: dict[str, Any]) -> list[str]:
    """Las normas cuyo texto trae la respuesta, en su orden; no las que solo se mencionan."""
    if accion == "concepto":
        ids = [(r.get("articulo") or {}).get("norma_id") for r in res.get("resultados") or []]
    elif accion == "articulo":
        ids = [(x.get("articulo") or {}).get("norma_id") for x in (res.get("articulos") or [res])]
    elif accion == "norma":
        ids = [res.get("norma_id")]
    elif accion == "buscar":
        hallado = res.get("resultados") or {}
        ids = [a.get("norma_id") for a in hallado.get("articulos") or []] + [n.get("id") for n in hallado.get("normas") or []]
    else:
        ids = []
    return list(dict.fromkeys(i for i in ids if i and str(i).startswith("pe/")))


def spij_id(norma: dict[str, Any]) -> str | None:
    if norma.get("id_spij"):
        return str(norma["id_spij"])
    m = re.search(r"spij\.minjus\.gob\.pe/.*/detallenorma/(H\d+)", enlace_oficial(norma) or "")
    return m.group(1) if m else None


def revisar_primero(db_path: Path, accion: str, res: Any) -> dict[str, Any] | None:
    """Lo que hay que abrir en el SPIJ antes de responder, o None si la respuesta no trae normas peruanas."""
    if not isinstance(res, dict) or not (ids := _normas_citables(accion, res)[:MAX_NORMAS]):
        return None
    with contextlib.closing(sqlite3.connect(db_path)) as c:
        fichas = {i: (json.loads(p or "{}"), f) for i, p, f in c.execute(
            f"SELECT id, payload_json, fecha_auditoria_fuente FROM normas WHERE id IN ({','.join('?' * len(ids))})", ids)}
    normas = []
    for i in ids:
        ficha, fecha = fichas.get(i, ({}, None))
        n = {"norma_id": i, "spij_id": spij_id(ficha), "texto_iusgraph_al": fecha}
        if not n["spij_id"]:
            n["numero"] = str(ficha.get("numero") or i.split("/", 2)[-1].upper())
        normas.append({k: v for k, v in n.items() if v})
    return {"fuente": "SPIJ", "normas": normas, "como": COMO, "sin_acceso": SIN_ACCESO}
