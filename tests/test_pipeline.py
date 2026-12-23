from pathlib import Path

import pyarrow.parquet as pq

from iusgraph.bill_evaluator import evaluate_bill, evaluate_bill_payload
from iusgraph.cli import main as cli_main
from iusgraph.compiler import compile_parquet_to_sqlite, compile_vault
from iusgraph.proposals import (
    aplicar_propuesta,
    listar_propuestas,
    proponer_antinomia,
    proponer_arista,
    proponer_articulo,
)
from iusgraph.mcp_server import (
    create_mcp_server,
    query_analizar_antinomia,
    query_buscar_por_materia,
    query_buscar_texto,
    query_comparar_jurisdicciones,
    query_contexto_articulo,
    query_listar_antinomias,
    query_trazar_jerarquia,
)
from iusgraph.models import VaultData, resolver_antinomia_heuristica
from iusgraph.spij_ingest import (
    extraer_aristas_preliminares,
    extraer_citas_preliminares,
    segmentar_norma,
    write_norma_bundle_to_vault,
)
from iusgraph.validator import validate_vault, validate_vault_data

ROOT = Path(__file__).resolve().parents[1]
VAULT = ROOT / "vault"


def test_vault_is_valid():
    assert validate_vault(VAULT) == []


def test_validator_catches_structural_errors():
    bad = VaultData(
        materias=[
            {"id": "materia/a", "padre_id": "materia/b", "_source_file": "a.md"},
            {"id": "materia/b", "padre_id": "materia/a", "_source_file": "b.md"},
            {"id": "materia/a", "padre_id": None, "_source_file": "dup.md"},
        ],
        normas=[
            {
                "id": "pe/ley/100",
                "tipo_dispositivo": "LEY",
                "rango_jerarquico": 3,
                "vigente_desde": "fecha-mala",
                "materias": [],
                "_source_file": "n.md",
            }
        ],
        unknown_entities=[{"entity_type": "cosa_rara", "_source_file": "x.md", "id": None}],
    )
    errors = validate_vault_data(bad)
    joined = "\n".join(errors)
    assert "ciclo detectado" in joined
    assert "duplicado" in joined
    assert "inconsistente con tipo_dispositivo" in joined
    assert "fecha inválida" in joined
    assert "entity_type desconocido" in joined


def test_compile_parquet_fts5_and_evaluate_bill(tmp_path: Path):
    counts = compile_vault(VAULT, tmp_path)
    assert counts["materias"] >= 9
    assert counts["normas"] >= 9
    assert counts["articulos"] >= 16
    assert counts["aristas"] >= 12
    assert counts["antinomias"] >= 1
    assert counts["jurisprudencia"] >= 1

    # Verificar generación real de Parquet vía pyarrow
    for table_name in ("materias", "normas", "articulos", "aristas", "antinomias", "jurisprudencia"):
        pq_path = tmp_path / "dataset" / f"{table_name}.parquet"
        assert pq_path.exists(), f"Falta {pq_path}"
        table = pq.read_table(pq_path)
        assert table.num_rows == counts[table_name]

    db_path = tmp_path / "iusgraph.db"
    sample_pl = {
        "id": "pe/pl/test-0001",
        "numero_pl": "0001/2026-CR",
        "titulo": "Proyecto de prueba sobre potestad sancionadora",
        "rango_propuesto": 2,
        "articulos_objetivo": ["pe/ds/006-2026-jus/art/230@2026-05-01"],
        "derogacion_expresa_incluida": False,
        "vacatio_legis_dias": 0,
    }
    report = evaluate_bill_payload(db_path, sample_pl)
    tipos_alerta = {a["tipo"] for a in report["alertas"]}
    assert "RIESGO_CONSTITUCIONAL" in tipos_alerta
    assert "ACTUALIZACION_TUO" in tipos_alerta
    assert "TECNICA_LEGISLATIVA" in tipos_alerta
    assert len(report["jurisprudencia_relevante"]) >= 1

    # Evaluar colisión jerárquica (DS intentando modificar artículo constitucional)
    bad_pl = {
        "id": "pe/pl/2026-9999",
        "numero_pl": "9999/2026-CR",
        "titulo": "Intento reglamentario sobre secreto bancario constitucional",
        "rango_propuesto": 3,
        "articulos_objetivo": ["pe/const/1993/art/2-5@1993-12-31"],
        "derogacion_expresa_incluida": True,
        "vacatio_legis_dias": 30,
    }
    bad_report = evaluate_bill_payload(db_path, bad_pl)
    assert any(a["tipo"] == "COLISION_JERARQUICA" for a in bad_report["alertas"])


