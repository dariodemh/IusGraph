"""Regresión bitemporal del consolidador SPIJ (formatos reales observados en el Código Civil, la LGS y la Ley 26702)."""

from datetime import date

import pytest

from iusgraph.consolidacion import consolidar
from iusgraph.fuentes_externas import segmentar_senado_co, segmentar_texto_plano


def _idx(texto, vig="1984-11-14", **kw):
    return {a.slug: a for a in consolidar(texto, date.fromisoformat(vig), **kw)}


def test_modificacion_total_cierra_version_anterior_y_fecha_dia_siguiente():
    t = """
 Artículo 252.- Inscripción
 La sociedad anónima abierta debe inscribir todas sus acciones en el Registro Público del Mercado de Valores. (*)
 (*) Artículo modificado por el Artículo Único de la Ley Nº 27303 [H792736] , publicada el 10 julio 2000 , cuyo texto es el siguiente:
 “Artículo 252.- Inscripción
 La sociedad anónima abierta debe inscribir todas sus acciones en el Registro Público del Mercado de Valores.
 No será obligatoria la inscripción de la clase o clases de acciones sujetas a estipulaciones que limiten la libre transmisibilidad. "
 Artículo 253.- Control de CONASEV
 La Comisión está encargada de supervisar a la sociedad anónima abierta.
"""
    a = _idx(t, "1998-01-01")["252"]
    assert [(v.desde, v.hasta, v.estado) for v in a.versiones] == [
        (date(1998, 1, 1), date(2000, 7, 10), "SUSTITUIDO"),
        (date(2000, 7, 11), None, "VIGENTE"),
    ]
    assert "No será obligatoria" in a.versiones[-1].texto
    assert "No será obligatoria" not in a.versiones[0].texto
    assert "(*)" not in a.versiones[-1].texto and "texto es el siguiente" not in a.versiones[-1].texto
    assert a.versiones[-1].origen == "Ley N° 27303"


def test_derogacion_total_y_nota_del_tc_separada_del_texto():
    t = """
 Apellidos del hijo
 Artículo 20.- Al hijo matrimonial le corresponden el primer apellido del padre y el primero de la madre. (*)
 (*) Artículo modificado por el Artículo 1 de la Ley N° 28720, [H915243] publicada el 25 abril 2006, cuyo texto es el siguiente:
 "Artículo 20.- Apellidos del hijo
 Al hijo le corresponde el primer apellido del padre y el primero de la madre. "(*)
 (*) De conformidad con el Resolutivo 2 del Expediente N° 02970-2019-PHC/TC [H1294059] , publicado el 13 octubre 2021, se resuelve INTERPRETAR el presente artículo conforme a la Constitución.
 Actos inscribibles en los registros del estado civil
 Artículo 70.- Los registros del estado civil son públicos. (*)
 (*) Artículo derogado por la Séptima Disposición Final de la Ley Nº 26497 [H767677], publicada el 12 julio 1995.
 Lugares de funcionamiento
 Artículo 71.- Habrá registros a cargo de las autoridades competentes.
"""
    idx = _idx(t)
    a20 = idx["20"]
    assert a20.versiones[-1].texto == "Al hijo le corresponde el primer apellido del padre y el primero de la madre."
    assert a20.versiones[-1].desde == date(2006, 4, 26)
    assert any("INTERPRETAR" in n for n in a20.notas)
    assert "INTERPRETAR" not in a20.versiones[-1].texto
    a70 = idx["70"]
    assert a70.versiones[-1].estado == "DEROGADO" and a70.versiones[-1].hasta == date(1995, 7, 12)
    assert a70.titulo == "Actos inscribibles en los registros del estado civil"
    assert idx["71"].titulo == "Lugares de funcionamiento"


def test_modificacion_parcial_de_inciso_y_fecha_numerica():
    t = """
 Artículo 104.- El Consejo ejerce las siguientes funciones:
 1.- Indicar la denominación de la fundación.
 2. Designar a los administradores si no se hubiese previsto. (*)
 (*) Inciso modificado por el Artículo Único de la Ley Nº 26813 [H775175], publicada el 20-06-1997, cuyo texto es el siguiente:
 " 2. Designar a los administradores siempre que no se hubiese previsto. "
 3.- Supervisar la gestión.
 Artículo 105.- Otro artículo.
"""
    a = _idx(t)["104"]
    assert [v.desde for v in a.versiones] == [date(1984, 11, 14), date(1997, 6, 21)]
    vigente = a.versiones[-1].texto
    assert "siempre que no se hubiese previsto" in vigente and "si no se hubiese previsto" not in vigente
    assert "3.- Supervisar la gestión." in vigente
    assert a.versiones[-1].requiere_cotejo  # consolidación parcial automática: se marca para cotejo


def test_vigencia_diferida_no_computable_se_marca_para_cotejo():
    t = """
 Artículo 87.- El Estado fomenta y garantiza el ahorro. El Congreso lo ratifica. (*)
 (*) Artículo modificado por el Artículo 1 de la Ley Nº 31988 [H1372297], publicada el 20 marzo 2024. La reforma constitucional comprendida en la citada norma entró en vigor a partir de las elecciones generales de 2026, cuyo texto es el siguiente:
 "Artículo 87.- El Estado fomenta y garantiza el ahorro. El Senado lo ratifica."
 Artículo 88.- Otro.
"""
    v = _idx(t, "1993-12-31")["87"].versiones[-1]
    assert "Senado" in v.texto and v.requiere_cotejo


def test_vigencia_diferida_en_dias_se_computa_y_la_version_anterior_sigue_rigiendo(monkeypatch):
    """Formato real del SPIJ (Res. SBS 3274-2017, art. 41-A): la reforma de 2026 rige a los 360 días de publicada."""
    import iusgraph.consolidacion as c

    class _Hoy(date):
        @classmethod
        def today(cls):
            return date(2026, 12, 12)

    monkeypatch.setattr(c, "date", _Hoy)
    t = """
 Artículo 41-A.- Documento de no adeudo
 Las empresas entregan el documento sin costo. (*)
 (*) Artículo modificado por el Numeral 1 del Artículo Primero de la Resolución SBS N° 01741-2026 [H1444482], publicada el 02 julio 2026. La citada resolución entra en vigencia a los trescientos sesenta días (360) de su publicación en el Diario Oficial El Peruano, cuyo texto es el siguiente:
 "Artículo 41-A.- Documento de no adeudo
 Las empresas entregan el documento sin costo, en formato digital."
 Artículo 42.- Otro.
"""
    a = _idx(t, "2021-12-16")["41-a"]
    assert [(v.desde, v.hasta, v.estado) for v in a.versiones] == [
        (date(2021, 12, 16), date(2027, 6, 26), "VIGENTE"),
        (date(2027, 6, 27), None, "VIGENTE"),
    ]
    t30 = t.replace("a los trescientos sesenta días (360) de su publicación", "a los treinta (30) días siguientes de su publicación")
    assert _idx(t30, "2021-12-16")["41-a"].versiones[-1].desde == date(2026, 8, 1)


def test_articulo_con_sufijo_sin_puntuacion_no_pisa_al_articulo_base():
    """SPIJ, Res. SBS 3274-2017: «“ Artículo 53-A Prácticas abusivas» se leía como una versión nueva del art. 53."""
    t = """
 Artículo 53. Criterios para la determinación de cláusulas abusivas
 53.1 Las cláusulas abusivas son todas aquellas estipulaciones no negociadas.
 “ Artículo 53-A Prácticas abusivas
 Las prácticas abusivas son aquellas conductas que afectan el legítimo interés de los usuarios. ”(*)
 (*) Artículo incorporado por el Artículo Primero de la Resolución SBS N° 1870-2020 [H1263394] , publicada el 30 julio 2020 .
 Artículo 54. Otro.
"""
    idx = _idx(t, "2017-11-01")
    assert "estipulaciones no negociadas" in idx["53"].versiones[-1].texto
    assert idx["53"].titulo.startswith("Criterios")
    assert "prácticas abusivas son" in idx["53-a"].versiones[-1].texto


def test_dispositivo_aprobatorio_y_fe_de_erratas_no_contaminan_el_cuerpo():
    t = """
 Artículo 1.- Promúlgase el CÓDIGO CIVIL según el texto adjunto.
 Artículo 2.- El Código entrará en vigencia el 14 de noviembre de 1984.
 TITULO PRELIMINAR
 Abrogación de la ley
 Artículo I.- La ley se deroga sólo por otra ley.
 Sujeto de Derecho
 Artículo 1.- La persona humana es sujeto de derecho desde su nacimiento.
 FE DE ERRATAS
 DICE:
 Artículo 1.- La persona humana es sujeta de derecho.
"""
    idx = _idx(t, marcador_cuerpo=r"^T[IÍ]TULO PRELIMINAR\s*$")
    assert idx["1"].versiones[-1].texto == "La persona humana es sujeto de derecho desde su nacimiento."
    assert "aprob-1" in idx and "i" in idx and not any(k.endswith("-r2") for k in idx)


