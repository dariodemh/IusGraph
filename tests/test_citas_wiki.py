"""Lo que se afirma en una wiki lleva la frase de la ley, y las tablas y los textos repetidos frenan la publicación."""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path

import pytest

from iusgraph import herramientas
from iusgraph.cli import _tablas_de_wiki
from iusgraph.compiler import compile_vault
from iusgraph.observaciones import LocalStore
from iusgraph.revisiones import Revisiones
from iusgraph.traducciones import rehacer_tablas_en
from iusgraph.validator import articulo_tragado, parrafos_mezclados
from iusgraph.wiki import _split_frontmatter, articulos_afirmados, render_seccion, revisar_citas

RAIZ = Path(__file__).resolve().parents[1]
VAULT = RAIZ / "vault"
ART = "pe/ley/27287/art/158@2000-10-17"
TEXTO = "El Pagaré debe contener la promesa incondicional de pagar una cantidad determinada de dinero."


def _pagina(texto: str, origen: str = "llm") -> str:
    return render_seccion("sintesis", f"## Síntesis\n\n{texto}", "true", origen)


@pytest.fixture(scope="module")
def db(tmp_path_factory) -> Path:
    dist = tmp_path_factory.mktemp("dist")
    compile_vault(VAULT, dist)
    return dist / "iusgraph.db"


def test_revisar_citas_exige_una_frase_literal_por_articulo():
    pagina = _pagina(f"Contiene una promesa de pago (`{ART}`).")
    buena = {"articulo_id": ART, "frase": "la promesa incondicional de pagar una cantidad determinada"}
    assert revisar_citas(pagina, [buena], lambda i: TEXTO, completo=True) == []
    assert "sin una frase literal" in revisar_citas(pagina, [], lambda i: TEXTO)[0]
    assert "no aparece en su texto" in revisar_citas(pagina, [{**buena, "frase": "la promesa condicionada de pagar una suma"}], lambda i: TEXTO)[0]
    assert "demasiado corta" in revisar_citas(pagina, [{**buena, "frase": "El Pagaré"}], lambda i: TEXTO)[0]
    # El núcleo no trae todos los artículos: que falte uno solo es error con el corpus completo
    assert revisar_citas(pagina, [buena], lambda i: None) == []
    assert "inexistente" in revisar_citas(pagina, [buena], lambda i: None, completo=True)[0]
    # Las tablas salen de la base y no afirman nada
    assert revisar_citas(_pagina(f"- `{ART}`", "parser"), [], lambda i: TEXTO) == []


def test_wiki_preparar_rechaza_una_cita_sin_respaldo(db: Path, tmp_path: Path):
    with sqlite3.connect(db) as c:
        aid, texto = c.execute("SELECT id, contenido_md FROM articulos WHERE id LIKE 'pe/dl/1256/art/14@%' LIMIT 1").fetchone()
    frase = max(re.split(r"\n+", texto), key=len)[:120]
    rev = Revisiones(tmp_path / "vault", tmp_path / "proposals", LocalStore(tmp_path / "local"))

    def preparar(texto: str, citas):
        return herramientas.wiki_preparar(db, rev, slug="barreras-pe", titulo="Barreras (Perú)", articulos_ids=[aid],
                                          sintesis={"sintesis": texto}, citas=citas)

    assert preparar(f"Dice algo (`{aid}`).", None)["aceptada"] is False
    assert preparar(f"Dice algo (`{aid}`).", [{"articulo_id": aid, "frase": "una frase inventada que la ley no dice"}])["aceptada"] is False
    otro = "pe/dl/1256/art/9999@2016-12-09"
    falla = preparar(f"Dice algo (`{otro}`).", [{"articulo_id": otro, "frase": "una frase cualquiera, bastante larga"}])
    assert any("inexistente" in e for e in falla["errores"])
    assert preparar(f"Dice algo (`{aid}`).", [{"articulo_id": aid, "frase": frase}]).get("revision_id")


