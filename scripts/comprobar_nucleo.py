"""Compara las fichas del núcleo (``vault/``) con lo que hoy se lee de las copias guardadas de la fuente oficial (SPIJ, Colombia, Chile y España).

Las fichas del núcleo tienen preferencia sobre las que genera el lector. Si el lector mejora, o el SPIJ cambia el texto,
la ficha antigua seguiría publicándose. Este programa lista las que difieren en palabras, fechas, estado o lugar en la norma
(del lugar depende qué es «el artículo anterior»).

    python scripts/comprobar_nucleo.py [carpeta ...]      # p. ej. pe-ley-28587; sin argumentos, todas (medio minuto)
    python scripts/comprobar_nucleo.py --ordenar          # además, escribe el orden_documento de la fuente en las fichas

Necesita ``corpus_full/_spij_cache`` y ``corpus_full/_fuentes`` (no están en git). Termina con código 1 si alguna ficha difiere.
"""

from __future__ import annotations

import html
import re
import sys
import tempfile
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from datetime import date
from pathlib import Path

import yaml

RAIZ = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(RAIZ / "src"), str(RAIZ / "scripts")]

import build_full_hf_corpus as corpus  # noqa: E402
from iusgraph.consolidacion import consolidar  # noqa: E402
from iusgraph.regenerar import ARCHIVOS, cargar, copias_recientes, diferencias_nucleo  # noqa: E402

# Artículos en que la ficha dice más que la fuente: el SPIJ no transcribe o deja en otro orden la versión, y se cotejó aparte
COTEJADAS = {
    "pe/dley/25868/art/26-bis": "el lector mete en los textos de 1996 a 2014 párrafos y numerales que llegaron o salieron después (Leyes 28996 y 30230)",
    "pe/ley/26702/art/282": "el DL 1531 (2022) reforma el numeral 6 del texto de 2020; el SPIJ lo anota antes",
}
# Artículos cambiados por otra ley que la página de la norma no incorpora: cada párrafo debe estar en una de las dos copias
CAMBIADAS_EN = {
    "co/ley/1231-2008/art/2": ("co", "ley_1231_2008.html", "ley_1676_2013_pr002.html"),
    "co/ley/1231-2008/art/7": ("co", "ley_1231_2008.html", "ley_1676_2013_pr002.html"),
}
NORMAS_COTEJADAS = {
    "pe/res-smv/039-2016-smv-01": "las disposiciones de las resoluciones que la reforman se cotejaron con su texto",
}


def _parrafos_sin_respaldo() -> list[str]:
    avisos = []
    for articulo, (pais, *copias) in CAMBIADAS_EN.items():
        carpeta = copias_recientes(RAIZ / "corpus_full" / "_fuentes", pais)
        paginas = " ".join(re.sub(r"<[^>]+>", "", (carpeta / c).read_text(encoding="cp1252", errors="replace")) for c in copias)
        fuente = " ".join(re.findall(r"\w+", html.unescape(paginas).lower()))
        norma = articulo.partition("/art/")[0].replace("/", "-")
        for md in (RAIZ / "vault" / "normas" / norma).glob(f"art-{articulo.rpartition('/')[2]}-*.md"):
            for parrafo in md.read_text(encoding="utf-8").split("---", 2)[2].split("\n\n")[2:]:
                if " ".join(re.findall(r"\w+", parrafo.lower())) not in fuente:
                    avisos.append(f"{articulo} ({md.name}): este párrafo no está en la fuente: {parrafo.strip()[:80]}")
    return avisos


def _fichas(carpeta: Path) -> dict[str, dict[str, tuple[str, str, list[str]]]]:
    out: dict[str, dict[str, tuple[str, str, list[str]]]] = defaultdict(dict)
    for p in carpeta.glob("*.md"):
        if p.name == "norma.md":
            continue
        _, cab, cuerpo = p.read_text(encoding="utf-8").split("---", 2)
        fm = yaml.safe_load(cab)
        articulo, desde = str(fm["id"]).split("@")
        out[articulo][desde] = (str(fm.get("vigente_hasta")), fm["estado"], [w.lower() for w in re.findall(r"\w+", cuerpo)])
    return out


def _ordenes(carpeta: Path) -> dict[Path, tuple[str, int | None]]:
    out = {}
    for p in sorted(carpeta.glob("*.md")):
        cab = p.read_text(encoding="utf-8").split("---", 2)[1]
        articulo = re.search(r"(?m)^id: *['\"]?([^@'\"\s]+/art/[^@'\"\s]+)", cab)
        orden = re.search(r"(?m)^orden_documento: *(\d+)", cab)
        if articulo:
            out[p] = (articulo[1], int(orden[1]) if orden else None)
    return out


