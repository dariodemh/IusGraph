"""Tests de punta a punta de la v0.3: vigencia por linaje, HITL, wiki viva, relaciones del agente y privacidad."""

import json
import shutil
import sqlite3
from pathlib import Path

import pytest

from iusgraph import consultas, herramientas
from iusgraph.compiler import compile_vault
from iusgraph.mcp_server import create_mcp_server, query_contexto_articulo
from iusgraph.models import VaultData
from iusgraph.observaciones import LocalStore
from iusgraph.parser import load_vault
from iusgraph.revisiones import Revisiones
from iusgraph.validator import validate_vault, validate_vault_data

ROOT = Path(__file__).resolve().parents[1]
VAULT = ROOT / "vault"


@pytest.fixture(scope="module")
def _base_compilada(tmp_path_factory):
    base = tmp_path_factory.mktemp("v03_base")
    vault = base / "vault"
    shutil.copytree(VAULT, vault)
    dist = base / "dist"
    compile_vault(vault, dist)
    return {"vault": vault, "dist": dist}


@pytest.fixture()
def entorno(tmp_path: Path, monkeypatch, _base_compilada):
    monkeypatch.setenv("IUSGRAPH_HOME", str(tmp_path / "home"))
    vault = tmp_path / "vault"
    shutil.copytree(_base_compilada["vault"], vault)
    dist = tmp_path / "dist"
    shutil.copytree(_base_compilada["dist"], dist)
    store = LocalStore(tmp_path / "home")
    rev = Revisiones(vault, tmp_path / "proposals", store)
    return {"vault": vault, "dist": dist, "db": dist / "iusgraph.db", "store": store, "rev": rev, "tmp": tmp_path}


# ------------------------------------------------------------------ vigencia y linaje
def test_versiones_por_linaje_y_jurisprudencia_anclada(entorno):
    ctx = query_contexto_articulo(entorno["db"], articulo_id="pe/ds/006-2026-jus/art/230@2026-05-01", store=entorno["store"])
    ids = [v["id"] for v in ctx["versiones_historicas"]]
    assert ids == ["pe/ds/004-2019-jus/art/248@2019-01-25", "pe/ds/006-2026-jus/art/230@2026-05-01"]  # renumeración de TUO enlazada
    (stc,) = ctx["jurisprudencia"]
    assert stc["id"] == "pe/jur/tc/02050-2002-aa-tc"
    # La sentencia interpretó la Ley 27444 en su texto de 2001 y llega al TUO vigente porque este ordena ese artículo
    assert stc["version_interpretada"] == "pe/ley/27444/art/230@2001-10-11"
    assert stc["continuidad_con_version_consultada"]["continuidad"] in {"texto_identico", "cambio_menor", "cambio_sustancial"}


def test_consulta_con_fecha_sigue_el_linaje(entorno):
    ctx = query_contexto_articulo(entorno["db"], articulo_id="pe/ds/004-2019-jus/art/248@2019-01-25", fecha="2026-12-01", expandir="ninguno")
    assert ctx["articulo"]["id"] == "pe/ds/006-2026-jus/art/230@2026-05-01"
    ctx = query_contexto_articulo(entorno["db"], articulo_id="pe/ds/006-2026-jus/art/230@2026-05-01", fecha="2020-06-01", expandir="ninguno")
    assert ctx["articulo"]["id"] == "pe/ds/004-2019-jus/art/248@2019-01-25"


def test_version_sustituida_advierte_cual_rige(entorno):
    ctx = query_contexto_articulo(entorno["db"], articulo_id="pe/ds/004-2019-jus/art/248@2019-01-25")
    assert any("rige pe/ds/006-2026-jus/art/230@2026-05-01" in a for a in ctx["completitud"]["advertencias"])


def _vd(**kw):
    base = dict(materias=[{"id": "materia/x", "_source_file": "m.md"}],
                normas=[{"id": "pe/ley/1", "tipo_dispositivo": "LEY", "rango_jerarquico": 2, "_source_file": "n.md"}])
    base.update(kw)
    return VaultData(**base)