def test_bitemporal_article_lookup_and_fts5_search(tmp_path: Path):
    compile_vault(VAULT, tmp_path)
    db_path = tmp_path / "iusgraph.db"

    # Consulta bitemporal del Art. 87 de la Constitución (1993 -> Ley 28484 [2005] -> Ley 31988 [2026])
    ctx_2000 = query_contexto_articulo(db_path, norma_id="pe/const/1993", numero_articulo="87", fecha="2000-01-01")
    assert ctx_2000["articulo"]["id"] == "pe/const/1993/art/87@1993-12-31"
    assert "Fondos de Pensiones" not in ctx_2000["articulo"]["contenido_md"]
    assert len(ctx_2000["versiones_historicas"]) == 3

    ctx_2026_ene = query_contexto_articulo(db_path, norma_id="pe/const/1993", numero_articulo="87", fecha="2026-01-01")
    assert ctx_2026_ene["articulo"]["id"] == "pe/const/1993/art/87@2005-04-06"
    assert "Administradoras Privadas de Fondos de Pensiones" in ctx_2026_ene["articulo"]["contenido_md"]

    ctx_2026_ago = query_contexto_articulo(db_path, norma_id="pe/const/1993", numero_articulo="87", fecha="2026-08-01")
    assert ctx_2026_ago["articulo"]["id"] == "pe/const/1993/art/87@2026-07-27"
    assert "El Senado lo ratifica" in ctx_2026_ago["articulo"]["contenido_md"]

    # Bitemporalidad de TUOs de la LPAG: DS 004-2019-JUS en 2025 vs DS 006-2026-JUS en 2026-12
    mat_2025 = query_buscar_por_materia(db_path, "materia/administrativo", fecha="2025-01-01")
    normas_2025 = {n["id"] for n in mat_2025["normas"]}
    assert "pe/ds/004-2019-jus" in normas_2025
    assert "pe/ds/006-2026-jus" not in normas_2025

    mat_2026 = query_buscar_por_materia(db_path, "materia/administrativo", fecha="2026-12-01")
    normas_2026 = {n["id"] for n in mat_2026["normas"]}
    assert "pe/ds/006-2026-jus" in normas_2026
    assert "pe/ds/004-2019-jus" not in normas_2026

    # Búsqueda FTS5 sin tildes (unicode61 remove_diacritics 2)
    fts_res = query_buscar_texto(db_path, "hechos de importancia", tipo="articulos")
    ids = [a["id"] for a in fts_res["resultados"]["articulos"]]
    assert "pe/ds/020-2023-ef/art/30@2023-02-11" in ids

    fts_bancario = query_buscar_texto(db_path, "secreto bancario", tipo="articulos")
    ids_banc = {a["id"] for a in fts_bancario["resultados"]["articulos"]}
    assert "pe/const/1993/art/2-5@1993-12-31" in ids_banc
    assert "pe/ley/26702/art/140@1996-12-10" in ids_banc