def test_senado_colombia_separa_anotaciones_y_excluye_derogados():
    html = """<p>ARTÍCULO 46. PROHIBICIÓN. &lt;Inciso adicionado por el artículo 2 de la Ley 1340 de 2009&gt; Están prohibidas
    las conductas que afecten la libre competencia, [ independientemente de su forma ] 2 y en los mercados.</p>
    <p>Notas de Vigencia</p><p>ARTÍCULO 33. PLANTAS. &lt;Artículo derogado por el artículo 19 del Decreto 3523 de 2009&gt; Texto viejo.</p>"""
    arts = {a["slug"]: a for a in segmentar_senado_co(html)}
    assert arts["46"]["titulo"] == "Prohibición" and arts["46"]["estado"] == "VIGENTE"
    assert "<" not in arts["46"]["texto"] and "independientemente de su forma y en los mercados" in arts["46"]["texto"]
    assert arts["46"]["modificado"] and arts["33"]["estado"] == "DEROGADO"


def test_texto_plano_chile_bis_y_transitorios():
    t = "TITULO I\nArtículo 3°.- El que ejecute un hecho.\nArtículo 3° bis.- Podrán aplicarse medidas.\nArtículo 9º bis.- Derogado\nDisposiciones transitorias\nArtículo 1º.- Las causas seguirán."
    arts = {a["slug"]: a for a in segmentar_texto_plano(t, r"^T[IÍ]TULO I\s*$", r"^Disposiciones transitorias")}
    assert set(arts) == {"3", "3-bis", "9-bis", "1-transitorio"}
    assert arts["9-bis"]["estado"] == "DEROGADO"


def test_linaje_cruza_a_la_norma_que_reemplazo_integramente():
    """TUO 2019 derogado: su art. 26-B continúa (CONTINUA_EN) como art. 50 del TUO 2024."""
    import json
    import sqlite3

    from iusgraph.linajes import version_que_rige

    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE articulos (id TEXT, linaje_id TEXT, payload_json TEXT)")
    c.execute("CREATE TABLE aristas (origen_id TEXT, destino_id TEXT, tipo TEXT, estado TEXT)")
    viejo = {"id": "pe/ds/030-2019-pcm/art/26-b@2021-01-08", "vigente_desde": "2021-01-08", "vigente_hasta": "2024-10-12", "estado": "DEROGADO"}
    nuevo = {"id": "pe/ds/111-2024-pcm/art/50@2024-10-13", "vigente_desde": "2024-10-13", "vigente_hasta": None, "estado": "VIGENTE"}
    for a, lin in ((viejo, "pe/ds/030-2019-pcm/prov/26-b"), (nuevo, "pe/ds/111-2024-pcm/prov/50")):
        c.execute("INSERT INTO articulos VALUES (?,?,?)", (a["id"], lin, json.dumps(a)))
    c.execute("INSERT INTO aristas VALUES (?,?,?,?)", (viejo["id"], nuevo["id"], "CONTINUA_EN", "activa"))
    assert version_que_rige(c, viejo["id"], "2026-12-12")["id"] == nuevo["id"]
    assert version_que_rige(c, viejo["id"], "2022-06-01")["id"] == viejo["id"]
    assert version_que_rige(c, viejo["id"], "2019-01-01") is None


def test_concordancias_en_medio_del_articulo_no_cortan_el_texto():
    t = """
 Artículo 345.- SUPERINTENDENCIA DE BANCA Y SEGUROS.
 La Superintendencia es una institución constitucionalmente autónoma.
 CONCORDANCIAS: Ley N° 29946, Cuarta Disp. Compl. Final [H1068058]
 R. SBS Nº 829-2005 [H894256]
 La Superintendencia ejerce el control de las empresas del Sistema Financiero.
 CONCORDANCIAS: R. SBS Nº 829-2005 [H894256]
 Artículo 346.- AUTONOMÍA.
 Texto.
"""
    v = _idx(t, "1996-12-10")["345"].versiones[-1].texto
    assert "ejerce el control" in v and "29946" not in v and "829-2005" not in v


def test_modificacion_con_puntos_suspensivos_se_fusiona_por_inciso():
    t = """
 Artículo 2.- Definiciones
 Para la aplicación de esta norma se consideran las siguientes definiciones:
 a) Cliente: persona que contrata.
 q) Reglamento: aprobado por DS 018-2006-JUS.
 r) UIF: Unidad de Inteligencia Financiera. (*)
 (*) Artículo modificado por el Artículo Primero de la Resolución SBS N° 02351-2023 [H1353973], publicada el 13 julio 2023, cuyo texto es el siguiente:
 “Artículo 2.- Definiciones
 Para la aplicación de esta norma se consideran las siguientes definiciones:
 (...)
 q) Reglamento: aprobado por DS 020-2017-JUS.”
 Artículo 3.- Otro.
"""
    v = _idx(t, "2018-03-04")["2"].versiones[-1]
    assert "a) Cliente" in v.texto and "r) UIF" in v.texto
    assert "DS 020-2017-JUS" in v.texto and "DS 018-2006-JUS" not in v.texto and "(...)" not in v.texto
    assert v.requiere_cotejo


def test_parrafo_modificado_que_transcribe_el_encabezado_no_corta_la_version_original():
    """Const. art. 104: la reforma de un párrafo repite «"Artículo 104. El» y no debe abrir otro artículo."""
    t = """
 Artículo 104.- El Congreso puede delegar en el Poder Ejecutivo la facultad de legislar, mediante decretos legislativos, sobre la materia específica y por el plazo determinado establecidos en la ley autoritativa. (*)

 (*) Párrafo modificado por el Artículo 1 de la Ley N° 31988 [H1372297], publicada el 20 marzo 2024, cuyo texto es el siguiente:

 "Artículo 104. El
 Congreso puede delegar en el Poder Ejecutivo la facultad de legislar,
 mediante decretos legislativos, sobre materia específica y por el plazo
 determinado establecidos en la ley autoritativa."
 No pueden delegarse las materias que son indelegables a la Comisión Permanente.

 El Presidente de la República da cuenta al Congreso o a la Comisión Permanente de cada decreto legislativo . (*)

 (*) Párrafo modificado por el Artículo 1 de la Ley N° 31988 [H1372297], publicada el 20 marzo 2024, cuyo texto es el siguiente:

 "El
 presidente de la República da cuenta al Senado o a la Comisión
 Permanente, de cada decreto legislativo emitido."
 Artículo 105.- Ningún proyecto de ley puede sancionarse sin dictamen.
"""
    arts = _idx(t, "1993-12-31")
    a = arts["104"]
    original, reforma = a.versiones
    assert "No pueden delegarse" in original.texto and "da cuenta al Congreso" in original.texto
    assert original.texto.startswith("El Congreso puede delegar")
    assert "da cuenta al Senado" in reforma.texto and "No pueden delegarse" in reforma.texto
    assert "Artículo 104" not in reforma.texto
    assert "105" in arts and len(arts) == 2


def test_determinante_suelto_no_es_sumilla():
    t = """
 Artículo 7.- El
 Estado garantiza la libre competencia.
 Artículo 8.- La ley regula el resto.
"""
    a = _idx(t, "1993-12-31")["7"]
    assert a.titulo == "" and a.versiones[0].texto.startswith("El Estado garantiza")


def test_disposiciones_transitorias_ordinales_de_decision_andina():
    t = "TITULO I\nArtículo 1.- Trato nacional.\nDISPOSICIONES TRANSITORIAS\nPRIMERA.- Todo derecho concedido se regirá por la ley anterior.\nSEGUNDA.- Los microorganismos serán patentables.\n"
    arts = segmentar_texto_plano(t, r"^T[IÍ]TULO I\s*$", r"^DISPOSICIONES TRANSITORIAS\s*$")
    assert [a["slug"] for a in arts] == ["1", "primera-transitoria", "segunda-transitoria"]


def test_marca_de_nota_en_linea_aparte():
    """Const. art. 90: «(*)» solo en una línea y la nota (partida en renglones) en las siguientes."""
    t = """
 Artículo 90.- El Poder Legislativo reside en el Congreso, el cual consta de Cámara Única. (*)
 (*)
 Artículo modificado por el Artículo 1 de la Ley N° 31988 [H1372297], publicada el 20
marzo 2024, cuyo texto es el siguiente:

 "Artículo 90. El Poder Legislativo reside en el Congreso de la República, el cual está conformado por el Senado y la Cámara de Diputados."
 Artículo 91.- No pueden ser elegidos miembros del Parlamento los ministros.
"""
    a = _idx(t, "1993-12-31")["90"]
    assert [(v.desde, v.origen) for v in a.versiones] == [(date(1993, 12, 31), None), (date(2024, 3, 21), "Ley N° 31988")]
    assert "Senado" in a.versiones[-1].texto and "Cámara Única" in a.versiones[0].texto


