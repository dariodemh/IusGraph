#!/usr/bin/env python3
"""Punto de entrada de escritorio para IusGraph Desktop (empaquetable en Windows .exe y macOS .app/.dmg).

Al abrirse con doble clic:
1. Verifica en segundo plano si existe una versión más nueva de la app en GitHub Releases (`dariodemh/IusGraph`).
2. Verifica si `iusgraph.db` local existe o si cambió el ETag en Hugging Face (`dariodemh/iusgraph`), descargando la base actualizada.
3. Levanta el visor web interactivo en http://127.0.0.1:8766 y lo abre automáticamente en el navegador.
4. Opcionalmente arranca el servidor MCP local (`--mcp`) o ejecuta auto-actualización del instalador (`--upgrade-app`).
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path
from typing import Any

from iusgraph import __version__ as APP_VERSION
from iusgraph.mcp_server import create_mcp_server
from iusgraph.viewer import serve_local_viewer

DEFAULT_HF_REPO = os.environ.get("IUSGRAPH_HF_REPO", "dariodemh/iusgraph")
DEFAULT_GH_REPO = os.environ.get("IUSGRAPH_GH_REPO", "dariodemh/IusGraph")
HF_DB_URL = f"https://huggingface.co/datasets/{DEFAULT_HF_REPO}/resolve/main/iusgraph.db"
GH_LATEST_RELEASE_URL = f"https://api.github.com/repos/{DEFAULT_GH_REPO}/releases/latest"


def _parse_version(v: str) -> tuple[int, ...]:
    cleaned = v.strip().lstrip("vV")
    parts = []
    for tok in cleaned.split("."):
        num = "".join(ch for ch in tok if ch.isdigit())
        parts.append(int(num) if num else 0)
    return tuple(parts) or (0,)


def get_data_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
        return base / "IusGraph"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "IusGraph"
    return Path.home() / ".iusgraph"


def _remote_etag(url: str, timeout: float = 4.0) -> str | None:
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": f"IusGraph/{APP_VERSION}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.headers.get("ETag") or resp.headers.get("X-Linked-Etag")
    except Exception:
        return None


def ensure_db(db_path: Path, force_update: bool = False, check_remote: bool = True) -> Path:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    etag_file = db_path.with_suffix(".etag")
    local_etag = etag_file.read_text(encoding="utf-8").strip() if etag_file.exists() else None
    remote_etag = _remote_etag(HF_DB_URL) if (check_remote or force_update or not db_path.exists()) else None

    needs_download = (
        force_update
        or not db_path.exists()
        or (remote_etag is not None and local_etag is not None and remote_etag != local_etag)
    )
    if not needs_download:
        return db_path

    print(f"Descargando base actualizada IusGraph desde {HF_DB_URL} ...")
    tmp = db_path.with_suffix(".db.tmp")
    urllib.request.urlretrieve(HF_DB_URL, tmp)
    tmp.replace(db_path)
    if remote_etag:
        etag_file.write_text(remote_etag, encoding="utf-8")
    print(f"Base descargada en {db_path} ({db_path.stat().st_size // 1024} KB).")
    return db_path


def check_github_release(timeout: float = 4.0) -> dict[str, Any] | None:
    """Consulta GitHub Releases para detectar una versión más reciente de IusGraph Desktop."""
    req = urllib.request.Request(
        GH_LATEST_RELEASE_URL,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"IusGraph/{APP_VERSION}",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, ValueError):
        return None

    latest_tag = str(data.get("tag_name") or "").strip()
    if not latest_tag or _parse_version(latest_tag) <= _parse_version(APP_VERSION):
        return None

    win_asset = None
    mac_asset = None
    for asset in data.get("assets") or []:
        name = str(asset.get("name") or "").lower()
        url = asset.get("browser_download_url")
        if name.endswith(".exe") and "setup" in name:
            win_asset = url
        elif name.endswith(".dmg"):
            mac_asset = url

    return {
        "current_version": APP_VERSION,
        "latest_version": latest_tag.lstrip("vV"),
        "tag_name": latest_tag,
        "html_url": data.get("html_url"),
        "windows_installer_url": win_asset,
        "macos_dmg_url": mac_asset,
    }


def upgrade_app(silent: bool = False) -> bool:
    """Descarga y ejecuta el instalador más reciente desde GitHub Releases."""
    info = check_github_release(timeout=8.0)
    if not info:
        print(f"IusGraph {APP_VERSION} ya está en la última versión disponible.")
        return False

    print(f"Nueva versión detectada: v{info['latest_version']} (actual: v{APP_VERSION})")
    if sys.platform == "win32" and info.get("windows_installer_url"):
        url = info["windows_installer_url"]
        installer_path = Path(tempfile.gettempdir()) / f"IusGraph-Setup-{info['latest_version']}-win64.exe"
        print(f"Descargando instalador Windows desde {url} ...")
        urllib.request.urlretrieve(url, installer_path)
        flags = ["/SILENT", "/CLOSEAPPLICATIONS", "/RESTARTAPPLICATIONS"] if silent else ["/CLOSEAPPLICATIONS", "/RESTARTAPPLICATIONS"]
        print(f"Lanzando actualizador: {installer_path} {' '.join(flags)}")
        subprocess.Popen([str(installer_path), *flags])
        return True

    target = info.get("macos_dmg_url") or info.get("html_url")
    if target:
        print(f"Abriendo descarga oficial: {target}")
        webbrowser.open(target)
        return True
    return False


def _notify_update_async() -> None:
    info = check_github_release(timeout=4.0)
    if info:
        print(
            f"[Actualización disponible] IusGraph v{info['latest_version']} "
            f"(actual: v{APP_VERSION}). Ejecuta con --upgrade-app o visita {info['html_url']}"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="IusGraph Desktop — Visor Jurídico y Servidor MCP")
    parser.add_argument("--version", action="version", version=f"IusGraph Desktop {APP_VERSION}")
    parser.add_argument("--update", action="store_true", help="Forzar descarga de la última base desde Hugging Face")
    parser.add_argument("--upgrade-app", action="store_true", help="Buscar y aplicar la última versión del instalador en GitHub Releases")
    parser.add_argument("--silent", action="store_true", help="Aplicar actualización de Windows en modo silencioso")
    parser.add_argument("--no-check", action="store_true", help="Omitir verificación automática de actualizaciones al iniciar")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--mcp", action="store_true", help="Ejecutar como servidor MCP (stdio) en lugar de abrir el visor")
    parser.add_argument("--db", type=Path, default=None)
    args = parser.parse_args()

    if args.upgrade_app:
        upgraded = upgrade_app(silent=args.silent)
        if upgraded:
            return

    data_dir = get_data_dir()
    db_path = args.db or (data_dir / "iusgraph.db")
    ensure_db(db_path, force_update=args.update, check_remote=not args.no_check)

    if not args.no_check and not args.mcp:
        threading.Thread(target=_notify_update_async, daemon=True).start()

    if args.mcp:
        server = create_mcp_server(db_path, proposals_dir=data_dir / "proposals")
        server.run(transport="stdio")
    else:
        serve_local_viewer(db_path, host="127.0.0.1", port=args.port, open_browser=True)


if __name__ == "__main__":
    main()
