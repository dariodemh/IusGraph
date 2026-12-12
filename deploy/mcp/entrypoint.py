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

from iusgraph.mcp_server import create_mcp_server

HF_REPO = os.environ.get("IUSGRAPH_HF_REPO", "dariodemh/iusgraph")
HF_DB_URL = f"https://huggingface.co/datasets/{HF_REPO}/resolve/main/iusgraph.db"
DB_PATH = Path(os.environ.get("IUSGRAPH_DB_PATH", "/data/iusgraph.db"))
REFRESH_SECONDS = int(os.environ.get("IUSGRAPH_REFRESH_SECONDS", "3600"))
HOST = os.environ.get("HOST", "0.0.0.0")
PORT = int(os.environ.get("PORT", "80"))


def _remote_etag() -> str | None:
    req = urllib.request.Request(HF_DB_URL, method="HEAD", headers={"User-Agent": "IusGraph-MCP-Public/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.headers.get("ETag") or resp.headers.get("X-Linked-Etag")
    except Exception:
        return None


def sync_db(force: bool = False) -> None:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    etag_file = DB_PATH.with_suffix(".etag")
    local_etag = etag_file.read_text(encoding="utf-8").strip() if etag_file.exists() else None
    remote_etag = _remote_etag()

    needs = force or not DB_PATH.exists() or (remote_etag and local_etag and remote_etag != local_etag)
    if not needs:
        return

    print(f"[iusgraph-mcp] Descargando {HF_DB_URL} -> {DB_PATH} ...", file=sys.stderr, flush=True)
    tmp = DB_PATH.with_suffix(".db.tmp")
    urllib.request.urlretrieve(HF_DB_URL, tmp)
    tmp.replace(DB_PATH)
    if remote_etag:
        etag_file.write_text(remote_etag, encoding="utf-8")
    print(f"[iusgraph-mcp] Base lista ({DB_PATH.stat().st_size // 1024} KB).", file=sys.stderr, flush=True)


def _refresh_loop() -> None:
    while True:
        time.sleep(REFRESH_SECONDS)
        try:
            sync_db(force=False)
        except Exception as exc:
            print(f"[iusgraph-mcp] Error refrescando DB: {exc}", file=sys.stderr, flush=True)


def main() -> None:
    sync_db(force=not DB_PATH.exists())
    if REFRESH_SECONDS > 0:
        threading.Thread(target=_refresh_loop, daemon=True).start()

    server = create_mcp_server(DB_PATH)
    print(f"[iusgraph-mcp] Sirviendo Streamable HTTP público en http://{HOST}:{PORT}/mcp", file=sys.stderr, flush=True)
    server.run(transport="streamable-http", host=HOST, port=PORT)


if __name__ == "__main__":
    main()
