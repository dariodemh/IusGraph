"""Frases publicadas que no están en la fuente oficial guardada: resúmenes, añadidos del editor o texto de otra norma.

    python scripts/buscar_agregados.py pe|co|cl [carpeta-de-norma …]

Es la comprobación inversa de `buscar_perdidas.py`. Revisa el corpus completo y el núcleo, y sale con error si encuentra algo.
"""

from __future__ import annotations

import sys
from multiprocessing import Pool
from pathlib import Path

import yaml
from buscar_perdidas import CORPUS, RAIZ, _fuente, palabras

N = 5


def _con_notas_en_medio(fuente: list[str], donde: dict[str, list[int]], tramo: list[str], salto: int = 40) -> bool:
    """¿Están las palabras en la fuente, en el mismo orden, con alguna nota al margen o del editor intercalada?"""
    for k in donde.get(tramo[0], []):
        for w in tramo[1:]:
            try:
                k = fuente.index(w, k + 1, k + 1 + salto)
            except ValueError:
                break
        else:
            return True
    return False


def revisar(tarea: tuple[str, Path]) -> tuple[str, list[str], bool]:
    pais, carpeta = tarea
    fm = yaml.safe_load((carpeta / "norma.md").read_text(encoding="utf-8").split("---", 2)[1])
    fuente = palabras(_fuente(pais, carpeta, fm))
    if not fuente:
        return carpeta.name, [], False
    tramos = {tuple(fuente[i:i + N]) for i in range(len(fuente) - N + 1)}
    donde: dict[str, list[int]] = {}
    for i, w in enumerate(fuente):
        donde.setdefault(w, []).append(i)
    out = []
    for md in sorted(carpeta.glob("*.md")):
        if md.name == "norma.md":
            continue
        # el primer renglón es «Artículo N.- Epígrafe», que la base escribe a su manera
        cuerpo = md.read_text(encoding="utf-8").split("---", 2)[-1].strip().split("\n", 1)[-1]
        p = palabras(cuerpo)
        hallada = [False] * len(p)
        for i in range(len(p) - N + 1):
            if tuple(p[i:i + N]) in tramos:
                hallada[i:i + N] = [True] * N
        i = 0
        while i < len(p):
            j = i
            while j < len(p) and not hallada[j]:
                j += 1
            if j - i >= 3 and len(p) >= N and not _con_notas_en_medio(fuente, donde, p[max(0, i - 2):j]):
                out.append(f"{md.parent.parent.parent.parent.name}/{md.name}: {' '.join(p[max(0, i - 4):i])} [{' '.join(p[i:j])}]")
            i = max(j, i + 1)
    return carpeta.name, out, True


def main() -> None:
    pais, solo = sys.argv[1], set(sys.argv[2:])
    carpetas = [d for base in (RAIZ / "vault", CORPUS / "vault") for d in sorted((base / "normas").glob(f"{pais}-*"))
                if (d / "norma.md").exists() and (not solo or d.name in solo)]
    total, sin = 0, set()
    with Pool(4) as grupo:
        for nombre, sobra, tiene in grupo.imap(revisar, [(pais, c) for c in carpetas]):
            total += len(sobra)
            if not tiene:
                sin.add(nombre)
            if sobra:
                print(f"== {nombre}: {len(sobra)}")
                print("\n".join(f"  {x}" for x in sobra))
    if sin:
        print("Sin copia de la fuente:", ", ".join(sorted(sin)))
    print(f"{total} tramos que no están en la fuente.")
    sys.exit(bool(total))


if __name__ == "__main__":
    main()
