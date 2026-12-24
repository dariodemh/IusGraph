"""Golden set del extractor intra-norma (docs/ARQUITECTURA_V0.3.md §2.3). Cada test es un caso borde real."""

from iusgraph.intra import extraer_relaciones
from iusgraph.models import hash_contenido, separar_notas_editoriales

N = "pe/ley/90001"


def art(num: str, texto: str, desde: str = "2020-01-01", norma: str = N, **kw):
    return {
        "id": f"{norma}/art/{num}@{desde}",
        "norma_id": norma,
        "numero_articulo": num,
        "vigente_desde": desde,
        "vigente_hasta": kw.pop("hasta", None),
        "jurisdiccion": norma.split("/", 1)[0],
        "contenido_md": texto,
        **kw,
    }


def run(arts, normas=(N,), manuales=(), supresiones=()):
    return extraer_relaciones(arts, list(normas), list(manuales), list(supresiones))


def edges(res):
    return {(a["origen_id"].split("/art/")[1], a["destino_id"].split("/art/")[1], a["tipo"]) for a in res["aristas"]}


def test_remision_absoluta_y_fragmento():
    r = run([
        art("1", "Artículo 1.- Objeto\nRegula lo previsto en el numeral 2 del artículo 3."),
        art("3", "Artículo 3.- Reglas\n1. Uno.\n2. Dos."),
    ])
    (a,) = r["aristas"]
    assert (a["tipo"], a["fuerza"], a["destino_fragmento"]) == ("REMITE_A", "referencial", "numeral 2")
    assert a["alcance"] == "intra_norma" and a["nivel_confianza"] == "parser" and a["derivada"]
    assert "artículo 3" in a["ancla_texto"]


def test_sin_perjuicio_no_es_excepcion():
    r = run([
        art("1", "Artículo 1.- La entidad sanciona, sin perjuicio de lo dispuesto en el artículo 2."),
        art("2", "Artículo 2.- Regla especial."),
    ])
    assert edges(r) == {("1@2020-01-01", "2@2020-01-01", "REMITE_A")}
    assert r["aristas"][0]["fuerza"] == "referencial"


def test_salvo_lo_dispuesto_invierte_direccion():
    # "art. 10 … salvo lo dispuesto en el art. 12"  =>  12 EXCEPCIONA 10 (ancla en destino)
    r = run([
        art("10", "Artículo 10.- Plazo\nEl plazo es de 30 días, salvo lo dispuesto en el artículo 12."),
        art("12", "Artículo 12.- Plazo especial\nEn materia tributaria el plazo es de 10 días."),
    ])
    (a,) = r["aristas"]
    assert (a["origen_id"].split("/art/")[1], a["destino_id"].split("/art/")[1]) == ("12@2020-01-01", "10@2020-01-01")
    assert (a["tipo"], a["ancla_en"]) == ("EXCEPCIONA", "destino")


def test_no_es_de_aplicacion_excepciona_desde_origen():
    r = run([
        art("5", "Artículo 5.- No es de aplicación lo dispuesto en el artículo 4 a las empresas públicas."),
        art("4", "Artículo 4.- Regla general."),
    ])
    assert edges(r) == {("5@2020-01-01", "4@2020-01-01", "EXCEPCIONA")}


def test_salvo_los_articulos_queda_para_el_agente():
    # Excluye artículos del alcance; NO es "salvo lo dispuesto en". El parser no clasifica: tarea para el agente.
    r = run([
        art("20", "Artículo 20.- Derógase la Ley anterior, salvo los artículos 21 y 22."),
        art("21", "Artículo 21.- a"),
        art("22", "Artículo 22.- b"),
    ])
    assert {a["tipo"] for a in r["aristas"]} == {"REMITE_A"}
    assert all(a["requiere_clasificacion"] for a in r["aristas"])


def test_rango_expandido_por_orden_del_documento():
    r = run([art("1", "Artículo 1.- Se aplica lo dispuesto en los artículos 2 al 4.")] + [art(str(i), f"Artículo {i}.- x") for i in (2, 3, 4)])
    assert {d for _, d, _ in edges(r)} == {"2@2020-01-01", "3@2020-01-01", "4@2020-01-01"}


