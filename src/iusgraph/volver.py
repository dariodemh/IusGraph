"""Vuelve el dataset de Hugging Face a una versión anterior, en un solo commit y sin borrar la historia.

    python -m iusgraph.volver --a anterior              muestra qué cambiaría
    python -m iusgraph.volver --a antes-de-123 --aplicar

`anterior` es la última marca `antes-de-…`, que se pone antes de cada publicación. La versión que se deja también se
marca, así que volver también se puede deshacer. Después de volver, el robot no publica nada solo hasta que una persona
apruebe una publicación: si no, traería de nuevo lo que se quitó.
"""

from __future__ import annotations

import argparse
import os
import re
from typing import Any

VUELTA = "Vuelve a "  # así empieza el commit de una vuelta atrás
_MARCA = re.compile(r"antes-de-(\d+)$")


def actual(api: Any, repo: str) -> str:
    return next(r.target_commit for r in api.list_repo_refs(repo, repo_type="dataset").branches if r.name == "main")


def recien_vuelto(api: Any, repo: str, revision: str | None = None) -> bool:
    """Lo publicado es una vuelta atrás que todavía nadie reemplazó."""
    return str(api.list_repo_commits(repo, repo_type="dataset", revision=revision)[0].title).startswith(VUELTA)


def resolver(api: Any, repo: str, a: str) -> str:
    if a != "anterior":
        return a
    hoy = actual(api, repo)
    marcas = [(int(m[1]), t.name) for t in api.list_repo_refs(repo, repo_type="dataset").tags if (m := _MARCA.match(t.name)) and t.target_commit != hoy]
    if not marcas:
        raise SystemExit("[ERROR] Todavía no hay ninguna versión anterior marcada.")
    return max(marcas)[1]


def diferencias(api: Any, repo: str, hoy: str, destino: str) -> tuple[list[str], list[str]]:
    """(archivos que hay que traer de `destino`, archivos que hoy sobran)"""
    def arbol(rev: str) -> dict[str, str]:
        return {f.path: f.blob_id for f in api.list_repo_tree(repo, recursive=True, revision=rev, repo_type="dataset") if hasattr(f, "blob_id")}

    ahora, antes = arbol(hoy), arbol(destino)
    if not antes:
        raise SystemExit(f"[ERROR] {destino} no tiene archivos.")
    return sorted(p for p, b in antes.items() if ahora.get(p) != b), sorted(ahora.keys() - antes.keys())


def volver(api: Any, repo: str, a: str, *, aplicar: bool = False, marca: str = "") -> tuple[str, list[str], list[str]]:
    a, hoy = resolver(api, repo, a), actual(api, repo)
    traer, quitar = diferencias(api, repo, hoy, a)
    if aplicar and (traer or quitar):
        from huggingface_hub import CommitOperationCopy, CommitOperationDelete

        if marca:
            api.create_tag(repo, tag=marca, revision=hoy, repo_type="dataset", exist_ok=True)
        # `parent_commit`: si alguien publicó mientras tanto, Hugging Face lo rechaza
        api.create_commit(repo, [*(CommitOperationCopy(p, p, src_revision=a) for p in traer), *(CommitOperationDelete(p) for p in quitar)],
                          commit_message=f"{VUELTA}{a}", repo_type="dataset", parent_commit=hoy)
    return a, traer, quitar


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--repo-id", default=os.environ.get("DATASET"), required="DATASET" not in os.environ)
    p.add_argument("--a", required=True, help="marca o commit de Hugging Face, o `anterior`")
    p.add_argument("--marca", default="", help="nombre con que se marca la versión que se deja")
    p.add_argument("--aplicar", action="store_true", help="sin esto solo muestra qué cambiaría")
    a = p.parse_args()
    from huggingface_hub import HfApi

    version, traer, quitar = volver(HfApi(), a.repo_id, a.a, aplicar=a.aplicar, marca=a.marca)
    print(f"{'Se volvió' if a.aplicar else 'Volvería'} a `{version}`: {len(traer)} archivos con el contenido de entonces y {len(quitar)} que se quitan.\n")
    for ruta in [*traer, *(f"{q} (se quita)" for q in quitar)][:30]:
        print(f"- `{ruta}`")


if __name__ == "__main__":
    main()