def _poner_orden(p: Path, orden: int) -> None:
    texto = p.read_bytes().decode("utf-8")
    fin = "\r\n" if "\r\n" in texto else "\n"
    if re.search(r"(?m)^orden_documento:", texto):
        texto = re.sub(r"(?m)^orden_documento:[^\r\n]*", f"orden_documento: {orden}", texto, count=1)
    else:
        i = texto.index(f"{fin}---{fin}", 3)
        texto = f"{texto[:i]}{fin}orden_documento: {orden}{texto[i:]}"
    p.write_bytes(texto.encode("utf-8"))


def diferencias(carpetas: set[str], ordenar: bool = False) -> list[str]:
    avisos: list[str] = []
    with tempfile.TemporaryDirectory() as tmp:
        corpus.CORPUS_DIR = Path(tmp)
        for cfg in corpus.FULL_PE_NORMS:
            nucleo = RAIZ / "vault" / "normas" / cfg["folder"]
            fuente = RAIZ / "corpus_full" / "_spij_cache" / f"{cfg.get('spij')}.txt"
            if (carpetas and cfg["folder"] not in carpetas) or not nucleo.exists() or not fuente.exists():
                continue
            curadas = _fichas(nucleo)
            if not curadas:
                continue
            texto = fuente.read_text(encoding="utf-8")
            for antes, despues in corpus.CORRECCIONES_FUENTE.get(cfg["spij"], []):
                texto = texto.replace(antes, despues)
            extra = {"marcador_fin": cfg["marcador_fin"]} if cfg.get("marcador_fin") else {}
            (Path(tmp) / "normas" / cfg["folder"]).mkdir(parents=True)
            corpus.escribir_norma_consolidada(cfg, consolidar(texto, date.fromisoformat(cfg["vig"]), cfg.get("marcador_cuerpo"), **extra), [])
            en_fuente = dict(_ordenes(Path(tmp) / "normas" / cfg["folder"]).values())
            for p, (articulo, orden) in _ordenes(nucleo).items():
                if en_fuente.get(articulo) not in (None, orden):
                    if ordenar:
                        _poner_orden(p, en_fuente[articulo])
                    else:
                        avisos.append(f"{articulo}: orden_documento {orden}; en la fuente {en_fuente[articulo]} (--ordenar lo corrige)")
            if cfg["norma_id"] in NORMAS_COTEJADAS:
                continue
            leidas = _fichas(Path(tmp) / "normas" / cfg["folder"])
            for articulo, versiones in curadas.items():
                if articulo in COTEJADAS or articulo not in leidas:
                    continue
                if set(versiones) != set(leidas[articulo]):
                    avisos.append(f"{articulo}: fechas {sorted(versiones)}; en la fuente {sorted(leidas[articulo])}")
                    continue
                for desde, (hasta, estado, palabras) in versiones.items():
                    h, e, w = leidas[articulo][desde]
                    if (hasta, estado) != (h, e):
                        avisos.append(f"{articulo}@{desde}: {estado} hasta {hasta}; en la fuente {e} hasta {h}")
                    if palabras != w:
                        avisos.append(f"{articulo}@{desde}: el texto no coincide con la fuente")
    for archivo, pais in ARCHIVOS.items():
        for nombre, cfg in cargar(RAIZ / "fuentes" / f"{archivo}.yaml").items():
            if not carpetas or nombre in carpetas:
                if not any((RAIZ / "corpus_full" / "vault" / "normas" / nombre).glob("*art-*.md")):
                    avisos.append(f"{nombre}: está en fuentes/{archivo}.yaml y no tiene artículos. Corre: python scripts/regenerar_externas.py --pais {archivo} --descargar {nombre}")
                difieren = diferencias_nucleo(nombre, cfg, copias_recientes(RAIZ / "corpus_full" / "_fuentes", pais), RAIZ / "vault")
                avisos += [x for x in difieren if x.partition("@")[0] not in CAMBIADAS_EN]
    if not carpetas or "co-ley-1231-2008" in carpetas:
        avisos += _parrafos_sin_respaldo()
    return avisos


if __name__ == "__main__":
    argumentos = set(sys.argv[1:])
    if not (RAIZ / "corpus_full").exists():
        raise SystemExit("Esta comprobación necesita las copias de las fuentes oficiales (corpus_full/), que no están en GitHub. "
                         "La corre quien mantiene el proyecto antes de publicar. Para tu aporte basta `iusgraph validate`.")
    pedidas, ordenar = argumentos - {"--ordenar"}, "--ordenar" in argumentos
    # Una tarea por norma: son independientes entre sí
    todas = pedidas or {d.name for d in (RAIZ / "vault" / "normas").iterdir() if (d / "norma.md").exists()}
    with ProcessPoolExecutor(max_workers=8) as grupo:
        tareas = [grupo.submit(diferencias, {c}, ordenar) for c in sorted(todas, key=lambda c: (c not in ("pe-ley-26702", "co-decreto-2555-2010", "pe-dl-295"), c))]
        lista = sorted({x for t in tareas for x in t.result()})
    print("\n".join(lista) or "Las fichas del núcleo coinciden con la fuente.")
    raise SystemExit(1 if lista else 0)
