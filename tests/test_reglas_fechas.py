"""Reglas de fecha y de limpieza que salieron de la cuarta medición de precisión."""

import re
from pathlib import Path

import yaml

from iusgraph.consolidacion import _corregir_rotulos, _limpiar
from iusgraph.fuentes_vivo import leer_xml_cl

RAIZ = Path(__file__).parents[1]


def test_articulo_con_letra_despues_del_punto():
    t = "Artículo 36.- A. Procedimientos estandarizados\n\n36-A.1 Mediante decreto supremo se aprueban."
    assert _corregir_rotulos(t).startswith("Artículo 36-A.-")
    t = "Artículo 7.- A. Las partes\n\nPueden pactar."
    assert _corregir_rotulos(t) == t


def test_titulo_siguiente_con_su_nota():
    t = "228.2 Son actos que agotan la vía.\n\nDel procedimiento trilateral y del procedimiento sancionador\n\n(Denominación modificada por el artículo 3 del Decreto Legislativo Nº 1272)"
    assert _limpiar(t.split("\n")).strip() == "228.2 Son actos que agotan la vía."


def test_transitorios_que_leychile_no_marca():
    parte = lambda tipo, texto, dentro="", nombre="": (f'<EstructuraFuncional transitorio="no transitorio" tipoParte="{tipo}" fechaVersion="2023-01-04" derogado="no derogado"><Texto>{texto}</Texto>'
                                                      f"<Metadatos><NombreParte>{nombre}</NombreParte></Metadatos><EstructurasFuncionales>{dentro}</EstructurasFuncionales></EstructuraFuncional>")
    xml = ('<?xml version="1.0" encoding="UTF-8"?><Norma xmlns="http://www.leychile.cl/esquemas" normaId="1" fechaVersion="2023-01-04"><Identificador fechaPublicacion="2023-01-04"><TiposNumeros><TipoNumero><Tipo>Ley</Tipo><Numero>1</Numero></TipoNumero></TiposNumeros></Identificador>'
           "<EstructurasFuncionales>" + parte("Artículo", "Artículo 1.- Regla.", nombre="1")
           + parte("Título", "     Disposiciones transitorias", parte("Artículo", "Artículo primero.- Esta ley rige desde su publicación.", nombre="primero")) + "</EstructurasFuncionales></Norma>")
    assert [a["numero"] for a in leer_xml_cl(xml.encode())["articulos"]] == ["1", "primero transitorio"]


def test_las_reglas_por_numero_dicen_en_que_se_apoyan():
    for pais in ("colombia", "chile"):
        normas = yaml.safe_load((RAIZ / f"fuentes/{pais}.yaml").read_text(encoding="utf-8"))
        for norma, cfg in normas.items():
            if not isinstance(cfg, dict):
                continue
            for n, regla in {**(cfg.get("articulos") or {}), **(cfg.get("por_numero") or {})}.items():
                if isinstance(regla, dict):
                    assert regla.get("cita") or regla.get("nota") or regla.get("duda") or regla.get("norma"), f"{norma} {n}: sin respaldo"


def test_nota_aclaratoria_no_se_mezcla_con_la_constitucion():
    fuente = (RAIZ / "src/iusgraph/fuentes_externas.py").read_text(encoding="utf-8")
    patron = re.search(r'bruto = re\.sub\(r"(\(\?m\)[^"]*Nota Aclaratoria[^"]*)"', fuente)[1]
    t = "Los límites son los establecidos.\n\nNota Aclaratoria\n\nInciso corregido según Aclaración publicada en la Gaceta No. 125\n\nForman parte de Colombia las islas."
    assert re.sub(r"\n{2,}", "\n\n", re.sub(patron, "", t)) == "Los límites son los establecidos.\n\nForman parte de Colombia las islas."
