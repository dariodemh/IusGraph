"""``iusgraph servir``: el visor y el MCP en un solo proceso y un solo puerto.

Compila el proyecto al arrancar y otra vez cuando cambian sus archivos. Si un cambio deja el vault con errores, sigue
sirviendo la última versión buena y dice qué corregir.
"""

from __future__ import annotations

import mimetypes
import os
import shutil
import sys
import threading
import time
from pathlib import Path

from . import proyecto
from .compiler import compile_vault
from .validator import validate_vault
from .viewer import export_static_web


def _aviso(texto: str) -> None:
    print(f"[iusgraph] {texto}", file=sys.stderr, flush=True)


def huella(raiz: Path) -> tuple[int, int, int]:
    """Cambia si se agrega, borra o edita algo del proyecto."""
    n = total = ultimo = 0
    archivos = [raiz / proyecto.ARCHIVO, *(raiz / "paises").glob("*.yaml"), *(raiz / "vault").rglob("*.md")]
    for f in archivos:
        try:
            s = f.stat()
        except FileNotFoundError:
            continue
        n, total, ultimo = n + 1, total + s.st_size, max(ultimo, s.st_mtime_ns)
    return n, total, ultimo


def _reemplazar(origen: Path, destino: Path) -> None:
    for intento in range(20):  # en Windows, una consulta en curso bloquea el archivo por un instante
        try:
            os.replace(origen, destino)
            return
        except PermissionError:
            if intento == 19:
                raise
            time.sleep(0.25)


def preparar(raiz: Path, trabajo: Path) -> list[str]:
    """Valida, compila y exporta el visor en ``trabajo``. Devuelve los errores; con errores no toca lo publicado."""
    errores = validate_vault(raiz / "vault")
    if errores:
        return errores
    nuevo = trabajo / "nuevo"
    shutil.rmtree(nuevo, ignore_errors=True)
    cuenta = compile_vault(raiz / "vault", nuevo)
    export_static_web(nuevo / "iusgraph.db", trabajo / "web")
    _reemplazar(nuevo / "iusgraph.db", trabajo / "iusgraph.db")
    shutil.rmtree(nuevo, ignore_errors=True)
    _aviso(f"Listo: {cuenta['normas']} normas, {cuenta['articulos']} artículos, {cuenta['aristas']} relaciones.")
    return []


def _vigilar(raiz: Path, trabajo: Path, segundos: float, previa: tuple[int, int, int]) -> None:
    while True:
        time.sleep(segundos)
        try:
            actual = huella(raiz)
            if actual == previa:
                continue
            time.sleep(1)  # deja terminar una importación en curso
            if huella(raiz) != actual:
                continue
            previa = actual
            _aviso("Hay cambios en el proyecto; actualizando…")
            errores = preparar(raiz, trabajo)
            for e in errores[:10]:
                _aviso(f"ERROR: {e}")
            if errores:
                _aviso("Se sigue mostrando la última versión sin errores.")
        except Exception as e:  # el vigilante no puede tumbar el servicio
            _aviso(f"No se pudo actualizar: {type(e).__name__}: {e}")


def registrar_web(servidor: object, web: Path) -> None:
    """Agrega el visor estático a las rutas del servidor MCP."""
    from starlette.requests import Request
    from starlette.responses import FileResponse, Response

    base = web.resolve()

    async def archivo(request: Request) -> Response:
        rel = request.path_params.get("ruta") or "index.html"
        f = (base / rel).resolve()
        if f.is_dir():
            f = f / "index.html"
        if not f.is_relative_to(base) or not f.is_file():
            return Response("No encontrado", status_code=404, media_type="text/plain; charset=utf-8")
        tipo = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
        return FileResponse(f, media_type=tipo, headers={"Cache-Control": "no-cache", "X-Content-Type-Options": "nosniff"})

    async def salud(_: Request) -> Response:
        return Response("ok", media_type="text/plain")

    servidor.custom_route("/salud", methods=["GET"])(salud)  # type: ignore[attr-defined]
    servidor.custom_route("/", methods=["GET"])(archivo)  # type: ignore[attr-defined]
    servidor.custom_route("/{ruta:path}", methods=["GET"])(archivo)  # type: ignore[attr-defined]


def servir(raiz: Path, host: str = "127.0.0.1", port: int = 8000, vigilar: float = 5.0) -> int:
    try:
        import starlette  # noqa: F401

        from .mcp_server import create_mcp_server
    except ImportError:
        _aviso("Falta un componente. Instálalo con: pip install \"iusgraph[mcp]\"")
        return 1
    raiz = raiz.resolve()
    if not (raiz / "vault").is_dir():
        _aviso(f"No hay un proyecto en {raiz}. Créalo con: iusgraph init . --pais xx")
        return 1
    trabajo = raiz / ".iusgraph"
    trabajo.mkdir(exist_ok=True)
    # Lo que se propone desde la red queda en revisión; solo en esta computadora se escribe directo en el vault
    if host not in ("127.0.0.1", "localhost", "::1"):
        os.environ.setdefault("IUSGRAPH_ESCRITURA", "propuestas")
        os.environ.setdefault("IUSGRAPH_HOME", str(trabajo / "datos"))
    previa = huella(raiz)
    errores = preparar(raiz, trabajo)
    if errores:
        for e in errores[:30]:
            _aviso(f"ERROR: {e}")
        if not (trabajo / "iusgraph.db").exists():
            return 1
        _aviso("Se muestra la última versión sin errores.")
    from .buscar_web import registrar_buscador
    from .tablero import Tablero, registrar_rutas

    tablero = Tablero(trabajo / "tablero.db", db_corpus=trabajo / "iusgraph.db")
    servidor = create_mcp_server(trabajo / "iusgraph.db", proposals_dir=raiz / "proposals", vault_dir=raiz / "vault", tablero=tablero)
    registrar_rutas(servidor, tablero)
    registrar_buscador(servidor, trabajo / "iusgraph.db")
    registrar_web(servidor, trabajo / "web")
    if vigilar > 0:
        threading.Thread(target=_vigilar, args=(raiz, trabajo, vigilar, previa), daemon=True).start()
    visible = "localhost" if host in ("0.0.0.0", "127.0.0.1", "::") else host
    _aviso(f"Visor:       http://{visible}:{port}")
    _aviso(f"Para tu IA:  http://{visible}:{port}/mcp")
    servidor.run(transport="streamable-http", host=host, port=port, stateless_http=True, json_response=True)
    return 0
