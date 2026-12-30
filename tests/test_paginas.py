"""Páginas del sitio: se generan completas en los dos idiomas y ningún enlace interno queda roto."""

import json
import re
from pathlib import Path

from iusgraph.compiler import compile_vault
from iusgraph.traducciones import huella, traducir_wiki
from iusgraph.viewer import export_static_web, html_del_visor


def test_sitio_completo_en_dos_idiomas(tmp_path):
    compile_vault(Path("vault"), tmp_path)
    out = tmp_path / "web"
    export_static_web(tmp_path / "iusgraph.db", out)
    paginas = list(out.rglob("index.html"))
    con_idioma = [p for p in paginas if p.relative_to(out).parts[0] in ("es", "en")]
    assert len(con_idioma) == 14  # siete páginas, cada una en los dos idiomas
    assert len(paginas) == 21  # y la entrada, más las seis direcciones de antes
    for p in paginas:
        h = p.read_text(encoding="utf-8")
        assert not re.search(r"@\w+@|[‹›¦]|__[A-Z_]+__", h), p
        if p.parent.name not in ("buscar", "search"):  # el visor lleva `[[` en sus expresiones regulares
            assert not re.search(r"\[\[|\]\]", h), p
        if p in con_idioma:
            assert f'<html lang="{p.relative_to(out).parts[0]}"' in h and "localStorage.setItem('idioma'," in h, p
        for ref in re.findall(r'(?:href|src)="([^"#:$]+)(?:#[^"]*)?"', h):
            destino = (p.parent / ref).resolve()
            assert (destino / "index.html").is_file() if destino.is_dir() else destino.is_file(), (p, ref)
    mapa = json.loads((out / "mapa.json").read_text(encoding="utf-8"))
    assert sorted(k for t in mapa["temas"] for k in t[2]) == list(range(len(mapa["normas"])))  # cada norma, una vez
    for p in ("es/participa", "en/contribute"):  # a donde manda la IA cuando falta la clave de LeyChile
        assert '<details id="leychile">' in (out / p / "index.html").read_text(encoding="utf-8")
    for p in ("es/participa/agentes", "en/contribute/agents"):
        h = (out / p / "index.html").read_text(encoding="utf-8")
        assert all(f'data-cuenta="{k}"' in h for k in ("libres", "en_curso", "por_decidir", "terminadas"))
    assert "{{" not in (out / "agentes.md").read_text(encoding="utf-8")


def test_el_visor_local_no_enlaza_paginas_que_no_tiene():
    assert 'class="masPag"' not in html_del_visor() and "RAIZ='./'" in html_del_visor()
    assert 'href="../../es/participa/"' in html_del_visor(con_paginas=True)
    en = html_del_visor(con_paginas=True, en=True)
    assert 'href="../../en/contribute/"' in en and "RAIZ='../../',DOCS='en/'" in en


def test_el_inicio_explica_y_los_enlaces_de_antes_llegan_al_buscador(tmp_path):
    compile_vault(Path("vault"), tmp_path)
    out = tmp_path / "web"
    export_static_web(tmp_path / "iusgraph.db", out)
    for raiz, buscar in (("es/", "../es/buscar/"), ("en/", "../en/search/")):
        h = (out / raiz / "index.html").read_text(encoding="utf-8")
        assert "edificio.svg" in h and f"location.replace('{buscar}'+location.hash)" in h
        assert f'href="{buscar}#x=antinomia%2Fltv-49-vs-cpdc-50-d"' in h
    # Lo traducido llega al buscador en inglés, y el original queda como estaba
    es, en = (json.loads((out / p / "wiki" / "pagare-pe.json").read_text(encoding="utf-8")) for p in ("", "en"))
    assert es["titulo"] == "Pagaré (Perú)" and "traduccion" not in es
    assert en["titulo"] == "Promissory note (Peru)" and len(en["subcapitulos"]) == len(es["subcapitulos"])
    assert set(json.loads((out / "en" / "textos.json").read_text(encoding="utf-8"))["materias"]) == {m["id"] for m in json.loads((out / "index.json").read_text(encoding="utf-8"))["materias"]}


def test_la_entrada_y_las_direcciones_de_antes(tmp_path):
    compile_vault(Path("vault"), tmp_path)
    out = tmp_path / "web"
    export_static_web(tmp_path / "iusgraph.db", out)
    entrada = (out / "index.html").read_text(encoding="utf-8")
    assert "navigator.languages" in entrada and "localStorage.getItem('idioma')" in entrada
    assert 'hreflang="x-default" href="https://iusgraph.dariomorales.com/"' in entrada and 'href="es/"' in entrada and 'href="en/"' in entrada
    for vieja, nueva in (("buscar", "../es/buscar/"), ("participa", "../es/participa/"), ("participa/agentes", "../../es/participa/agentes/")):
        assert f"location.replace('{nueva}'+location.search+location.hash)" in (out / vieja / "index.html").read_text(encoding="utf-8")
    assert (out / "agentes.md").is_file()  # la orden que ya tienen los agentes


def test_una_traduccion_avisa_si_falta_o_quedo_atras():
    pagina = {"slug": "x", "titulo": "Equis", "contenido_md": "## Uno\ntexto", "subcapitulos": [{"id": "a", "titulo": "Uno"}], "wikis_relacionadas": [], "enlazada_desde": []}
    t = {"titulo": "Ex", "contenido_md": "## One\ntext", "origen": huella("<!-- nota -->## Uno\n\n texto")}
    hecha = traducir_wiki(pagina, {"wiki": {"x": t}})
    assert hecha["traduccion"] == "" and hecha["subcapitulos"][0]["titulo"] == "One"
    assert traducir_wiki(pagina | {"contenido_md": "## Uno\notro texto"}, {"wiki": {"x": t}})["traduccion"] == "atrasada"
    falta = traducir_wiki(pagina, {})
    assert falta["traduccion"] == "falta" and falta["titulo"] == "Equis"