def test_disposiciones_complementarias_no_se_pegan_al_ultimo_articulo():
    # Antes el último artículo se tragaba las disposiciones, los artículos de OTRA ley transcritos por una
    # modificatoria (aparecían como "art. 52" de esta ley) y las firmas.
    t = """
 Artículo 33. Multas coercitivas
 La Comisión puede imponer multas coercitivas.

 DISPOSICIONES COMPLEMENTARIAS FINALES

 PRIMERA. Prohibición de interferencia
 Las decisiones se discuten únicamente a través del recurso.

 DUODÉCIMA. Vigencia
 La presente ley entra en vigencia a los quince días.

 DISPOSICIONES COMPLEMENTARIAS MODIFICATORIAS

 PRIMERA. Modificación del artículo 52 del Decreto Legislativo 1033
 Modifícase el artículo 52 del Decreto Legislativo 1033 en los siguientes términos:
 Artículo 52. Fuentes de financiamiento del INDECOPI
 Son recursos del INDECOPI las tasas.

 ÚNICA DISPOSICIÓN COMPLEMENTARIA DEROGATORIA
 Derógase el artículo 9 del Decreto Legislativo 1034.

 POR TANTO:
 Mando se publique y cumpla.
 Dado en la Casa de Gobierno, en Lima.
"""
    arts = _idx(t, "2021-06-14")
    assert sorted(arts) == ["33", "dcd-u", "dcf-1", "dcf-12", "dcm-1"]
    assert arts["33"].versiones[0].texto.strip() == "La Comisión puede imponer multas coercitivas."
    assert arts["dcf-12"].titulo == "Vigencia"
    assert "Fuentes de financiamiento del INDECOPI" in arts["dcm-1"].versiones[0].texto
    assert "Mando se publique" not in arts["dcd-u"].versiones[0].texto


def test_renglon_partido_con_comilla_de_cierre_no_se_recorta_como_sumilla():
    """Regresión DS 002-2019-JUS art. 27: '...para la persona\\njurídica”' no debe perder 'jurídica'."""
    t = """
 Artículo 27.- Enfoque participativo
 Texto original de prueba para la persona jurídica. (*)

 (*) Artículo modificado por el Artículo 3 del Decreto Supremo Nº 002-2025-JUS [H1397680], publicado el 25 febrero 2025, cuyo texto es el siguiente:
 “Artículo 27.- Enfoque participativo
 En la implementación del modelo de prevención debe fortalecerse la importancia y necesidad del modelo de prevención para la persona
 jurídica”
 Artículo 28.- Obligatoriedad y aplicación general
 Una vez adoptado el modelo de prevención su cumplimiento es obligatorio.
"""
    arts = _idx(t, "2019-01-10")
    v = arts["27"].versiones[-1]
    assert v.texto.endswith("para la persona jurídica")
    assert arts["28"].titulo == "Obligatoriedad y aplicación general"


def test_encabezados_smv_sin_puntuacion_con_de_o_punto_final():
    t = """
 Artículo 35 Negociación de Certificados de Participación en Mecanismos Centralizados.
 Los certificados pueden negociarse conforme a las normas de la SMV.

 Artículo 88 De los libros y registros del Fondo
 La sociedad administradora lleva los libros del fondo.
"""
    arts = _idx(t, "2015-01-01")
    assert set(arts) == {"35", "88"}
    assert "certificados pueden negociarse" in arts["35"].versiones[0].texto
    assert "lleva los libros" in arts["88"].versiones[0].texto


def test_nota_transicion_multioracion_epigrafe_y_orden_cronologico_dl_1256():
    """Regresión DL 1256 art. 8: epígrafe 2026 + 8.1 modificado en 2023 y 2026 con nota de transición en varias líneas."""
    t = """
 Artículo 8.- De la inaplicación con efectos generales de barreras burocráticas ilegales contenidas en disposiciones administrativas (*)

 (*) Epígrafe modificado por el Artículo 1 de la Ley Nº 32587 [H1438510], publicada el 08 mayo 2026. Los procedimientos a cargo de la Comisión y de la Sala que, a la fecha de entrada en vigor de la citada ley, se encuentren en trámite y no cuenten con un pronunciamiento definitivo continúan dicho trámite [H1438510] bajo las normas anteriores a la vigencia de la citada norma, cuyo texto es el siguiente:
 "Artículo
 8. De la inaplicación con efectos generales de barreras burocráticas
 ilegales contenidas en disposiciones administrativas y en actuaciones
 materiales"
 8.1. Cuando en un procedimiento iniciado a pedido de parte o de oficio, la Comisión o la Sala, declare la ilegalidad de barreras burocráticas materializadas en disposiciones administrativas, dispone su inaplicación con efectos generales . (*)
 (*) Numeral modificado por el Artículo Único de la Ley Nº 31755 [H1350693], publicada el 30 mayo 2023. Los procedimientos en trámite continúan bajo las normas anteriores a la vigencia de la citada norma, cuyo texto es el siguiente:

 " 8.1.
 Cuando en un procedimiento iniciado a pedido de parte o de oficio, la
 Comisión o la Sala, declare la ilegalidad de barreras burocráticas
 materializadas en disposiciones administrativas, dispone su inaplicación
 con efectos generales, siempre que la ilegalidad no se haya originado por una revocación indirecta de
 licencia de funcionamiento . " (*)

 (*) Numeral modificado por el Artículo 1 de la Ley Nº 32587 [H1438510], publicada el 08 mayo 2026.
 Los procedimientos a cargo de la Comisión y de la Sala continúan dicho trámite bajo las normas anteriores a la vigencia de la citada norma, cuyo texto es el siguiente:
 "8.1.
 Cuando en un procedimiento iniciado a pedido de parte o de oficio, la
 Comisión o la Sala, declare la ilegalidad de barreras burocráticas
 materializadas en disposiciones administrativas o en actuaciones materiales, dispone su inaplicación con efectos generales."
 8.2. En estos procedimientos puede emitir medidas correctivas.
"""
    a = _idx(t, "2016-12-09")["8"]
    assert [(v.desde, v.hasta, v.estado, v.origen) for v in a.versiones] == [
        (date(2016, 12, 9), date(2023, 5, 30), "SUSTITUIDO", None),
        (date(2023, 5, 31), date(2026, 5, 8), "SUSTITUIDO", "Ley N° 31755"),
        (date(2026, 5, 9), None, "VIGENTE", "Ley N° 32587"),
    ]
    assert "actuaciones materiales" in a.titulo
    assert "cuyo texto es el siguiente" not in a.versiones[-1].texto
    assert a.versiones[-1].texto.count("8.1.") == 1
    assert "o en actuaciones materiales" in a.versiones[-1].texto
    assert "revocación indirecta" in a.versiones[1].texto and "o en actuaciones materiales" not in a.versiones[1].texto
    assert "revocación indirecta" not in a.versiones[0].texto


def test_incorporacion_y_modificacion_multilinea_numeral_dl_1256_art_21():
    """Regresión DL 1256 art. 21.4: incorporado en 2023 (en varias líneas) y modificado en 2026 sin duplicar 21.4."""
    t = """
 Artículo 21.- Representación en el procedimiento
 21.1. No se requiere de la participación de abogados.
 "21.4. Cualquier persona natural o jurídica puede presentar denuncias en
 representación de derechos o intereses difusos sobre disposiciones
 administrativas." (*)(**)
 (*) Numeral incorporado por la Segunda Disposición Complementaria Modificatoria de la Ley Nº 31914 [H1361097], publicada el 28 octubre 2023.
 (**) Numeral modificado por el Artículo 1 de la Ley Nº 32587 [H1438510], publicada el 08 mayo 2026.
 Los procedimientos en trámite continúan bajo las normas anteriores, cuyo texto es el siguiente:
 "21.4.
 Cualquier persona natural o jurídica puede presentar denuncias sobre
 disposiciones administrativas o actuaciones materiales."
"""
    a = _idx(t, "2016-12-09")["21"]
    assert [v.desde for v in a.versiones] == [date(2016, 12, 9), date(2023, 10, 29), date(2026, 5, 9)]
    assert "21.4." not in a.versiones[0].texto
    assert "disposiciones administrativas." in a.versiones[1].texto and "actuaciones materiales" not in a.versiones[1].texto
    assert a.versiones[2].texto.count("21.4.") == 1 and "actuaciones materiales" in a.versiones[2].texto


def test_notas_numeradas_spij_modificacion_y_derogacion():
    """Regresión SPIJ con notas (1), (2), (8) en lugar de (*): Ley 29158 DF-1 y DL 861 art. 190."""
    t = """
 Artículo 190.- Garantía.- Toda sociedad agente debe constituir una garantía. (1)(2)
 (1) De conformidad con el Artículo 2 del Decreto Supremo Nº 128-2000-EF [H796860], publicado el 01-11-2000, se precisa el cálculo.
 (2) Artículo derogado por la Decimosétima Disposición Final y Transitoria de la Ley Nº 27649 [H820168], publicada el 23 enero 2002.

 DISPOSICIONES FINALES
 PRIMERA.- Relación de Ministerios
 1. Ministerio de Agricultura (6)
 2. Ministerio de Vivienda (1)(8)
 (1) De conformidad con el Artículo 2 del Decreto Legislativo N° 1013, publicado el 14 mayo 2008, se crea el Ministerio del Ambiente.
 (8) Disposición modificada por el Artículo Único de la Ley Nº 31894 [H1359823], publicada el 11 octubre 2023, cuyo texto es el siguiente:
 "PRIMERA. Relación de Ministerios
 1. Ministerio de Desarrollo Agrario y Riego."
"""
    arts = _idx(t, "1996-12-09")
    assert arts["190"].versiones[-1].estado == "DEROGADO"
    assert arts["190"].versiones[-1].hasta == date(2002, 3, 23)
    assert "(2)" not in arts["190"].versiones[-1].texto
    assert arts["df-1"].versiones[-1].desde == date(2023, 10, 12)
    assert "Desarrollo Agrario y Riego" in arts["df-1"].versiones[-1].texto
    assert "cuyo texto es el siguiente" not in arts["df-1"].versiones[-1].texto


