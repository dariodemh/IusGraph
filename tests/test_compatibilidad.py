"""El proyecto corre en Python 3.11 (GitHub, el servidor); quien programa puede tener uno más nuevo que acepta más cosas."""

import sys
import tokenize
from pathlib import Path

import pytest

RAIZ = Path(__file__).parents[1]
ARCHIVOS = [p for d in ("src", "scripts", "deploy", "tests") for p in sorted((RAIZ / d).rglob("*.py")) if "__pycache__" not in p.parts]


@pytest.mark.skipif(sys.version_info < (3, 12), reason="en 3.11 basta con importar")
def test_expresiones_dentro_de_un_texto_validas_en_python_3_11():
    malos = []
    for p in ARCHIVOS:
        abiertos: list[str] = []
        with p.open("rb") as f:
            for t in tokenize.tokenize(f.readline):
                if t.type == tokenize.FSTRING_START:
                    comillas = t.string.lstrip("rRfFbB")
                    if comillas in abiertos:
                        malos.append(f"{p.relative_to(RAIZ)}:{t.start[0]}: comillas repetidas dentro de una expresión")
                    abiertos.append(comillas)
                elif t.type == tokenize.FSTRING_END:
                    abiertos.pop()
                elif abiertos and t.type == tokenize.STRING:
                    resto = t.string.lstrip("rRbBuU")
                    if any(resto.startswith(c) for c in abiertos) or "\\" in t.string:
                        malos.append(f"{p.relative_to(RAIZ)}:{t.start[0]}: {t.string[:40]}")
    assert not malos, "Python 3.11 no acepta esto; sáquelo a una variable:\n" + "\n".join(malos)


def test_las_solicitudes_aceptan_todos_los_campos_que_se_anuncian():
    """El modelo solo ve la lista de CAMPOS: un campo anunciado que la función no conoce hacía fallar la propuesta entera."""
    import inspect

    from iusgraph import proposals
    from iusgraph.compatibilidad import CAMPOS

    for bloque, funcion in (("proponer.normas_spij", proposals.proponer_solicitud_norma), ("proponer.normas_externas", proposals.proponer_solicitud_norma_externa)):
        assert set(CAMPOS[bloque]["properties"]) <= set(inspect.signature(funcion).parameters), bloque


def test_una_solicitud_incompleta_dice_que_le_falta(tmp_path):
    """Sin título o sin tipo, la llamada fallaba entera y el agente no sabía qué campo faltaba."""
    from iusgraph.proposals import proponer_solicitud_norma_externa

    vacio = {"normas": set(), "materias": set()}
    r = proponer_solicitud_norma_externa(tmp_path / "x.db", tmp_path, pais="es", norma_id="es/ley/50-1980", persistir=False, existing_ids=vacio)
    assert not r["aceptada"] and any("titulo" in e for e in r["errores"]) and any("tipo_dispositivo" in e for e in r["errores"])
