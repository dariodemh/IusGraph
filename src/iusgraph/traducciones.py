"""Traducciones de la wiki, los conflictos y las decisiones, en `traducciones/<idioma>/`.

El texto de las normas no se traduce: se muestra en su idioma oficial. Cada traducción guarda la huella del original en su
primera línea; si el original cambia, el sitio avisa de que la traducción quedó atrás, y si falta, muestra el original.

    python -m iusgraph.traducciones            # qué falta y qué quedó atrás
    python -m iusgraph.traducciones --sellar   # da por revisadas las traducciones que hay
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import sys
from pathlib import Path
from typing import Any

import yaml

from .proyecto import buscar_archivo

_SELLO = re.compile(r"^<!-- origen: (\w+) -->\n")
_H2 = re.compile(r"^## +(.+?)\s*$", re.M)


def huella(*partes: str | None) -> str:
    """Identifica el contenido, no su formato: los comentarios y los espacios no cuentan."""
    texto = re.sub(r"<!--.*?-->", "", "\n".join(p or "" for p in partes), flags=re.S)
    return hashlib.sha256(" ".join(texto.split()).encode("utf-8")).hexdigest()[:16]


def leer(desde: Path, idioma: str = "en") -> dict[str, Any]:
    f = buscar_archivo(desde)
    base = (f.parent if f else desde) / "traducciones" / idioma
    if not base.is_dir():
        return {}
    textos = base / "textos.yaml"
    res: dict[str, Any] = {"textos": (yaml.safe_load(textos.read_text(encoding="utf-8")) or {}) if textos.is_file() else {}}
    for clase in ("wiki", "antinomias", "jurisprudencia"):
        res[clase] = {}
        for f in sorted((base / clase).glob("*.md")):
            t = f.read_text(encoding="utf-8").replace("\r\n", "\n")
            sello = _SELLO.match(t)
            t = t[sello.end():] if sello else t
            ficha: dict[str, str] = {"origen": sello.group(1) if sello else ""}
            if clase == "wiki":
                m = re.match(r"\s*# +(.+)", t)
                ficha["titulo"], ficha["contenido_md"] = m.group(1).strip() if m else f.stem, t
            else:
                cab, _, cuerpo = t.partition("\n---\n")
                ficha |= {k.strip(): v.strip() for k, _, v in (ln.partition(":") for ln in cab.splitlines()) if k.strip()}
                ficha["contenido_md"] = cuerpo.strip()
            res[clase][f.stem] = ficha
    return res


def de_base(conn: sqlite3.Connection) -> dict[str, Any]:
    """Las que se guardaron al compilar; una base anterior a ellas usa las de la carpeta desde donde se exporta."""
    fila = conn.execute("SELECT value FROM meta WHERE key = 'traducciones_json'").fetchone()
    return (json.loads(fila[0]) if fila else {}) or leer(Path.cwd())


def _estado(t: dict[str, str] | None, *original: str | None) -> str:
    return "falta" if not t else "" if t["origen"] == huella(*original) else "atrasada"


def traducir_wiki(b: dict[str, Any], trad: dict[str, Any]) -> dict[str, Any]:
    t = trad.get("wiki", {}).get(b["slug"])
    notas = trad.get("textos", {}).get("notas") or {}
    titulos = {s: x["titulo"] for s, x in trad.get("wiki", {}).items()}

    def tarjeta(x: dict[str, Any]) -> dict[str, Any]:
        return x | {"titulo": titulos.get(x["slug"], x["titulo"]), "nota": notas.get(x["nota"], "")}

    res = b | {k: [tarjeta(x) for x in b[k]] for k in ("wikis_relacionadas", "enlazada_desde")}
    res["traduccion"] = _estado(t, b["contenido_md"])
    if t:
        # Los capítulos se emparejan por el orden de sus encabezados
        caps = dict(zip(_H2.findall(b["contenido_md"]), _H2.findall(t["contenido_md"])))
        res |= {"titulo": t["titulo"], "contenido_md": t["contenido_md"], "subcapitulos": [c | {"titulo": caps.get(c["titulo"], c["titulo"])} for c in b["subcapitulos"]]}
    return res


def traducir_jur(b: dict[str, Any], meta: dict[str, Any], trad: dict[str, Any]) -> dict[str, Any]:
    t = trad.get("jurisprudencia", {}).get(meta["slug"])
    return b | ({"contenido_md": t["contenido_md"]} if t else {}) | {"traduccion": _estado(t, meta["titulo"], meta.get("ratio"), b.get("contenido_md"))}


def textos(indice: dict[str, Any], wikis: list[dict[str, Any]], trad: dict[str, Any]) -> dict[str, Any]:
    """Lo que el visor en otro idioma pone encima de `index.json` (`en/textos.json`). `wikis` llega ya traducido."""
    propios = trad.get("textos", {})
    preguntas = propios.get("preguntas") or {}
    antinomias = {}
    for a in indice["antinomias"]:
        t = trad.get("antinomias", {}).get(a["id"].split("/")[-1])
        antinomias[a["id"]] = ({"titulo": t["titulo"], "analisis_md": t["contenido_md"]} if t else {}) | {"traduccion": _estado(t, a["titulo"], a.get("analisis_md"))}
    return {
        **{k: propios.get(k) or {} for k in ("materias", "tipos", "organos", "busqueda")},
        "wikis": {w["slug"]: {"titulo": w["titulo"], "pregunta": preguntas.get(w["slug"], ""), "subcapitulos": w["subcapitulos"]} for w in wikis},
        "antinomias": antinomias,
        "jur": {s: {"titulo": t.get("titulo", ""), "ratio": t.get("ratio", "")} for s, t in trad.get("jurisprudencia", {}).items()},
    }


def _originales(db: Path) -> dict[tuple[str, str], str]:
    from .viewer import build_index_snapshot, build_jur_bundle, build_wiki_bundle

    ind = build_index_snapshot(db)
    res = {("wiki", w["slug"]): huella(build_wiki_bundle(db, w["slug"])["contenido_md"]) for w in ind["wikis"]}
    res |= {("antinomias", a["id"].split("/")[-1]): huella(a["titulo"], a.get("analisis_md")) for a in ind["antinomias"]}
    return res | {("jurisprudencia", j["slug"]): huella(j["titulo"], j.get("ratio"), build_jur_bundle(db, j["slug"]).get("contenido_md")) for j in ind["jurisprudencia"]}


def main(argv: list[str]) -> int:
    trad, pendientes = leer(Path.cwd()), 0
    for (clase, slug), h in _originales(Path("dist/iusgraph.db")).items():
        t, f = trad.get(clase, {}).get(slug), Path("traducciones/en", clase, slug + ".md")
        if t and "--sellar" in argv:
            f.write_text(f"<!-- origen: {h} -->\n" + _SELLO.sub("", f.read_text(encoding="utf-8")), encoding="utf-8", newline="\n")
        elif not t or t["origen"] != h:
            pendientes += 1
            print("falta   " if not t else "atrasada", f.as_posix())
    return 1 if pendientes else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
