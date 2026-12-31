"""Casos del lector de la Secretaría del Senado, con trozos pequeños tomados de las páginas."""

from __future__ import annotations

from iusgraph.fuentes_externas import segmentar_senado_co


def _senado(cuerpo: str) -> dict:
    html = f"<html><body><p>Artículo 1 2 3</p><!--Inicio documento-->{cuerpo}<!--Fin documento--><p>pie</p></body></html>"
    return {a["slug"]: a for a in segmentar_senado_co(html)}


def _art(num: str, resto: str, antes: str = "", rotulo: str | None = None) -> str:
    return f'<p>{antes}<a class="bookmarkaj" name="{num}">{rotulo or f"ARTICULO {num}."}</a> {resto}</p>'


def test_signo_o_cifra_suelta_delante_del_encabezado():
    arts = _senado(_art("51", "Uno.") + _art("52", "Dos.", antes="+") + _art("53", "Tres.") + _art("54", "Cuatro.", antes="5"))
    assert [arts[n]["texto"] for n in ("51", "52", "53", "54")] == ["Uno.", "Dos.", "Tres.", "Cuatro."]


def test_encabezado_con_ancla_y_sin_punto():
    arts = _senado(_art("257", "Uno.") + _art("258", "Las tarifas.", rotulo="ARTÍCULO 258 SISTEMA Y MÉTODO."))
    assert arts["257"]["texto"] == "Uno."
    assert "Las tarifas." in str(arts["258"])


def test_llave_interna_recuadro_y_resaltado_del_compilador():
    arts = _senado(
        _art("1", "Texto del artículo.")
        + '<p><span class="i_aj">L0491_99</span></p>'
        + '<p class="borde_especial">- El sistema UPAC fue declarado INEXEQUIBLE.</p>'
        + '<p class="fondo_gris">Directiva PROCURADURÍA 18 de 2021</p>'
        + '<p class="borde_especial">PARÁGRAFO. Sigue vigente.</p>'
    )
    assert arts["1"]["texto"] == "Texto del artículo.\n\nPARÁGRAFO. Sigue vigente."


def test_llave_interna_suelta_como_parrafo():
    arts = _senado(_art("72", "Proceso de selección objetiva.") + "<p>l0222_95+36</p>" + _art("73", "Vigencia."))
    assert arts["72"]["texto"] == "Proceso de selección objetiva."


def test_marcas_del_compilador():
    arts = _senado(
        _art("1", "Los artículos 365 a 370 &lt;366, 367, 368, 369&gt; de la Constitución.")
        + _art("2", "Las cooperativas &lt;11A&gt; vigiladas &lt;*Texto corregido en los términos de la Sentencia C-458-15&gt; siguen.")
        + _art("3", "Para la <S>población minusválida</S> &lt;*en situación de discapacidad&gt;.")
        + _art("4", "Las entidades &lt;sic, serán vigiladas.")
        + _art("5", "Una tasa &lt; 5% y el carácter real* de la acción.")
        + _art("6", "&lt;*Ver Notas de Vigencia, en relación con los textos subrayados&gt; Esta ley se aplica a todos.")
    )
    assert arts["1"]["texto"] == "Los artículos 365 a 370 de la Constitución."
    assert arts["2"]["texto"] == "Las cooperativas vigiladas siguen."
    assert arts["3"]["texto"] == "Para la en situación de discapacidad."
    assert arts["4"]["texto"] == "Las entidades serán vigiladas."
    assert arts["5"]["texto"] == "Una tasa < 5% y el carácter real de la acción."
    assert arts["6"]["texto"] == "Esta ley se aplica a todos."


def test_asterisco_propio_de_la_norma_se_queda():
    arts = _senado(_art("1", "Se paga en SMDLV/h* por año.") + _art("2", "Valor: 10*.") + "<p>* Salario mínimo diario.</p>")
    assert arts["1"]["texto"] == "Se paga en SMDLV/h* por año."
    assert arts["2"]["texto"] == "Valor: 10*.\n\n* Salario mínimo diario."


