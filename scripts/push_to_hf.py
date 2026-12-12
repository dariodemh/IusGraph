#!/usr/bin/env python3
"""Sube el dataset compilado (`dist/dataset/`) y la Dataset Card a Hugging Face Hub."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo-id", required=True, help="Ej. tu-usuario/lexgraph")
    parser.add_argument("--dist-dir", type=Path, default=Path("dist/dataset"))
    parser.add_argument("--readme", type=Path, default=Path("DATASET_CARD.md"))
    parser.add_argument("--db", type=Path, default=Path("dist/lexgraph.db"))
    parser.add_argument("--include-db", action="store_true", help="También sube dist/lexgraph.db al repositorio HF")
    args = parser.parse_args()

    if not args.dist_dir.exists() or not any(args.dist_dir.glob("*.parquet")):
        print(
            f"[ERROR] No se encontraron archivos .parquet en {args.dist_dir}. Ejecuta 'lexgraph compile' primero.",
            file=sys.stderr,
        )
        raise SystemExit(1)

    from huggingface_hub import HfApi

    api = HfApi()
    api.create_repo(repo_id=args.repo_id, repo_type="dataset", exist_ok=True)
    api.upload_folder(
        folder_path=str(args.dist_dir),
        repo_id=args.repo_id,
        repo_type="dataset",
        path_in_repo="data",
        commit_message="Actualización automática del grafo multijurisdicción LexGraph",
    )
    if args.include_db and args.db.exists():
        api.upload_file(
            path_or_fileobj=str(args.db),
            path_in_repo="lexgraph.db",
            repo_id=args.repo_id,
            repo_type="dataset",
            commit_message="Actualiza base SQLite FTS5 LexGraph",
        )
    if args.readme.exists():
        api.upload_file(
            path_or_fileobj=str(args.readme),
            path_in_repo="README.md",
            repo_id=args.repo_id,
            repo_type="dataset",
            commit_message="Actualiza Dataset Card",
        )
    print(f"Dataset publicado en https://huggingface.co/datasets/{args.repo_id}")


if __name__ == "__main__":
    main()
