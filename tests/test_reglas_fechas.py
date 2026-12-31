"""Reglas de fecha y de limpieza que salieron de la cuarta medición de precisión."""

import re
from pathlib import Path

import yaml

from iusgraph.consolidacion import _corregir_rotulos, _limpiar
from iusgraph.fuentes_vivo import leer_xml_cl

RAIZ = Path(__file__).parents[1]


def test_articulo_con_letra_despues_del_punto():
    t = "Artículo 36.- A. Procedimientos estandarizados\n\n36-A.1 Mediante decreto supremo se aprueban."
    assert _corregir_rotulos(t).startswith("Artículo 36-A.-")
    t = "Artículo 7.- A. Las partes\n\nPueden pactar."
    assert _corregir_rotulos(t) == t


def test_titulo_siguiente_con_su_nota():
    t = "228.2 Son actos que agotan la vía.\n\nDel procedimiento trilateral y del procedimiento sancionador\n\n(Denominación modificada por el artículo 3 del Decreto Legislativo Nº 1272)"
    assert _limpiar(t.split("\n")).strip() == "228.2 Son actos que agotan la vía."


def test_transitorios_que_leychile_no_marca():
    parte = lambda tipo, texto, dentro="", nombre="": (f'<EstructuraFuncional transitorio="no transitorio" tipoParte="{tipo}" fechaVersion="2023-01-04" derogado="no derogado"><Texto>{texto}</Texto>'
                                                      f"<Metadatos><NombreParte>{nombre}</NombreParte></Metadatos><EstructurasFuncionales>{dentro}</EstructurasFuncionales></EstructuraFuncional>")
    xml = ('<?xml version="1.0" encoding="UTF-8"?><Norma xmlns="http://www.leychile.cl/esquemas" normaId="1" fechaVersion="2023-01-04"><Identificador fechaPublicacion="2023-01-04"><TiposNumeros><TipoNumero><Tipo>Ley</Tipo><Numero>1</Numero></TipoNumero></TiposNumeros></Identificador>'
           "<EstructurasFuncionales>" + parte("Artículo", "Artículo 1.- Regla.", nombre="1")
           + parte("Título", "     Disposiciones transitorias", parte("Artículo", "Artículo primero.- Esta ley rige desde su publicación.", nombre="primero")) + "</EstructurasFuncionales></Norma>")
    assert [a["numero"] for a in leer_xml_cl(xml.encode())["articulos"]] == ["1", "primero transitorio"]


def test_las_reglas_por_numero_dicen_en_que_se_apoyan():
    for pais in ("colombia", "chile"):
        normas = yaml.safe_load((RAIZ / f"fuentes/{pais}.yaml").read_text(encoding="utf-8"))
        for norma, cfg in normas.items():
            if not isinstance(cfg, dict):
                continue
            for n, regla in {**(cfg.get("articulos") or {}), **(cfg.get("por_numero") or {})}.items():
                if isinstance(regla, dict):
                    assert regla.get("cita") or regla.get("nota") or regla.get("duda") or regla.get("norma"), f"{norma} {n}: sin respaldo"


def test_nota_aclaratoria_no_se_mezcla_con_la_constitucion():
    fuente = (RAIZ / "src/iusgraph/fuentes_externas.py").read_text(encoding="utf-8")
    patron = re.search(r'bruto = re\.sub\(r"(\(\?m\)[^"]*Nota Aclaratoria[^"]*)"', fuente)[1]
    t = "Los límites son los establecidos.\n\nNota Aclaratoria\n\nInciso corregido según Aclaración publicada en la Gaceta No. 125\n\nForman parte de Colombia las islas."
    assert re.sub(r"\n{2,}", "\n\n", re.sub(patron, "", t)) == "Los límites son los establecidos.\n\nForman parte de Colombia las islas."


def test_anio_de_la_norma_que_introduce_la_version():
    from iusgraph.validator import anio_de_norma

    assert anio_de_norma("Decreto 1421 de 2019") == 2019
    assert anio_de_norma("Resolución SBS N° 00272-2026-SUNARP/SN") == 2026
    assert anio_de_norma("Ley N° 31112") is None
    assert anio_de_norma("Decreto Legislativo N° 1061") is None
    assert anio_de_norma("Decreto 2076 de 2017") == 2017
    assert anio_de_norma(None) is None
    assert anio_de_norma("Directiva (UE) 2019/2034 del Parlamento Europeo y del Consejo") == 2019


def test_articulo_que_solo_dice_derogado():
    from iusgraph.validator import dice_derogado

    dice = lambda t: dice_derogado({"estado": "VIGENTE", "contenido_md": t})
    assert dice("Artículo 5 (Derogado)")
    assert dice("(Derogado según el numeral 2 de la única disposición complementaria derogatoria del Decreto Legislativo Nº 1272)")
    assert dice("Segunda Disposición Final\n\nDerogada por la Tercera Disposición Complementaria y Final de la Ley Nº 27153, publicada el 9 de julio de 1999.")
    assert dice("Derogada por la Tercera Disposición Complementaria y Final de la Ley Nº 27153, publicada el 9 de julio de 1999.")
    assert not dice("Primera Disposición Derogatoria\n\nDerogadas las normas que se opongan a esta ley.")
    assert not dice("Artículo 5\n\nQueda derogado el artículo 3 de la Ley 100.")


