"""Segmentación de fuentes oficiales no-SPIJ: Secretaría del Senado (Colombia), BCN LeyChile y CAN (texto plano).

Mismo principio que ``consolidacion``: el texto normativo nunca se reescribe; las anotaciones del compilador
(``<Artículo modificado por …>``, ``Notas de Vigencia``, marcas ``[ … ] 2`` de exequibilidad condicionada) se
separan en ``notas`` y nunca se mezclan con el texto.
"""

from __future__ import annotations

import html as _html
import re
from typing import Any

from .consolidacion import slug_numero

_ETIQUETAS_SENADO = re.compile(
    r"^(?:Jurisprudencia Vigencia|Notas de Vigencia|Legislaci[óo]n Anterior|Concordancias|Notas del Editor|"
    r"Doctrina Concordante|Jurisprudencia Concordante|Notas de Vigencia Legislaci[óo]n Anterior)\s*$",
    re.IGNORECASE,
)
_HEAD_SENADO = re.compile(r"^ART[IÍ]CULO\s+(\d+[A-Z]?)\s*[oº°]?\s*\.\s*(.*)$")
_HEAD_PLANO = re.compile(
    r"^Art[íi]culo\s+(\d+|[úu]nico)\s*[°ºo]?\s*(bis|ter|qu[aá]ter)?\s*[.\-–—]+\s*(.*)$", re.IGNORECASE
)


def _html_a_lineas(raw: str) -> list[str]:
    t = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", raw)
    t = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</h\d>|</li>|</tr>", "\n", t)
    t = re.sub(r"<[^>]+>", " ", t)
    t = _html.unescape(t).replace(" ", " ")
    return [re.sub(r"[ \t]+", " ", ln).strip() for ln in t.splitlines()]


def _titulo_mayusculas(resto: str) -> tuple[str, str]:
    """'OBJETO. La presente ley…' → ('Objeto', 'La presente ley…')."""
    m = re.match(r"^([A-ZÁÉÍÓÚÑÜ0-9 ,;:\-()/]{3,160}?)\.\s+(.*)$", resto)
    if m and sum(c.isalpha() for c in m.group(1)) >= 3:
        t = m.group(1).strip()
        return t[:1] + t[1:].lower(), m.group(2)
    return "", resto


def segmentar_senado_co(raw_html: str | list[str]) -> list[dict[str, Any]]:
    """Ley/decreto colombiano desde secretariasenado.gov.co (texto vigente con anotaciones del editor).

    Las normas largas vienen paginadas (``…_pr001.html``): pasar la lista de páginas en orden.
    """
    paginas = [raw_html] if isinstance(raw_html, str) else raw_html
    lineas = [ln for pg in paginas for ln in _html_a_lineas(pg)]
    arts: list[dict[str, Any]] = []
    actual: dict[str, Any] | None = None
    for ln in lineas:
        if not ln:
            if actual and actual["lineas"] and actual["lineas"][-1] != "":
                actual["lineas"].append("")
            continue
        m = _HEAD_SENADO.match(ln)
        if m:
            if actual:
                arts.append(actual)
            titulo, resto = _titulo_mayusculas(m.group(2))
            actual = {"numero": m.group(1), "titulo": titulo, "lineas": [resto] if resto else []}
            continue
        if actual is None:
            continue
        if re.match(r"^(?:CAP[IÍ]TULO|T[IÍ]TULO|LIBRO|PARTE)\b", ln) or _ETIQUETAS_SENADO.match(ln):
            continue
        if re.search(r"Avance Jur[íi]dico|Casa Editorial|ISSN\b|617-0729|normas de uso de la informaci", ln):
            if actual:
                arts.append(actual)
            actual = None
            continue
        if re.match(r"^(?:EL PRESIDENTE|Dada en|Publ[íi]quese|El Presidente del)", ln):
            arts.append(actual)
            actual = None
            continue
        actual["lineas"].append(ln)
    if actual:
        arts.append(actual)

    out: list[dict[str, Any]] = []
    vistos: set[str] = set()
    for a in arts:
        texto = "\n".join(a["lineas"]).strip()
        notas = [n.strip() for n in re.findall(r"<([^<>]{3,600})>", texto)]
        derogado = any(re.match(r"^(?:Art[íi]culo|Inciso)?\s*derogad", n, re.IGNORECASE) and "rt" in n[:3] for n in notas) or any(
            re.match(r"^Art[íi]culo derogado", n, re.IGNORECASE) for n in notas
        )
        modificado = any(re.search(r"modificad|adicionad|sustituid", n, re.IGNORECASE) for n in notas)
        texto = re.sub(r"<[^<>]{3,600}>", " ", texto)
        texto = re.sub(r"\[\s*([^\[\]]+?)\s*\]\s*(?:\d+(?:\s*(?:y|,)\s*\d+)*\b)?", r"\1 ", texto)
        texto = re.sub(r" +([,.;:])", r"\1", texto)
        texto = re.sub(r"[ \t]+", " ", texto)
        texto = re.sub(r"\n\s*\n+", "\n\n", texto).strip()
        slug = slug_numero(a["numero"])
        if slug in vistos or not texto:
            continue
        vistos.add(slug)
        out.append(
            {
                "numero": a["numero"],
                "slug": slug,
                "titulo": a["titulo"],
                "texto": texto,
                "estado": "DEROGADO" if derogado else "VIGENTE",
                "modificado": modificado,
                "notas": notas,
            }
        )
    return out


