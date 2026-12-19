"""Regresión bitemporal del consolidador SPIJ (formatos reales observados en el Código Civil, la LGS y la Ley 26702)."""

from datetime import date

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
        (date(2021, 12, 16), date(2027, 6, 27), "VIGENTE"),
        (date(2027, 6, 28), None, "VIGENTE"),
    ]
    t30 = t.replace("a los trescientos sesenta días (360) de su publicación", "a los treinta (30) días siguientes de su publicación")
    assert _idx(t30, "2021-12-16")["41-a"].versiones[-1].desde == date(2026, 8, 2)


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
    assert arts["190"].versiones[-1].hasta == date(2002, 1, 23)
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