def test_la_tabla_colombiana_no_tiene_fechas_anteriores_a_la_norma():
    from iusgraph.fuentes_externas import tabla_vigencias

    for (tipo, numero, anio), regla in tabla_vigencias("co").items():
        for campo in ("publicada", "rige"):
            if regla.get(campo):
                assert regla[campo].year >= int(anio), (tipo, numero, anio, campo)


def test_fecha_de_publicacion_imposible_en_la_nota():
    from iusgraph.fuentes_externas import _rige_co

    r = _rige_co("Artículo modificado por el artículo 1 del Decreto 1421 de 2019, publicado en el Diario Oficial No. 48.531 de 23 de agosto de 2012", {})
    assert r["fecha"] is None and not r["confirmada"]


def test_articulo_reubicado_en_su_lugar_nuevo_sigue_vigente():
    from iusgraph.fuentes_externas import _NOTA_ART_FUERA_CO

    assert _NOTA_ART_FUERA_CO.match("Artículo reubicado como artículo 2.28.2.1.1 por el artículo 62 del Decreto 1745 de 2020")
    assert not _NOTA_ART_FUERA_CO.match("Artículo reubicado por el artículo 62 del Decreto 1745 de 2020. El nuevo texto es el siguiente:")


def test_articulo_de_otra_ley_copiado_sin_comillas():
    from datetime import date

    from iusgraph.consolidacion import consolidar

    t = "\n\n".join(["Artículo 1.- Objeto. Una regla.", "Artículo 2.- Modificaciones. Otra regla.", "Incorpórase al Código Penal el siguiente capítulo:", "“Capítulo V", "Artículo 243-B.- El que por cuenta propia realiza actividades sin autorización será reprimido."])
    assert [a.slug for a in consolidar(t, date(2002, 3, 24))] == ["1", "2"]


def test_norma_temporal_devuelve_el_texto_anterior():
    from datetime import date

    from iusgraph.consolidacion import ArticuloConsolidado, Version, _cerrar_version_temporal

    a = ArticuloConsolidado("18", "18", "")
    a.versiones = [Version("Antes.", date(2020, 1, 24), date(2020, 5, 15), "SUSTITUIDO"), Version("Durante.", date(2020, 5, 16), origen="Decreto de Urgencia N° 056-2020")]
    a.notas = ["Párrafo modificado por el Decreto de Urgencia N° 056-2020, publicado el 15 mayo 2020, el citado Decreto de Urgencia tiene vigencia hasta el 31 de diciembre de 2020"]
    _cerrar_version_temporal(a)
    assert [(v.texto, str(v.desde), v.estado) for v in a.versiones][1:] == [("Durante.", "2020-05-16", "SUSTITUIDO"), ("Antes.", "2021-01-01", "VIGENTE")]


def test_una_reforma_que_espera_su_decreto_no_se_muestra_como_vigente():
    """DL 1350: el DL 1687 dejó cinco artículos para cuando salga un decreto que no consta publicado."""
    from datetime import date

    from iusgraph.consolidacion import consolidar

    nota = "publicado el 02 octubre 2024. La referida afectación entra en vigencia al día siguiente de publicado el Decreto Supremo a que se refiere la Segunda Disposición Complementaria Final"
    texto = f"""Artículo 1.- Objeto

La presente norma regula el ingreso y la salida del territorio.

Artículo 36.- Regularización

El extranjero regulariza su situación ante la autoridad. (*)

(*) Artículo modificado por el Artículo 2 del Decreto Legislativo Nº 1687, {nota}, cuyo texto es el siguiente:

"Artículo 36.- Regularización

El extranjero regulariza su situación ante cualquiera de las dos autoridades."

Artículo 53-A.- Potestad sancionadora (*)

El Ministerio sanciona las infracciones de su competencia.

(*) Artículo incorporado por el Artículo 3 del Decreto Legislativo Nº 1687, {nota}.
"""
    arts = {a.slug: a for a in consolidar(texto, date(2017, 3, 1), norma="pe/dl/1350")}
    assert "53-a" not in arts
    (v,) = arts["36"].versiones
    assert "ante la autoridad" in v.texto and v.hasta is None and "no consta" in v.nota_vigencia


def test_fechas_de_las_leyes_electorales():
    from datetime import date

    from iusgraph.consolidacion import _DONDE, _vigencia_declarada

    def rige(ley, norma, articulo):
        _DONDE.update(norma=norma, articulo=articulo)
        try:
            fecha, sustento = _vigencia_declarada(f"Artículo modificado por el Artículo 1 de la Ley Nº {ley}, publicada el 01 enero 2018") or (None, "")
            return fecha, sustento.startswith("?")
        finally:
            _DONDE.update(norma="", articulo="")

    assert rige("30682", "pe/ley/26859", "4") == (date(2018, 12, 29), False)
    assert rige("30689", "pe/ley/28094", "42") == (date(2017, 12, 1), False)
    assert rige("30998", "pe/ley/28094", "24") == (date(2020, 3, 11), False)
    assert rige("31032", "pe/ley/26859", "21") == (date(2020, 7, 24), False)
    assert rige("31046", "pe/ley/28094", "36-b") == (date(2020, 9, 27), False)
    assert rige("31437", "pe/ley/28094", "24") == (date(2022, 4, 6), False)
    assert rige("31155", "pe/ley/26859", "2")[1]  # por comprobar
