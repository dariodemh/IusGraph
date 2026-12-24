"""Reescribe las normas de Colombia y Chile desde las copias guardadas de la fuente oficial.

  python scripts/regenerar_externas.py --copias corpus_full/_fuentes/2026-12-24/co            # todas
  python scripts/regenerar_externas.py --copias DIR --descargar co-ley-256-1996               # baja lo que falte
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from iusgraph.regenerar import cargar, descargar, regenerar  # noqa: E402


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("normas", nargs="*", help="carpetas (co-ley-256-1996); ninguna = todas")
    p.add_argument("--copias", type=Path, required=True)
    p.add_argument("--pais", choices=("colombia", "chile"), default="colombia")
    p.add_argument("--corpus", type=Path, default=ROOT / "corpus_full" / "vault")
    p.add_argument("--descargar", action="store_true")
    a = p.parse_args()
    fuentes, fallos = cargar(ROOT / "fuentes" / f"{a.pais}.yaml"), 0
    for nombre in a.normas or fuentes:
        try:
            if a.descargar:
                descargar(fuentes[nombre], a.copias)
            print(nombre, regenerar(nombre, fuentes[nombre], a.copias, a.corpus, ROOT / "vault"))
        except ValueError as e:
            fallos += 1
            print(f"{nombre}: NO SE ESCRIBIÓ. {e}")
    return 1 if fallos else 0


if __name__ == "__main__":
    raise SystemExit(main())