def test_esquema_interno_no_traga_articulos_y_norma_modificatoria_no_extrae_articulos_ajenos():
    """Regresión DS 007-2022-JUS (arts. 19-20 y dct-u entre comillas) y Ley 32587 (artículos citados de otra ley)."""
    t_reg = """
 Artículo 19.- Estructura general
 3.3
 DISPOSICIONES COMPLEMENTARIAS MODIFICATORIAS
 3.4
 DISPOSICIONES COMPLEMENTARIAS DEROGATORIAS
 Artículo 20.- Título Preliminar
 El título preliminar contiene los principios generales.
 “DISPOSICIONES COMPLEMENTARIAS TRANSITORIAS
 Única.- Aplicación
 Se rigen por la norma anterior.” (*)
 (*) Disposición incorporada por el Artículo 1 del Decreto Supremo Nº 009-2022-JUS [H1333132], publicado el 16 diciembre 2022.
"""
    arts = _idx(t_reg, "2022-10-07")
    assert set(arts) == {"19", "20", "dct-u"}
    assert "principios generales" in arts["20"].versiones[0].texto
    assert arts["dct-u"].versiones[0].desde == date(2022, 12, 17)

    t_mod = """
 Artículo 1. Modificación de los artículos 6 y 8 del Decreto Legislativo 1256
 Se modifican los artículos 6 y 8 del Decreto Legislativo 1256 en los siguientes términos:
 “ Artículo 6. Atribuciones
 La Comisión y la Sala son competentes.
 Artículo 8. Inaplicación
 Se dispone su inaplicación con efectos generales.
 DISPOSICIONES COMPLEMENTARIAS FINALES Y TRANSITORIAS
 Segunda. Demandas contencioso-administrativas
 Texto de la segunda disposición”.

 Artículo 2. Modificación del artículo 14 del Decreto Legislativo 1044
 Se incorpora el párrafo 14.4 con el siguiente texto:
 “ Artículo 14. Actos de violación de normas
 Cualquier ciudadano puede presentar una denuncia informativa”.

 DISPOSICIÓN COMPLEMENTARIA TRANSITORIA
 ÚNICA. Procedimientos en trámite
 Los procedimientos en trámite continúan bajo las normas anteriores.
"""
    arts_mod = _idx(t_mod, "2026-05-09")
    assert sorted(arts_mod) == ["1", "2", "dct-u"]
    assert "La Comisión y la Sala" in arts_mod["1"].versiones[0].texto
    assert "denuncia informativa" in arts_mod["2"].versiones[0].texto


def test_numerales_decimales_sin_punto_final_no_se_borran_entre_si():
    """Regresión Res. SBS 3274-2017 art. 11: '11.1' y '11.2' sin punto final modificados en la misma fecha."""
    t = """
 Artículo 11. Cálculo de las tasas
 11.1 Las empresas determinan libremente las tasas compensatorias y moratorias. (*)
 (*) Párrafo modificado por el Artículo Segundo de la Resolución SBS N° 03748-2021 [H1299917], publicada el 15 diciembre 2021, cuyo texto es el siguiente:
 " 11.1 Las empresas determinan libremente las tasas dentro de los límites del BCRP."
 11.2 Las tasas compensatorias y moratorias se expresan en forma efectiva anual. (*)
 (*) Párrafo modificado por el Artículo Segundo de la Resolución SBS N° 03748-2021 [H1299917], publicada el 15 diciembre 2021, cuyo texto es el siguiente:
 "11.2 Las tasas compensatorias se expresan en forma efectiva anual."
"""
    a = _idx(t, "2017-11-01")["11"]
    assert len(a.versiones) == 2
    v = a.versiones[-1].texto
    assert "11.1 Las empresas determinan libremente las tasas dentro de los límites del BCRP." in v
    assert "11.2 Las tasas compensatorias se expresan en forma efectiva anual." in v




def test_rotulos_mal_escritos_no_esconden_articulos():
    """Regresión: DL 822 arts. 30 y 196-A, DS 002-2019-JUS arts. 19 y 36, DL 1400 art. 51 quedaban dentro del anterior."""
    t = """
 Artículo 28.- Primero
 Texto del veintiocho.
 A rtículo 29.- Segundo
 Texto del veintinueve.
 Articulo30.- Tercero
 Texto del treinta.
 Artlículo 31.- Cuarto
 Texto del treinta y uno.
 Artículo
 32.- Quinto
 Texto del treinta y dos.
 33. Venta extrajudicial del bien
 33.1 Producido el incumplimiento se puede vender.
 Artículo 34.- Sexto
 Texto del treinta y cuatro.
 Artículo 34 B.- Séptimo
 Texto del treinta y cuatro B.
"""
    a = _idx(t, "2020-01-01")
    assert sorted(a) == ["28", "29", "30", "31", "32", "33", "34", "34-b"]
    assert a["32"].versiones[0].texto == "Texto del treinta y dos."
    assert a["33"].titulo == "Venta extrajudicial del bien"


def test_articulo_propio_tras_cita_ajena_sin_cierre():
    """Regresión DL 807 arts. 22 y 23: una cita de otra ley sin comilla de cierre se tragaba los artículos siguientes."""
    t = """
 Artículo 1.- Modifíquese el Artículo 51 del Decreto Legislativo N° 716 en los términos siguientes:
 "Artículo 51.- El Indecopi se encuentra legitimado para promover procesos judiciales.
 Artículo 2.- Las disposiciones de este Título rigen los procedimientos.
 Artículo 3.- El procedimiento se inicia a pedido de parte o de oficio.
"""
    a = _idx(t, "1996-04-19")
    assert sorted(a) == ["1", "2", "3"]
    assert "51" not in a


def test_titulo_incorporado_rige_desde_su_incorporacion():
    """Regresión DL 822 arts. 208 a 218: figuraban vigentes desde 1996 y los agregó una norma de 2026."""
    nota = "(*) Título II incorporado por el Artículo 4 del Decreto Legislativo Nº 1724 [H1430940], publicado el 07 febrero 2026."
    t = f"""
 Artículo 1.- Objeto
 Texto original.
 “TÍTULO II
 EXIMENTES DE RESPONSABILIDAD
 {nota}
 Artículo 2.- Condiciones
 Texto agregado.
 Artículo 3.- Autoridad
 Texto agregado también.”
 {nota}
"""
    a = _idx(t, "1996-05-24")
    assert str(a["1"].versiones[0].desde) == "1996-05-24"
    assert [str(a[s].versiones[0].desde) for s in ("2", "3")] == ["2026-02-08", "2026-02-08"]


def test_inciso_modificado_reemplaza_y_no_se_suma():
    """Regresión Res. SBS 789-2018 y Constitución art. 2: el inciso viejo y el nuevo quedaban juntos."""
    t = """
 Artículo 2.- Derechos
 Toda persona tiene derecho:
 1. A la vida.
 2. A solicitar información con el costo que suponga el pedido. (*)
 (*) Inciso modificado por el Artículo 1 de la Ley Nº 31878 [H1], publicada el 23 septiembre 2023, cuyo texto es el siguiente:
 “2. A solicitar información sin expresión de causa”.
 3. A la libertad de conciencia.
"""
    a = _idx(t, "1993-12-31")["2"]
    assert [v.texto.count("A solicitar información") for v in a.versiones] == [1, 1]
    assert "sin expresión de causa" in a.versiones[-1].texto and "costo" not in a.versiones[-1].texto
    assert not a.versiones[-1].texto.rstrip().endswith("”")


def test_modificacion_sin_texto_no_borra_nada():
    """Regresión DL 1372 art. 3: «Literal c) modificado» sin transcripción borraba los literales siguientes."""
    t = """
 Artículo 3.- Definiciones
 a) Uno: definición primera.
 b) Dos: definición segunda. (*)
 (*) Literal b) modificado por el Artículo 2 del Decreto de Urgencia N° 025-2019 [H1], publicado el 12 diciembre 2019.
 c) Tres: definición tercera.
"""
    v = _idx(t, "2018-08-03")["3"].versiones[-1].texto
    assert "definición tercera" in v and "definición segunda" in v


def test_fe_de_erratas_no_es_una_version():
    """Regresión Ley 30424 art. 12: el recorte de la fe de erratas figuraba como texto vigente."""
    t = """
 Artículo 1.- Atenuantes
 Son circunstancias atenuantes la colaboración y la reparación del daño.
 Dado en la Casa de Gobierno, en Lima, a los veintiún días del mes de abril del año dos mil dieciséis.
 FE DE ERRATAS
 DEBE DECIR:
 “Artículo 1.- Atenuantes
 (...) la colaboración (...)”
"""
    a = _idx(t, "2018-01-01")["1"]
    assert len(a.versiones) == 1 and "reparación del daño" in a.versiones[0].texto


