"""Una ley española se lee de las tres copias que publica el BOE, con las fechas que el propio BOE anota."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
import yaml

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
