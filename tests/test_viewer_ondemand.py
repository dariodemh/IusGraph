"""Pruebas de modo bajo demanda por defecto para el visor local y CLI."""

from __future__ import annotations

import json
import socket
import threading
import time
import urllib.request
from pathlib import Path

from iusgraph.compiler import compile_vault
from iusgraph.viewer import serve_local_viewer


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def test_viewer_on_demand_flag_overrides_existing_local_db(tmp_path: Path) -> None:
    """Incluso si existe un iusgraph.db local, on_demand=True fuerza el modo bajo demanda."""
    dist_dir = tmp_path / "dist"
    compile_vault(Path("vault"), dist_dir)
    db_path = dist_dir / "iusgraph.db"
    assert db_path.exists() and db_path.stat().st_size >= 4096

    cache_dir = tmp_path / "web_cache"
    port = _free_port()
    t = threading.Thread(
        target=serve_local_viewer,
        kwargs={
            "db_path": db_path,
            "host": "127.0.0.1",
            "port": port,
            "open_browser": False,
            "cache_dir": cache_dir,
            "on_demand": True,
        },
        daemon=True,
    )
    t.start()

    url = f"http://127.0.0.1:{port}/api/mode"
    payload = None
    for _ in range(40):
        try:
            with urllib.request.urlopen(url, timeout=1) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
                break
        except Exception:
            time.sleep(0.05)

    assert payload is not None, "El visor local no respondió en /api/mode"
    assert payload["mode"] == "ondemand"
    assert Path(payload["cache_dir"]) == cache_dir
    assert cache_dir.exists()


def test_viewer_offline_mode_when_on_demand_false(tmp_path: Path) -> None:
    """Cuando on_demand=False y existe db_path válido, el visor usa modo offline."""
    dist_dir = tmp_path / "dist"
    compile_vault(Path("vault"), dist_dir)
    db_path = dist_dir / "iusgraph.db"

    port = _free_port()
    t = threading.Thread(
        target=serve_local_viewer,
        kwargs={
            "db_path": db_path,
            "host": "127.0.0.1",
            "port": port,
            "open_browser": False,
            "on_demand": False,
        },
        daemon=True,
    )
    t.start()

    url = f"http://127.0.0.1:{port}/api/mode"
    payload = None
    for _ in range(40):
        try:
            with urllib.request.urlopen(url, timeout=1) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
                break
        except Exception:
            time.sleep(0.05)

    assert payload is not None
    assert payload["mode"] == "offline"
    assert Path(payload["db"]) == db_path