def test_encabezado_modificado_conserva_los_incisos_en_ambas_versiones():
    """Regresión Constitución art. 91: la versión de 2005 quedaba solo con el encabezado."""
    t = """
 Artículo 91.- No pueden ser elegidos miembros del Parlamento Nacional: (*)
 (*) Encabezado modificado por el Artículo 1 de la Ley Nº 31988 [H1], publicada el 20 marzo 2024, cuyo texto es el siguiente:
 "Artículo 91. No pueden ser elegidos miembros del Congreso de la República:"
 1. Los ministros y viceministros de Estado.
 2. Los demás casos que la Constitución prevé.
"""
    a = _idx(t, "2005-10-05")["91"]
    assert len(a.versiones) == 2
    assert all("Los demás casos" in v.texto for v in a.versiones)
    assert "Parlamento" in a.versiones[0].texto and "Congreso" in a.versiones[1].texto


def test_articulo_con_letra_no_se_traga_ni_se_mezcla():
    """Regresión Res. SBS 6523-2013: el art. 5-A incorporado quedaba dentro del 5."""
    t = """
 Artículo 5.- Contenido
 El contrato contiene la información mínima.
 "Artículo 5-A.- Orden de imputación
 El orden de imputación considera lo siguiente." (*)
 (*) Artículo incorporado por el Artículo 1 de la Resolución SBS N° 5570-2019 [H1], publicada el 28 noviembre 2019.
 Artículo 6.- Otro
 Texto del seis.
"""
    a = _idx(t, "2014-04-01")
    assert sorted(a) == ["5", "5-a", "6"]
    assert "imputación" not in a["5"].versiones[-1].texto
    assert str(a["5-a"].versiones[0].desde) == "2021-01-01"


def test_incisos_con_punto_y_guion():
    """Regresión Código Civil art. 885: con rótulos «4.-» solo quedaban dos incisos vigentes."""
    t = """
 Artículo 885.- Son inmuebles:
 1.- El suelo, el subsuelo y el sobresuelo.
 2.- El mar, los lagos y los ríos.
 4.- Las naves y aeronaves. (*)
 (*) Inciso 4 modificado por el Artículo 1 del Decreto Legislativo Nº 1400 [H1], publicado el 10 setiembre 2018, cuyo texto es el siguiente:
 "4.- Las concesiones para explotar servicios públicos."
 5.- Los derechos sobre inmuebles inscribibles en el registro.
"""
    v = _idx(t, "1984-11-14")["885"].versiones
    assert len(v) == 2 and all("El suelo" in x.texto and "Los derechos sobre inmuebles" in x.texto for x in v)
    assert "naves" not in v[1].texto and "concesiones" in v[1].texto


def test_articulo_derogado_y_vuelto_a_crear():
    """Regresión Código Civil art. 2031: derogado en 1995 y reincorporado en 1996; figuraba vigente en el intervalo."""
    t = """
 Artículo 2031.- Las resoluciones deben estar ejecutoriadas. (*)
 (*) Artículo derogado por la Séptima Disposición Final de la Ley Nº 26497 [H1], publicada el 12 julio 1995.
 "Artículo 2031.- Las resoluciones judiciales deberán estar ejecutoriadas." (*)
 (*) Artículo incorporado por el Artículo 1 de la Ley Nº 26589 [H2], publicada el 18 abril 1996.
 Artículo 2032.- Otro texto.
"""
    v = _idx(t, "1984-11-14")["2031"].versiones
    assert [(x.estado, str(x.desde)) for x in v] == [("DEROGADO", "1984-11-14"), ("VIGENTE", "1996-04-19")]
    assert str(v[0].hasta) == "1995-07-12"


def test_estilos_de_word_no_cortan_el_articulo():
    """Regresión Ley 27693 art. 3: el ruido de Word ocultaba el literal incorporado y lo que venía después."""
    t = """
 Artículo 3.- Funciones
 Son funciones de la unidad:
 a) Las listas del Consejo.
 Normal
 0
 21
 false
 false
 ES-PE
 X-NONE
 /* Style Definitions */
 table.MsoNormalTable
 {mso-style-name:"Tabla normal";
 mso-style-parent:"";
 mso-bidi-font-family:"Times New Roman";}
 "b) El registro nacional de organizaciones." (*)
 (*) Literal incorporado por el Artículo 1 del Decreto Legislativo Nº 1746 [H1], publicado el 21 noviembre 2026.
 El juez puede autorizar el acceso a los fondos.
"""
    v = _idx(t, "2002-04-13")["3"].versiones
    assert len(v) == 2 and all("El juez puede" in x.texto and "mso" not in x.texto for x in v)
    assert "registro nacional" not in v[0].texto and "registro nacional" in v[1].texto


def test_nota_sin_punto_final_no_absorbe_el_parrafo_siguiente():
    """Regresión Res. SMV 029-2014 art. 141: el párrafo tras la nota desaparecía y se perdía el literal p)."""
    t = """
 Artículo 141.- Hechos de importancia
 Califican como hechos de importancia:
 o) El acuerdo de liquidación.
 "p) Los hechos señalados en la disposición complementaria." (*)
 (*) Literal p) incorporado por el Artículo 6 de la Resolución SMV Nº 011-2026-SMV/01, publicada el 17 agosto 2026
 Los hechos señalados deben ser informados al Registro.
 La Sociedad podrá adoptar medidas adicionales.
"""
    v = _idx(t, "2015-01-01")["141"].versiones
    assert len(v) == 2 and all("deben ser informados" in x.texto for x in v)
    assert "p) Los hechos" in v[1].texto and "p) Los hechos" not in v[0].texto


@pytest.mark.parametrize(
    ("nota", "desde"),
    [
        ("de la Ley N° 27102, publicada el 06-05-99", "1999-05-07"),
        ("del Decreto Legislativo N° 1061, publicado el 28 junio 2008, disposición que rigió a partir del 1 de enero de 2009", "2009-01-01"),
        ("del Decreto Legislativo N° 1531, publicado el 19 marzo 2022, vigente el 01 de enero de 2023", "2023-01-01"),
        ("de la Ley N° 29946, publicada el 27 noviembre 2012, vigente a partir de los ciento ochenta (180) días desde su publicación", "2013-05-26"),
        ("de la Ley N° 28677, publicada el 01 marzo 2006, vigente a los noventa días de la publicación de la citada Ley", "2006-05-30"),
        ("de la Circular N° 0005-2025-BCRP, publicada el 13 marzo 2025. La citada circular entra en vigor desde el día de su publicación", "2025-03-13"),
        ("de la Ley Nº 27287, publicada el 19 junio 2000. La citada Ley entró en vigencia a partir de los 120 (ciento veinte) días siguientes desde su publicación", "2000-10-17"),
    ],
)
def test_formulas_de_entrada_en_vigencia(nota, desde):
    t = f"""
 Artículo 1.- Objeto
 Texto anterior del artículo. (*)
 (*) Artículo modificado por el Artículo 1 {nota}, cuyo texto es el siguiente:
 "Artículo 1.- Objeto
 Texto nuevo del artículo."
"""
    v = _idx(t, "1984-11-14")["1"].versiones
    assert str(v[-1].desde) == desde and "Texto nuevo" in v[-1].texto


def test_concordancia_en_dos_renglones_no_entra_en_el_texto():
    """Regresión Ley 27693 art. 3: la cola de una concordancia cerraba el artículo vigente."""
    t = """
 Artículo 3.- Funciones
 La unidad solicita informes.
 CONCORDANCIAS: D.S. N° 018-2006-JUS, Art. 25
 Ley Nº 29038 (Ley que incorpora la Unidad a la Superintendencia de Banca, Seguros y [H1]
 Administradoras Privadas de Fondos de Pensiones)
 La unidad supervisa a los sujetos obligados.
 CONOCRDANCIAS: R. SBS Nº 10440-2008, Art. 58 (Excepción del certificado)
"""
    v = _idx(t, "2002-04-13")["3"].versiones[-1].texto
    assert "Administradoras" not in v and "10440" not in v
    assert "solicita informes" in v and "supervisa a los sujetos" in v


@pytest.mark.parametrize("cola", [
    "Artículo Segundo.- Aprobar el formato de declaración jurada.",
    "Comuníquese al señor Presidente de la República para su promulgación.",
    "1 En la presente edición de Normas Legales del diario oficial “El Peruano”, dice: “34.6”.",
])
def test_la_ultima_disposicion_no_arrastra_lo_que_sigue(cola):
    t = f"""
 Artículo 8.- Vigencia
 La norma rige desde el día siguiente.
 {cola}
 Otro texto que no es del artículo.
"""
    assert _idx(t, "2024-08-02")["8"].versiones[-1].texto == "La norma rige desde el día siguiente."