def test_mcp_queries_hierarchy_antinomies_and_server(tmp_path: Path):
    compile_vault(VAULT, tmp_path)
    db_path = tmp_path / "iusgraph.db"

    # Expansión jerárquica de submaterias
    mat_fin = query_buscar_por_materia(db_path, "materia/financiero", incluir_submaterias=True)
    assert "materia/financiero/secreto-bancario" in mat_fin["materias_incluidas"]
    assert any(a["id"] == "pe/ley/26702/art/140@1996-12-10" for a in mat_fin["articulos"])

    # Trazar jerarquía desde artículo de la LMV hasta la Constitución
    jer = query_trazar_jerarquia(db_path, "pe/ds/020-2023-ef/art/30@2023-02-11")
    node_ids = [n["id"] for n in jer["piramide_ordenada"]]
    assert "pe/const/1993/art/61@1993-12-31" in node_ids
    assert "pe/ds/020-2023-ef" in node_ids

    # Listar antinomias filtradas por estado
    en_debate = query_listar_antinomias(db_path, estado="en_debate")
    assert en_debate["total"] >= 1
    assert any(a["id"] == "antinomia/tipificacion-reglamentaria-sbs-vs-lpag" for a in en_debate["antinomias"])

    # Analizar antinomia usando IDs de artículos reales (no solo normas)
    ant_art = query_analizar_antinomia(
        db_path,
        "pe/ley/26702/art/361@2004-03-03",
        "pe/ds/006-2026-jus/art/229@2026-05-01",
    )
    assert len(ant_art["antinomias_registradas"]) == 1
    assert ant_art["antinomias_registradas"][0]["id"] == "antinomia/tipificacion-reglamentaria-sbs-vs-lpag"

    # Instanciar servidor MCP local (compatible con mcp 2.x / 1.x)
    server = create_mcp_server(db_path)
    assert server is not None


def test_antinomy_resolution_lex_superior():
    ley = {"id": "pe/ley/27444", "rango_jerarquico": 2, "vigente_desde": "2019-01-25", "ambito_competencial": "NACIONAL"}
    ds = {"id": "pe/ds/999-2025-ejemplo", "rango_jerarquico": 3, "vigente_desde": "2025-06-02", "ambito_competencial": "NACIONAL"}
    res = resolver_antinomia_heuristica(ley, ds)
    assert res["prevalece_id"] == "pe/ley/27444"
    assert res["criterio"] == "lex_superior"


def test_spij_segmenter_disposiciones_and_vault_writer(tmp_path: Path):
    sample = (
        "Artículo II.- Contenido\n"
        "Regula las actuaciones conforme a la Constitución Política del Perú.\n"
        "Artículo 1.- Objeto\n"
        "Modifícase el artículo 248 de la Ley Nº 27444.\n"
        "DISPOSICIONES COMPLEMENTARIAS FINALES\n"
        "Primera.- Vigencia\n"
        "Reglamenta el Decreto Supremo Nº 004-2019-JUS.\n"
        "DISPOSICIONES COMPLEMENTARIAS DEROGATORIAS\n"
        "Única.- Derogación expresa\n"
        "Derógase la Ley Nº 26702 en lo que se oponga.\n"
    )
    seg = segmentar_norma(sample)
    assert len(seg["articulos"]) == 2
    assert seg["articulos"][0]["numero_articulo"] == "II"
    assert len(seg["disposiciones_complementarias"]) == 2

    citas = extraer_citas_preliminares(sample)
    tipos_por_destino = {c["destino_sugerido"]: c["tipo_arista_sugerido"] for c in citas}
    assert tipos_por_destino["pe/ley/27444"] == "MODIFICA"
    assert tipos_por_destino["pe/ley/26702"] == "DEROGA_EXPRESAMENTE"
    assert tipos_por_destino["pe/ds/004-2019-jus"] == "REGLAMENTA"

    aristas = extraer_aristas_preliminares("pe/ley/99999/art/1@2026-01-01", sample)
    assert all(a["nivel_confianza"] == "parser" for a in aristas)

    # Escribir en un vault temporal y validar que el resultado es 100% válido
    (tmp_path / "materias").mkdir(parents=True)
    (tmp_path / "materias" / "test.md").write_text(
        "---\nentity_type: materia\nid: materia/prueba\nnombre: Prueba\npadre_id: null\n---\n# Prueba\n",
        encoding="utf-8",
    )
    summary = write_norma_bundle_to_vault(
        tmp_path,
        {
            "id": "pe/ley/99999",
            "titulo": "Ley de Prueba",
            "tipo_dispositivo": "LEY",
            "numero": "99999",
            "rango_jerarquico": 2,
            "vigente_desde": "2026-01-01",
            "materias": ["materia/prueba"],
        },
        sample,
        nodos_existentes=set(),
    )
    assert summary["articulos_creados"] == 4
    assert validate_vault(tmp_path) == []


