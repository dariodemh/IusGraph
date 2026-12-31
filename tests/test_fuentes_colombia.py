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


def _anclado(ancla: str, encabezado: str, resto: str) -> str:
    return f'<p><a class="bookmarkaj" name="{ancla}">{encabezado}</a> {resto}</p>'


def test_el_ancla_completa_el_numero_que_el_encabezado_no_trae() -> None:
    """Regresión Código Sustantivo del Trabajo y Código Penal: artículos que no se leían."""
    arts = _senado(
        _anclado("437", "ARTICULO.", "DIRECTIVAS. Texto uno.")
        + _anclado("438", "ARTICULOS 438.", "Texto dos.")
        + _anclado("296-3", "ARTICULO 296-3", "TARIFA. Texto tres.")
        + _anclado("185-A", "ARTICULO &lt;185-A&gt;.", "Texto cuatro.")
    )
    assert [a["numero"] for a in arts.values()] == ["437", "438", "296-3", "185-A"]


def test_lo_que_reemplaza_a_lo_tachado_es_texto_de_la_ley() -> None:
    """Regresión Código Sustantivo del Trabajo y Ley 100: se perdían palabras entre ángulos."""
    arts = _senado(
        _art("1", "DEBER. Los &lt;empleadores&gt; <s>amos</s> responden.")
        + _art("2", "BIENES. De carácter <s>real</s> &lt;patrimonial&gt; siempre.")
    )
    assert arts["1"]["texto"] == "Los empleadores responden."
    assert arts["2"]["texto"] == "De carácter patrimonial siempre."


def test_nota_que_perdio_el_angulo_de_apertura_no_queda_en_el_texto() -> None:
    """Regresión Código de Procedimiento Penal, arts. 535 y siguientes."""
    arts = _senado(
        _art("535", "Art&iacute;culo adicionado por el art&iacute;culo 1 de la Ley 1826 de 2017. "
             "El nuevo texto es el siguiente:&gt; El procedimiento abreviado se rige por este libro.")
    )
    assert arts["535"]["texto"] == "El procedimiento abreviado se rige por este libro."


def test_articulo_sin_texto_no_queda_como_vigente() -> None:
    arts = _senado(
        _art("10", "&lt;Artículo subrogado por el artículo 3 del Decreto 2351 de 1965&gt;")
        + _art("11", "&lt;Ley 50 de 1990 declarada INEXEQUIBLE&gt;")
        + _art("12", "&lt;Derogado por el artículo 9 de la Ley 75 de 1968&gt;")
        + _art("13", "Sigue en vigor.")
    )
    assert [arts[n]["estado"] for n in ("10", "11", "12", "13")] == [
        "SUSTITUIDO", "INCONSTITUCIONAL", "DEROGADO", "VIGENTE"]


def test_numeros_con_ene_no_chocan_con_los_de_ene_llana() -> None:
    arts = _senado(_art("38-N", "Texto uno.") + _art("38-Ñ", "Texto dos."))
    assert [(a["numero"], a["texto"]) for a in arts.values()] == [("38-N", "Texto uno."), ("38-Ñ", "Texto dos.")]
    assert len(arts) == 2


def test_numero_del_editor_entre_angulos_no_es_texto() -> None:
    arts = _senado(_art("20", "REMISION. Se aplica el artículo 20 &lt;161&gt; de este código."))
    assert arts["20"]["texto"] == "Se aplica el artículo 20 de este código."


def test_codigo_derogado_entero_alcanza_al_articulo_con_subepigrafe() -> None:
    """Regresión Código Procesal del Trabajo, art. 104: el «REMATE.» previo dejaba el artículo como vigente."""
    arts = _senado(
        _art("104", "DESEMBARGO. REMATE. &lt;Código derogado a partir del 2 de abril de 2026 por el artículo 331 de la Ley 2452 de 2025&gt; Si el deudor pagare.")
    )
    assert arts["104"]["estado"] == "DEROGADO"
    assert arts["104"]["vigente_hasta"] == date(2026, 4, 1)


def test_aviso_de_codigo_derogado_entero_vale_para_los_que_no_lo_repiten() -> None:
    """Regresión Código Procesal del Trabajo, art. 129: sin nota propia seguía como vigente."""
    arts = _senado(
        "<p>&lt;NOTA DE VIGENCIA: Código derogado a partir del 2 de abril de 2026 por el artículo 331 de la Ley 2452 de 2025&gt;</p>"
        + _art("129", "CALIFICACION. Texto.")
    )
    assert (arts["129"]["estado"], arts["129"]["vigente_hasta"]) == ("DEROGADO", date(2026, 4, 1))


