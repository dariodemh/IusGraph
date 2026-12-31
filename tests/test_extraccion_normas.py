"""Regresiones de extracción: citas a normas, definiciones y lectura de artículos vía MCP.

Cada caso reproduce un fallo real observado en el corpus publicado (diciembre 2026).
"""

import json
import sqlite3

from iusgraph.intra import extraer_relaciones
from iusgraph.intra.definiciones import extraer_definiciones
from iusgraph.intra.extractor import _contenedor
from iusgraph.intra.normas_ref import ResolutorNormas

NORMAS = [
    {"id": "pe/ley/27444", "titulo": "Ley del Procedimiento Administrativo General", "nombre_corto": "Ley del Procedimiento Administrativo General"},
    {"id": "pe/ds/004-2019-jus", "titulo": "Texto Único Ordenado de la Ley Nº 27444, Ley del Procedimiento Administrativo General",
     "vigente_desde": "2019-01-25", "vigente_hasta": "2026-04-30"},
    {"id": "pe/ds/006-2026-jus", "titulo": "Texto Único Ordenado de la Ley Nº 27444, Ley del Procedimiento Administrativo General",
     "vigente_desde": "2026-05-01"},
    {"id": "pe/ley/29733", "titulo": "Ley de Protección de Datos Personales (Ley Nº 29733)", "nombre_corto": "Ley de Protección de Datos Personales"},
    {"id": "pe/ds/016-2024-jus", "titulo": "Reglamento de la Ley Nº 29733, Ley de Protección de Datos Personales"},
    {"id": "pe/dl/295", "titulo": "Código Civil (Decreto Legislativo Nº 295)", "nombre_corto": "Código Civil"},
    {"id": "pe/ley/26887", "titulo": "Ley General de Sociedades (Ley Nº 26887)", "nombre_corto": "Ley General de Sociedades"},
    {"id": "pe/ley/26702", "titulo": "Ley General del Sistema Financiero y del Sistema de Seguros (Ley Nº 26702)"},
    {"id": "pe/res-sbs/0480-2019", "titulo": "Reglamento General de las Cooperativas (Resolución SBS Nº 0480-2019)"},
]
R = ResolutorNormas(NORMAS)
REG = "pe/ds/016-2024-jus"
ALIAS_REG = {"ley": "pe/ley/29733", "ley general": "pe/ley/26702"}


def destino(trailing, fecha="2025-06-01", alias=ALIAS_REG):
    return _contenedor(trailing, REG, "pe", alias, R, fecha)[:2]


def test_numero_con_n_punto_ordinal_no_cae_en_el_alias_del_reglamento():
    # Antes: "Ley N.º 27444" no se reconocía y "la Ley" se resolvía al alias del reglamento (Ley 29733).
    assert destino(" de la Ley N.º 27444, Ley del Procedimiento Administrativo General") == ("pe/ley/27444", None)
    assert destino(" de la Ley Nro. 27444") == ("pe/ley/27444", None)


def test_y_siguientes_y_numeral_intermedio_no_cortan_el_contenedor():
    assert destino(" y siguientes de la Ley 27444, Ley del Procedimiento") == ("pe/ley/27444", None)
    assert destino(", numeral 3), de la Ley 27444, Ley del Procedimiento") == ("pe/ley/27444", None)
    assert destino(".2 de la Ley Nº 27444, Ley del Procedimiento") == ("pe/ley/27444", None)


def test_tuo_y_reglamento_se_resuelven_por_fecha():
    assert destino(" del Texto Único Ordenado de la Ley Nº 27444", fecha="2020-01-01") == ("pe/ds/004-2019-jus", None)
    assert destino(" del TUO de la Ley N° 27444", fecha="2026-06-01") == ("pe/ds/006-2026-jus", None)
    assert destino(" del Reglamento de la Ley N° 29733") == ("pe/ds/016-2024-jus", None)
    nid, motivo = destino(" del Texto Único Ordenado de la Ley 27806, Ley de Transparencia")
    assert nid is None and motivo == "tuo_no_ingestado"


def test_citas_por_nombre_y_prefijos_reales_del_corpus():
    assert destino(" del Código Civil") == ("pe/dl/295", None)
    assert destino(" de la Ley General de Sociedades") == ("pe/ley/26887", None)  # no el alias "Ley General"
    assert destino(" de la Ley General.") == ("pe/ley/26702", None)  # alias del glosario, de varias palabras
    assert destino(" de la Resolución SBS Nº 480-2019") == ("pe/res-sbs/0480-2019", None)
    assert destino(" de la Ley, se aplica") == ("pe/ley/29733", None)


def _art(nid, num, texto, desde="2020-01-01", **kw):
    return {"id": f"{nid}/art/{num}@{desde}", "norma_id": nid, "numero_articulo": num, "vigente_desde": desde,
            "jurisdiccion": "pe", "contenido_md": texto, **kw}


