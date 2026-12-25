"""Cada lector de jurisprudencia se comprueba con sentencias guardadas y respuestas escritas a mano desde la página oficial."""

import gzip
import re
from pathlib import Path

import pytest
import yaml

from iusgraph.avisos import es_oficial
from iusgraph.conectores import jurisprudencia as J
from iusgraph.conectores.jurisprudencia import fecha_en, comprobar, ficha, lectores, revisar_codigo

MUESTRAS = Path(__file__).parent / "muestras" / "jurisprudencia"
LECTORES = lectores()
CASOS = [(n, d) for n in LECTORES for d in sorted((MUESTRAS / n).glob("*")) if d.is_dir()]


def _plano(t: str) -> str:
    return re.sub(r"\s+", " ", t.replace("\u2011", "-")).strip()


def _copias(d: Path) -> dict[str, bytes]:
    return {p.stem: gzip.decompress(p.read_bytes()) for p in d.glob("*.gz")}


@pytest.mark.parametrize("nombre", LECTORES)
def test_el_lector_esta_completo(nombre):
    l = LECTORES[nombre]
    archivo = Path(J.__file__).parent / f"{nombre}.py"
    assert archivo.exists(), "el nombre del lector tiene que ser el de su archivo"
    assert nombre.startswith(l.pais + "_") and l.organo and l.codigo and l.ejemplo
    assert l.condiciones.startswith("https://"), "falta la página donde el sitio dice qué permite"
    assert l.dominios and all(es_oficial(f"https://{d}/", l.pais) for d in l.dominios), "algún sitio no es oficial de ese país"
    assert all(J._anfitrion_permitido(p.url, l.dominios) for p in l.direcciones(l.ejemplo).values())
    assert l.enlace(l.ejemplo).startswith("https://")
    assert revisar_codigo(archivo.read_text(encoding="utf-8")) == []
    assert len([1 for n, _ in CASOS if n == nombre]) >= 3, "hacen falta tres sentencias de muestra"


@pytest.mark.parametrize("nombre,carpeta", CASOS, ids=[f"{n}-{d.name}" for n, d in CASOS])
def test_lee_lo_que_dice_la_fuente(nombre, carpeta):
    l, copias = LECTORES[nombre], _copias(carpeta)
    e = yaml.safe_load((carpeta / "esperado.yaml").read_text(encoding="utf-8"))
    assert all(e.get(k) for k in ("numero", "fecha", "expediente", "decision_empieza", "decision_termina")), "completa esperado.yaml"
    r = l.leer(e["numero"], copias)
    decision = _plano(" ".join(r.decision))
    assert r.fecha == str(e["fecha"])
    assert _plano(r.expediente) == _plano(e["expediente"])
    assert decision.startswith(_plano(e["decision_empieza"]))
    assert decision.endswith(_plano(e["decision_termina"]))
    assert comprobar(r, copias) == []
    archivo, texto = ficha(l, e["numero"], r, ["materia/constitucional"])
    fm = yaml.safe_load(texto.split("---\n")[1])
    assert archivo.endswith(".md") and fm["fecha_resolucion"] == r.fecha and fm["url_oficial"].startswith("https://")


def test_se_nota_si_el_lector_cambia_algo():
    nombre, carpeta = CASOS[0]
    l, copias = LECTORES[nombre], _copias(carpeta)
    numero = yaml.safe_load((carpeta / "esperado.yaml").read_text(encoding="utf-8"))["numero"]
    for campo, malo in (("fecha", "2001-01-01"), ("fecha", "2999-01-01"), ("expediente", "X-1"), ("decision", ["Declarar lo contrario."]), ("decision", []), ("temas", ["Un tema inventado"])):
        r = l.leer(numero, copias)
        setattr(r, campo, malo)
        assert comprobar(r, copias), campo


def test_se_nota_si_falta_un_parrafo_o_se_pegan_palabras():
    carpeta = MUESTRAS / "ue_tribunal_justicia" / "c-131-12"
    l, copias = LECTORES["ue_tribunal_justicia"], _copias(carpeta)
    r = l.leer("62012CJ0131", copias)
    entera = list(r.decision)
    r.decision = entera[:1] + entera[2:]
    assert any("no van seguidos" in f for f in comprobar(r, copias))
    r.decision = [entera[0], entera[1].replace(" en el ", " enel ", 1), *entera[2:]]
    assert any("pegadas" in f for f in comprobar(r, copias))


def test_un_lector_no_toca_la_red_ni_el_disco():
    for malo in ("import os", "import urllib.request", "from ...intra import extractor", "open('x')", "eval('1')", "().__class__.__bases__", "x = 1 +"):
        assert revisar_codigo(malo), malo
    assert revisar_codigo("import re\nfrom . import Pagina\nfrom ..base import limpiar\n") == []


def test_solo_baja_de_los_sitios_declarados():
    dominios = ("tribunal.gov.co",)
    assert J._anfitrion_permitido("https://www.tribunal.gov.co/x", dominios)
    for otra in ("https://tribunal.gov.co.malo.com/x", "https://malotribunal.gov.co/x", "file:///c:/x", "ftp://tribunal.gov.co/x"):
        assert not J._anfitrion_permitido(otra, dominios), otra


@pytest.mark.parametrize("texto, fecha", [
    ("Bogotá D.C., catorce (14) de febrero de dos mil uno (2.001).", "2001-02-14"),
    ("octubre primero (1°) de mil novecientos noventa y dos (1.992).", "1992-10-01"),
    ("Santa Fe de Bogotá, 29 de febrero de mil novecientos noventa y seis.", "1996-02-29"),
    ("a los dos días del mes de febrero de mil novecientos noventa y cinco (1995).", "1995-02-02"),
    ("el 4 de mayo de dos mil veinticuatro", "2024-05-04"),
    ("Agosto treinta (30) de dos mil", "2000-08-30"),
])
def test_fechas_como_las_escriben_los_tribunales(texto, fecha):
    assert fecha_en(texto) == fecha