def test_modificar_un_parrafo_no_borra_los_anteriores():
    """Regresión CC arts. 85, 92, 182 y 186: sin renglones en blanco se perdían los párrafos que no cambiaron."""
    t = """
 Artículo 186.- Plazo judicial
 Si no hubiese plazo para la ejecución del cargo, éste debe cumplirse en el que el juez señale.
 El procedimiento es el de menor cuantía. (*)
 (*) Último párrafo modificado por la Primera Disposición Modificatoria del Decreto Legislativo Nº 768, publicado el 04 marzo 1992, cuyo texto es el siguiente:
 " La demanda se tramita como proceso sumarísimo. "
"""
    v = _idx(t, "1984-11-14")["186"].versiones[-1].texto
    assert "éste debe cumplirse" in v and "sumarísimo" in v and "menor cuantía" not in v


def test_excepcion_temporal_no_cambia_el_articulo():
    """Regresión Ley 26702 art. 258: una excepción temporal borraba el último párrafo."""
    t = """
 Artículo 258.- Prohibición
 La empresa fiduciaria no puede contratar en beneficio propio.
 Son nulas las operaciones que contravengan esta prohibición. (*)
 (*) De conformidad con el Numeral 10.2 del Artículo 10 del Decreto de Urgencia N° 076-2020, publicado el 30 junio 2020, lo señalado implica una excepción temporal. Posteriormente, la vigencia del citado Decreto fue modificado por el Artículo 2 del Decreto de Urgencia N° 135-2020, publicado el 10 diciembre 2020.
"""
    v = _idx(t, "1996-12-10")["258"].versiones
    assert len(v) == 1 and "Son nulas" in v[0].texto


@pytest.mark.parametrize("verbo", ["eliminado", "dejado sin efecto", "suprimido", "derogado"])
def test_lo_eliminado_deja_de_regir(verbo):
    """Regresión Res. SBS 504-2021 art. 17 y Res. SBS 4977-2018: «eliminado» y «dejado sin efecto» no se reconocían."""
    t = f"""
 Artículo 17.- Autenticación
 17.1 La empresa autentica a sus usuarios.
 17.2 La empresa cuenta con herramientas de monitoreo. (*)
 (*) Párrafo 17.2 {verbo} por el Numeral 3 del Artículo Primero de la Resolución SBS N° 02840-2026, publicada el 30 noviembre 2026.
 17.3 La empresa informa a la Superintendencia.
 Artículo 18.- Otro
 Este artículo se elimina entero. (*)
 (*) Artículo {verbo} por el Artículo 2 de la Resolución SBS N° 02840-2026, publicada el 30 noviembre 2026.
"""
    arts = _idx(t, "2021-07-01")
    v = arts["17"].versiones
    assert [str(x.desde) for x in v] == ["2021-07-01", "2026-12-01"]
    assert "herramientas" in v[0].texto and "herramientas" not in v[1].texto and "17.3" in v[1].texto
    assert arts["18"].versiones[-1].estado == "DEROGADO" and str(arts["18"].versiones[-1].hasta) == "2026-11-30"


@pytest.mark.parametrize("verbo", ["añadido", "incluido", "incorporado"])
def test_lo_anadido_no_figura_en_la_version_anterior(verbo):
    """Regresión Ley 26702 art. 116: el numeral añadido en 2013 aparecía en el texto de 1996."""
    t = f"""
 Artículo 116.- Prelación
 1. Primera regla del orden.
 “2. Segunda regla del orden.” (*)
 (*) Numeral {verbo} por el Artículo 1 de la Ley N° 30052, publicada el 27 junio 2013.
"""
    v = _idx(t, "1996-12-10")["116"].versiones
    assert [str(x.desde) for x in v] == ["1996-12-10", "2013-06-28"]
    assert "Segunda regla" not in v[0].texto and "Segunda regla" in v[1].texto


def test_articulo_declarado_inconstitucional():
    """Regresión Decreto Ley 25475 art. 7: figuraba como vigente."""
    t = """
 Artículo 7.- Apología
 Será reprimido quien haga la apología. (*)
 (*) Artículo declarado inconstitucional por la Sentencia del Tribunal Constitucional Expediente N° 010-2002-AI-TC, publicado el 04-01-2003.
"""
    v = _idx(t, "1992-05-07")["7"].versiones[-1]
    assert (v.estado, str(v.hasta)) == ("INCONSTITUCIONAL", "2003-01-04")


@pytest.mark.parametrize(
    ("nota", "desde", "cotejo"),
    [
        # el reglamento lo aprobó el DS 004-2008-PCM, publicado el 18-01-2008
        ("de la Ley N° 29091, publicada el 26 septiembre 2007. La citada ley entrará en vigencia al día siguiente de la publicación del Decreto Supremo que aprueba su reglamento", "2008-01-19", False),
        # los días hábiles no se pueden contar sin los feriados
        ("de la Ley N° 32006, publicada el 24 abril 2024. La citada ley entra en vigencia a los treinta (30) días hábiles de su publicación", "2024-06-06", False),
        # dígitos separados en la fuente
        ("de la Ley N° 27102, publicada el 0 6 mayo 1999", "1999-05-07", False),
        # la nota no dice a qué título del decreto sigue: el día queda para cotejo
        ("la Sexta Disposición Complementaria Modificatoria del Decreto de Urgencia N° 013-2020, publicado el 23 enero 2020, el mismo que entrará en vigencia de forma progresiva", "2020-11-23", True),
        # es la regla general, no una duda
        ("de la Resolución SBS N° 1561-2020, publicada el 12 junio 2020. La citada resolución entra en vigencia al día siguiente de su publicación en el Diario Oficial El Peruano", "2020-06-13", False),
    ],
)
def test_vigencia_que_depende_de_otro_hecho(nota, desde, cotejo):
    por = "por" if nota.startswith("la ") else "por el Artículo 1"
    t = f"""
 Artículo 1.- Objeto
 Texto anterior del artículo que se reforma. (*)
 (*) Artículo modificado {por} {nota}, cuyo texto es el siguiente:
 "Artículo 1.- Objeto
 Texto nuevo del artículo que se reforma."
"""
    v = _idx(t, "1984-11-14")["1"].versiones[-1]
    assert (str(v.desde), v.requiere_cotejo) == (desde, cotejo)


def test_el_texto_nuevo_no_hace_dudar_de_la_fecha():
    """Regresión Res. SBS 0480-2019: «entra en vigencia» dentro del texto sustituto se tomaba como vigencia de la reforma."""
    from iusgraph.consolidacion import _info_nota

    i = _info_nota('Segundo párrafo sustituido por el Artículo 2 de la Resolución SBS N° 00458-2025, publicada el 11 febrero 2025, cuyo texto es el '
                   'siguiente: "Las Coopac que al 8 de febrero, fecha en la que entra en vigencia la Ley, cuenten con inscripción."')
    assert str(i["fecha"]) == "2025-02-12" and not i["fecha_incierta"]


def test_articulo_y_titulo_que_quedaron_derogados():
    """Regresión DL 1106 arts. 12 a 17 y DL 1033 Título VI: «El presente Artículo quedó derogado por…» no se reconocía."""
    t = """
 TÍTULO V
 DE LAS SALAS
 Artículo 44.- Secretarías
 Las secretarías apoyan a las salas.
 TÍTULO VI
 DE LOS ÓRGANOS DE LÍNEA (*)
 (*) El presente Título quedó derogado por el inciso 4 de la Única Disposición Complementaria Derogatoria de la Ley N° 30224, publicada el 11 julio 2014, con vigencia luego de concluído el plazo de doscientos setenta dias calendario de la vigencia de citada Ley.
 CAPÍTULO I
 DEL SERVICIO
 Artículo 45.- Del Servicio
 El Servicio es el ente rector.
 Artículo 46.- Del Jefe
 El Jefe conduce el Servicio.
 TÍTULO VII
 DE LA ADMINISTRACIÓN
 Artículo 47.- Gerencia
 La Gerencia administra.

 El Gerente rinde cuentas. (*)
 (*) El presente Artículo quedó derogado por el Numeral 2 de la Única Disposición Complementaria Derogatoria de la Ley Nº 30077, publicada el 20 agosto 2013, el mismo que entró en vigencia el 1 de julio de 2014.
 Artículo 48.- Recursos
 Son recursos los que fija la ley.
"""
    arts = _idx(t, "2008-06-26")
    fin = {s: (a.versiones[-1].estado, str(a.versiones[-1].hasta), len(a.versiones)) for s, a in arts.items()}
    assert fin["45"] == fin["46"] == ("DEROGADO", "2015-04-07", 1)
    assert fin["47"] == ("DEROGADO", "2014-06-30", 1)
    assert fin["44"] == fin["48"] == ("VIGENTE", "None", 1)


def test_parrafo_incorporado_sin_llamada_al_final():
    """Regresión LMV art. 215 y DL 1256 art. 27: el texto añadido figuraba desde la norma original."""
    t = """
 Artículo 215.- Registro
 Quien aparezca inscrito es titular legítimo.
 "La información del registro prevalece."
 (*) Párrafo incorporado por el Artículo 58 de la Ley Nº 27649, publicada el 23 enero 2002.
 Lo dispuesto se aplica a los participantes.
"""
    v = _idx(t, "1996-12-09")["215"].versiones
    assert [str(x.desde) for x in v] == ["1996-12-09", "2002-03-24"]
    assert "prevalece" not in v[0].texto and "prevalece" in v[1].texto and all("participantes" in x.texto for x in v)


