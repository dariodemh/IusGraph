#!/usr/bin/env python3
"""Descarga el dataset LexGraph desde Hugging Face Hub y prepara `dist/lexgraph.db` local.

Permite operar LexGraph MCP 100% offline con el ordenamiento completo alojado en Hugging Face,
sin necesidad de almacenar corpus masivos en GitHub.
"""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

from lexgraph_pe.compiler import compile_parquet_to_sqlite


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo-id", required=True, help="Ej. tu-usuario/lexgraph")
    parser.add_argument("--out-dir", type=Path, default=Path("dist"))
    parser.add_argument(
        "--rebuild-from-parquet",
        action="store_true",
        help="Reconstruye lexgraph.db desde data/*.parquet aunque exista lexgraph.db precompilada en HF",
    )
    args = parser.parse_args()

    from huggingface_hub import hf_hub_download, snapshot_download

    args.out_dir.mkdir(parents=True, exist_ok=True)
    db_dest = args.out_dir / "lexgraph.db"

    if not args.rebuild_from_parquet:
        try:
            cached_db = hf_hub_download(repo_id=args.repo_id, repo_type="dataset", filename="lexgraph.db")
            shutil.copy2(cached_db, db_dest)
            print(f"Base SQLite descargada en {db_dest} desde https://huggingface.co/datasets/{args.repo_id}")
            return
        except Exception as exc:
            print(f"No se encontró lexgraph.db precompilada ({exc}); descargando Parquet...", file=sys.stderr)

    snap = Path(
        snapshot_download(
            repo_id=args.repo_id,
            repo_type="dataset",
            allow_patterns=["data/*.parquet"],
        )
    )
    parquet_dir = snap / "data"
    if not parquet_dir.exists():
        print("[ERROR] El repositorio HF no contiene archivos data/*.parquet.", file=sys.stderr)
        raise SystemExit(1)

    counts = compile_parquet_to_sqlite(parquet_dir, db_dest)
    print(f"Base SQLite reconstruida en {db_dest}: {counts}")


if __name__ == "__main__":
    main()
