"""Mide cuántos artículos publicados difieren de su fuente oficial, con una muestra al azar que revisa quien no usó nuestro lector.

    python scripts/medir_precision.py muestra --semilla 20261224 --por-pais 100 --salida corpus_full/_medicion/m1
    python scripts/medir_precision.py cotejar corpus_full/_medicion/m1 17 fuente.txt 120 164
    python scripts/medir_precision.py resultado corpus_full/_medicion/m1

`muestra` elige la versión que rige hoy de artículos al azar, los mismos por país, y escribe uno por archivo. Con la misma semilla
y la misma base sale la misma muestra. `cotejar` compara palabra por palabra un artículo con los renglones de la fuente que
el revisor señale: no decide nada, solo muestra lo que sobra y lo que falta. `resultado` junta los veredictos
(`veredictos/*.json`) y da el porcentaje con su intervalo. Las reglas de revisión están en docs/PRECISION.md.
"""

from __future__ import annotations

import argparse
import difflib
import json
import math
import random
import re
import sqlite3
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

CAMPOS = ("id", "norma_id", "numero_articulo", "titulo_articulo", "vigente_desde", "vigente_hasta", "estado", "requiere_cotejo",
          "nota_vigencia", "version_introducida_por")
VEREDICTOS = ("correcto", "error", "sin_fuente")


def ultimas_versiones(db: Path, paises: list[str], hoy: str | None = None) -> dict[str, list[dict]]:
    """La versión de cada artículo que ve quien consulta hoy: la última que ya empezó a regir o, si ninguna empezó, la primera."""
    hoy = hoy or date.today().isoformat()

    def preferencia(a: dict) -> tuple[bool, str]:
        desde = str(a["vigente_desde"])
        futura = desde > hoy
        return (not futura, desde if not futura else "".join(chr(158 - ord(c)) for c in desde))

    conn = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    try:
        ultimas: dict[str, dict] = {}
        for (p,) in conn.execute("SELECT payload_json FROM articulos"):
            a = json.loads(p)
            clave = str(a["id"]).split("@")[0]
            if clave not in ultimas or preferencia(a) > preferencia(ultimas[clave]):
                ultimas[clave] = a
    finally:
        conn.close()
    por_pais: dict[str, list[dict]] = defaultdict(list)
    for clave in sorted(ultimas):
        if (pais := clave.split("/")[0]) in paises:
            por_pais[pais].append(ultimas[clave])
    return por_pais


def muestra(db: Path, paises: list[str], por_pais: int, semilla: int, salida: Path, normas: set[str] | None = None) -> dict:
    universo = ultimas_versiones(db, paises)
    if normas:
        universo = {p: [a for a in universo[p] if a["norma_id"] in normas] for p in paises}
    azar = random.Random(semilla)
    elegidos = [a for p in paises for a in sorted(azar.sample(universo[p], min(por_pais, len(universo[p]))), key=lambda a: a["id"])]
    (salida / "articulos").mkdir(parents=True, exist_ok=True)
    (salida / "veredictos").mkdir(exist_ok=True)
    (salida / "fuentes").mkdir(exist_ok=True)
    indice = []
    for n, a in enumerate(elegidos, 1):
        ficha = {k: a.get(k) for k in CAMPOS if a.get(k) is not None}
        cab = "\n".join(f"{k}: {v}" for k, v in ficha.items())
        (salida / "articulos" / f"{n:03d}.md").write_text(f"{cab}\n=====\n{a.get('contenido_md') or ''}\n", encoding="utf-8")
        indice.append({"n": n, **ficha})
    datos = {"semilla": semilla, "universo": {p: len(universo[p]) for p in paises}, "muestra": indice}
    (salida / "muestra.json").write_text(json.dumps(datos, ensure_ascii=False, indent=1), encoding="utf-8")
    return datos


def cotejar(carpeta: Path, n: int, fuente: Path, desde: int, hasta: int) -> str:
    """Lo que sobra ([+nuestro+]) y lo que falta ([-fuente-]) frente a los renglones señalados."""
    nuestro = (carpeta / "articulos" / f"{n:03d}.md").read_text(encoding="utf-8").split("\n=====\n", 1)[1]
    suyo = "\n".join(fuente.read_text(encoding="utf-8").splitlines()[desde - 1:hasta])
    a, b = (re.findall(r"\w+|[^\w\s]", t) for t in (suyo, nuestro))
    llano = [[w.lower() for w in t if re.match(r"\w", w)] for t in (a, b)]
    va, vb = ([w for w in t if re.match(r"\w", w)] for t in (a, b))
    trozos, iguales = [], 0
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, *llano, autojunk=False).get_opcodes():
        if op == "equal":
            iguales += i2 - i1
            t = va[i1:i2]
            trozos.append(" ".join(t) if len(t) <= 14 else f"{' '.join(t[:6])} …({len(t) - 12} iguales)… {' '.join(t[-6:])}")
            continue
        if i2 > i1:
            trozos.append(f"[-{' '.join(va[i1:i2])}-]")
        if j2 > j1:
            trozos.append(f"[+{' '.join(vb[j1:j2])}+]")
    return f"{iguales} palabras iguales; {len(va)} en la fuente, {len(vb)} en la nuestra\n" + " ".join(trozos)


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if not n:
        return 0.0, 1.0
    p, d = k / n, 1 + z * z / n
    centro, ancho = (p + z * z / (2 * n)) / d, z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, centro - ancho), min(1.0, centro + ancho)


