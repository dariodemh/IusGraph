"""Coteja cada artículo reformado en parte con el texto de la ley que lo reformó.

El SPIJ copia la reforma debajo del artículo y nuestro lector la coloca en su sitio. Este programa no usa ese lector: abre la
ley que hizo el cambio, busca lo que ordena para ese artículo y comprueba tres cosas sobre la versión que publicamos:

1. todo lo nuevo está, palabra por palabra, en la ley;
2. todo lo que la ley transcribe para ese artículo está en nuestra versión;
3. lo que no cambió viene de la versión anterior y lo que se quitó es justo lo que la ley reemplaza o deroga.

Uso: python scripts/cotejar_con_la_ley.py <carpeta con normas/> <carpeta con las leyes H….txt> <salida.json>
"""

from __future__ import annotations

import difflib
import json
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path

import yaml

MESES = {m: i for i, m in enumerate("enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre".split(), 1)} | {"setiembre": 9}
CITA_CON_ID = re.compile(r"N\s*[°ºo.]*\s*([\w./-]*\d[\w./-]*)\s*\[(H\d+)\]")
NUMERO = re.compile(r"N\s*[°º]\s*([\w./-]*\d[\w./-]*)")
ELIPSIS = re.compile(r"^\W*(?:\.{3,}|…|\(\s*(?:\.{3,}|…)\s*\)|\[\s*(?:\.{3,}|…)\s*\])\W*$")
ROTULO = re.compile(r"^[\"“«\s]*(\(?(?:[a-zñ]{1,2}|\d+(?:\.\d+)*|[IVX]+|[a-zñ]\.\d+)\s*[.)\-]+|\d+(?:\.\d+)+)(?=\s|[A-ZÁÉÍÓÚ])")
DUDA = re.compile(r"(?i)falta|puede ser|no se sabe|conserva|no consta|aparece|sin que|posible|no encaja|todavía|sin su texto|anota una reforma")


def solo_letras(t: str) -> str:
    t = re.sub(r"\[H\d+\]", "", t)
    return re.sub(r"[^a-z0-9]", "", unicodedata.normalize("NFKD", t.lower()).encode("ascii", "ignore").decode())


def rotulo(p: str) -> str | None:
    m = ROTULO.match(p)
    return solo_letras(m[1]) if m else None


def numero_llano(n: str) -> str:
    return re.sub(r"^0+(?=\d)", "", n.upper().strip(".-"))


def parrafos(cuerpo: str) -> list[str]:
    ls: list[str] = []
    for x in (re.sub(r"\s+", " ", x).strip() for x in cuerpo.split("\n") if x.strip()):
        if len(ls) > 1 and not re.search(r"[.;:,)\"”]$", ls[-1]) and not ROTULO.match(x) and not re.fullmatch(r"\(?[\w.]{1,6}[.)]?", ls[-1]):
            ls[-1] += " " + x  # renglón cortado a mitad de frase
        else:
            ls.append(x)
    for i in range(len(ls) - 2, 0, -1):  # «c.» en un renglón y su texto en el siguiente
        if re.fullmatch(r"\(?[\w.]{1,6}[.)]\-?", ls[i]) or (rotulo(ls[i]) and ls[i].endswith(":") and len(ls[i]) < 60 and not rotulo(ls[i + 1])):
            ls[i : i + 2] = [f"{ls[i]} {ls[i + 1]}"]
    if ls and re.match(r"Art[íi]culo\s|.{0,60}DISPOSICI|[A-ZÁÉÍÓÚa-z ]+\.-", ls[0]):
        ls = ls[1:]
    return [x for x in ls if solo_letras(x)]


