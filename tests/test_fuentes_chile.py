"""Lector de leyes chilenas: la fecha de la reforma no es la fecha en que empieza a regir."""
import json
from datetime import date
from pathlib import Path

import pytest
import yaml

from iusgraph.fuentes_vivo import leer_xml_cl
from iusgraph.regenerar import huella_texto, leer

RAIZ = Path(__file__).resolve().parents[1]


def _parte(numero: str, fecha: str, texto: str, transitorio: str = "no transitorio", derogado: str = "no derogado") -> str:
    return (f'<EstructuraFuncional transitorio="{transitorio}" tipoParte="Artículo" fechaVersion="{fecha}" derogado="{derogado}" idParte="1">'
            f"<Texto>{texto}</Texto><Metadatos><NombreParte presente=\"si\">{numero}</NombreParte></Metadatos></EstructuraFuncional>")


@pytest.fixture
def ley(tmp_path: Path):
    def crear(*partes: str) -> Path:
        (tmp_path / "7.xml").write_text(
            '<Norma xmlns="http://www.leychile.cl/esquemas" normaId="7" fechaVersion="2023-05-10" derogado="no derogado">'
            '<Identificador fechaPublicacion="2014-01-09"><TiposNumeros><TipoNumero><Tipo>Ley</Tipo><Numero>99999</Numero></TipoNumero></TiposNumeros></Identificador>'
            f"<EstructurasFuncionales>{''.join(partes)}</EstructurasFuncionales></Norma>", encoding="utf-8")
        return tmp_path
    return crear


CFG = {
    "id_bcn": 7, "publicada": date(2014, 1, 9), "rige": date(2014, 10, 10), "epigrafes": True,
    "cita": "La presente ley entrará en vigencia nueve meses después de su publicación", "computo": "nueve meses",
    "versiones": [date(2014, 10, 10)], "reformas": {date(2023, 5, 10): {"rige": date(2023, 8, 11), "norma": "Ley 21.563"}},
}
FINAL = _parte("PRIMERO", "2014-01-09", "Artículo primero.- La presente ley entrará en vigencia nueve meses después de su publicación.", "transitorio")


def test_fecha_de_la_reforma_y_epigrafe(ley) -> None:
    arts = {a["numero"]: a for a in leer(CFG, ley(
        _parte("1", "2014-01-09", "Artículo 1º.- Ámbito de aplicación. La presente ley establece reglas."),
        _parte("2", "2023-05-10", "Artículo 2º.- Definiciones. Para efectos de esta ley se entenderá:"),
        _parte("3", "2020-03-01", "Artículo 3º.- Competencia. Serán competentes los juzgados."),
        _parte("4", "2023-05-10", "Artículo 4º.- Derogado.", derogado="derogado"), FINAL))}
    assert arts["1"]["desde"] == date(2014, 10, 10) and arts["1"]["titulo"] == "Ámbito de aplicación"
    assert arts["2"]["desde"] == date(2023, 8, 11) and "10 de mayo de 2023" in arts["2"]["nota_vigencia"]
    assert arts["3"]["requiere_cotejo"] and not arts["2"]["requiere_cotejo"]  # reforma que la tabla de versiones no explica
    assert arts["4"]["estado"] == "DEROGADO" and arts["4"]["vigente_hasta"] == date(2023, 8, 11)
    assert arts["PRIMERO transitorio"]["desde"] == date(2014, 1, 9)


def test_frase_de_vigencia_que_nadie_reviso(ley) -> None:
    otra = _parte("SEGUNDO", "2014-01-09", "Artículo segundo.- El artículo 3 comenzará a regir en dos años.", "transitorio")
    with pytest.raises(ValueError, match="habla de vigencia"):
        leer(CFG, ley(_parte("1", "2014-01-09", "Artículo 1º.- Uno."), FINAL, otra))


def test_frase_de_vigencia_que_ya_no_esta(ley) -> None:
    with pytest.raises(ValueError, match="ya no está en la fuente"):
        leer(CFG, ley(_parte("1", "2014-01-09", "Artículo 1º.- Uno.")))


