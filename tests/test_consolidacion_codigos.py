"""Formatos del SPIJ que aparecieron al sumar los códigos peruanos (Penal, Procesales, Tributario, Niños y Adolescentes, Conciliación).

Los textos son recortes de la fuente, abreviados."""

from datetime import date

import pytest

from iusgraph.consolidacion import consolidar


def _idx(texto, vig="1991-04-09", **kw):
    return {a.slug: a for a in consolidar(texto, date.fromisoformat(vig), **kw)}


def _fechas(art):
    return [(str(v.desde), str(v.hasta) if v.hasta else None, v.estado) for v in art.versiones]


def test_articulo_con_enie_no_se_confunde_con_el_de_la_n():
    a = _idx("""
 Artículo 129-N.- Publicación en los medios
 El gerente que permita la publicación será reprimido.
 Artículo 129-Ñ.- Esclavitud
 El que obliga a una persona a trabajar en condiciones de esclavitud será reprimido.
""")
    assert "gerente" in a["129-n"].versiones[0].texto and "esclavitud" in a["129-enie"].versiones[0].texto
    assert a["129-enie"].numero == "129-Ñ"


@pytest.mark.parametrize("encabezado, titulo", [
    ("Artículo 2 Medidas anticipadas. El Juez, excepcionalmente, a pedido de parte legitimada, puede adoptar medidas anticipadas destinadas a evitar la permanencia del delito.", "Medidas anticipadas"),
    ("Oposición.- Artículo 2.- El Juez, excepcionalmente, a pedido de parte legitimada, puede adoptar medidas anticipadas destinadas a evitar la permanencia del delito.", "Oposición"),
    ("Artículo 2o.- RESPONSABLES SOLIDARIOS\n El Juez, excepcionalmente, a pedido de parte legitimada, puede adoptar medidas anticipadas destinadas a evitar la permanencia del delito.", "Responsables solidarios"),
    ("Artículo 2 REQUISITOS DE LA APELACIÓN\n El Juez, excepcionalmente, a pedido de parte legitimada, puede adoptar medidas anticipadas destinadas a evitar la permanencia del delito.", "Requisitos de la apelación"),
])
def test_encabezados_sin_punto_ni_guion(encabezado, titulo):
    a = _idx(f"""
 Artículo 1.- Trámite
 La solicitud se presenta ante el Juez.
 {encabezado}
 Artículo 3.- Plazo
 El plazo es de tres días.
""")
    assert a["1"].versiones[0].texto == "La solicitud se presenta ante el Juez."
    assert a["2"].titulo.strip(".- ") == titulo
    assert a["2"].versiones[0].texto == "El Juez, excepcionalmente, a pedido de parte legitimada, puede adoptar medidas anticipadas destinadas a evitar la permanencia del delito."


def test_una_referencia_a_otro_articulo_no_abre_articulo():
    a = _idx("""
 Artículo 1.- Trámite
 Se aplica lo que dispone el
 Artículo 20 Medidas del reglamento. El Juez, excepcionalmente, a pedido de parte legitimada, puede adoptar medidas anticipadas destinadas a evitar la permanencia del delito.
 Artículo 2.- Plazo
 El plazo es de tres días.
""")
    assert set(a) == {"1", "2"}


def test_solo_se_transcribe_el_literal_modificado():
    a = _idx("""
 Artículo 77.- Extinción
 La Patria Potestad se extingue:
 a) Por muerte de los padres;
 d) Por haber sido condenado por delito doloso; (*)
 (*) Artículo modificado por el Artículo 2 de la Ley N° 30323 [H1127398] , publicada el 07 mayo 2015, cuyo texto es el siguiente:
 " d) Por haber sido condenado por delito doloso cometido en agravio de sus hijos; "
 e) Por reincidir en las causales señaladas.
""", "2000-08-08")["77"]
    assert _fechas(a) == [("2000-08-08", "2015-05-07", "SUSTITUIDO"), ("2015-05-08", None, "VIGENTE")]
    nuevo = a.versiones[1].texto
    assert "a) Por muerte" in nuevo and "en agravio de sus hijos" in nuevo and "e) Por reincidir" in nuevo


