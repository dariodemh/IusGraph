"""Conectores, importación con historial, Akoma Ntoso, proyecto nuevo y servidor todo en uno (sin red)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from iusgraph import jurisdicciones, proyecto
from iusgraph.compiler import compile_vault
from iusgraph.conectores import akoma, boe, conector, conector_oficial, disponibles, tablas
from iusgraph.crear import crear_proyecto
from iusgraph.ingesta_externa import actualizar, importar
from iusgraph.validator import validate_vault


@pytest.fixture(autouse=True)
def _registro_limpio():
    yield
    jurisdicciones.reiniciar()
    proyecto._actual = proyecto.OFICIAL


@pytest.fixture
def mx(tmp_path: Path) -> Path:
    crear_proyecto(tmp_path / "mx", "bo", "Bolivia")
    return tmp_path / "mx"


def _csv(raiz: Path, filas: str) -> Path:
    (raiz / "leyes.csv").write_text("num,nombre,fecha,texto\n" + filas, encoding="utf-8")
    m = raiz / "mapeo.yaml"
    m.write_text("origen: leyes.csv\npais: bo\nformato_fecha: '%d/%m/%Y'\nfijos: {tipo: Ley}\n"
                 "columnas: {numero: num, titulo: nombre, fecha_publicacion: fecha, texto: texto}\n", encoding="utf-8")
    return m


def test_init_no_pisa_archivos_y_exige_nombre_de_pais_nuevo(tmp_path: Path):
    with pytest.raises(ValueError, match="nombre-pais"):
        crear_proyecto(tmp_path / "a", "zz")
    r = crear_proyecto(tmp_path / "a", "zz", "País: de «prueba»")
    assert "paises/zz.yaml" in r["creados"] and validate_vault(tmp_path / "a" / "vault") == []
    (tmp_path / "a" / "README.md").write_text("mío", encoding="utf-8")
    assert crear_proyecto(tmp_path / "a", "zz")["creados"] == []
    assert (tmp_path / "a" / "README.md").read_text(encoding="utf-8") == "mío"
    with pytest.raises(ValueError):
        crear_proyecto(tmp_path / "b", "../x", "X")


def test_importar_csv_segmenta_y_actualizar_conserva_la_version_anterior(mx: Path):
    m = _csv(mx, '10,Ley de Prueba,01/02/2020,"Artículo 1.- Objeto.\nRegula algo.\nArtículo 2.- La autoridad aplica el\nartículo 1 de esta Ley."\n')
    r = importar(mx / "vault", "tabla", {"mapeo": str(m)}, materias=["materia/civil/contratos"])
    assert r["ok"] and r["articulos_escritos"] == 2
    carpeta = mx / "vault/normas/bo-ley-10"
    assert "titulo_articulo: Objeto" in (carpeta / "art-1-2020-02-01.md").read_text(encoding="utf-8")
    assert "artículo 1 de esta Ley" in (carpeta / "art-2-2020-02-01.md").read_text(encoding="utf-8")

    sin_cambios = actualizar(mx / "vault")
    assert sin_cambios["ok"] and sin_cambios["con_cambios"] == [] and len(list(carpeta.glob("art-*.md"))) == 2

    _csv(mx, '10,Ley de Prueba,01/02/2020,"Artículo 1.- Objeto.\nRegula otra cosa."\n')
    cambio = actualizar(mx / "vault")
    assert cambio["con_cambios"][0]["modificados"] == 1
    versiones = sorted(carpeta.glob("art-1-*.md"))
    assert len(versiones) == 2 and "Regula algo." in versiones[0].read_text(encoding="utf-8")
    assert "estado: SUSTITUIDO" in versiones[0].read_text(encoding="utf-8")
    assert "estado: DEROGADO" in (carpeta / "art-2-2020-02-01.md").read_text(encoding="utf-8")
    assert validate_vault(mx / "vault") == []
    cuenta = compile_vault(mx / "vault", mx / "dist")
    assert cuenta["normas"] == 1 and cuenta["aristas"] >= 0


def test_importar_sqlite_y_errores_claros(mx: Path):
    c = sqlite3.connect(mx / "x.db")
    c.execute("CREATE TABLE a (norma TEXT, art TEXT, cuerpo TEXT, desde TEXT, hasta TEXT)")
    c.executemany("INSERT INTO a VALUES (?,?,?,?,?)", [("bo/ley/7", "1", "Texto viejo", "2010-01-01", "2014-12-31"), ("bo/ley/7", "1", "Texto nuevo", "2015-01-01", None)])
    c.commit()
    c.close()
    mapeo = {"origen": str(mx / "x.db"), "consulta": "SELECT * FROM a", "pais": "bo",
             "columnas": {"norma_id": "norma", "articulo": "art", "texto": "cuerpo", "vigente_desde": "desde", "vigente_hasta": "hasta"}}
    assert importar(mx / "vault", "tabla", {"mapeo": mapeo})["articulos_escritos"] == 2
    assert validate_vault(mx / "vault") == []
    with pytest.raises(ValueError, match="columnas"):
        importar(mx / "vault", "tabla", {"mapeo": {**mapeo, "columnas": {**mapeo["columnas"], "texto": "no_existe"}}})
    with pytest.raises(ValueError, match="Disponibles"):
        conector("no_existe")
    with pytest.raises(ValueError, match="no está registrado"):
        importar(mx / "vault", "tabla", {"mapeo": {**mapeo, "pais": "qq"}})


def test_la_conexion_con_clave_no_queda_escrita_en_el_vault(mx: Path, monkeypatch):
    fila = {"n": "5", "t": "Artículo 1.- Uno.\nTexto."}
    monkeypatch.setattr(tablas, "_filas_sql", lambda url, consulta: iter([fila]))
    importar(mx / "vault", "tabla", {"mapeo": {"consulta": "SELECT 1", "pais": "bo", "columnas": {"numero": "n", "texto": "t"}, "fijos": {"tipo": "Ley"}},
                                     "origen": "postgresql://usuario:secreto@servidor/base"})
    assert "secreto" not in (mx / "vault/normas/bo-ley-5/norma.md").read_text(encoding="utf-8")


def test_huggingface_pagina_las_filas(mx: Path, monkeypatch):
    todas = [{"row": {"n": str(i), "a": "1", "t": f"Texto {i}"}} for i in range(150)]
    pedidos = []

    def pagina(self, **q):
        pedidos.append(q["offset"])
        return {"rows": todas[q["offset"]:q["offset"] + 100], "num_rows_total": 150}

    monkeypatch.setattr(tablas.HuggingFace, "_pagina", pagina)
    r = importar(mx / "vault", "huggingface", {"mapeo": {"dataset": "a/b", "pais": "bo", "fijos": {"tipo": "Ley"},
                                                        "columnas": {"numero": "n", "articulo": "a", "texto": "t"}}})
    assert r["normas"] == 150 and pedidos == [0, 100]


BOE_META = """<response><data><metadatos><identificador>BOE-A-2015-10565</identificador><rango codigo="1300">Ley</rango>
<fecha_disposicion>20151001</fecha_disposicion><numero_oficial>39/2015</numero_oficial><titulo>Ley 39/2015 de prueba.</titulo>
<fecha_publicacion>20151002</fecha_publicacion><fecha_vigencia>20161002</fecha_vigencia><estatus_derogacion>N</estatus_derogacion>
<fecha_actualizacion>20260101T000000Z</fecha_actualizacion></metadatos></data></response>"""
BOE_TEXTO = """<response><data><texto>
<bloque id="ti" tipo="encabezado" titulo="TÍTULO I"><version fecha_vigencia="20161002"><p>TÍTULO I</p></version></bloque>
<bloque id="a9" tipo="precepto" titulo="Artículo 9">
<version id_norma="A" fecha_publicacion="20151002" fecha_vigencia="20161002"><p class="articulo">Artículo 9. Identificación.</p><p class="parrafo">1. Texto original.</p></version>
<version id_norma="B" fecha_publicacion="20220629" fecha_vigencia="20220630"><p class="articulo">Artículo 9. Identificación.</p><p class="parrafo">1. Texto nuevo.</p><blockquote><p class="nota_pie">Se modifica por la Ley B.</p></blockquote></version>
</bloque>
<bloque id="a10" tipo="precepto" titulo="Artículo 10">
<version id_norma="A" fecha_publicacion="20151002" fecha_vigencia="20161002"><p class="articulo">Artículo 10. Sede.</p><p class="parrafo">La sede es electrónica.</p></version>
<version id_norma="B" fecha_publicacion="20220629" fecha_vigencia="20220630"><p class="articulo">Artículo 10.</p><p class="parrafo">(Derogado)</p></version></bloque>
<bloque id="a11" tipo="precepto" titulo="Artículo 11"><version id_norma="A" fecha_publicacion="20151002" fecha_vigencia="99999999"><p class="articulo">Artículo 11.</p><p class="parrafo">Sin fecha de entrada en vigor.</p></version></bloque>
<bloque id="as2021" tipo="precepto" titulo="Arts. 20 a 21"><version id_norma="B" fecha_publicacion="20220629" fecha_vigencia="20220630"><p class="articulo">Art. veinte a veintiuno.</p><p class="parrafo">(Derogados)</p></version></bloque>
</texto></data></response>"""


@pytest.mark.parametrize("texto, n", [("vigésima primera", 21), ("vigesimoctava", 28), ("decimotercera", 13), ("única", 0), ("trigésimo sexta", 36), ("casa", None)])
def test_ordinales_del_boe(texto, n):
    assert boe.ordinal(texto) == n


@pytest.mark.parametrize("texto, n", [("ciento cincuenta y uno", 151), ("primero", 1), ("ochenta y siete", 87), ("de la ley", None)])
def test_numeros_escritos_con_palabras(texto, n):
    assert boe.en_letras(texto) == n


def test_boe_trae_todas_las_versiones(tmp_path: Path, monkeypatch):
    crear_proyecto(tmp_path / "es", "es")
    monkeypatch.setattr(boe, "descargar", lambda url, *a, **k: (BOE_META if url.endswith("metadatos") else BOE_TEXTO).encode())
    r = importar(tmp_path / "es/vault", "boe_es", {"id_norma": "BOE-A-2015-10565"})
    assert r["ok"] and r["detalle"][0]["norma_id"] == "es/ley/39-2015"
    carpeta = tmp_path / "es/vault/normas/es-ley-39-2015"
    vieja, nueva = (carpeta / "art-9-2016-10-02.md").read_text(encoding="utf-8"), (carpeta / "art-9-2022-06-30.md").read_text(encoding="utf-8")
    assert "vigente_hasta: '2022-06-29'" in vieja and "SUSTITUIDO" in vieja
    assert "Texto nuevo" in nueva and "Se modifica por la Ley B." in nueva.split("---")[1]
    derogado = (carpeta / "art-10-2016-10-02.md").read_text(encoding="utf-8")
    assert "DEROGADO" in derogado and "vigente_hasta: '2022-06-29'" in derogado and "La sede es electrónica" in derogado
    assert not list(carpeta.glob("art-11-*"))  # el BOE no dice desde cuándo rige: no se publica
    assert len(list(carpeta.glob("art-2[01]-*"))) == 2
    assert validate_vault(tmp_path / "es/vault") == []
    with pytest.raises(ValueError):
        list(conector("boe_es").obtener(id_norma="../../etc"))


AKN_INGLES = """<akomaNtoso xmlns="http://docs.oasis-open.org/legaldocml/ns/akn/3.0"><act name="act"><meta><identification source="#x">
<FRBRWork><FRBRuri value="/akn/gb/act/1998/42"/><FRBRdate date="1998-11-09" name="enacted"/><FRBRnumber value="42"/></FRBRWork>
<FRBRExpression><FRBRdate date="2026-01-01" name="validFrom"/></FRBRExpression></identification>
<lifecycle source="#"><eventRef eId="e1" date="2004-06-22" source="#"/></lifecycle>
<temporalData source="#"><temporalGroup eId="p1"><timeInterval start="#e1"/></temporalGroup></temporalData></meta>
<body><part eId="part-1"><heading>Part</heading>
<section eId="section-1" period="#p1"><num>1</num><heading>Rights.</heading><subsection><num>(1)</num><content><p>In this Act <noteRef href="#n"/>rights.</p></content></subsection></section>
<section eId="section-2"><num>2</num><heading>Two</heading><content><p>Text <del>old</del>new.</p></content></section></part></body></act></akomaNtoso>"""


def test_akoma_ntoso_lee_secciones_con_su_fecha(tmp_path: Path):
    crear_proyecto(tmp_path / "gb", "gb", "Reino Unido", idioma="en")
    f = tmp_path / "ley.xml"
    f.write_text(AKN_INGLES, encoding="utf-8")
    n = next(iter(conector("akoma_ntoso").obtener(origen=str(f), norma_id="gb/ley/42-1998", titulo="Human Rights Act")))
    assert [(a.numero, a.titulo, a.vigente_desde) for a in n.articulos] == [("1", "Rights", "2004-06-22"), ("2", "Two", "1998-11-09")]
    assert n.articulos[0].texto == "(1) In this Act rights." and n.articulos[1].texto == "Text new."
    assert importar(tmp_path / "gb/vault", "akoma_ntoso", {"origen": str(f), "norma_id": "gb/ley/42-1998", "titulo": "Human Rights Act"})["ok"]
    f.write_text('<!DOCTYPE a [<!ENTITY x "y">]><a/>', encoding="utf-8")
    with pytest.raises(ValueError, match="entidades"):
        list(conector("akoma_ntoso").obtener(origen=str(f), pais="gb"))


def test_exportar_akoma_ntoso_ida_y_vuelta(mx: Path):
    m = _csv(mx, '10,Ley de Prueba,01/02/2020,"Artículo 1.- Objeto.\nRegula <algo> & más.\n\nSegundo párrafo.\nArtículo 2.- Fin.\nTermina."\n')
    importar(mx / "vault", "tabla", {"mapeo": str(m)})
    compile_vault(mx / "vault", mx / "dist")
    xml = akoma.exportar(mx / "dist/iusgraph.db", "bo/ley/10")
    (mx / "ley.xml").write_text(xml, encoding="utf-8")
    n = next(iter(conector("akoma_ntoso").obtener(origen=str(mx / "ley.xml"), norma_id="bo/ley/10")))
    assert n.titulo == "Ley de Prueba" and [(a.numero, a.titulo) for a in n.articulos] == [("1", "Objeto"), ("2", "Fin")]
    assert n.articulos[0].texto == "Regula <algo> & más.\n\nSegundo párrafo."
    assert akoma.exportar(mx / "dist/iusgraph.db", "bo/ley/10", "2019-01-01").count("<article") == 0
    with pytest.raises(ValueError):
        akoma.exportar(mx / "dist/iusgraph.db", "bo/ley/999")


def test_titulo_del_senado_sale_del_texto_y_no_de_la_pestana():
    from iusgraph.fuentes_vivo import _titulo

    pag = ('<title>Leyes desde 1992 [LEY_1480_2011]</title><p class="centrado"><SPAN><span class="b">LEY 1480 DE 2011</span></SPAN></p>'
           '<p class="centrado">(octubre 12)</p><p class="centrado">Por medio de la cual se expide el Estatuto del Consumidor.</p>')
    assert _titulo(pag) == "Ley 1480 de 2011, por medio de la cual se expide el Estatuto del Consumidor"
    assert _titulo("<title>Otra  página</title>") == "Otra página"


def test_por_mcp_solo_se_exponen_fuentes_oficiales():
    assert {c["nombre"] for c in disponibles()} >= {"boe_es", "bcn_cl", "senado_co", "akoma_ntoso", "tabla", "huggingface"}
    assert conector_oficial("es").nombre == "boe_es" and conector_oficial("pe") is None
    from iusgraph.consultas import sugerencia_spij

    s = sugerencia_spij("es/ley/39-2015")
    assert s["tool"] == "buscar_norma_externa" and s["args"] == {"pais": "es", "tipo": "Ley", "numero": "39/2015"}
    assert "aún no integrado" in sugerencia_spij("mx/ley/1-2000")["nota"]
    assert not conector("akoma_ntoso").oficial and not conector("tabla").oficial


def test_proyecto_y_paises_viajan_en_la_base(mx: Path):
    from iusgraph.mcp_server import deducir_accion, instrucciones_para
    from iusgraph.viewer import build_index_snapshot, export_static_web

    importar(mx / "vault", "tabla", {"mapeo": str(_csv(mx, '1,Ley Uno,01/02/2020,"Artículo 1.- Uno.\nTexto."\n'))})
    compile_vault(mx / "vault", mx / "dist")
    jurisdicciones.reiniciar()
    i = build_index_snapshot(mx / "dist/iusgraph.db")
    assert i["sitio"]["nombre"] == "Normas de Bolivia" and i["sitio"]["mcp_url"] == "" and [j["codigo"] for j in i["jurisdicciones"]] == ["bo"]
    export_static_web(mx / "dist/iusgraph.db", mx / "web")
    assert "<title>Normas de Bolivia" in (mx / "web/es/buscar/index.html").read_text(encoding="utf-8")
    from iusgraph.mcp_server import cargar_contexto

    cargar_contexto(mx / "dist/iusgraph.db")
    assert "Normas de Bolivia: normas de Bolivia" in instrucciones_para(mx / "dist/iusgraph.db")
    assert deducir_accion({"pregunta": "¿?"}) == "concepto" and deducir_accion({"norma_id": "x", "numero_articulo": "1"}) == "articulo"
    assert deducir_accion({}) == "wikis"


def test_iusgraph_yaml_rechaza_datos_que_romperian_la_pagina():
    with pytest.raises(proyecto.ProyectoInvalido):
        proyecto.desde_datos({"mcp_url": "javascript:alert(1)"})
    with pytest.raises(proyecto.ProyectoInvalido):
        proyecto.desde_datos({"nombr": "x"})
    from iusgraph.viewer import html_del_visor

    h = html_del_visor(proyecto.desde_datos({"nombre": "</script><b>"}))
    assert "</script><b>" not in h


def test_servidor_todo_en_uno(mx: Path, monkeypatch):
    pytest.importorskip("starlette")
    pytest.importorskip("mcp")
    import asyncio

    from iusgraph import servidor
    from iusgraph.mcp_server import create_mcp_server

    m = _csv(mx, '1,Ley Uno,01/02/2020,"Artículo 1.- Uno.\nTexto."\n')
    importar(mx / "vault", "tabla", {"mapeo": str(m)})
    trabajo = mx / ".iusgraph"
    trabajo.mkdir()
    antes = servidor.huella(mx)
    assert servidor.preparar(mx, trabajo) == [] and servidor.huella(mx) == antes
    s = create_mcp_server(trabajo / "iusgraph.db", proposals_dir=mx / "proposals", vault_dir=mx / "vault")
    servidor.registrar_web(s, trabajo / "web")
    app = s.streamable_http_app()

    def pedir(ruta: str) -> tuple[int, str]:
        """GET directo contra la aplicación ASGI, sin cliente HTTP ni puerto."""
        salida: list[dict] = []

        async def enviar(m):
            salida.append(m)

        pendientes = [{"type": "http.request", "body": b"", "more_body": False}]

        async def recibir():
            if not pendientes:
                await asyncio.Event().wait()  # el cliente sigue conectado: no llega nada más
            return pendientes.pop()

        asyncio.run(app({"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "GET", "scheme": "http", "path": ruta,
                         "raw_path": ruta.encode(), "root_path": "", "query_string": b"", "headers": [(b"host", b"127.0.0.1:8000")],
                         "client": ("127.0.0.1", 1), "server": ("127.0.0.1", 8000)}, recibir, enviar))
        return salida[0]["status"], b"".join(m.get("body", b"") for m in salida[1:]).decode()

    assert pedir("/salud") == (200, "ok") and "Normas de Bolivia" in pedir("/")[1]
    assert json.loads(pedir("/index.json")[1])["counts"]["normas"] == 1
    assert pedir("/../iusgraph.db")[0] == 404 and pedir("/no-existe")[0] == 404

    # Un error en el vault no reemplaza la última versión buena
    norma = mx / "vault/normas/bo-ley-1/norma.md"
    norma.write_text(norma.read_text(encoding="utf-8").replace("tipo_dispositivo: LEY", "tipo_dispositivo: NADA"), encoding="utf-8")
    assert servidor.huella(mx) != antes and servidor.preparar(mx, trabajo) and pedir("/")[0] == 200


def test_jurisprudencia_se_busca_por_texto_norma_y_fuerza():
    from iusgraph.consultas import buscar_jurisprudencia

    raiz = Path(__file__).resolve().parents[1]
    import tempfile

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        compile_vault(raiz / "vault", Path(d))
        db = Path(d) / "iusgraph.db"
        todas = buscar_jurisprudencia(db, limite=100)
        assert todas["total"] >= 1
        una = todas["jurisprudencia"][0]
        assert una["id"] in {j["id"] for j in buscar_jurisprudencia(db, norma_id=una["normas"][0], limite=100)["jurisprudencia"]}
        assert all(j["es_precedente_vinculante"] for j in buscar_jurisprudencia(db, solo_vinculante=True, limite=100)["jurisprudencia"])
        assert buscar_jurisprudencia(db, texto="motivación", limite=100)["total"] >= 1
        assert "nota" in buscar_jurisprudencia(db, texto="zzzqqq")