_HEAD_ORDINAL = re.compile(
    r"^(PRIMERA|SEGUNDA|TERCERA|CUARTA|QUINTA|SEXTA|S[EÉ]PTIMA|SETIMA|OCTAVA|NOVENA|D[EÉ]CIMA)\s*\.?\s*[-–—]\s*(.*)$"
)


def segmentar_texto_plano(
    texto: str, marcador_inicio: str | None = None, marcador_transitorias: str | None = None
) -> list[dict[str, Any]]:
    """Texto plano con encabezados 'Artículo N°.-' (BCN LeyChile, Gaceta CAN)."""
    lineas = [re.sub(r"[ \t]+", " ", ln.replace(" ", " ")).strip() for ln in texto.splitlines()]
    if marcador_inicio:
        rx = re.compile(marcador_inicio, re.IGNORECASE)
        k = next((i for i, ln in enumerate(lineas) if rx.search(ln)), 0)
        lineas = lineas[k:]
    trans_rx = re.compile(marcador_transitorias, re.IGNORECASE) if marcador_transitorias else None
    en_trans = False
    arts: list[dict[str, Any]] = []
    actual: dict[str, Any] | None = None
    for ln in lineas:
        if trans_rx and trans_rx.search(ln):
            en_trans = True
            if actual:
                arts.append(actual)
                actual = None
            continue
        mo = _HEAD_ORDINAL.match(ln) if en_trans else None
        if mo:  # Disposiciones sin número de artículo: "PRIMERA.- …" (Decisiones andinas)
            if actual:
                arts.append(actual)
            actual = {"numero": f"{mo.group(1).capitalize()} transitoria", "titulo": "", "lineas": [mo.group(2)] if mo.group(2) else []}
            continue
        m = _HEAD_PLANO.match(ln)
        if m:
            if actual:
                arts.append(actual)
            num = m.group(1) + (f" {m.group(2).lower()}" if m.group(2) else "")
            actual = {"numero": (f"{num} transitorio" if en_trans else num), "titulo": "", "lineas": [m.group(3)] if m.group(3) else []}
            continue
        if actual is None:
            continue
        if re.match(r"^(?:CAP[IÍ]TULO|T[IÍ]TULO|DISPOSICI[OÓ]N(?:ES)?\b|DEFINICIONES$|P[áa]rrafo\s+\d)", ln) and len(ln) < 90 and ln.upper() == ln:
            continue
        if re.match(r"^(?:Dada en|An[óo]tese|T[óo]mese raz[óo]n)", ln):
            arts.append(actual)
            actual = None
            continue
        actual["lineas"].append(ln)
    if actual:
        arts.append(actual)
    out = []
    for a in arts:
        texto_a = "\n".join(a["lineas"]).strip()
        derogado = bool(re.match(r"^Derogad[oa]\.?$", texto_a, re.IGNORECASE))
        out.append(
            {
                "numero": a["numero"],
                "slug": slug_numero(a["numero"]),
                "titulo": a["titulo"],
                "texto": texto_a,
                "estado": "DEROGADO" if derogado else "VIGENTE",
                "modificado": False,
                "notas": [],
            }
        )
    return out
