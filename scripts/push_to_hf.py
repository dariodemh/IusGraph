#!/usr/bin/env python3
"""Sube el dataset compilado (`dist/dataset/`) y la Dataset Card a Hugging Face Hub."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo-id", required=True, help="Ej. tu-usuario/iusgraph")
    parser.add_argument("--dist-dir", type=Path, default=Path("dist/dataset"))
    parser.add_argument("--readme", type=Path, default=Path("DATASET_CARD.md"))
    parser.add_argument("--db", type=Path, default=Path("dist/iusgraph.db"))
    parser.add_argument("--include-db", action="store_true", help="También sube dist/iusgraph.db al repositorio HF")
    parser.add_argument(
        "--include-web",
        action="store_true",
        help="Genera y sube las particiones web ligeras (`web/index.json` + `web/normas/*.json`) para carga bajo demanda.",
    )
    parser.add_argument(
        "--include-vault",
        type=Path,
        nargs="?",
        const=Path("corpus_full/vault"),
        default=None,
        help="Sube también el vault Markdown del corpus completo (por defecto corpus_full/vault) a `vault/` en HF. "
        "El corpus completo vive en Hugging Face; GitHub conserva solo el núcleo curado.",
    )
    parser.add_argument(
        "--permitir-reduccion",
        action="store_true",
        help="Sube aunque el dataset local tenga menos artículos, normas o aristas que el publicado (p. ej. una depuración deliberada).",
    )
    parser.add_argument(
        "--retirar", nargs="*", default=[], metavar="LINAJE",
        help="Artículos que dejan de existir con ese identificador (p. ej. pe/ley/1/prov/5), después de comprobar por qué.",
    )
    args = parser.parse_args()

    if not args.dist_dir.exists() or not any(args.dist_dir.glob("*.parquet")):
        print(
            f"[ERROR] No se encontraron archivos .parquet en {args.dist_dir}. Ejecuta 'iusgraph compile' primero.",
            file=sys.stderr,
        )
        raise SystemExit(1)

    from huggingface_hub import HfApi

    from iusgraph.publicar import comparar_conteos, contar_filas, contar_filas_hf, linajes_de, linajes_perdidos
    from iusgraph.volver import PUBLICA

    perdidas = comparar_conteos(contar_filas(args.dist_dir), contar_filas_hf(args.repo_id))
    if perdidas and not args.permitir_reduccion:
        print(
            "[ERROR] El dataset local es más chico que el publicado; no se sube nada:\n  - " + "\n  - ".join(perdidas)
            + "\n¿Compilaste el núcleo (vault/) en vez del corpus completo? Usa `iusgraph publish-hf`."
            "\nSi la reducción es deliberada, repite con --permitir-reduccion.",
            file=sys.stderr,
        )
        raise SystemExit(1)

    from huggingface_hub import HfFileSystem

    ruta, hf, publicados = f"datasets/{args.repo_id}/data/articulos.parquet", HfFileSystem(), set()
    if hf.exists(ruta):  # la primera vez no hay nada publicado
        with hf.open(ruta, "rb") as f:
            publicados = linajes_de(f)
    if fuera := linajes_perdidos(linajes_de(args.dist_dir / "articulos.parquet"), publicados, set(args.retirar)):
        print(
            f"[ERROR] {len(fuera)} artículos publicados ya no están con su identificador; no se sube nada:\n  - " + "\n  - ".join(fuera[:40])
            + "\nSi cambiaron de nombre por error, corrige el lector. Si de verdad se retiran, repite con --retirar y sus identificadores.",
            file=sys.stderr,
        )
        raise SystemExit(1)

    api = HfApi()
    if not api.repo_exists(args.repo_id, repo_type="dataset"):  # el permiso de GitHub sirve para subir, no para crear
        api.create_repo(repo_id=args.repo_id, repo_type="dataset", exist_ok=True)
    api.upload_folder(
        folder_path=str(args.dist_dir),
        repo_id=args.repo_id,
        repo_type="dataset",
        path_in_repo="data",
        commit_message=f"{PUBLICA} multijurisdicción IusGraph",
    )
    if args.include_db and args.db.exists():
        api.upload_file(
            path_or_fileobj=str(args.db),
            path_in_repo="iusgraph.db",
            repo_id=args.repo_id,
            repo_type="dataset",
            commit_message="Actualiza base SQLite FTS5 IusGraph",
        )
    if args.include_web and args.db.exists():
        from iusgraph.viewer import export_static_web

        web_dir = args.db.parent / "web"
        info_web = export_static_web(args.db, web_dir)
        print(
            f"Exportadas particiones web: index.json ({info_web['index_bytes'] // 1024} KB), "
            f"{info_web['normas_exported']} normas y {info_web.get('wikis_exported', 0)} wikis.",
            flush=True,
        )
        api.upload_folder(
            folder_path=str(web_dir),
            repo_id=args.repo_id,
            repo_type="dataset",
            path_in_repo="web",
            delete_patterns=["normas/*.json", "wiki/*.json", "jur/*.json"],
            commit_message="Actualiza índice ligero, wikis y paquetes JSON norma por norma (web/)",
        )
    if args.include_vault:
        if not (args.include_vault / "normas").exists():
            print(f"[ERROR] {args.include_vault} no parece un vault (falta normas/).", file=sys.stderr)
            raise SystemExit(1)
        api.upload_folder(
            folder_path=str(args.include_vault),
            repo_id=args.repo_id,
            repo_type="dataset",
            path_in_repo="vault",
            delete_patterns=["*.md"],  # sincroniza: artículos que ya no existen en el corpus se retiran de HF
            commit_message="Actualiza vault Markdown del corpus completo (consolidado por versiones)",
        )
        auditoria = args.include_vault.parent / "auditoria_vigencia.json"
        if auditoria.exists():
            api.upload_file(
                path_or_fileobj=str(auditoria),
                path_in_repo="auditoria_vigencia.json",
                repo_id=args.repo_id,
                repo_type="dataset",
                commit_message="Actualiza auditoría de vigencia del núcleo curado",
            )
    if args.readme.exists():
        api.upload_file(
            path_or_fileobj=str(args.readme),
            path_in_repo="README.md",
            repo_id=args.repo_id,
            repo_type="dataset",
            commit_message="Actualiza Dataset Card",
        )
    readme_en = args.readme.with_name(f"{args.readme.stem}.en{args.readme.suffix}")
    if readme_en.exists():
        api.upload_file(
            path_or_fileobj=str(readme_en),
            path_in_repo="README.en.md",
            repo_id=args.repo_id,
            repo_type="dataset",
            commit_message="Actualiza Dataset Card (English)",
        )
    print(f"Dataset publicado en https://huggingface.co/datasets/{args.repo_id}")


if __name__ == "__main__":
    main()