def _cita_existe(carpeta: Path, v: dict) -> bool:
    fuente = carpeta / "fuentes" / str(v.get("fuente") or "")
    llano = lambda s: " ".join(re.findall(r"\w+", s.lower()))  # noqa: E731
    cita = llano(str(v.get("cita_fuente") or ""))
    return bool(cita) and fuente.is_file() and cita in llano(fuente.read_text(encoding="utf-8"))


def resultado(carpeta: Path, plantados: Path | None = None) -> dict:
    """`plantados` es la lista de errores puestos a propósito: no cuentan en el porcentaje y dicen cuántos descubrió el revisor."""
    datos = json.loads((carpeta / "muestra.json").read_text(encoding="utf-8"))
    puestos = {int(x["n"]) for x in json.loads(plantados.read_text(encoding="utf-8"))} if plantados else set()
    vered: dict[int, dict] = {}
    for f in sorted((carpeta / "veredictos").glob("*.json")):  # un repaso posterior (z-*.json) manda sobre el primero
        for v in json.loads(f.read_text(encoding="utf-8")):
            if v.get("veredicto") not in VEREDICTOS:
                raise ValueError(f"{f.name}: veredicto desconocido en {v}")
            if v["veredicto"] == "error" and not _cita_existe(carpeta, v):
                raise ValueError(f"{f.name}: la cita del artículo {v['n']} no está en {v.get('fuente')}: {str(v.get('cita_fuente'))[:80]}")
            vered[int(v["n"])] = v
    faltan = [m["n"] for m in datos["muestra"] if m["n"] not in vered]
    control = {"puestos": len(puestos), "descubiertos": sum(vered.get(n, {}).get("veredicto") == "error" for n in puestos)}
    por_pais: dict[str, Counter] = defaultdict(Counter)
    tipos: Counter = Counter()
    for m in datos["muestra"]:
        if m["n"] not in puestos and (v := vered.get(m["n"])):
            por_pais[m["id"].split("/")[0]][v["veredicto"]] += 1
            if v["veredicto"] == "error":
                tipos.update(v.get("tipos") or ["sin_tipo"])
    res: dict = {"faltan": faltan, "paises": {}, "tipos": dict(tipos.most_common())}
    if puestos:
        res["control"] = control
    tot_e = tot_n = pond = 0.0
    universo = {p: datos["universo"][p] for p in por_pais}
    for p, c in por_pais.items():
        n = c["correcto"] + c["error"]
        lo, hi = wilson(c["error"], n)
        res["paises"][p] = {"revisados": n, "error": c["error"], "sin_fuente": c["sin_fuente"], "porcentaje": round(100 * c["error"] / n, 2) if n else None,
                            "intervalo_95": [round(100 * lo, 1), round(100 * hi, 1)], "articulos_publicados": universo[p]}
        tot_e, tot_n = tot_e + c["error"], tot_n + n
        pond += universo[p] * (c["error"] / n if n else 0)
    lo, hi = wilson(int(tot_e), int(tot_n))
    res["muestra"] = {"revisados": int(tot_n), "error": int(tot_e), "porcentaje": round(100 * tot_e / tot_n, 2) if tot_n else None,
                      "intervalo_95": [round(100 * lo, 1), round(100 * hi, 1)]}
    res["ponderado_por_articulos"] = round(100 * pond / sum(universo.values()), 2) if universo else None
    return res


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="orden", required=True)
    m = sub.add_parser("muestra")
    m.add_argument("--db", type=Path, default=Path("dist_full/iusgraph.db"))
    m.add_argument("--paises", default="pe,co,cl")
    m.add_argument("--por-pais", type=int, default=100)
    m.add_argument("--normas", type=Path, help="archivo con un identificador por renglón: la muestra sale solo de esas normas")
    m.add_argument("--semilla", type=int, required=True)
    m.add_argument("--salida", type=Path, required=True)
    c = sub.add_parser("cotejar")
    c.add_argument("carpeta", type=Path)
    c.add_argument("n", type=int)
    c.add_argument("fuente", type=Path)
    c.add_argument("desde", type=int)
    c.add_argument("hasta", type=int)
    r = sub.add_parser("resultado")
    r.add_argument("carpeta", type=Path)
    r.add_argument("--plantados", type=Path, help="lista de los errores puestos a propósito, guardada fuera de la carpeta")
    a = ap.parse_args()
    if a.orden == "muestra":
        d = muestra(a.db, a.paises.split(","), a.por_pais, a.semilla, a.salida,
                    set(a.normas.read_text(encoding="utf-8").split()) if a.normas else None)
        print(f"{len(d['muestra'])} artículos en {a.salida}; universo {d['universo']}")
    elif a.orden == "cotejar":
        print(cotejar(a.carpeta, a.n, a.fuente, a.desde, a.hasta))
    else:
        print(json.dumps(resultado(a.carpeta, a.plantados), ensure_ascii=False, indent=1))


if __name__ == "__main__":
    import sys

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    main()