def test_articulo_reubicado_termina_y_dice_a_donde_paso():
    a = _idx("""
 "Artículo 153-B.- Explotación
 El que obliga a una persona será reprimido. " (*)(1)
 (*) Artículo incorporado por el Artículo 2 del Decreto Legislativo N° 1323 [H1171571], publicado el 06 enero 2017.
 (1) Artículo reubicado y renumerado por el Literal c) del Artículo 2 de la Ley N° 31146 [H1279537], publicada el 30 marzo 2021, por el artículo 129-C [H682692] (Explotación).
""")["153-b"]
    assert _fechas(a) == [("2017-01-07", "2021-03-30", "SUSTITUIDO")]
    assert a.versiones[0].texto == "El que obliga a una persona será reprimido."
    assert "129-C" in str(a.versiones[0].nota_vigencia)


def test_vigencia_restituida():
    a = _idx("""
 Artículo 65.- Existe patrimonio autónomo cuando dos personas tienen un interés común. (*)
 (*) Artículo modificado por la Décima Disposición Final del Decreto Legislativo Nº 861 [H772545] , publicado el 22 octubre 1996 , cuyo texto es el siguiente:
 "Artículo 65.- Un patrimonio es autónomo cuando se afecta a un fin específico. " (*)
 (*) Vigencia restituida por el Artículo 2 de la Ley N° 26827 [H775287] , publicada el 29 junio 1997 , con el siguiente texto:
 "Artículo 65.- Existe patrimonio autónomo cuando dos personas tienen un interés común."
""", "1993-07-28")["65"]
    assert [x[0] for x in _fechas(a)] == ["1993-07-28", "1996-10-23", "1997-06-30"]
    assert a.versiones[2].texto == a.versiones[0].texto


def test_reforma_que_espera_un_decreto_no_cambia_el_texto():
    a = _idx("""
 Artículo 473.- Fase de corroboración
 1. Recibida la solicitud, el Fiscal dispone diligencias.
 4. La declaración será recibida por el Fiscal. (*)
 (*) Numeral modificado por el Artículo 3 del Decreto Legislativo Nº 1757 [H1460033], publicado el 15 diciembre 2026. La referida modificación entra en vigencia [H1460033] a partir del día siguiente de la publicación del decreto supremo que adecúa el reglamento del Decreto Legislativo N.º 1301, cuyo texto es el siguiente:
 "4. La declaración será recibida de manera virtual."
 5. El aspirante está obligado a proporcionar información.
""", "2006-07-01")["473"]
    assert _fechas(a) == [("2006-07-01", None, "VIGENTE")]
    t = a.versiones[0].texto
    assert "virtual" not in t and "recibida por el Fiscal" in t and "5. El aspirante" in t
    assert any("virtual" in n for n in a.notas)


def test_derogacion_que_espera_un_reglamento_no_deroga_y_lo_dice():
    a = _idx("""
 Artículo 13.- Del registro
 El registro es público. (*)
 (*) Artículo derogado por la Única Disposición Complementaria Derogatoria del Decreto Legislativo Nº 1568 , publicado el 28 mayo 2023, a partir de la vigencia del citado Decreto Legislativo. El citado Decreto Legislativo entra en vigencia a los ciento ochenta días calendario siguientes a la publicación de su Reglamento.
""", "1999-07-21")["13"]
    assert _fechas(a) == [("1999-07-21", None, "VIGENTE")]
    assert "no mostramos como vigente" in a.versiones[0].nota_vigencia and "1568" in a.versiones[0].nota_vigencia


def test_articulo_incorporado_por_una_ley_que_no_rige_no_aparece():
    arts = _idx("""
 Artículo 271.- Coacción
 El que obliga a otro será reprimido.
 "Artículo 271-A.- Otra figura
 El que haga tal cosa será reprimido." (*)
 (*) Artículo incorporado por la Única Disposición Complementaria Modificatoria de la Ley Nº 32329 , publicada el 10 mayo 2025. La citada ley entra en vigencia al día siguiente de la publicación de su reglamento.
""", "1991-04-09")
    assert "271" in arts and "271-a" not in arts


def test_reforma_con_reglamento_publicado_lleva_su_fecha():
    a = _idx("""
 Artículo 102.- Decomiso
 El juez resuelve el decomiso. (*)
 (*) Artículo modificado por la Tercera Disposición Complementaria Modificatoria del Decreto Legislativo N° 1373 , publicado el 04 agosto 2018, el mismo que entró en vigencia al día siguiente de la publicación de su Reglamento en el diario oficial, cuyo texto es el siguiente:
 "Artículo 102.- Decomiso
 El juez dispone el decomiso de los instrumentos."
""", "1991-04-09")["102"]
    assert _fechas(a) == [("1991-04-09", "2019-02-01", "SUSTITUIDO"), ("2019-02-02", None, "VIGENTE")]


