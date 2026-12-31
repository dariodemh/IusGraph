"""Revisión automática de aportes: motivos claros, sin aprobar nada y sin fiarse de lo que trae el aporte."""

import json
import sqlite3
import subprocess
from datetime import date

import pytest

from iusgraph.revisar_aporte import MARCA, Base, comentario, revisar_archivos

TEXTO = "Artículo 5.- Plazo\n\nEl plazo es de treinta días hábiles contados desde la notificación, conforme al artículo 7o de la Ley 2."


@pytest.fixture
def base(tmp_path):
    ruta = tmp_path / "x.db"
    c = sqlite3.connect(ruta)
    c.executescript("""CREATE TABLE normas(id, titulo, payload_json); CREATE TABLE materias(id);
        CREATE TABLE aristas(id, origen_id, destino_id, tipo, estado, ancla_texto); CREATE TABLE antinomias(id, titulo, norma_a_id, norma_b_id);
        INSERT INTO aristas VALUES ('r1', 'pe/ley/2/art/7@2005-01-01', 'pe/ley/1/art/5@2011-01-01', 'COMPLEMENTA', NULL, 'La notificación se hace en el domicilio');
        INSERT INTO antinomias VALUES ('antinomia/x', 'Plazo y domicilio', 'pe/ley/1/art/5@2011-01-01', 'pe/ley/2/art/7@2005-01-01');
        CREATE TABLE articulos(id, norma_id, linaje_id, numero_articulo, contenido_md, vigente_desde, vigente_hasta, estado);
        INSERT INTO normas VALUES ('pe/ley/1', 'Ley uno', '{}'), ('pe/ley/2', 'Ley dos', '{}'); INSERT INTO materias VALUES ('materia/societario');""")
    c.execute("INSERT INTO articulos VALUES ('pe/ley/1/art/5@2011-01-01','pe/ley/1','pe/ley/1/prov/5','5',?,'2011-01-01',NULL,'VIGENTE')", (TEXTO,))
    c.execute("INSERT INTO articulos VALUES ('pe/ley/2/art/7@2005-01-01','pe/ley/2','pe/ley/2/prov/7','7','La notificación se hace en el domicilio del interesado.','2005-01-01',NULL,'VIGENTE')")
    c.commit()
    c.close()
    b = Base(ruta)
    yield b
    b.c.close()


def _rev(base, d, **k):
    return revisar_archivos({"proposals/x.json": d if isinstance(d, str) else json.dumps(d)}, base, hoy=date(2026, 12, 24), **k)


def _art(**k):
    return {"tipo_propuesta": "articulo", "fuente_oficial": "SPIJ H1", "entidad": {"id": "pe/ley/1/art/5@2020-01-01", "contenido_md": "El plazo es de diez días hábiles contados desde la notificación.", **k}}


def _todo(di):
    return " ".join(f"{p['que']} {p['como']}" for p in di.puntos)


def test_texto_identico_no_se_vuelve_a_publicar(base):
    di = _rev(base, _art(id="pe/ley/1/art/5@2011-01-01", contenido_md=TEXTO.replace("7o", "7 o")))
    assert di.recomendacion == "repetido" and "ya está publicado" in _todo(di)


def test_lo_que_no_se_lee_no_se_da_por_publicado(base):
    """Un aporte con fichas de normas nuevas y código recibía «Lo que trae ya está publicado»."""
    di = revisar_archivos({"vault/normas/pe-ley-9/norma.md": "---\nid: pe/ley/9\n---\n", "src/x.py": "x = 1"}, base, hoy=date(2026, 12, 24))
    assert di.recomendacion == "aparte"
    assert "los tiene que mirar una persona" in comentario(di) and "ya está publicado" not in comentario(di)


def test_mismas_palabras_con_otros_signos_se_miran(base):
    di = _rev(base, _art(id="pe/ley/1/art/5@2011-01-01", contenido_md=TEXTO.replace("notificación,", "notificación;")))
    assert di.recomendacion == "mirar" and "mismas palabras" in _todo(di)


def test_relacion_reclasificada_no_pide_nada(base):
    s = {"id": "x", "estado": "suprimida", "motivo_supresion": "Reclasificada por el agente: remite"}
    lote = lambda *e: {"tipo_propuesta": "lote_aristas", "acciones": [{"entradas": list(e)}]}  # noqa: E731
    di = _rev(base, lote(s))
    assert "queda reemplazada" in _todo(di) and "No tiene que hacer nada" in _todo(di)
    assert "Se pide quitar" in _todo(_rev(base, lote({**s, "motivo_supresion": "No existe"})))


def test_en_una_copia_de_git_solo_mira_lo_que_cambia(tmp_path):
    from iusgraph.revisar_aporte import _cambiados
    git = lambda *a: subprocess.run(["git", "-C", str(tmp_path), "-c", "user.name=x", "-c", "user.email=x@x", *a], check=True, capture_output=True)  # noqa: E731
    assert _cambiados(tmp_path) is None
    git("init", "-b", "main")
    (tmp_path / "viejo.md").write_text("a", encoding="utf-8")
    git("add", "."), git("commit", "-m", "x"), git("checkout", "-b", "aporte")
    (tmp_path / "ñuevo.md").write_text("b", encoding="utf-8")
    assert _cambiados(tmp_path) == {"ñuevo.md"}


