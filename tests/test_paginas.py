"""Páginas del sitio: se generan completas en los dos idiomas y ningún enlace interno queda roto."""

import json
import re
from pathlib import Path

from iusgraph.compiler import compile_vault
from iusgraph.viewer import export_static_web, html_del_visor


def test_sitio_completo_en_dos_idiomas(tmp_path):
    compile_vault(Path("vault"), tmp_path)
    out = tmp_path / "web"
    export_static_web(tmp_path / "iusgraph.db", out)
    paginas = [p for p in out.rglob("index.html") if p.parent != out]
    assert len(paginas) == 11
    for p in paginas:
        h = p.read_text(encoding="utf-8")
        assert not re.search(r"\[\[|\]\]|@\w+@", h.replace('.mcpb', '')), p
        assert f'<html lang="{"en" if "en" in p.relative_to(out).parts else "es"}">' in h
        for ref in re.findall(r'(?:href|src)="([^"#:]+)(?:#[^"]*)?"', h):
            destino = (p.parent / ref).resolve()
            assert (destino / "index.html").is_file() if destino.is_dir() else destino.is_file(), (p, ref)
    mapa = json.loads((out / "mapa.json").read_text(encoding="utf-8"))
    assert sorted(k for t in mapa["temas"] for k in t[2]) == list(range(len(mapa["normas"])))  # cada norma, una vez
    for p in ("participa", "en/contribute"):  # a donde manda la IA cuando falta la clave de LeyChile
        assert '<details id="leychile">' in (out / p / "index.html").read_text(encoding="utf-8")
    assert "{{" not in (out / "agentes.md").read_text(encoding="utf-8")


def test_el_visor_local_no_enlaza_paginas_que_no_tiene():
    assert 'class="masPag"' not in html_del_visor()
    assert 'href="participa/"' in html_del_visor(con_paginas=True)
