#!/usr/bin/env python3
"""Guarda en un dataset PRIVADO de Hugging Face lo que no está en git ni en el corpus publicado: los textos tal como
se bajaron de cada fuente y las copias de lectura. Con eso el corpus se puede rehacer desde cualquier equipo.

    python scripts/copiar_fuentes_a_hf.py usuario/iusgraph-fuentes           muestra qué subiría
    python scripts/copiar_fuentes_a_hf.py usuario/iusgraph-fuentes --subir

Solo copia: no borra nada, ni aquí ni allá. Usa la sesión de `hf auth login` y, si se corta, al repetirlo sigue donde quedó.
"""

from __future__ import annotations

import argparse
import re
from pathlib import Path

CARPETAS = ("_fuentes", "_fuentes_nuevas", "_spij_cache", "_ext_cache", "_medicion", "_pendientes")
# Por si alguna clave terminó entre las fuentes: eso no se sube
NUNCA = re.compile(r"(^|/)\.|\.(env|pem|key|p12|pfx)$|(token|secret|credencial|credential|password|clave)[^/]*$", re.IGNORECASE)


def por_subir(corpus: Path) -> tuple[list[Path], list[Path]]:
    """(archivos que se copian, archivos que se dejan fuera)"""
    todos = sorted(f for c in CARPETAS for f in (corpus / c).rglob("*") if f.is_file())
    fuera = [f for f in todos if NUNCA.search(f.relative_to(corpus).as_posix())]
    return [f for f in todos if f not in set(fuera)], fuera


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("repo_id")
    p.add_argument("--corpus", type=Path, default=Path("corpus_full"))
    p.add_argument("--subir", action="store_true")
    a = p.parse_args()
    van, fuera = por_subir(a.corpus)
    for c in CARPETAS:
        suyos = [f for f in van if f.relative_to(a.corpus).parts[0] == c]
        print(f"{c}: {len(suyos)} archivos, {sum(f.stat().st_size for f in suyos) / 1e6:.0f} MB")
    for f in fuera:
        print(f"No se sube: {f}")
    if not van:
        raise SystemExit(f"[ERROR] No hay fuentes en {a.corpus}.")
    if not a.subir:
        print("No se subió nada. Repite con --subir.")
        return
    from huggingface_hub import HfApi

    api = HfApi()
    api.create_repo(a.repo_id, repo_type="dataset", private=True, exist_ok=True)
    if not api.repo_info(a.repo_id, repo_type="dataset").private:
        raise SystemExit(f"[ERROR] {a.repo_id} es público. Estas copias van a un dataset privado.")
    for c in CARPETAS:
        if any(f.relative_to(a.corpus).parts[0] == c for f in van):
            api.upload_folder(repo_id=a.repo_id, repo_type="dataset", folder_path=a.corpus / c, path_in_repo=c, commit_message=f"Copia de {c}",
                              ignore_patterns=[f.relative_to(a.corpus / c).as_posix() for f in fuera if f.relative_to(a.corpus).parts[0] == c] or None)
    print(f"Copiado en https://huggingface.co/datasets/{a.repo_id}")


if __name__ == "__main__":
    main()
