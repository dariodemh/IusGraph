"""Genera `latest.json` para el auto-actualizador de Tauri v2 a partir de los artefactos firmados."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path


def _find_one(root: Path, pattern: str) -> Path | None:
    matches = sorted(root.rglob(pattern))
    return matches[0] if matches else None


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--assets-dir", type=Path, required=True)
    parser.add_argument("--repo", required=True, help="owner/repo (ej. dariodemh/IusGraph)")
    parser.add_argument("--tag", required=True, help="Tag del release (ej. v0.5.0)")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    version = args.tag.lstrip("v")
    base_url = f"https://github.com/{args.repo}/releases/download/{args.tag}"
    platforms: dict[str, dict[str, str]] = {}

    specs = [
        ("windows-x86_64", "*-setup.exe"),
        ("darwin-aarch64", "*aarch64*.app.tar.gz"),
        ("darwin-x86_64", "*x64*.app.tar.gz"),
        ("linux-x86_64", "*.AppImage"),
    ]

    for platform_key, glob_pat in specs:
        artifact = _find_one(args.assets_dir, glob_pat)
        if not artifact:
            print(f"[latest.json] Aviso: no se encontró artefacto para {platform_key} ({glob_pat})")
            continue
        sig_file = Path(str(artifact) + ".sig")
        if not sig_file.exists():
            print(f"[latest.json] Aviso: no se encontró firma {sig_file.name}")
            continue
        signature = sig_file.read_text(encoding="utf-8").strip()
        platforms[platform_key] = {
            "signature": signature,
            "url": f"{base_url}/{artifact.name}",
        }
        print(f"[latest.json] Registrado {platform_key} -> {artifact.name}")

    if not platforms:
        raise RuntimeError("No se encontró ningún artefacto firmado para generar latest.json")

    manifest = {
        "version": version,
        "notes": f"IusGraph Desktop {args.tag}",
        "pub_date": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "platforms": platforms,
    }
    args.out.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"[latest.json] Escrito en {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
