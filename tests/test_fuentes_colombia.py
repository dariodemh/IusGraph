"""Regresiones del lector de normas colombianas (una por cada clase de error corregida)."""

from __future__ import annotations

from datetime import date

from iusgraph.fuentes_externas import segmentar_html_compilacion_co, segmentar_senado_co


def _senado(cuerpo: str) -> dict[str, dict]:
    html = f"<html><body><p>Artículo 1 2 3</p><!--Inicio documento-->{cuerpo}<!--Fin documento--><p>pie</p></body></html>"
    return {a["slug"]: a for a in segmentar_senado_co(html)}


def _art(num: str, resto: str) -> str:
    return f'<p><a class="bookmarkaj" name="{num}">ARTICULO {num}.</a> {resto}</p>'


def test_suprimidos_e_inexequibles_salen_con_su_estado() -> None:
    arts = _senado(
        _art("143", "CAPITAL MINIMO. &lt;Artículo Suprimido por disposición del artículo 57 de la Ley 454 de 1998&gt;.")
        + _art("144", "OTRO. &lt;Artículo INEXEQUIBLE&gt;")
        + _art("145", "CESANTIA. &lt;Artículo derogado el a partir del 25 de mayo de 2021 por el artículo 336 de la Ley 1955 de 2019&gt;")
        + _art("146", "SIGUE. Texto en vigor.")
    )
    assert [(arts[n]["estado"], arts[n]["texto"]) for n in ("143", "144", "145")] == [
        ("DEROGADO", ""), ("INCONSTITUCIONAL", ""), ("DEROGADO", "")]
    assert arts["145"]["vigente_hasta"] == date(2021, 5, 24)
    assert arts["146"]["estado"] == "VIGENTE"


def test_inexequible_salvo_una_parte_sigue_vigente() -> None:
    arts = _senado(_art("44", "REGLAMENTOS. &lt;Artículo INEXEQUIBLE, salvo los apartes no tachados&gt; Corresponde al Gobierno."))
    assert arts["44"]["estado"] == "VIGENTE"


def test_sin_navegacion_pestanas_ni_notas_largas() -> None:
    larga = "Artículo modificado por el artículo 2 de la Ley 1121 de 2006. " + "Comentario del editor. " * 40
    arts = _senado(
        _art("104", f"RESERVA. &lt;{larga}&gt;. El texto en vigor.")
        + '<div><a class="caja_vja_encabezado" href="#">Jurisprudencia Unificación</a></div><table class="caja_vja_v"></table>'
        + '<p style="text-align:center;"><a class=antsig href="x">Anterior</a> | <a class=antsig href="y">Siguiente</a></p>'
    )
    assert arts["104"]["texto"] == "El texto en vigor."
    assert arts["104"]["modificado"] is True


def test_encabezado_partido_con_punto_inicial_o_transitorio() -> None:
    arts = _senado(
        _art("104", "UNO. Texto uno.")
        + '<p><a class="bookmarkaj" name="105">A</a>RTICULO 105. RESERVA. Texto cinco.</p>'
        + '<p>. <a class="bookmarkaj" name="110">ARTICULO 110.</a> INVERSIONES.</p><p>1. Autorización legal.</p>'
        + "<p>ARTÍCULO TRANSITORIO 1o. Hasta tanto se expida la reglamentación.</p>"
    )
    assert [a["texto"] for a in arts.values()] == [
        "Texto uno.", "Texto cinco.", "1. Autorización legal.", "Hasta tanto se expida la reglamentación."]
    assert arts["transitorio-1"]["numero"] == "TRANSITORIO 1"
    assert arts["110"]["titulo"] == "Inversiones"


def test_rotulos_y_firmas_no_son_texto() -> None:
    arts = _senado(
        _art("670", "CONTENIDO. El Presidente del consejo firmará.")
        + '<p class="centrado">CREACIÓN Y FORMA DE LA LETRA DE CAMBIO</p>'
        + _art("671", "OTRO. Texto.")
        + '<p class="centrado">El Presidente del honorable Senado de la República,</p><p>FULANO</p>'
    )
    assert arts["670"]["texto"] == "El Presidente del consejo firmará."
    assert arts["671"]["texto"] == "Texto."


