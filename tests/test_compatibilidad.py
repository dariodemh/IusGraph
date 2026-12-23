"""El MCP tiene que entenderlo cualquier cliente, también los que solo admiten una parte de JSON Schema."""

import asyncio
import json
import subprocess
import sys
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from iusgraph import ligero
from iusgraph.compiler import compile_vault
from iusgraph.mcp_server import create_mcp_server

# Lo que la API de Gemini documenta para declarar funciones
ADMITIDAS = {"type", "format", "description", "nullable", "enum", "maxItems", "minItems", "properties", "required", "items"}


@pytest.fixture(scope="module")
def servidor(tmp_path_factory):
    d = tmp_path_factory.mktemp("compat")
    compile_vault(Path("vault"), d)
    return create_mcp_server(d / "iusgraph.db", proposals_dir=d / "p", vault_dir=d / "v")


def _recorrer(nodo, ruta):
    assert set(nodo) <= ADMITIDAS, (ruta, set(nodo) - ADMITIDAS)
    assert isinstance(nodo["type"], str), ruta
    if nodo["type"] == "object":
        assert nodo["properties"], f"{ruta}: objeto sin campos"
        for k, v in nodo["properties"].items():
            _recorrer(v, f"{ruta}.{k}")
    if nodo["type"] == "array":
        _recorrer(nodo["items"], ruta + "[]")


def test_esquemas_que_entiende_gemini(servidor):
    herramientas = asyncio.run(servidor.list_tools())
    assert [t.name for t in herramientas] == ["consultar", "proponer"]
    for t in herramientas:
        assert len(t.description) <= 2048  # más allá, algunos clientes lo cortan
        _recorrer(t.model_dump(by_alias=True)["inputSchema"], t.name)


def test_acepta_un_cliente_que_solo_lee_json(servidor):
    app = servidor.streamable_http_app(stateless_http=True, json_response=True)
    with TestClient(app, base_url="http://127.0.0.1:8000") as c:
        def pide(args):
            r = c.post("/mcp", headers={"Accept": "application/json"}, json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "consultar", "arguments": args}})
            assert r.status_code == 200 and r.headers["content-type"].startswith("application/json")
            res = r.json()["result"]
            assert not res.get("isError"), res
            return json.loads(res["content"][0]["text"])

        # Valores que algunos modelos mandan con otro tipo, o vacíos
        assert pide({"accion": "norma", "norma_id": 27287, "articulos": 158, "pregunta": None, "params": None}) == pide({"accion": "norma", "norma_id": "27287", "articulos": ["158"]})
        assert "error" not in pide({"accion": "wikis", "params": "{}"})


def test_las_respuestas_no_se_desbordan():
    grande = {"articulos": [{"id": str(i), "texto": "x" * 5000} for i in range(40)]}
    vistos, offset = [], 0
    while True:
        r = ligero.aligerar("norma", grande, offset=offset)
        assert len(json.dumps(r)) < 32_000
        vistos += [a["id"] for a in r["articulos"]]
        if "siguiente_offset" not in r:
            break
        offset = r["siguiente_offset"]["articulos"]
    assert vistos == [str(i) for i in range(40)]


def test_cada_definicion_va_una_sola_vez():
    d = [{"termino": "Cajero", "definido_en": f"pe/x/1/art/2@{a}-01-01", "usos": 1} for a in (2014, 2019, 2016)]
    r = {"resultados": [{"articulo": {"id": str(i)}, "definiciones_usadas": list(d)} for i in range(3)]}
    salida = [x for q in ligero.aligerar("concepto", r)["resultados"] for x in q.get("definiciones_usadas", [])]
    assert [x["definido_en"] for x in salida] == ["pe/x/1/art/2@2019-01-01"]


def test_sin_el_extra_mcp_la_linea_de_comandos_funciona():
    """La web se publica desde una instalación mínima, sin `mcp` ni `pydantic`."""
    codigo = "import sys; sys.modules['pydantic'] = sys.modules['mcp'] = None; from iusgraph.cli import main"
    subprocess.run([sys.executable, "-c", codigo], check=True)
