"""Compila `iusgraph-engine` con PyInstaller y lo copia a `desktop/src-tauri/binaries/`."""

from __future__ import annotations

import argparse
import os
import platform
import shutil
import stat
import subprocess
import sys
from pathlib import Path


def detect_rust_target() -> str:
    try:
        out = subprocess.check_output(["rustc", "-vV"], text=True)
        for line in out.splitlines():
            if line.startswith("host:"):
                return line.split(":", 1)[1].strip()
    except Exception:
        pass

    sys_name = platform.system().lower()
    machine = platform.machine().lower()
    if sys_name == "windows":
        return "x86_64-pc-windows-msvc"
    if sys_name == "darwin":
        return "aarch64-apple-darwin" if machine in ("arm64", "aarch64") else "x86_64-apple-darwin"
    return "x86_64-unknown-linux-gnu"


def main() -> int:
    parser = argparse.ArgumentParser(description="Compila el sidecar autónomo de IusGraph")
    parser.add_argument("--target", default=None, help="Rust target triple (por defecto: host actual)")
    args = parser.parse_args()

    repo_root = Path(__file__).resolve().parents[2]
    sidecar_dir = repo_root / "desktop" / "sidecar"
    entrypoint = sidecar_dir / "entrypoint.py"
    binaries_dir = repo_root / "desktop" / "src-tauri" / "binaries"
    binaries_dir.mkdir(parents=True, exist_ok=True)

    target = args.target or detect_rust_target()
    is_win = "windows" in target
    ext = ".exe" if is_win else ""

    dist_dir = sidecar_dir / "dist"
    work_dir = sidecar_dir / "build"
    spec_dir = sidecar_dir / "spec"

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--onefile",
        "--clean",
        "--noconfirm",
        "--name",
        "iusgraph-engine",
        "--distpath",
        str(dist_dir),
        "--workpath",
        str(work_dir),
        "--specpath",
        str(spec_dir),
        "--paths",
        str(repo_root / "src"),
        "--collect-submodules",
        "iusgraph",
        "--collect-submodules",
        "mcp.server",
        "--collect-submodules",
        "mcp.shared",
        "--collect-submodules",
        "mcp.types",
        "--exclude-module",
        "mcp.cli",
        "--collect-submodules",
        "uvicorn",
        "--collect-submodules",
        "starlette",
        "--collect-submodules",
        "sse_starlette",
        "--collect-submodules",
        "anyio",
        "--collect-submodules",
        "websockets",
        "--collect-submodules",
        "pydantic",
        "--collect-data",
        "iusgraph",
        "--collect-data",
        "certifi",
        "--hidden-import",
        "sqlite3",
        "--hidden-import",
        "yaml",
        str(entrypoint),
    ]

    print(f"[build_sidecar] Target: {target}", flush=True)
    print(f"[build_sidecar] Ejecutando: {' '.join(cmd)}", flush=True)
    subprocess.run(cmd, check=True, cwd=str(repo_root))

    built_bin = dist_dir / f"iusgraph-engine{ext}"
    if not built_bin.exists():
        raise FileNotFoundError(f"No se generó el binario esperado: {built_bin}")

    dest_bin = binaries_dir / f"iusgraph-engine-{target}{ext}"
    shutil.copy2(built_bin, dest_bin)
    if not is_win:
        dest_bin.chmod(dest_bin.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    if target == detect_rust_target():  # que arranque de verdad: un módulo que falte no lo avisa PyInstaller
        subprocess.run([str(dest_bin), "conectores"], check=True, timeout=180, stdout=subprocess.DEVNULL)

    size_mb = dest_bin.stat().st_size / (1024 * 1024)
    print(f"[build_sidecar] Sidecar listo: {dest_bin} ({size_mb:.2f} MB)", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
