"""Punto de entrada del binario autónomo (sidecar) de IusGraph Desktop.

Permite ejecutar el visor local, el servidor MCP y la sincronización de
`iusgraph.db` desde Hugging Face sin requerir Python instalado en el equipo.
"""

from __future__ import annotations

import argparse
import multiprocessing
import os
import ssl
import sys
import threading
import time
import urllib.request
from pathlib import Path

DEFAULT_HF_DB_URL = "https://huggingface.co/datasets/dariodemh/iusgraph/resolve/main/iusgraph.db"


def _ssl_context() -> ssl.SSLContext:
    try:
        import certifi  # type: ignore

        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def _remote_etag(url: str, ctx: ssl.SSLContext) -> str | None:
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "IusGraph-Desktop/0.5"})
    try:
        with urllib.request.urlopen(req, context=ctx, timeout=15) as resp:
            return resp.headers.get("ETag") or resp.headers.get("X-Linked-Etag")
    except Exception:
        return None


def _run_sync_db(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="iusgraph-engine sync-db")
    parser.add_argument("--dest", type=Path, required=True, help="Ruta destino para iusgraph.db")
    parser.add_argument("--url", default=DEFAULT_HF_DB_URL, help="URL directa de iusgraph.db")
    parser.add_argument("--if-changed", action="store_true", help="Solo descarga si cambió el ETag en Hugging Face")
    args = parser.parse_args(argv)

    dest: Path = args.dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    etag_file = dest.with_suffix(".etag")
    ctx = _ssl_context()
    remote_etag = _remote_etag(args.url, ctx)

    if args.if_changed and dest.exists() and dest.stat().st_size >= 4096:
        local_etag = etag_file.read_text(encoding="utf-8").strip() if etag_file.exists() else None
        if remote_etag and local_etag and remote_etag == local_etag:
            print("SIN_CAMBIOS: La base local ya está en la última versión de Hugging Face.", flush=True)
            return 0

    tmp = dest.with_suffix(".db.tmp")
    req = urllib.request.Request(
        args.url,
        headers={"User-Agent": "IusGraph-Desktop/0.5"},
    )
    with urllib.request.urlopen(req, context=ctx, timeout=120) as resp, tmp.open("wb") as out:
        if not remote_etag:
            remote_etag = resp.headers.get("ETag") or resp.headers.get("X-Linked-Etag")
        while True:
            chunk = resp.read(1024 * 256)
            if not chunk:
                break
            out.write(chunk)

    if tmp.stat().st_size < 4096:
        tmp.unlink(missing_ok=True)
        print("Error: la base descargada está vacía o corrupta.", file=sys.stderr)
        return 1

    tmp.replace(dest)
    if remote_etag:
        etag_file.write_text(remote_etag, encoding="utf-8")
    size_kb = dest.stat().st_size // 1024
    print(f"ACTUALIZADA: Base actualizada en {dest} ({size_kb} KB).", flush=True)
    return 0


def _vigilar_app(pid: int) -> None:
    """Termina este proceso cuando la app deja de existir: si se cierra de golpe, no queda un motor suelto ocupando el puerto."""
    if sys.platform == "win32":
        import ctypes

        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.OpenProcess.restype = ctypes.c_void_p
        k.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        h = k.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
        if not h:
            return
        k.WaitForSingleObject(h, 0xFFFFFFFF)
    else:
        while True:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                break
            except PermissionError:
                return
            time.sleep(2)
    os._exit(0)


def _instalar_spij(argv: list[str]) -> int:
    from iusgraph.instalar_spij import instalar

    parser = argparse.ArgumentParser(prog="iusgraph-engine instalar-spij")
    parser.add_argument("--dest", type=Path, required=True, help="Carpeta donde queda el conector")
    args = parser.parse_args(argv)
    try:
        instalar(args.dest, lambda x: print(x, flush=True))
    except RuntimeError as e:
        print(f"MOTIVO: {e}", flush=True)
        return 1
    except OSError as e:  # también cubre los fallos de red
        print(f"MOTIVO: No se pudo descargar. Revisa tu conexión y vuelve a intentarlo. ({e})", flush=True)
        return 1
    return 0


def main() -> int:
    multiprocessing.freeze_support()
    padre = os.environ.get("IUSGRAPH_PADRE", "")
    if padre.isdigit() and int(padre) > 1:
        threading.Thread(target=_vigilar_app, args=(int(padre),), daemon=True).start()

    # Forzar UTF-8 en stdout/stderr en Windows para evitar errores de consola
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass

    argv = sys.argv[1:]
    if argv and argv[0] == "sync-db":
        return _run_sync_db(argv[1:])
    if argv and argv[0] == "instalar-spij":
        return _instalar_spij(argv[1:])

    from iusgraph.cli import main as cli_main

    return int(cli_main(argv))


if __name__ == "__main__":
    raise SystemExit(main())
