import json
import sqlite3
from pathlib import Path

from iusgraph.compiler import SCHEMA
from iusgraph.robot import FRENOS, TOPES, Cambios, comparar


def _base(ruta: Path, aristas=("a1",), texto="h1", estado="VIGENTE", wiki=("w1",), jur=("j1",), extra=None) -> Path:
    c = sqlite3.connect(ruta)
    c.executescript(SCHEMA)
    c.execute("INSERT INTO normas (id, payload_json) VALUES ('pe/ley/1', ?)", (json.dumps({"id": "pe/ley/1", "fecha_auditoria_fuente": str(ruta)}),))
    c.execute("INSERT INTO articulos (id, estado, hash_contenido, payload_json) VALUES ('pe/ley/1/art/1@2020-01-01', ?, ?, ?)", (estado, texto, json.dumps({"_source_file": str(ruta), **(extra or {})})))
    c.executemany("INSERT INTO aristas (id, payload_json) VALUES (?, '{}')", [(a,) for a in aristas])
    c.executemany("INSERT INTO wiki (id, contenido_md, payload_json) VALUES (?, 'x', '{}')", [(w,) for w in wiki])
    c.executemany("INSERT INTO jurisprudencia (id, payload_json) VALUES (?, '{}')", [(j,) for j in jur])
    c.commit()
    c.close()
    return ruta


def test_sin_cambios_no_hay_nada_que_publicar(tmp_path):
    assert comparar(_base(tmp_path / "a.db"), _base(tmp_path / "b.db")).clases == {}


def test_relaciones_y_wikis_nuevas_salen_solas_hasta_el_tope(tmp_path):
    antes = _base(tmp_path / "a.db")
    chico = comparar(antes, _base(tmp_path / "b.db", aristas=("a1", "a2"), wiki=("w1", "w2")))
    assert chico.clases == {"relaciones nuevas": ["a2"], "páginas wiki": ["w2"]} and not chico.motivos()
    muchas = tuple(f"a{i}" for i in range(1, TOPES["relaciones nuevas"] + 3))
    assert comparar(antes, _base(tmp_path / "c.db", aristas=muchas)).motivos()


def test_lo_que_toca_la_ley_o_quita_algo_espera_a_una_persona(tmp_path):
    antes = _base(tmp_path / "a.db")
    for i, cambio in enumerate(({"texto": "h2"}, {"estado": "DEROGADO"}, {"aristas": ()}, {"wiki": ()}, {"jur": ("j1", "j2")}, {"extra": {"titulo_articulo": "Otro"}})):
        assert comparar(antes, _base(tmp_path / f"n{i}.db", **cambio)).motivos(), cambio


def test_no_se_publica_una_norma_nueva_sin_su_texto(tmp_path):
    antes, despues = _base(tmp_path / "a.db"), _base(tmp_path / "b.db")
    c = sqlite3.connect(despues)
    c.execute("INSERT INTO normas (id, payload_json) VALUES ('pe/ley/2', '{}')")
    c.commit()
    assert comparar(antes, despues).destino() == "incompleta"
    c.execute("INSERT INTO articulos (id, norma_id, payload_json) VALUES ('pe/ley/2/art/1@2020-01-01', 'pe/ley/2', '{}')")
    c.commit()
    c.close()
    assert comparar(antes, despues).destino() == "automatico"


def test_el_modo_automatico_se_detiene_si_algo_se_retira_o_cambia_demasiado(tmp_path):
    antes = _base(tmp_path / "a.db")
    assert comparar(antes, _base(tmp_path / "b.db", texto="h2")).destino() == "automatico"
    assert comparar(antes, _base(tmp_path / "c.db", wiki=())).destino() == "persona"
    for clase in ("artículos retirados", "normas retiradas", "tablas que aparecen o desaparecen: x"):
        assert Cambios({clase: ["x"]}).destino() == "persona"
    assert Cambios({"artículos con otro texto": ["x"] * (FRENOS["artículos con otro texto"] + 1)}).destino() == "persona"
    assert Cambios({"cambios en jurisprudencia": ["x"] * 101}).destino() == "persona"
    vuelto = Cambios({"artículos con otro texto": ["x"]}, recien_vuelto=True)
    assert vuelto.destino() == "persona"
