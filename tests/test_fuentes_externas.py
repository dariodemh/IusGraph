"""Pruebas unitarias para segmentar_senado_co y descargar_senado_co (fuentes externas)."""

from __future__ import annotations

import json
from pathlib import Path

from iusgraph.fuentes_externas import (
    descargar_senado_co,
    descargar_url_oficial,
    segmentar_html_compilacion_co,
    segmentar_senado_co,
)

SAMPLE_SENADO_HTML = """
<html><body>
<p>LIBRO TERCERO</p>
<p>DE LOS BIENES MERCANTILES</p>
<p>TÍTULO III.</p>
<p>DE LOS TÍTULOS VALORES</p>
<p>CAPÍTULO I.</p>
<p>GENERALIDADES</p>
<p>ARTÍCULO 618. ARTICULO FUERA DE RANGO. Texto previo.</p>
<p>ARTÍCULO 619. DEFINICIÓN Y CLASIFICACIÓN DE LOS TÍTULOS VALORES. Los títulos-valores son documentos necesarios para legitimar el ejercicio del derecho literal y autónomo que en ellos se incorpora.</p>
<p>ARTÍCULO 620. VALIDEZ IMPLÍCITA DE LOS TÍTULOS VALORES. &lt;Artículo modificado por la Ley 1231 de 2008&gt; Los documentos y los actos a que se refiere este Título sólo producirán los efectos en él previstos cuando contengan las menciones y llenen los requisitos que la ley señale.</p>
<p>CAPÍTULO II.</p>
<p>TÍTULOS NOMINATIVOS</p>
<p>ARTÍCULO 648. CARACTERÍSTICAS DE LOS TÍTULOS NOMINATIVOS. El título-valor será nominativo cuando en él o en la norma que rige su creación se exija la inscripción del tenedor.</p>
<p>ARTÍCULO 649. DEROGADO. &lt;Artículo derogado por el artículo 5 de la Ley 999 de 2020&gt; Texto derogado.</p>
<p>ARTÍCULO 822. APLICACIÓN DEL DERECHO CIVIL. Los principios que gobiernan la formación de los actos.</p>
</body></html>
"""


def test_segmentar_senado_co_estructura_y_rango() -> None:
    arts = segmentar_senado_co(SAMPLE_SENADO_HTML, art_desde=619, art_hasta=821)
    assert [a["numero"] for a in arts] == ["619", "620", "648", "649"]
    assert [a["orden_documento"] for a in arts] == [1, 2, 3, 4]

    a619 = arts[0]
    assert a619["estado"] == "VIGENTE"
    assert a619["titulo"] == "Definición y clasificación de los títulos valores"
    assert [n["nivel"] for n in a619["ruta_estructural"]] == ["libro", "titulo", "capitulo"]
    assert a619["ruta_estructural"][1]["rotulo"] == "DE LOS TÍTULOS VALORES"
    assert a619["ruta_estructural"][2]["rotulo"] == "GENERALIDADES"

    a620 = arts[1]
    assert a620["modificado"] is True
    assert "<" not in a620["texto"]
    assert len(a620["notas"]) == 1

    a648 = arts[2]
    assert [n["nivel"] for n in a648["ruta_estructural"]] == ["libro", "titulo", "capitulo"]
    assert a648["ruta_estructural"][2]["id"] == "ii"
    assert a648["ruta_estructural"][2]["rotulo"] == "TÍTULOS NOMINATIVOS"

    a649 = arts[3]
    assert a649["estado"] == "DEROGADO"


def test_descargar_senado_co_usa_cache_manifiesto(tmp_path: Path) -> None:
    p1 = tmp_path / "co-ley_demo.html"
    p2 = tmp_path / "co-ley_demo_pr001.html"
    p1.write_text("x" * 2000, encoding="latin-1")
    p2.write_text("y" * 2000, encoding="latin-1")
    (tmp_path / "co-ley_demo.pages.json").write_text(
        json.dumps([p1.name, p2.name]),
        encoding="utf-8",
    )
    paths = descargar_senado_co("ley_demo", tmp_path)
    assert paths == [p1, p2]


SAMPLE_COMPILACION_CO_HTML = """
<html><body>
<p>PARTE 2</p>
<p>ENTIDADES SUJETAS A INSPECCIÓN Y VIGILANCIA</p>
<p>LIBRO 17</p>
<p>Libro, modificado por el Art. 1 del Decreto 1692 de 2020</p>
<p>NORMAS APLICABLES A LOS SISTEMAS DE PAGO DE BAJO VALOR</p>
<p>TÍTULO 1</p>
<p>DEFINICIONES</p>
<p>ARTÍCULO 2.17.1.1.1. Definiciones. Para efectos del presente Libro se entiende por agregador el proveedor de servicios de pago.</p>
<p>(Inciso modificado por el Art. 1 del Decreto 1692 de 2020)</p>
<p>LIBRO 35</p>
<p>NORMAS COMUNES</p>
<p>“TÍTULO 8</p>
<p>(Título adicionado por el Decreto 1297 de 2022)</p>
<p>SISTEMA DE FINANZAS ABIERTAS</p>
<p>CAPÍTULO 1</p>
<p>Disposiciones Generales</p>
<p>Artículo 2.35.8.1.1. Objeto. Las disposiciones que integran el presente Título regulan las finanzas abiertas.</p>
<p>ARTÍCULO 2.35.1.1.1. Fuera de prefijo. No debe incluirse.</p>
</body></html>
"""


