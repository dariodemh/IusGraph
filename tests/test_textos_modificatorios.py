"""Reformas anotadas al pie, fechas que dependen de otro acto y erratas de la copia (formatos reales del SPIJ)."""

import re
from datetime import date

import pytest

from iusgraph.consolidacion import _info_nota, consolidar
from iusgraph.textos_modificatorios import articulos_citados, integrar, uniformar_anuncios

NOTA = ("(*) De conformidad con el Artículo 1 de la Ley Nº 32377 [H1], publicada el 07 junio 2025, se dispone la modificación del {parte}artículo {ley} "
        "de la Ley 30364, correspondiendo al presente artículo en el Texto Único Ordenado.")


def _versiones(texto, vig="2020-09-05", **kw):
    return {a.slug: a for a in consolidar(integrar(texto, **kw), date.fromisoformat(vig))}


def test_reforma_anotada_toma_el_texto_de_la_ley():
    t = f"Artículo 20.- Plazo\n\nEl plazo es de tres días.\n\n{NOTA.format(parte='', ley='16')}\n\nArtículo 21.- Otro\n\nSigue igual.\n"
    ley = "Artículo 1. Modificación\nSe modifica el artículo 16 de la Ley 30364:\n\n“Artículo 16. Plazo\n\nEl plazo es de un día.”\n\nPOR TANTO\n"
    a = _versiones(t, leer_ley=lambda h: ley if h == "H1" else None)
    assert [v.desde for v in a["20"].versiones] == [date(2020, 9, 5), date(2025, 6, 8)]
    assert "de un día" in a["20"].versiones[-1].texto and "tres días" in a["20"].versiones[0].texto
    assert "Sigue igual" in a["21"].versiones[0].texto


def test_reforma_anotada_sin_texto_no_se_inventa():
    t = f"Artículo 20.- Plazo\n\nEl plazo es de tres días.\n\n{NOTA.format(parte='', ley='16')}\n"
    assert [v.desde for v in _versiones(t)["20"].versiones] == [date(2020, 9, 5)]


def test_reforma_parcial_sin_puntos_suspensivos_no_se_aplica():
    """Sin «[…]» no se sabe qué parte del artículo sigue igual."""
    t = f"Artículo 20.- Plazo\n\nEl plazo es de tres días.\n\nEl juez avisa.\n\n{NOTA.format(parte='primer párrafo del ', ley='16')}\n"
    ley = "“Artículo 16. Plazo\n\nEl plazo es de un día.”\n"
    assert len(_versiones(t, leer_ley=lambda h: ley)["20"].versiones) == 1


def test_reforma_parcial_conserva_lo_que_la_ley_no_toca():
    t = f"Artículo 20.- Plazo\n\n20.1. El plazo es de tres días.\n\n20.2. El juez avisa.\n\n{NOTA.format(parte='numeral 16.1 del ', ley='16')}\n"
    ley = "“Artículo 16. Plazo\n\n16.1. El plazo es de un día.\n\n[…]”\n"
    v = _versiones(t, leer_ley=lambda h: ley)["20"].versiones[-1].texto
    assert "20.1. El plazo es de un día." in v and "20.2. El juez avisa." in v and "tres días" not in v and "16.1" not in v


def test_lo_que_se_aplica_a_mano_no_se_aplica_dos_veces():
    t = f"Artículo 20.- Plazo\n\nEl plazo es de tres días.\n\n{NOTA.format(parte='', ley='16')}\n"
    ley = "“Artículo 16. Plazo\n\nEl plazo es de un día.”\n"
    assert "de un día" not in integrar(t, lambda h: ley, frozenset({("20", "32377")}))


def test_el_anexo_de_la_ley_no_es_parte_del_articulo():
    ley = "“Artículo 16. Plazo\n\nEl plazo es de un día.\n\nANEXO 2\n\nTabla de multas”\n"
    [(numero, texto)] = articulos_citados(ley)
    assert numero == "16" and "Tabla" not in texto


