"""Una sentencia dice si el artículo cambió después, y lo que falta comprobar de un artículo se ve al consultarlo."""

from iusgraph.compiler import _desde_que_se_resolvio
from iusgraph.consultas import por_comprobar


def _v(desde, hasta=None, texto="El plazo es de diez días hábiles contados desde la notificación.", **kw):
    return {"id": f"co/ley/1-2000/art/1@{desde}", "vigente_desde": desde, "vigente_hasta": hasta, "contenido_md": texto, **kw}


def test_si_el_articulo_no_cambio_se_dice():
    v = _v("2000-01-01")
    assert _desde_que_se_resolvio([v], v, "2010-05-05")[0] == "texto_identico"


def test_si_cambio_despues_se_dice():
    a, b = _v("2000-01-01", "2014-12-31"), _v("2015-01-01", texto="La autoridad fijará el término en cada caso.")
    assert _desde_que_se_resolvio([a, b], b, "2010-05-05")[0] == "cambio_sustancial"
    assert _desde_que_se_resolvio([b], b, "2010-05-05")[0] == "version_interpretada_no_ingestada"


def test_no_se_afirma_nada_si_la_version_esta_por_cotejar():
    v = _v("2000-01-01", requiere_cotejo=True)
    assert _desde_que_se_resolvio([v], v, "2010-05-05")[0] == "sin_comprobar"


def test_lo_que_falta_comprobar_se_avisa():
    assert por_comprobar(_v("2000-01-01")) is None
    assert por_comprobar(_v("2000-01-01", requiere_cotejo=True, nota_vigencia="Falta la fecha.")) == "Por comprobar: Falta la fecha."
    assert "texto oficial" in por_comprobar(_v("2000-01-01", requiere_cotejo=True))
