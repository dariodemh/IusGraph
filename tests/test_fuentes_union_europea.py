"""El lector de la Unión Europea: qué rige, desde cuándo y qué se suprimió, con trozos pequeños del formato oficial."""

import json

import pytest

from iusgraph.conectores import eurlex
from iusgraph.conectores.base import FuenteNoDisponible
from iusgraph.intra.normas_ref import ResolutorNormas

FINAL = "<ARTICLE><TI.ART>Artículo 9</TI.ART><STI.ART>Entrada en vigor</STI.ART><ALINEA>La presente Directiva entrará en vigor a los veinte días de su publicación en el Diario Oficial de la Unión Europea.</ALINEA></ARTICLE>"


def _art(n, texto, titulo="Objeto"):
    return f"<ARTICLE><TI.ART>Artículo {n}</TI.ART><STI.ART>{titulo}</STI.ART>{texto}</ARTICLE>"


def _marca(accion, doc, dentro, i="1"):
    return f'<?CLG.MDFO ID="O{i}" IDREF="C{i}" ACTION="{accion}" ACTIVE.DOC="{doc}" MOD.LEVEL="1"?>{dentro}<?CLG.MDFC ID="C{i}" IDREF="O{i}"?>'


@pytest.fixture
def copia(tmp_path):
    def escribir(versiones, celex="32015L2366", actos=None, **fechas):
        fechas = {"official-journal-act_date_publication": ["2015-12-23"], "resource_legal_date_entry-into-force": ["2016-01-12"], **fechas}
        nombres = [n for n in versiones if n != celex]
        (tmp_path / f"{celex}.json").write_text(json.dumps({"celex": celex, "fechas": fechas, "versiones": nombres, "actos": actos or {}}), encoding="utf-8")
        for n, xml in versiones.items():
            (tmp_path / f"{n}.xml").write_text(f'<?xml version="1.0" encoding="utf-8"?><DOCUMENTO><ACT><ENACTING.TERMS>{xml}</ENACTING.TERMS></ACT></DOCUMENTO>', encoding="utf-8")
        return tmp_path
    return escribir


def _por(arts, slug):
    return [a for a in arts if a["slug"] == slug]


def test_reforma_con_su_fecha_y_quien_la_hizo(copia):
    c = copia({"32015L2366": _art(1, "<ALINEA>Texto original.</ALINEA>") + FINAL,
               "02015L2366-20240408": _marca("REPLACED", "32024R0886", _art(1, "<ALINEA>Texto nuevo.</ALINEA>")) + FINAL}, actos={"32024R0886": ["2024-04-08"]})
    a, b = _por(eurlex.leer("32015L2366", c), "1")
    assert (a["desde"], a["vigente_hasta"], a["estado"], a["texto"]) == ("2016-01-12", "2024-04-07", "SUSTITUIDO", "Texto original.")
    assert (b["desde"], b["estado"], b["introducida_por"], b["duda"]) == ("2024-04-08", "VIGENTE", "Reglamento (UE) 2024/886", None)


def test_lo_suprimido_no_se_muestra_como_vigente(copia):
    """La fuente deja escrito el artículo suprimido y solo lo marca."""
    c = copia({"32015L2366": _art(1, "<ALINEA>Uno.</ALINEA><ALINEA>Dos.</ALINEA>") + _art(2, "<ALINEA>Se va entero.</ALINEA>") + FINAL,
               "02015L2366-20240408": _art(1, "<ALINEA>Uno.</ALINEA>" + _marca("DELETED", "32024R0886", "<ALINEA>Dos.</ALINEA>")) + _marca("DELETED", "32024R0886", _art(2, "<ALINEA>Se va entero.</ALINEA>"), "2") + FINAL},
              actos={"32024R0886": ["2024-04-08"]})
    arts = eurlex.leer("32015L2366", c)
    assert _por(arts, "1")[-1]["texto"] == "Uno."  # ni la señal de lo suprimido («—————»)
    (dos,) = _por(arts, "2")
    assert (dos["estado"], dos["vigente_hasta"], dos["texto"]) == ("DEROGADO", "2024-04-07", "Se va entero.")


def test_reforma_que_rige_mas_adelante(copia):
    c = copia({"32015L2366": _art(1, "<ALINEA>Hoy.</ALINEA>") + FINAL, "02015L2366-20280920": _marca("REPLACED", "32025L2647", _art(1, "<ALINEA>Mañana.</ALINEA>")) + FINAL}, actos={"32025L2647": ["2028-09-20"]})
    a, b = _por(eurlex.leer("32015L2366", c, hoy="2026-12-24"), "1")
    assert (a["estado"], a["vigente_hasta"], a["texto"]) == ("VIGENTE", "2028-09-19", "Hoy.") and b["desde"] == "2028-09-20"


