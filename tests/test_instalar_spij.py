"""La app instala el SPIJ sola: solo si es exactamente lo publicado, y sin romper lo que ya había."""

from __future__ import annotations

import hashlib
import io
import json
import re
import sys
import tarfile
import zipfile
from pathlib import Path

import pytest

from iusgraph import instalar_spij as spij

NODO = "node.exe" if sys.platform == "win32" else "node"


def _pieza(ruta: Path) -> tuple[str, str]:
    return ruta.as_uri(), hashlib.sha256(ruta.read_bytes()).hexdigest()


def _paquete(ruta: Path, version: str = spij.VERSION, extra: dict[str, str] | None = None) -> tuple[str, str]:
    with zipfile.ZipFile(ruta, "w") as z:
        for nombre, texto in {"src/server.js": "// servidor", "package.json": json.dumps({"version": version}), **(extra or {})}.items():
            z.writestr(nombre, texto)
    return _pieza(ruta)


def _node_zip(ruta: Path) -> tuple[str, str]:
    with zipfile.ZipFile(ruta, "w") as z:
        z.writestr("node-v1-win-x64/node_modules/npm/node.exe", "otro")
        z.writestr("node-v1-win-x64/node.exe", "soy node")
    return _pieza(ruta)


def _node_tar(ruta: Path) -> tuple[str, str]:
    with tarfile.open(ruta, "w:gz") as t:
        for nombre, texto in (("node-v1/lib/bin/node", b"otro"), ("node-v1/bin/node", b"soy node")):
            m = tarfile.TarInfo(nombre)
            m.size = len(texto)
            t.addfile(m, io.BytesIO(texto))
    return _pieza(ruta)


@pytest.mark.parametrize("node", [_node_zip, _node_tar])
def test_instala_y_la_segunda_vez_no_hace_nada(tmp_path, node):
    destino, dicho = tmp_path / "app" / "spij", []
    piezas = {"paquete": _paquete(tmp_path / "p.zip"), "node": node(tmp_path / "n")}
    assert spij.instalar(destino, dicho.append, **piezas) == spij.VERSION
    assert (destino / "runtime" / NODO).read_bytes() == b"soy node"
    assert "PROGRESO 95" in dicho and dicho[-1] == "LISTO: instalado"
    assert [x.name for x in destino.parent.iterdir()] == ["spij"]  # no deja restos
    (tmp_path / "p.zip").unlink()
    assert spij.instalar(destino, dicho.append, **piezas) == spij.VERSION


def test_si_no_es_lo_publicado_no_se_instala_y_lo_anterior_sigue(tmp_path):
    destino = tmp_path / "spij"
    (destino / "src").mkdir(parents=True)
    (destino / "src" / "server.js").write_text("versión anterior", encoding="utf-8")
    url, _ = _paquete(tmp_path / "p.zip")
    with pytest.raises(RuntimeError, match="no coincide"):
        spij.instalar(destino, lambda _: None, paquete=(url, "0" * 64), node=_node_zip(tmp_path / "n"))
    assert (destino / "src" / "server.js").read_text(encoding="utf-8") == "versión anterior"


def test_actualiza_la_version_anterior(tmp_path):
    destino = tmp_path / "spij"
    (destino / "src").mkdir(parents=True)
    (destino / "src" / "viejo.js").write_text("x", encoding="utf-8")
    spij.instalar(destino, lambda _: None, paquete=_paquete(tmp_path / "p.zip"), node=_node_zip(tmp_path / "n"))
    assert not (destino / "src" / "viejo.js").exists() and spij.instalado(destino) == spij.VERSION


def test_un_paquete_de_otra_version_no_se_acepta(tmp_path):
    with pytest.raises(RuntimeError, match="incompleto"):
        spij.instalar(tmp_path / "spij", lambda _: None, paquete=_paquete(tmp_path / "p.zip", "9.9.9"), node=_node_zip(tmp_path / "n"))
    assert not (tmp_path / "spij").exists()


def test_cada_sistema_baja_su_node_y_todo_esta_fijado(monkeypatch):
    for sistema, maquina, fin in (("win32", "AMD64", "win-x64.zip"), ("darwin", "arm64", "darwin-arm64.tar.gz"),
                                  ("darwin", "x86_64", "darwin-x64.tar.gz"), ("linux", "x86_64", "linux-x64.tar.gz")):
        monkeypatch.setattr(spij.sys, "platform", sistema)
        monkeypatch.setattr(spij.platform, "machine", lambda m=maquina: m)
        url, huella = spij.node_de_este_equipo()
        assert url.startswith("https://nodejs.org/dist/") and url.endswith(fin) and re.fullmatch(r"[0-9a-f]{64}", huella)
    monkeypatch.setattr(spij.platform, "machine", lambda: "aarch64")
    with pytest.raises(RuntimeError):
        spij.node_de_este_equipo()
