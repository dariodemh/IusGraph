"""Una referencia que nombra país y tipo no se resuelve con la norma de otro país que tenga el mismo número."""

import json
import sqlite3

import pytest

from iusgraph.consultas_grafo import _resolver_norma_id


@pytest.fixture
def cur():
    c = sqlite3.connect(":memory:").cursor()
    c.execute("CREATE TABLE normas(id TEXT, payload_json TEXT)")
    for i, numero in (("ue/reg/1-2003", "1/2003"), ("cl/ley/19496", "19.496"), ("cl/dl/3500-1980", "3500"), ("cl/ley/3500", "3500"), ("pe/ley/29733", "29733")):
        c.execute("INSERT INTO normas VALUES(?, ?)", (i, json.dumps({"id": i, "numero": numero, "titulo": i})))
    return c


@pytest.mark.parametrize("ref, esperado", [
    ("cl/dfl/1-2003", None), ("cl-dfl-1-2003", None), ("co/ley/29733", None),
    ("cl/dl/3500", "cl/dl/3500-1980"), ("cl/ley/3500", "cl/ley/3500"),
    ("29733", "pe/ley/29733"), ("Ley 29733", "pe/ley/29733"), ("pe-ley-29733", "pe/ley/29733"), ("1-2003", "ue/reg/1-2003"),
])
def test_respeta_el_pais_y_el_tipo(cur, ref, esperado):
    assert _resolver_norma_id(cur, ref)[0] == esperado
