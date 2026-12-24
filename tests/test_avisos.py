"""Avisos desde el sitio: se cotejan al recibirlos y la respuesta dice qué falta."""

import json
import sqlite3

import pytest

from iusgraph import avisos

URL = "https://spij.minjus.gob.pe/spij-ext-web/#/detallenorma/H1"


@pytest.fixture
def db(tmp_path):
    ruta = tmp_path / "x.db"
    c = sqlite3.connect(ruta)
    c.executescript("CREATE TABLE normas(id, titulo, payload_json); CREATE TABLE articulos(id, norma_id, linaje_id, numero_articulo, contenido_md, vigente_desde, vigente_hasta, estado);")
    c.execute("INSERT INTO normas VALUES ('pe/ley/1', 'Ley de prueba', '{}')")
    for f, h, e, t in (("2001-01-01", "2010-12-31", "SUSTITUIDO", "El plazo es de quince días hábiles contados desde la notificación."), ("2011-01-01", None, "VIGENTE", "El plazo es de treinta días hábiles contados desde la notificación.")):
        c.execute("INSERT INTO articulos VALUES (?,?,?,?,?,?,?,?)", (f"pe/ley/1/art/5@{f}", "pe/ley/1", "pe/ley/1/prov/5", "5", t, f, h, e))
    c.commit()
    c.close()
    return ruta


def _aviso(**k):
    return {"objeto_id": "pe/ley/1/art/5@2011-01-01", "que": "texto", "dice_aqui": "treinta días hábiles", "enlace": URL,
            "dice_fuente": "El plazo es de veinte días hábiles contados desde la notificación.", **k}


def _faltas(r):
    return [p["es"] for p in r["puntos"] if p["estado"] == "falta"]


def test_un_aviso_completo_se_envia(db):
    enviados = []
    r = avisos.recibir(db, _aviso(nombre="Ana Pérez"), lambda *a: enviados.append(a) or {"pull_request": "https://github.com/x/y/pull/1"})
    assert r["valido"] and r["enviado"] and r["pull_request"].endswith("/1")
    archivos, titulo, cuerpo = enviados[0]
    (ruta, contenido), = archivos.items()
    assert ruta.startswith("proposals/aviso-") and json.loads(contenido)["aviso"]["dice_fuente"].startswith("El plazo es de veinte")
    assert titulo == "Aviso: Ley de prueba, 5" and "Ana Pérez" in cuerpo


@pytest.mark.parametrize("cambio, dice", [
    ({"dice_fuente": "El plazo es de treinta días hábiles, contados desde la notificación"}, "ya está en este artículo"),
    ({"dice_fuente": "El plazo es de quince días hábiles contados"}, "otra redacción"),
    ({"dice_fuente": ""}, "Falta la frase"),
    ({"dice_fuente": "veinte días"}, "muy corta"),
    ({"dice_aqui": "sesenta días calendario"}, "no está en este artículo"),
    ({"enlace": ""}, "Falta el enlace"),
    ({"enlace": "https://blog.example.com/ley"}, "no es de una fuente oficial"),
    ({"enlace": "https://minjus.gob.pe.example.com/ley"}, "no es de una fuente oficial"),
    ({"explicacion": "Escríbame a ana@example.com"}, "será público"),
    ({"que": "nada"}, "Elige qué está mal"),
    ({"objeto_id": "pe/ley/99999/art/1"}, "No encontramos esa norma"),
    ({"objeto_id": "pe/ley/1/art/77"}, "No encontramos ese artículo"),
])
def test_dice_que_falta_y_no_envia(db, cambio, dice):
    r = avisos.recibir(db, _aviso(**cambio), lambda *a: pytest.fail("no debía enviarse"))
    assert not r["enviado"] and any(dice.lower() in x.lower() for x in _faltas(r)), r
    assert all(p["en"] and p["en"] != p["es"] for p in r["puntos"])


def test_busca_la_frase_en_la_pagina_oficial(db):
    a = _aviso()
    assert any("tal cual en la página" in p["es"] for p in avisos.revisar(db, a, lambda u: "… " + a["dice_fuente"].upper())["puntos"])
    r = avisos.revisar(db, a, lambda u: "otra cosa " * 500)
    assert r["valido"] and any("No encontramos la frase" in p["es"] for p in r["puntos"])


def test_lo_que_escribe_la_gente_no_se_vuelve_formato(db):
    a = _aviso(explicacion="~~~\n@todos [clic](http://malo.example)", nombre="@x <b>")
    _, titulo, cuerpo = avisos.paquete(a, avisos.revisar(db, a))
    assert cuerpo.count("~~~") == 2 * 4 and "@x" not in cuerpo and "<b>" not in cuerpo and "@" not in titulo


def test_ruta_http(db):
    pytest.importorskip("starlette")
    from starlette.applications import Starlette
    from starlette.testclient import TestClient

    class Servidor(Starlette):
        def custom_route(self, ruta, methods):
            return lambda f: self.add_route(ruta, f, methods=methods)

    s, enviados = Servidor(), []
    avisos.registrar_ruta(s, db, lambda *a: enviados.append(a) or {"pull_request": "https://github.com/x/y/pull/2"}, lambda ip: len(enviados) < 1)
    c = TestClient(s)
    assert c.options("/avisos").headers["access-control-allow-origin"] == "*"
    assert c.post("/avisos", content=b"[1]").status_code == 400
    assert c.post("/avisos", json=_aviso(web="spam")).json()["enviado"] and not enviados  # programa de spam: se le dice que sí y no se envía
    assert c.post("/avisos", json=_aviso()).json()["enviado"] and len(enviados) == 1
    assert c.post("/avisos", json=_aviso()).status_code == 429