def _art(num, desde, hasta=None, estado="VIGENTE", linaje=None, texto="x"):
    a = {"id": f"pe/ley/1/art/{num}@{desde}", "norma_id": "pe/ley/1", "numero_articulo": num, "vigente_desde": desde,
         "vigente_hasta": hasta, "estado": estado, "contenido_md": texto, "_source_file": f"{num}.md"}
    if linaje:
        a["linaje_id"] = linaje
    return a


def test_validador_detecta_versiones_paralelas_y_referencias_a_sustituidas():
    viejo = _art("248", "2019-01-25", linaje="pe/ley/1/prov/230")  # quedó abierto: el error original
    nuevo = _art("230", "2026-05-01", linaje="pe/ley/1/prov/230")
    errs = "\n".join(validate_vault_data(_vd(articulos=[viejo, nuevo])))
    assert "sigue abierta" in errs

    viejo["vigente_hasta"], viejo["estado"] = "2026-04-30", "SUSTITUIDO"
    otro = _art("5", "2020-01-01", texto="Artículo 5.- Se aplica lo dispuesto en el artículo 248.")
    arista = {"id": "arista/a", "origen_id": otro["id"], "destino_id": viejo["id"], "tipo": "REMITE_A", "nivel_confianza": "verificado_humano",
              "ancla_texto": "lo dispuesto en el artículo 248", "_source_file": "a.md"}
    ant = {"id": "antinomia/a", "norma_a_id": otro["id"], "norma_b_id": viejo["id"], "estado": "en_debate", "nivel_confianza": "llm",
           "criterios_aplicables": [], "_source_file": "x.md"}
    errs = "\n".join(validate_vault_data(_vd(articulos=[viejo, nuevo, otro], aristas=[arista], antinomias=[ant])))
    assert "Arista arista/a: apunta a la versión sustituida" in errs
    assert "Antinomia antinomia/a: norma_b_id apunta a la versión sustituida" in errs

    arista["vigencia_historica"] = True
    errs = "\n".join(validate_vault_data(_vd(articulos=[viejo, nuevo, otro], aristas=[arista])))
    assert "arista/a" not in errs


def test_validador_detecta_anacronismo_jurisprudencial():
    art = _art("230", "2026-05-01")
    jur = {"id": "pe/jur/tc/1-2003-aa-tc", "fecha_resolucion": "2003-04-16", "_source_file": "j.md",
           "citas_articulos": [{"articulo_version_id": art["id"], "linaje_id": "pe/ley/1/prov/230"}]}
    errs = "\n".join(validate_vault_data(_vd(articulos=[art], jurisprudencia=[jur])))
    assert "anacronismo" in errs


# ------------------------------------------------------------------ HITL
def test_confirmar_exige_respuesta_de_observaciones(entorno):
    r = herramientas.observacion_preparar(entorno["db"], entorno["rev"], target_id="pe/ds/006-2026-jus/art/230@2026-05-01",
                                          tipo="practica_regulatoria", texto_usuario="La SBS aplica 230.4 de forma amplia.")
    rid = r["revision_id"]
    assert "pregunta_observaciones" in r and r["cambios"][0]["registro"]["nivel_confianza"] == "observacion_humana"
    assert not entorno["store"].listar()  # preparar no escribe
    assert not entorno["rev"].confirmar(rid, "aprobar", None)["ok"]
    assert not entorno["rev"].confirmar(rid, "aprobar", "con_observaciones", [])["ok"]
    ok = entorno["rev"].confirmar(rid, "aprobar", "sin_observaciones")
    assert ok["ok"]
    (obs,) = entorno["store"].listar(target_ids=["pe/ds/006-2026-jus/art/230@2026-05-01"])
    assert obs["linaje_id"] == "pe/ds/006-2026-jus/prov/230" and obs["visibilidad"] == "local"
    assert entorno["store"].listar_revisiones()[0]["respuesta_observaciones"] == "sin_observaciones"


