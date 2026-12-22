"""Remisiones en leyes escritas en portugués e inglés."""

from __future__ import annotations

import pytest

from iusgraph import jurisdicciones
from iusgraph.intra import idiomas
from iusgraph.intra.extractor import extraer_relaciones


@pytest.fixture(autouse=True)
def _paises():
    base = {"tipos_dispositivo": {"CONSTITUCION": {"rango": 1, "id": "const", "nombre": "C"}, "LEY": {"rango": 2, "id": "ley", "nombre": "Lei"}}}
    jurisdicciones.registrar(jurisdicciones.desde_ficha({
        **base, "codigo": "br", "nombre": "Brasil", "idioma": "pt", "constitucion": "br/const/1988",
        "citas": [{"patron": r"^(?P<tipo>Lei)\s+(?:n[°º.]*\s*)?(?P<num>[\d.]+)(?:,?\s+de\s+[^,;.]*?(?P<anio>\d{4}))?\b",
                   "quitar_miles": True, "completar_anio": True, "tipos": {"Lei": "ley"}}]}))
    jurisdicciones.registrar(jurisdicciones.desde_ficha({**base, "codigo": "gb", "nombre": "Reino Unido", "idioma": "en"}))
    yield
    jurisdicciones.reiniciar()


def _rel(norma: str, textos: dict[str, str], otras: dict[str, dict[str, str]] | None = None, titulos: dict[str, str] | None = None):
    arts = [dict(id=f"{n}/art/{k.lower()}@1990-01-01", norma_id=n, jurisdiccion=n[:2], numero_articulo=k, titulo_articulo="", contenido_md=t,
                 vigente_desde="1990-01-01", vigente_hasta=None, orden_documento=i)
            for n, ts in {norma: textos, **(otras or {})}.items() for i, (k, t) in enumerate(ts.items())]
    r = extraer_relaciones(arts, normas=[dict(id=n, titulo=(titulos or {}).get(n, n), jurisdiccion=n[:2]) for n in {a["norma_id"] for a in arts}])
    def corto(i: str) -> str:
        return i.replace("/art/", "#").split("@")[0].removeprefix(norma)
    return sorted((corto(a["origen_id"]), corto(a["destino_id"]), a["tipo"]) for a in r["aristas"]), r["no_resueltas"]


def test_portugues_dentro_de_la_misma_ley():
    aristas, pend = _rel("br/ley/8078-1990", {
        "1": "Art. 1º Esta lei protege o consumidor.",
        "2": "Art. 2º Nos termos do art. 1º, inciso I, desta Lei, aplica-se a multa.",
        "3": "Art. 3º O disposto no artigo anterior aplica-se aos arts. 1º e 2º, salvo o previsto no § 1º do art. 5º-A.",
        "5-A": "Art. 5º-A. Não se aplica o art. 3º.",
    })
    assert aristas == [("#2", "#1", "REMITE_A"), ("#3", "#1", "REMITE_A"), ("#3", "#2", "REMITE_A"), ("#3", "#2", "REMITE_A"),
                       ("#5-a", "#3", "EXCEPCIONA"), ("#5-a", "#3", "EXCEPCIONA")] and not pend


def test_portugues_otras_leyes_y_lo_que_no_se_sabe():
    aristas, pend = _rel("br/ley/8078-1990", {
        "1": "Art. 1º Conforme o art. 13 da Lei nº 7.347, de 24 de julho de 1985.",
        "2": "Art. 2º Nos termos dos arts. 5º, inciso XXXII, e 170, inciso V, da Constituição Federal.",
        "3": "Art. 3º Observado o art. 1º, combinado com o art. 13 da Lei nº 7.347, de 24 de julho de 1985.",
        "4": "Art. 4º Aplica-se o art. 1º daquela lei e o art. 2º do Código Penal.",
    }, {"br/ley/7347-1985": {"1": "Art. 1º Texto.", "13": "Art. 13. Texto."}})
    assert aristas == [("#1", "br/ley/7347-1985#13", "REMITE_A"), ("#3", "br/ley/7347-1985#1", "REMITE_A"), ("#3", "br/ley/7347-1985#13", "REMITE_A")]
    assert {(p["norma_destino_id"], p["motivo"]) for p in pend} == {("br/const/1988", "norma_no_ingestada"), (None, "contenedor_indeterminado")}


def test_ingles_no_confunde_la_seccion_de_otra_ley():
    aristas, pend = _rel("gb/ley/42-1998", {
        "1": "In this Act rights are protected.",
        "2": "Subject to section 1(2) and sections 3 to 5, a person may apply under section 1 of the Companies Act 2006.",
        "3": "Section 9 of that Act applies. Article 8 is a Convention right.",
        "4": "This section does not apply to section 3 of this Act.",
        "5": "The preceding section applies.",
    }, {"gb/ley/46-2006": {"1": "Companies."}}, {"gb/ley/46-2006": "Companies Act 2006"})
    assert aristas == [("#2", "#1", "REMITE_A"), ("#2", "#3", "REMITE_A"), ("#2", "#4", "REMITE_A"), ("#2", "#5", "REMITE_A"),
                       ("#2", "gb/ley/46-2006#1", "REMITE_A"), ("#4", "#3", "EXCEPCIONA"), ("#5", "#4", "REMITE_A")]
    assert [p["motivo"] for p in pend] == ["contenedor_indeterminado"]


def test_rotulos_y_numeros():
    assert idiomas.numero_limpio("1.022") == "1022" and idiomas.numero_limpio("5º-A") == "5-A"
    assert idiomas.leer("Texto novo:\n\"Art. 15. Decorridos sessenta dias.", "pt", idiomas.PT.palabra) == []
    assert [c["numeros"] for c in idiomas.leer("nos termos do\nart. 81.", "pt", idiomas.PT.palabra)] == [["81"]]


def test_una_fuente_sin_historial_igual_se_conecta():
    a = dict(norma_id="gb/ley/1", jurisdiccion="gb", titulo_articulo="", vigente_hasta=None)
    r = extraer_relaciones([dict(a, id="gb/ley/1/art/10@2000-01-01", contenido_md="Declared under section 4.", vigente_desde="2000-01-01"),
                            dict(a, id="gb/ley/1/art/4@2026-01-01", contenido_md="Declaration.", vigente_desde="2026-01-01")])
    assert [x["destino_id"] for x in r["aristas"]] == ["gb/ley/1/art/4@2026-01-01"]
