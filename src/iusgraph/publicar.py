"""Publicación del corpus completo en Hugging Face, desde la PC del mantenedor.

El repositorio de GitHub guarda solo el núcleo curado (`vault/`); el corpus completo vive en `corpus_full/vault`
(fuera de git) y en Hugging Face. Publicar el núcleo solo reemplazaría miles de artículos por unas decenas, por eso:

- `sincronizar_nucleo` lleva al corpus completo lo nuevo o cambiado del núcleo, sin pisar las fichas `norma.md`
  que ya existen allí (el corpus completo les agrega campos de auditoría);
- `comparar_conteos` impide subir un dataset con menos filas que el publicado.

La subida usa la sesión local de `huggingface_hub` (`hf auth login`): ningún token va al repositorio.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from pathlib import Path

TABLAS_VIGILADAS = ("articulos", "normas", "aristas")


@dataclass
class Sincronizacion:
    copiados: list[str] = field(default_factory=list)
    actualizados: list[str] = field(default_factory=list)
    normas_distintas: list[str] = field(default_factory=list)  # norma.md que difieren y no se pisaron


def _igual_sin_cr(a: Path, b: Path) -> bool:
    return a.read_bytes().replace(b"\r\n", b"\n") == b.read_bytes().replace(b"\r\n", b"\n")


_CAMPOS_DERIVADOS_ARTICULO = ("ruta_estructural", "orden_documento")


def _copiar_preservando_estructura(origen: Path, destino: Path) -> bool:
    """Copia `origen` a `destino` preservando campos estructurales derivados si el origen no los declara.

    Devuelve True si el destino cambió realmente, False si solo difería en esos campos derivados.
    """
    import yaml

    src_raw = origen.read_text(encoding="utf-8")
    if not destino.exists() or not src_raw.startswith("---"):
        destino.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(origen, destino)
        return True
    dst_raw = destino.read_text(encoding="utf-8")
    if not dst_raw.startswith("---"):
        shutil.copyfile(origen, destino)
        return True
    sp, dp = src_raw.split("---", 2), dst_raw.split("---", 2)
    if len(sp) < 3 or len(dp) < 3:
        shutil.copyfile(origen, destino)
        return True
    sfm, dfm = yaml.safe_load(sp[1]) or {}, yaml.safe_load(dp[1]) or {}
    if sfm.get("entity_type") != "articulo":
        shutil.copyfile(origen, destino)
        return True
    heredados = {k: dfm[k] for k in _CAMPOS_DERIVADOS_ARTICULO if k in dfm and k not in sfm}
    if not heredados:
        shutil.copyfile(origen, destino)
        return True
    sfm_merged = {**sfm, **heredados}
    if sfm_merged == dfm and sp[2].replace("\r\n", "\n") == dp[2].replace("\r\n", "\n"):
        return False
    fm_txt = yaml.safe_dump(sfm_merged, sort_keys=False, allow_unicode=True).strip()
    destino.write_text(f"---\n{fm_txt}\n---{sp[2]}", encoding="utf-8")
    return True


def sincronizar_nucleo(nucleo: Path, completo: Path, *, aplicar: bool = True) -> Sincronizacion:
    """Copia al corpus completo los .md del núcleo que faltan o cambiaron (salvo norma.md ya existentes)."""
    res = Sincronizacion()
    for origen in sorted(nucleo.rglob("*.md")):
        rel = origen.relative_to(nucleo)
        destino = completo / rel
        if not destino.exists():
            res.copiados.append(rel.as_posix())
            if aplicar:
                destino.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(origen, destino)
        elif _igual_sin_cr(origen, destino):
            continue
        elif origen.name == "norma.md":
            res.normas_distintas.append(rel.as_posix())
            continue
        else:
            if aplicar:
                if _copiar_preservando_estructura(origen, destino):
                    res.actualizados.append(rel.as_posix())
            else:
                res.actualizados.append(rel.as_posix())
    return res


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
