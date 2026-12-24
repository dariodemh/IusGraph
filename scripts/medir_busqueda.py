"""Mide si el buscador encuentra el artículo correcto para preguntas reales (tests/preguntas.yaml).

    python scripts/medir_busqueda.py [--db dist_full/iusgraph.db] [--minimo 0.9]

Muestra, por pregunta, en qué lugar salió la respuesta. «Primero» es la proporción que salió en el primer lugar y
«Entre seis», la que salió en la primera página.
"""

from __future__ import annotations

import argparse
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml

from iusgraph.consultas import consultar_concepto

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--db", type=Path, default=ROOT / "dist_full/iusgraph.db")
    p.add_argument("--minimo", type=float, default=0.0, help="falla si «Entre seis» baja de esta proporción")
    a = p.parse_args()
    casos = yaml.safe_load((ROOT / "tests/preguntas.yaml").read_text(encoding="utf-8"))

    def una(c: dict) -> tuple[int, float, list[str]]:
        t = time.time()
        ids = [r["articulo"]["id"].split("@")[0] for r in consultar_concepto(a.db, c["pregunta"])["resultados"]]
        return next((i + 1 for i, x in enumerate(ids) if x in c["espera"]), 0), time.time() - t, ids

    with ThreadPoolExecutor(4) as grupo:
        res = list(grupo.map(una, casos))
    for c, (lugar, seg, ids) in zip(casos, res):
        if lugar != 1:
            print(f"{'lugar ' + str(lugar) if lugar else 'NO SALE':8} {c['pregunta']}  (esperaba {c['espera'][0]}; salió {', '.join(ids[:3])})")
    n = len(casos)
    primero, seis = sum(r[0] == 1 for r in res) / n, sum(r[0] > 0 for r in res) / n
    print(f"{n} preguntas. Primero: {primero:.0%}. Entre seis: {seis:.0%}.")
    return 1 if seis < a.minimo else 0


if __name__ == "__main__":
    sys.exit(main())
