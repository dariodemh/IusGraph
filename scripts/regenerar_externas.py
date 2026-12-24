"""Reescribe las normas de Colombia, Chile y España desde las copias guardadas de la fuente oficial.

  python scripts/regenerar_externas.py --copias corpus_full/_fuentes/2026-12-24/co            # todas
  python scripts/regenerar_externas.py --copias DIR --descargar co-ley-256-1996               # baja lo que falte
"""

from __future__ import annotations

import argparse
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from iusgraph.regenerar import ARCHIVOS, cargar, copias_recientes, descargar, regenerar  # noqa: E402


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("normas", nargs="*", help="carpetas (co-ley-256-1996); ninguna = todas")
    p.add_argument("--copias", type=Path, help="carpeta con las copias de la fuente (por defecto, las más recientes de corpus_full/_fuentes)")
    p.add_argument("--pais", choices=tuple(ARCHIVOS), default="colombia")
    p.add_argument("--corpus", type=Path, default=ROOT / "corpus_full" / "vault")
    p.add_argument("--descargar", action="store_true")
    a = p.parse_args()
    a.copias = a.copias or copias_recientes(ROOT / "corpus_full" / "_fuentes", ARCHIVOS[a.pais])
    fuentes, fallos = cargar(ROOT / "fuentes" / f"{a.pais}.yaml"), 0
    if a.descargar:  # de una en una: las fuentes son de todos
        for nombre in a.normas or fuentes:
            descargar(fuentes[nombre], a.copias)
    with ProcessPoolExecutor(max_workers=8) as grupo:
        tareas = {n: grupo.submit(regenerar, n, fuentes[n], a.copias, a.corpus, ROOT / "vault") for n in a.normas or fuentes}
        for nombre, t in tareas.items():
            try:
                print(nombre, t.result(), flush=True)
            except (ValueError, OSError) as e:
                fallos += 1
                print(f"{nombre}: NO SE ESCRIBIÓ. {e}", flush=True)
    return 1 if fallos else 0


if __name__ == "__main__":
    raise SystemExit(main())