def test_deixis_articulo_anterior_y_vecino_no_contiguo():
    r = run([
        art("7", "Artículo 7.- Base."),
        art("8", "Artículo 8.- Para efectos del artículo anterior, se considera…"),
        art("15", "Artículo 15.- Conforme al artículo anterior…"),  # 14 no ingestado: no debe saltar al 8
    ])
    assert edges(r) == {("8@2020-01-01", "7@2020-01-01", "REMITE_A")}
    assert any(x["motivo"] == "deixis_sin_vecino_ingestado" for x in r["no_resueltas"])


def test_resolucion_contra_numeracion_de_la_version_origen():
    # TUO 2019: 247.2 remite al 248; TUO 2026: 229.2 remite al 230 (misma disposición, numeración distinta).
    L = "pe/ley/27444"
    arts = [
        art("247", "247.2 … los principios de la potestad sancionadora administrativa a que se refiere el artículo 248", "2019-01-25", L, hasta="2026-04-30"),
        art("248", "Artículo 248.- Principios", "2019-01-25", L, hasta="2026-04-30"),
        art("229", "229.2 … los principios de la potestad sancionadora administrativa a que se refiere el artículo 230", "2026-05-01", L),
        art("230", "Artículo 230.- Principios", "2026-05-01", L),
    ]
    assert edges(run(arts, normas=(L,))) == {
        ("247@2019-01-25", "248@2019-01-25", "REMITE_A"),
        ("229@2026-05-01", "230@2026-05-01", "REMITE_A"),
    }


def test_referencia_externa_no_es_intra():
    r = run(
        [art("1", "Artículo 1.- Conforme al artículo 5 de la Ley Nº 26702 y al artículo 230 de la Ley 27444.")],
        normas=(N, "pe/ley/26702", "pe/ley/27444"),
    )
    assert r["aristas"] == []
    assert {x["motivo"] for x in r["no_resueltas"]} == {"articulo_no_ingestado"}
    assert {x["norma_destino_id"] for x in r["no_resueltas"]} == {"pe/ley/26702", "pe/ley/27444"}


def test_titulo_preliminar_de_otra_ley():
    r = run(
        [art("2", "Entidad pública. Entidad comprendida en el artículo I del Título Preliminar de la Ley 27444.")],
        normas=(N, "pe/ley/27444"),
    )
    assert r["aristas"] == [] and r["no_resueltas"][0]["norma_destino_id"] == "pe/ley/27444"


def test_alias_la_ley_en_reglamento():
    R = "pe/ds/016-2024-jus"
    arts = [
        art("1", "Artículo 1.- Definiciones\nPara efectos del presente Reglamento se entiende por:\n1. Ley: Ley Nº 29733, Ley de Protección de Datos Personales.", "2025-03-30", R),
        art("5", "Artículo 5.- Conforme al artículo 2 de la Ley, el titular…", "2025-03-30", R),
        art("2", "Artículo 2.- Definiciones de la ley.", "2011-07-04", "pe/ley/29733"),
    ]
    r = run(arts, normas=(R, "pe/ley/29733"))
    (a,) = r["aristas"]
    assert a["destino_id"] == "pe/ley/29733/art/2@2011-07-04" and a["alcance"] == "inter_norma"
    assert any(d["termino_normalizado"] == "ley" and d["alias_destino_id"] == "pe/ley/29733" for d in r["definiciones"])


def test_bloque_citado_de_modificatoria_no_genera_referencias_propias():
    texto = (
        "Artículo 3.- Modificación\nModifícase el artículo 5 de la Ley Nº 26702, conforme al texto siguiente:\n"
        "“Artículo 5.- Las empresas se rigen conforme al artículo 4.”"
    )
    r = run([art("3", texto), art("4", "Artículo 4.- x")], normas=(N, "pe/ley/26702"))
    assert not any(a["destino_id"].endswith("/art/4@2020-01-01") for a in r["aristas"])


def test_notas_editoriales_spij_no_son_texto_normativo():
    texto = "Artículo 9.- Regla\nTexto normativo. (Texto según el artículo 2 de la Ley Nº 30000)\nCONCORDANCIAS: D.S. N° 001-2020"
    normativo, notas = separar_notas_editoriales(texto)
    assert "Texto según" not in normativo and len(notas) == 2
    assert run([art("9", texto), art("2", "x")])["aristas"] == []
    assert hash_contenido(texto) == hash_contenido("Artículo 9.- Regla\nTexto normativo.")