def test_resto_de_nota_y_corchete_de_lo_tachado():
    arts = _senado(
        _art("1", "Primero.")
        + "<p>&lt;Inciso adicionado por la Ley 1&gt; El nuevo texto es el siguiente:&gt; Segundo.</p>"
        + _art("2", 'Abrirán licitaciones o <S><span>[concursos</span></S><span>]</span> e iniciarán.')
    )
    assert arts["1"]["texto"] == "Primero.\n\nSegundo."
    assert arts["2"]["texto"] == "Abrirán licitaciones o e iniciarán."


def test_lista_de_conceptos_al_final():
    arts = _senado(
        _art("1", "Las empresas se sujetan a la ley.")
        + "<p>Resolución 107 de 2020, por medio de la cual se delegan unas responsabilidades</p>"
        + "<p>2019:</p><p>Concepto SENA 8026 de 2020</p>"
        + "<p>- Consejo de Estado Sala de Consulta y Servicio Civil, Concepto No. 1710 de 2006</p>"
    )
    assert arts["1"]["texto"] == "Las empresas se sujetan a la ley."


def test_lista_de_resoluciones_y_doctrina_al_final():
    """Ley 1753 de 2015, art. 59."""
    lista = "".join(f"<p>{x}</p>" for x in (
        "Resolución MINEDUCACIÓN 10281 de 2016", "Secretaría Distrital de Hacienda", "2024:",
        "Concepto SDHBOG 2024EE181138 de 2024 - Propiedades, planta y equipo - Otros activos. Reconocimiento con el FFIE"))
    arts = _senado(_art("1", "El Ministerio establecerá los mecanismos.") + lista + _art("2", "Recauda:") + "<p>Secretaría Distrital de Hacienda</p>")
    assert arts["1"]["texto"] == "El Ministerio establecerá los mecanismos."
    assert arts["2"]["texto"].endswith("Secretaría Distrital de Hacienda")


def test_redaccion_anterior_a_la_vista():
    pestana = '<div><a href="javascript:insRow3()">Legislación Anterior</a></div><table id="Table3"></table>'
    anterior = '<p><span class="b_aj">Texto original de la Ley 1708 de 2014:</span></p><p>Los bienes viejos.</p>'
    arts = _senado(
        _art("91", "Administración.") + "<p>Los bienes se destinan.</p>" + pestana
        + "<p>Los bienes se destinan.</p><p>Frase vieja.</p>" + anterior + _art("92", "Mecanismos.")
    )
    assert arts["91"]["texto"] == "Administración.\n\nLos bienes se destinan."
    assert arts["92"]["texto"] == "Mecanismos."


def test_texto_vigente_despues_de_la_pestana_se_queda():
    pestana = '<div><a href="javascript:insRow3()">Legislación Anterior</a></div><table id="Table3"></table>'
    anterior = '<p><span class="b_aj">Texto original de la Ley 1:</span></p><p>Viejo.</p>'
    arts = _senado(_art("1", "Primero.") + pestana + "<p>PARÁGRAFO. Nuevo y vigente.</p>" + anterior)
    assert arts["1"]["texto"] == "Primero.\n\nPARÁGRAFO. Nuevo y vigente."


def test_rotulo_citado_por_una_modificacion():
    arts = _senado(
        _art("45", "Adiciónese al Estatuto, el cual quedará así:")
        + "<p>Parte Séptima</p><p>REGIMEN SANCIONATORIO</p><p>Capítulo I.</p><p>Reglas Generales.</p>"
        + _art("46", "Otro.")
    )
    assert "Parte Séptima" in arts["45"]["texto"] and "Capítulo I." in arts["45"]["texto"]
    assert arts["46"]["texto"] == "Otro." and not arts["46"]["ruta_estructural"]


def test_transitorio_compuesto():
    arts = _senado(_art("1", "Uno.") + _art("144-1", "Dos.", rotulo="ARTÍCULO TRANSITORIO 144-1."))
    assert arts["transitorio-144-1"]["texto"] == "Dos."