def test_una_formula_centrada_es_texto() -> None:
    """Regresión Decreto 2555 art. 2.1.1.3.4: se perdía la fórmula del valor de exposición."""
    arts = _senado(_art("670", "VALOR. Se usa la siguiente fórmula:") + '<p class="centrado">E = (A * (1 + Fa)) &#8211; G </p><p>Donde:</p>')
    assert arts["670"]["texto"] == "Se usa la siguiente fórmula:\n\nE = (A * (1 + Fa)) – G\n\nDonde:"


def test_titulo_entre_angulos_o_en_mayusculas() -> None:
    arts = _senado(
        _art("619", "&lt;DEFINICIÓN DE TÍTULOS VALORES&gt;. Los títulos-valores son documentos.")
        + _art("620", "PRINCIPIOS GENERALES.") + "<p>1. Medidas.</p>"
        + _art("621", "CON DESTINO A LA ENTIDAD, SE ESTABLECERÁN FUENTES. El Gobierno reglamentará.")
    )
    assert (arts["619"]["titulo"], arts["619"]["texto"]) == ("Definición de títulos valores", "Los títulos-valores son documentos.")
    assert (arts["620"]["titulo"], arts["620"]["texto"]) == ("Principios generales", "1. Medidas.")
    assert arts["621"]["titulo"] == ""
    assert arts["621"]["texto"].startswith("CON DESTINO")


TABLA = {
    ("ley", 1676, 2013): {"publicada": date(2013, 8, 20), "rige": date(2014, 2, 20), "diario": "48.888"},
    ("ley", 1753, 2015): {"publicada": date(2015, 6, 9)},
    ("ley", 795, 2003): {"publicada": date(2003, 1, 15), "rige": date(2003, 1, 15), "diario": "45.064"},
}


def test_la_fecha_es_la_de_vigencia_de_la_ultima_norma_que_modifico_el_articulo() -> None:
    nota = "&lt;Artículo modificado por el artículo {} de la Ley {}. El nuevo texto es el siguiente:&gt; Texto."
    html = _pagina(
        _art("8", "A. " + nota.format(88, "1676 de 2013"))
        + _art("9", "B. " + nota.format(2, "9999 de 2006"))
        + _art("10", "C. " + nota.format(1, "1676 de 2013") + " &lt;Inciso modificado por el artículo 3 de la Ley 1753 de 2015&gt;")
    )
    arts = {a["slug"]: a for a in segmentar_senado_co(html, tabla=TABLA)}
    assert (arts["8"]["vigente_desde"], arts["8"]["introducida_por"], arts["8"]["fecha_confirmada"]) == (date(2014, 2, 20), "Ley 1676 de 2013", True)
    assert arts["9"]["modificado"] and not arts["9"]["fecha_confirmada"]  # norma que no está en la tabla
    assert not arts["10"]["fecha_confirmada"]  # de la última modificación solo se sabe cuándo se publicó


def test_numero_repetido_sin_ancla_no_desplaza_al_articulo_de_la_norma() -> None:
    arts = _senado(
        _art("28", "INVERSIONES. Texto.") + "<p>ARTICULO 51. FONDO. Artículo de otra ley reproducido.</p>"
        + _art("51", "LIMITES. El de la norma.")
    )
    assert arts["51"]["texto"] == "El de la norma."


def test_compilacion_epigrafe_con_del_y_encabezado_sin_texto() -> None:
    arts = segmentar_html_compilacion_co(
        "<p>ARTÍCULO 2.17.1.1.3. Definiciones. Texto.</p>"
        "<p>ARTÍCULO 2.17.1.1.4. Del libre acceso. Los sistemas deberán ofrecer acceso.</p>"
        "<p>(Parágrafo adicionado por el Art, 6 del Decreto 053 de 2022).</p>"
        "<p>ARTÍCULO 2.41.2.1.1</p><p>Funciones de las <b>entidades</b>.</p>"
    )
    assert [a["numero"] for a in arts] == ["2.17.1.1.3", "2.17.1.1.4", "2.41.2.1.1"]
    assert arts[0]["texto"] == "Texto."
    assert "Decreto 053" not in arts[1]["texto"] and arts[1]["modificado"]
    assert arts[2]["texto"] == "Funciones de las entidades."


def _pagina(cuerpo: str) -> str:
    return f"<!--Inicio documento-->{cuerpo}<!--Fin documento-->"


