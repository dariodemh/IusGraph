"""Instala el conector del SPIJ dentro de la app: baja el paquete publicado y su Node, los comprueba y los deja listos.

Las versiones y sus huellas están fijadas aquí: si lo descargado no es exactamente eso, no se instala.
Para subir de versión, cambia el número y la huella (la publica GitHub en `digest` y Node en `SHASUMS256.txt`).
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from collections.abc import Callable
from pathlib import Path

VERSION = "0.3.1"
PAQUETE = (f"https://github.com/dariodemh/spijmcp/releases/download/v{VERSION}/spij-mcp-{VERSION}.mcpb",
           "bc68ba0bd8eb210a8abfe76a605180a099fc8a0e5b5e08646b918f1a0196d284")
NODE = "v24.24.0"
_NODES = {
    "win-x64.zip": "97cde0e6f2bfc44422cdb37ea507ca06f257b8bd70852ee532d44684e46561fc",
    "darwin-arm64.tar.gz": "a729e07b7a04780eaf657544ab0a6d6c25a64a06f835cbc4caf50d9fe4126e14",
    "darwin-x64.tar.gz": "584e8ea7a28ae61bd74d550c23883026b6febf7c0def35588a0ff62128875272",
    "linux-x64.tar.gz": "dde10a3a9dc4b3a942ecd0aef322dd9ed3ad869eebe7988cfba8101efd6ea937",
}


def node_de_este_equipo() -> tuple[str, str]:
    brazo = platform.machine().lower() in ("arm64", "aarch64")
    # Windows en ARM ejecuta sin problema el Node de 64 bits común
    clave = ("win-x64.zip" if sys.platform == "win32" else
             f"darwin-{'arm64' if brazo else 'x64'}.tar.gz" if sys.platform == "darwin" else
             "" if brazo else "linux-x64.tar.gz")
    if not clave:
        raise RuntimeError("Todavía no hay una versión del SPIJ para este tipo de computadora.")
    return f"https://nodejs.org/dist/{NODE}/node-{NODE}-{clave}", _NODES[clave]


def instalado(destino: Path) -> str:
    """Versión instalada y completa en `destino`, o cadena vacía."""
    nodo = destino / "runtime" / ("node.exe" if sys.platform == "win32" else "node")
    try:
        if not nodo.is_file() or not (destino / "src" / "server.js").is_file():
            return ""
        return str(json.loads((destino / "package.json").read_text(encoding="utf-8"))["version"])
    except (OSError, ValueError, KeyError):
        return ""


def _bajar(url: str, huella: str, a: Path, avisar: Callable[[int, int], None]) -> None:
    from .viewer import _ssl_context

    h, listo = hashlib.sha256(), 0
    pedido = urllib.request.Request(url, headers={"User-Agent": "IusGraph-Desktop"})
    with urllib.request.urlopen(pedido, timeout=60, context=_ssl_context()) as r, a.open("wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        while trozo := r.read(256 * 1024):
            f.write(trozo)
            h.update(trozo)
            listo += len(trozo)
            avisar(listo, total)
    if h.hexdigest() != huella:
        raise RuntimeError("Lo descargado no coincide con lo publicado. No se instaló nada.")


def _sacar_node(archivo: Path, a: Path) -> None:
    """Solo el ejecutable: npm y lo demás no hacen falta."""
    if zipfile.is_zipfile(archivo):
        with zipfile.ZipFile(archivo) as z:
            dentro = next(n for n in z.namelist() if n.count("/") == 1 and n.endswith("/node.exe"))
            with z.open(dentro) as o, a.open("wb") as d:
                shutil.copyfileobj(o, d)
        return
    with tarfile.open(archivo) as t:
        dentro = next(m for m in t if m.isfile() and m.name.count("/") == 2 and m.name.endswith("/bin/node"))
        origen = t.extractfile(dentro)
        assert origen is not None
        with origen, a.open("wb") as d:
            shutil.copyfileobj(origen, d)
    a.chmod(0o755)


def instalar(destino: Path, decir: Callable[[str], None] = print,
             paquete: tuple[str, str] | None = None, node: tuple[str, str] | None = None) -> str:
    """Deja el conector en `destino`. Si ya está en esta versión no hace nada; si algo falla, lo que había sigue igual."""
    if instalado(destino) == VERSION:
        decir("LISTO: ya estaba instalado")
        return VERSION
    piezas = [paquete or PAQUETE, node or node_de_este_equipo()]
    destino.parent.mkdir(parents=True, exist_ok=True)
    # Junto al destino: así el cambio final es solo un cambio de nombre
    with tempfile.TemporaryDirectory(prefix="spij-", dir=destino.parent, ignore_cleanup_errors=True) as tmp:
        base, nuevo = Path(tmp), Path(tmp) / "nuevo"
        bajados = []
        for i, (url, huella) in enumerate(piezas):
            ultimo = [-1]

            def avisar(listo: int, total: int, i: int = i, ultimo: list[int] = ultimo) -> None:
                # El paquete pesa mucho menos que Node: 10 % y 85 % de la barra
                p = int((10 * listo / total if i == 0 else 10 + 85 * listo / total)) if total else 10 * i
                if p != ultimo[0]:
                    ultimo[0] = p
                    decir(f"PROGRESO {p}")

            archivo = base / f"bajado-{i}"
            _bajar(url, huella, archivo, avisar)
            bajados.append(archivo)
        with zipfile.ZipFile(bajados[0]) as z:
            z.extractall(nuevo)  # zipfile no deja salir de la carpeta
        (nuevo / "runtime").mkdir(exist_ok=True)
        _sacar_node(bajados[1], nuevo / "runtime" / ("node.exe" if sys.platform == "win32" else "node"))
        if instalado(nuevo) != VERSION:
            raise RuntimeError("El paquete del SPIJ llegó incompleto. No se instaló nada.")
        viejo = base / "viejo"
        if destino.exists():
            os.replace(destino, viejo)
        try:
            os.replace(nuevo, destino)
        except OSError:
            if viejo.exists():
                os.replace(viejo, destino)
            raise
    decir("LISTO: instalado")
    return VERSION