def bloques(ley: str, numero: str) -> list[list[str]]:
    """Lo que la ley transcribe para el artículo: desde su encabezado, o desde la orden que lo nombra, hasta el cierre de la cita."""
    lineas = re.sub(r"[ \t]*\[H\d+\]", "", ley).split("\n")
    n = re.escape(numero).replace(r"\-", r"\s*-?\s*")
    cabeza = re.compile(rf"^\s*[\"“«”]?\s*Art[íi]culo\s*{n}\s*(?:[°ºo])?\s*(?:[.:\-–]|$|(?-i:(?=[A-ZÁÉÍÓÚÑ]{{4}})))", re.I)
    orden = re.compile(rf"(?i)(?:modif|incorp|sustit|adici|agr[eé]g|restit|deróg|derog)[^\n]*\bart[íi]culos?\b[^\n]*?\b{n}\b")
    otro = re.compile(r"^\s*[\"“«]?\s*(?:Art[íi]culo\s*\d+|(?:Art[íi]culo\s+)?(?:PRIMER|SEGUND|TERCER|CUART|QUINT|SEXT|S[EÉ]P?TIM|OCTAV|NOVEN|D[EÉ]CIM|[UÚ]NIC)[AO]\b|DISPOSICI[OÓ]N|T[IÍ]TULO|CAP[IÍ]TULO|LIBRO|SECCI[OÓ]N|POR TANTO|Comun[íi]quese|Der[óo]gu?[ae]n?se|Normas para\b)", re.I)
    salida, inicios = [], []
    for i, ln in enumerate(lineas):
        if cabeza.match(ln):
            inicios.append((i + 1, [("titulo", cabeza.sub("", ln))]))
        elif orden.search(ln):
            j = i + 1
            while j < len(lineas) and not lineas[j].strip():
                j += 1
            if j < len(lineas) and cabeza.match(lineas[j]):
                continue
            abre = next((k for k in range(j, min(j + 12, len(lineas))) if re.match(r"\s*[\"“«]", lineas[k])), None)
            if abre is not None and not any(otro.match(x) for x in lineas[j:abre]):
                inicios.append((abre, []))  # la orden ocupa varios renglones
            inicios.append((j, []))
    for j, b in inicios:
        while j < len(lineas):
            x = lineas[j]
            if otro.match(x) and not (not b and cabeza.match(x)):
                break
            if x.strip():
                b.append(("linea", x))
                if re.search(r"[\"”»]\s*\.?\s*(?:\(\*+\))?\s*$", x):
                    k = next((k for k in range(j + 1, len(lineas)) if lineas[k].strip()), None)
                    if k is None or otro.match(lineas[k]) or re.match(r"\s*(?:[\"“«]|\(\*|\d+[.)]|[a-z]\)|Lima,|Comun)", lineas[k]):
                        break
            j += 1
        salida.append([(c, x) for c, x in b if not re.match(r"\s*(?:\(\*+\)|CONCORDANCIAS?|NOTA\b)", x)])
    return salida


def bloque_por_texto(ley: str, numero: str, texto: str) -> list[tuple[str, str]] | None:
    """El trozo entre comillas donde está el texto nuevo, si la orden que lo precede nombra el artículo."""
    lineas = [x for x in re.sub(r"[ \t]*\[H\d+\]", "", ley).split("\n") if x.strip()]
    letras = [solo_letras(x) for x in lineas]
    donde = [i for i, x in enumerate(letras) if x and (texto.startswith(x) or (x.startswith(texto[:80]) and len(texto) >= 30)) and (len(x) >= 30 or x == texto)]
    if len(donde) != 1:
        return None
    i = donde[0]
    a = next((k for k in range(i, max(-1, i - 80), -1) if re.match(r"\s*[\"“«]", lineas[k])), None)
    b = next((k for k in range(i, min(len(lineas), i + 80)) if re.search(r"[\"”»]\s*\.?\s*(?:\(\*+\))?\s*$", lineas[k])), None)
    if a is None or b is None or not re.search(rf"(?i)art[íi]culos?\b[^\n]*\b{re.escape(numero)}\b", "\n".join(lineas[max(0, a - 3) : a + 1])):
        return None
    return [("titulo" if re.match(r"\s*[\"“«]?\s*Art[íi]culo\s+[\dIVX]", x, re.I) else "linea", x) for x in lineas[a : b + 1]]


