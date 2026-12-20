"""URL personal del MCP global: el servidor usa la API-KEY de BCN registrada para el `?u=<código>` de la URL."""

import json
import shutil
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from iusgraph import claves_personales, fuentes_vivo
from iusgraph.compiler import compile_vault
from iusgraph.mcp_server import create_mcp_server

ROOT = Path(__file__).resolve().parents[1]


def test_registrar_es_idempotente_y_no_acepta_basura(tmp_path, monkeypatch):
    monkeypatch.setenv("IUSGRAPH_HOME", str(tmp_path))
    c1 = claves_personales.registrar("clave-bcn-123456")
    assert claves_personales.registrar(" clave-bcn-123456 ") == c1
    assert claves_personales.registrar("otra-clave-98765") != c1
    assert claves_personales.clave_de(c1) == "clave-bcn-123456"
    assert claves_personales.clave_de("no-existe") is None and claves_personales.clave_de(None) is None
    assert "clave-bcn-123456" not in c1
    for mala in ("", "corta", "con espacio adentro"):
        with pytest.raises(ValueError):
            claves_personales.registrar(mala)


def _rpc(client: TestClient, url: str, metodo: str, params: dict, sesion: str | None, n: int):
    h = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
    if sesion:
        h["Mcp-Session-Id"] = sesion
    r = client.post(url, headers=h, json={"jsonrpc": "2.0", "id": n, "method": metodo, "params": params})
    assert r.status_code == 200, r.text
    datos = [json.loads(l[5:]) for l in r.text.splitlines() if l.startswith("data:")] or [r.json()]
    return r.headers.get("mcp-session-id") or sesion, datos[-1]


def test_la_url_personal_hace_llegar_la_clave_a_la_herramienta(tmp_path, monkeypatch):
    monkeypatch.setenv("IUSGRAPH_HOME", str(tmp_path / "home"))
    vault = tmp_path / "vault"
    shutil.copytree(ROOT / "vault", vault)
    compile_vault(vault, tmp_path / "dist")
    vistas: list[str] = []

    def falso(pais, **kw):
        vistas.append(kw.get("bcn_api_key"))
        return {"ok": True}

    monkeypatch.setattr(fuentes_vivo, "buscar_norma_externa", falso)
    codigo = claves_personales.registrar("clave-personal-bcn")
    server = create_mcp_server(tmp_path / "dist" / "iusgraph.db")
    with TestClient(server.streamable_http_app(), base_url="http://127.0.0.1:8000") as client:
        for url, esperado in ((f"/mcp?u={codigo}", "clave-personal-bcn"), ("/mcp", None), ("/mcp?u=desconocido", None)):
            sesion, _ = _rpc(client, url, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                                         "clientInfo": {"name": "t", "version": "0"}}, None, 1)
            _, res = _rpc(
                client, url, "tools/call",
                {"name": "consultar", "arguments": {"accion": "buscar_norma_externa", "pais": "cl", "params": {"nombre": "x"}}},
                sesion, 2,
            )
            assert "error" not in res, res
            assert vistas[-1] == esperado
        # la clave explícita del agente manda sobre la de la URL
        sesion, _ = _rpc(client, f"/mcp?u={codigo}", "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                                                      "clientInfo": {"name": "t", "version": "0"}}, None, 1)
        _rpc(
            client, f"/mcp?u={codigo}", "tools/call",
            {"name": "consultar", "arguments": {"accion": "buscar_norma_externa", "pais": "cl", "params": {"nombre": "x", "bcn_api_key": "explicita-123"}}},
            sesion, 2,
        )
        assert vistas[-1] == "explicita-123"


def test_servidor_global_sin_sesion_acepta_un_id_vencido(tmp_path, monkeypatch):
    """Tras un redespliegue, el chat sigue mandando su mcp-session-id viejo: debe funcionar igual."""
    monkeypatch.setenv("IUSGRAPH_HOME", str(tmp_path / "home"))
    vault = tmp_path / "vault"
    shutil.copytree(ROOT / "vault", vault)
    compile_vault(vault, tmp_path / "dist")
    server = create_mcp_server(tmp_path / "dist" / "iusgraph.db")
    with TestClient(server.streamable_http_app(stateless_http=True), base_url="http://127.0.0.1:8000") as client:
        _, res = _rpc(client, "/mcp", "tools/list", {}, "sesion-de-antes-del-redespliegue", 1)
        assert "error" not in res and res["result"]["tools"], res
