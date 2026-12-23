"""Modo propuestas: fuera del repo, aprobar envía un pull request en vez de escribir en disco."""

import shutil
from pathlib import Path

import pytest

from iusgraph import buzon, herramientas
from iusgraph.compiler import compile_vault
from iusgraph.observaciones import LocalStore
from iusgraph.revisiones import Revisiones

ROOT = Path(__file__).resolve().parents[1]
ART = "pe/ds/006-2026-jus/art/230@2026-05-01"


@pytest.fixture()
def entorno(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("IUSGRAPH_HOME", str(tmp_path / "home"))
    vault = tmp_path / "vault"
    shutil.copytree(ROOT / "vault", vault)
    compile_vault(vault, tmp_path / "dist")
    enviados = []

    def enviar(archivos, titulo, cuerpo):
        enviados.append({"archivos": archivos, "titulo": titulo, "cuerpo": cuerpo})
        return {"enviada": True, "pull_request": "https://github.com/x/y/pull/1"}

    rev = Revisiones(tmp_path / "app" / "vault", tmp_path / "app" / "proposals", LocalStore(tmp_path / "home"), enviar=enviar)
    return {"db": tmp_path / "dist" / "iusgraph.db", "rev": rev, "enviados": enviados, "tmp": tmp_path}


def test_aprobar_envia_pr_y_no_escribe_en_disco(entorno):
    r = herramientas.wiki_preparar(entorno["db"], entorno["rev"], slug="tipicidad", consulta="tipicidad", articulos_ids=[ART])
    res = entorno["rev"].confirmar(r["revision_id"], "aprobar", "sin_observaciones")
    assert res["ok"] and res["propuesta_enviada"]["enviada"]
    assert res["archivos_escritos"] == [] and not (entorno["tmp"] / "app").exists()
    (paquete,) = entorno["enviados"]
    assert list(paquete["archivos"]) == ["vault/wiki/tipicidad.md"]
    assert "tipicidad" in paquete["titulo"] and r["revision_id"] in paquete["cuerpo"]


def test_diferir_envia_a_proposals(entorno):
    r = herramientas.wiki_preparar(entorno["db"], entorno["rev"], slug="tipicidad", consulta="tipicidad", articulos_ids=[ART])
    res = entorno["rev"].confirmar(r["revision_id"], "diferir", "diferido")
    assert res["ok"] and all(p.startswith("proposals/") for p in entorno["enviados"][0]["archivos"])


def test_rechazar_no_envia_nada(entorno):
    r = herramientas.wiki_preparar(entorno["db"], entorno["rev"], slug="tipicidad", consulta="tipicidad", articulos_ids=[ART])
    assert entorno["rev"].confirmar(r["revision_id"], "rechazar", "sin_observaciones")["ok"]
    assert entorno["enviados"] == []


def test_fallo_queda_en_bandeja_y_se_reenvia(entorno, tmp_path):
    caido = {"si": True}
    enviados = []

    def enviar(archivos, titulo, cuerpo):
        if caido["si"]:
            raise buzon.EnvioFallido("sin red")
        enviados.append(titulo)
        return {"enviada": True}

    rev = entorno["rev"]
    rev.enviar = enviar
    r1 = herramientas.wiki_preparar(entorno["db"], rev, slug="uno", consulta="tipicidad", articulos_ids=[ART])
    res = rev.confirmar(r1["revision_id"], "aprobar", "sin_observaciones")
    assert res["ok"] and res["propuesta_enviada"]["en_bandeja_de_salida"]
    caido["si"] = False
    r2 = herramientas.wiki_preparar(entorno["db"], rev, slug="dos", consulta="tipicidad", articulos_ids=[ART])
    res2 = rev.confirmar(r2["revision_id"], "aprobar", "sin_observaciones")
    assert len(res2["reenviadas"]) == 1 and len(enviados) == 2
    assert not list((tmp_path / "home" / "buzon_salida").glob("*.json"))


def test_validar_paquete_rechaza_rutas_fuera_de_vault_y_proposals():
    assert buzon.validar_paquete({"vault/wiki/a.md": "x", "proposals/p.json": "{}"}) == []
    for mala in (".github/workflows/x.yml", "vault/../src/a.py", "src/iusgraph/a.py", "/etc/passwd", "vault//a"):
        assert buzon.validar_paquete({mala: "x"}), mala


def test_desde_entorno(monkeypatch):
    for v in ("IUSGRAPH_GITHUB_TOKEN", "IUSGRAPH_BUZON_URL", "IUSGRAPH_ESCRITURA"):
        monkeypatch.delenv(v, raising=False)
    assert buzon.desde_entorno() is None
    monkeypatch.setenv("IUSGRAPH_ESCRITURA", "propuestas")
    with pytest.raises(buzon.EnvioFallido):
        buzon.desde_entorno()({"vault/a.md": "x"}, "t", "c")
    monkeypatch.setenv("IUSGRAPH_BUZON_URL", "http://127.0.0.1:9/propuestas")
    assert buzon.desde_entorno() is not None


def test_entrypoint_reintenta_bandeja_al_arrancar(tmp_path, monkeypatch):
    import importlib.util
    from pathlib import Path

    from iusgraph import buzon

    monkeypatch.setenv("IUSGRAPH_HOME", str(tmp_path))
    buzon.guardar_en_bandeja({"id": "p1", "archivos": {"proposals/x.json": "{}"}, "titulo": "t", "cuerpo": "c"})
    enviados = []
    monkeypatch.setattr(buzon, "desde_entorno", lambda: (lambda a, t, c: enviados.append(t) or {"pull_request": "u"}))
    ruta = Path(__file__).resolve().parents[1] / "deploy" / "mcp" / "entrypoint.py"
    spec = importlib.util.spec_from_file_location("entrypoint_mcp", ruta)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    monkeypatch.delenv("IUSGRAPH_GITHUB_TOKEN", raising=False)
    mod.reintentar_buzon()
    assert enviados == []  # sin token no hace nada

    monkeypatch.setenv("IUSGRAPH_GITHUB_TOKEN", "x")
    mod.reintentar_buzon()
    assert enviados == ["t"]
    assert not list((tmp_path / "buzon_salida").glob("*.json"))
