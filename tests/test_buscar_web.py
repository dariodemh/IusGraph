"""El buscador del sitio pregunta por el texto de los artículos, no solo por su título."""

from __future__ import annotations

import json
import socket
import threading
import time
import urllib.request
from pathlib import Path

import pytest

from iusgraph import buscar_web
from iusgraph.compiler import compile_vault
from iusgraph.viewer import serve_local_viewer


@pytest.fixture(scope="module")
def db(tmp_path_factory) -> Path:
    d = tmp_path_factory.mktemp("d")
    compile_vault(Path("vault"), d)
    return d / "iusgraph.db"


def test_encuentra_por_el_texto_y_por_el_numero(db: Path):
    r = buscar_web.buscar(db, "¿pueden cobrarme comisión por pagar antes mi préstamo?")["articulos"]
    assert r and all(a["titulo"] and "@" in a["id"] and a["norma_id"] in a["id"] for a in r)
    assert buscar_web.buscar(db, "artículo 17 de la Ley de Títulos Valores del Perú")["articulos"][0]["id"].startswith("pe/ley/27287/art/17@")
    assert buscar_web.buscar(db, "xqzt")["articulos"] == []


@pytest.mark.parametrize("crudo", [b"", b"[]", b"{}", b'{"pregunta": ""}', b'{"pregunta": 3}', b'{"pregunta": "' + b"a" * 5000 + b'"}'])
def test_rechaza_lo_que_no_es_una_pregunta(crudo: bytes):
    with pytest.raises(ValueError):
        buscar_web.leer(crudo)


def test_ruta_para_el_sitio(db: Path):
    pytest.importorskip("starlette")
    from starlette.applications import Starlette
    from starlette.testclient import TestClient

    class Servidor(Starlette):
        def custom_route(self, ruta, methods):
            return lambda f: self.add_route(ruta, f, methods=methods)

    s = Servidor()
    buscar_web.registrar_buscador(s, db, buscar_web.limite_por_hora(2))
    c = TestClient(s)
    assert c.options("/buscar").headers["access-control-allow-origin"] == "*"
    r = c.post("/buscar", json={"pregunta": "pagaré"})
    assert r.status_code == 200 and r.json()["articulos"] and r.headers["cache-control"] == "no-store"
    assert c.post("/buscar", content=b"x").status_code == 400
    assert c.post("/buscar", json={"pregunta": "pagaré"}).status_code == 200
    assert c.post("/buscar", json={"pregunta": "pagaré"}).status_code == 429


def test_el_visor_local_responde_sin_salir_de_la_computadora(db: Path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        puerto = s.getsockname()[1]
    threading.Thread(target=serve_local_viewer, kwargs={"db_path": db, "host": "127.0.0.1", "port": puerto, "open_browser": False}, daemon=True).start()
    pide = urllib.request.Request(f"http://127.0.0.1:{puerto}/buscar", data=json.dumps({"pregunta": "pagaré"}).encode(), method="POST")
    for _ in range(100):
        try:
            with urllib.request.urlopen(pide, timeout=5) as r:
                assert json.loads(r.read())["articulos"]
                return
        except ConnectionError:
            time.sleep(0.1)
        except urllib.error.URLError as e:
            if not isinstance(e.reason, ConnectionError):
                raise
            time.sleep(0.1)
    raise AssertionError("El visor local no respondió")


def test_la_pagina_de_privacidad_se_publica_y_se_enlaza(db: Path, tmp_path: Path):
    from iusgraph.viewer import export_static_web

    export_static_web(db, tmp_path)
    es, en = ((tmp_path / r / "index.html").read_text(encoding="utf-8") for r in ("es/privacidad", "en/privacy"))
    assert "Tu pregunta viaja al servidor" in es and "Your question travels" in en
    assert "[[" not in es + en and "@privacidad@" not in es + en
    assert 'href="../es/privacidad/"' in (tmp_path / "es/index.html").read_text(encoding="utf-8")
