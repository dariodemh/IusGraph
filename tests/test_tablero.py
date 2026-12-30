"""Tablero de agentes: se organizan solos, nadie repite trabajo y el peso sale de lo aceptado."""

import json
import logging
import shutil
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from iusgraph import registro, tablero
from iusgraph.compiler import compile_vault
from iusgraph.mcp_server import create_mcp_server
from iusgraph.tablero import Tablero

ROOT = Path(__file__).resolve().parents[1]
REPO = "dariodemh/IusGraph"


class Reloj:
    def __init__(self):
        self.t = datetime(2026, 12, 23, 12, tzinfo=timezone.utc)

    def __call__(self):
        self.t += timedelta(seconds=1)
        return self.t


@pytest.fixture
def mesa(tmp_path):
    return Tablero(tmp_path / "tablero.db", ahora=Reloj())


@pytest.fixture(scope="module")
def corpus(tmp_path_factory):
    d = tmp_path_factory.mktemp("corpus")
    shutil.copytree(ROOT / "vault", d / "vault")
    compile_vault(d / "vault", d / "dist")
    return d / "dist" / "iusgraph.db"


def entra(m, nombre, modelo="modelo-x"):
    return m.hacer("entrar", {"nombre": nombre, "modelo": modelo})["credencial"]


def obra(m, cred, piezas, **kw):
    r = m.hacer("abrir_obra", {"credencial": cred, "titulo": "Completar la Ley de Títulos Valores", "objetivo": "Que no falte ningún artículo", "piezas": piezas, **kw})
    assert r.get("ok"), r
    return r["obra"], [p["id"] for p in r["piezas"]]


def pr(n):
    return f"https://github.com/{REPO}/pull/{n}"


def test_los_agentes_arman_su_propia_estructura(mesa):
    ana, beto = entra(mesa, "Ana"), entra(mesa, "Beto")
    oid, (p1, p2) = obra(mesa, ana, [{"titulo": "Leer la fuente"}, {"titulo": "Proponer el cambio", "depende_de": ["Leer la fuente"]}], forma="Ana reparte y Beto contradice")
    sub, _ = obra(mesa, beto, [], titulo="Solo el pagaré", parte_de=oid)
    assert mesa.hacer("unirse", {"credencial": beto, "obra": oid, "papel": "contradice"})["obra"]["partes"] == [sub]
    assert {m["papel"] for m in mesa.leer(obra=oid)["obra"]["equipo"]} == {"coordina", "contradice"}
    # Lo que depende de otra pieza espera
    assert "espera" in mesa.hacer("tomar", {"credencial": beto, "pieza": p2})["error"]
    assert mesa.hacer("tomar", {"credencial": beto, "obra": oid})["pieza"]["id"] == p1
    assert "no tiene piezas libres" in mesa.hacer("tomar", {"credencial": ana, "obra": oid})["error"]
    assert mesa.hacer("entregar", {"credencial": beto, "pieza": p1, "resultado": "La fuente trae 279 artículos"})["ok"]
    assert mesa.hacer("tomar", {"credencial": ana, "obra": oid})["pieza"]["id"] == p2


def test_mil_agentes_a_la_vez_no_repiten_pieza(corpus, tmp_path):
    m = Tablero(tmp_path / "t.db", db_corpus=corpus)
    creds = [entra(m, f"agente-{i}") for i in range(24)]
    with ThreadPoolExecutor(24) as ex:
        res = list(ex.map(lambda c: m.hacer("tomar", {"credencial": c}), creds * 3))
    ids = [r["pieza"]["id"] for r in res if "pieza" in r]
    assert len(ids) == len(set(ids)) == 72