def test_enumeracion_con_contenedor_al_final_y_texto_citado():
    arts = [
        _art("pe/ley/26887", "97", "Artículo 97.- Preferencia"),
        _art("pe/ley/26887", "255", "Artículo 255.- Otro"),
        _art("pe/ley/26887", "262-i", "Artículo 262-I.- Otro"),
        _art("pe/dl/9001", "1", "Artículo 1.- Modificación\n\nModifícanse el artículo 97, el artículo 255 y el artículo 262-I de la "
             "Ley General de Sociedades, en los términos siguientes:\n› “Artículo 97.- Preferencia de las acciones”"),
    ]
    res = extraer_relaciones(arts, [n["id"] for n in NORMAS] + ["pe/dl/9001"], normas=NORMAS)
    destinos = {a["destino_id"] for a in res["aristas"] if a["origen_id"].startswith("pe/dl/9001/")}
    assert destinos == {"pe/ley/26887/art/97@2020-01-01", "pe/ley/26887/art/255@2020-01-01", "pe/ley/26887/art/262-i@2020-01-01"}
    assert not [r for r in res["no_resueltas"] if r["norma_destino_id"] == "pe/dl/9001"]


def test_definiciones_con_punto_y_sin_encabezados_de_disposiciones():
    a = _art("pe/ley/29733", "2", "Artículo 2.- Definiciones\n\nPara todos los efectos de la presente Ley, se entiende por:\n\n"
             "1. Banco de datos personales. Conjunto organizado de datos personales.\n\n4. Datos personales. Toda información sobre una persona natural.")
    assert {d["termino"] for d in extraer_definiciones(a)} == {"Banco de datos personales", "Datos personales"}
    disp = _art("pe/ley/29733", "dcf-8", "Octava Disposición Complementaria Final.- Información sensible\n\n"
                "Para los efectos de lo dispuesto en la Ley 27489, se entiende por información sensible la definida como dato sensible.")
    assert extraer_definiciones(disp) == []