@pytest.mark.parametrize("ruta", sorted((VAULT / "wiki").glob("*.md")), ids=lambda p: p.stem)
def test_la_traduccion_cita_los_mismos_articulos(ruta: Path):
    meta, cuerpo = _split_frontmatter(ruta.read_text(encoding="utf-8"))
    en = (RAIZ / "traducciones" / "en" / "wiki" / ruta.name).read_text(encoding="utf-8")
    redactado = re.split(r"\n## Laws in force", en)[0]
    assert set(re.findall(r"`([a-z]{2}/[^`]+/art/[^`]+@[^`]+)`", redactado)) == set(articulos_afirmados(cuerpo))
    assert {c["articulo_id"] for c in meta["citas"]} == set(articulos_afirmados(cuerpo))


def test_tablas_en_ingles_siguen_a_las_espanolas():
    es = ("### Ley (`pe/ley/1`)\n- [[normas/a|Art. 1 — Uno]] · `pe/ley/1/art/1@2020-01-01` · vigente desde 2020-01-01\n"
          "- [[normas/b|Art. 2 — Dos]] · `pe/ley/1/art/2@2021-01-01` · vigente desde 2021-01-01\n"
          "| Fecha | Hito | ID |\n|---|---|---|\n"
          "| 2010-01-01 | Versión del art. 1 (MODIFICADO), vigente hasta 2019-12-31 | `pe/ley/1/art/1@2010-01-01` |\n"
          "| 2020-01-01 | Versión del art. 1 (VIGENTE) | `pe/ley/1/art/1@2020-01-01` |\n")
    en = ("### Act (`pe/ley/1`)\n- [[normas/vieja|Art. 1 — One]] · `pe/ley/1/art/1@2020-01-01` · in force since 1999-01-01\n"
          "| Date | Event | ID |\n|---|---|---|\n| 2020-01-01 | Version of the first article (IN FORCE) | `pe/ley/1/art/1@2020-01-01` |\n")
    nueva = rehacer_tablas_en(es, en)
    assert "- [[normas/a|Art. 1 — One]] · `pe/ley/1/art/1@2020-01-01` · in force since 2020-01-01\n- [[normas/b|Art. 2]]" in nueva
    assert "Version of the first article (AMENDED), in force until 2019-12-31" in nueva
    assert rehacer_tablas_en(es, nueva) == nueva


def test_una_tabla_atrasada_se_detecta(db: Path, tmp_path: Path):
    with sqlite3.connect(db) as c:
        aid = c.execute("SELECT id FROM articulos WHERE id LIKE 'pe/dl/1256/art/14@%'").fetchone()[0]
    (tmp_path / "vault" / "wiki").mkdir(parents=True)
    f = tmp_path / "vault" / "wiki" / "x-pe.md"
    f.write_text(render_seccion("marco-normativo", f"## Marco normativo vigente\n\n- [[a|Art. 14]] · `{aid}` · vigente desde 1999-01-01", "true", "parser") + "\n", encoding="utf-8")
    [(ruta, despues)] = _tablas_de_wiki(tmp_path / "vault", db)
    assert ruta == f and "vigente desde 2016-12-09" in despues
    f.write_text(despues, encoding="utf-8")
    assert _tablas_de_wiki(tmp_path / "vault", db) == []


def test_parrafos_mezclados():
    viejo = "2. A la igualdad ante la ley y a no ser discriminado por motivo de origen, raza o sexo."
    nuevo = "2. A la igualdad ante la ley y a no ser discriminado por motivo de origen, raza, sexo o idioma."
    art = {"contenido_md": f"{viejo}\n\n{nuevo}", "notas_fuente": ["modificado por la Ley 1 (sin cierre de comillas)"]}
    assert parrafos_mezclados(art)
    assert not parrafos_mezclados({**art, "vigente_hasta": "2020-01-01"})
    assert not parrafos_mezclados({**art, "notas_fuente": []})
    assert not parrafos_mezclados({**art, "contenido_md": nuevo})


def test_parrafo_repetido_y_articulo_tragado():
    largo = "Es lícito, sin autorización del autor ni pago de remuneración adicional, la transmisión de una obra en los casos previstos."
    base = {"numero_articulo": "47", "vigente_hasta": None, "consolidacion": "spij-automatica"}
    assert parrafos_mezclados({**base, "contenido_md": f"Artículo 47\n\n{largo}\n\n{largo}"})
    assert not parrafos_mezclados({**base, "contenido_md": f"Artículo 47\n\n1. Uno:\n\n{largo}\n\n2. Dos:\n\n{largo}"})
    assert articulo_tragado({**base, "contenido_md": "Artículo 47\n\nTexto.\n\nA rtículo 48.- Otro"}) == "48"
    assert articulo_tragado({**base, "contenido_md": "Artículo 47\n\nTexto.\n\nArtículo 47 B.- Otro"}) == "47-B"
    assert articulo_tragado({**base, "contenido_md": "Artículo 47\n\nSegún el artículo 48.- nada."}) is None