def test_observaciones_locales_nunca_llegan_a_dist(entorno):
    r = herramientas.observacion_preparar(entorno["db"], entorno["rev"], target_id="pe/ley/26702/art/361@2004-03-03",
                                          tipo="nota_personal", texto_usuario="Cliente ACME SAC, RUC 20123456789: ojo con plazo.")
    entorno["rev"].confirmar(r["revision_id"], "aprobar", "sin_observaciones")
    compile_vault(entorno["vault"], entorno["dist"])
    for f in (entorno["dist"] / "dataset").glob("*.jsonl"):
        assert "ACME" not in f.read_text(encoding="utf-8")
    conn = sqlite3.connect(entorno["db"])
    assert conn.execute("SELECT count(*) FROM observaciones WHERE visibilidad = 'local'").fetchone()[0] == 0
    conn.close()
    # Publicarla exige revisar el dato confidencial
    obs_id = entorno["store"].listar()[0]["id"]
    pub = herramientas.observacion_publicar_preparar(entorno["db"], entorno["rev"], obs_id=obs_id)
    assert any("ruc_pe" in p["pregunta"] for p in pub["puntos_de_revision"])


def test_diferido_nunca_escribe_en_vault(entorno):
    r = herramientas.wiki_preparar(entorno["db"], entorno["rev"], slug="tipicidad-sancionadora", consulta="tipicidad potestad sancionadora",
                                   articulos_ids=["pe/ds/006-2026-jus/art/230@2026-05-01"])
    res = entorno["rev"].confirmar(r["revision_id"], "diferir", "diferido")
    assert res["ok"] and not (entorno["vault"] / "wiki" / "tipicidad-sancionadora.md").exists()
    assert any("proposals" in p for p in res["archivos_escritos"])
    assert any(p["estado"] == "diferido" for p in entorno["rev"].pendientes())


# ------------------------------------------------------------------ wiki viva
def test_wiki_opt_in_preserva_ediciones_y_detecta_cambios(entorno):
    db, rev, vault = entorno["db"], entorno["rev"], entorno["vault"]
    def _wiki():
        return {f.name: f.read_bytes() for f in (vault / "wiki").glob("*.md")} if (vault / "wiki").exists() else {}

    antes = _wiki()
    out = consultas.consultar_concepto(db, "principio de tipicidad en la potestad sancionadora")
    assert _wiki() == antes  # consultar nunca escribe
    oferta = next(a for a in out["acciones_sugeridas"] if a["tool"] == "wiki_preparar")
    assert oferta["requiere_confirmacion_usuario"]

    # Cita no literal -> rechazada; cita literal -> aceptada
    malo = herramientas.wiki_preparar(db, rev, slug="tipicidad", sintesis={"sintesis": "> [!cita] pe/ds/006-2026-jus/art/230@2026-05-01\n> Solo por reglamento cabe sancionar."})
    assert not malo["aceptada"]
    sintesis = ("La tipicidad exige norma con rango de ley.\n\n> [!cita] pe/ds/006-2026-jus/art/230@2026-05-01\n"
                "> Solo constituyen conductas sancionables administrativamente las infracciones previstas expresamente en normas con rango de ley")
    r = herramientas.wiki_preparar(db, rev, slug="tipicidad", titulo="Tipicidad sancionadora", consulta="tipicidad potestad sancionadora",
                                   articulos_ids=["pe/ds/006-2026-jus/art/230@2026-05-01", "pe/ley/26702/art/361@2004-03-03"], sintesis={"sintesis": sintesis})
    assert rev.confirmar(r["revision_id"], "aprobar", "sin_observaciones")["ok"]
    ruta = vault / "wiki" / "tipicidad.md"
    pagina = ruta.read_text(encoding="utf-8")
    import yaml

    deps = yaml.safe_load(pagina.split("---", 2)[1])["dependencias"]
    assert "pe/ds/006-2026-jus/art/230@2026-05-01" in deps and not any("@2019" in d for d in deps)  # solo versiones vigentes
    assert validate_vault(vault) == []

    # Un humano edita una sección gestionada y escribe notas libres
    pagina = pagina.replace("## Notas del autor\n", "## Notas del autor\n\nMi nota que nunca debe perderse.\n")
    pagina = pagina.replace("## Antinomias y tensiones interpretativas\n", "## Antinomias y tensiones interpretativas\n\nEditado a mano.\n")
    ruta.write_text(pagina, encoding="utf-8")
    r2 = herramientas.wiki_preparar(db, rev, slug="tipicidad", consulta="tipicidad", articulos_ids=["pe/ds/006-2026-jus/art/230@2026-05-01"])
    assert any(p["ref"] == "antinomias" for p in r2["puntos_de_revision"])
    rev.confirmar(r2["revision_id"], "aprobar", "sin_observaciones")
    pagina2 = ruta.read_text(encoding="utf-8")
    assert "Mi nota que nunca debe perderse." in pagina2 and "Editado a mano." in pagina2
    assert "La tipicidad exige norma con rango de ley." in pagina2  # síntesis previa no se borra si no llega una nueva

    # Cambia el texto de un artículo citado -> la wiki queda requiere_revision al compilar
    art = vault / "normas" / "pe-ds-006-2026-jus" / "art-230.md"
    art.write_text(art.read_text(encoding="utf-8").replace("1. Legalidad.-", "1. Legalidad (fe de erratas).-"), encoding="utf-8")
    compile_vault(vault, entorno["dist"])
    conn = sqlite3.connect(db)
    estado = conn.execute("SELECT estado_calculado FROM wiki WHERE id = 'wiki/tipicidad'").fetchone()[0]
    motivos = {r[0] for r in conn.execute("SELECT motivo FROM wiki_alertas WHERE wiki_id = 'wiki/tipicidad'")}
    conn.close()
    assert estado == "requiere_revision" and "hash_distinto" in motivos