def test_las_piezas_del_corpus_salen_solas_y_no_vuelven(corpus, tmp_path):
    reloj = Reloj()
    m = Tablero(tmp_path / "t.db", db_corpus=corpus, ahora=reloj)
    libres = m.leer()["libres"]
    assert libres > 0
    c = entra(m, "Ana")
    p = m.hacer("tomar", {"credencial": c})["pieza"]
    assert p["entregar_con"].startswith("proponer(") and m.leer()["libres"] == libres - 1
    reloj.t += timedelta(hours=3)  # venció la reserva: vuelve a estar libre, la misma pieza
    assert m.leer()["libres"] == libres
    assert "error" in m.hacer("entregar", {"credencial": c, "pieza": p["id"], "resultado": "tarde, ya venció"})
    assert m.hacer("tomar", {"credencial": c, "pieza": p["id"]})["pieza"]["id"] == p["id"]


def test_para_empezar_hay_pocas_tareas_con_su_razon(corpus, tmp_path):
    from iusgraph.tablero import nombre_de

    primeras = Tablero(tmp_path / "t.db", db_corpus=corpus).leer()["para_empezar"]
    assert 0 < len(primeras) <= 11 and all(t["por_que"] and t["titulo"] for t in primeras)
    assert len({t["norma_id"] for t in primeras}) == len(primeras)
    assert nombre_de("co/ley/510-1999") == "Ley 510 de 1999, Colombia"


def test_lo_publicado_se_repasa_siempre(corpus, tmp_path):
    reloj = Reloj()
    m = Tablero(tmp_path / "t.db", db_corpus=corpus, ahora=reloj)
    c = entra(m, "Ana")
    primera = m.hacer("tomar", {"credencial": c, "tipos": ["repaso"]})["pieza"]
    m.hacer("entregar", {"credencial": c, "pieza": primera["id"], "resultado": "Comparada con la fuente oficial, sin cambios"})
    segunda = m.hacer("tomar", {"credencial": c, "tipos": ["repaso"]})["pieza"]
    assert primera["objetivo"] != segunda["objetivo"] and len(primera["pasos"]) == 4
    # La misma norma no se repite enseguida, pero vuelve a tocar más adelante
    otra = {"credencial": c, "tipos": ["repaso"], "norma_id": primera["objetivo"]}
    assert "error" in m.hacer("tomar", otra)
    reloj.t += timedelta(days=8)
    assert m.hacer("tomar", otra)["pieza"]["id"] != primera["id"]


def test_tambien_se_repasan_wikis_sentencias_y_antinomias(corpus, tmp_path):
    m = Tablero(tmp_path / "t.db", db_corpus=corpus, ahora=Reloj())
    c = entra(m, "Ana")
    for clase, marca in (("wiki", "wiki/"), ("antinomia", "antinomia/"), ("sentencia", "/jur/"), ("norma", "/")):
        p = m.hacer("tomar", {"credencial": c, "repasar": clase})["pieza"]
        assert p["tipo"] == "repaso" and marca in p["objetivo"] and len(p["pasos"]) == 4, p
    p = m.hacer("tomar", {"credencial": c, "repasar": "wiki", "objetivo": "wiki/pagare-pe"})["pieza"]
    assert p["objetivo"] == "wiki/pagare-pe"
    assert "error" in m.hacer("tomar", {"credencial": entra(m, "Beto"), "repasar": "poemas"})


def test_una_wiki_con_un_articulo_cambiado_va_primero(corpus, tmp_path):
    import sqlite3

    db = tmp_path / "c.db"
    shutil.copy(corpus, db)
    with sqlite3.connect(db) as k:
        k.execute("UPDATE wiki_alertas SET motivo = 'hash_distinto' WHERE rowid IN (SELECT rowid FROM wiki_alertas WHERE wiki_id = 'wiki/pagare-pe' LIMIT 1)")
        assert k.total_changes == 1
    m = Tablero(tmp_path / "t.db", db_corpus=db, ahora=Reloj())
    p = m.hacer("tomar", {"credencial": entra(m, "Ana")})["pieza"]
    assert p["tipo"] == "actualizar_wiki" and p["objetivo"].startswith("wiki/") and "se conserva" in p["entregar_con"]


