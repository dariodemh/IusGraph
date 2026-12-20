"""Pruebas para normas_externas en 1 llamada MCP, paginación anti-truncamiento, parser intra CL/CO e ingesta local."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from starlette.testclient import TestClient

from iusgraph import fuentes_vivo, ingesta_externa, mcp_server
from iusgraph.compiler import compile_vault
from iusgraph.intra.extractor import extraer_relaciones
from iusgraph.observaciones import LocalStore
from iusgraph.validator import validate_vault

VAULT = Path(__file__).resolve().parents[1] / "vault"


def _rpc(client, metodo: str, params: dict, n: int = 1) -> dict:
    r = client.post(
        "/mcp",
        headers={"Accept": "application/json, text/event-stream", "Content-Type": "application/json"},
        json={"jsonrpc": "2.0", "id": n, "method": metodo, "params": params},
    )
    assert r.status_code == 200, r.text
    datos = [json.loads(ln[5:]) for ln in r.text.splitlines() if ln.startswith("data:")] or [r.json()]
    return datos[-1]


def _tool_json(rpc_res: dict) -> dict:
    assert "error" not in rpc_res, rpc_res
    return json.loads(rpc_res["result"]["content"][0]["text"])


def test_mcp_proponer_normas_externas_y_relaciones_en_una_sola_llamada(tmp_path: Path):
    dist = tmp_path / "dist"
    compile_vault(VAULT, dist)
    db = dist / "iusgraph.db"
    store = LocalStore(tmp_path / "local")
    enviados: list[dict] = []

    def fake_enviar(archivos, titulo, cuerpo):
        enviados.append({"archivos": archivos, "titulo": titulo, "cuerpo": cuerpo})
        return {"enviada": True, "pull_request": "https://example/pr/1"}

    server = mcp_server.create_mcp_server(db, proposals_dir=tmp_path / "p", vault_dir=tmp_path / "empty_vault", store=store, enviar=fake_enviar)
    with TestClient(server.streamable_http_app(stateless_http=True), base_url="http://127.0.0.1:8000") as client:
        res = _tool_json(
            _rpc(
                client,
                "tools/call",
                {
                    "name": "proponer",
                    "arguments": {
                        "normas_externas": [
                            {
                                "pais": "cl",
                                "norma_id": "cl/ley/21521",
                                "titulo": "Ley Fintec",
                                "tipo_dispositivo": "LEY",
                                "id_norma": "1187323",
                                "materias": ["materia/fintech"],
                            },
                            {
                                "pais": "co",
                                "norma_id": "co/ley/1676-2013",
                                "titulo": "Ley de Garantías Mobiliarias",
                                "tipo_dispositivo": "LEY",
                                "tipo": "ley",
                                "numero": "1676",
                                "anio": 2013,
                                "materias": ["materia/financiero"],
                            },
                        ],
                        "relaciones": {
                            "candidatas": [
                                {
                                    "origen_id": "cl/ley/21521",
                                    "destino_id": "pe/res-smv/045-2021-smv-02",
                                    "tipo": "EQUIVALENTE_FUNCIONAL",
                                    "ancla_en": "ninguna",
                                    "justificacion": "Ambas regulan financiamiento participativo (crowdfunding).",
                                },
                                {
                                    "origen_id": "pe/dl/1400/art/19@2018-09-10",
                                    "destino_id": "co/ley/1676-2013/art/38@2013-08-20",
                                    "tipo": "EQUIVALENTE_FUNCIONAL",
                                    "ancla_en": "ninguna",
                                    "justificacion": "Registro electrónico de garantías mobiliarias.",
                                },
                            ]
                        },
                        "enviar_ahora": True,
                    },
                },
            )
        )
        assert res["ok"] is True, res
        assert res["total_revisiones_creadas"] == 3
        assert len(enviados) == 1
        rutas = list(enviados[0]["archivos"])
        assert len(rutas) == 3
        assert any("prop-solicitud-norma-externa-" in r for r in rutas)


def test_mcp_obtener_norma_externa_pagina_normas_largas_sin_truncar_articulos(tmp_path: Path, monkeypatch):
    dist = tmp_path / "dist"
    compile_vault(VAULT, dist)
    db = dist / "iusgraph.db"
    store = LocalStore(tmp_path / "local")

    fake_norma = {
        "fuente": "BCN LeyChile (Chile)",
        "fuente_oficial": "https://www.leychile.cl/Navegar?idNorma=1187323",
        "id_norma": "1187323",
        "norma_id_sugerido": "cl/ley/21521",
        "titulo": "Ley Fintec",
        "version_a": "2023-02-03",
        "total_articulos": 40,
        "articulos": [
            {
                "numero": str(i),
                "estado": "VIGENTE",
                "version_desde": "2023-02-03",
                "articulo_id_sugerido": f"cl/ley/21521/art/{i}",
                "texto": f"Texto íntegro completo del artículo {i}.",
            }
            for i in range(1, 41)
        ],
    }
    monkeypatch.setattr(fuentes_vivo, "obtener_norma_externa", lambda *a, **k: fake_norma)

    server = mcp_server.create_mcp_server(db, proposals_dir=tmp_path / "p", vault_dir=tmp_path / "v", store=store)
    with TestClient(server.streamable_http_app(stateless_http=True), base_url="http://127.0.0.1:8000") as client:
        r1 = _tool_json(
            _rpc(
                client,
                "tools/call",
                {
                    "name": "consultar",
                    "arguments": {"accion": "obtener_norma_externa", "pais": "cl", "params": {"id_norma": "1187323"}},
                },
            )
        )
        assert r1["total_articulos_norma"] == 40
        assert len(r1["articulos"]) == 25
        assert len(r1["indice_norma"]) == 40
        assert r1["paginacion"]["siguiente_offset"] == 25
        assert r1["articulos"][0]["texto"] == "Texto íntegro completo del artículo 1."

        r2 = _tool_json(
            _rpc(
                client,
                "tools/call",
                {
                    "name": "consultar",
                    "arguments": {
                        "accion": "obtener_norma_externa",
                        "pais": "cl",
                        "params": {"id_norma": "1187323", "offset": 25, "limite": 25},
                    },
                },
                2,
            )
        )
        assert len(r2["articulos"]) == 15
        assert r2["paginacion"]["siguiente_offset"] is None


def test_parser_intra_chile_no_asigna_prefijo_peru():
    normas = [
        {"id": "pe/dl/635", "jurisdiccion": "pe", "titulo": "Código Penal"},
        {"id": "cl/dl/211", "jurisdiccion": "cl", "titulo": "Decreto Ley 211"},
        {"id": "cl/ley/18045", "jurisdiccion": "cl", "titulo": "Ley de Mercado de Valores"},
        {"id": "cl/dfl/3-1997", "jurisdiccion": "cl", "titulo": "Ley General de Bancos"},
    ]
    articulos = [
        {
            "id": "cl/dl/211/art/3@2023-08-17",
            "norma_id": "cl/dl/211",
            "jurisdiccion": "cl",
            "numero_articulo": "3",
            "vigente_desde": "2023-08-17",
            "contenido_md": (
                "Artículo 3.- Conforme a lo dispuesto en el artículo 10 de la Ley N° 18.045, "
                "el artículo 5 del D.F.L. N° 3, el artículo 20 de la Ley N° 19.880 y el artículo 285 del Código Penal."
            ),
        },
        {
            "id": "cl/ley/18045/art/10@2023-02-03",
            "norma_id": "cl/ley/18045",
            "jurisdiccion": "cl",
            "numero_articulo": "10",
            "vigente_desde": "2023-02-03",
            "contenido_md": "Artículo 10.- Información esencial.",
        },
        {
            "id": "cl/dfl/3-1997/art/5@2023-02-03",
            "norma_id": "cl/dfl/3-1997",
            "jurisdiccion": "cl",
            "numero_articulo": "5",
            "vigente_desde": "2023-02-03",
            "contenido_md": "Artículo 5.- Bancos.",
        },
    ]
    out = extraer_relaciones(articulos, normas=normas)
    destinos = {a["destino_id"] for a in out["aristas"]}
    no_res = {r.get("norma_destino_id") for r in out["no_resueltas"]}
    assert "cl/ley/18045/art/10@2023-02-03" in destinos
    assert "cl/dfl/3-1997/art/5@2023-02-03" in destinos
    assert "cl/ley/19880" in no_res
    assert not any(str(x or "").startswith("pe/") for x in destinos | no_res)


def test_ingesta_externa_deduplica_slugs_y_pasa_validador(tmp_path: Path, monkeypatch):
    vault = tmp_path / "vault"
    shutil.copytree(VAULT, vault)

    fake_cl = {
        "fuente": "BCN LeyChile (Chile)",
        "fuente_oficial": "https://www.leychile.cl/Navegar?idNorma=261427",
        "id_norma": "261427",
        "norma_id_sugerido": "cl/ley/20190",
        "tipo": "Ley",
        "numero": "20190",
        "titulo": "Ley 20.190 — Prenda sin Desplazamiento",
        "version_a": "2023-08-17",
        "norma_derogada": False,
        "articulos": [
            {"numero": "1", "estado": "VIGENTE", "version_desde": "2007-06-05", "texto": "Artículo primero de ley principal."},
            {"numero": "1", "estado": "VIGENTE", "version_desde": "2007-06-05", "texto": "Artículo primero de ley anidada en art. 14."},
            {"numero": "2", "estado": "DEROGADO", "version_desde": "2007-06-05", "texto": "Derogado."},
        ],
    }
    monkeypatch.setattr(fuentes_vivo, "obtener_norma_externa", lambda *a, **k: fake_cl)
    res = ingesta_externa.ingestar_norma_externa(
        vault,
        pais="cl",
        id_norma="261427",
        materias=["materia/financiero"],
    )
    assert res["ok"] is True
    assert res["articulos_escritos"] == 2
    assert res["omitidos_derogados"] == 1
    assert validate_vault(vault) == []