def fechas_de(nota: str) -> set[date]:
    out = set()
    for d, m, a in re.findall(r"(\d{1,2})[°º]?\s+(?:de\s+)?([a-z]+)\s+(?:de\s+|del\s+)?(\d{4})", nota.lower()):
        if m in MESES:
            out.add(date(int(a), MESES[m], int(d)))
    for d, m, a in re.findall(r"\b(\d{1,2})[-./](\d{1,2})[-./](\d{4})\b", nota):
        if 1 <= int(m) <= 12:
            out.add(date(int(a), int(m), int(d)))
    return out


def fechas_de_las_notas(texto: str) -> dict[str, tuple[set[date], set[date]]]:
    """De cada norma citada en las notas: las fechas en que se publicó y las que una nota da para su vigencia."""
    out: dict[str, tuple[set[date], set[date]]] = defaultdict(lambda: (set(), set()))
    for nota in re.split(r"\n\s*\n|\n(?=\s*\(\*+\))", texto):
        if not (m := CITA_CON_ID.search(nota)):
            continue
        publicadas, rige = out[numero_llano(m[1])]
        nota = re.sub(r"\s+", " ", nota.split("siguiente:")[0])
        publicadas |= {f for x in re.findall(r"(?i)publicad[oa]s?\s+el\s+([^,.;)]{6,32})", nota) for f in fechas_de(x)}
        if re.search(r"(?i)vigencia|vigor|rige", nota):
            clausula = re.split(r"(?i)vigencia|vigor|rige", nota, maxsplit=1)[1]
            rige |= fechas_de(clausula)
            if (m := re.search(r"\((\d+)\)\s*d[ií]as|(\d+)\s*(?:\([a-záéíóú ]+\)\s*)?d[ií]as|d[ií]as\s*\((\d+)\)", clausula)) and "bil" not in clausula and re.search(r"publica", clausula) and "eglamento" not in clausula:
                rige |= {p + timedelta(days=int(next(filter(None, m.groups())))) for p in publicadas}
            if re.search(r"primer d[ií]a (?:calendario )?del mes siguiente (?:al? )?(?:de )?su publicaci", clausula):
                rige |= {date(p.year + p.month // 12, p.month % 12 + 1, 1) for p in publicadas}
            if re.search(r"d[ií]a siguiente (?:a|de) (?:la (?:fecha )?(?:de )?)?su publicaci", clausula):
                rige |= {p + timedelta(days=1) for p in publicadas}
    return out


def fecha_respaldada(desde: date, numero: str, fechas: dict[str, tuple[set[date], set[date]]], nota: str) -> bool:
    if nota.startswith("Rige desde esa fecha según"):
        return True  # sale de la tabla de vigencias, donde cada fecha lleva su frase
    publicadas, rige = fechas.get(numero, (set(), set()))
    return desde in rige or (not rige and desde - timedelta(days=1) in publicadas)


def cotejar(previo: str | None, nuevo: str, leyes: list[str], numero: str, notas: str, titulo: str = "") -> str | None:
    """None si todo encaja; si no, el motivo."""
    v = parrafos(nuevo)
    a = parrafos(previo) if previo else []
    vl, al = [solo_letras(x) for x in v], [solo_letras(x) for x in a]
    todo = "".join(vl)
    agregados = [x for x in vl if x not in al]
    motivo = "la ley no trae el artículo"
    candidatos = [b for ley in leyes for b in bloques(ley, numero)]
    if agregados:  # la orden y el texto pueden estar escritos de una forma que no se reconoce: se busca por el texto mismo
        candidatos += [b for ley in leyes if (b := bloque_por_texto(ley, numero, agregados[0]))]
    for b in candidatos:
        b = [(c, x) for c, x in b if solo_letras(x) != solo_letras(titulo) and not re.match(r"\s*\(\*+\)", x)]
        if len(b) > 2 and b[0][0] == "titulo" and not solo_letras(b[0][1]) and len(b[1][1]) < 160 and not re.search(r"[.:;,]\s*$", b[1][1]) and not ELIPSIS.match(b[1][1]):
            b[1] = ("titulo", b[1][1])  # el nombre del artículo, en su propio renglón
        lineas = [x for c, x in b if not ELIPSIS.match(x)]
        parcial = any(ELIPSIS.match(x) or re.search(r"(?:\(\s*(?:\.{3,}|…)\s*\)|\[\s*(?:\.{3,}|…)\s*\])", x) for _, x in b)
        junto = "".join(map(solo_letras, lineas))
        if not junto or any(x not in junto for x in agregados):
            motivo = "hay texto nuevo que no está en la ley" if motivo.startswith("la ley no") else motivo
            continue
        falta = [x for c, x in b if c == "linea" and not re.match(r"\s*(?:Que,|Primer|Segundo|Tercer|[ÚU]ltimo)[^.;]{0,12}:?\s*$", x) and not ELIPSIS.match(x) and solo_letras(re.sub(r"\(\s*(?:\.{3,}|…)\s*\)", "", x)) not in todo]
        if falta:
            motivo = f"la ley trae algo que no está: «{falta[0].strip()[:80]}»"
            continue
        if all(x in junto for x in vl):
            if parcial and a and len(vl) < len(al):
                motivo = "la ley transcribe con puntos suspensivos y se perdió texto anterior"
                continue
            return None  # la ley transcribe el artículo entero
        if not a:
            motivo = "no hay versión anterior con la cual comparar"
            continue
        ops = difflib.SequenceMatcher(None, al, vl, autojunk=False).get_opcodes()
        malo = None
        for op, i1, i2, j1, j2 in ops:
            if op == "equal":
                continue
            quita, pone = [rotulo(x) for x in a[i1:i2]], [rotulo(x) for x in v[j1:j2]]
            seguido = any(quita) == any(pone) and j2 > j1 and "".join(vl[j1:j2]) in junto  # la ley los trae juntos y en ese orden
            if op == "replace":
                if quita == pone and (any(quita) or all(difflib.SequenceMatcher(None, x, y).quick_ratio() > 0.6 for x, y in zip(al[i1:i2], vl[j1:j2]))):
                    continue
                if quita and pone and quita[0] and quita[0] == pone[0] and None in (*quita[1:], *pone[1:], None) and len(set(filter(None, quita)) - set(filter(None, pone))) == 0:
                    continue  # el mismo inciso, con más o menos párrafos debajo
                if len(quita) == 1 and quita[0] == pone[0] and seguido and difflib.SequenceMatcher(None, al[i1], vl[j1]).quick_ratio() > 0.6:
                    continue  # un párrafo que la ley reescribe con otros debajo
                malo = f"cambia {[x[:40] for x in a[i1:i2]][:3]} por {[x[:40] for x in v[j1:j2]][:3]}"
            elif op == "insert":
                previa = next((rotulo(x) for x in reversed(v[:j1]) if rotulo(x)), None)
                sigue = pone[0] and previa and (len(pone[0]) == len(previa) and pone[0] > previa or pone[0].isdigit() and previa.isdigit() and int(pone[0]) > int(previa) or pone[0].startswith(previa))
                if re.search(r"(?i)incorpor|adicion|agreg|a[ñn]ad", notas) and (sigue or j2 == len(vl) or vl[j1 - 1] + vl[j1] in junto):
                    continue
                malo = f"agrega {v[j1][:60]}"
            else:
                if re.search(r"(?i)derog|elimin|suprim|sin efecto", notas) and all(quita):
                    continue
                malo = f"quita {a[i1][:60]}"
            break
        if malo is None:
            return None
        motivo = malo
    return motivo


def leer(f: Path) -> tuple[dict, str]:
    _, fm, cuerpo = f.read_text(encoding="utf-8").split("---\n", 2)
    return yaml.load(fm, Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader)), cuerpo


def main(raiz: Path, carpeta: Path, salida: Path) -> None:
    ids: dict[str, Counter] = defaultdict(Counter)
    fechas: dict[str, tuple[set[date], set[date]]] = defaultdict(lambda: (set(), set()))
    for f in carpeta.glob("H*.txt"):
        texto = f.read_text(encoding="utf-8")
        for n, h in CITA_CON_ID.findall(texto):
            ids[numero_llano(n)][h] += 1
        for n, (p, r) in fechas_de_las_notas(texto).items():
            fechas[n][0].update(p)
            fechas[n][1].update(r)
    leyes: dict[str, str | None] = {}

    def ley(h: str) -> str | None:
        if h not in leyes:
            f = carpeta / f"{h}.txt"
            leyes[h] = f.read_text(encoding="utf-8") if f.exists() else None
        return leyes[h]

    bien, mal, cuenta = [], [], Counter()
    for norma in sorted((raiz / "normas").iterdir()):
        cadenas: dict[str, list[tuple[dict, str]]] = defaultdict(list)
        for f in norma.glob("full-art-*.md"):
            cadenas[f.name.rsplit("--", 1)[0]].append(f)
        for fs in cadenas.values():
            if not any(b"requiere_cotejo: true" in f.read_bytes() for f in fs):
                continue
            vs = sorted((leer(f) for f in fs), key=lambda x: str(x[0]["vigente_desde"]))
            todas = list(dict.fromkeys(str(n) for fm, _ in vs for n in fm.get("notas_fuente") or []))  # la última versión guarda las notas de todas
            seguro = True  # la versión anterior ya está comprobada
            for k, (fm, cuerpo) in enumerate(vs):
                if not fm.get("requiere_cotejo"):
                    seguro = True
                    continue
                num = NUMERO.search(fm.get("version_introducida_por") or "")
                numero = numero_llano(num[1]) if num else ""
                notas = [n for n in todas if numero in {numero_llano(x) for x in NUMERO.findall(n)}]
                textos = [t for h, _ in ids.get(numero, Counter()).most_common(2) if (t := ley(h))]
                if DUDA.search(fm.get("nota_vigencia") or ""):
                    motivo = "la nota declara una duda propia"
                elif not numero:
                    motivo = "no consta la norma que la introdujo"
                elif not textos:
                    motivo = "falta la ley que la introdujo"
                elif not fecha_respaldada(date.fromisoformat(str(fm["vigente_desde"])), numero, fechas, fm.get("nota_vigencia") or ""):
                    motivo = "la fecha no sale de la nota"
                else:
                    motivo = cotejar(vs[k - 1][1] if k else None, cuerpo, textos, re.sub(r"\s*\(.*", "", str(fm["numero_articulo"])), " ".join(notas), str(fm.get("titulo_articulo") or ""))
                    if motivo is None and not seguro and any(solo_letras(x) not in "".join(solo_letras(t) for t in textos) for x in parrafos(cuerpo)):
                        motivo = "la versión anterior sigue por cotejar"
                seguro = motivo is None
                cuenta[re.sub(r"(?s)(: «| \[|(?<=^agrega )|(?<=^quita )).*", "", motivo) if motivo else "BIEN"] += 1
                (mal if motivo else bien).append({"id": fm["id"], "ley": numero, "motivo": motivo})
    salida.write_text(json.dumps({"bien": bien, "mal": mal}, ensure_ascii=False, indent=1), encoding="utf-8")
    for m, n in cuenta.most_common():
        print(n, m)


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:4]))
