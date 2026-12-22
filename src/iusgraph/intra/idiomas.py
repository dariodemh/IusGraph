"""Remisiones en textos en portugués e inglés.

El español tiene su lector completo en `extractor`. Aquí va lo que cambia de un idioma a otro: cómo se escribe "artículo 5
de esta ley" y qué palabras dicen si remite, integra o exceptúa. La regla es la misma: si no se sabe de qué norma habla,
queda como pendiente; nunca se adivina.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

Marcador = tuple[re.Pattern[str], str, str, "str | None", "str | None", bool, str]


def _m(patron: str, tipo: str, ancla: str, fuerza: str | None, regla: str) -> Marcador:
    return (re.compile(patron, re.IGNORECASE), tipo, ancla, fuerza, None, False, regla)


@dataclass(frozen=True)
class Idioma:
    palabra: str  # cómo se rotula un artículo en la propia norma, si la ficha no lo dice
    palabras: str  # todas las formas de citar uno
    numero: str
    subdivisiones: str
    despues: str  # subdivisiones que siguen al número: "(1)(a)", ", § 2º, inciso I"
    separador: str
    rango: str
    propia: str  # lo que sigue cuando es de la misma norma
    otra: str  # norma ya nombrada antes ("that Act"): no se sabe cuál sin leer el contexto
    constitucion: str
    enlace: str  # la palabra que une con otra norma ("of the", "da")
    norma: str  # palabras con que empieza el nombre de una norma
    vecino: str
    adelante: str
    lexico: tuple[Marcador, ...]


EN = Idioma(
    palabra=r"sections?|ss?\.",
    palabras=r"sections?|articles?|regulations?|rules?|ss?\.",
    numero=r"\d+[A-Z]{0,3}",
    subdivisiones=r"subsections?|paragraphs?|subparagraphs?|points?",
    despues=r"(?:\s*\([0-9]{1,3}[A-Z]{0,2}\)|\s*\([a-z]{1,4}\))+(?:\s*(?:,|and|or|to)\s*(?:\([0-9]{1,3}[A-Z]{0,2}\)|\([a-z]{1,4}\))+)*",
    separador=r"\s*(?:,\s*(?:and|or)?|\band\b|\bor\b|\bto\b)\s*",
    rango=r"\bto\b",
    propia=r"\s*,?\s*(?:(?:above|below)\b|(?:of|in)\s+(?:this|the\s+present)\s+(?:Act|Law|Code|Order|Regulations?|Rules|Directive|Statute|Constitution|Decree|Part|Chapter|Schedule|Title)\b)",
    otra=r"\s*,?\s*of\s+(?:that|those|the\s+said|such|its|each|either)\b",
    constitucion=r"\s*,?\s*of\s+the\s+Constitution\b",
    enlace=r"\s*,?\s*of\s+(?:the\s+)?(?=\S)",
    norma=r"(?:\d{4}\s+Act|[A-Z][\w'()-]*)",
    vecino=r"\b(?:the\s+)?(?P<dir>preceding|previous|following|next)\s+(?:section|article)\b",
    adelante=r"following|next",
    lexico=(
        _m(r"\bwithout\s+prejudice\s+to\b", "REMITE_A", "origen", "referencial", "R-LEX-SINPERJ"),
        _m(r"\bexcept\s+(?:as|where|in\s+(?:the\s+)?cases?|to\s+the\s+extent)\b[^.;]{0,60}$|\bunless\s+otherwise\s+provided\s+(?:in|by)\b", "EXCEPCIONA", "destino", None, "R-LEX-SALVO"),
        _m(r"\bnotwithstanding\b|\b(?:does|do|shall|will)\s+not\s+apply\s+(?:to|in)\b|\bdisregarding\b", "EXCEPCIONA", "origen", None, "R-LEX-EXCEPT"),
        _m(r"\bsubject\s+to\b|\bin\s+accordance\s+with\b|\bpursuant\s+to\b|\bby\s+virtue\s+of\b|\bfor\s+the\s+purposes?\s+of\b|\bwithin\s+the\s+meaning\s+of\b|"
           r"\bas\s+defined\s+(?:in|by)\b|\bunder\b|\bappl(?:y|ies)\b", "REMITE_A", "origen", "integradora", "R-LEX-INTEG"),
        _m(r"\b(?:referred\s+to|specified|mentioned|described|set\s+out|provided(?:\s+for)?|laid\s+down|contained|listed|prescribed|imposed|conferred)\s+(?:in|by|under)\b",
           "REMITE_A", "origen", "referencial", "R-LEX-REF"),
    ),
)

_PT_SUB = (r"(?:caput|incisos?\s+[IVXLC]+(?:\s*(?:,|e|a|ou)\s*[IVXLC]+)*|§§?\s*\d+[º°o]?(?:\s*(?:,|e|a|ou)\s*\d+[º°o]?)*|par[áa]grafo\s+[úu]nico|"
           r"al[íi]neas?\s+[\"“'‘]?[a-z][\"”'’)]?(?:\s*(?:,|e|a|ou)\s*[\"“'‘]?[a-z][\"”'’)]?(?!\w))*|n[.º°]*\s*\d+(?!\.?\d)|n[úu]meros?\s+\d+)")
_PT_NORMA = (r"(?:Lei|C[óo]digo|Decreto|Regulamento|Medida\s+Provis[óo]ria|Estatuto|Consolida[çc][ãa]o|Resolu[çc][ãa]o|Portaria|Emenda|Tratado|Regimento|"
             r"Ato|Instru[çc][ãa]o|Conven[çc][ãa]o|Diretiva|(?-i:[A-Z]{2,}\b))")
PT = Idioma(
    palabra=r"artigos?|arts?\.",
    palabras=r"artigos?|arts?\.",
    numero=r"(?:\d{1,3}(?:\.\d{3})+|\d+)(?:\s*[º°])?(?:-[A-Z]{1,2}\b)?",
    subdivisiones=r"incisos?|par[áa]grafos?|al[íi]neas?|§§?",
    despues=rf"(?:\s*,?\s*(?:e\s+)?{_PT_SUB})+",
    separador=r"\s*(?:,\s*(?:e|ou)?|\be\b|\bou\b|\ba\b|\bao\b)\s*",
    rango=r"\bao?\b",
    propia=r"\s*,?\s*(?:dest[ea]s?|d[ao]\s+presente|nest[ea])\b",
    otra=r"\s*,?\s*(?:daquel[ea]s?|dess[ea]s?|d[ao]s?\s+(?:mesm[ao]|referid[ao]|citad[ao]|mencionad[ao]|respectiv[ao])s?|de\s+(?:suas?|seus?|outr[ao]s?))\b",
    constitucion=r"\s*,?\s*da\s+Constitui[çc][ãa]o\b",
    enlace=r"\s*,?\s*(?:d[aeo]s?|ao?)\s+(?=\S)",
    norma=_PT_NORMA,
    vecino=r"\bartigo\s+(?P<dir>anterior|precedente|antecedente|seguinte|subsequente)\b",
    adelante=r"seguinte|subsequente",
    lexico=(
        _m(r"\bsem\s+preju[íi]zo\s+d", "REMITE_A", "origen", "referencial", "R-LEX-SINPERJ"),
        _m(r"\b(?:salvo|exceto|excetuad[oa]s?|ressalvad[oa]s?|[àa]\s+exce[çc][ãa]o\s+d[aeo]s?)\b[^.;]{0,50}$", "EXCEPCIONA", "destino", None, "R-LEX-SALVO"),
        _m(r"\bn[ãa]o\s+se\s+aplicam?\b|\bn[ãa]o\s+se\s+aplicar[ãa]o?\b|\bn[ãa]o\s+se\s+aplicando\b|\bn[ãa]o\s+obstante\b", "EXCEPCIONA", "origen", None, "R-LEX-EXCEPT"),
        _m(r"\bnos\s+termos\s+d|\bna\s+forma\s+d|\bde\s+acordo\s+com\b|\bconforme\b|\bem\s+conformidade\s+com\b|\bobservad[oa]s?\b|\bpara\s+(?:os\s+)?(?:efeitos|fins)\s+d|"
           r"\baplicam?-se\b|\bsegundo\b|\bcom\s+base\s+n", "REMITE_A", "origen", "integradora", "R-LEX-INTEG"),
        _m(r"\ba\s+que\s+se\s+referem?\b|\bde\s+que\s+tratam?\b|\b(?:referid|previst|estabelecid|mencionad|dispost|indicad|elencad|definid|constantes?)[oa]?s?\s+(?:n[oa]s?|d[oa]s?|em)\b",
           "REMITE_A", "origen", "referencial", "R-LEX-REF"),
    ),
)

IDIOMAS: dict[str, Idioma] = {"en": EN, "pt": PT}


def numero_limpio(numero: str) -> str:
    """'5º-A' -> '5-A'; '1.022' -> '1022'."""
    return re.sub(r"(?<=\d)\.(?=\d{3}\b)", "", re.sub(r"\s*[º°]", "", numero)).strip()


def leer(texto: str, idioma: str, palabra_propia: str) -> list[dict[str, Any]]:
    """Citas del texto, sin resolver: posición, números, subdivisión y de qué norma son.

    `de` vale 'propia', 'constitucion', 'indeterminada' o el texto que nombra a otra norma. Una palabra que no es la que
    usa la propia norma ("Article 8" en una ley hecha de "sections") solo cuenta si dice de qué norma es.
    """
    i = IDIOMAS[idioma]
    item = rf"{i.numero}(?![\w])(?:{i.despues})?"
    cita = re.compile(rf"(?<![\w-])(?P<palabra>(?i:{i.palabras}))\s*(?P<lista>{item}(?:{i.separador}{item})*)", re.UNICODE)
    otras = re.compile(rf"\s*(?:,?\s*(?i:combinad[oa]s?\s+com|c/c|read\s+with|together\s+with)|,|\band\b|\bor\b|\be\b|\bou\b)\s*(?:(?i:the|os?|d?os?|aos?|nos?)\s+)?(?i:{i.palabras})\s*{item}(?:{i.separador}{item})*")
    propia_re = re.compile(rf"(?:{palabra_propia})", re.IGNORECASE)
    out: list[dict[str, Any]] = []
    for m in cita.finditer(texto):
        linea = texto[texto.rfind("\n", 0, m.start()) + 1: m.start()]
        if m.group("palabra")[0].isupper() and not linea.strip(" \t#*>“\"") and re.match(r"\s*[º°]?\s*(?:[-–—.:]|$|\n|\s[A-ZÁÉÍÓÚÂÊÔÃÕÇ(])", texto[m.end(): m.end() + 5]):
            continue  # rótulo de un artículo, propio o transcrito
        sigue = texto[m.end(): m.end() + 420]
        while (o := otras.match(sigue)) is not None:  # "sections 3 and section 9 of the X Act": la norma va al final
            sigue = sigue[o.end():]
        de = _de_quien(sigue, i)
        if de == "" and not propia_re.fullmatch(m.group("palabra")):
            continue
        cuerpo = m.group("lista")
        sub = re.search(i.despues, cuerpo)
        limpio = re.sub(i.despues, " ", cuerpo)
        numeros = [numero_limpio(x) for x in re.findall(i.numero, limpio)]
        out.append({"inicio": m.start(), "fin": m.end(), "numeros": numeros, "de": de or "propia",
                    "rango": len(numeros) == 2 and bool(re.search(i.rango, limpio)),
                    "fragmento": sub.group(0).strip(" ,") if sub and len(numeros) == 1 else None})
    return out


def _de_quien(sigue: str, i: Idioma) -> str:
    """'' si no lo dice."""
    if re.match(i.propia, sigue, re.IGNORECASE):
        return "propia"
    if re.match(i.otra, sigue, re.IGNORECASE):
        return "indeterminada"
    if re.match(i.constitucion, sigue, re.IGNORECASE):
        return "constitucion"
    e = re.match(i.enlace, sigue, re.IGNORECASE)
    if e and (re.match(i.norma, sigue[e.end():], re.IGNORECASE if i is PT else 0)):
        return sigue[e.end(): e.end() + 160]
    if e and i is EN and re.match(r"\s*,?\s*of\b", sigue):
        return "indeterminada"  # "section 5 of the regulations"
    return ""