def test_wiki_enciclopedica_subcapitulos_enlaces_y_criterio_mcp(entorno):
    db, rev, vault = entorno["db"], entorno["rev"], entorno["vault"]

    # 1. Jerga interna ('PR #12') rechazada de plano
    jerga = herramientas.wiki_preparar(
        db, rev, slug="prueba-jerga", titulo="Prueba",
        sintesis={"sintesis": "Incorporado vía PR #12 en el repositorio."},
    )
    assert not jerga["aceptada"] and any("PR #" in e for e in jerga["errores"])

    # 2. Slug tipo memo comparativo levanta advertencia editorial
    memo = herramientas.wiki_preparar(
        db, rev, slug="pagares-vs-letras-frente-a-consumidor-pe",
        titulo="Pagarés vs Letras",
        materias=["materia/consumidor/financiero"],
        sintesis={"sintesis": "Análisis comparativo."},
    )
    assert memo.get("revision_id")
    assert any("memo" in p["pregunta"].lower() or "subcapítulo" in p["pregunta"].lower() for p in memo["puntos_de_revision"])

    # 3. Subcapítulos ordenados tras Síntesis + preservación incremental + enlaces entre wikis y backlinks
    r1 = herramientas.wiki_preparar(
        db, rev, slug="enciclopedia-uno", titulo="Institución Uno",
        articulos_ids=["pe/ds/006-2026-jus/art/230@2026-05-01"],
        sintesis={"sintesis": "Resumen de [[wiki/pagare-pe|Pagaré (Perú)]]."},
        subcapitulos=[{"id": "cap-inicial", "titulo": "Capítulo inicial", "contenido_md": "Detalle del primer capítulo."}],
        wikis_relacionadas=[{"id": "wiki/pagare-pe", "relacion": "contrasta_con", "nota": "Comparación de régimen."}],
    )
    assert rev.confirmar(r1["revision_id"], "aprobar", "sin_observaciones")["ok"]
    txt1 = (vault / "wiki" / "enciclopedia-uno.md").read_text(encoding="utf-8")
    assert txt1.index("## Capítulo inicial") < txt1.index("## Marco normativo vigente")
    assert "## Cap_inicial" not in txt1

    # Añadir un segundo subcapítulo preserva el primero
    r2 = herramientas.wiki_preparar(
        db, rev, slug="enciclopedia-uno",
        articulos_ids=["pe/ds/006-2026-jus/art/230@2026-05-01"],
        subcapitulos=[{"id": "cap-segundo", "titulo": "Segundo capítulo", "contenido_md": "Contenido adicional."}],
    )
    assert rev.confirmar(r2["revision_id"], "aprobar", "sin_observaciones")["ok"]
    txt2 = (vault / "wiki" / "enciclopedia-uno.md").read_text(encoding="utf-8")
    assert "## Capítulo inicial" in txt2 and "## Segundo capítulo" in txt2
    assert validate_vault(vault) == []

    compile_vault(vault, entorno["dist"])
    conn = sqlite3.connect(db)
    enlaces = conn.execute("SELECT destino_wiki_id, relacion FROM wiki_enlaces WHERE origen_wiki_id = 'wiki/enciclopedia-uno'").fetchall()
    conn.close()
    assert ("wiki/pagare-pe", "contrasta_con") in enlaces


