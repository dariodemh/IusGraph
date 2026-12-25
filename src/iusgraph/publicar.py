"""Publicación del corpus completo en Hugging Face, desde la PC del mantenedor.

El repositorio de GitHub guarda solo el núcleo curado (`vault/`); el corpus completo vive en `corpus_full/vault`
(fuera de git) y en Hugging Face. Publicar el núcleo solo reemplazaría miles de artículos por unas decenas, por eso:

- `sincronizar_nucleo` lleva al corpus completo lo nuevo o cambiado del núcleo; conserva los campos que solo
  tiene el corpus completo (fecha de auditoría, lugar en la norma);
- `comparar_conteos` impide subir un dataset con menos filas que el publicado.

La subida usa la sesión local de `huggingface_hub` (`hf auth login`): ningún token va al repositorio.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from pathlib import Path

from .parser import COTEJOS

TABLAS_VIGILADAS = ("articulos", "normas", "aristas")


@dataclass
class Sincronizacion:
    copiados: list[str] = field(default_factory=list)
    actualizados: list[str] = field(default_factory=list)


def _igual_sin_cr(a: Path, b: Path) -> bool:
    return a.read_bytes().replace(b"\r\n", b"\n") == b.read_bytes().replace(b"\r\n", b"\n")


# Campos que el corpus completo agrega y el núcleo no declara
_CAMPOS_DEL_CORPUS = {"articulo": ("ruta_estructural", "orden_documento"), "norma": ("fecha_auditoria_fuente",)}


def _contenido_fusionado(origen: Path, destino: Path) -> str | None:
    """Texto que debe quedar en `destino` al llevarle `origen`, o None si no cambiaría nada.

    Conserva los campos que el destino ya tiene y el origen no declara (`_CAMPOS_DEL_CORPUS`).
    """
    import yaml

    from .parser import leer_yaml

    src_raw = origen.read_text(encoding="utf-8")
    if not destino.exists():
        return src_raw
    dst_raw = destino.read_text(encoding="utf-8")
    sp, dp = src_raw.split("---", 2), dst_raw.split("---", 2)
    if not src_raw.startswith("---") or not dst_raw.startswith("---") or len(sp) < 3 or len(dp) < 3:
        return src_raw
    sfm, dfm = leer_yaml(sp[1]) or {}, leer_yaml(dp[1]) or {}
    heredados = {k: dfm[k] for k in _CAMPOS_DEL_CORPUS.get(sfm.get("entity_type"), ()) if k in dfm and k not in sfm}
    if not heredados:
        return src_raw
    sfm_merged = {**sfm, **heredados}
    if sfm_merged == dfm and sp[2].replace("\r\n", "\n").strip() == dp[2].replace("\r\n", "\n").strip():
        return None
    fm_txt = yaml.safe_dump(sfm_merged, sort_keys=False, allow_unicode=True).strip()
    return f"---\n{fm_txt}\n---{sp[2]}"


def sincronizar_nucleo(nucleo: Path, completo: Path, *, aplicar: bool = True) -> Sincronizacion:
    """Copia al corpus completo los .md del núcleo que faltan o cambiaron."""
    res = Sincronizacion()
    for origen in sorted([*nucleo.rglob("*.md"), *nucleo.glob(COTEJOS)]):
        rel = origen.relative_to(nucleo)
        destino = completo / rel
        if not destino.exists():
            res.copiados.append(rel.as_posix())
            if aplicar:
                destino.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(origen, destino)
        elif _igual_sin_cr(origen, destino):
            continue
        elif origen.suffix != ".md":
            res.actualizados.append(rel.as_posix())
            if aplicar:
                shutil.copyfile(origen, destino)
        else:
            # Se evalúa igual en --dry-run, para no anunciar como cambio lo que solo difiere en campos derivados.
            contenido = _contenido_fusionado(origen, destino)
            if contenido is None:
                continue
            res.actualizados.append(rel.as_posix())
            if aplicar:
                destino.write_text(contenido, encoding="utf-8", newline="")
    return res


def linajes_de(origen: object) -> set[str]:
    """Identificadores estables (`pe/ley/1/prov/5`) de un `articulos.parquet` local o abierto en Hugging Face."""
    import pyarrow.parquet as pq

    return {x for x in pq.read_table(origen, columns=["linaje_id"]).column(0).to_pylist() if x}


def linajes_perdidos(local: set[str], publicado: set[str], retirados: set[str]) -> list[str]:
    """Artículos publicados que ya no estarían con ese nombre. Un artículo que cambia de identificador rompe los enlaces
    y las citas de los demás, y las cuentas no lo notan: sale uno y entra otro. Cada uno debe retirarse por su nombre."""
    return sorted(publicado - local - retirados)


def contar_filas(dataset: Path) -> dict[str, int]:
    import pyarrow.parquet as pq

    return {p.stem: pq.ParquetFile(p).metadata.num_rows for p in sorted(dataset.glob("*.parquet"))}


def contar_filas_hf(repo_id: str) -> dict[str, int]:
    """Filas de las tablas vigiladas en el dataset publicado; {} si el repositorio aún no tiene datos."""
    import pyarrow.parquet as pq
    from huggingface_hub import HfApi, hf_hub_download

    publicados = set(HfApi().list_repo_files(repo_id, repo_type="dataset"))
    conteos: dict[str, int] = {}
    for tabla in TABLAS_VIGILADAS:
        ruta = f"data/{tabla}.parquet"
        if ruta in publicados:
            conteos[tabla] = pq.ParquetFile(hf_hub_download(repo_id, ruta, repo_type="dataset")).metadata.num_rows
    return conteos


def comparar_conteos(local: dict[str, int], publicado: dict[str, int]) -> list[str]:
    """Tablas vigiladas que bajarían de filas al publicar (lista vacía si no se pierde nada)."""
    return [
        f"{t}: {publicado[t]} publicadas -> {local.get(t, 0)} locales"
        for t in TABLAS_VIGILADAS
        if t in publicado and local.get(t, 0) < publicado[t]
    ]


def poner_cifras(db: Path, raiz: Path) -> list[str]:
    """Pone en README y en la ficha del dataset las cifras de la base que se va a publicar. Devuelve los archivos que cambió."""
    import re
    import sqlite3

    c = sqlite3.connect(db)
    n = {t: c.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in ("articulos", "normas", "aristas", "materias", "jurisprudencia", "antinomias", "wiki")}
    por_pais = dict(c.execute("SELECT jurisdiccion, count(*) FROM normas GROUP BY 1 ORDER BY 2 DESC"))
    c.close()
    num, cambiados = r"\d+(?:[.,]\d{3})*", []
    es, en = (lambda x: f"{x:,}".replace(",", ".")), (lambda x: f"{x:,}")
    rotulos = {"README.md": (es, {"normas": "normas", "articulos": "versiones de artículos", "aristas": "aristas", "materias": "materias", "jurisprudencia": "resoluciones", "antinomias": "antinomias", "wiki": "páginas wiki"},
                             {"pe": "Perú", "co": "Colombia", "cl": "Chile", "can": "Comunidad Andina", "mila": "MILA", "es": "España", "ue": "Unión Europea"}),
               "README.en.md": (en, {"normas": "statutes", "articulos": "article versions", "aristas": "(?:traceable )?edges", "materias": "legal domains", "jurisprudencia": "rulings", "antinomias": "antinomies", "wiki": "wiki"},
                                {"pe": "Peru", "co": "Colombia", "cl": "Chile", "can": "Andean Community", "mila": "MILA", "es": "Spain", "ue": "European Union"})}
    for nombre, (f, tablas, paises) in rotulos.items():
        ruta = raiz / nombre
        if not ruta.exists():
            continue
        s = antes = ruta.read_bytes().decode("utf-8")
        for t, rotulo in tablas.items():
            s = re.sub(rf"\*\*{num}(?= {rotulo})", f"**{f(n[t])}", s)
        for codigo, rotulo in paises.items():
            s = re.sub(rf"(?m)^(\| {rotulo} \| ){num}", rf"\g<1>{por_pais.get(codigo, 0)}", s)
        if s != antes:
            ruta.write_bytes(s.encode("utf-8"))
            cambiados.append(nombre)
    for nombre, f in (("DATASET_CARD.md", es), ("DATASET_CARD.en.md", en)):
        ficha = raiz / nombre
        if not ficha.exists():
            continue
        s = antes = ficha.read_bytes().decode("utf-8")
        for t in ("normas", "articulos", "aristas", "materias"):
            s = re.sub(rf"(?m)^(\| [^|\n]*\(`{t}`\) \| ){num}", rf"\g<1>{f(n[t])}", s)
        s = re.sub(r"(?m)^(\| (?:Jurisdicciones|Jurisdictions) \| )[^|]*(?=\|)", rf"\g<1>{len(por_pais)} ({', '.join(f'`{p}`: {k}' for p, k in por_pais.items())}) ", s)
        if s != antes:
            ficha.write_bytes(s.encode("utf-8"))
            cambiados.append(ficha.name)
    return cambiados