@pytest.mark.parametrize("anuncio", ["cuyo texto será el siguiente:", "quedando redactado con el siguiente texto:", "con el siguiente texto:"])
def test_las_formas_de_anunciar_el_texto_se_leen_igual(anuncio):
    t = f"(*) Artículo modificado por el Artículo 1 de la Ley Nº 1, publicada el 1 enero 2020, {anuncio}\n\n“Artículo 1.- Nuevo”"
    assert "cuyo texto es el siguiente:" in uniformar_anuncios(t)


@pytest.mark.parametrize(("nota", "rige"), [
    ("Artículo sustituido por el Artículo 15 del Decreto Legislativo N° 950 , publicado el 03-02-2004, disposición que entró en vigencia a partir del primer día del mes siguiente al de su publicación, cuyo texto es el siguiente:", date(2004, 3, 1)),
    ("Artículo modificado por la Ley Nº 31962, publicada el 19 diciembre 2023. Lo dispuesto en la citada ley entró en vigor a partir del primer día calendario del mes siguiente al de su publicación, cuyo texto es el siguiente:", date(2024, 1, 1)),
    ("Artículo derogado por la Ley Nº 29364, publicada el 28 mayo 2009. Derogación que entró en vigencia a los seis (6) meses de publicada la citada Ley.", date(2009, 11, 28)),
    ("Artículo modificado por la Ley Nº 30037, publicada el 07 junio 2013, el mismo que entró en vigencia a los (90) días posteriores a su publicación, cuyo texto es el siguiente:", date(2013, 9, 5)),
])
def test_vigencias_que_se_calculan_con_la_nota(nota, rige):
    info = _info_nota(nota)
    assert info["fecha"] == rige and not info["fecha_incierta"]


def test_renglon_en_minuscula_no_es_encabezado_de_pagina():
    """Código Tributario, artículo 154: «…constituyen⏎jurisprudencia de observancia obligatoria…» perdía el segundo renglón."""
    t = "Artículo 154.- Jurisprudencia\n\nLas resoluciones constituyen\njurisprudencia de observancia obligatoria para los órganos de la\nAdministración Tributaria.\n\nJURISPRUDENCIA DEL TRIBUNAL FISCAL\n"
    texto = re.sub(r"\s+", " ", _versiones(t)["154"].versiones[0].texto)
    assert "constituyen jurisprudencia de observancia obligatoria para los órganos de la Administración" in texto


def test_nota_termina_antes_de_unas_comillas_sin_perder_el_nombre():
    n = "(*) Párrafo modificado por el Artículo 2 del Decreto Supremo Nº 001-2026-EF, publicado el 08 enero 2026. Rige desde la aprobación de la\n“Directiva de bases”, cuyo texto es el siguiente:\n\n“El plazo es de un día.”"
    a = _versiones(f"Artículo 20.- Plazo\n\nEl plazo es de tres días. (*)\n\n{n}\n")["20"]
    assert "Directiva" not in a.versiones[-1].texto and "de un día" in a.versiones[-1].texto


def test_una_reforma_anotada_no_borra_otra_mas_nueva():
    """Ley Orgánica del Poder Judicial, artículo 57: la Ley 28439 (2004) está solo anotada y la 29497 (2010) ya está en su sitio."""
    t = ("Artículo 57.- Competencia\n\n4.- Alimentos. (*)\n\n(*) De conformidad con el Artículo 4 de la Ley N° 28439 [H1], publicado el 28 diciembre 2004, se modifica el "
         "artículo 57 de la Ley Orgánica, en los términos indicados.\n\n5.- Lo demás. (*)\n\n"
         "(*) Inciso modificado por el Artículo 1 de la Ley N° 29497 [H2], publicada el 15 enero 2010, cuyo texto es el siguiente:\n\n“5.- En materia laboral.”\n")
    a = _versiones(t, vig="1993-06-03", leer_ley=lambda h: "“Artículo 57.- Competencia\n\n4.- Filiación y alimentos.\n\n5.- Lo demás.”\n")["57"]
    assert "materia laboral" in a.versiones[-1].texto