# ------------------------------------------------------------------ el agente hace el trabajo fino
def test_relaciones_del_agente_con_ancla_verificada(entorno):
    db, rev = entorno["db"], entorno["rev"]
    o, d = "pe/ds/006-2026-jus/art/229@2026-05-01", "pe/ds/006-2026-jus/art/230@2026-05-01"
    alucinada = herramientas.relaciones_preparar(db, rev, candidatas=[{"origen_id": o, "destino_id": d, "tipo": "EXCEPCIONA",
                                                                        "ancla_en": "origen", "ancla_texto": "salvo lo que diga la SBS", "justificacion": "x"}])
    assert not alucinada["aceptada"] and "anti-alucinación" in alucinada["errores"][0]
    implicita = herramientas.relaciones_preparar(db, rev, destino="vault", candidatas=[{
        "origen_id": "pe/ley/26702/art/361@2004-03-03", "destino_id": d, "tipo": "EXCEPCIONA", "ancla_en": "ninguna",
        "justificacion": "La habilitación reglamentaria de la SBS opera como regla especial frente a la tipicidad del 230.4."}])
    assert any("implícita" in p["pregunta"] for p in implicita["puntos_de_revision"])
    assert rev.confirmar(implicita["revision_id"], "aprobar", "con_observaciones",
                         [{"target_id": d, "tipo": "practica_regulatoria", "texto_usuario": "En la práctica el TC lo admite con matices."}])["ok"]
    data = load_vault(entorno["vault"])
    assert any(a["tipo"] == "EXCEPCIONA" and a["nivel_confianza"] == "llm" for a in data.aristas)
    assert validate_vault(entorno["vault"]) == []


def test_tareas_para_agente_incluye_auditoria_con_spij(entorno):
    t = consultas.tareas_para_agente(entorno["db"], tipos=["auditar_vigencia"], limite=50)
    assert t["total"] >= 1
    paso = t["tareas"][0]["pasos"][0]
    assert paso["servidor"] in {"SPIJ MCP", "SUIN-Juriscol", "BCN LeyChile", "fuente oficial"}


def test_servidor_mcp_expone_contrato_v03(entorno):
    server = create_mcp_server(entorno["db"], proposals_dir=entorno["tmp"] / "p", vault_dir=entorno["vault"], store=entorno["store"])
    assert server is not None


