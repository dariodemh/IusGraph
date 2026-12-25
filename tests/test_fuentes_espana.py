"""Una ley española se lee de las tres copias que publica el BOE, con las fechas que el propio BOE anota."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from datetime import date
from pathlib import Path

import pytest
import yaml

from iusgraph.conectores import boe
from iusgraph.regenerar import diferencias_nucleo, direccion, leer, regenerar

TEXTO = """<documento><texto>
<bloque id="a1" tipo="precepto" titulo="Artículo 1">
<version id_norma="BOE-A-2015-1" fecha_publicacion="20150102" fecha_vigencia="20150201"><p class="articulo">Artículo 1. Objeto.</p><p class="parrafo">Texto inicial.</p></version>
<version id_norma="BOE-A-2020-9" fecha_publicacion="20200103" fecha_vigencia="20200301"><p class="articulo">Artículo 1. Objeto.</p><p class="parrafo">Texto reformado.</p></version>
</bloque>
<bloque id="df" tipo="precepto" titulo="Disposición final única">
<version id_norma="BOE-A-2015-1" fecha_publicacion="20150102" fecha_vigencia="20150201"><p class="articulo">Disposición final única. Entrada en vigor.</p><p class="parrafo">Entrará en vigor el 1 de febrero de 2015.</p></version>
</bloque></texto></documento>"""
META = """<documento><metadatos><identificador>BOE-A-2015-1</identificador><titulo>Ley 1/2015, de 2 de enero, de prueba.</titulo>
<fecha_publicacion>20150102</fecha_publicacion><fecha_vigencia>20150201</fecha_vigencia></metadatos></documento>"""
CFG = {"id_boe": "BOE-A-2015-1"}


@pytest.fixture
def copias(tmp_path: Path) -> Path:
    c = tmp_path / "copias"
    c.mkdir()
    for parte, xml in (("texto", TEXTO), ("metadatos", META), ("analisis", "<documento><analisis/></documento>")):
        (c / f"BOE-A-2015-1_{parte}.xml").write_text(xml, encoding="utf-8")
    return c


def _norma(raiz: Path, **cambios: str) -> None:
    d = raiz / "normas" / "es-ley-1-2015"
    d.mkdir(parents=True)
    fm = {"entity_type": "norma", "id": "es/ley/1-2015", "jurisdiccion": "es", "titulo": "Ley 1/2015", "fecha_publicacion": "2015-01-02",
          "vigente_desde": "2015-02-01", "vigente_hasta": None, "estado": "VIGENTE", "materias": ["materia/civil"], **cambios}
    (d / "norma.md").write_text("---\n" + yaml.safe_dump(fm, allow_unicode=True) + "---\n", encoding="utf-8")


def test_cada_redaccion_con_su_fecha(copias: Path):
    uno = [a for a in leer(CFG, copias) if a["slug"] == "1"]
    assert [(a["desde"], a["vigente_hasta"]) for a in uno] == [(date(2015, 2, 1), date(2020, 2, 29)), (date(2020, 3, 1), None)]
    assert "BOE-A-2015-1" in direccion(CFG)


@pytest.mark.parametrize("cabeza, cuerpo", [("Artículo 1. Objeto.", "(Derogado)"), ("Artículo 1. Modificación de la Ley 22/2003, Concursal (Derogado).", ""), ("Artículo 1. (Derogado)", "")])
def test_lo_que_solo_dice_derogado_no_queda_en_vigor(copias: Path, cabeza: str, cuerpo: str):
    f = copias / "BOE-A-2015-1_texto.xml"
    f.write_text(TEXTO.replace('Artículo 1. Objeto.</p><p class="parrafo">Texto reformado.', f'{cabeza}</p><p class="parrafo">{cuerpo}'), encoding="utf-8")
    uno = [a for a in leer(CFG, copias) if a["slug"] == "1"]
    assert [(a["estado"], a["vigente_hasta"]) for a in uno] == [("DEROGADO", date(2020, 2, 29))] and "Texto inicial." in uno[0]["texto"]


def test_una_reforma_reutiliza_el_numero_en_otro_bloque(copias: Path):
    f = copias / "BOE-A-2015-1_texto.xml"
    otro = ('<bloque id="a1-2" tipo="precepto" titulo="Artículo 1"><version id_norma="BOE-A-2022-3" fecha_publicacion="20220103" fecha_vigencia="20220401">'
            '<p class="articulo">Artículo 1. Cláusula general.</p><p class="parrafo">Artículo nuevo.</p></version></bloque>')
    f.write_text(TEXTO.replace('<bloque id="df"', otro + '<bloque id="df"'), encoding="utf-8")
    uno = [a for a in leer(CFG, copias) if a["slug"] == "1"]
    assert [(a["desde"], a["vigente_hasta"], a["estado"]) for a in uno][1:] == [(date(2020, 3, 1), date(2022, 3, 31), "SUSTITUIDO"), (date(2022, 4, 1), None, "VIGENTE")]


def test_escribe_los_articulos_y_no_repite_nada_la_segunda_vez(copias: Path, tmp_path: Path):
    _norma(tmp_path / "corpus")
    r = regenerar("es-ley-1-2015", CFG, copias, tmp_path / "corpus", tmp_path / "corpus")
    assert r["escritos"] == 3 and regenerar("es-ley-1-2015", CFG, copias, tmp_path / "corpus", tmp_path / "corpus")["escritos"] == 0
    textos = {p.name: p.read_text(encoding="utf-8") for p in (tmp_path / "corpus/normas/es-ley-1-2015").glob("full-art-1--*.md")}
    assert "Texto inicial." in textos["full-art-1--2015-02-01.md"] and "Texto reformado." in textos["full-art-1--2020-03-01.md"]


def test_sin_copia_o_con_otra_fecha_avisa(copias: Path, tmp_path: Path):
    with pytest.raises(ValueError, match="no hay copia guardada"):
        leer({"id_boe": "BOE-A-2099-1"}, copias)
    _norma(tmp_path / "v", vigente_desde="2015-01-02")
    assert diferencias_nucleo("es-ley-1-2015", CFG, copias, tmp_path / "v") == ["es/ley/1-2015: vigente_desde 2015-01-02; en la fuente 2015-02-01"]


def test_el_freno_ve_un_derogado_que_figura_en_vigor():
    from iusgraph.validator import dice_derogado

    a = {"estado": "VIGENTE", "vigente_hasta": None}
    assert dice_derogado(a | {"contenido_md": "Artículo 92.- Infracciones\n\n(Derogado)"})
    assert dice_derogado(a | {"contenido_md": "Disposición final primera.- Modificación de la Ley 22/2003 (Derogada)."})
    assert not dice_derogado(a | {"contenido_md": "Artículo 1654\n\nQueda suprimido para lo sucesivo el contrato de subenfiteusis."})
    assert not dice_derogado(a | {"contenido_md": "Artículo 92.- Infracciones\n\n(Derogado)", "vigente_hasta": "2022-11-09"})


def _bloque(ident: str, titulo: str, *versiones: tuple[str, str, str, str]) -> str:
    """Bloque del XML del BOE: (norma, publicada, vigente, párrafos) por versión."""
    cuerpo = "".join(f'<version id_norma="{n}" fecha_publicacion="{p}" fecha_vigencia="{v}">{x}</version>' for n, p, v, x in versiones)
    return f'<bloque id="{ident}" tipo="precepto" titulo="{titulo}">{cuerpo}</bloque>'


def _art(cabeza: str, texto: str = "Texto.") -> str:
    return f'<p class="articulo">{cabeza}</p><p class="parrafo">{texto}</p>'


def _lee(*bloques: str, rige: str = "2015-02-01") -> list[dict]:
    return boe.leer_consolidada(ET.fromstring(f"<texto>{''.join(bloques)}</texto>"), "2015-01-02", rige)


def _nuevo(cabeza: str, ident: str = "x", titulo: str = "", texto: str = "Texto.", vigente: str = "20150201") -> str:
    return _bloque(ident, titulo or cabeza, ("BOE-A-2015-1", "20150102", vigente, _art(cabeza, texto)))


@pytest.mark.parametrize("cabeza, numero, slug, titulo", [
    ("Artículo 283 bis a). Exhibición.", "283 bis a", "283-bis-a", "Exhibición"),
    ("Artículo 588 bis b. Solicitud.", "588 bis b", "588-bis-b", "Solicitud"),
    ("Artículo 504 bis 2.", "504 bis 2", "504-bis-2", ""),
    ("Artículo ochenta y seis ter", "86 ter", "86-ter", ""),
    ("Artículo 140 cuarter. Deducciones.", "140 cuarter", "140-cuarter", "Deducciones"),
    ("Artículo 163 quinquiesdecies. Operaciones.", "163 quinquiesdecies", "163-quinquiesdecies", "Operaciones"),
])
def test_numeros_con_letra_cifra_o_sufijo(cabeza: str, numero: str, slug: str, titulo: str):
    a, = _lee(_nuevo(cabeza))
    assert (a["numero"], a["slug"], a["titulo"]) == (numero, slug, titulo)


@pytest.mark.parametrize("cabeza, indice, numero, slug", [
    ("Artículo treinta y tres a).", "Artículo treinta y tres.a)", "33 a", "33-a"),
    ("Artículo setenta y seis. a)", "Artículo setenta y seis. a)", "76 a", "76-a"),
    ("Artículoochenta y tres. a)", "Artículo ochenta y tres. a)", "83 a", "83-a"),
])
def test_articulo_en_letras_que_se_distingue_con_una_letra(cabeza: str, indice: str, numero: str, slug: str):
    a, = _lee(_nuevo(cabeza, titulo=indice))
    assert (a["numero"], a["slug"]) == (numero, slug)


def test_un_primer_inciso_no_se_toma_por_la_letra_del_articulo():
    a, = _lee(_nuevo("Artículo cinco. a) El asegurador.", titulo="Artículo cinco"))
    assert a["numero"] == "5"


def test_derogados_de_un_numero_con_varias_letras():
    leidos = _lee(_nuevo("Artículos 163 bis a 163 quáter.", texto="(Suprimidos)"))
    assert [(a["slug"], a["estado"]) for a in leidos] == [(f"163-{x}", "DEROGADO") for x in ("bis", "ter", "quater")]


def test_disposiciones_que_el_boe_marca_con_sic():
    a, b, c = _lee(_nuevo("Disposición adicional nueva [sic]. Evaluación.", "a", "Disposición adicional sexagésima tercera"),
                   _nuevo("Disposición transitoria trigésima quinta. Excedente.", "b", "Disposición transitoria trigésima quinta"),
                   _nuevo("Disposición transitoria trigésima quinta [sic]. Pensión.", "c", "Disposición transitoria trigésima quinta [sic]"))
    assert (a["slug"], a["titulo"]) == ("da-63", "Evaluación") and "[sic]" in a["notas"][0]
    assert (b["slug"], c["slug"], c["titulo"]) == ("dt-35", "dt-35-sic", "Pensión")


def test_los_anexos_se_leen():
    anexo = '<p class="anexo_num">ANEXO III</p><p class="anexo_tit">Anuncios</p><p class="parrafo">Contenido.</p>'
    bloque = _bloque("ai", "ANEXO III", ("BOE-A-2015-1", "20150102", "20150201", anexo)).replace('tipo="precepto"', 'tipo="encabezado"')
    a, = _lee(bloque)
    assert (a["numero"], a["titulo"], a["texto"]) == ("Anexo III", "Anuncios", "Contenido.")


def test_una_formula_como_imagen_queda_por_cotejar():
    a, = _lee(_nuevo("Artículo 1. Cálculo.", texto='Según la fórmula:</p><p class="parrafo"><img src="f.png"/>'))
    assert "imagen" in a["duda"]


def test_una_parte_que_entra_antes_que_la_ley_conserva_su_fecha():
    a, b = _lee(_nuevo("Artículo 1. Uno.", "a", vigente="20150103"), _nuevo("Artículo 2. Dos.", "b", vigente="20150102"), rige="2015-03-01")
    assert (a["desde"], b["desde"]) == ("2015-01-03", "2015-03-01")


def test_reformado_antes_de_empezar_a_regir():
    a, = _lee(_bloque("a", "Artículo 1", ("BOE-A-2015-1", "20150102", "20150201", _art("Artículo 1. Umbral.", "Original.")),
                      ("BOE-A-2015-7", "20150120", "20150125", _art("Artículo 1. Umbral.", "Reformado."))))
    assert (a["desde"], a["texto"]) == ("2015-02-01", "Reformado.") and "antes de que la norma" in a["nota"]


def test_una_fecha_anterior_a_la_norma_es_una_errata():
    _, b = _lee(_bloque("a", "Artículo 1", ("BOE-A-2015-1", "20150102", "20150201", _art("Artículo 1. Uno.")),
                        ("BOE-A-2016-7", "20161203", "20061203", _art("Artículo 1. Uno.", "Nuevo."))))
    assert b["desde"] == "2016-12-03" and "2006-12-03" in b["duda"]


def test_derogado_antes_de_que_otro_articulo_tomara_el_numero():
    leidos = _lee(_bloque("as", "Artículos 2 a 3", ("BOE-A-2015-1", "20150102", "20150201", _art("Artículos 2 y 3.", "(Derogados)"))),
                  _bloque("a2", "Artículo 2", ("BOE-A-2020-7", "20200101", "20200201", _art("Artículo 2. Nuevo."))))
    assert sorted((a["desde"], a["estado"]) for a in leidos if a["slug"] == "2") == [("2015-02-01", "DEROGADO"), ("2020-02-01", "VIGENTE")]


def test_la_cita_y_la_fecha_de_la_ficha_se_comprueban(copias: Path):
    assert leer(CFG | {"rige": date(2015, 2, 1), "cita": "Entrará en vigor el 1 de febrero de 2015"}, copias)
    with pytest.raises(ValueError, match="la ley no dice"):
        leer(CFG | {"cita": "Entrará en vigor mañana"}, copias)
    with pytest.raises(ValueError, match="rige desde"):
        leer(CFG | {"rige": date(2015, 3, 1)}, copias)


def test_una_disposicion_con_el_encabezado_como_capitulo_no_se_pierde():
    a, = _lee(_bloque("da", "Disposición adicional", ("BOE-A-2015-1", "20150102", "20150201", '<p class="capitulo">DISPOSICIÓN ADICIONAL</p><p class="parrafo">Texto.</p>')))
    assert (a["slug"], a["texto"]) == ("da-u", "Texto.")