def test_un_cambio_antiguo_sin_dia_no_quita_la_fecha_de_una_sustitucion_posterior():
    # Código Sustantivo del Trabajo, artículo 161: la nota de 1981 no dice qué día rigió y la de 2025 sí
    from datetime import date

    from iusgraph.fuentes_externas import _fechar_co

    tabla = {("ley", 2466, 2025): {"publicada": date(2025, 6, 25), "rige": date(2025, 6, 25), "cita": "La presente ley rige a partir de su promulgación"}}
    nueva = "Artículo modificado por el artículo 11 de la Ley 2466 de 2025. El nuevo texto es el siguiente:"
    vieja = "Artículo modificado por el artículo 1o. de la Ley 6a. del 13 de enero de 1981, publicada en el Diario Oficial No 35.687 de 1981."
    assert _fechar_co([nueva, vieja], tabla)["fecha"] == date(2025, 6, 25)
    # si la nota sin día puede ser posterior o no trae año, la fecha sigue sin comprobarse
    assert _fechar_co([nueva, "Artículo modificado por el artículo 1o. de la Ley 9a. de 2026."], tabla) == {}
    assert _fechar_co([nueva, "Inciso modificado por la ley del presupuesto."], tabla) == {}


def test_reemplazo_largo_de_lo_tachado_con_llamada_de_asterisco() -> None:
    """Regresión Estatuto Tributario, arts. 437-2 y 574: la frase nueva se perdía y quedaba un «*» suelto."""
    arts = _senado(
        _art("437-2", "AGENTES. Las personas del <S>r&eacute;gimen com&uacute;n</S>* &lt;r&eacute;gimen de responsabilidad del Impuesto sobre las Ventas (IVA)&gt;, que contraten.")
        + _art("44", "RECURSOS. La distribuci&oacute;n de &lt;estos&gt;* a los departamentos se hace por ley.")
        + _art("45", "CAUSALES. Son causales: <S>la primera</S> &lt;Numeral INEXEQUIBLE&gt; la segunda.")
    )
    assert arts["437-2"]["texto"] == "Las personas del régimen de responsabilidad del Impuesto sobre las Ventas (IVA), que contraten."
    assert arts["44"]["texto"] == "La distribución de estos a los departamentos se hace por ley."
    assert "INEXEQUIBLE" not in arts["45"]["texto"]


def test_a_partir_del_anio_gravable_rige_desde_el_1_de_enero() -> None:
    """Regresión Estatuto Tributario, arts. 212 (derogación) y 387-1 (cifras en UVT)."""
    arts = _senado(
        _art("212", "RENTA. &lt;Artículo derogado a partir del año gravable 2007, por el artículo 13 de la Ley 1004 de 2005&gt;")
        + _art("387-1", "BASE. &lt;Ajuste de salarios mínimos en términos de UVT por el artículo 51 de la Ley 1111 de 2006 (A partir del año gravable 2007). "
               "Artículo modificado por el artículo 84 de la Ley 788 de 2002. El nuevo texto es el siguiente:&gt; Los pagos no exceden de 310 UVT.")
    )
    assert arts["212"]["vigente_hasta"] == date(2006, 12, 31)
    assert (arts["387-1"]["vigente_desde"], arts["387-1"]["introducida_por"]) == (date(2007, 1, 1), "Ley 1111 de 2006")
    assert arts["387-1"]["texto"] == "Los pagos no exceden de 310 UVT."


def test_seguro_colectivo_derogado_por_regulacion_integral_no_figura_en_vigor() -> None:
    """Regresión Código Sustantivo del Trabajo, arts. 290 a 305: la Corte no dijo desde qué día."""
    arts = _senado(_art("290", "NOMINA. &lt;Seguro colectivo derogado como consecuencia de la regulación integral de la seguridad social efectuada por la Ley 100 de 1993. C-823-06&gt; Se toma el promedio."))
    assert (arts["290"]["estado"], arts["290"]["vigente_hasta"]) == ("DEROGADO", None)


def test_ley_con_ordinal_y_norma_que_solo_declaro_la_emergencia() -> None:
    from iusgraph.fuentes_externas import _hecho_co, _rige_co

    assert _rige_co("Artículo modificado por el artículo 21 de la Ley 1a. de 1976", {})["origen"] == "Ley 1 de 1976"
    emergencia = "Parágrafo adicionado, mientras dure el Estado de Emergencia Social y Económica decretado por el Decreto Legislativo 150 de 2026, por el artículo 15 del Decreto 212 de 2026. El nuevo texto es el siguiente:"
    assert _rige_co(emergencia, {})["origen"] == "Decreto 212 de 2026"
    assert _hecho_co(emergencia).endswith("Decreto 212 de 2026")


