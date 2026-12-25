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


def test_sin_clave_se_le_explica_como_obtenerla(tmp_path, monkeypatch):
    """Quien pide una norma chilena sin clave recibe los pasos: escribirla en el chat o guardarla. En una propuesta nunca queda escrita."""
    monkeypatch.setenv("IUSGRAPH_HOME", str(tmp_path))
    monkeypatch.delenv("IUSGRAPH_BCN_API_KEY", raising=False)
    compile_vault(ROOT / "vault", tmp_path)
    servidor = create_mcp_server(tmp_path / "iusgraph.db", proposals_dir=tmp_path / "p", vault_dir=tmp_path / "v")
    con = claves_personales.registrar("clave-bcn-123456")
    def sin_red(_):
        raise fuentes_vivo.FuenteNoDisponible("sin red")

    monkeypatch.setattr(fuentes_vivo, "_get_bcn", sin_red)
    with TestClient(servidor.streamable_http_app(stateless_http=True, json_response=True), base_url="http://127.0.0.1:8000") as c:
        def llama(url, nombre, args):
            r = _rpc(c, url, "tools/call", {"name": nombre, "arguments": args}, None, 1)[1]["result"]
            assert not r.get("isError"), r
            return json.loads(r["content"][0]["text"])

        r = llama("/mcp", "consultar", {"accion": "buscar_norma_externa", "pais": "cl", "params": {"numero": "20009", "tipo": "ley"}})
        assert r["falta_clave"] and "/participa/#leychile" in r["pide_al_usuario"] and "Péguela en este chat" in r["pide_al_usuario"] and "params.bcn_api_key" in r["motivo"]
        norma = {"pais": "cl", "norma_id": "cl/ley/20009", "titulo": "Ley 20.009", "tipo_dispositivo": "ley", "tipo": "ley", "numero": "20009", "materias": []}
        borrador = {"normas_externas": [norma], "enviar_ahora": False}
        assert "#leychile" in llama("/mcp", "proponer", borrador)["falta_clave_chile"]
        assert "falta_clave_chile" not in llama(f"/mcp?u={con}", "proponer", borrador)
        r = llama("/mcp", "proponer", {**borrador, "normas_externas": [{**norma, "tipo_dispositivo": "LEY", "bcn_api_key": "secreta-del-chat-1"}]})
        assert "falta_clave_chile" not in r and r["revisiones_creadas"] and "secreta-del-chat-1" not in json.dumps(r)
    assert not [f for f in tmp_path.rglob("*") if f.is_file() and b"secreta-del-chat-1" in f.read_bytes()]
