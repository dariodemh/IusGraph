"""XML de LeyChile con las notas del editor en una columna a la derecha y decretos que refunden varias leyes."""

from datetime import date

import pytest

from iusgraph import fuentes_vivo as f
from iusgraph.regenerar import leer_cl

NS = "http://www.leychile.cl/esquemas"


def _con_nota(texto: str, nota: str) -> str:
    return texto.ljust(68) + nota


def _xml(*partes: tuple[str, str, str]) -> bytes:
    """partes: (NombreParte, TituloParte, texto)."""
    cuerpo = "".join(
        f'<EstructuraFuncional tipoParte="Artículo" fechaVersion="2000-05-30" derogado="no derogado" transitorio="{"transitorio" if "TRANSIT" in t else "no transitorio"}" idParte="{i}">'
        f"<Texto>{x}</Texto><Metadatos><NombreParte>{n}</NombreParte><TituloParte>{t}</TituloParte></Metadatos></EstructuraFuncional>"
        for i, (n, t, x) in enumerate(partes)
    )
    return f'<Norma xmlns="{NS}" fechaVersion="2000-05-30">{cuerpo}</Norma>'.encode()


def test_la_columna_de_notas_se_corta_solo_si_se_pide() -> None:
    crudo = "\n".join(
        [
            _con_nota("     Artículo 1º.- La nacionalidad se pierde por", "CPR Art. 11° D.O."),
            _con_nota("renuncia ante autoridad chilena.", "24.10.1980"),
            _con_nota("", "LEY N° 20.050 Art."),
            "        CPR Art. 32° N° 18",
            "     El          CPR Art. 19° N° 9 ",
            "Estado protege la salud.",
        ]
    )
    assert f.quitar_columna_de_notas(crudo).split("\n") == [
        "     Artículo 1º.- La nacionalidad se pierde por",
        "renuncia ante autoridad chilena.",
        "     El",
        "Estado protege la salud.",
    ]
    xml = _xml(("1", "", crudo))
    assert "24.10.1980" not in f.leer_xml_cl(xml, columna=True)["articulos"][0]["texto"]
    assert "CPR Art" not in f.leer_xml_cl(xml, columna=True)["articulos"][0]["texto"]


def test_numero_del_titulo_encabezado_ordinal_y_guion_con_espacio() -> None:
    arts = f.leer_xml_cl(
        _xml(
            ("", "DISPOSICIÓN TRANSITORIA QUINCUAGÉSIMA PRIMERA", "QUINCUAGÉSIMA PRIMERA.- Uno."),
            ("VIGÉSIMA", "DISPOSICIÓN TRANSITORIA VIGÉSIMA", "VIGÉSIMA.- Dos."),
            ("1792- 5", "", "Art. 1792-5. Tres."),
        )
    )["articulos"]
    assert [a["numero"] for a in arts] == ["QUINCUAGÉSIMA PRIMERA transitorio", "VIGÉSIMA transitorio", "1792-5"]
    assert arts[0]["texto"] == "Uno." and arts[1]["texto"] == "Dos."


def test_solo_del_numero_toma_una_ley_del_decreto_que_refunde(tmp_path) -> None:
    (tmp_path / "9.xml").write_bytes(_xml(("1 (DEL ART. 2)", "", "Del Código."), ("1 (DEL ART. 3)", "", "De otra ley."), ("58 BIS", "", "Del Código.")))
    cfg = {
        "id_bcn": 9,
        "publicada": date(2000, 5, 30),
        "rige": date(2000, 5, 30),
        "solo_del_numero": r"(?i)\(del art\.? 2\)|^58 (bis|ter)$",
        "quitar_del_numero": r"(?i)\s*\(del art\.? 2\)",
    }
    assert [a["numero"] for a in leer_cl(cfg, tmp_path)] == ["1", "58 BIS"]


def test_une_las_palabras_partidas_sin_tocar_las_demas(tmp_path) -> None:
    (tmp_path / "9.xml").write_bytes(_xml(("1", "", "Los tribunale s de la tribunales.")))
    cfg = {"id_bcn": 9, "publicada": date(2000, 5, 30), "rige": date(2000, 5, 30), "versiones": [], "palabras_partidas": {"1": ["tribunale s"]}}
    assert leer_cl(cfg, tmp_path)[0]["texto"] == "Los tribunales de la tribunales."
    with pytest.raises(ValueError, match="ya no aparece"):
        leer_cl({**cfg, "palabras_partidas": {"1": ["fís ica"]}}, tmp_path)