def test_disposicion_complementaria_suspende_articulo():
    r = run([
        art("dcf-primera", "Primera.- Suspéndase hasta el 31 de diciembre de 2027 lo dispuesto en el artículo 6.", titulo_articulo="Disposición complementaria final"),
        art("6", "Artículo 6.- Obligación."),
    ])
    (a,) = r["aristas"]
    assert (a["tipo"], a["subtipo"]) == ("MODULA_APLICACION", "suspende")


def test_estructura_no_modelada_queda_como_vacio():
    r = run([art("229", "Las disposiciones del presente Capítulo disciplinan la facultad sancionadora.")])
    assert r["aristas"] == [] and r["no_resueltas"][0]["motivo"] == "estructura_no_modelada"


def test_supresion_humana_y_arista_manual_ganan_sobre_el_parser():
    arts = [art("1", "Artículo 1.- Conforme al artículo 2."), art("2", "x")]
    (a,) = run(arts)["aristas"]
    assert run(arts, supresiones=[{"id": a["id"], "estado": "suprimida"}])["aristas"] == []
    manual = {"origen_id": a["origen_id"], "destino_id": a["destino_id"], "tipo": "REMITE_A"}
    assert run(arts, manuales=[manual])["aristas"] == []


def test_colombia_numeracion_decimal_es_articulo():
    C = "co/decreto/2555-2010"
    r = run(
        [art("2-31-1-1-1", "Artículo 2.31.1.1.1 Conforme al artículo 2.31.1.1.2 del presente decreto.", "2010-07-15", C),
         art("2-31-1-1-2", "x", "2010-07-15", C)],
        normas=(C,),
    )
    assert edges(r) == {("2-31-1-1-1@2010-07-15", "2-31-1-1-2@2010-07-15", "REMITE_A")}


def test_id_determinista_estable():
    arts = [art("1", "Artículo 1.- Conforme al artículo 2."), art("2", "x")]
    assert run(arts)["aristas"][0]["id"] == run(list(reversed(arts)))["aristas"][0]["id"]


def test_disposicion_complementaria_usa_slug_numerico_y_transitorio_no_autocita():
    arts = [
        art("1", "Artículo 1.- Conforme a la Primera Disposición Complementaria Final."),
        art("dcf-1", "Primera Disposición Complementaria Final.- Vigencia."),
        art("1-transitorio", "Artículo 1 transitorio.- Regla transitoria sin remisión al artículo 1."),
    ]
    r = run(arts)
    assert ("1@2020-01-01", "dcf-1@2020-01-01", "REMITE_A") in edges(r)
    assert not any(a["origen_id"].endswith("/art/1-transitorio@2020-01-01") and a["destino_id"].endswith("/art/1@2020-01-01") and a["ancla_texto"] == "Artículo 1" for a in r["aristas"])


def test_colombia_resuelve_eosf_con_subdivision_post_articulo():
    D = "co/decreto/2555-2010"
    E = "co/dl/663-1993"
    arts = [
        art("2-17-1-1-3", "Artículo 2.17.1.1.3 Además de los objetivos establecidos en el artículo 325 numeral 1 del Estatuto Orgánico del Sistema Financiero.", "2010-07-15", D),
        art("325", "Artículo 325.- Naturaleza y objetivos.", "1993-04-05", E),
    ]
    r = run(arts, normas=(D, E))
    assert any(a["origen_id"].startswith(D) and a["destino_id"] == f"{E}/art/325@1993-04-05" for a in r["aristas"])


def test_remision_a_articulo_del_que_solo_se_tiene_la_redaccion_posterior():
    # La Ley 964 (2005) remite al art. 53 del EOSF, del que la fuente solo trae el texto de 2013: la remisión sigue viva
    r = run([
        art("22", "Artículo 22.- Se aplicará lo previsto por el artículo 53.", desde="2005-07-08"),
        art("53", "Artículo 53.- Procedimiento.", desde="2013-07-15"),
    ])
    assert edges(r) == {("22@2005-07-08", "53@2013-07-15", "REMITE_A")}
    # si quien remite dejó de regir antes, no
    r = run([
        art("22", "Artículo 22.- Se aplicará lo previsto por el artículo 53.", desde="2005-07-08", hasta="2010-01-01"),
        art("53", "Artículo 53.- Procedimiento.", desde="2013-07-15"),
    ])
    assert not r["aristas"] and r["no_resueltas"][0]["motivo"] == "sin_version_en_fecha"


