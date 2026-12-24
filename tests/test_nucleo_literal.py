"""El texto de las fichas es el de la fuente: sin resúmenes ni notas del editor. Las aclaraciones van en `nota_vigencia`."""

import re
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / "scripts"))
EDITOR = re.compile(r"(?i)\bSPIJ\b.{0,6}\bH\d{5,}|\bincluye además:|\b(?:texto|numeral) .{0,20}conforme a la ley n.{0,80}\bvigente desde\b|^\W*(?:resumen|extracto|sumilla)\s*:", re.MULTILINE)


def test_ninguna_ficha_del_nucleo_trae_notas_del_editor():
    malas = [str(p.relative_to(RAIZ)) for p in (RAIZ / "vault" / "normas").glob("*/*.md")
             if p.name != "norma.md" and EDITOR.search(p.read_text(encoding="utf-8").split("---", 2)[-1])]
    assert not malas


def test_palabras_con_una_nota_intercalada():
    from buscar_agregados import _con_notas_en_medio

    fuente = "los plazos de ley 21130 art 5 prescripción se suspenderán desde que la comisión inicie".split()
    donde = {}
    for i, w in enumerate(fuente):
        donde.setdefault(w, []).append(i)
    assert _con_notas_en_medio(fuente, donde, "plazos de prescripción se suspenderán".split())
    assert not _con_notas_en_medio(fuente, donde, "plazos de caducidad se suspenderán".split())