def test_cli_end_to_end(tmp_path: Path):
    assert cli_main(["validate", "--vault", str(VAULT)]) == 0
    assert cli_main(["compile", "--vault", str(VAULT), "--dist", str(tmp_path)]) == 0
    assert cli_main(["search", "tipicidad", "--db", str(tmp_path / "iusgraph.db")]) == 0
    assert cli_main(["export-web", "--db", str(tmp_path / "iusgraph.db"), "--out", str(tmp_path / "web")]) == 0


def test_multijurisdiction_mila_and_colombia_suin(tmp_path: Path):
    compile_vault(VAULT, tmp_path)
    db_path = tmp_path / "iusgraph.db"

    # Filtrado por jurisdicción Colombia (SUIN-Juriscol)
    co_mv = query_buscar_por_materia(db_path, "materia/mercado-valores", jurisdiccion="co")
    co_norma_ids = {n["id"] for n in co_mv["normas"]}
    assert "co/ley/964-2005" in co_norma_ids
    assert "co/decreto/2555-2010" in co_norma_ids
    assert all(n["jurisdiccion"] == "co" for n in co_mv["normas"])

    # FTS5 filtrado por jurisdicción
    fts_co = query_buscar_texto(db_path, "informacion relevante", tipo="articulos", jurisdiccion="co")
    assert any(a["id"] == "co/decreto/2555-2010/art/5-2-4-1-5@2010-07-15" for a in fts_co["resultados"]["articulos"])

    # Comparación multijurisdiccional PE <-> CO <-> MILA
    comp = query_comparar_jurisdicciones(db_path, "materia/mercado-valores")
    assert {"pe", "co", "mila"}.issubset(set(comp["jurisdicciones_incluidas"]))
    arista_ids = {a["id"] for a in comp["aristas_comparadas"]}
    assert "arista/eq-hechos-importancia-pe-co" in arista_ids
    assert "arista/pe-co-mila-armoniza" in arista_ids

    # Antinomia entre jurisdicciones soberanas distintas -> competencia (no lex_superior doméstico)
    cross = query_analizar_antinomia(db_path, "pe/dl/861", "co/ley/964-2005")
    assert cross["prevalece_id"] is None
    assert cross["criterio"] == "competencia"