def test_derogado_en_el_codigo_viejo_y_creado_otra_vez_sigue_vigente() -> None:
    """Regresión Código Civil, art. 200, y Código Sustantivo del Trabajo, art. 230."""
    from iusgraph.fuentes_externas import _procesar_articulo_co

    vuelto = "Artículo modificado por el artículo 21 de la Ley 1a. de 1976"
    assert _procesar_articulo_co("Cualquiera podrá demandar.", [], [vuelto, "Artículo derogado por el artículo 698 del C.P.C."], {})["estado"] == "VIGENTE"
    assert _procesar_articulo_co("Todo empleador.", [], [vuelto, "Artículo derogado por el artículo 4 de la Ley 3o. de 1969"], {})["estado"] == "VIGENTE"


def test_coma_tras_lo_tachado_y_asterisco_de_una_formula() -> None:
    """Regresión Código Procesal del Trabajo, art. 13, y Estatuto Tributario, art. 240 (tasa de tributación depurada)."""
    arts = _senado(
        _art("13", "CUANTIA. Conocer&aacute;n los <S>Jueces del Trabajo</S>, &lt;Jueces Laborales del Circuito&gt; salvo disposici&oacute;n en contrario.")
        + _art("240", "TARIFA. VAA = (DE+ RE+ INCRNGO) * TRPJ + DT - 3%RLO")
        + _art("499", "REGIMEN. Al r&eacute;gimen simplificado ** pertenecen los comerciantes.")
    )
    assert arts["13"]["texto"] == "Conocerán los Jueces Laborales del Circuito, salvo disposición en contrario."
    assert "INCRNGO) * TRPJ" in arts["240"]["texto"]
    assert arts["499"]["texto"] == "Al régimen simplificado pertenecen los comerciantes."


def test_numero_repetido_y_articulo_nuevo_sin_numero_propio() -> None:
    """Ley 270 de 1996: se perdía el 209-BIS, y del 192 quedaba el inexequible y no el que rige."""
    arts = _senado(
        '<p><a class="bookmarkaj" name="192">ART&Iacute;CULO 192.</a> ART&Iacute;CULO INEXEQUIBLE.</p>'
        '<p><a class="bookmarkaj" name="192-SIC">ART&Iacute;CULO 192.</a> &lt;SIC&gt; El Fondo para la Modernización será administrado por el Consejo.</p>'
        '<p><a class="bookmarkaj" name="209-BIS">ART&Iacute;CULO NUEVO &lt;209-BIS&gt;. APLICACI&Oacute;N GRADUAL.</a> Los planes se harán en forma gradual.</p>'
    )
    assert arts["192"]["texto"].startswith("El Fondo") and not arts["192"]["titulo"]
    assert arts["209-bis"]["texto"] == "Los planes se harán en forma gradual."


def test_tachado_de_toda_la_norma_y_ultimo_dia_por_sentencia(tmp_path) -> None:
    """Ley 361 de 1997 (C-458-15) y Ley 1801 de 2016, art. 47 (inexequible con efectos aplazados)."""
    from iusgraph.regenerar import leer

    cuerpo = (_art("1", "OBJETO. Las personas <S>con limitaci&oacute;n</S> &lt;en situaci&oacute;n de discapacidad&gt; tienen derechos.") + _art("2", "ALCANCE. Rige en todo el país.")
              + _art("3", "REUNIONES. &lt;Artículo INEXEQUIBLE. Efectos diferidos hasta antes del 20 de junio de 2019&gt; Toda reunión se avisa.")
              + _art("4", "VIGENCIA. La presente ley rige a partir de su promulgación. Sentencia C-458-15 de 22 de julio de 2015."))
    (tmp_path / "ley_0001_1997.html").write_text(f"<html><body><!--Inicio documento-->{cuerpo}<!--Fin documento--></body></html>", encoding="cp1252")
    cfg = {"paginas": "ley_0001_1997", "rige": date(1997, 2, 11), "cita": "La presente ley rige a partir de su promulgación",
           "tachado": {"rige": date(2015, 7, 23), "cita": "Sentencia C-458-15 de 22 de julio de 2015", "nota": "C-458-15."},
           "por_numero": {"3": {"hasta": date(2019, 6, 19), "cita": "hasta antes del 20 de junio de 2019"}}}
    arts = {a["numero"]: a for a in leer(cfg, tmp_path)}
    assert (arts["1"]["desde"], arts["1"]["nota_vigencia"], arts["1"]["requiere_cotejo"]) == (date(2015, 7, 23), "C-458-15.", False)
    assert "en situación de discapacidad" in arts["1"]["texto"] and arts["2"]["desde"] == date(1997, 2, 11)
    assert (arts["3"]["vigente_hasta"], arts["3"]["requiere_cotejo"]) == (date(2019, 6, 19), False)