def test_el_texto_debe_coincidir_con_la_pagina(ley) -> None:
    """El XML mezcla las notas al margen con el texto; la página de LeyChile las separa y sirve para comprobarlo."""
    copia = ley(_parte("1", "2014-01-09", "Artículo 1º.- Regla. Las multas prescriben."), _parte("2", "2014-01-09", "Artículo 2º.- Otra. b) y c) prescriben."), FINAL)
    huellas = [huella_texto("Regla. Las multas prescriben."), huella_texto("Otra. Las multas prescriben."),
               huella_texto("La presente ley entrará en vigencia nueve meses después de su publicación.")]
    (copia / "pagina_huellas.json").write_text(json.dumps({"7": huellas}), encoding="utf-8")
    arts = {a["numero"]: a for a in leer(CFG, copia)}
    assert not arts["1"]["requiere_cotejo"] and not arts["PRIMERO transitorio"]["requiere_cotejo"]
    assert arts["2"]["requiere_cotejo"] and "no coincide" in arts["2"]["nota_vigencia"]
    (copia / "completos.json").write_text(json.dumps([{"idNorma": 7, "articulo": "2", "texto": "Artículo 2º.- Otra. Las multas prescriben."}]), encoding="utf-8")
    assert not {a["numero"]: a for a in leer(CFG, copia)}["2"]["requiere_cotejo"]


def test_articulo_que_la_fuente_entrega_cortado(ley) -> None:
    """El servicio de LeyChile deja a medias algunos artículos (Ley 19.971, art. 14: «conforme a lo dispuesto en este artí»)."""
    copia = ley(_parte("1", "2014-01-09", "Artículo 1º.- Uno. Si renuncia conforme a este artí"), _parte("2", "2014-01-09", "Artículo 2º.- Dos. Rige."), FINAL)
    arts = {a["numero"]: a for a in leer(CFG, copia)}
    assert arts["1"]["requiere_cotejo"] and "cortado" in arts["1"]["nota_vigencia"]
    assert not arts["2"]["requiere_cotejo"]
    vivo = {a["numero"]: a for a in leer_xml_cl((copia / "7.xml").read_bytes())["articulos"]}
    assert "cortado" in vivo["1"]["notas_vigencia"][0] and "notas_vigencia" not in vivo["2"]


def test_decreto_que_repite_los_numeros_de_la_ley_que_aprueba(ley) -> None:
    """El DL 824 tiene un artículo 2 propio y otro dentro de la Ley sobre Impuesto a la Renta."""
    cfg = {**CFG, "quitar_del_numero": r" ?\(DEL ART 1\)", "renombrar": [r"^(\d+)$", r"\1 del decreto ley"]}
    arts = {a["slug"]: a for a in leer(cfg, ley(_parte("2 (DEL ART 1)", "2014-01-09", "Artículo 2°.- Renta."), _parte("2", "2014-01-09", "Artículo 2°.- Rige."), FINAL))}
    assert arts["2"]["texto"] == "Renta." and arts["2-del-decreto-ley"]["texto"] == "Rige."


def test_encabezado_con_guion_y_derogacion_de_la_tabla_oficial(ley) -> None:
    cfg = {**CFG, "articulos": {"2": {"derogado": date(2020, 1, 1)}}}
    arts = {a["numero"]: a for a in leer(cfg, ley(_parte("18 A", "2014-01-09", "Artículo 18-A.- La demanda monitoria."),
                                                  _parte("2", "2020-03-01", "Artículo 2º.- Derogado.", derogado="derogado"),
                                                  _parte("3", "2014-01-09", "Artículo 3.o Los contratos."), _parte("4", "2014-01-09", "Art.4.o Son contrarios."),
                                                  _parte("5", "2014-01-09", "Art. 5. - Las prácticas."), _parte("6", "2014-01-09", "DEROGADO.-"), _parte("145 L", "2014-01-09", "Artículo 145-L. Eliminado."),
                                                  _parte("211 A", "2014-01-09", "Art. 211-A.- Las personas."), FINAL))}
    assert [arts[n]["texto"] for n in ("3", "4", "5", "211 A")] == ["Los contratos.", "Son contrarios.", "Las prácticas.", "Las personas."]
    assert arts["6"]["estado"] == arts["145 L"]["estado"] == "DEROGADO"
    assert arts["18 A"]["texto"] == "La demanda monitoria."
    assert arts["2"]["desde"] == arts["2"]["vigente_hasta"] == date(2020, 1, 1) and not arts["2"]["requiere_cotejo"]


