"""Punto de entrada del binario autónomo (sidecar) de IusGraph Desktop.

Permite ejecutar el visor local, el servidor MCP y la sincronización de
`iusgraph.db` desde Hugging Face sin requerir Python instalado en el equipo.
"""

from __future__ import annotations

import argparse
import multiprocessing
import ssl
import sys
import urllib.request
from pathlib import Path

DEFAULT_HF_DB_URL = "https://huggingface.co/datasets/dariodemh/iusgraph/resolve/main/iusgraph.db"


def _ssl_context() -> ssl.SSLContext:
    try:
        import certifi  # type: ignore

        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def _run_sync_db(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="iusgraph-engine sync-db")
    parser.add_argument("--dest", type=Path, required=True, help="Ruta destino para iusgraph.db")
    parser.add_argument("--url", default=DEFAULT_HF_DB_URL, help="URL directa de iusgraph.db")
    args = parser.parse_args(argv)

    dest: Path = args.dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".db.tmp")

    req = urllib.request.Request(
        args.url,
        headers={"User-Agent": "IusGraph-Desktop/0.5"},
    )
    ctx = _ssl_context()
    with urllib.request.urlopen(req, context=ctx, timeout=120) as resp, tmp.open("wb") as out:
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
    size_kb = dest.stat().st_size // 1024
    print(f"Base actualizada en {dest} ({size_kb} KB).", flush=True)
    return 0


def main() -> int:
    multiprocessing.freeze_support()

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

    from iusgraph.cli import main as cli_main

    return int(cli_main(argv))


if __name__ == "__main__":
    raise SystemExit(main())
