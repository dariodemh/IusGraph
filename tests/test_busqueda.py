"""Una pregunta en lenguaje común debe llegar al artículo que la responde."""

from __future__ import annotations

from pathlib import Path

import pytest

from iusgraph import jurisdicciones, proyecto
from iusgraph.busqueda import _comienzo, _frases, _palabras, _precision, _raiz, conceptos, epigrafe, paises_nombrados
from iusgraph.citado import nombres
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


@pytest.mark.parametrize("pregunta, esperado", [
    ("art. 2 de la Ley de Títulos Valores", ["pe/ley/1/art/2"]),
    ("según la Ley 5, ¿qué dice el artículo 9?", ["pe/ley/5/art/9"]),
    ("artículos 7 y 9 de la Ley del Procedimiento Administrativo", ["pe/ley/5/art/7", "pe/ley/5/art/9"]),
    ("artículo 10 de la Ley de datos y artículo 5 de la Ley de barreras", ["pe/ley/6/art/10", "pe/ley/4/art/5"]),
    ("artículo 9.2 de la Ley 5", ["pe/ley/5/art/9"]),
])
def test_el_articulo_citado_por_su_numero_sale_primero(db: Path, pregunta: str, esperado: list[str]):
    ids = [r["articulo"]["id"].split("@")[0] for r in consultar_concepto(db, pregunta)["resultados"]]
    assert ids[: len(esperado)] == esperado


def test_avisa_cuando_no_esta_lo_que_se_pide(db: Path):
    r = consultar_concepto(db, "artículo 36 de la Ley 100 de 1993")
    assert "no tiene la norma" in r["aviso"] and "ley 100 de 1993" in r["aviso"]
    assert "no tiene el artículo 77" in consultar_concepto(db, "artículo 77 de la Ley de datos")["aviso"]
    r = consultar_concepto(db, "divorcio en España")
    assert "todavía no tiene normas de España" in r["aviso"] and r["resultados"] == [] and not r["vacios"]["vacios"]
    assert "aviso" not in consultar_concepto(db, "¿Qué es una barrera burocrática?")


def test_nombres_de_una_norma_y_epigrafe_del_articulo_que_no_lo_trae():
    assert "ley general de bancos" in nombres("DFL 3 (Chile) — Ley General de Bancos")
    assert nombres("Constitución (Colombia)") == []  # una sola palabra no identifica una norma
    assert epigrafe("Artículo 135", "Artículo 135\n\nNo podrán registrarse como marcas los signos que:\n\na) …") == "No podrán registrarse como marcas los signos que:"
    assert epigrafe("Alcance", "Artículo 1.- Alcance\n\nTexto") == "Alcance"


def test_las_preguntas_reales_apuntan_a_articulos_bien_escritos():
    import yaml

    from iusgraph.models import CANONICAL_ID_PATTERNS

    casos = yaml.safe_load((Path(__file__).parent / "preguntas.yaml").read_text(encoding="utf-8"))
    assert len(casos) >= 30
    for c in casos:
        for x in c["espera"]:
            assert CANONICAL_ID_PATTERNS["articulo"].match(f"{x}@2020-01-01"), c


def test_las_palabras_de_relleno_no_pesan():
    # «hago» y «salió» casi no aparecen en las leyes: contarlas dejaba fuera la respuesta
    from iusgraph.busqueda import conceptos

    assert conceptos("¿Qué hago si el producto salió fallado?") == conceptos("producto fallado")
    assert conceptos("¿qué hago si me despiden?") and "extincion del contrato de trabajo" in conceptos("me despiden")[0]
