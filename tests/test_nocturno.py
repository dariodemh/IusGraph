"""Extractor nocturno: solo avisa de cambios reales y conserva la versión anterior."""

import sqlite3

import pytest

from iusgraph import nocturno
from iusgraph.compiler import compile_vault
from iusgraph.conectores.base import ArticuloFuente, NormaFuente
from iusgraph.ingesta_externa import asegurar_materias, escribir_norma
from iusgraph.nocturno import ejecutar, mismo_texto, origen_de
from iusgraph.publicar import sincronizar_nucleo
from iusgraph.validator import validate_vault

URL = "http://www.secretariasenado.gov.co/senado/basedoc/ley_9999_2011.html"
TEXTOS = {str(i): f"El consumidor número {i} tiene derecho a recibir información clara. PARÁGRAFO. Se exceptúan los casos de fuerza mayor." for i in range(1, 9)}


def _norma(textos, notas=(), desde=None, **kw):
    return NormaFuente(jurisdiccion="co", titulo="Ley 9999 de 2011", norma_id="co/ley/9999-2011", tipo="ley", numero="9999", version_a="2026-12-15", fuente="Senado", fuente_oficial=URL,
                       vigente_desde="2011-10-12", fecha_publicacion="2011-10-12", articulos=[ArticuloFuente(numero=k, titulo="Objeto", texto=v, notas=list(notas), vigente_desde=desde) for k, v in textos.items()], **kw)


@pytest.fixture()
def mundo(tmp_path, monkeypatch):
    completo, nucleo = tmp_path / "completo", tmp_path / "nucleo"
    for v in (completo, nucleo):
        (v / "normas").mkdir(parents=True)
        asegurar_materias(v, ["materia/general"])
    escribir_norma(completo, _norma(TEXTOS, desde="2011-10-12"), materias=["materia/general"])
    compile_vault(completo, tmp_path / "dist")
    fuente = {"norma": _norma(TEXTOS)}

    class Falso:
        oficial = True

        def obtener(self, **o):
            assert o == {"nombre": "ley_9999_2011"}
            if isinstance(fuente["norma"], Exception):
                raise fuente["norma"]
            yield fuente["norma"]

    monkeypatch.setattr(nocturno, "conector", lambda n: Falso())
    return completo, nucleo, tmp_path / "dist" / "iusgraph.db", fuente


def test_sin_cambios_no_escribe_nada(mundo):
    _, nucleo, db, fuente = mundo
    fuente["norma"] = _norma({k: v.replace(" ", "\n", 1) + ("\n\nDISPOSICIONES FINALES." if k == "3" else "") for k, v in TEXTOS.items()})
    inf = ejecutar(db, nucleo, pausa=0)
    assert inf.revisadas == ["co/ley/9999-2011"] and not inf.hay_que_enviar and not inf.avisos
    assert not list((nucleo / "normas").rglob("*.md"))


def test_un_cambio_guarda_la_version_anterior_y_llega_al_corpus(mundo, tmp_path):
    completo, nucleo, db, fuente = mundo
    nuevo = {**TEXTOS, "4": TEXTOS["4"].replace(" PARÁGRAFO. Se exceptúan los casos de fuerza mayor.", "")}
    fuente["norma"] = _norma(nuevo, notas=["Artículo modificado por la Ley 2500, publicada el 3 de marzo de 2026."])
    inf = ejecutar(db, nucleo, pausa=0)
    assert [c["articulo_id"] for c in inf.cambios] == ["co/ley/9999-2011/art/4"]
    assert not ejecutar(db, nucleo, pausa=0).cambios  # mientras no se publique, no lo repite
    sincronizar_nucleo(nucleo, completo)
    assert validate_vault(completo) == []
    compile_vault(completo, tmp_path / "dist2")
    with sqlite3.connect(tmp_path / "dist2" / "iusgraph.db") as c:
        filas = c.execute("SELECT vigente_desde, vigente_hasta, estado, contenido_md FROM articulos WHERE norma_id = 'co/ley/9999-2011' AND numero_articulo = '4' ORDER BY 1").fetchall()
    assert [f[:3] for f in filas] == [("2011-10-12", "2026-03-02", "SUSTITUIDO"), ("2026-03-03", None, "VIGENTE")]
    assert "PARÁGRAFO" in filas[0][3] and "PARÁGRAFO" not in filas[1][3]


def test_si_cambia_la_pagina_entera_avisa_y_no_toca(mundo):
    _, nucleo, db, fuente = mundo
    fuente["norma"] = _norma({k: "Error 503" for k in TEXTOS})
    inf = ejecutar(db, nucleo, pausa=0)
    assert not inf.hay_que_enviar and "no se tocó nada" in inf.avisos[0]
    fuente["norma"] = RuntimeError("caída")
    inf = ejecutar(db, nucleo, pausa=0)
    assert not inf.revisadas and "caída" in inf.avisos[0]


def test_que_cuenta_como_el_mismo_texto():
    g = "Artículo 5.- Definiciones\n\nPara los efectos de esta ley, el productor responde.\n\nTÍTULO SEGUNDO"
    assert mismo_texto(g, "Para los efectos de esta ley, el productor responde.")
    assert not mismo_texto(g, "Para los efectos de esta ley, el productor no responde.")
    assert not mismo_texto("Artículo 5\n\nResponde el productor. No responde el vendedor.", "Responde el productor.")
    assert not mismo_texto("Artículo 5\n\nSalvo dolo, responde el productor.", "responde el productor.")