def test_titulo_incorporado_con_la_nota_solo_al_final():
    """Regresión LMV arts. 354 a 360: la nota de cada título va al final y fechaba los artículos del título siguiente."""
    t = """
 Artículo 1.- Alcance
 Texto original.
 “Título II: De las Empresas Proveedoras de Precios
 Artículo 2.- Empresas
 Texto añadido.
 (*) Título incorporado por el Artículo 2 del Decreto Legislativo N° 1061, publicado el 28 junio 2008, disposición que rige a partir del 1 de enero de 2009.
 “Título III: Las medidas cautelares
 Artículo 3.- Intervención
 Texto añadido.
 (*) Título incorporado por el Artículo 2 del Decreto Legislativo N° 1061, publicado el 28 junio 2008.
"""
    ix = _idx(t, "1996-12-06")
    assert {n: str(ix[n].versiones[0].desde) for n in "123"} == {"1": "1996-12-06", "2": "2009-01-01", "3": "2008-06-29"}


def test_disposicion_incorporada_no_existe_antes():
    """Regresión Res. SMV 045-2021: la «Única Disposición Complementaria Final» de 2025 figuraba desde 2021."""
    t = """
 Artículo 1.- Objeto
 El objeto es regular.
 "DISPOSICIONES COMPLEMENTARIAS FINALES
 Única.- Representante
 La sociedad puede actuar como representante de los obligacionistas." (*)
 (*) Única Disposición Complementaria Final incorporada por el Artículo 1 de la Resolución SMV Nº 019-2025-SMV/01, publicada el 14 noviembre 2025.
"""
    v = _idx(t, "2021-05-21")["dcf-u"].versiones
    assert [str(x.desde) for x in v] == ["2025-11-15"]


def test_renglon_cortado_a_mitad_de_la_frase():
    t = """
 Artículo 134.- Disolución
 El presidente está facultado para disolver la Cámara de
 Diputados si ésta ha censurado a dos Consejos de
 Ministros. Los casos son:
 a) El primero de
 B) y el segundo.
"""
    v = _idx(t, "1993-12-31")["134"].versiones[-1].texto
    assert "la Cámara de Diputados si ésta ha censurado a dos Consejos de Ministros. Los casos son:" in v
    assert "\nB) y" in v


def test_disposiciones_complementarias_a_secas_no_se_pegan_al_ultimo_articulo():
    t = """
Artículo 1.- Objeto
La presente ley crea la entidad y fija sus funciones.

Artículo 2.- Régimen laboral
Los trabajadores están sujetos al régimen de la actividad privada.

VI. DISPOSICIONES COMPLEMENTARIAS

PRIMERA.- Presupuesto
La entidad se sujeta al régimen presupuestario de los reguladores.

SEGUNDA.- Archivo
Los expedientes concluidos se archivan a los cinco años.
"""
    arts = _idx(t, "2008-08-24")
    assert "reguladores" not in arts["2"].versiones[-1].texto
    assert "reguladores" in arts["dc-1"].versiones[-1].texto and "cinco años" in arts["dc-2"].versiones[-1].texto


def test_fechas_leidas_en_la_clausula_de_la_norma_que_reforma():
    from iusgraph.consolidacion import _vigencia_declarada

    casos = {
        "Artículo sustituido por el Artículo 14 de la Ley Nº 27649 , publicada el 23 enero 2002": "2002-03-24",
        "Artículo modificado por el Artículo 1 de la Resolución de Superintendencia Nacional de los Registros Públicos "
        "Nº 00272-2026-SUNARP/SN , publicado el 25 noviembre 2026": "2027-01-01",
        "Artículo modificado por la Primera Disposición Modificatoria del Texto Único Ordenado del Código Procesal Civil, "
        "aprobado por la Resolución Ministerial Nº 010-93-JUS , publicada el 22 abril 1993": "1993-07-28",
        "Artículo derogado por la Única Disposición Complementaria Derogatoria del Decreto Legislativo N° 1212 , publicado "
        "el 24 septiembre 2015 , a partir de la entrada en vigencia del artículo 6 del citado Decreto.": "2017-06-29",
    }
    for nota, fecha in casos.items():
        assert str(_vigencia_declarada(nota)[0]) == fecha


def test_reforma_que_la_fuente_anuncia_sin_copiar_el_texto():
    import importlib.util
    from pathlib import Path

    ruta = Path(__file__).resolve().parent.parent / "scripts" / "build_full_hf_corpus.py"
    espec = importlib.util.spec_from_file_location("build_full_hf_corpus", ruta)
    modulo = importlib.util.module_from_spec(espec)
    espec.loader.exec_module(modulo)
    arts = consolidar("Artículo 1.- Pruebas\nLas pruebas las paga quien las ofrece. Los costos se reparten.\n", date(2024, 10, 13))
    reforma = ("1", "2026-02-13", "Decreto Legislativo N° 1728", [(" Los costos se reparten.", "")], "Consta en la ley que el TUO recoge.")
    modulo._aplicar_reformas_anunciadas([reforma], arts)
    antes, despues = arts[0].versiones
    assert antes.hasta == date(2026, 2, 12) and antes.estado == "SUSTITUIDO" and "Los costos" in antes.texto
    assert despues.desde == date(2026, 2, 13) and despues.texto.endswith("quien las ofrece.")
    with pytest.raises(ValueError):  # si la fuente ya trae la reforma, no se aplica dos veces
        modulo._aplicar_reformas_anunciadas([reforma], arts)


def test_una_frase_que_menciona_las_disposiciones_no_abre_seccion():
    arts = _idx("Artículo 1.- Objeto\nLos porcentajes de la Tercera y Décima Primera\nDisposiciones Complementarias Transitorias correspondientes a diciembre rigen desde enero.\n\n"
                "Artículo 2.- Alcance\nSe aplica a todos.\n\nDISPOSICIONES COMPLEMENTARIAS FINALES\nPrimera.- Vigencia\nRige mañana.")
    assert "Disposiciones Complementarias Transitorias correspondientes a diciembre rigen desde enero." in arts["1"].versiones[-1].texto
    assert set(arts) == {"1", "2", "dcf-1"}


def test_la_procedencia_que_anota_el_tuo_no_es_texto_del_articulo():
    from iusgraph.consolidacion import _limpiar

    for nota in ("(Artículo 27 según el texto original del Decreto Legislativo Nº 1034)",
                 "(El texto del artículo 73 del Texto Único Ordenado de la Ley General de Cooperativas fue modificado según el artículo 2 de la Ley Nº 30822)"):
        assert _limpiar(["La Comisión resuelve en diez días.", "", nota]) == "La Comisión resuelve en diez días."
    propio = "(El texto del contrato se publica en el portal.)"
    assert _limpiar(["La Comisión resuelve en diez días.", "", propio]).endswith(propio)


def test_palabras_anuladas_que_la_fuente_conserva_quedan_avisadas():
    texto = """Artículo 1.- Penas

    Las penas se cumplirán en un centro de reclusión, con aislamiento celular. (*)

    (*) Frases declaradas inconstitucionales por la Sentencia del Tribunal Constitucional Expediente N° 010-2002-AI-TC, publicado el 04-01-2003.

    Artículo 2.- Visitas

    Los sentenciados tendrán derecho a una visita semanal de sus familiares.
    """
    arts = {a.slug: a for a in consolidar(texto.replace("\n    ", "\n"), date(1992, 5, 7))}
    assert arts["1"].versiones[-1].requiere_cotejo and "Frases declaradas inconstitucionales" in arts["1"].versiones[-1].nota_vigencia
    assert not arts["2"].versiones[-1].requiere_cotejo


def _con_norma(texto: str, norma: str, vig: str = "2009-03-17"):
    return {a.slug: a for a in consolidar(texto, date.fromisoformat(vig), norma=norma)}


def test_la_fecha_puede_ser_distinta_para_cada_articulo_que_cambia_una_ley():
    """El DL 1433 rige por partes: la nota no lo dice y la cláusula sí."""
    nota = ("(*) Artículo modificado por el Artículo 3 del Decreto Legislativo N° 1433, publicado el 16 septiembre 2018, cuyo texto es el siguiente:\n"
            "“Artículo {n}.- Asunto\nTexto nuevo del artículo {n}.”\n")
    texto = "".join(f"Artículo {n}.- Asunto\nTexto anterior del artículo {n}. (*)\n" + nota.format(n=n) for n in (61, 131, 140))
    arts = _con_norma(texto, "pe/dl/1053")
    assert [str(v.desde) for v in arts["61"].versiones] == ["2009-03-17", "2019-12-09"]
    assert "DS 367-2019-EF" in arts["61"].versiones[-1].nota_vigencia
    assert [str(v.desde) for v in arts["131"].versiones] == ["2009-03-17", "2018-09-17"]
    # el inciso a) del artículo 140 espera un decreto que no consta: sigue el texto anterior, con aviso
    assert [str(v.desde) for v in arts["140"].versiones] == ["2009-03-17"] and "no mostramos como vigente" in arts["140"].versiones[0].nota_vigencia
    # sin saber qué norma es, la misma nota se lee como siempre
    assert str(_con_norma(texto, "")["61"].versiones[-1].desde) == "2018-09-17"


