"""Una pregunta en lenguaje común debe llegar al artículo que la responde."""

from __future__ import annotations

from pathlib import Path

import pytest

from iusgraph import jurisdicciones, proyecto
from iusgraph.busqueda import _comienzo, _frases, _palabras, _precision, _raiz, conceptos, paises_nombrados
from iusgraph.compiler import compile_vault
from iusgraph.consultas import consultar_concepto
from iusgraph.crear import crear_proyecto
from iusgraph.ingesta_externa import importar


@pytest.fixture(scope="module")
def db(tmp_path_factory) -> Path:
    raiz = tmp_path_factory.mktemp("p") / "pe"
    crear_proyecto(raiz, "pe")
    filas = [
        ("1", "Ley de Títulos Valores", "1", "Contenido del Pagaré", "El Pagaré debe contener la denominación de Pagaré y la promesa incondicional de pagar."),
        ("1", "Ley de Títulos Valores", "2", "Lugar de pago", "El deudor debe pagar en el lugar señalado; pagar antes, pagar después o pagar en partes."),
        ("2", "Reglamento de Financiamiento Participativo", "3", "Autorización", "La sociedad solicita autorización para operar una plataforma de financiamiento participativo."),
        ("3", "Código de vecindad", "4", "Pozos", "Se prohíbe abrir pozos que dañen la propiedad vecina. Quien puede abrir, abrir y abrir responde."),
        ("4", "Ley de barreras", "5", "Denuncia", "La barrera burocrática se denuncia. Barrera burocrática y barrera burocrática."),
        ("5", "Ley del Procedimiento Administrativo", "7", "Plazo máximo del procedimiento administrativo", "La resolución se dicta en no más de treinta días hábiles."),
        ("5", "Ley del Procedimiento Administrativo", "8", "Colaboración entre entidades", "Las entidades públicas colaboran entre sí. Una entidad pública responde a otra entidad pública en el tiempo que acuerden."),
        ("5", "Ley del Procedimiento Administrativo", "9", "Recurso de apelación", "Se interpone en quince días."),
        ("6", "Ley de datos", "10", "Derecho de rectificación", "El titular corrige sus datos personales."),
        ("4", "Ley de barreras", "6", "Definiciones", "Barrera burocrática: exigencia, requisito o prohibición que condiciona el acceso al mercado."),
    ]
    (raiz / "f.csv").write_text("n,t,a,e,x\n" + "\n".join(",".join(f'"{c}"' for c in f) for f in filas), encoding="utf-8")
    r = importar(raiz / "vault", "tabla", {"mapeo": {
        "origen": str(raiz / "f.csv"), "pais": "pe", "fijos": {"tipo": "Ley", "fecha_publicacion": "2020-01-01"},
        "columnas": {"numero": "n", "titulo": "t", "articulo": "a", "epigrafe": "e", "texto": "x"}}})
    assert r["ok"], r
    compile_vault(raiz / "vault", raiz / "dist")
    yield raiz / "dist/iusgraph.db"
    jurisdicciones.reiniciar()
    proyecto._actual = proyecto.OFICIAL


@pytest.mark.parametrize("pregunta, esperado", [
    ("¿Qué debe tener un pagaré para ser válido?", "pe/ley/1/art/1"),
    ("¿Quién puede abrir una plataforma de crowdfunding?", "pe/ley/2/art/3"),
    ("¿Qué es una barrera burocrática?", "pe/ley/4/art/6"),
    ("¿En cuánto tiempo debe responderme una entidad pública?", "pe/ley/5/art/7"),
    ("¿Cómo apelo?", "pe/ley/5/art/9"),
    ("derechos ARCO", "pe/ley/6/art/10"),
])
def test_la_pregunta_llega_al_articulo(db: Path, pregunta: str, esperado: str):
    ids = [r["articulo"]["id"].split("@")[0] for r in consultar_concepto(db, pregunta)["resultados"]]
    assert ids and ids[0] == esperado


def test_pais_nombrado_filtra_y_no_cuenta_como_palabra(db: Path):
    assert paises_nombrados("cláusulas abusivas en Chile") == ["cl"]
    assert "chile" not in _palabras("cláusulas abusivas en Chile")
    assert consultar_concepto(db, "pagaré en Chile")["resultados"] == []


def test_familias_y_frases_que_son_un_solo_concepto():
    assert _comienzo("notificar") == _comienzo("notificación".replace("ó", "o")) == "notifica"
    cs = conceptos("¿Qué hace una entidad pública?")
    assert len(cs) == 1 and '"procedimiento administrativo"' in cs[0]
    assert _precision("Causales de nulidad", ("nulidad", "causa")) == 1.0 and _precision("", ("x",)) == 0.0


def test_raices_frases_y_preguntas_vacias(db: Path):
    assert (_raiz("cambiarme"), _raiz("comisiones"), _raiz("clausulas"), _raiz("libro")) == ("cambiar", "comision", "clausula", "libro")
    assert _frases("el secreto bancario") == ['"secreto bancario"'] and _frases("tasa de interés") == ['"tasa de interes"']
    assert conceptos("¿qué dice la ley?") == [] and consultar_concepto(db, "¿?")["resultados"] == []
    assert consultar_concepto(db, 'comillas " OR ( * raras')["pregunta"]