@pytest.mark.parametrize("parrafo, queda, sale", [
    ("Remítase el expediente a la Presidencia para los efectos del artículo 167 de la Constitución.", "", "artículo 167"),
    ("Declarar EXEQUIBLE el artículo 5 de la Ley 10 de 1990 e INHIBIRSE sobre el artículo 6 de la misma ley.", "artículo 5", "artículo 6"),
    ("Declarar EXEQUIBLE el artículo 5, expedido según el artículo 76 de la Constitución Política de 1886.", "artículo 5", "artículo 76"),
])
def test_solo_se_enlaza_lo_que_el_tribunal_decide(parrafo, queda, sale):
    t = J._lo_que_decide(parrafo, "co")
    assert len(t) == len(parrafo) and queda in t and sale not in t


def test_fuera_de_colombia_esas_palabras_no_son_un_tramite():
    p = "El artículo 7 se opone a que el juez remita el asunto para los efectos del artículo 9."
    assert J._lo_que_decide(p, "ue") == p


def _pagina_tc(*renglones: str) -> dict[str, bytes]:
    cuerpo = "".join(f"<p>{x}</p>" for x in ("EXP. N.° 00001-2020-PI/TC", "En Lima, a los 2 días del mes de setiembre de 2020, el Tribunal Constitucional", *renglones))
    return {"sentencia.htm": f"<html><body>{cuerpo}</body></html>".encode()}


_PROPIO = ("Por estos fundamentos, el Tribunal Constitucional, con la autoridad que le confiere la Constitución Política del Perú", "HA RESUELTO")


def _leer_tc(*renglones: str):
    return LECTORES["pe_tribunal_constitucional"].leer("2020/00001-2020-AI.htm", _pagina_tc(*renglones))


@pytest.mark.parametrize("renglones", [
    # solo el «Ha resuelto» citado de otra sentencia
    ("(…)", "HA RESUELTO", "(…)", "Declarar FUNDADA la demanda.", "Publíquese y notifíquese."),
    # la cita trae hasta la fórmula, pero está cortada con «(…)»
    (*_PROPIO, "(…)", "Declarar FUNDADA la demanda.", "Publíquese y notifíquese."),
    # solo el que propone un voto
    ("VOTO SINGULAR DEL MAGISTRADO PÉREZ", *_PROPIO, "Declarar FUNDADA la demanda.", "S."),
    # dos distintos: no se sabe cuál es el suyo
    (*_PROPIO, "Declarar FUNDADA la demanda.", "SS.", *_PROPIO, "Declarar INFUNDADA la demanda.", "SS."),
    # cuenta los votos y no dice qué salió
    ("La votación fue la siguiente:", "Tres magistrados votaron por una cosa y tres por otra.", "SS.", *_PROPIO, "Declarar FUNDADA la demanda.", "SS."),
])
def test_tc_peru_prefiere_el_error_a_una_decision_ajena(renglones):
    with pytest.raises(ValueError):
        _leer_tc(*renglones)


def test_tc_peru_toma_la_suya_y_no_la_que_cita():
    r = _leer_tc("(…)", "HA RESUELTO", "(…)", "Declarar FUNDADA la otra demanda.", "(…)", *_PROPIO, "Declarar INFUNDADA la demanda.", "Publíquese y notifíquese.")
    assert r.decision == ["Declarar INFUNDADA la demanda."] and r.fecha == "2020-09-02"
    assert comprobar(r, _pagina_tc(*_PROPIO, "Declarar INFUNDADA la demanda.")) == []  # «setiembre» también es un mes


def test_los_articulos_de_una_constitucion_anterior_no_se_enlazan():
    p = "De conformidad con el artículo 186°, inciso 7), de la Constitución Política de 1979 y el artículo 102°, inciso 7), de la vigente Constitución."
    t = J._lo_que_decide(p, "pe")
    assert len(t) == len(p) and "186" not in t and "102" in t


def test_se_lee_una_pagina_guardada_sin_bajar_nada(tmp_path, monkeypatch):
    import importlib.util

    ruta = Path(__file__).resolve().parents[1] / "scripts" / "jurisprudencia.py"
    espec = importlib.util.spec_from_file_location("guion_jurisprudencia", ruta)
    guion = importlib.util.module_from_spec(espec)
    espec.loader.exec_module(guion)
    monkeypatch.setattr(guion, "bajar", lambda *a: pytest.fail("con --pagina no se baja nada"))
    monkeypatch.setattr(guion, "_base", lambda db: None)
    pagina = tmp_path / "guardada.htm"
    pagina.write_bytes(_copias(MUESTRAS / "pe_tribunal_constitucional" / "00001-2022-ai")["sentencia.htm"])
    orden = ["leer", "pe_tribunal_constitucional", "2022/00001-2022-AI.htm", "--pagina", str(pagina)]
    assert guion.main([*orden, "--escribir", "--materias", "materia/constitucional", "--destino", str(tmp_path)]) == 0
    assert "fecha_resolucion: '2022-11-24'" in (tmp_path / "pe-tribunal-constitucional-00001-2022-ai.md").read_text(encoding="utf-8")
    with pytest.raises(SystemExit):
        guion.main([*orden, str(pagina)])  # dos archivos para un número
