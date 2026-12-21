"""v0.10: antinomias por linaje y tema, respuestas breves del MCP, avisos de wikis, buscador del visor y caché con ETag."""

from __future__ import annotations

import json
import sqlite3
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from iusgraph import viewer
from iusgraph.antinomias import antinomias_relacionadas, candidatas
from iusgraph.compiler import compile_vault
from iusgraph.ligero import aligerar
from iusgraph.wiki import MOTIVOS_SUGERENCIA, calcular_alertas

VAULT = Path(__file__).resolve().parents[1] / "vault"


@pytest.fixture(scope="module")
def db(tmp_path_factory) -> Path:
    dist = tmp_path_factory.mktemp("v10") / "dist"
    compile_vault(VAULT, dist)
    return dist / "iusgraph.db"


def test_antinomia_se_encuentra_desde_cualquier_version_del_articulo():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE antinomias (id TEXT, payload_json TEXT)")
    conn.execute("CREATE TABLE articulos (id TEXT, linaje_id TEXT, norma_id TEXT)")
    conn.executemany("INSERT INTO articulos VALUES (?,?,?)", [
        ("pe/ley/1/art/5@2000-01-01", "L5", "pe/ley/1"), ("pe/ley/1/art/5@2020-01-01", "L5", "pe/ley/1"),
        ("pe/ley/1/art/6@2000-01-01", "L6", "pe/ley/1"), ("pe/ley/2/art/9@2010-01-01", "L9", "pe/ley/2"),
    ])
    ant = {"id": "antinomia/x", "titulo": "X", "norma_a_id": "pe/ley/1/art/5@2000-01-01", "norma_b_id": "pe/ley/2/art/9@2010-01-01"}
    conn.execute("INSERT INTO antinomias VALUES (?,?)", (ant["id"], json.dumps(ant)))
    hallada = antinomias_relacionadas(conn, articulos_ids=["pe/ley/1/art/5@2020-01-01"])
    assert [(a["id"], a["coincide_por"]) for a in hallada] == [("antinomia/x", "mismo_articulo")]
    assert antinomias_relacionadas(conn, articulos_ids=["pe/ley/1/art/6@2000-01-01"]) == []


def test_antinomia_por_tema_y_sin_falsos_positivos(db: Path):
    conn = sqlite3.connect(db)
    por_tema = antinomias_relacionadas(conn, texto="¿Quién controla las cláusulas abusivas en contratos financieros?")
    assert por_tema and "clausulas-abusivas" in por_tema[0]["id"] and por_tema[0]["coincide_por"] == "tema"
    assert antinomias_relacionadas(conn, texto="plazo para inscribir una marca") == []
    conn.close()


def test_candidatas_no_repiten_antinomias_ni_se_presentan_como_tales(db: Path):
    conn = sqlite3.connect(db)
    for c in candidatas(conn):
        assert c["estado"] == "posible_sin_revisar"
        assert c["norma_a_id"].split("/art/")[0] != c["norma_b_id"].split("/art/")[0]
    conn.close()


def test_aligerar_pagina_y_no_toca_acciones_ajenas():
    normas = {"normas": [{"id": f"pe/ley/{i}", "titulo": str(i)} for i in range(7)]}
    p1 = aligerar("normas", normas, limite=3)
    p2 = aligerar("normas", normas, limite=3, offset=p1["siguiente_offset"]["normas"])
    assert p1["total_normas"] == 7
    assert [n["id"] for n in p1["normas"] + p2["normas"]] == [f"pe/ley/{i}" for i in range(6)]
    externa = {"articulos": [], "siguiente_offset": None}
    assert aligerar("obtener_norma_externa", externa) == externa


def test_wiki_separa_lo_que_cambio_de_lo_que_falta_citar():
    wiki = {"id": "wiki/x", "generado_en": "2026-01-01", "dependencias": [], "materias": ["materia/a"], "jurisdicciones": ["pe"]}
    normas = [
        {"id": "pe/ley/1", "materias": ["materia/a"], "fecha_publicacion": "2020-01-01"},
        {"id": "pe/ley/2", "materias": ["materia/a"], "fecha_publicacion": "2026-06-01"},
        {"id": "co/ley/3", "materias": ["materia/a"], "fecha_publicacion": "2026-06-01"},
        {"id": "pe/ley/4", "materias": ["materia/b"], "fecha_publicacion": "2026-06-01"},
    ]
    avisos = {a["target_id"]: a["motivo"] for a in calcular_alertas(wiki, {}, {}, set(), {}, [], [], normas=normas)}
    assert avisos == {"pe/ley/1": "norma_sin_citar", "pe/ley/2": "norma_nueva_en_tema"}
    assert "norma_sin_citar" in MOTIVOS_SUGERENCIA and "norma_nueva_en_tema" not in MOTIVOS_SUGERENCIA


def test_buscar_json_se_exporta_y_apunta_a_articulos_reales(db: Path, tmp_path: Path):
    viewer.export_static_web(db, tmp_path / "web")
    idx = json.loads((tmp_path / "web" / "buscar.json").read_text(encoding="utf-8"))["normas"]
    conn = sqlite3.connect(db)
    vigentes = {r[0] for r in conn.execute("SELECT id FROM articulos WHERE vigente_hasta IS NULL")}
    conn.close()
    ids = [f"{n}/art/{a[0]}" for n, arts in idx.items() for a in arts]
    assert ids and set(ids) <= vigentes


def test_cache_revalida_normas_con_etag(tmp_path: Path, monkeypatch):
    """Una norma corregida en el servidor debe llegar a quien ya la tenía en caché; sin cambios, basta un 304."""
    estado = {"etag": '"1"', "cuerpo": b'{"v":1}', "codigos": []}

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            igual = self.headers.get("If-None-Match") == estado["etag"]
            estado["codigos"].append(304 if igual else 200)
            self.send_response(304 if igual else 200)
            self.send_header("ETag", estado["etag"])
            self.send_header("Content-Length", "0" if igual else str(len(estado["cuerpo"])))
            self.end_headers()
            if not igual:
                self.wfile.write(estado["cuerpo"])

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(viewer, "REVALIDAR_S", 0)
    cache = viewer._OnDemandCache(f"http://127.0.0.1:{srv.server_address[1]}", tmp_path)
    try:
        assert cache.get_norma("x") == b'{"v":1}'
        assert cache.get_norma("x") == b'{"v":1}'
        estado.update(etag='"2"', cuerpo=b'{"v":2}')
        assert cache.get_norma("x") == b'{"v":2}'
        assert estado["codigos"] == [200, 304, 200]
        monkeypatch.setattr(viewer, "REVALIDAR_S", 60)
        cache.get_norma("x")
        assert len(estado["codigos"]) == 3
    finally:
        srv.shutdown()
        srv.server_close()
    monkeypatch.setattr(viewer, "REVALIDAR_S", 0)
    assert cache.get_norma("x") == b'{"v":2}'  # sin servidor: la copia local
