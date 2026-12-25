"""Compara la fecha desde la que decimos que rige cada reforma peruana con la cláusula de vigencia de la ley que la hizo.

La nota del SPIJ al pie del artículo muchas veces calla que la ley empezaba a regir más tarde. Aquí se abre la ley misma.

Uso: python scripts/vigencia_en_la_ley.py <carpeta con normas/> <carpeta con las leyes H….txt> [salida.json]
Lista las leyes cuya cláusula no es «al día siguiente de su publicación» y las fechas que usamos, para revisarlas.
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from cotejar_con_la_ley import CITA_CON_ID, NUMERO, fechas_de, fechas_de_las_notas, leer, numero_llano

RIGE = re.compile(r"(?i)\b(?:entra\w*|entre)\s+en\s+(?:vigencia|vigor)|\bvigente\s+(?:a\s+partir|desde)|\brige\b|\bregir[áa]n?\b\s+(?:a\s+partir|desde|al)|\btendr[áa]\s+vigencia")
PROPIA = re.compile(r"(?i)\b(?:(?:la|el|esta|este)\s+(?:presente|citad[oa])?\s*(?:ley|norma|decreto(?:\s+(?:legislativo|supremo|de\s+urgencia|ley))?|resoluci[óo]n|dispositivo(?:\s+legal)?|circular|c[óo]digo)|lo\s+dispuesto|las?\s+(?:modificaci[óo]n(?:es)?|disposici[óo]n(?:es)?)|los?\s+art[íi]culos?|vigencia)\b")
SIGUIENTE = re.compile(r"(?i)(?:a\s+partir\s+del?|desde\s+el|el|al)\s+d[íi]a\s+siguiente\s+(?:al?|de|en)?\s*(?:la\s+)?(?:fecha\s+)?(?:de\s+)?(?:su\s+|la\s+)?publica")
SALVO = re.compile(r"(?i)\b(?:salvo|excepto|excepci[óo]n|a\s+los\s|dentro\s+de|1\s*de\s+enero|primer\s+d[íi]a|reglament)")


def clausulas(ley: str) -> list[str]:
    """Los párrafos de la propia ley que dicen cuándo empieza a regir."""
    ley = re.sub(r"\s*\[H\d+\]", "", ley)
    salida, dentro = [], False
    ps = [re.sub(r"\s+", " ", p).strip() for p in re.split(r"\n\s*\n", ley)]
    for i, p in enumerate(ps):
        if re.match(r"[\"“]", p):
            dentro = True
        cita = dentro
        if re.search(r"[\"”]\s*\.?\s*(?:\(\*+\))?$", p):
            dentro = False
        if re.match(r"\(\s*\*", p) or cita or not RIGE.search(p) or not PROPIA.search(p) or re.search(r"(?i)a\s+la\s+(?:fecha\s+de\s+)?(?:la\s+)?entrada\s+en\s+vig", p[:200]) and len(p) < 400:
            continue
        cola = [q for q in ps[i + 1 : i + 7] if re.match(r"(?:[a-z]\)|\d+[.)]|[-•])\s", q)] if re.search(r"(?:excepto|siguiente|salvo)\w*\s*:$", p) else []
        salida.append(" / ".join([p, *cola]))
    return salida


def main(raiz: Path, carpeta: Path, salida: Path | None = None) -> None:
    ids: dict[str, Counter] = defaultdict(Counter)
    publicada: dict[str, set[date]] = defaultdict(set)
    for f in carpeta.glob("H*.txt"):
        texto = f.read_text(encoding="utf-8")
        for n, h in CITA_CON_ID.findall(texto):
            ids[numero_llano(n)][h] += 1
        for n, (p, _) in fechas_de_las_notas(texto).items():
            publicada[n] |= p
    usos: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    for f in (raiz / "normas").glob("*/full-art-*.md"):
        fm, _ = leer(f)
        if m := NUMERO.search(fm.get("version_introducida_por") or ""):
            usos[numero_llano(m[1])][str(fm["vigente_desde"])].append(fm["id"].split("@")[0] + ("" if not fm.get("nota_vigencia") else " (con nota)"))
    lista, sin_ley, normales = [], [], 0
    for n, fechas in sorted(usos.items()):
        h = next((h for h, _ in ids[n].most_common(3) if (carpeta / f"{h}.txt").exists()), None)
        if not h:
            sin_ley.append(n)
            continue
        cl = clausulas((carpeta / f"{h}.txt").read_text(encoding="utf-8"))
        al_dia = {str(p + timedelta(days=1)) for p in publicada[n]}
        simples = all(SIGUIENTE.search(c) and not SALVO.search(SIGUIENTE.sub("", c)) for c in cl)
        if simples and set(fechas) <= al_dia:
            normales += 1
            continue
        lista.append({"ley": n, "id": h, "publicada": sorted(map(str, publicada[n])), "clausulas": cl, "fechas": {k: v for k, v in sorted(fechas.items())},
                      "nombra": sorted({str(x) for c in cl for x in fechas_de(c)})})
    print(f"{normales} leyes rigen desde el día siguiente y así están; {len(lista)} por revisar; {len(sin_ley)} sin copia de la ley")
    if salida:
        salida.write_text(json.dumps(lista, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:4]))