def test_origen_solo_de_fuentes_que_se_leen_desde_un_servidor():
    assert origen_de({"fuente_oficial": URL}) == ("senado_co", {"nombre": "ley_9999_2011"})
    assert origen_de({"fuente_oficial": "https://www.leychile.cl/Navegar?idNorma=83135&idVersion=2025-12-17"}) == ("bcn_cl", {"id_norma": "83135"})
    assert origen_de({"fuente_oficial": "https://spij.minjus.gob.pe/x"}) is None


def test_una_materia_mal_escrita_no_pisa_otra_ficha(tmp_path):
    (tmp_path / "materias").mkdir()
    ficha = tmp_path / "materias" / "proteccion-datos.md"
    ficha.write_text("---\nentity_type: materia\nid: materia/datos\nnombre: Datos\n---\n# Datos\n", encoding="utf-8")
    antes = ficha.read_text(encoding="utf-8")
    with pytest.raises(ValueError, match="materia/datos"):
        asegurar_materias(tmp_path, ["materia/proteccion-datos"])
    assert ficha.read_text(encoding="utf-8") == antes


def test_sin_la_clave_de_chile_avisa_una_sola_vez(mundo, monkeypatch):
    _, nucleo, db, _ = mundo
    monkeypatch.delenv(nocturno.BCN_ENV, raising=False)
    monkeypatch.setattr(nocturno, "origen_de", lambda n: ("bcn_cl", {"id_norma": "1"}))
    inf = ejecutar(db, nucleo, pausa=0)
    assert len(inf.avisos) == 1 and "LeyChile" in inf.avisos[0] and not inf.revisadas


def test_sin_fecha_en_las_notas_avisa_y_no_escribe(mundo):
    _, nucleo, db, fuente = mundo
    fuente["norma"] = _norma({**TEXTOS, "4": "El consumidor número 4 puede retractarse dentro de diez días."})
    inf = ejecutar(db, nucleo, pausa=0)
    assert not inf.cambios and "no dicen desde cuándo" in inf.avisos[0]
    assert not list((nucleo / "normas").rglob("*.md"))


def test_si_la_pagina_no_responde_deja_de_preguntarle(mundo, monkeypatch):
    """El BOE no contesta a los servidores de GitHub: esperar un minuto por cada una de sus normas agotaba la noche."""
    _, nucleo, db, fuente = mundo
    with sqlite3.connect(db) as c:
        ficha = c.execute("SELECT payload_json FROM normas").fetchone()[0]
        columnas = [f[1] for f in c.execute("PRAGMA table_info(normas)")]
        for i in range(5):
            copia = ", ".join("?" if x in ("id", "payload_json") else x for x in columnas)
            nid = f"co/ley/{i}-2020"
            valores = [nid if x == "id" else ficha.replace("co/ley/9999-2011", nid) for x in columnas if x in ("id", "payload_json")]
            c.execute(f"INSERT INTO normas ({', '.join(columnas)}) SELECT {copia} FROM normas WHERE id = 'co/ley/9999-2011'", valores)
    caida = RuntimeError("caída")
    caida.__cause__ = TimeoutError("timed out")
    fuente["norma"] = caida
    inf = ejecutar(db, nucleo, pausa=0)
    assert len(inf.avisos) == nocturno.FALLOS_SEGUIDOS + 1 and "4 normas más" in inf.avisos[-1]
    fuente["norma"] = RuntimeError("respondió 404")  # una página que contesta no se da por caída
    assert len(ejecutar(db, nucleo, pausa=0).avisos) == 6


def test_al_acabarse_el_tiempo_termina_y_dice_cuantas_faltaron(mundo):
    _, nucleo, db, fuente = mundo
    fuente["norma"] = _norma(TEXTOS)
    inf = ejecutar(db, nucleo, pausa=0, minutos=0)
    assert not inf.revisadas and inf.avisos == ["No alcanzó el tiempo para 1 normas. Las próximas noches empiezan por otras, así que les llegará su turno."]


def test_en_tres_noches_se_empieza_por_toda_la_lista():
    normas = [{"id": str(i)} for i in range(10)]
    vistas = {n["id"] for d in range(3) for n in nocturno._en_turno(normas, d)[:4]}
    assert len(vistas) == 10 and len(nocturno._en_turno(normas, 7)) == 10


def test_un_cambio_aplazado_no_se_adelanta(mundo, tmp_path, monkeypatch):
    """Decreto 2555 de 2010: la página da por derogado un artículo que rige hasta el 31 de diciembre de 2027."""
    _, nucleo, db, _ = mundo
    cfg = {"paginas": "ley_9999_2011", "aplazado": {"desde": "2999-01-01", "articulos": ["4"]}}
    fichas = {f"{k}.md": ({"id": f"co/ley/9999-2011/art/{k}@2011-10-12", "numero_articulo": k, "vigente_desde": "2011-10-12",
                           "estado": "DEROGADO" if k in "45" else "VIGENTE"}, f"Artículo {k}.- Objeto\n\n{t}") for k, t in TEXTOS.items()}
    (tmp_path / "colombia.yaml").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(nocturno, "cargar", lambda ruta: {"co-ley-9999-2011": cfg})
    monkeypatch.setattr(nocturno, "descargar", lambda *a: None)
    monkeypatch.setattr(nocturno, "leer", lambda *a: [])
    monkeypatch.setattr(nocturno, "fichas", lambda *a: fichas)
    cambian = lambda: [c["articulo_id"] for c in ejecutar(db, nucleo, pausa=0, fuentes=tmp_path).cambios]  # noqa: E731
    assert cambian() == ["co/ley/9999-2011/art/5"]
    cfg["aplazado"]["desde"] = "2012-01-01"  # llegado el día, la página ya manda
    assert "co/ley/9999-2011/art/4" in cambian()
