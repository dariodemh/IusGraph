"""Pruebas para el flujo sin fricción v0.4.1: lotes MCP, PR agrupado, jurisprudencia, estructura y solicitud SPIJ."""

from __future__ import annotations

import shutil
from datetime import date
from pathlib import Path

import pytest

from iusgraph import herramientas, proposals
from iusgraph.compiler import compile_vault
from iusgraph.consolidacion import consolidar
from iusgraph.observaciones import LocalStore
from iusgraph.revisiones import Revisiones

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture()
def entorno_remoto(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("IUSGRAPH_HOME", str(tmp_path / "home"))
    vault = tmp_path / "vault"
    shutil.copytree(ROOT / "vault", vault)
    compile_vault(vault, tmp_path / "dist")
    enviados = []

    def enviar(archivos, titulo, cuerpo):
        enviados.append({"archivos": archivos, "titulo": titulo, "cuerpo": cuerpo})
        return {"enviada": True, "pull_request": f"https://github.com/x/y/pull/{len(enviados)}"}

    rev = Revisiones(tmp_path / "app" / "vault", tmp_path / "app" / "proposals", LocalStore(tmp_path / "home"), enviar=enviar)
    return {"db": tmp_path / "dist" / "iusgraph.db", "rev": rev, "enviados": enviados, "vault": vault, "tmp": tmp_path}


def test_articulos_preparar_envia_un_solo_pr_y_se_aplica(entorno_remoto):
    lote = [
        {
            "articulo_id": "pe/ley/26887/art/501@1998-01-01",
            "norma_id": "pe/ley/26887",
            "numero_articulo": "501",
            "titulo_articulo": "Regla de prueba 1",
            "vigente_desde": "1998-01-01",
            "contenido_md": "Artículo 501.- Texto oficial de prueba uno.",
            "materias": ["materia/societario"],
            "fuente_oficial": "SPIJ",
        },
        {
            "articulo_id": "pe/ley/26887/art/502@1998-01-01",
            "norma_id": "pe/ley/26887",
            "numero_articulo": "502",
            "titulo_articulo": "Regla de prueba 2",
            "vigente_desde": "1998-01-01",
            "contenido_md": "Artículo 502.- Texto oficial de prueba dos.",
            "materias": ["materia/societario"],
            "fuente_oficial": "SPIJ",
        },
    ]
    prep = herramientas.articulos_preparar(entorno_remoto["db"], entorno_remoto["rev"], articulos=lote, fuente_oficial="SPIJ")
    assert prep.get("revision_id")
    res = entorno_remoto["rev"].confirmar(prep["revision_id"], "aprobar", "sin_observaciones")
    assert res["ok"] and len(entorno_remoto["enviados"]) == 1
    archivos = entorno_remoto["enviados"][0]["archivos"]
    assert len(archivos) == 1
    ruta_prop, contenido = next(iter(archivos.items()))
    assert ruta_prop.startswith("proposals/prop-lote-articulos-")

    # Verificar que aplicar_propuesta escribe ambos artículos en vault/
    pdir = entorno_remoto["tmp"] / "props_apply"
    pdir.mkdir()
    pid = Path(ruta_prop).stem
    (pdir / f"{pid}.json").write_text(contenido, encoding="utf-8")
    ap = proposals.aplicar_propuesta(pid, vault_dir=entorno_remoto["vault"], proposals_dir=pdir)
    assert ap["ok"]
    assert (entorno_remoto["vault"] / "normas" / "pe-ley-26887" / "art-501-1998-01-01.md").exists()
    assert (entorno_remoto["vault"] / "normas" / "pe-ley-26887" / "art-502-1998-01-01.md").exists()


def test_confirmar_lote_agrupa_multiples_revisiones_en_un_solo_pr(entorno_remoto):
    r1 = herramientas.solicitar_norma_spij(
        entorno_remoto["db"], entorno_remoto["rev"],
        norma_id="pe/ley/99991", titulo="Ley de Prueba 1", tipo_dispositivo="LEY",
        spij_id="H999991", vigente_desde="2020-01-01", materias=["materia/societario"],
    )
    r2 = herramientas.solicitar_norma_spij(
        entorno_remoto["db"], entorno_remoto["rev"],
        norma_id="pe/ley/99992", titulo="Ley de Prueba 2", tipo_dispositivo="LEY",
        spij_id="H999992", vigente_desde="2020-01-01", materias=["materia/societario"],
    )
    assert r1.get("revision_id") and r2.get("revision_id")
    res = entorno_remoto["rev"].confirmar_lote(None, "aprobar", "sin_observaciones", todas=True)
    assert res["ok"] and res["confirmadas"] == 2
    assert len(entorno_remoto["enviados"]) == 1
    assert len(entorno_remoto["enviados"][0]["archivos"]) == 2


def test_jurisprudencia_preparar_valida_anacronismo_y_aplica(entorno_remoto):
    # Anacronismo: sentencia de 2005 no puede citar versión vigente desde 2026-05-01
    malo = herramientas.jurisprudencia_preparar(
        entorno_remoto["db"], entorno_remoto["rev"],
        jurisprudencia_id="pe/jur/tc/00001-2005-ai-tc",
        organo="Tribunal Constitucional",
        expediente="00001-2005-AI/TC",
        fecha_resolucion="2005-06-01",
        materias=["materia/constitucional"],
        ratio_decidendi_resumen="Ratio de prueba.",
        contenido_md="# STC prueba",
        fuente_oficial="SPIJ",
        citas_articulos=[{"articulo_version_id": "pe/ds/006-2026-jus/art/230@2026-05-01", "linaje_id": "pe/ds/006-2026-jus/prov/230"}],
    )
    assert not malo.get("aceptada", True) or "errores" in malo

    bueno = herramientas.jurisprudencia_preparar(
        entorno_remoto["db"], entorno_remoto["rev"],
        jurisprudencia_id="pe/jur/tc/00001-2026-pa-tc",
        organo="Tribunal Constitucional",
        expediente="00001-2026-PA/TC",
        fecha_resolucion="2026-06-01",
        materias=["materia/constitucional"],
        ratio_decidendi_resumen="Ratio válida sobre tipicidad.",
        contenido_md="# STC prueba válida",
        fuente_oficial="SPIJ",
        articulos_vinculados=["pe/const/1993"],
        citas_articulos=[{"articulo_version_id": "pe/ds/006-2026-jus/art/230@2026-05-01", "linaje_id": "pe/ds/006-2026-jus/prov/230"}],
    )
    assert bueno.get("revision_id")
    res = entorno_remoto["rev"].confirmar(bueno["revision_id"], "aprobar", "sin_observaciones")
    assert res["ok"]
    ruta_prop, contenido = next(iter(entorno_remoto["enviados"][0]["archivos"].items()))
    pdir = entorno_remoto["tmp"] / "props_jur"
    pdir.mkdir()
    pid = Path(ruta_prop).stem
    (pdir / f"{pid}.json").write_text(contenido, encoding="utf-8")
    ap = proposals.aplicar_propuesta(pid, vault_dir=entorno_remoto["vault"], proposals_dir=pdir, promover_verificado=True)
    assert ap["ok"]
    assert Path(ap["archivo_vault"]).exists()


def test_consolidar_extrae_ruta_estructural_y_orden():
    texto = """
TÍTULO I
DISPOSICIONES GENERALES

CAPÍTULO I: ÁMBITO DE APLICACIÓN

Artículo 1.- Objeto
Las disposiciones del presente Capítulo regulan la actividad bancaria.

CAPÍTULO II
RÉGIMEN SANCIONADOR

Artículo 2.- Infracciones
Constituye infracción incumplir el artículo 1.
"""
    arts = consolidar(texto, date(2020, 1, 1))
    assert len(arts) == 2
    assert arts[0].orden_documento == 1
    assert [n["nivel"] for n in arts[0].ruta_estructural] == ["titulo", "capitulo"]
    assert arts[0].ruta_estructural[0]["id"] == "i"
    assert arts[0].ruta_estructural[1]["id"] == "i"
    assert arts[1].orden_documento == 2
    assert arts[1].ruta_estructural[1]["id"] == "ii"
