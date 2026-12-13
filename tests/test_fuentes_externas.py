"""Pruebas unitarias para segmentar_senado_co y descargar_senado_co (fuentes externas)."""

from __future__ import annotations

import json
from pathlib import Path

from iusgraph.fuentes_externas import descargar_senado_co, segmentar_senado_co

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