def test_correccion_de_errores_no_es_una_reforma(copia):
    c = copia({"32015L2366": _art(1, "<ALINEA>Texto con herrata.</ALINEA>") + FINAL,
               "02015L2366-20240408": _art(1, _marca("REPLACED", "32015L2366R(01)", "<ALINEA>Texto sin errata.</ALINEA>")) + FINAL})
    (a,) = _por(eurlex.leer("32015L2366", c), "1")
    assert a["desde"] == "2016-01-12" and a["texto"] == "Texto sin errata." and not a["duda"]


def test_fecha_que_no_es_del_acto_queda_por_cotejar(copia):
    c = copia({"32015L2366": _art(1, "<ALINEA>Antes.</ALINEA>") + FINAL, "02015L2366-20240408": _marca("REPLACED", "324R0886", _art(1, "<ALINEA>Después.</ALINEA>")) + FINAL}, actos={"32024R0886": ["2024-05-01"]})
    assert "no figura entre las de Reglamento (UE) 2024/886" in _por(eurlex.leer("32015L2366", c), "1")[-1]["duda"]


def test_la_vigencia_sale_del_acto_y_se_contrasta(copia):
    with pytest.raises(ValueError, match="el acto da el 2016-01-12"):
        eurlex.leer("32015L2366", copia({"32015L2366": _art(1, "<ALINEA>Uno.</ALINEA>") + FINAL}, **{"resource_legal_date_entry-into-force": ["2016-02-01"]}))
    c = copia({"32015L2366": _art(1, "<ALINEA>Uno.</ALINEA>") + _art(9, "<ALINEA>La presente Directiva entrará en vigor el 13 de enero de 2018.</ALINEA><ALINEA>Será aplicable a partir del 1 de julio de 2018.</ALINEA>", "Vigor")},
              **{"resource_legal_date_entry-into-force": ["2018-01-13"]})
    a = _por(eurlex.leer("32015L2366", c), "1")[0]
    assert a["desde"] == "2018-01-13" and "Será aplicable a partir del 1 de julio de 2018" in a["nota"]


def test_texto_incisos_notas_y_rotulos(copia):
    cuerpo = ('<PARAG><NO.PARAG>1.</NO.PARAG><ALINEA><P>Se entenderá por:</P><LIST><ITEM><NP><NO.P>a)</NO.P><TXT><QUOT.START CODE="00AB"/>pago<QUOT.END CODE="00BB"/>: una acción<NOTE><P>DO L 1.</P></NOTE>;</TXT></NP></ITEM></LIST></ALINEA></PARAG>')
    c = copia({"32015L2366": _art("29 quater bis", cuerpo) + _art("45 terdecies", "<ALINEA>Otro.</ALINEA>") + FINAL + "<ANNEX><TITLE><TI><P>ANEXO I</P></TI><STI><P>LISTA</P></STI></TITLE><CONTENTS><P>Uno.</P></CONTENTS></ANNEX>"})
    arts = eurlex.leer("32015L2366", c)
    assert [a["slug"] for a in arts] == ["29-quater-bis", "45-terdecies", "9", "anexo-i"]
    assert arts[0]["texto"] == "1. Se entenderá por:\n\na) «pago»: una acción;" and arts[3]["titulo"] == "LISTA"
    with pytest.raises(FuenteNoDisponible, match="no reconoce"):
        eurlex.leer("32015L2366", copia({"32015L2366": _art("X raro", "<ALINEA>Uno.</ALINEA>") + FINAL}))


@pytest.mark.parametrize("cita, esperado", [
    ("Reglamento (UE) 2016/679 del Parlamento Europeo", "ue/reg/2016-679"), ("Reglamento (CE) n.º 1/2003", "ue/reg/1-2003"),
    ("Directiva 2014/65/UE", "ue/dir/2014-65"), ("Directiva (UE) 2015/2366", "ue/dir/2015-2366"), ("Reglamento Delegado (UE) 2018/389 de la Comisión", "ue/reg-del/2018-389"),
])
def test_una_ley_espanola_cita_una_norma_europea(cita, esperado):
    r = ResolutorNormas()
    assert r.por_cita(cita, "es") == esperado
    assert r.por_cita(cita, "pe") != esperado  # el Perú no es miembro