def _articulo(num: str, resto: str) -> str:
    return f'<p><a class="bookmarkaj" name="{num}">ARTICULO {num}.</a> {resto}</p>'


def test_lo_tachado_sale_del_texto_y_se_dice_en_las_notas():
    a = segmentar_senado_co(_pagina(_articulo("1", "OBJETO. Las entidades, <S>salvo los intermediarios</S>, podrán dividirse.")))[0]
    assert "intermediarios" not in a["texto"] and "podrán dividirse" in a["texto"]
    assert "salvo los intermediarios" in a["notas"][0]


def test_fecha_de_publicacion_de_la_modificacion_y_derogacion_en_la_pestana():
    html = _pagina(
        _articulo("1", "OBJETO. &lt;Artículo modificado por el artículo 2 de la Ley 795 de 2003&gt; Texto nuevo.")
        + '<div><a class="caja_vja_encabezado" href="javascript:insRow1()">Notas de Vigencia</a></div>'
        + _articulo("2", "PLAZO. Texto viejo.")
        + '<div><a class="caja_vja_encabezado" href="javascript:insRow2()">Notas de Vigencia</a></div>'
    )
    publicada = "publicada en el Diario Oficial No. 45.064 de 15 de enero de 2003."
    pestanas = [{
        1: [f"Artículo modificado por el artículo 2 de la Ley 795 de 2003, {publicada}"],
        2: ["Artículo derogado por el artículo 32 de la Ley 1150 de 2007. Empieza a regir seis (6) meses después."],
    }]
    uno, dos = segmentar_senado_co(html, pestanas=pestanas, tabla={})
    assert str(uno["vigente_desde"]) == "2003-01-15" and not uno["fecha_confirmada"]
    assert segmentar_senado_co(html, pestanas=pestanas, tabla=TABLA)[0]["fecha_confirmada"]
    assert dos["estado"] == "DEROGADO"


def test_el_articulo_citado_queda_dentro_del_que_lo_modifica():
    html = _pagina(
        _articulo("1", "AMBITO. El artículo 100 del Código de Comercio quedará así:")
        + "<p>ARTICULO 100. Se tendrán como comerciales las sociedades.</p>"
        + _articulo("2", "OTRO. Texto.")
    )
    arts = segmentar_senado_co(html)
    assert [a["slug"] for a in arts] == ["1", "2"] and "como comerciales" in arts[0]["texto"]


def test_cada_documento_dice_que_nivel_contiene_a_cual():
    codigo = _pagina(
        "<p>TÍTULO PRELIMINAR</p>" + _articulo("1", "UNO. Texto.")
        + "<p>LIBRO PRIMERO</p><p>TÍTULO I</p><p>DEL MANDATO</p><p>CAPÍTULO IV</p><p>COMISIÓN</p><p>SECCIÓN I</p><p>GENERALIDADES</p>"
        + _articulo("2", "DOS. Texto.") + "<p>PARTE SEGUNDA</p><p>DE LA AERONÁUTICA</p>" + _articulo("3", "TRES. Texto.")
    )
    assert [[x["nivel"] for x in a["ruta_estructural"]] for a in segmentar_senado_co(codigo)] == [
        ["titulo"], ["libro", "titulo", "capitulo", "seccion"], ["libro", "parte"]]
    unico = _pagina("<p>PARTE 2</p><p>ENTIDADES</p><p>LIBRO 1</p><p>BANCOS</p>" + _articulo("2.1.1.1.1", "UNO. Texto."))
    assert [x["nivel"] for x in segmentar_senado_co(unico)[0]["ruta_estructural"]] == ["parte", "libro"]


def test_articulos_numerados_con_puntos_sin_punto_final():
    html = _pagina('<p><a class="bookmarkaj" name="5.2.4.1.1">ARTÍCULO 5.2.4.1.1</a> OBLIGACIONES. Texto uno.</p>'
                   '<p><a class="bookmarkaj" name="5.2.4.1.2">5.2.4.1.2</a> INFORMACIÓN PERIÓDICA. Texto dos.</p>')
    assert [(a["numero"], a["texto"]) for a in segmentar_senado_co(html)] == [("5.2.4.1.1", "Texto uno."), ("5.2.4.1.2", "Texto dos.")]