def test_ordinal_con_letra_en_la_remision():
    C = "co/ley/1778-2016"
    r = run([
        art("2", "Artículo 2o. Responsabilidad administrativa.", "2016-02-02", C),
        art("3", "Artículo 3o. Definiciones.", "2016-02-02", C),
        art("4", "Artículo 4o. Lo previsto en el artículo 2o de la presente ley y en el artículo 3o. de esta Ley no depende de otro proceso.", "2016-02-02", C),
        art("5", "Artículo 5o. Modifíquese el numeral 1 del artículo 2o. de la Ley 80 de 1993. Se aplican los artículos 2 o 3 de esta ley.", "2016-02-02", C),
        art("6", "Artículo 6o. Se aplicará lo dispuesto en el artículo 3o. de la Ley 80 de 1993.", "2016-02-02", C),
    ], normas=(C,))
    e = {(o.split("@")[0], d.split("@")[0]) for o, d, _ in edges(r)}
    assert {("4", "2"), ("4", "3"), ("5", "2"), ("5", "3")} <= e
    assert not any(o == "6" for o, _ in e)  # el artículo 3 es de otra ley


def test_articulo_anterior_que_solo_se_tiene_en_redaccion_posterior():
    r = run([
        art("30", "Artículo 30.- x", desde="2006-12-27"),
        art("31", "Artículo 31.- Acuerdo.", desde="2010-12-29"),
        art("31-a", "Artículo 31-A.- Añadido.", desde="2020-01-01"),
        art("32", "Artículo 32.- Además de la mayoría exigida por el artículo anterior, se requiere otra.", desde="2006-12-27"),
    ])
    assert edges(r) == {("32@2006-12-27", "31@2010-12-29", "REMITE_A")}  # el 31-A se añadió después


def test_rango_con_un_extremo_que_solo_se_tiene_en_redaccion_posterior():
    d = "co/decreto/90002"
    r = run([art("1", "Artículo 1.- Se aplica lo dispuesto en los artículos 2.1.1 a 2.1.4.", "2020-09-14", d)]
            + [art("2-1-1", "x", "2022-12-30", d)] + [art(f"2-1-{i}", "x", "2010-07-15", d) for i in (2, 3, 4)], normas=(d,))
    assert {x.split("@")[0] for _, x, _ in edges(r)} == {"2-1-1", "2-1-2", "2-1-3", "2-1-4"}


def test_dicho_reglamento_es_el_nombrado_antes_y_no_el_propio():
    es, rgpd = "es/ley/90001", "ue/reg/2016-679"
    base = [art(n, f"Artículo {n}.- Regla\nTexto.", norma=x) for x in (es, rgpd) for n in ("6", "9")]

    def destinos(texto):
        r = run([art("1", f"Artículo 1.- Objeto\n{texto}", norma=es), *base], normas=(es, rgpd))
        return {a["destino_id"].split("@")[0] for a in r["aristas"]}

    assert destinos("Rige el Reglamento (UE) 2016/679. Se aplica el artículo 9, apartado 2, de dicho Reglamento.") == {f"{rgpd}/art/9"}
    assert destinos("Rige la Directiva 1999/93/CE. Se aplica el artículo 9 de dicha Directiva.") == set()
    assert destinos("Se aplica el artículo 9 de dicho Reglamento.") == set()
    assert destinos("Rige el Reglamento (UE) 2016/679. Se aplica el artículo 9 de la presente ley.") == {f"{es}/art/9"}


