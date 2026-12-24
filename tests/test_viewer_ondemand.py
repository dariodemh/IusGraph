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


def test_el_buscador_entiende_un_numero_de_articulo(tmp_path):
    """«art. 1361 del código civil» y «artículo 2.21.1.3.13 decreto 2555» llevan al artículo, no a normas parecidas."""
    import re
    import shutil
    import subprocess

    import pytest

    from iusgraph.viewer import html_del_visor

    node = shutil.which("node")
    if not node:
        pytest.skip("sin node")
    html = html_del_visor()
    trozos = [re.search(p, html, re.S).group(0) for p in (
        r"const nz=[^\n]+", r"const HUECAS=[^\n]+", r"const raiz=[^\n]+", r"const sinMiles=[^\n]+", r"function tokens\([^\n]+",
        r"const tiene=[^\n]+", r"function puntos\([^\n]+", r"const numN=.*?\n(?=function buscarTodo)")]
    prueba = "\n".join(trozos) + """
const N=new Map([['pe/dl/295',{titulo:'Código Civil'}],['co/decreto/410-1971',{titulo:'Código de Comercio'}],['co/decreto/2555-2010',{titulo:'Decreto 2555 de 2010'}],['cl/dfl/3-2021',{titulo:'DFL 3 / Ley 19.496'}]]);
const IDX=[['pe/dl/295','1361'],['co/decreto/410-1971','1361'],['co/decreto/2555-2010','2.21.1.3.13'],['cl/dfl/3-2021','17 N']].map(([nid,num])=>({nid,num}));
console.log(JSON.stringify(['art. 1361 del código civil','artículo 1361','2.21.1.3.13','artículo 2.21.1.3.13 decreto 2555','artículo 17 N ley 19496','artículo 9 del código civil','ley 27287'].map(q=>porNumero(q).map(a=>a.nid))));
"""
    (tmp_path / "p.js").write_text(prueba, encoding="utf-8")
    salida = subprocess.run([node, str(tmp_path / "p.js")], capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert salida.returncode == 0, salida.stderr
    assert json.loads(salida.stdout) == [
        ["pe/dl/295"], ["pe/dl/295", "co/decreto/410-1971"], ["co/decreto/2555-2010"], ["co/decreto/2555-2010"], ["cl/dfl/3-2021"], [], []]
