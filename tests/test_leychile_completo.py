"""LeyChile de punta a punta contra un servidor que responde como el suyo: importar, consultar y recoger un cambio."""

from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from iusgraph import fuentes_vivo, jurisdicciones, proyecto
from iusgraph.compiler import compile_vault
from iusgraph.consultas import consultar_concepto
from iusgraph.conectores.base import FuenteNoDisponible
from iusgraph.crear import crear_proyecto
from iusgraph.ingesta_externa import actualizar, importar
from iusgraph.validator import validate_vault

CLAVE = "clave-de-prueba"


def _norma(version: str, plazo: str) -> bytes:
    def art(n: str, fecha: str, texto: str) -> str:
        return (f'<EstructuraFuncional tipoParte="Artículo" transitorio="no transitorio" derogado="no derogado" fechaVersion="{fecha}" idParte="{n}">'
                f"<Texto>    Artículo {n}º.- {texto}</Texto><Metadatos><NombreParte>{n}</NombreParte></Metadatos></EstructuraFuncional>")

    return (f'<?xml version="1.0" encoding="UTF-8"?><Norma xmlns="http://www.leychile.cl/esquemas" normaId="61438" fechaVersion="{version}" derogado="no derogado">'
            "<Identificador fechaPublicacion=\"1997-03-07\" fechaPromulgacion=\"1997-02-07\"><TiposNumeros><TipoNumero><Tipo>Ley</Tipo><Numero>19496</Numero></TipoNumero></TiposNumeros></Identificador>"
            "<Metadatos><TituloNorma>Establece normas sobre protección de los derechos de los consumidores</TituloNorma></Metadatos><EstructurasFuncionales>"
            + art("1", "1997-03-07", "La presente ley protege a los consumidores.")
            + art("2", version, f"El consumidor puede retractarse en el plazo de {plazo} días, conforme al artículo 1 de esta ley.")
            + "</EstructurasFuncionales></Norma>").encode()


@pytest.fixture
def leychile(monkeypatch):
    estado = {"xml": _norma("2004-07-14", "diez"), "pedidos": []}

    class Servidor(BaseHTTPRequestHandler):
        def do_GET(self):
            estado["pedidos"].append(self.path)
            bien = f"secret={CLAVE}" in self.path
            self.send_response(200 if bien else 401)
            self.end_headers()
            self.wfile.write(estado["xml"] if bien else b"")

        def log_message(self, *a):
            pass

    s = HTTPServer(("127.0.0.1", 0), Servidor)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    monkeypatch.setattr(fuentes_vivo, "BCN_BASE", f"http://127.0.0.1:{s.server_port}")
    monkeypatch.setenv("IUSGRAPH_BCN_API_KEY", CLAVE)
    yield estado
    s.shutdown()
    jurisdicciones.reiniciar()
    proyecto._actual = proyecto.OFICIAL


def _primero(db: Path, fecha: str | None = None) -> tuple[dict, str]:
    r = consultar_concepto(db, "¿En cuántos días puede retractarse el consumidor?", **({"fecha": fecha} if fecha else {}))["resultados"][0]
    return r["articulo"], r["texto"]


def test_importar_consultar_y_actualizar(leychile, tmp_path: Path):
    raiz = tmp_path / "cl"
    crear_proyecto(raiz, "cl")
    r = importar(raiz / "vault", "bcn_cl", {"id_norma": "61438"}, materias=["materia/consumidor"])
    assert r["ok"] and r["articulos_escritos"] == 2, r
    compile_vault(raiz / "vault", raiz / "dist")
    db = raiz / "dist/iusgraph.db"
    hallado, texto = _primero(db)
    assert hallado["id"].startswith("cl/ley/19496/art/2@") and "diez" in texto

    leychile["xml"] = _norma("2021-12-24", "quince")
    r = actualizar(raiz / "vault")
    assert r["ok"] and not r["errores"], r
    compile_vault(raiz / "vault", raiz / "dist")
    assert "quince" in _primero(db)[1]
    antes, texto = _primero(db, "2010-01-01")
    assert "diez" in texto and antes["vigente_hasta"] == "2021-12-23"
    assert validate_vault(raiz / "vault") == []
    # La clave es de la persona: no queda escrita en el proyecto
    assert not [f for f in raiz.rglob("*") if f.is_file() and CLAVE.encode() in f.read_bytes()]


def test_clave_rechazada_se_explica_sin_mostrarla(leychile, monkeypatch, tmp_path: Path):
    monkeypatch.setenv("IUSGRAPH_BCN_API_KEY", "otra-clave")
    crear_proyecto(tmp_path / "cl", "cl")
    with pytest.raises(FuenteNoDisponible, match="API-KEY") as e:
        importar(tmp_path / "cl/vault", "bcn_cl", {"id_norma": "61438"})
    assert "otra-clave" not in str(e.value)
