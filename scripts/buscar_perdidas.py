"""Frases de la fuente oficial que no quedaron en ningún artículo de la base.

    python scripts/buscar_perdidas.py pe|co|cl [carpeta-de-norma …]

Lee la copia guardada de cada norma como texto corrido, sin separar artículos ni notas, y busca cada tramo de ocho palabras
en lo que publicamos. Lo que falta puede ser una nota del editor o una frase que el lector se comió: hay que mirarlo.
"""

from __future__ import annotations

import json
import re
import sys
from multiprocessing import Pool
from pathlib import Path

import yaml

RAIZ = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(RAIZ / "src"), str(RAIZ / "scripts")]
CORPUS = RAIZ / "corpus_full"
N = 8
NOTAS = {  # renglones que son del editor y no de la ley
    "pe": re.compile(r"(?i)^\W*(?:\(\*+\)|nota:|concordancias?|jurisprudencia|procesos? constitucional|enlace web|confrontar)|\(\*+\)"),
    "co": re.compile(r"^\W*\[NOTA|<[^>]*>|~~"),
    "cl": re.compile(r"D\.O\.|^####|\b[Aa][Rr][Tt]\. |\bLey\b|\(DEL ART|\bN[°º] ?\d|D\.L\.|D\.F\.L|\bletras? [a-z]\)|\bERT|RECTIF|TITULO|T[ÍI]TULO|T I T"),
}


def palabras(t: str) -> list[str]:
    return re.findall(r"\w+", t.lower())


def _fuente(pais: str, carpeta: Path, fm: dict) -> str:
    from fuente_a_texto import a_texto

    copias = sorted(d for d in (CORPUS / "_fuentes").iterdir() if (d / pais).is_dir())[-1] / pais if pais != "pe" else None
    if pais == "pe":
        fichas = [CORPUS / "_spij_cache" / f"{fm.get(k)}.txt" for k in ("id_spij", "id_spij_anexo")]
        return "\n".join(f.read_text(encoding="utf-8") for f in fichas if f.exists())
    if pais == "cl":
        f = copias / f"{fm.get('id_bcn')}.xml"
        enteros = copias / "completos.json"  # artículos que el XML trae cortados, copiados de la página
        extra = [x["texto"] for x in json.loads(enteros.read_text(encoding="utf-8")) if str(x["idNorma"]) == str(fm.get("id_bcn"))] if enteros.exists() else []
        return "\n".join([*a_texto(f), *extra]) if f.exists() else ""
    from iusgraph.regenerar import cargar
    from iusgraph.regenerar import copias as paginas

    cfg = cargar(RAIZ / "fuentes" / "colombia.yaml").get(carpeta.name)
    return "\n".join(x for p in paginas(cfg, copias) for x in a_texto(p)) if cfg else ""


def revisar(tarea: tuple[str, Path]) -> tuple[str, list[str]]:
    pais, carpeta = tarea
    fm = yaml.safe_load((carpeta / "norma.md").read_text(encoding="utf-8").split("---", 2)[1])
    texto = _fuente(pais, carpeta, fm)
    if not texto:
        return carpeta.name, []
    nuestras: set[tuple[str, ...]] = set()
    for md in carpeta.glob("*.md"):
        p = palabras(md.read_text(encoding="utf-8").split("---", 2)[-1])
        nuestras.update(tuple(p[i:i + N]) for i in range(len(p) - N + 1))
    lineas = texto.split("\n")
    todas = [(w, i) for i, x in enumerate(lineas) for w in palabras(x)]
    halladas = [False] * len(todas)
    for i in range(len(todas) - N + 1):
        if tuple(w for w, _ in todas[i:i + N]) in nuestras:
            halladas[i:i + N] = [True] * N
    out, i = [], 0
    while i < len(todas):
        if halladas[i]:
            i += 1
            continue
        j = i
        while j < len(todas) and not halladas[j]:
            j += 1
        renglones = [lineas[k] for k in range(todas[i][1], todas[j - 1][1] + 1)]
        cita = " ".join(w for w, _ in todas[i:j])
        # un hueco corto entre dos partes que sí tenemos es lo que deja una frase perdida a mitad de un artículo
        if i and j < len(todas) and 2 <= j - i <= 60 and not any(NOTAS[pais].search(x) for x in renglones) and not cita.startswith(("artículo", "articulo")) and not cita.isdigit():
            antes, despues = " ".join(w for w, _ in todas[max(0, i - 6):i]), " ".join(w for w, _ in todas[j:j + 6])
            out.append(f"{todas[i][1] + 1}: {antes} [{cita}] {despues}")
        i = j
    return carpeta.name, out


def main() -> None:
    pais, solo = sys.argv[1], set(sys.argv[2:])
    carpetas = [d for d in sorted((CORPUS / "vault" / "normas").glob(f"{pais}-*")) if (d / "norma.md").exists() and (not solo or d.name in solo)]
    with Pool(4) as grupo:
        for nombre, faltan in grupo.imap(revisar, [(pais, c) for c in carpetas]):
            if faltan:
                print(f"== {nombre}: {len(faltan)} huecos")
                print("\n".join(f"  {x}" for x in faltan))


if __name__ == "__main__":
    main()
