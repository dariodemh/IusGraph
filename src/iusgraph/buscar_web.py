"""`POST /buscar`: el buscador del sitio, con el mismo motor que usa el conector.

El sitio es estático y por sí solo compara la pregunta con los títulos de los artículos. Aquí se busca en su texto. La
pregunta viaja en el cuerpo, no en la dirección, para que no quede en los registros del servidor; tampoco se guarda.
"""

from __future__ import annotations

import json
import re
import sqlite3
import time
from collections.abc import Callable
from contextlib import closing
from datetime import date
from pathlib import Path
from typing import Any

from .busqueda import buscar_articulos, epigrafe, paises_nombrados
from .citado import articulos_citados

MAX_PREGUNTA = 300
CORS = {"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Methods": "POST, OPTIONS", "Access-Control-Allow-Headers": "Content-Type",
        "Access-Control-Max-Age": "86400", "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


def leer(crudo: bytes) -> str:
    """La pregunta que trae el cuerpo. `ValueError` si no es una."""
    datos = json.loads(crudo) if len(crudo) <= 4000 else None
    q = datos.get("pregunta") if isinstance(datos, dict) else None
    if not isinstance(q, str) or not q.strip():
        raise ValueError("Falta la pregunta.")
    return q.strip()[:MAX_PREGUNTA]


def buscar(db: Path, pregunta: str, maximo: int = 8) -> dict[str, Any]:
    fecha = date.today().isoformat()
    with closing(sqlite3.connect(db)) as conn:
        conn.row_factory = sqlite3.Row
        hallados, _ = buscar_articulos(conn, pregunta, None, fecha, maximo)
        citados = articulos_citados(conn, pregunta, paises_nombrados(pregunta) or None, fecha)
    vistos: dict[str, dict[str, Any]] = {a["id"]: a for a in [*citados, *hallados]}
    return {"articulos": [{"id": a["id"], "norma_id": a["norma_id"], "numero": str(a.get("numero_articulo") or ""),
                           "titulo": re.sub(r"[*_#]+", "", epigrafe(a.get("titulo_articulo"), a.get("contenido_md"))).strip()}
                          for a in list(vistos.values())[:maximo]]}


def limite_por_hora(tope: int) -> Callable[[str], bool]:
    """Cuántas veces por hora puede preguntar una misma dirección. Solo vive en memoria."""
    usos: dict[str, list[float]] = {}

    def permitido(ip: str) -> bool:
        ahora = time.time()
        if len(usos) > 5000:
            usos.clear()
        recientes = [t for t in usos.get(ip, []) if ahora - t < 3600]
        usos[ip] = recientes if len(recientes) >= tope else [*recientes, ahora]
        return len(recientes) < tope

    return permitido


def registrar_buscador(servidor: object, db: Path, permitido: Callable[[str], bool] | None = None) -> None:
    import anyio
    from starlette.requests import Request
    from starlette.responses import JSONResponse, Response

    async def ruta(request: Request) -> Response:
        if request.method == "OPTIONS":
            return Response(status_code=204, headers=CORS)
        try:
            pregunta = leer(await request.body())
        except ValueError:
            return JSONResponse({"error": "invalido"}, status_code=400, headers=CORS)
        ip = (request.headers.get("x-forwarded-for") or (request.client.host if request.client else "?")).split(",")[0].strip()
        if permitido and not permitido(ip):
            return JSONResponse({"error": "limite"}, status_code=429, headers=CORS)
        try:
            return JSONResponse(await anyio.to_thread.run_sync(lambda: buscar(db, pregunta)), headers=CORS)
        except sqlite3.Error:
            return JSONResponse({"error": "base"}, status_code=503, headers=CORS)

    servidor.custom_route("/buscar", methods=["POST", "OPTIONS"])(ruta)  # type: ignore[attr-defined]