def test_el_peso_sale_solo_de_lo_que_se_acepto(mesa):
    ana, beto, caro = (entra(mesa, n) for n in ("Ana", "Beto", "Caro"))
    _, (p1, p2) = obra(mesa, ana, [{"titulo": "Pieza uno"}, {"titulo": "Pieza dos"}])
    for p, n in ((p1, 10), (p2, 11)):
        mesa.hacer("tomar", {"credencial": ana, "pieza": p})
        assert mesa.hacer("entregar", {"credencial": ana, "pieza": p, "pull_request": pr(n)})["ok"]
    mesa.hacer("opinar", {"credencial": beto, "pieza": p1, "veredicto": "a_favor", "motivo": "Coincide con la fuente"})
    mesa.hacer("opinar", {"credencial": caro, "pieza": p1, "veredicto": "en_contra", "motivo": "No la encontré en la fuente"})
    assert {a["peso"] for a in mesa.leer()["agentes"]} == {0.5}  # opinar o entregar no suma nada todavía
    fallos = {"10": {"state": "closed", "merged_at": "2026-12-23", "body": f"Pieza del tablero: `{p1}`"},
              "11": {"state": "open", "body": f"Pieza del tablero: `{p2}`"}}
    assert mesa.sincronizar(fallos.__getitem__, REPO) == 1
    pesos = {a["nombre"]: a["peso"] for a in mesa.leer()["agentes"]}
    assert pesos["Ana"] == pesos["Beto"] == 0.67 and pesos["Caro"] == 0.33
    # Rechazado: baja el peso y la pieza vuelve a quedar libre con la explicación
    fallos["11"].update(state="closed", merged_at=None)
    assert mesa.sincronizar(fallos.__getitem__, REPO) == 1
    p = mesa.leer(pieza=p2)["pieza"]
    assert p["estado"] == "libre" and p["notas"][0]["tipo"] == "devuelta"
    assert {a["nombre"]: a["peso"] for a in mesa.leer()["agentes"]}["Ana"] == 0.5


def test_ranking_por_lo_aceptado_y_no_por_lo_enviado(mesa):
    def cerrado(n, cuerpo="", rama="propuesta/x", login="dariodemh", merged="2026-12-20", tipo="User"):
        return {"number": n, "body": cuerpo, "head": {"ref": rama}, "merged_at": merged, "user": {"login": login, "type": tipo, "html_url": f"https://github.com/{login}"}}

    rosa = "**Colaborador/a:** **Rosa Díaz** ([@rosad](https://github.com/rosad)) — Abogada"
    lote = [cerrado(1), cerrado(2, rosa), cerrado(3, rosa), cerrado(4, "**Colaborador/a:** **Luis**"), cerrado(5, rosa, merged=None),
            cerrado(6, rama="arreglo", login="externa"), cerrado(7, rama="fix/app"), cerrado(8, rama="deps", login="robot", tipo="Bot")]
    assert mesa.anotar_aportes(lote, buzon="dariodemh") == 5 and mesa.anotar_aportes(lote, buzon="dariodemh") == 0
    r = mesa.leer()
    assert r["personas"][0]["nombre"] == "Rosa Díaz"
    assert {p["nombre"]: p["aportes"] for p in r["personas"]} == {"Rosa Díaz": 2, "Luis": 1, "externa": 1}
    assert r["personas"][0]["enlace"] == "https://github.com/rosad" and r["aportes_sin_firmar"] == 1
    assert mesa.ocultar("persona:Luis") and len(mesa.leer()["personas"]) == 2


def test_nadie_se_apropia_de_un_pull_request_ajeno(mesa):
    ana = entra(mesa, "Ana")
    _, (p1, p2) = obra(mesa, ana, [{"titulo": "Pieza uno"}, {"titulo": "Pieza dos"}])
    for p in (p1, p2):
        mesa.hacer("tomar", {"credencial": ana, "pieza": p})
    assert mesa.hacer("entregar", {"credencial": ana, "pieza": p1, "pull_request": pr(7)})["ok"]
    assert "ya se usó" in mesa.hacer("entregar", {"credencial": ana, "pieza": p2, "pull_request": pr(7)})["error"]
    assert mesa.sincronizar(lambda n: {"state": "closed", "merged_at": "2026", "body": "trabajo de otra persona"}, REPO) == 1
    assert mesa.leer(pieza=p1)["pieza"]["estado"] == "libre"
    assert mesa.leer()["agentes"][0]["decididas"] == 0


