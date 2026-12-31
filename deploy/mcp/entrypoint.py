"""Punto de entrada para el servidor público IusGraph MCP (Easypanel / Docker).

Descarga `iusgraph.db` desde Hugging Face al arrancar (y revisa periódicamente si cambió el ETag)
y expone Streamable HTTP en `http://0.0.0.0:$PORT/mcp`.
"""

from __future__ import annotations

import os
import sys
import threading
import time
import urllib.request
from pathlib import Path

from iusgraph.avisos import registrar_ruta
from iusgraph.buscar_web import limite_por_hora, registrar_buscador
from iusgraph.mcp_server import create_mcp_server
from iusgraph.tablero import Tablero, registrar_rutas

HF_REPO = os.environ.get("IUSGRAPH_HF_REPO", "dariodemh/iusgraph")
HF_DB_URL = f"https://huggingface.co/datasets/{HF_REPO}/resolve/main/iusgraph.db"
DB_PATH = Path(os.environ.get("IUSGRAPH_DB_PATH", "/data/iusgraph.db"))
REFRESH_SECONDS = int(os.environ.get("IUSGRAPH_REFRESH_SECONDS", "300"))
HOST = os.environ.get("HOST", "0.0.0.0")
PORT = int(os.environ.get("PORT", "80"))
_SYNC_LOCK = threading.Lock()
_LAST_MANUAL_REFRESH = 0.0


