"""Regresiones del lector de Chile y de los textos planos (DL 211, Decisiones de la CAN)."""

from iusgraph import fuentes_vivo as f
from iusgraph.conectores.base import ArticuloFuente, NormaFuente
from iusgraph.fuentes_externas import segmentar_texto_plano
from iusgraph.ingesta_externa import asegurar_materias, escribir_norma


def test_derogado_aunque_el_xml_no_lo_diga():
    assert f.es_texto_derogado("Derogado.") and f.es_texto_derogado("Suprimido")
    assert not f.es_texto_derogado("Derogado el inciso anterior, rige el siguiente.")


def test_notas_al_margen_fuera_sin_perder_palabras():
    sucio = ("El proveedor deberá informar Ley N° 19.496 el precio total del bien. Art. 30 D.O. 07.03.1997")
    limpio, quitadas, dudoso = f.quitar_notas_margen(sucio)
    assert limpio == "El proveedor deberá informar el precio total del bien."
    assert quitadas and not dudoso
    cita = "Se aplicará la ley N° 19.496, de 1997, según su artículo 3°."
    assert f.quitar_notas_margen(cita)[0] == cita


def test_coma_de_la_nota_y_letra_suelta():
    sucio = "toda otra Art. 1 N° 7, N° 2) documentación que se pida. D.O. 05.12.2011"
    assert f.quitar_notas_margen(sucio)[0] == "toda otra documentación que se pida."


def test_palabras_perdidas_se_marcan_para_cotejo():
    assert f.quitar_notas_margen("impuestas por la contravención. Art. 1 N° 2 D.O. 13.09.2018")[2]


def test_encabezado_repetido_solo_si_es_el_propio():
    assert f.quitar_encabezado_repetido("Art. 2° Corresponderá a la Comisión.", "2") == "Corresponderá a la Comisión."
    assert f.quitar_encabezado_repetido('"Artículo 1°.- Contenido.', "1") == "Contenido."
    assert f.quitar_encabezado_repetido("Art. 5 de la ley citada rige.", "2").startswith("Art. 5")


def test_rotulos_de_la_seccion_siguiente():
    texto = ("Artículo 1.- Objeto de la norma.\nDel Trato Nacional\nArtículo 2.- Cada país concederá trato.\n"
             "De las excepciones y sus\nlímites\nArtículo 3.- Se exceptúa lo siguiente.\n")
    assert [a["texto"] for a in segmentar_texto_plano(texto)] == [
        "Objeto de la norma.", "Cada país concederá trato.", "Se exceptúa lo siguiente."]


def test_publicacion_no_es_la_ultima_version(tmp_path):
    asegurar_materias(tmp_path, ["materia/general"])
    arts = [ArticuloFuente(numero=n, texto="Texto.", vigente_desde=d) for n, d in (("1", "1981-10-22"), ("2", "2027-04-01"))]
    n = NormaFuente(jurisdiccion="cl", titulo="Ley 18045", norma_id="cl/ley/18045", articulos=arts,
                    fecha_publicacion="2027-04-01", version_a="2027-04-01")
    escribir_norma(tmp_path, n, materias=["materia/general"])
    ficha = (tmp_path / "normas" / "cl-ley-18045" / "norma.md").read_text(encoding="utf-8")
    assert "fecha_publicacion: '1981-10-22'" in ficha and "vigente_desde: '1981-10-22'" in ficha


def _art(numero, texto="Texto.", desde="2024-12-13"):
    return {"numero": numero, "texto": texto, "version_desde": desde}


def test_vigencia_diferida_con_fecha_y_alcance():
    transitorio = ("Las modificaciones contenidas en los artículos primero, segundo y tercero permanentes "
                   "entrarán en vigencia el 15 de octubre de 2027.")
    arts = [_art("primero"), _art("segundo"), _art("primero transitorio", transitorio)]
    f.vigencia_diferida(arts, "2024-12-13")
    assert [a["version_desde"] for a in arts] == ["2027-10-15", "2027-10-15", "2024-12-13"]


def test_vigencia_diferida_con_salvedad_se_marca():
    arts = [_art("1", desde="2014-01-09"), _art("1 transitorio", "La presente ley entrará en vigencia nueve meses "
                                                "después de su publicación, salvo el Capítulo IX.", "2014-01-09")]
    f.vigencia_diferida(arts, "2014-01-09")
    assert arts[0]["version_desde"] == "2014-10-10" and arts[0]["notas_vigencia"][0].startswith("Cotejar:")