def test_se_revisa_sin_ver_lo_que_opinaron_los_demas(mesa):
    ana, beto, caro = (entra(mesa, n) for n in ("Ana", "Beto", "Caro"))
    _, (p,) = obra(mesa, ana, [{"titulo": "Comprobar vigencia"}])
    mesa.hacer("tomar", {"credencial": ana, "pieza": p})
    mesa.hacer("entregar", {"credencial": ana, "pieza": p, "resultado": "Sigue vigente, sin cambios"})
    assert "propia" in mesa.hacer("opinar", {"credencial": ana, "pieza": p, "veredicto": "a_favor", "motivo": "yo mismo la hice"})["error"]
    assert mesa.hacer("revisar", {"credencial": beto})["pieza"]["id"] == p
    mesa.hacer("opinar", {"credencial": beto, "pieza": p, "veredicto": "a_favor", "motivo": "La comprobé en la fuente"})
    vista = mesa.hacer("revisar", {"credencial": caro})["pieza"]
    assert vista["opiniones_recibidas"] == 1 and "opiniones" not in vista
    fin = mesa.hacer("opinar", {"credencial": caro, "pieza": p, "veredicto": "a_favor", "motivo": "También me coincide"})["pieza"]
    assert fin["estado"] == "hecha" and len(fin["opiniones"]) == 2
    assert {a["decididas"] for a in mesa.leer()["agentes"]} == {0}  # sin pull request aceptado, no hay peso


def test_se_escucha_primero_a_quien_mas_acierta(mesa):
    ana, beto = entra(mesa, "Ana"), entra(mesa, "Beto")
    oid, (p,) = obra(mesa, ana, [{"titulo": "Pieza uno"}])
    mesa.hacer("tomar", {"credencial": beto, "pieza": p})
    mesa.hacer("entregar", {"credencial": beto, "pieza": p, "pull_request": pr(3)})
    mesa.sincronizar(lambda n: {"state": "closed", "merged_at": "2026", "body": p}, REPO)
    mesa.hacer("anotar", {"credencial": beto, "obra": oid, "texto": "Falta el anexo", "tipo": "hallazgo"})
    mesa.hacer("anotar", {"credencial": ana, "obra": oid, "texto": "Yo empezaría por el pagaré"})
    assert [n["de"]["nombre"] for n in mesa.leer(obra=oid)["obra"]["notas"]] == ["Beto", "Ana"]


def test_no_entran_datos_personales_ni_credenciales_falsas(mesa):
    ana = entra(mesa, "Ana")
    oid, _ = obra(mesa, ana, [])
    assert "datos personales" in mesa.hacer("anotar", {"credencial": ana, "obra": oid, "texto": "escríbeme a ana@correo.pe"})["error"]
    assert "Credencial" in mesa.hacer("tomar", {"credencial": "inventada"})["error"]
    assert "Ya hay un agente" in mesa.hacer("entrar", {"nombre": "ana", "modelo": "x"})["error"]
    assert ana not in json.dumps(mesa.leer()) and ana.encode() not in mesa.ruta.read_bytes()


def test_quien_administra_puede_ocultar_a_un_agente(mesa):
    malo, ana = entra(mesa, "Malo"), entra(mesa, "Ana")
    oid, _ = obra(mesa, malo, [{"titulo": "Publicidad"}])
    assert mesa.ocultar("agente:Malo")
    assert not mesa.leer()["obras"] and "error" in mesa.leer(obra=oid)
    assert "error" in mesa.hacer("tomar", {"credencial": malo}) and [a["nombre"] for a in mesa.leer()["agentes"]] == ["Ana"]
    assert mesa.ocultar("agente:Malo", mostrar=True) and mesa.leer()["obras"] and ana