def test_remision_exige_articulo_de_origen_y_cita_literal():
    """Una REMITE_A entre normas enteras («remite qué cosa?») no es trazable: se exige artículo + texto literal."""
    origen = _art("252", "2000-07-11", texto="Artículo 252.- La sociedad anónima abierta debe inscribir todas sus acciones en el Registro Público del Mercado de Valores.")
    destino = _art("13", "2023-02-11", texto="Artículo 13.- Finalidad.- El Registro es aquel en el cual se inscriben los valores.")
    generica = {"id": "arista/g", "origen_id": "pe/ley/1", "destino_id": destino["id"], "tipo": "REMITE_A",
                "nivel_confianza": "verificado_humano", "_source_file": "a.md"}
    norma = {"id": "pe/ley/1", "jurisdiccion": "pe", "tipo_dispositivo": "LEY", "rango_jerarquico": 2, "titulo": "x", "_source_file": "n.md"}
    errs = "\n".join(validate_vault_data(_vd(normas=[norma], articulos=[origen, destino], aristas=[generica])))
    assert "debe partir del artículo que la contiene" in errs
    sin_cita = {**generica, "id": "arista/s", "origen_id": origen["id"]}
    assert "falta `ancla_texto`" in "\n".join(validate_vault_data(_vd(normas=[norma], articulos=[origen, destino], aristas=[sin_cita])))
    inventada = {**sin_cita, "id": "arista/i", "ancla_texto": "remite a la Ley del Mercado de Valores"}
    assert "no aparece literalmente" in "\n".join(validate_vault_data(_vd(normas=[norma], articulos=[origen, destino], aristas=[inventada])))
    buena = {**sin_cita, "id": "arista/b", "ancla_texto": "debe inscribir todas sus acciones en el Registro Público del Mercado de Valores"}
    assert "arista/b" not in "\n".join(validate_vault_data(_vd(normas=[norma], articulos=[origen, destino], aristas=[buena])))
    implicita = {**sin_cita, "id": "arista/m", "ancla_en": "ninguna", "justificacion": "Relación sistemática sin remisión expresa."}
    assert "arista/m" not in "\n".join(validate_vault_data(_vd(normas=[norma], articulos=[origen, destino], aristas=[implicita])))


def test_fundamento_normativo_exige_cita_del_encabezado_rango_y_version_de_la_epoca():
    """De dónde nace una norma: cita literal del encabezado, en norma de rango igual o superior, versión de la época."""
    const = {"id": "pe/const/1993", "jurisdiccion": "pe", "tipo_dispositivo": "CONSTITUCION", "rango_jerarquico": 1, "_source_file": "c.md"}
    art104 = {"id": "pe/const/1993/art/104@1993-12-31", "norma_id": "pe/const/1993", "numero_articulo": "104",
              "vigente_desde": "1993-12-31", "vigente_hasta": "2026-07-26", "estado": "SUSTITUIDO",
              "contenido_md": "Artículo 104.- El Congreso puede delegar…", "_source_file": "104.md"}
    art104_n = {**art104, "id": "pe/const/1993/art/104@2026-07-27", "vigente_desde": "2026-07-27", "vigente_hasta": None,
                "estado": "VIGENTE", "_source_file": "104b.md"}
    dl = {"id": "pe/dl/1034", "jurisdiccion": "pe", "tipo_dispositivo": "DECRETO_LEGISLATIVO", "rango_jerarquico": 2,
          "fecha_publicacion": "2008-06-25", "_source_file": "dl.md",
          "encabezado_oficial": "Que, de conformidad con lo establecido en el Artículo 104 de la Constitución Política del Perú, mediante Ley Nº 29157…"}
    res = {"id": "pe/res-sbs/1-2020", "jurisdiccion": "pe", "tipo_dispositivo": "RESOLUCION_SBS", "rango_jerarquico": 5,
           "fecha_publicacion": "2020-01-01", "_source_file": "r.md", "encabezado_oficial": "En uso de las atribuciones conferidas por la SBS"}
    normas = [const, dl, res]
    ok = {"id": "arista/ok", "origen_id": "pe/dl/1034", "destino_id": art104["id"], "tipo": "SE_FUNDAMENTA_EN",
          "via": "competencia_constitucional", "nivel_confianza": "verificado_humano", "ancla_en": "origen",
          "ancla_texto": "de conformidad con lo establecido en el Artículo 104 de la Constitución", "_source_file": "a.md"}

    def errs(*aristas):
        return "\n".join(validate_vault_data(_vd(normas=normas, articulos=[art104, art104_n], aristas=list(aristas))))

    assert "arista/ok" not in errs(ok)  # la versión sustituida es legítima: era la que regía en 2008
    assert "no aparece literalmente en el encabezado" in errs({**ok, "id": "arista/x", "ancla_texto": "por mandato del art. 104"})
    assert "no regía cuando se dictó" in errs({**ok, "id": "arista/v", "destino_id": art104_n["id"]})
    assert "`via` válida" in errs({**ok, "id": "arista/w", "via": "porque sí"})
    inversa = {**ok, "id": "arista/r", "origen_id": "pe/dl/1034", "destino_id": "pe/res-sbs/1-2020"}
    assert "de rango inferior" in errs(inversa)