def test_lo_escrito_a_mano_no_se_pierde_ni_descarta_en_silencio(db, tmp_path):
    """El agente se entera de que la sección la editó una persona, y puede reemplazarla si lo dice."""
    vault = tmp_path / "vault"
    (vault / "wiki").mkdir(parents=True)
    ruta = vault / "wiki" / "pagare-pe.md"
    ruta.write_text((VAULT / "wiki" / "pagare-pe.md").read_text(encoding="utf-8"), encoding="utf-8")
    rev = Revisiones(vault, tmp_path / "proposals", LocalStore(tmp_path / "local"))
    sub = [{"id": "consumo-financiero-y-transparencia", "contenido_md": "Texto corregido por un agente."}]
    r = herramientas.wiki_preparar(db, rev, slug="pagare-pe", subcapitulos=sub)
    assert not r["aceptada"] and "reemplazar" in r["errores"][0]
    r = herramientas.wiki_preparar(db, rev, slug="pagare-pe", subcapitulos=sub, reemplazar=["consumo-financiero-y-transparencia"])
    assert "Texto corregido por un agente." in _enviado(tmp_path, r)
    r = herramientas.wiki_preparar(db, rev, slug="pagare-pe", sintesis={"contenido_md": "Síntesis corregida por un agente."})
    pagina = _enviado(tmp_path, r)
    assert "## Síntesis\n\nSíntesis corregida por un agente." in pagina and "Contenido md" not in pagina


def _enviado(tmp_path, r) -> str:
    hallados = [f.read_text(encoding="utf-8") for f in tmp_path.rglob("*.json") if r["revision_id"] in f.name]
    assert len(hallados) == 1, r
    return json.loads(hallados[0])["acciones"][0]["contenido"]


def test_una_pagina_de_varios_paises_agrupa_y_reparte(tmp_path):
    """Con varios países, las normas van bajo el nombre de su país y ninguno deja fuera a los demás."""
    from iusgraph.wiki import construir_esqueleto

    db = tmp_path / "x.db"
    con = sqlite3.connect(db)
    con.executescript("CREATE TABLE articulos(id, linaje_id, materias_json, payload_json); CREATE TABLE normas(id, payload_json); CREATE TABLE aristas(tipo, payload_json);"
                      "CREATE TABLE antinomias(payload_json); CREATE TABLE jurisprudencia(id, materias_json, payload_json);")
    for norma, cuantos in (("pe/ley/1", 9), ("co/ley/2-2000", 2), ("cl/ley/3", 2)):
        con.execute("INSERT INTO normas VALUES (?, ?)", (norma, json.dumps({"id": norma, "titulo": f"Ley {norma}"})))
        for k in range(1, cuantos + 1):
            a = {"id": f"{norma}/art/{k}@2000-01-01", "norma_id": norma, "jurisdiccion": norma[:2], "numero_articulo": str(k), "vigente_desde": "2000-01-01", "estado": "VIGENTE"}
            con.execute("INSERT INTO articulos VALUES (?, ?, ?, ?)", (a["id"], "", '["materia/x"]', json.dumps(a)))
    con.commit()
    con.close()
    hecho = construir_esqueleto(db, materias=["materia/x"], jurisdicciones=["pe", "co", "cl"], max_articulos=6)
    assert [sum(i.startswith(p) for i in hecho["articulos"]) for p in ("pe/", "co/", "cl/")] == [2, 2, 2]
    assert re.findall(r"^### (.+)$", hecho["secciones"]["marco-normativo"], re.M) == ["Chile", "Colombia", "Perú"]
    uno = construir_esqueleto(db, materias=["materia/x"], jurisdicciones=["pe"])["secciones"]["marco-normativo"]
    assert uno.startswith("### Ley pe/ley/1")