def test_transitorios_con_fecha_propia(ley) -> None:
    arts = {a["numero"]: a for a in leer({**CFG, "transitorios": date(2014, 2, 8)}, ley(_parte("1", "2014-01-09", "Artículo 1º.- Uno."), FINAL))}
    assert arts["PRIMERO transitorio"]["desde"] == date(2014, 2, 8)


# Resumen de un acuerdo entre bolsas cuyo texto oficial no se encontró: lo dice su ficha y queda por cotejar
SIN_ENLACE = {"mila/acuerdo/2010-bolsas"}


def test_cada_norma_enlaza_a_su_fuente_y_sus_fechas_son_las_de_fuentes() -> None:
    fuentes = {n: c for pais in ("colombia", "chile") for n, c in yaml.safe_load((RAIZ / "fuentes" / f"{pais}.yaml").read_text(encoding="utf-8")).items()}
    from iusgraph.models import enlace_oficial

    for md in sorted((RAIZ / "vault" / "normas").glob("*/norma.md")):
        fm = yaml.safe_load(md.read_text(encoding="utf-8").split("---", 2)[1])
        if not enlace_oficial(fm):
            assert fm["id"] in SIN_ENLACE and fm.get("requiere_cotejo"), f"{fm['id']} no enlaza a su fuente oficial"
        if c := fuentes.get(md.parent.name):
            assert (str(fm["fecha_publicacion"]), str(fm["vigente_desde"])) == (str(c["publicada"]), str(c["rige"])), fm["id"]


@pytest.mark.parametrize("texto", ["Art. 31 (32). Derogado.", "Art. 645. (802). Derogado.", "ART. 366 quinquies. Derogado.", "ART. 411 sexies.- Derogado.",
                                   "Artículo 145-L. Eliminado.", "Artículo 5º.- Suprimido.", "Derogado.", "(32). Derogado."])
def test_derogado_con_su_encabezado(texto: str) -> None:
    """Códigos Penal y de Procedimiento Civil: salían vigentes con el texto «Derogado.»."""
    from iusgraph.fuentes_vivo import es_texto_derogado

    assert es_texto_derogado(texto)
    assert not es_texto_derogado(texto + " Con todo, seguirá aplicándose a los contratos anteriores.")
    assert not es_texto_derogado("Art. 7 (8). El reglamento quedará derogado.")


def test_otra_ley_dentro_de_un_codigo(ley) -> None:
    """Código de Comercio: el Libro IV muestra la Ley 18.175, con su propio artículo 1."""
    def libro(n: str, *partes: str) -> str:
        return f'<EstructuraFuncional tipoParte="Libro"><Texto>LIBRO {n} De las cosas</Texto><EstructurasFuncionales>{"".join(partes)}</EstructurasFuncionales></EstructuraFuncional>'

    copia = ley(libro("I", _parte("1", "2014-01-09", "Artículo 1º.- Objeto. El Código rige las obligaciones.")),
                libro("IV", _parte("1", "2014-01-09", "Artículo 1º.- Derogado.", derogado="derogado")), FINAL)
    assert [a["slug"] for a in leer({**CFG, "sin_partes": ["libro-iv"]}, copia)][:1] == ["1"]
    assert len(leer({**CFG, "sin_partes": ["libro-iv"]}, copia)) == 2 and len(leer(CFG, copia)) == 3
    with pytest.raises(ValueError, match="ya no está en la fuente"):
        leer({**CFG, "sin_partes": ["libro-i/titulo-x"]}, copia)


def test_derogado_con_el_numero_antiguo(ley) -> None:
    """Código de Procedimiento Civil, art. 31: el lector quita «Art. 31» antes de mirar si está derogado."""
    arts = {a["numero"]: a for a in leer(CFG, ley(_parte("31", "2023-05-10", "Art. 31 (32). Derogado."), FINAL))}
    assert arts["31"]["estado"] == "DEROGADO" and arts["31"]["desde"] == date(2023, 8, 11)
