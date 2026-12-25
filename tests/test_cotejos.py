"""Un artículo comparado con la fuente pierde el aviso «por comprobar» mientras su texto no cambie."""

import json

from iusgraph.models import hash_contenido
from iusgraph.parser import load_vault

FICHA = """---
entity_type: articulo
id: pe/ley/1/art/1@2000-01-01
norma_id: pe/ley/1
numero_articulo: '1'
vigente_desde: '2000-01-01'
estado: VIGENTE
requiere_cotejo: true
---

{texto}
"""


def test_el_cotejo_vale_solo_para_el_texto_comparado(tmp_path):
    texto = "Artículo 1.- El plazo es de diez días."
    (tmp_path / "a.md").write_text(FICHA.format(texto=texto), encoding="utf-8")
    assert load_vault(tmp_path).articulos[0]["requiere_cotejo"]
    (tmp_path / "cotejos.jsonl").write_text(json.dumps({"id": "pe/ley/1/art/1@2000-01-01", "huella": hash_contenido(texto), "fecha": "2026-12-24"}) + "\n", encoding="utf-8")
    a = load_vault(tmp_path).articulos[0]
    assert "requiere_cotejo" not in a and a["cotejado"] == "2026-12-24"
    (tmp_path / "a.md").write_text(FICHA.format(texto=texto.replace("diez", "veinte")), encoding="utf-8")
    assert load_vault(tmp_path).articulos[0]["requiere_cotejo"]