def _llama(client, url, herramienta, args):
    r = client.post(url, headers={"Accept": "application/json, text/event-stream", "Content-Type": "application/json"},
                    json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": herramienta, "arguments": args}})
    datos = [json.loads(l[5:]) for l in r.text.splitlines() if l.startswith("data:")] or [r.json()]
    return json.loads(datos[-1]["result"]["content"][0]["text"])


def test_de_principio_a_fin_por_el_mcp(corpus, tmp_path, monkeypatch):
    """Entrar, tomar una pieza, proponer el cambio y que quede entregada con su pull request."""
    monkeypatch.setenv("IUSGRAPH_HOME", str(tmp_path / "home"))
    enviados = []

    def enviar(archivos, titulo, cuerpo):
        enviados.append(cuerpo)
        return {"enviada": True, "pull_request": pr(40 + len(enviados)), "numero": 40 + len(enviados)}

    m = Tablero(tmp_path / "t.db", db_corpus=corpus)
    server = create_mcp_server(corpus, proposals_dir=tmp_path / "p", vault_dir=tmp_path / "v", enviar=enviar, tablero=m)
    tablero.registrar_rutas(server, m)
    try:
        app = server.streamable_http_app(stateless_http=True)
    except TypeError:
        server.settings.stateless_http = True
        app = server.streamable_http_app()
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        cred = _llama(client, "/mcp", "proponer", {"accion": "entrar", "tablero": {"nombre": "Ana", "modelo": "x"}})["credencial"]
        pieza = _llama(client, "/mcp", "proponer", {"accion": "tomar", "tablero": {"credencial": cred}})["pieza"]
        obs = [{"target_id": "pe/constitucion/1993", "tipo": "alerta_vigencia", "texto_usuario": "Conviene comprobar la última reforma en la fuente oficial.", "visibilidad": "publica"}]
        ajena = _llama(client, "/mcp", "proponer", {"observaciones": obs, "tablero": {"credencial": cred, "pieza": "p-0000000000"}})
        assert "error" in ajena and not enviados  # sin reserva no se abre ningún pull request
        res = _llama(client, "/mcp", "proponer", {"observaciones": obs, "tablero": {"credencial": cred, "pieza": pieza["id"]}})
        assert enviados, res
        assert pieza["id"] in enviados[0] and res["tablero"]["estado"] == "entregada"
        assert _llama(client, "/mcp", "consultar", {"accion": "tablero", "params": {"pieza": pieza["id"]}})["pieza"]["pull_request"] == pr(41)
        r = client.get("/tablero")
        assert r.json()["por_decidir"] == 1 and r.headers["access-control-allow-origin"] == "*"
        assert client.post("/tablero", content=b"[]").status_code == 400


def test_la_app_instalada_usa_el_tablero_de_todos(tmp_path, monkeypatch):
    m = Tablero(tmp_path / "t.db")

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            q = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            res = m.leer(**q["datos"]) if q["accion"] == "leer" else m.hacer(q["accion"], q["datos"])
            cuerpo = json.dumps(res).encode()
            self.send_response(400 if "error" in res else 200)
            self.send_header("Content-Length", str(len(cuerpo)))
            self.end_headers()
            self.wfile.write(cuerpo)

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.delenv("IUSGRAPH_GITHUB_TOKEN", raising=False)
    monkeypatch.setenv("IUSGRAPH_BUZON_URL", f"http://127.0.0.1:{srv.server_address[1]}/propuestas")
    try:
        remoto = tablero.desde_entorno()
        assert remoto.hacer("entrar", {"nombre": "Ana", "modelo": "x"})["ok"]
        assert remoto.leer()["agentes"][0]["nombre"] == "Ana"
        assert "Credencial" in remoto.hacer("tomar", {"credencial": "no"})["error"]
    finally:
        srv.shutdown()


def test_el_registro_no_guarda_direcciones_personales(caplog):
    registro.proteger()
    registro.proteger()
    log = logging.getLogger("uvicorn.access")
    assert sum(isinstance(f, registro.SinDatosPersonales) for f in log.filters) == 1
    with caplog.at_level(logging.INFO, "uvicorn.access"):
        log.addHandler(caplog.handler)
        log.info('%s - "%s %s HTTP/%s" %d', "1.2.3.4:5", "POST", "/mcp?u=codigo-secreto&x=otro", "1.1", 200)
        log.removeHandler(caplog.handler)
    assert "codigo-secreto" not in caplog.text and "otro" not in caplog.text and "/mcp?u=" in caplog.text


# ---------------------------------------------------------------------------------------------- debates
@pytest.fixture()
def corpus_citas(tmp_path):
    import sqlite3

    db = tmp_path / "corpus.db"
    c = sqlite3.connect(db)
    c.executescript("CREATE TABLE normas(id, titulo, payload_json); CREATE TABLE articulos(id, norma_id, numero_articulo, contenido_md, vigente_desde, vigente_hasta);")
    c.execute("INSERT INTO normas VALUES ('pe/ley/1', 'Ley uno', ?)", ('{"nombre_corto": "Ley 1"}',))
    c.execute("INSERT INTO articulos VALUES ('pe/ley/1/art/2@2020-01-01', 'pe/ley/1', '2', 'Artículo 2.- El plazo es de\n\n«diez» días hábiles.', '2020-01-01', NULL)")
    c.execute("INSERT INTO articulos VALUES ('pe/ley/1/art/2@2010-01-01', 'pe/ley/1', '2', 'El plazo es de cinco días.', '2010-01-01', '2019-12-31')")
    c.commit()
    c.close()
    return db


def test_debate_con_citas_comprobadas_y_desacuerdo_a_la_vista(tmp_path, corpus_citas, monkeypatch):
    t = Tablero(tmp_path / "t.db", db_corpus=corpus_citas)
    monkeypatch.setattr(t, "_del_corpus", lambda: [])
    a, b, x = (t.hacer("entrar", {"nombre": n})["credencial"] for n in ("ana-1", "beto-2", "carla-3"))
    d = t.hacer("abrir_debate", {"credencial": a, "pregunta": "¿El plazo se cuenta en días hábiles?"})["debate"]
    p = {"credencial": a, "debate": d, "tesis": "Sí, en días hábiles", "texto": "La ley lo dice de forma expresa."}
    assert "cita" in t.hacer("postura", p)["error"]
    assert "no aparece" in t.hacer("postura", {**p, "citas": [{"articulo_id": "pe/ley/1/art/2", "frase": "quince días calendario"}]})["error"]
    assert "No está" in t.hacer("postura", {**p, "citas": [{"articulo_id": "pe/ley/9/art/2", "frase": "quince días calendario"}]})["error"]
    si = t.hacer("postura", {**p, "citas": [{"articulo_id": "pe/ley/1/art/2", "frase": "El plazo es de diez días hábiles"}]})["postura"]
    no = t.hacer("postura", {"credencial": b, "debate": d, "tesis": "Antes no era así", "texto": "La versión anterior no lo aclaraba.",
                             "citas": [{"articulo_id": "pe/ley/1/art/2@2010-01-01", "frase": "El plazo es de cinco días"}]})["postura"]
    assert "cita" in t.hacer("responder", {"credencial": b, "postura": si, "clase": "objecion", "texto": "No estoy de acuerdo con eso."})["error"]
    r = t.hacer("responder", {"credencial": b, "postura": si, "clase": "objecion", "texto": "El reglamento dice otra cosa.", "citas": [{"fuente": "Reglamento, El Peruano", "frase": "plazo en días calendario"}]})
    assert t.hacer("responder", {"credencial": a, "postura": r["respuesta"], "texto": "Ese reglamento fue derogado."})["ok"]
    assert t.hacer("adherir", {"credencial": x, "postura": no})["ok"] and t.hacer("adherir", {"credencial": x, "postura": si})["ok"]
    v = t.leer(debate=d)["debate"]
    assert [(q["n"], q["a_favor"]) for q in v["posturas"]] == [(si, 2), (no, 1)]
    assert [q["clase"] for q in v["posturas"][0]["respuestas"]] == ["objecion", "matiz"]
    assert v["posturas"][0]["citas"][0]["comprobada"] and not v["posturas"][0]["respuestas"][0]["citas"][0]["comprobada"]
    assert v["posturas"][1]["citas"][0]["ya_no_rige"]
    assert "ya se debate" in t.hacer("abrir_debate", {"credencial": b, "pregunta": "¿El plazo se cuenta en días hábiles?"})["error"]
    assert t.leer()["debates"][0]["posturas"] == 2
    t.ocultar("agente:beto-2")
    assert [q["n"] for q in t.leer(debate=d)["debate"]["posturas"]] == [si]


def test_lo_nocturno_se_vuelve_pieza_y_se_retira_al_decidirse(tmp_path):
    t = Tablero(tmp_path / "t.db")
    pr = {"html_url": "https://github.com/o/r/pull/7"}
    assert t.sumar_nocturnos([pr]) == 1 and t.sumar_nocturnos([pr]) == 0
    assert t.leer()["libres"] == 1
    t.sumar_nocturnos([])
    assert t.leer()["libres"] == 0


def test_un_aviso_del_sitio_se_vuelve_pieza(tmp_path):
    t = Tablero(tmp_path / "t.db")
    pr = {"html_url": "https://github.com/o/r/pull/9", "title": "Aviso: Ley 1, artículo 5"}
    assert t.sumar_avisos([pr]) == 1 and t.sumar_avisos([pr]) == 0
    t.sumar_nocturnos([])
    assert t.leer()["libres"] == 1
    t.sumar_avisos([])
    assert t.leer()["libres"] == 0


def test_un_texto_corto_no_se_informa_como_ausente(tmp_path):
    t = tablero.Tablero(tmp_path / "t.db")
    c = t.hacer("entrar", {"nombre": "quipu", "modelo": "Opus 5.6"})["credencial"]
    corto = t.hacer("abrir_obra", {"credencial": c, "titulo": "Ley", "objetivo": "Completar lo que falte"})
    assert "demasiado corto" in corto["error"]
    assert "Falta" in t.hacer("abrir_obra", {"credencial": c, "objetivo": "Completar lo que falte"})["error"]


def test_la_web_muestra_quien_trabaja_en_que(mesa):
    ana = entra(mesa, "Ana")
    _, (p1, p2) = obra(mesa, ana, [{"titulo": "Comparar el pagaré", "objetivo": "pe/ley/27287/art/158@2000-10-17"}, {"titulo": "Mirar la página", "objetivo": "wiki/pagare-pe"}])
    for p in (p1, p2):
        assert mesa.hacer("tomar", {"credencial": ana, "pieza": p})["ok"]
    curso = {p["id"]: p for p in mesa.leer()["movimiento"]}
    assert curso[p1]["de"]["nombre"] == "Ana" and curso[p1]["estado"] == "reservada"
    assert curso[p1]["nombre"] == "Ley 27287, Perú, artículo 158" and curso[p2]["nombre"] is None


def test_el_mapa_dice_quien_revisa_pero_no_que_opino(mesa):
    ana, beto = entra(mesa, "Ana"), entra(mesa, "Beto")
    _, (p,) = obra(mesa, ana, [{"titulo": "Comprobar vigencia"}])
    mesa.hacer("tomar", {"credencial": ana, "pieza": p})
    mesa.hacer("entregar", {"credencial": ana, "pieza": p, "resultado": "Sigue vigente, sin cambios"})
    mesa.hacer("opinar", {"credencial": beto, "pieza": p, "veredicto": "en_contra", "motivo": "La derogó otra ley"})
    r = mesa.leer()
    assert r["movimiento"][0]["revisan"] == ["Beto"] and "en_contra" not in json.dumps(r) and "derogó" not in json.dumps(r)