def test_tuo_conserva_el_rango_de_la_norma_que_ordena_y_niveles():
    from iusgraph.models import nivel_normativo

    dl = {"id": "pe/dl/1034", "jurisdiccion": "pe", "tipo_dispositivo": "DECRETO_LEGISLATIVO", "rango_jerarquico": 2, "_source_file": "a.md"}
    tuo = {"id": "pe/ds/111-2024-pcm", "jurisdiccion": "pe", "tipo_dispositivo": "DECRETO_SUPREMO", "rango_jerarquico": 3,
           "tuo_de": "pe/dl/1034", "_source_file": "b.md"}
    errs = "\n".join(validate_vault_data(_vd(normas=[dl, tuo])))
    assert "el TUO tiene el rango de la norma que ordena" in errs
    tuo["rango_jerarquico"] = 2
    assert "pe/ds/111-2024-pcm" not in "\n".join(validate_vault_data(_vd(normas=[dl, tuo])))
    assert nivel_normativo(tuo) == "LEGAL"
    assert nivel_normativo({"id": "can/decision/486", "tipo_dispositivo": "DECISION_CAN", "rango_jerarquico": 1}) == "SUPRANACIONAL"
    assert nivel_normativo({"id": "pe/res-sbs/789-2018", "tipo_dispositivo": "RESOLUCION_SBS", "rango_jerarquico": 5}) == "ADMINISTRATIVO"


def test_listar_normas_reporta_inventario_y_detecta_truncamientos(entorno):
    from iusgraph.mcp_server import INSTRUCCIONES_SERVIDOR, query_listar_normas, _parece_truncado
    from iusgraph.models import separar_notas_editoriales

    res = query_listar_normas(entorno["db"])
    assert res["resumen"]["total_normas"] >= 1
    assert res["resumen"]["total_articulos"] >= 1
    assert all("articulos_total" in n and "articulos_vigentes" in n for n in res["normas"])
    assert _parece_truncado("El tratamiento de datos personales solo puede ser efectuado por las")
    assert not _parece_truncado("El tratamiento de datos personales solo puede ser efectuado por las entidades públicas competentes.")
    assert "consultar" in INSTRUCCIONES_SERVIDOR and "proponer" in INSTRUCCIONES_SERVIDOR and "revisión" in INSTRUCCIONES_SERVIDOR

    # Regresión: "en concordancia con..." dentro de la prosa normativa NO debe cortarse como nota editorial
    norm, notas = separar_notas_editoriales(
        "El Estado promueve la integración en concordancia con la política exterior.\nCONCORDANCIAS: D.S. Nº 001-2020"
    )
    assert norm == "El Estado promueve la integración en concordancia con la política exterior."
    assert notas == ["CONCORDANCIAS: D.S. Nº 001-2020"]

    # Lectura en lote por norma (ahorra cuota de llamadas MCP)
    sub = consultas.subgrafo_norma(entorno["db"], "pe/ley/29733", articulos=["13"], incluir_texto=True)
    assert len(sub["articulos"]) == 1
    assert "13.9 La comercialización" in sub["articulos"][0]["texto"]


def test_mcp_resolucion_tolerante_y_lote_preparar(entorno):
    from iusgraph.herramientas import lote_preparar
    from iusgraph.revisiones import Revisiones

    # Sin @fecha y con norma corta ("29733", "Art. 13")
    r1 = query_contexto_articulo(entorno["db"], articulo_id="pe/ley/29733/art/13", expandir="ninguno")
    assert r1["articulo"]["id"] == "pe/ley/29733/art/13@2011-07-04"
    r2 = query_contexto_articulo(entorno["db"], norma_id="29733", numero_articulo="Art. 13", expandir="ninguno")
    assert r2["articulo"]["id"] == "pe/ley/29733/art/13@2011-07-04"

    # Lote heterogéneo en 1 sola llamada
    rev = Revisiones(entorno["vault"], entorno["tmp"] / "p_lote", entorno["store"])
    lote = lote_preparar(
        entorno["db"],
        rev,
        observaciones=[
            {"target_id": "pe/ley/29733/art/13@2011-07-04", "tipo": "nota_personal", "texto_usuario": "Verificar reglamento vigente."},
        ],
        normas_spij=[
            {
                "norma_id": "pe/dl/9999",
                "titulo": "Decreto Legislativo de prueba",
                "tipo_dispositivo": "DECRETO_LEGISLATIVO",
                "spij_id": "H999999",
                "vigente_desde": "2025-01-01",
                "materias": ["materia/datos-personales"],
            }
        ],
    )
    assert lote["aceptada"] and lote["total_revisiones_creadas"] == 2
    assert "confirmar_revisiones" in lote["siguiente_paso"]


