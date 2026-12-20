"""Regresión de robustez del servidor MCP (wikis remotas/parciales, buzón, FTS5, jurisprudencia, staging y comparar)."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from iusgraph import consultas, herramientas, mcp_server
from iusgraph.compiler import compile_vault
from iusgraph.observaciones import LocalStore
from iusgraph.proposals import aplicar_propuesta
from iusgraph.revisiones import Revisiones

VAULT = Path(__file__).resolve().parents[1] / "vault"


def _db(tmp_path: Path) -> Path:
    dist = tmp_path / "dist"
    compile_vault(VAULT, dist)
    return dist / "iusgraph.db"


def test_wiki_preparar_remoto_y_parcial_preserva_contenido_y_metadatos(tmp_path: Path):
    """En el MCP público no existe vault/ en disco: wiki_preparar debe leer la wiki desde iusgraph.db
    y preservar síntesis, subcapítulos previos, materias, jurisdicciones y enlaces."""
    db = _db(tmp_path)
    store = LocalStore(tmp_path / "local")
    # Simula contenedor Docker sin vault/
    rev = Revisiones(tmp_path / "vault_inexistente", tmp_path / "proposals", store)
    res = herramientas.wiki_preparar(
        db,
        rev,
        slug="coopac-pe",
        subcapitulos=[{"id": "prueba-subcap", "titulo": "Nuevo subcapítulo", "contenido_md": "Contenido de prueba."}],
    )
    assert res.get("revision_id")
    cambio = res["cambios"][0]
    assert cambio["op"] == "actualizar"
    # Confirmar y leer archivo completo generado
    conf = rev.confirmar(res["revision_id"], "aprobar", "sin_observaciones")
    assert conf["ok"]
    md = Path(conf["archivos_escritos"][0]).read_text(encoding="utf-8")
    assert "Pendiente: la síntesis" not in md
    assert "coopac-solo-socios" in md
    assert "prueba-subcap" in md
    assert "materia/financiero/sistema-financiero" in md
    assert "- pe" in md
    assert "wiki/entidades-financieras-pe" in md


def test_relaciones_remoto_destino_vault_es_aplicable_por_aplicar_propuesta(tmp_path: Path):
    """relaciones_preparar(destino='vault') en modo buzón remoto genera un JSON con proposal_id y acciones
    que aplicar_propuesta aplica correctamente a vault/."""
    db = _db(tmp_path)
    store = LocalStore(tmp_path / "local")
    enviados: dict[str, str] = {}
    rev = Revisiones(
        tmp_path / "empty_vault",
        tmp_path / "proposals",
        store,
        enviar=lambda archivos, titulo, cuerpo: (enviados.update(archivos), {"enviada": True})[1],
    )
    prep = herramientas.relaciones_preparar(
        db,
        rev,
        candidatas=[
            {
                "origen_id": "pe/ds/115-2025-pcm",
                "destino_id": "pe/ley/31814",
                "tipo": "REGLAMENTA",
                "ancla_en": "ninguna",
                "justificacion": "Reglamenta la Ley 31814.",
            }
        ],
        destino="vault",
    )
    assert prep.get("revision_id")
    conf = rev.confirmar(prep["revision_id"], "aprobar", "sin_observaciones")
    assert conf["ok"] and len(enviados) == 1

    ruta, contenido = next(iter(enviados.items()))
    rec = json.loads(contenido)
    assert rec["proposal_id"]
    assert rec["acciones"] and rec["acciones"][0]["entradas"]

    pdir = tmp_path / "apply_props"
    pdir.mkdir()
    pid = Path(ruta).stem
    (pdir / f"{pid}.json").write_text(contenido, encoding="utf-8")
    apply_vault = tmp_path / "apply_vault"
    ap = aplicar_propuesta(pid, vault_dir=apply_vault, proposals_dir=pdir)
    assert ap["ok"]
    assert (apply_vault / "aristas" / "aristas-agente.md").exists()


def test_jurisprudencia_por_linaje_no_duplica_resoluciones(tmp_path: Path):
    """Una resolución listada en articulos_vinculados y citas_articulos aparece una sola vez."""
    db = _db(tmp_path)
    jurs = consultas.jurisprudencia_por_linaje(db, "pe/dl/1256/prov/14", "pe/dl/1256/art/14@2016-12-09")
    ids = [j["id"] for j in jurs]
    assert len(ids) == len(set(ids))
    assert "pe/jur/indecopi-sel/0388-2018-sel-indecopi" in ids
    # Conserva la numeracion_citada de citas_articulos
    sel_388 = next(j for j in jurs if j["id"] == "pe/jur/indecopi-sel/0388-2018-sel-indecopi")
    assert sel_388["numeracion_citada"]


def test_listar_revisiones_pendientes_devuelve_ids_y_purga_expiradas(tmp_path: Path):
    store = LocalStore(tmp_path / "local")
    rev = Revisiones(tmp_path / "v", tmp_path / "p", store)
    r1 = rev.preparar(proceso="arista", resumen="Activa", acciones=[])
    # Crear una revisión expirada en disco
    store.pendientes_dir.mkdir(parents=True, exist_ok=True)
    exp_path = store.pendientes_dir / "rev-20200101T000000Z-deadbe.json"
    exp_path.write_text(
        json.dumps(
            {
                "id": "rev-20200101T000000Z-deadbe",
                "proceso": "articulo",
                "resumen": "Expirada",
                "preparado_en": "2020-01-01T00:00:00+00:00",
                "expira_en": (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(),
                "acciones": [],
            }
        ),
        encoding="utf-8",
    )
    pend = rev.pendientes()
    assert len(pend) == 1
    assert pend[0]["revision_id"] == r1["revision_id"]
    assert not exp_path.exists()


def test_buscar_texto_relaja_a_or_en_consultas_multipalabra(tmp_path: Path):
    db = _db(tmp_path)
    res = mcp_server.query_buscar_texto(db, "inteligencia artificial barrera burocratica", limite=5)
    assert res["modo_coincidencia"] == "amplia_or"
    total = sum(len(v) for v in res["resultados"].values())
    assert total > 0


def test_comparar_jurisdicciones_acota_articulos_y_agrega_conteos(tmp_path: Path):
    db = _db(tmp_path)
    res = mcp_server.query_comparar_jurisdicciones(
        db, "materia/financiero", jurisdicciones=["pe", "co"], limite_articulos_por_jurisdiccion=3
    )
    for jur, bloque in res["por_jurisdiccion"].items():
        assert len(bloque["articulos"]) <= 3
        assert "articulos_total" in bloque
        for n in bloque["normas"]:
            assert "articulos_en_materia" in n


def test_lote_preparar_soporta_jurisprudencia_y_wikis(tmp_path: Path):
    db = _db(tmp_path)
    store = LocalStore(tmp_path / "local")
    rev = Revisiones(tmp_path / "empty_vault", tmp_path / "proposals", store)
    res = herramientas.lote_preparar(
        db,
        rev,
        jurisprudencia=[
            {
                "jurisprudencia_id": "pe/jur/indecopi-sel/9999-2026-sel-indecopi",
                "organo": "Sala Especializada en Eliminación de Barreras Burocráticas",
                "expediente": "9999-2026/CEB",
                "fecha_resolucion": "2026-06-01",
                "materias": ["materia/libre-competencia/barreras-burocraticas"],
                "ratio_decidendi_resumen": "Resumen de prueba.",
                "contenido_md": "# Resolución 9999-2026\n\nContenido.",
                "fuente_oficial": "INDECOPI",
            }
        ],
        wikis=[
            {
                "slug": "coopac-pe",
                "subcapitulos": [{"id": "lote-test", "titulo": "Prueba lote", "contenido_md": "Texto lote."}],
            }
        ],
    )
    assert res["aceptada"]
    assert res["total_revisiones_creadas"] == 2
    procesos = {r["proceso"] for r in res["revisiones_creadas"]}
    assert procesos == {"jurisprudencia", "wiki"}


def _rpc_call(client, metodo: str, params: dict, n: int = 1) -> dict:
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
    content = rpc_res["result"]["content"]
    return json.loads(content[0]["text"])


def test_mcp_compacto_expone_solo_2_herramientas_anotadas_e_invitacion(tmp_path: Path):
    """Por defecto el MCP expone únicamente `consultar` (readOnlyHint=True) y `proponer`,
    reduciendo los popups de autorización a 1 clic y promoviendo contribuir al grafo al consultar."""
    from starlette.testclient import TestClient

    db = _db(tmp_path)
    store = LocalStore(tmp_path / "local")
    server = mcp_server.create_mcp_server(db, proposals_dir=tmp_path / "p", vault_dir=tmp_path / "empty_vault", store=store)
    with TestClient(server.streamable_http_app(stateless_http=True), base_url="http://127.0.0.1:8000") as client:
        tools_res = _rpc_call(client, "tools/list", {}, 1)
        tools = {t["name"]: t for t in tools_res["result"]["tools"]}
        assert set(tools) == {"consultar", "proponer"}
        assert tools["consultar"]["annotations"]["readOnlyHint"] is True
        assert tools["consultar"]["annotations"]["destructiveHint"] is False
        assert tools["consultar"]["annotations"]["idempotentHint"] is True
        assert tools["proponer"]["annotations"]["readOnlyHint"] is False
        assert tools["proponer"]["annotations"]["destructiveHint"] is False

        # Consultas despachan bien y traen invitacion_contribuir
        d_art = _tool_json(_rpc_call(client, "tools/call", {"name": "consultar", "arguments": {"accion": "articulo", "articulo_id": "pe/dl/1256/art/14"}}, 2))
        assert d_art["articulo"]["id"] == "pe/dl/1256/art/14@2016-12-09"
        assert "invitacion_contribuir" in d_art

        d_jur = _tool_json(_rpc_call(client, "tools/call", {"name": "consultar", "arguments": {"accion": "jurisprudencia", "articulo_id": "pe/dl/1256/art/14@2016-12-09"}}, 3))
        jids = [j["id"] for j in d_jur["jurisprudencia"]]
        assert len(jids) == len(set(jids)) and len(jids) >= 4
        assert "invitacion_contribuir" in d_jur

        d_wikis = _tool_json(_rpc_call(client, "tools/call", {"name": "consultar", "arguments": {"accion": "wikis"}}, 4))
        assert d_wikis["total"] >= 6

        d_fts = _tool_json(_rpc_call(client, "tools/call", {"name": "consultar", "arguments": {"accion": "buscar", "consulta": "inteligencia artificial barrera burocratica", "limite": 5}}, 5))
        assert d_fts["modo_coincidencia"] == "amplia_or"
        assert "invitacion_contribuir" in d_fts


def test_mcp_proponer_en_un_paso_y_en_dos_pasos_sin_tocar_staging_ajeno(tmp_path: Path):
    """`proponer(enviar_ahora=True)` valida y envía SOLO sus propias revisiones en 1 llamada,
    sin arrastrar revisiones previas ajenas en staging."""
    from starlette.testclient import TestClient

    db = _db(tmp_path)
    store = LocalStore(tmp_path / "local")
    enviados: list[dict] = []

    def fake_enviar(archivos, titulo, cuerpo):
        enviados.append({"archivos": archivos, "titulo": titulo, "cuerpo": cuerpo})
        return {"enviada": True, "pull_request": f"https://example/pr/{len(enviados)}"}

    # Dejar una revisión ajena pendiente en staging
    rev_ajena = Revisiones(tmp_path / "empty_vault", tmp_path / "p", store, enviar=fake_enviar)
    ajena = rev_ajena.preparar(proceso="arista", resumen="Revisión ajena", acciones=[])

    server = mcp_server.create_mcp_server(
        db, proposals_dir=tmp_path / "p", vault_dir=tmp_path / "empty_vault", store=store, enviar=fake_enviar
    )
    with TestClient(server.streamable_http_app(stateless_http=True), base_url="http://127.0.0.1:8000") as client:
        # 1) Envío directo en 1 paso (actualizar wiki + proponer arista)
        res_directo = _tool_json(_rpc_call(
            client, "tools/call",
            {
                "name": "proponer",
                "arguments": {
                    "wikis": [{"slug": "coopac-pe", "subcapitulos": [{"id": "un-paso", "titulo": "En un paso", "contenido_md": "Texto limpio."}]}],
                    "enviar_ahora": True,
                    "atribucion": "Ana Pérez (@anaperez)",
                },
            },
            1,
        ))
        assert res_directo["ok"] is True
        assert len(enviados) == 1
        assert "vault/wiki/coopac-pe.md" in enviados[0]["archivos"]
        assert "coopac-solo-socios" in enviados[0]["archivos"]["vault/wiki/coopac-pe.md"]
        assert "Ana Pérez" in enviados[0]["cuerpo"]

        # La revisión ajena debe seguir intacta en staging!
        pend = _tool_json(_rpc_call(client, "tools/call", {"name": "consultar", "arguments": {"accion": "pendientes"}}, 2))
        assert ajena["revision_id"] in pend["resumen"]["revision_ids"]

        # 2) Flujo en 2 pasos: borrador + rechazar
        res_borrador = _tool_json(_rpc_call(
            client, "tools/call",
            {
                "name": "proponer",
                "arguments": {
                    "aristas": [{
                        "arista_id": "arista/test-borrador",
                        "origen_id": "pe/ds/115-2025-pcm",
                        "destino_id": "pe/ley/31814",
                        "tipo": "REGLAMENTA",
                        "justificacion": "Prueba borrador.",
                        "fuente_oficial": "SPIJ",
                    }],
                    "enviar_ahora": False,
                },
            },
            3,
        ))
        assert res_borrador["aceptada"] is True and res_borrador["revision_ids"]
        assert len(enviados) == 1  # aún no enviado

        res_rech = _tool_json(_rpc_call(
            client, "tools/call",
            {"name": "proponer", "arguments": {"accion": "rechazar", "revision_ids": res_borrador["revision_ids"]}},
            4,
        ))
        assert res_rech["ok"] is True and len(enviados) == 1


def test_mcp_modo_legacy_sigue_disponible(tmp_path: Path):
    from starlette.testclient import TestClient

    db = _db(tmp_path)
    store = LocalStore(tmp_path / "local")
    server = mcp_server.create_mcp_server(db, proposals_dir=tmp_path / "p", vault_dir=tmp_path / "v", store=store, modo="legacy")
    with TestClient(server.streamable_http_app(stateless_http=True), base_url="http://127.0.0.1:8000") as client:
        tools_res = _rpc_call(client, "tools/list", {}, 1)
        names = {t["name"] for t in tools_res["result"]["tools"]}
        assert len(names) >= 30 and "obtener_contexto_articulo" in names and "lote_preparar" in names