def test_calendario_de_una_reforma_no_entra_en_el_texto():
    a = _idx("""
 Artículo 468.- El Juez fija día para la audiencia. (*)
 (*) Artículo modificado por la Única Disposición Modificatoria del Decreto Legislativo Nº 1070 [H967712] , publicado el 28 junio 2008 , el mismo que entrará en vigencia [H967712] progresivamente en los diferentes Distritos Conciliatorios según el Calendario Oficial, cuyo texto es el siguiente:
 "Artículo 468.- Las partes propondrán los puntos controvertidos. "
 Nota.- Posteriormente mediante el Decreto Supremo Nº 005-2010-JUS [H1007902] , publicado el 30 abril 2010, se aprueba el Calendario Oficial para el año 2010.
""", "1993-07-28")["468"]
    assert a.versiones[-1].desde == date(2008, 8, 27) and a.versiones[-1].requiere_cotejo
    assert a.versiones[-1].texto == "Las partes propondrán los puntos controvertidos."


def test_denominacion_de_capitulo_modificada_no_entra_en_el_articulo_anterior():
    a = _idx("""
 Artículo 23.- Impedimento
 Son aplicables las causales del Código Procesal Civil.
 CAPITULO IV
 DE LOS CENTROS DE CONCILIACION (*)
 (*) Denominación modificada por el Artículo 2 de la Ley N° 28163 [H857151] , publicada el 10 enero 2004 , cuyo texto es el siguiente:
 “De los Centros de Conciliación y Capacitadores”
 Artículo 24.- Los Centros
 Los Centros ejercen función conciliadora.
""", "1998-01-12")
    assert a["23"].versiones[0].texto == "Son aplicables las causales del Código Procesal Civil."
    assert "CAPACITADORES" in a["24"].ruta_estructural[-1]["rotulo"].upper()


def test_llamadas_a_notas_en_un_cuadro_no_se_borran():
    a = _idx("""
 Artículo 1.- Tabla
 Sanciones aplicables:
 0.6% de los IN (10) (20)
 Cierre temporal (3)
""")["1"]
    assert "(10) (20)" in a.versiones[0].texto and "(3)" in a.versiones[0].texto


@pytest.mark.parametrize("letra", ["sustituído", "sustituido"])
def test_sustituido_con_tilde(letra):
    a = _idx(f"""
 Artículo 703.- El ejecutante solicitará bien libre. (*)
 (*) Artículo {letra} por la Segunda Disposición Modificatoria de la Ley N° 27809 [H830198] , publicado el 08 agosto 2002 , que entró en vigencia [H830198] a los sesenta (60) días siguientes de su publicación, cuyo texto es el siguiente:
 "Artículo 703.- El ejecutante solicitará bienes suficientes."
""", "1993-07-28")["703"]
    assert [x[0] for x in _fechas(a)] == ["1993-07-28", "2002-10-07"]


def test_el_aviso_del_editor_se_va_y_la_coma_queda():
    a = _idx("""
 Artículo 97.- Preferencia
 Existiendo utilidades distribuibles (*) NOTA SPIJ , la sociedad está obligada al reparto del dividendo preferencial.
 Salvo el dolo (*) NOTA SPIJ que cometa el socio.
""", "1998-01-01")["97"]
    assert a.versiones[0].texto == ("Existiendo utilidades distribuibles, la sociedad está obligada al reparto del dividendo preferencial.\n"
                                    "Salvo el dolo que cometa el socio.")


def test_un_texto_unico_ordenado_tiene_el_rango_de_su_ley_aunque_no_este_en_la_base():
    from iusgraph.models import rango_esperado

    tuo = {"id": "pe/ds/003-97-tr", "jurisdiccion": "pe", "tipo_dispositivo": "DECRETO_SUPREMO"}
    assert rango_esperado(tuo, {}) == 3
    assert rango_esperado({**tuo, "tuo_de_externa": "pe/dl/728"}, {}) == 2
    assert rango_esperado({**tuo, "tuo_de_externa": "pe/ds/001-2000"}, {}) is None