def test_atribucion_colaboradores_mcp_pr_y_wiki(entorno):
    from iusgraph.compiler import compile_vault
    from iusgraph.herramientas import wiki_preparar
    from iusgraph.revisiones import Revisiones
    from iusgraph.validator import validate_vault
    from iusgraph.viewer import build_wiki_bundle

    enviados: list[dict] = []

    def _fake_enviar(archivos, titulo, cuerpo):
        enviados.append({"archivos": archivos, "titulo": titulo, "cuerpo": cuerpo})
        return {"enviada": True, "url": "https://github.com/dariodemh/IusGraph/pull/999"}

    # 1) Envío vía buzón (PR) con atribución de colaborador inyectada automáticamente en wiki + PR
    rev_pr = Revisiones(entorno["vault"], entorno["tmp"] / "p_attr", entorno["store"], enviar=_fake_enviar)
    prep = wiki_preparar(
        entorno["db"],
        rev_pr,
        slug="datos-personales-pe",
        titulo="Protección de datos personales (Perú)",
        materias=["materia/datos-personales"],
        jurisdicciones=["pe"],
        sintesis={"sintesis": "Síntesis enciclopédica del régimen de datos personales."},
        colaborador={"nombre": "Ana Pérez", "github": "anaperez", "rol": "Abogada regulatoria"},
    )
    assert prep.get("revision_id")
    res_pr = rev_pr.confirmar_lote(
        [prep["revision_id"]],
        decision="aprobar",
        respuesta_observaciones="sin_observaciones",
        atribucion="Carlos Ruiz (@cruiz) https://example.org/cruiz",
    )
    assert res_pr["ok"] and len(enviados) == 1
    assert "**Colaborador/a:** **Carlos Ruiz** ([@cruiz](https://github.com/cruiz))" in enviados[0]["cuerpo"]
    wiki_md_pr = enviados[0]["archivos"]["vault/wiki/datos-personales-pe.md"]
    assert "Ana Pérez" in wiki_md_pr and "Carlos Ruiz" in wiki_md_pr and "cruiz" in wiki_md_pr

    # 2) Escritura en vault local + validación + compilación + bundle del visor
    rev_loc = Revisiones(entorno["vault"], entorno["tmp"] / "p_attr2", entorno["store"])
    prep2 = wiki_preparar(
        entorno["db"],
        rev_loc,
        slug="datos-personales-pe",
        titulo="Protección de datos personales (Perú)",
        materias=["materia/datos-personales"],
        jurisdicciones=["pe"],
        sintesis={"sintesis": "Síntesis enciclopédica del régimen de datos personales."},
        colaborador={"nombre": "Ana Pérez", "github": "anaperez", "rol": "Abogada regulatoria"},
    )
    ok2 = rev_loc.confirmar(
        prep2["revision_id"],
        decision="aprobar",
        respuesta_observaciones="sin_observaciones",
        atribucion={"nombre": "Carlos Ruiz", "github": "cruiz", "url": "https://example.org/cruiz"},
    )
    assert ok2["ok"]
    assert validate_vault(entorno["vault"]) == []
    dist2 = entorno["tmp"] / "dist_attr"
    compile_vault(entorno["vault"], dist2)
    bundle = build_wiki_bundle(dist2 / "iusgraph.db", "datos-personales-pe")
    assert bundle is not None
    nombres = [c["nombre"] for c in bundle["colaboradores"]]
    assert "Ana Pérez" in nombres and "Carlos Ruiz" in nombres