def test_mismo_texto_con_otra_fecha(base):
    di = _rev(base, _art(contenido_md=TEXTO))
    assert di.recomendacion == "corregir" and "con otra fecha" in _todo(di)


def test_redaccion_nueva_pide_la_norma_que_cambio(base):
    di = _rev(base, _art())
    assert di.recomendacion == "mirar" and "qué norma hizo el cambio" in _todo(di)


@pytest.mark.parametrize("cambio, dice", [
    ({"linaje_id": "pe/ley/1/art/5"}, "/prov/5"),
    ({"materias": ["derecho penal"]}, "materias que no existen"),
    ({"contenido_md": ""}, "sin texto"),
    ({"contenido_md": "Este artículo regula el plazo para presentar el recurso ante la entidad."}, "resumen"),
    ({"id": "ley 1 artículo 5"}, "no tiene la forma"),
    ({"id": "pe/ley/1/art/5@2011-01-01"}, "el texto que llega es distinto"),
])
def test_errores_de_un_articulo(base, cambio, dice):
    di = _rev(base, _art(**cambio))
    assert di.recomendacion == "corregir" and dice in _todo(di)


def test_la_fecha_de_hoy_se_marca(base):
    assert "rige desde hoy" in _todo(_rev(base, _art(id="pe/ley/1/art/5@2026-12-24", vigente_desde="2026-12-24")))


def test_relaciones(base):
    a = {"origen_id": "pe/ley/1/art/5@2011-01-01", "destino_id": "pe/ley/2/art/7@2005-01-01", "tipo": "REMITE_A", "ancla_texto": "conforme al artículo 7o de la Ley 2"}
    rev = lambda **k: _rev(base, {"tipo_propuesta": "lote_aristas", "acciones": [{"entradas": [{**a, **k}]}]})
    assert rev().recomendacion == "aceptar"
    assert "no está en" in _todo(rev(ancla_texto="según el artículo 7 de la Ley 2"))
    assert "cambie `ancla_en`" in _todo(rev(ancla_texto="se hace en el domicilio del interesado"))
    assert "normas enteras" in _todo(rev(destino_id="pe/ley/2"))
    assert "`pe/ley/2/art/7@2005-01-01`" in _todo(rev(destino_id="pe/ley/2/art/7@1999-01-01"))


def test_relacion_o_conflicto_ya_publicado(base):
    a = {"id": "r1", "origen_id": "pe/ley/2/art/7@2005-01-01", "destino_id": "pe/ley/1/art/5@2011-01-01", "tipo": "COMPLEMENTA"}
    rev = lambda **k: _rev(base, {"tipo_propuesta": "arista", "entidad": {**a, **k}})
    assert rev().recomendacion == rev(id="otro", ancla_texto="La notificación se hace en el domicilio").recomendacion == "repetido"
    assert "ya está publicada con otra frase" in _todo(rev(ancla_texto="en el domicilio del interesado"))
    assert "la reemplazaría" in _todo(rev(tipo="MODULA", ancla_texto="domicilio del interesado"))
    c = {"norma_a_id": "pe/ley/2/art/7@2005-01-01", "norma_b_id": "pe/ley/1/art/5@2011-01-01"}
    assert _rev(base, {"tipo_propuesta": "antinomia", "entidad": c}).recomendacion == "repetido"


def test_lo_que_no_se_entiende_se_dice(base):
    assert "No se puede leer" in _todo(_rev(base, "{"))
    assert "No se puede leer" in _todo(_rev(base, "[]"))
    assert "no dice qué propone" in _todo(_rev(base, {}))


def test_el_comentario_no_repite_menciones_ni_enlaces(base):
    t = comentario(_rev(base, _art(id="@todos <b>[clic](http://malo.example)")))
    assert t.startswith(MARCA) and "@todos" not in t and "<b>" not in t and "](http" not in t


def test_un_lector_de_jurisprudencia_se_mira_sin_ejecutarlo(base):
    ruta = "src/iusgraph/conectores/jurisprudencia/co_ejemplo.py"
    bueno = "import re\nfrom . import LectorJurisprudencia\nclass X(LectorJurisprudencia):\n    dominios = ('www.ejemplo.gov.co',)\n"
    di = revisar_archivos({ruta: bueno}, base)
    assert di.recomendacion == "mirar" and di.cuenta("bien") == 1
    malo = "import os\nos.remove('x')\nraise SystemExit(1)\n"
    di = revisar_archivos({ruta: malo, "tests/muestras/jurisprudencia/co_ejemplo/a/esperado.yaml": "numero: A\nfecha:\n"}, base)
    faltas = " ".join(p["que"] for p in di.puntos if p["estado"] == "falta")
    assert "importa «os»" in faltas and "no dice de qué sitios baja" in faltas and "fecha" in faltas
    di = revisar_archivos({ruta: bueno.replace("ejemplo.gov.co", "blog.com")}, base)
    assert any("blog.com" in p["que"] for p in di.puntos if p["estado"] == "duda")