def test_segmentar_html_compilacion_co_prefijos_y_estructura() -> None:
    arts = segmentar_html_compilacion_co(
        SAMPLE_COMPILACION_CO_HTML,
        prefijos_art=["2.17.", "2.35.8."],
    )
    assert [a["numero"] for a in arts] == ["2.17.1.1.1", "2.35.8.1.1"]
    assert [a["slug"] for a in arts] == ["2-17-1-1-1", "2-35-8-1-1"]

    a1 = arts[0]
    assert a1["titulo"] == "Definiciones"
    assert a1["modificado"] is True
    assert a1["ruta_estructural"][1]["rotulo"] == "NORMAS APLICABLES A LOS SISTEMAS DE PAGO DE BAJO VALOR"

    a2 = arts[1]
    assert a2["titulo"] == "Objeto"
    assert [n["nivel"] for n in a2["ruta_estructural"]] == ["parte", "libro", "titulo", "capitulo"]
    assert a2["ruta_estructural"][2]["id"] == "8"
    assert a2["ruta_estructural"][2]["rotulo"] == "SISTEMA DE FINANZAS ABIERTAS"


def test_descargar_url_oficial_reusa_cache(tmp_path: Path) -> None:
    destino = tmp_path / "cached.html"
    destino.write_text("x" * 2000, encoding="utf-8")
    res = descargar_url_oficial("https://example.invalid/no-network", destino)
    assert res == destino


def test_segmentar_senado_co_encabezado_sin_ancla() -> None:
    """El artículo siguiente que la fuente dejó sin ancla es otro artículo, no texto del anterior."""
    raw = (
        '<p><a class="bookmarkaj" name="2.30.1.1.2">ART&Iacute;CULO 2.30.1.1.2 PERSONAS AUTORIZADAS.</a></p><p>Texto uno.</p>'
        '<p><span class="b_aj">Art&iacute;culo 2.30.1.1.3. Idoneidad de administradores. </span>Texto dos.</p>'
        '<p><span class="b_aj">Art&iacute;culo 9.1.1.1.1. Citado. </span>Texto tres.</p>'
    )
    arts = segmentar_senado_co(raw)
    assert [a["numero"] for a in arts] == ["2.30.1.1.2", "2.30.1.1.3"]
    assert arts[1]["titulo"] == "Idoneidad de administradores"
    assert "Texto dos" in arts[1]["texto"] and "Texto tres" in arts[1]["texto"]


def test_exequible_salvo_lo_que_quito_otra_sentencia() -> None:
    from iusgraph.fuentes_externas import _sentencia_co

    salvo = "Artículo declarado EXEQUIBLE mediante Sentencia C-029-18 de 2 de mayo de 2018, salvo la expresión declarada INEXEQUIBLE en la C-285-16"
    assert _sentencia_co(salvo) is None
    dia, que = _sentencia_co("Aparte tachado declarado INEXEQUIBLE por la Corte Constitucional mediante Sentencia C-285-16 de 1 de junio de 2016")
    assert dia.isoformat() == "2016-06-01" and "C-285-16" in que


def _ley_con_plazo(tmp_path: Path, regla: dict) -> dict:
    from datetime import date

    from iusgraph.regenerar import leer

    (tmp_path / "ley_1708_2014.html").write_text("""<html><body>
<p><a class="bookmarkaj" name="21">ARTÍCULO 21. INTEMPORALIDAD.</a> La acción de extinción de dominio es imprescriptible.</p>
<p>PARÁGRAFO. &lt;Parágrafo INEXEQUIBLE, con efectos diferidos hasta el 20 de junio de 2025&gt; Las medidas cautelares son nulas.</p>
<p><a class="bookmarkaj" name="22">ARTÍCULO 22. VIGENCIA.</a> Esta ley rige a partir de su promulgación.</p>
</body></html>""", encoding="cp1252")
    cfg = {"paginas": "ley_1708_2014", "rige": date(2014, 7, 20), "cita": "Esta ley rige a partir de su promulgación", **regla}
    return {a["numero"]: a for a in leer(cfg, tmp_path)}["21"]


def test_lo_anulado_con_plazo_no_sigue_en_silencio(tmp_path: Path) -> None:
    from datetime import date

    a = _ley_con_plazo(tmp_path, {})
    assert a["requiere_cotejo"] and "efectos aplazados" in a["nota_vigencia"] and "20 de junio de 2025" in a["nota_vigencia"]
    cita = "Parágrafo INEXEQUIBLE, con efectos diferidos hasta el 20 de junio de 2025"
    b = _ley_con_plazo(tmp_path, {"por_numero": {"21": {"sin": "PARÁGRAFO.", "rige": date(2025, 6, 21), "cita": cita}}})
    assert b["texto"] == "La acción de extinción de dominio es imprescriptible." and b["desde"] == date(2025, 6, 21) and not b["requiere_cotejo"]