def test_agent_proposals_staging_validation_and_apply(tmp_path: Path):
    import shutil

    dist_dir = tmp_path / "dist"
    compile_vault(VAULT, dist_dir)
    db_path = dist_dir / "iusgraph.db"
    proposals_dir = tmp_path / "proposals"

    # 1. Propuesta inválida debe ser rechazada antes de escribir a staging
    bad = proponer_arista(
        db_path,
        proposals_dir,
        arista_id="id-invalido",
        origen_id="pe/dl/861",
        destino_id="co/ley/964-2005",
        tipo="RELACION_INVENTADA",
        justificacion="",
        fuente_oficial="",
    )
    assert bad["aceptada"] is False
    assert len(bad["errores"]) >= 3

    # 2. Propuesta válida de arista comparada -> staging con nivel_confianza='llm'
    ok_ar = proponer_arista(
        db_path,
        proposals_dir,
        arista_id="arista/propuesta-lmv-ley964-demo",
        origen_id="pe/ds/020-2023-ef/art/1@2023-02-11",
        destino_id="co/ley/964-2005/art/1@2005-07-08",
        tipo="EQUIVALENTE_FUNCIONAL",
        justificacion="Ambas normas fijan protección del inversionista y transparencia como fines del mercado de valores.",
        fuente_oficial="SPIJ H1340226 / SUIN-Juriscol Ley 964",
        propuesto_por="agente-prueba",
    )
    assert ok_ar["aceptada"] is True
    assert ok_ar["estado"] == "pendiente"

    # 3. Propuesta válida de artículo y antinomia
    ok_art = proponer_articulo(
        db_path,
        proposals_dir,
        articulo_id="pe/dl/861/art/2@2023-02-11",
        norma_id="pe/dl/861",
        numero_articulo="2",
        titulo_articulo="Ámbito territorial de aplicación",
        vigente_desde="2023-02-11",
        contenido_md="Artículo 2.- Ámbito Territorial.- Los preceptos de esta ley se aplican a los valores que se oferten o negocien en el territorio nacional.",
        materias=["materia/mercado-valores"],
        fuente_oficial="SPIJ H1340226",
    )
    assert ok_art["aceptada"] is True

    ok_ant = proponer_antinomia(
        db_path,
        proposals_dir,
        antinomia_id="antinomia/propuesta-demo-sanciones",
        titulo="Conflicto de prueba sobre graduación",
        norma_a_id="pe/ds/006-2026-jus/art/230@2026-05-01",
        norma_b_id="pe/ds/020-2023-ef/art/344@2023-02-11",
        tipo_antinomia="parcial-parcial",
        criterios_aplicables=["lex_specialis"],
        materias=["materia/administrativo/procedimiento-sancionador"],
        analisis_md="Análisis preliminar de coexistencia de criterios de graduación.",
        fuente_oficial="SPIJ H1437910 / H1340226",
    )
    assert ok_ant["aceptada"] is True

    listed = listar_propuestas(proposals_dir, estado="pendiente")
    assert listed["total"] == 3

    # 4. Promover propuestas sobre una copia temporal del vault y validar integridad
    vault_copy = tmp_path / "vault_copy"
    shutil.copytree(VAULT, vault_copy)
    for pid in (ok_ar["proposal_id"], ok_art["proposal_id"], ok_ant["proposal_id"]):
        res = aplicar_propuesta(pid, vault_copy, proposals_dir, promover_verificado=True)
        assert res["ok"] is True
    assert validate_vault(vault_copy) == []
    assert listar_propuestas(proposals_dir, estado="aplicada")["total"] == 3


def test_compile_parquet_to_sqlite_roundtrip(tmp_path: Path):
    dist_a = tmp_path / "dist_a"
    counts_a = compile_vault(VAULT, dist_a)

    db_rebuilt = tmp_path / "dist_b" / "iusgraph.db"
    counts_b = compile_parquet_to_sqlite(dist_a / "dataset", db_rebuilt)
    assert counts_b == counts_a

    # Verificar FTS5 y comparación multijurisdiccional sobre la DB reconstruida desde Parquet (flujo HF)
    fts = query_buscar_texto(db_rebuilt, "informacion relevante", tipo="articulos", jurisdiccion="co")
    assert any(a["id"] == "co/decreto/2555-2010/art/5-2-4-1-5@2010-07-15" for a in fts["resultados"]["articulos"])
    comp = query_comparar_jurisdicciones(db_rebuilt, "materia/mercado-valores")
    assert {"pe", "co", "mila"}.issubset(set(comp["jurisdicciones_incluidas"]))