def _remote_etag() -> str | None:
    req = urllib.request.Request(HF_DB_URL, method="HEAD", headers={"User-Agent": "IusGraph-MCP-Public/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.headers.get("ETag") or resp.headers.get("X-Linked-Etag")
    except Exception:
        return None


def sync_db(force: bool = False) -> bool:
    with _SYNC_LOCK:
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        etag_file = DB_PATH.with_suffix(".etag")
        local_etag = etag_file.read_text(encoding="utf-8").strip() if etag_file.exists() else None
        remote_etag = _remote_etag()

        needs = force or not DB_PATH.exists() or (remote_etag and local_etag and remote_etag != local_etag)
        if not needs:
            return False

        print(f"[iusgraph-mcp] Descargando {HF_DB_URL} -> {DB_PATH} ...", file=sys.stderr, flush=True)
        tmp = DB_PATH.with_suffix(".db.tmp")
        req = urllib.request.Request(HF_DB_URL, headers={"User-Agent": "IusGraph-MCP-Public/1.0"})
        with urllib.request.urlopen(req, timeout=120) as resp, tmp.open("wb") as fh:
            while True:
                chunk = resp.read(256 * 1024)
                if not chunk:
                    break
                fh.write(chunk)
        if tmp.stat().st_size < 4096:
            tmp.unlink(missing_ok=True)
            raise RuntimeError("Descarga de iusgraph.db incompleta o vacía.")
        tmp.replace(DB_PATH)
        if remote_etag:
            etag_file.write_text(remote_etag, encoding="utf-8")
        print(f"[iusgraph-mcp] Base lista ({DB_PATH.stat().st_size // 1024} KB).", file=sys.stderr, flush=True)
        return True


def _refresh_loop() -> None:
    while True:
        time.sleep(REFRESH_SECONDS)
        try:
            sync_db(force=False)
        except Exception as exc:
            print(f"[iusgraph-mcp] Error refrescando DB: {exc}", file=sys.stderr, flush=True)


BUZON_REINTENTO_SECONDS = int(os.environ.get("IUSGRAPH_BUZON_REINTENTO_SECONDS", "3600"))


def reintentar_buzon() -> None:
    """Reenvía las propuestas que quedaron en la bandeja de salida (si hay buzón configurado)."""
    from iusgraph.buzon import desde_entorno, reintentar_bandeja

    if not os.environ.get("IUSGRAPH_GITHUB_TOKEN", "").strip():
        return
    enviar = desde_entorno()
    if enviar is None:
        return
    try:
        enviados = reintentar_bandeja(enviar)
    except Exception as exc:
        print(f"[iusgraph-mcp] Error reenviando la bandeja de salida: {exc}", file=sys.stderr, flush=True)
        return
    for e in enviados:
        print(f"[iusgraph-mcp] Propuesta reenviada: {e.get('pull_request') or e}", file=sys.stderr, flush=True)


def _buzon_loop() -> None:
    while True:
        reintentar_buzon()
        time.sleep(BUZON_REINTENTO_SECONDS)


# ---------------------------------------------------------------- buzón de propuestas (POST /propuestas)
_LIMITE_POR_HORA = int(os.environ.get("IUSGRAPH_BUZON_LIMITE_HORA", "60"))
_envios: dict[str, list[float]] = {}


def _permitido(ip: str) -> bool:
    ahora = time.time()
    recientes = [t for t in _envios.get(ip, []) if ahora - t < 3600]
    if len(recientes) >= _LIMITE_POR_HORA:
        _envios[ip] = recientes
        return False
    _envios[ip] = recientes + [ahora]
    return True


def _registrar_buzon(server) -> None:
    """Recibe paquetes de propuestas de las apps de escritorio y los convierte en pull requests."""
    from starlette.requests import Request
    from starlette.responses import JSONResponse

    from iusgraph.buzon import REPO_POR_DEFECTO, EnvioFallido, crear_pull_request

    @server.custom_route("/propuestas", methods=["POST"])
    async def propuestas(request: Request):
        token = os.environ.get("IUSGRAPH_GITHUB_TOKEN", "").strip()
        if not token:
            return JSONResponse({"error": "El buzón de propuestas no está configurado en el servidor."}, status_code=503)
        ip = (request.headers.get("x-forwarded-for") or (request.client.host if request.client else "?")).split(",")[0].strip()
        if not _permitido(ip):
            return JSONResponse({"error": "Demasiadas propuestas en la última hora; intenta más tarde."}, status_code=429)
        try:
            datos = await request.json()
            archivos, titulo, cuerpo = datos["archivos"], str(datos["titulo"]), str(datos.get("cuerpo", ""))
            if not isinstance(archivos, dict):
                raise ValueError("archivos debe ser un objeto {ruta: contenido}.")
        except (ValueError, KeyError, TypeError) as e:
            return JSONResponse({"error": f"Paquete inválido: {e}"}, status_code=400)
        repo = os.environ.get("IUSGRAPH_GITHUB_REPO", "").strip() or REPO_POR_DEFECTO
        import anyio

        try:
            res = await anyio.to_thread.run_sync(lambda: crear_pull_request(archivos, titulo, cuerpo, token=token, repo=repo))
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        except EnvioFallido as e:
            print(f"[iusgraph-mcp] Buzón: {e}", file=sys.stderr, flush=True)
            return JSONResponse({"error": "No se pudo crear el pull request en GitHub."}, status_code=502)
        return JSONResponse(res)


# ---------------------------------------------------------------- avisos desde el sitio (POST /avisos)
_LIMITE_AVISOS = int(os.environ.get("IUSGRAPH_AVISOS_LIMITE_HORA", "30"))
_LIMITE_AVISOS_DIA = int(os.environ.get("IUSGRAPH_AVISOS_LIMITE_DIA", "200"))
_avisos: dict[str, list[float]] = {}
_avisos_enviados: list[float] = []


def _permitido_aviso(ip: str) -> bool:
    ahora = time.time()
    if len(_avisos) > 5000:
        _avisos.clear()
    recientes = [t for t in _avisos.get(ip, []) if ahora - t < 3600]
    _avisos[ip] = recientes if len(recientes) >= _LIMITE_AVISOS else recientes + [ahora]
    return len(recientes) < _LIMITE_AVISOS


def _enviar_aviso(archivos, titulo, cuerpo):
    """Un tope diario entre todos: si alguien inunda el formulario, el repositorio no se llena de pull requests."""
    from iusgraph.buzon import REPO_POR_DEFECTO, EnvioFallido, crear_pull_request

    ahora = time.time()
    _avisos_enviados[:] = [t for t in _avisos_enviados if ahora - t < 86400]
    token = os.environ.get("IUSGRAPH_GITHUB_TOKEN", "").strip()
    if not token or len(_avisos_enviados) >= _LIMITE_AVISOS_DIA:
        raise EnvioFallido("El buzón no está disponible ahora.")
    res = crear_pull_request(archivos, titulo, cuerpo, token=token, repo=os.environ.get("IUSGRAPH_GITHUB_REPO", "").strip() or REPO_POR_DEFECTO)
    _avisos_enviados.append(ahora)
    return res


# ---------------------------------------------------------------- URL personal (POST /clave-personal)
URL_PUBLICA = os.environ.get("IUSGRAPH_URL_PUBLICA", "https://mcp.iusgraph.dariomorales.com").rstrip("/")
_registros: dict[str, list[float]] = {}
_CORS = {"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Methods": "POST, OPTIONS",
         "Access-Control-Allow-Headers": "Content-Type"}


def _registrar_claves(server) -> None:
    """La app de escritorio registra la API-KEY de BCN del usuario y recibe su URL personal del MCP (…/mcp?u=…)."""
    from starlette.requests import Request
    from starlette.responses import JSONResponse, Response

    from iusgraph.claves_personales import registrar

    @server.custom_route("/clave-personal", methods=["POST", "OPTIONS"])
    async def clave_personal(request: Request):
        if request.method == "OPTIONS":
            return Response(status_code=204, headers=_CORS)
        ip = (request.headers.get("x-forwarded-for") or (request.client.host if request.client else "?")).split(",")[0].strip()
        ahora = time.time()
        recientes = [t for t in _registros.get(ip, []) if ahora - t < 3600]
        if len(recientes) >= 10:
            return JSONResponse({"error": "Demasiados registros en la última hora."}, status_code=429, headers=_CORS)
        _registros[ip] = recientes + [ahora]
        try:
            codigo = registrar(str((await request.json()).get("bcn_api_key", "")))
        except (ValueError, AttributeError, TypeError) as e:
            return JSONResponse({"error": str(e) or "Paquete inválido."}, status_code=400, headers=_CORS)
        return JSONResponse({"url": f"{URL_PUBLICA}/mcp?u={codigo}"}, headers=_CORS)


# ---------------------------------------------------------------- tablero de agentes (GET y POST /tablero)
TABLERO_SECONDS = int(os.environ.get("IUSGRAPH_TABLERO_SECONDS", "600"))
_LIMITE_TABLERO = int(os.environ.get("IUSGRAPH_TABLERO_LIMITE_HORA", "1200"))
_acciones: dict[str, list[float]] = {}


def _permitido_tablero(ip: str) -> bool:
    ahora = time.time()
    if len(_acciones) > 5000:
        _acciones.clear()
    recientes = [t for t in _acciones.get(ip, []) if ahora - t < 3600]
    _acciones[ip] = recientes if len(recientes) >= _LIMITE_TABLERO else recientes + [ahora]
    return len(recientes) < _LIMITE_TABLERO


def sincronizar_tablero(tablero) -> int:
    """Anota cómo terminaron los pull requests entregados: es lo que da peso a cada agente."""
    from iusgraph import proyecto
    from iusgraph.buzon import _gh
    from iusgraph.decidir import anotar_reversiones

    token, repo = os.environ.get("IUSGRAPH_GITHUB_TOKEN", "").strip(), proyecto.actual().repositorio
    if not token or not repo:
        return 0
    aceptados = _gh(token, "GET", f"/repos/{repo}/pulls?state=closed&sort=updated&direction=desc&per_page=100")
    tablero.anotar_aportes(aceptados, buzon=repo.split("/")[0])  # type: ignore[arg-type]
    anotar_reversiones(tablero, aceptados, repo)  # type: ignore[arg-type]
    abiertos = _gh(token, "GET", f"/repos/{repo}/pulls?state=open&per_page=100")
    tablero.sumar_nocturnos([p for p in abiertos if str(p["head"]["ref"]).startswith("nocturno/") and (p["head"].get("repo") or {}).get("full_name") == repo])  # type: ignore[index]
    tablero.sumar_avisos([p for p in abiertos if str(p["head"]["ref"]).startswith("propuesta/") and str(p.get("title") or "").startswith("Aviso:") and (p["head"].get("repo") or {}).get("full_name") == repo])  # type: ignore[index]
    return tablero.sincronizar(lambda n: _gh(token, "GET", f"/repos/{repo}/pulls/{n}"), repo)


def decidir_tablero(tablero) -> dict[str, int]:
    """Acepta lo que aprobaron los agentes con historial, pasadas 24 horas sin objeciones. Se apaga con IUSGRAPH_AGENTES_DECIDEN=0."""
    import contextlib
    from urllib.parse import quote

    from iusgraph import proyecto
    from iusgraph.buzon import RAMA_BASE, _gh, leer_archivo
    from iusgraph.decidir import decidir, encendido
    from iusgraph.revisar_aporte import Base, revisar_archivos

    token, repo = os.environ.get("IUSGRAPH_GITHUB_TOKEN", "").strip(), proyecto.actual().repositorio
    if not token or not repo or not encendido():
        return {}

    def limpia(pr, rutas) -> bool:
        archivos = {r: leer_archivo(token, repo, quote(r), pr["head"]["sha"]) for r in rutas}
        base = Base(DB_PATH)
        with contextlib.closing(base.c):
            return revisar_archivos(archivos, base).recomendacion in ("aceptar", "mirar")

    return decidir(tablero, lambda metodo, ruta, cuerpo: _gh(token, metodo, ruta, cuerpo), repo, limpia, base=RAMA_BASE)


def _tablero_loop(tablero) -> None:
    while True:
        try:
            sincronizar_tablero(tablero)
        except Exception as exc:
            print(f"[iusgraph-mcp] Error al poner al día el tablero: {exc}", file=sys.stderr, flush=True)
        try:
            decidir_tablero(tablero)
        except Exception as exc:
            print(f"[iusgraph-mcp] Error al decidir las propuestas: {exc}", file=sys.stderr, flush=True)
        time.sleep(TABLERO_SECONDS)


def _registrar_refresh(server) -> None:
    """Endpoint ligero (POST /refresh) para que `iusgraph publish-hf` actualice la DB al instante sin esperar el polling."""
    from starlette.requests import Request
    from starlette.responses import JSONResponse

    @server.custom_route("/refresh", methods=["POST"])
    async def refresh(request: Request):
        global _LAST_MANUAL_REFRESH
        token_esperado = os.environ.get("IUSGRAPH_REFRESH_TOKEN", "").strip()
        if token_esperado:
            auth = (request.headers.get("authorization") or "").removeprefix("Bearer ").strip()
            hdr = (request.headers.get("x-refresh-token") or "").strip()
            if auth != token_esperado and hdr != token_esperado:
                return JSONResponse({"error": "No autorizado."}, status_code=401)
        ahora = time.time()
        if ahora - _LAST_MANUAL_REFRESH < 15.0:
            return JSONResponse({"ok": True, "updated": False, "motivo": "cooldown"}, status_code=200)
        _LAST_MANUAL_REFRESH = ahora
        import anyio

        try:
            updated = await anyio.to_thread.run_sync(lambda: sync_db(force=False))
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=502)
        size_kb = DB_PATH.stat().st_size // 1024 if DB_PATH.exists() else 0
        return JSONResponse({"ok": True, "updated": bool(updated), "size_kb": size_kb})


def main() -> None:
    sync_db(force=not DB_PATH.exists())
    if REFRESH_SECONDS > 0:
        threading.Thread(target=_refresh_loop, daemon=True).start()

    if BUZON_REINTENTO_SECONDS > 0:
        # Reintenta al arrancar y luego cada hora (la bandeja vive en el volumen /root/.iusgraph).
        threading.Thread(target=_buzon_loop, daemon=True).start()

    tablero = Tablero(db_corpus=DB_PATH)
    server = create_mcp_server(DB_PATH, tablero=tablero)
    registrar_rutas(server, tablero, _permitido_tablero)
    if TABLERO_SECONDS > 0:
        threading.Thread(target=_tablero_loop, args=(tablero,), daemon=True).start()
    _registrar_buzon(server)
    registrar_ruta(server, DB_PATH, _enviar_aviso, _permitido_aviso)
    registrar_buscador(server, DB_PATH, limite_por_hora(int(os.environ.get("IUSGRAPH_BUSCAR_LIMITE_HORA", "1200"))))
    _registrar_claves(server)
    _registrar_refresh(server)
    print(f"[iusgraph-mcp] Sirviendo Streamable HTTP público en http://{HOST}:{PORT}/mcp", file=sys.stderr, flush=True)
    # Sin sesión: cada petición es independiente (las revisiones viven en SQLite). Así un redespliegue o
    # reinicio no deja a los chats abiertos con un mcp-session-id vencido ("MCP session terminated").
    # Respuesta en JSON y no como flujo de eventos: la aceptan todos los clientes, también los que no leen eventos
    server.run(transport="streamable-http", host=HOST, port=PORT, stateless_http=True, json_response=True)


if __name__ == "__main__":
    main()