def test_sin_fecha_comprobada_la_version_queda_por_cotejar():
    texto = ("Artículo 71.- Retención\nTexto anterior. (*)\n(*) Artículo modificado por el Artículo 6 de la Ley Nº 29757, publicada el 21 julio 2011, cuyo texto es el siguiente:\n"
             "“Artículo 71.- Retención\nTexto nuevo.”\n")
    v = _con_norma(texto, "pe/ds/179-2004-ef", "2004-12-09")["71"].versiones[-1]
    assert str(v.desde) == "2011-07-22" and v.requiere_cotejo and v.nota_vigencia.startswith("Fecha por comprobar:")


def test_el_encabezado_con_un_punto_de_mas_abre_su_propio_articulo():
    arts = _con_norma("Artículo 149.- Base\nUno.\n\nArtículo. 150.- Exigibilidad\nDos.\n", "pe/dl/1053")
    assert set(arts) == {"149", "150"} and "Dos" not in arts["149"].versiones[0].texto


def test_una_seccion_sustituida_llega_hasta_la_comilla_que_la_cierra():
    """Ley General de Aduanas, sección cuarta: el texto nuevo de los artículos del segundo título se perdía."""
    texto = ("SECCIÓN CUARTA\nTÍTULO I\nArtículo 100.- A\nViejo cien.\nTÍTULO II\nArtículo 106.- B\nViejo ciento seis.\n"
             "(*) Sección Cuarta modificada por el Artículo 1 de la Ley N° 30001, publicada el 14 marzo 2013, cuyo texto es el siguiente:\n"
             "“SECCIÓN CUARTA\nTÍTULO I\nArtículo 100.- A\nNuevo cien.\nTÍTULO II\nArtículo 106.- B\nNuevo ciento seis. ”\n"
             "Artículo 111.- C\nCiento once.\n")
    arts = _con_norma(texto, "")
    assert [str(v.desde) for v in arts["106"].versiones] == ["2009-03-17", "2013-03-15"] and "Nuevo ciento seis" in arts["106"].versiones[-1].texto
    assert [str(v.desde) for v in arts["111"].versiones] == ["2009-03-17"]


def test_un_articulo_con_plazo_deja_de_regir_cuando_vence():
    texto = ("Artículo 8.- Incompatibilidad\nOcho.\n“Artículo 8-A.- Inafectación de las gratificaciones\nNo se encuentran afectas.” (1)\n"
             "(1) Artículo incorporado por el Artículo 1 de la Ley Nº 29351, publicada el 01 mayo 2009. La citada Ley entra en vigencia el día siguiente "
             "de su publicación en el Diario Oficial El Peruano y rige hasta el 31 de diciembre de 2010, conforme a su Artículo 4.\n")
    v = _con_norma(texto, "pe/ley/27735", "2002-05-29")["8-a"].versiones[-1]
    assert (str(v.desde), str(v.hasta), v.estado) == ("2009-05-02", "2014-12-31", "DEROGADO") and "Ley 30334" in v.nota_vigencia


def test_el_nombre_del_capitulo_no_es_el_titulo_del_articulo():
    arts = _con_norma("Artículo 300.- Uso\nTrescientos.\n\nCAPÍTULO II\nCondiciones especiales de compra\n\nArtículo 301.- Negociación con una sola oferta\nSe negocia.\n", "")
    assert arts["301"].titulo == "Negociación con una sola oferta" and arts["301"].ruta_estructural[-1]["rotulo"] == "Condiciones especiales de compra"
    assert "Condiciones" not in arts["300"].versiones[0].texto


def test_el_rotulo_de_un_capitulo_incorporado_no_es_texto_del_articulo_anterior():
    """Ley General de Aduanas: el capítulo nuevo repite el número 46, que la ley ya tenía."""
    texto = ("CAPÍTULO VIII\nCertificado\nArtículo 46.- Certificación\nSe certifica.\n\n\" CAPITULO IX\nDe los administradores de los puertos (*)\n\n"
             "(*) Capítulo IX incorporado por el Artículo 2 del Decreto Legislativo N° 1330, publicado el 06 enero 2017.\n"
             "Artículo 46.- Administradores\nDeben cooperar.”\nArtículo 47.- Otros\nOtros.\n")
    v = _con_norma(texto, "")["46"].versiones[0]
    assert v.texto.strip() == "Se certifica." and str(v.desde) == "2009-03-17" and not v.origen


def test_una_disposicion_final_sin_ordinal_es_la_unica():
    arts = _con_norma("Artículo 1.- Objeto\nUno.\n\nDISPOSICIÓN FINAL\n\nDerógase la Ley Nº 8433.\n", "")
    assert "Derógase" in arts["df-u"].versiones[0].texto and "Derógase" not in arts["1"].versiones[0].texto


def test_el_encabezado_con_guion_y_punto_abre_el_articulo_con_letra():
    arts = _con_norma("Artículo 123.- Definición\nSon nulos.\n\nArtículo 123-.A.- Nulidad de escrituras\nSon nulas.\n", "")
    assert arts["123"].titulo == "Definición" and arts["123-a"].titulo == "Nulidad de escrituras"


def test_la_base_legal_que_anota_el_tuo_no_es_texto_del_articulo():
    texto = "Artículo 9.- Bono\nEl bono se paga.\n\nBase legal:\nTexto original (Artículo 10)\n\nArtículo 10.- Aporte\nDiez.\n"
    assert _con_norma(texto, "")["9"].versiones[0].texto.strip() == "El bono se paga."


def test_el_epigrafe_precisado_no_queda_dentro_del_texto_anterior():
    """Decreto Legislativo 1278, art. 17: el nombre que puso la reforma de 2018 aparecía repetido en la versión de 2017."""
    texto = ("Artículo 1.- Servicio de Certificación (SENACE) (*)\\n"
             "(*) Epígrafe precisado por el Artículo 56 del Decreto Legislativo N° 1451, publicado el 16 septiembre 2018, cuyo texto es el siguiente:\\n"
             "“ Artículo 1.- Servicio Nacional de Certificación (SENACE)”\\n\\nEl SENACE evalúa los estudios.\\n\\nArtículo 2.- Otro\\nTexto.").replace("\\n", "\n")
    art = next(a for a in consolidar(texto, date(2017, 12, 22)) if a.numero == "1")
    assert art.titulo == "Servicio Nacional de Certificación (SENACE)"
    assert [(v.titulo, v.texto) for v in art.versiones][0] == ("Servicio de Certificación (SENACE)", "El SENACE evalúa los estudios.")
    assert {v.texto for v in art.versiones} == {"El SENACE evalúa los estudios."}


def test_la_ley_31801_rige_desde_que_se_publico_su_reglamento():
    texto = ("Artículo 27.- Finalidad\nTexto anterior. (*)\n(*) Artículo modificado por la Única Disposición Complementaria Modificatoria de la Ley Nº 31801, "
             "publicada el 24 junio 2023. La citada ley entra en vigencia al día siguiente de la publicación de su reglamento, cuyo texto es el siguiente:\n"
             "“Artículo 27. Finalidad\nTexto nuevo.”\nArtículo 28.- Otro\nTexto.")
    antes, despues = next(a for a in consolidar(texto, date(2009, 4, 1), norma="pe/ley/29338") if a.numero == "27").versiones
    assert (antes.hasta, despues.desde) == (date(2024, 6, 26), date(2024, 6, 27))


def test_disposiciones_con_nombre_y_articulo_romano_con_letra() -> None:
    """Ley 26859: «Decimotercera Disposición Transitoria» va sola en su renglón. DL 1350: el Artículo II-A pisaba al II."""
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location("corpus_pe", Path(__file__).parents[1] / "scripts" / "build_full_hf_corpus.py")
    corpus = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(corpus)
    _disposiciones_con_nombre = corpus._disposiciones_con_nombre

    texto = """LEY DE PRUEBA

Artículo II.- Soberanía
El Estado ejerce soberanía.

“ Artículo II-A.- Seguridad
El Estado garantiza el orden interno.” (*)
(*) Artículo incorporado por el Artículo 4 del Decreto Legislativo N° 1582, publicado el 14 noviembre 2023.

Artículo 1.- Objeto
La ley regula las elecciones.

DISPOSICIONES TRANSITORIAS Y FINALES

Primera Disposición Transitoria
Hay tantas mesas como libros.

"Decimotercera Disposición Transitoria
El voto es por mesas.” (*)
(*) Disposición incorporada por el Artículo 1 de la Ley N° 31357, publicada el 31 octubre 2021.

Primera Disposición Final
Se derogan las normas que se opongan.
"""
    arts = {a.slug: a for a in consolidar(_disposiciones_con_nombre(texto), date(1997, 10, 2))}
    assert list(arts) == ["ii", "ii-a", "1", "dt-1", "dt-13", "df-1"]
    assert arts["ii"].versiones[-1].texto == "El Estado ejerce soberanía." and arts["ii-a"].versiones[0].desde == date(2023, 11, 15)
    assert arts["1"].versiones[-1].texto == "La ley regula las elecciones." and arts["dt-13"].versiones[0].desde == date(2021, 11, 1)
