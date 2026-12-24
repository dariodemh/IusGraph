"""Pasa a texto simple las páginas guardadas de una fuente oficial, sin interpretar nada (no usa el lector de IusGraph).

    python scripts/fuente_a_texto.py pagina.html [pagina2.html …] -o salida.txt

Un párrafo por renglón. Lo tachado queda entre ~~ ~~ y las notas que la Secretaría del Senado de Colombia muestra al abrir
una pestaña se escriben en su sitio como [NOTA …]. Sirve para que quien revisa compare con la fuente y no con nuestra lectura.
"""

from __future__ import annotations

import argparse
import html
import re
from pathlib import Path


def _decodificar(raw: bytes) -> str:
    try:
        return raw.decode("utf-8")  # el SPIJ declara otra codificación, pero entrega UTF-8
    except UnicodeDecodeError:
        return raw.decode("cp1252", "replace")


def _renglones(t: str) -> list[str]:
    t = re.sub(r"(?is)<(script|style)\b.*?</\1>|<!--.*?-->", " ", t)
    t = re.sub(r"(?i)</?(?:s|strike|del)(?=[\s>])[^>]*>", "~~", t)
    t = re.sub(r"(?i)<br\s*/?>|</(?:p|div|h\d|li|tr|table|texto|tituloparte|nombreparte)\s*>", "\n", t)
    t = re.sub(r"(?i)</?(?:a|span|u|i|b|strong|em|font|sup|sub)\b[^>]*>", "", t)
    t = html.unescape(re.sub(r"<[^>]+>", " ", t)).replace("\xa0", " ")
    return [x for ln in t.splitlines() if (x := re.sub(r"\s+", " ", ln).strip()) and x != "~~~~"]


def _pestanas(pagina: Path, texto: str) -> dict[str, str]:
    """El texto de cada pestaña de la Secretaría del Senado: vive en el js que acompaña a la página."""
    out: dict[str, str] = {}
    for src in re.findall(r'src="(js/[\w.\-]+\.js)"', texto):
        js = pagina.parent / src
        if js.is_file() and not src.endswith("busqueda.js"):
            for m in re.finditer(r'(?s)function insRow(\d+)\(\).*?description\[0\] = "((?:[^"\\]|\\.)*)"', _decodificar(js.read_bytes())):
                out[m[1]] = " | ".join(_renglones(re.sub(r"\\(.)", r"\1", m[2])))
    return out


def a_texto(pagina: Path) -> list[str]:
    t = _decodificar(pagina.read_bytes())
    pest = _pestanas(pagina, t)
    t = re.sub(r"javascript:insRow(\d+)\(\)\"[^>]*>(.*?)</a>",
               lambda m: f'">[NOTA {m[2]}: {html.escape(pest.get(m[1], ""), quote=False)}]</a>', t, flags=re.I | re.S)
    if pagina.suffix == ".xml":  # LeyChile: la fecha y el estado de cada artículo son atributos
        t = re.sub(r"<EstructuraFuncional ([^>]*)>",
                   lambda m: "\n#### " + " ".join(re.findall(r'(?:tipoParte|fechaVersion|derogado|transitorio)="[^"]*"', m[1])) + "\n", t)
        # BOE: cada bloque trae todas sus redacciones, cada una con la ley que la hizo y sus fechas
        t = re.sub(r"<bloque ([^>]*)>", lambda m: "\n==== " + m[1].replace('"', "'") + "\n", t)
        t = re.sub(r"<version ([^>]*)>", lambda m: "\n#### " + m[1].replace('"', "'") + "\n", t)
    return _renglones(t)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("paginas", type=Path, nargs="+")
    ap.add_argument("-o", "--salida", type=Path, required=True)
    a = ap.parse_args()
    lineas = [x for p in a.paginas for x in [f"======== {p.name}", *a_texto(p)]]
    a.salida.parent.mkdir(parents=True, exist_ok=True)
    a.salida.write_text("\n".join(lineas) + "\n", encoding="utf-8")
    print(f"{a.salida}: {len(lineas)} renglones")


if __name__ == "__main__":
    main()