# ---------------------------------------------------------------------------------------------------- lectura MCP
def _db(tmp_path):
    db = tmp_path / "mini.db"
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE normas (id TEXT PRIMARY KEY, payload_json TEXT)")
    c.execute("CREATE TABLE articulos (id TEXT PRIMARY KEY, jurisdiccion TEXT, norma_id TEXT, numero_articulo TEXT, titulo_articulo TEXT, "
              "vigente_desde TEXT, vigente_hasta TEXT, estado TEXT, materias_json TEXT, contenido_md TEXT, payload_json TEXT, linaje_id TEXT, hash_contenido TEXT)")
    c.execute("CREATE TABLE aristas (id TEXT, origen_id TEXT, destino_id TEXT, tipo TEXT, subtipo TEXT, fuerza TEXT, nivel_confianza TEXT, ancla_en TEXT, "
              "ancla_texto TEXT, regla_parser TEXT, requiere_clasificacion INTEGER, derivada INTEGER, alcance TEXT, estado TEXT, payload_json TEXT)")
    c.execute("CREATE TABLE antinomias (id TEXT, norma_a_id TEXT, norma_b_id TEXT, payload_json TEXT)")
    c.execute("CREATE TABLE referencias_no_resueltas (id TEXT, origen_id TEXT, norma_destino_id TEXT, texto_referencia TEXT, motivo TEXT, "
              "candidatos_json TEXT, regla_parser TEXT, slug_buscado TEXT)")
    c.execute("INSERT INTO normas VALUES (?, ?)", ("pe/ley/29733", json.dumps({"id": "pe/ley/29733", "numero": "29733", "titulo": "Ley de Protección de Datos Personales"})))
    filas = [
        ("2", "2011-07-04", "2017-01-07", "SUSTITUIDO", "Artículo 2.- Definiciones (texto original)", 2),
        ("2", "2017-01-08", None, "VIGENTE", "Artículo 2.- Definiciones (texto vigente)", 2),
        ("13", "2011-07-04", None, "VIGENTE", "Artículo 13. Alcances\n\n       13.1 El tratamiento…\n\n      13.2 Las limitaciones…", 13),
        ("dcf-1", "2011-07-04", None, "VIGENTE", "Primera Disposición Complementaria Final.- Reglamento de la Ley", 41),
    ]
    for slug, desde, hasta, estado, texto, orden in filas:
        aid = f"pe/ley/29733/art/{slug}@{desde}"
        num = "Primera Disposición Complementaria Final" if slug == "dcf-1" else slug
        payload = {"id": aid, "norma_id": "pe/ley/29733", "numero_articulo": num, "vigente_desde": desde, "vigente_hasta": hasta,
                   "estado": estado, "contenido_md": texto, "orden_documento": orden, "linaje_id": f"pe/ley/29733/prov/{slug}"}
        c.execute("INSERT INTO articulos VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (aid, "pe", "pe/ley/29733", num, None, desde, hasta, estado, "[]", texto, json.dumps(payload), payload["linaje_id"], None))
    c.commit()
    c.close()
    return db


def test_fecha_en_el_id_devuelve_la_version_de_ese_dia(tmp_path):
    from iusgraph.mcp_server import query_contexto_articulo

    db = _db(tmp_path)
    r = query_contexto_articulo(db, articulo_id="pe/ley/29733/art/2@2015-01-01", expandir="ninguno")
    assert r["articulo"]["id"] == "pe/ley/29733/art/2@2011-07-04" and r["fecha_consulta"] == "2015-01-01"
    assert query_contexto_articulo(db, articulo_id="29733/art/2", expandir="ninguno")["articulo"]["id"].endswith("@2017-01-08")
    err = query_contexto_articulo(db, articulo_id="pe/ley/29733/art/2@1990-01-01", expandir="ninguno")
    assert "versiones_disponibles" in err


def test_disposiciones_por_nombre_y_errores_utiles(tmp_path):
    from iusgraph.mcp_server import query_contexto_articulo

    db = _db(tmp_path)
    for pedido in ("29733/art/Primera Disposición Complementaria Final", "29733/art/Primera DCF", "29733/art/dcf-1"):
        assert query_contexto_articulo(db, articulo_id=pedido, expandir="ninguno")["articulo"]["id"] == "pe/ley/29733/art/dcf-1@2011-07-04"
    r = query_contexto_articulo(db, articulo_id="pe/dl/1071/art/2", expandir="ninguno")
    assert r["norma_no_ingestada"] and r["sugerencia_conector"]["args"] == {"numero": "1071"}
    r = query_contexto_articulo(db, articulo_id="29733/art/999", expandir="ninguno")
    assert "sugerencia_conector" in r and r["articulos_en_grafo"] == 3


def test_subgrafo_ordena_filtra_vigentes_y_reporta_faltantes(tmp_path):
    from iusgraph.consultas import subgrafo_norma

    db = _db(tmp_path)
    r = subgrafo_norma(db, "pe/ley/29733", articulos=["13", "2", "Primera", "999"], incluir_texto=True)
    assert [a["id"] for a in r["articulos"]] == ["pe/ley/29733/art/2@2017-01-08", "pe/ley/29733/art/13@2011-07-04", "pe/ley/29733/art/dcf-1@2011-07-04"]
    assert r["no_encontrados"] == [{"pedido": "999", "motivo": "no_esta_en_el_grafo"}]
    assert "\n13.2" in r["articulos"][1]["texto"]  # sin sangrías heredadas del HTML
    todas = subgrafo_norma(db, "pe/ley/29733", incluir_historicas=True)
    assert todas["total_articulos"] == 4


def test_ley_citada_por_su_numero_lleva_a_su_texto_refundido():
    """Chile: «ley N° 18.290» es hoy el DFL 1 de 2009. Antes del refundido los artículos tenían otros números."""
    from iusgraph.intra.extractor import _contenedor

    r = ResolutorNormas([{"id": "cl/dfl/1-2009", "titulo": "DFL Nº 1 (2009) — Ley de Tránsito", "vigente_desde": "2009-10-29"}])
    cita = lambda fecha: _contenedor(" de la ley N° 18.290, de Tránsito", "cl/ley/21088", "cl", {}, r, fecha)[0]  # noqa: E731
    assert cita("2018-11-11") == "cl/dfl/1-2009" and cita("2005-01-01") == "cl/ley/18290"
    assert _contenedor(" de la ley N° 18.575", "cl/ley/21088", "cl", {}, r, "2018-11-11")[0] == "cl/ley/18575"  # el refundido no está cargado


def test_las_leyes_nuevas_se_encuentran_por_su_nombre():
    from pathlib import Path

    import yaml

    fichas = [yaml.safe_load(p.read_text(encoding="utf-8").split("---\n")[1]) for p in (Path(__file__).parents[1] / "vault" / "normas").glob("*/norma.md")]
    r = ResolutorNormas(fichas)
    for pais, cita, norma in (("cl", "Código Procesal Penal", "cl/ley/19696"), ("cl", "Ley sobre Impuesto a las Ventas y Servicios", "cl/dl/825-1974"),
                              ("cl", "Código Tributario", "cl/dl/830-1974"), ("pe", "Ley de Partidos Políticos", "pe/ley/28094"),
                              ("pe", "Ley Universitaria", "pe/ley/30220"), ("co", "Código Nacional de Policía y Convivencia", "co/ley/1801-2016")):
        assert (r.por_alias(cita, pais) or r.por_nombre(cita, pais)) == norma, cita