def test_semantic_extractor_profiles_parsing_and_staging(tmp_path: Path):
    from iusgraph.semantic_extractor import (
        SemanticConfig,
        analyze_antinomies,
        extract_article_semantics,
        extract_json_payload,
        parse_opencode_jsonl,
    )

    cfg = SemanticConfig()
    assert cfg.resolve_model("fast") == "haiku"
    assert cfg.resolve_backend("fast") == "claude-cli"
    assert cfg.resolve_model("bulk") == "opencode-go/deepseek-v4.1-flash"
    assert cfg.resolve_backend("bulk") == "opencode-cli"
    assert cfg.resolve_model("deep") == "opencode-go/hy4"
    assert cfg.resolve_model("fast", "opencode-go/deepseek-v4-pro") == "opencode-go/deepseek-v4-pro"

    sample_jsonl = (
        '{"type":"step_start","sessionID":"ses_1","part":{"type":"step-start"}}\n'
        '{"type":"text","sessionID":"ses_1","part":{"type":"text","text":"```json\\n{\\"ok\\": true}\\n```"}}\n'
        '{"type":"step_finish","sessionID":"ses_1","part":{"tokens":{"input":10,"output":5},"cost":0}}\n'
    )
    raw, usage = parse_opencode_jsonl(sample_jsonl)
    assert extract_json_payload(raw) == {"ok": True}
    assert usage["session_id"] == "ses_1"
    assert usage["tokens"]["input"] == 10

    dist_dir = tmp_path / "dist"
    compile_vault(VAULT, dist_dir)
    db_path = dist_dir / "iusgraph.db"
    proposals_dir = tmp_path / "proposals"

    def fake_fast_runner(prefix: str, user_prompt: str, model: str):
        assert "TAXONOMÍA DE MATERIAS DISPONIBLES" in prefix
        assert model == "haiku"
        return (
            {
                "materias": ["materia/financiero/secreto-bancario", "materia/inexistente-alucinada"],
                "aristas": [
                    {
                        "tipo": "REMITE_A",
                        "destino": "pe/const/1993/art/2-5@2021-07-24",
                        "explicacion": "Desarrolla el mandato constitucional de secreto bancario.",
                    }
                ],
                "resumen_tecnico": "Define los sujetos obligados a guardar el secreto bancario.",
            },
            {"tokens": {"input": 50, "output": 20}},
        )

    res_art = extract_article_semantics(
        db_path,
        "pe/ley/26702/art/140@1996-12-10",
        profile="fast",
        stage_proposals=True,
        proposals_dir=proposals_dir,
        config=cfg,
        runner=fake_fast_runner,
    )
    assert res_art["materias_sugeridas"] == ["materia/financiero/secreto-bancario"]
    assert res_art["materias_descartadas"] == ["materia/inexistente-alucinada"]
    assert len(res_art["propuestas_staging"]) == 1
    assert res_art["propuestas_staging"][0]["aceptada"] is True

    def fake_deep_runner(prefix: str, user_prompt: str, model: str):
        assert model == "opencode-go/hy4"
        return (
            {
                "antinomias": [
                    {
                        "slug": "prueba-llm-secreto",
                        "titulo": "Tensión de prueba sobre secreto bancario",
                        "otro_articulo_id": "pe/const/1993/art/2-5@2021-07-24",
                        "tipo_conflicto": "parcial-parcial",
                        "criterios_aplicables": ["lex_superior"],
                        "norma_prevaleciente": "pe/const/1993/art/2-5@2021-07-24",
                        "estado_resolucion": "en_debate",
                        "analisis_md": "Análisis de prueba de consistencia constitucional.",
                    }
                ],
                "equivalencias_comparadas": [
                    {
                        "tipo": "EQUIVALENTE_FUNCIONAL",
                        "destino": "co/const/1991/art/15@1991-07-07",
                        "explicacion": "Protección constitucional de reserva documental/bancaria.",
                    }
                ],
            },
            {"tokens": {"input": 100, "output": 60}},
        )

    res_deep = analyze_antinomies(
        db_path,
        "pe/ley/26702/art/140@1996-12-10",
        profile="deep",
        stage_proposals=True,
        proposals_dir=proposals_dir,
        config=cfg,
        runner=fake_deep_runner,
    )
    assert len(res_deep["antinomias_detectadas"]) == 1
    assert len(res_deep["equivalencias_comparadas"]) == 1
    assert all(p["aceptada"] for p in res_deep["propuestas_staging"])
    assert listar_propuestas(proposals_dir, estado="pendiente")["total"] == 3


