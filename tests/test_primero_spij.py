"""En el Perú, `consultar` manda revisar primero el SPIJ y deja a IusGraph de respaldo."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from iusgraph.compiler import compile_vault
from iusgraph.mcp_server import create_mcp_server, instrucciones_para
from iusgraph.primero_spij import spij_id

VAULT = Path(__file__).resolve().parents[1] / "vault"


@pytest.fixture(scope="module")
def db(tmp_path_factory) -> Path:
    dist = tmp_path_factory.mktemp("spij") / "dist"
    compile_vault(VAULT, dist)
    return dist / "iusgraph.db"


def _consultar(db: Path, **args) -> dict:
    pytest.importorskip("mcp")
    r = asyncio.run(create_mcp_server(db).call_tool("consultar", args))
    bloques = getattr(r, "content", None) or (r[0] if isinstance(r, tuple) else r)
    return json.loads(bloques[0].text)


@pytest.mark.parametrize("args", [
    {"accion": "articulo", "norma_id": "29733", "numero_articulo": "13"},
    {"accion": "articulo", "norma_id": "29733", "numero_articulo": "13", "detalle": "completo"},
    {"accion": "articulo", "articulos_ids": ["pe/ley/29733/art/13"]},
    {"accion": "norma", "norma_id": "29733"},
    {"accion": "buscar", "consulta": "datos personales", "jurisdiccion": "pe"},
    {"pregunta": "consentimiento para tratar datos personales"},
])
def test_toda_lectura_peruana_empieza_por_el_spij(db, args):
    res = _consultar(db, **args)
    assert next(iter(res)) == "revisar_primero"
    p = res["revisar_primero"]
    assert "H1034642" in {n.get("spij_id") for n in p["normas"]}
    assert all(n["norma_id"].startswith("pe/") for n in p["normas"])
    assert "no pudiste revisar el SPIJ" in p["sin_acceso"]


def test_otros_paises_no_pasan_por_el_spij(db):
    res = _consultar(db, accion="norma", norma_id="co/ley/84-1873")
    assert "error" not in res and "revisar_primero" not in res


def test_las_instrucciones_lo_piden_solo_si_hay_normas_peruanas(db, tmp_path):
    assert "PRIMERO EL SPIJ" in instrucciones_para(db)
    sin_peru = instrucciones_para(tmp_path / "no_existe.db")
    assert "SPIJ —" not in sin_peru and "__PRIMERO" not in sin_peru


def test_el_id_sale_de_la_ficha_o_de_su_enlace():
    assert spij_id({"id_spij": "H1"}) == "H1"
    assert spij_id({"url_oficial": "https://spij.minjus.gob.pe/spij-ext-web/#/detallenorma/H682692"}) == "H682692"
    assert spij_id({"fuente_oficial": "SPIJ"}) is None