def test_lista_de_articulos_con_apartados_en_medio():
    es, rgpd = "es/ley/90001", "ue/reg/2016-679"
    base = [art(n, f"Artículo {n}.- Regla\nTexto.", norma=x) for x in (es, rgpd) for n in ("2", "5", "6", "7", "10", "67", "71")]

    def destinos(texto):
        r = run([art("1", f"Artículo 1.- Objeto\n{texto}", norma=es), *base], normas=(es, rgpd))
        assert all(a["destino_id"].startswith(rgpd) for a in r["aristas"])
        return {a["destino_id"].split("/art/")[1].split("@")[0] for a in r["aristas"]}

    de = "del Reglamento (UE) 2016/679."
    assert destinos(f"Según los artículos 7, punto 1, 67 y 71 {de}") == {"7", "67", "71"}
    assert destinos(f"Según los artículos 5, apartado 1, 6, apartado 1, letra e), y 10 {de}") == {"5", "6", "10"}
    assert destinos(f"Según los artículos 6, apartados 1 y 2, y 7, apartado 1, {de}") == {"6", "7"}
    # Un número menor que el último artículo es otro apartado
    assert destinos(f"Según los artículos 5 y 6, apartados 1, a) y d), y 2, {de}") == {"5", "6"}


def test_apartados_y_letras_despues_del_numero_no_esconden_de_que_ley_se_habla():
    es, rgpd = "es/ley/90001", "ue/reg/2016-679"
    frases = {
        "previsto en el artículo 6, apartado 1, letra a), del Reglamento (UE) 2016/679": (rgpd, "6"),
        "previsto en el artículo 6, apartado 1, párrafo primero, letras a) y f), del Reglamento (UE) 2016/679": (rgpd, "6"),
        "previsto en el artículo 6, apartado 1, y el artículo 9, apartado 2, letra b), del Reglamento (UE) 2016/679": (rgpd, "6"),
        "previsto en el artículo 6, apartado 1, segunda frase, del Reglamento (UE) 2016/679": (rgpd, "6"),
        "previsto en el artículo 6.1.a) del Reglamento (UE) 2016/679": (rgpd, "6"),
        "previsto en el artículo 6, apartado 1, de la presente ley": (es, "6"),
        "previsto en el artículo 6, apartado 1": (es, "6"),
        "previsto en el artículo 6, apartado 1, de la Directiva 1999/93/CE": (None, None),
    }
    base = [art(n, f"Artículo {n}.- Regla\nTexto.", norma=x) for x in (es, rgpd) for n in ("6", "9")]
    for frase, (norma, n) in frases.items():
        r = run([art("1", f"Artículo 1.- Objeto\nSe aplica lo {frase}.", norma=es), *base], normas=(es, rgpd))
        destinos = {a["destino_id"].split("@")[0] for a in r["aristas"]}
        assert (f"{norma}/art/{n}" in destinos) if norma else not destinos, frase
        assert norma == es or not any(d.startswith(es) for d in destinos), frase


def test_articulos_con_letra_en_el_numero():
    co, otra = "co/ley/90001", "co/decreto/410-1971"
    base = [art(n, f"Artículo {n}.- Regla\nTexto.", norma=otra) for n in ("27", "103-a", "151c", "151")]
    def destinos(n):
        r = run([art("1", f"Artículo 1.- Objeto\nSe aplica el artículo {n} del Decreto 410 de 1971.", norma=co), *base], normas=(co, otra))
        return {a["destino_id"].split("/art/")[1].split("@")[0].replace("-", "") for a in r["aristas"]}
    assert destinos("151C") == {"151c"} and destinos("103-A") == {"103a"} and destinos("151") == {"151"}
    assert destinos("103 A") == {"103a"} and destinos("151 y el artículo 103 A") == {"151", "103a"}
    assert destinos("103 A y 151") == {"103a", "151"}  # la A no es la de «del 103 a 151»
    assert destinos("27 B") == {"27"}  # esa letra no existe en la norma: se enlaza el artículo


def test_ordinal_con_punto_antes_del_signo():
    """Así escribe el Tribunal Constitucional del Perú: «el artículo 13.° del Decreto Ley N.° 25475»."""
    from iusgraph.intra.gramatica import gramatica_para, regex_articulos

    r = regex_articulos(gramatica_para("pe"))
    assert [m["lista"] for m in r.finditer("el artículo 13.° del Decreto Ley N.° 25475 y los artículos 2.º, 3.º y 4.º de la Ley")] == ["13.°", "2.º, 3.º y 4.º"]
    assert [m["lista"] for m in r.finditer("según el artículo 13. En cambio")] == ["13"]