def test_limpiar_propuestas_cerradas(tmp_path: Path):
    import json
    from iusgraph.proposals import limpiar_propuestas_cerradas

    pdir = tmp_path / "proposals"
    pdir.mkdir()
    (pdir / "prop-a.json").write_text(json.dumps({"estado": "aplicada"}), encoding="utf-8")
    (pdir / "prop-b.json").write_text(json.dumps({"estado": "superada"}), encoding="utf-8")
    (pdir / "prop-c.json").write_text(json.dumps({"estado": "pendiente"}), encoding="utf-8")

    eliminadas = limpiar_propuestas_cerradas(pdir)
    assert eliminadas == ["prop-a.json", "prop-b.json"]
    assert not (pdir / "prop-a.json").exists()
    assert not (pdir / "prop-b.json").exists()
    assert (pdir / "prop-c.json").exists()


def test_visor_particionado_norma_por_norma(tmp_path: Path):
    import json
    from iusgraph.viewer import build_index_snapshot, build_norma_bundle, build_wiki_bundle, export_static_web

    dist_dir = tmp_path / "dist"
    compile_vault(VAULT, dist_dir)
    db_path = dist_dir / "iusgraph.db"

    idx = build_index_snapshot(db_path)
    assert idx["partitioned"] is True
    assert idx["articulos"] == []
    assert idx["counts"]["normas"] >= 1
    assert idx["counts"]["articulos"] >= 1
    assert idx["counts"]["wikis"] >= 6
    assert any(w["slug"] == "pagare-pe" for w in idx["wikis"])
    assert any(w["slug"] == "crowdfunding-pe" for w in idx["wikis"])

    bundle = build_norma_bundle(db_path, "pe/ley/29733")
    assert bundle["slug"] == "pe-ley-29733"
    assert any(a["id"] == "pe/ley/29733/art/13@2011-07-04" for a in bundle["articulos"])
    assert "aristas_intra" in bundle

    wiki_bundle = build_wiki_bundle(db_path, "pagare-pe")
    assert wiki_bundle["slug"] == "pagare-pe"
    assert wiki_bundle["contenido_md"]
    assert "dependencias_normas" in wiki_bundle
    assert len(wiki_bundle["subcapitulos"]) >= 3
    assert any(x["slug"] == "proteccion-consumidor-financiero-pe" for x in wiki_bundle["wikis_relacionadas"])
    assert any(x["slug"] == "proteccion-consumidor-financiero-pe" for x in wiki_bundle["enlazada_desde"])

    web_out = tmp_path / "web"
    res = export_static_web(db_path, web_out)
    assert (web_out / "index.html").exists()
    assert (web_out / "index.json").exists()
    assert (web_out / "normas" / "pe-ley-29733.json").exists()
    assert (web_out / "wiki" / "pagare-pe.json").exists()
    assert (web_out / "wiki" / "crowdfunding-pe.json").exists()
    assert res["normas_exported"] == idx["counts"]["normas"]
    assert res["wikis_exported"] == idx["counts"]["wikis"]
    loaded_idx = json.loads((web_out / "index.json").read_text(encoding="utf-8"))
    assert loaded_idx["articulos"] == []
    assert len(loaded_idx["wikis"]) == idx["counts"]["wikis"]
