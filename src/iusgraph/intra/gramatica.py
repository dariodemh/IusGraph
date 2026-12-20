"""Gramática de referencias normativas por jurisdicción (lexer) y lexicón de clasificación.

Cada regla tiene un ID estable (`R-ABS`, `R-FRAG`, …) que viaja con la arista (`regla_parser`): así se puede medir
la tasa de supresiones humanas por regla y priorizar mejoras. Para añadir una jurisdicción, crear su `Gramatica`
y registrarla en `GRAMATICAS`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

ORDINALES = (
    r"primer[oa]?|segund[oa]|tercer[oa]?|cuart[oa]|quint[oa]|sext[oa]|s[ée]ptim[oa]|octav[oa]|noven[oa]|"
    r"d[ée]cim[oa](?:\s+(?:primer[oa]?|segund[oa]|tercer[oa]?|cuart[oa]|quint[oa]|sext[oa]|s[ée]ptim[oa]|octav[oa]|noven[oa]))?|"
    r"[úu]nic[oa]"
)

DISP_TIPO_SLUG = {
    "final": "dcf",
    "finales": "dcf",
    "transitoria": "dct",
    "transitorias": "dct",
    "modificatoria": "dcm",
    "modificatorias": "dcm",
    "derogatoria": "dcd",
    "derogatorias": "dcd",
}


@dataclass(frozen=True)
class Gramatica:
    jurisdiccion: str
    num: str  # número de artículo
    fragmento_kw: str  # palabras de subdivisión dentro del artículo
    numeral_decimal_es_fragmento: bool  # PE: "248.4" = numeral 4 del art. 248 ; CO: "2.31.1.1.1" = artículo
    notas: list[str] = field(default_factory=list)


_FRAG_PE = r"numeral(?:es)?|incisos?|literal(?:es)?|p[áa]rrafos?|sub-?numeral(?:es)?"
_FRAG_CO = r"numeral(?:es)?|incisos?|literal(?:es)?|par[áa]grafos?|p[áa]rrafos?"

GRAMATICAS: dict[str, Gramatica] = {
    "pe": Gramatica(
        "pe",
        num=r"\d+(?:-[A-Za-z])?(?:\s+(?:bis|ter|qu[aá]ter))?",
        fragmento_kw=_FRAG_PE,
        numeral_decimal_es_fragmento=True,
        notas=["En técnica peruana 'inciso' es un ítem enumerado."],
    ),
    "co": Gramatica(
        "co",
        num=r"\d+(?:\.\d+)*(?:\s+(?:bis|ter))?",
        fragmento_kw=_FRAG_CO,
        numeral_decimal_es_fragmento=False,
        notas=[
            "En técnica colombiana 'inciso' es un párrafo (inciso 2 = segundo párrafo), no un ítem enumerado.",
            "Los decretos únicos (p. ej. Decreto 2555 de 2010) numeran 'artículo 2.31.1.1.1' (parte.libro.título.capítulo.artículo).",
        ],
    ),
}
GRAMATICAS["cl"] = Gramatica(
    "cl",
    num=GRAMATICAS["pe"].num,
    fragmento_kw=GRAMATICAS["pe"].fragmento_kw,
    numeral_decimal_es_fragmento=True,
    notas=["Leyes chilenas usan punto de miles ('Ley N° 18.045') y D.F.L./D.L."],
)
GRAMATICAS["mila"] = Gramatica(
    "mila",
    num=GRAMATICAS["pe"].num,
    fragmento_kw=GRAMATICAS["pe"].fragmento_kw,
    numeral_decimal_es_fragmento=True,
)
GRAMATICAS["can"] = Gramatica(
    "can",
    num=GRAMATICAS["pe"].num,
    fragmento_kw=GRAMATICAS["pe"].fragmento_kw,
    numeral_decimal_es_fragmento=True,
)


def gramatica_para(jurisdiccion: str) -> Gramatica:
    return GRAMATICAS.get(jurisdiccion, GRAMATICAS["pe"])


ROMANO = r"[IVXLC]+"
_SEP_LISTA = r"\s*(?:,|\by\b|\be\b|\bal\b|\ba\b|\bhasta\b|\bo\b)\s*(?:el\s+|los\s+)?"
_SEP_RANGO_RE = re.compile(r"\b(?:al|a|hasta)\b", re.IGNORECASE)


def regex_articulos(g: Gramatica) -> re.Pattern[str]:
    item = rf"(?:{g.num}|{ROMANO}(?![a-záéíóúñ]))\s*[°º]?"
    return re.compile(
        rf"(?<![\w])(?i:art[íi]culos?|arts?\.)\s*(?i:N[°º.]\s*)?(?P<lista>{item}(?:{_SEP_LISTA}{item})*)(?![\w])"
    )


def regex_fragmentos_previos(g: Gramatica) -> re.Pattern[str]:
    ident = r"[0-9a-zñ]{1,3}(?:\.[0-9]+)*\)?"
    return re.compile(
        rf"(?P<frags>(?:(?i:{g.fragmento_kw})\s+{ident}(?:\s*(?:,|y)\s*{ident})*\s+(?i:del|de\s+la|de\s+los|de\s+las)\s+)+)$"
    )


NUMERAL_DECIMAL_RE = re.compile(r"(?<![\w])(?i:numeral(?:es)?|sub-?numeral(?:es)?)\s+(?P<art>\d+)\.(?P<resto>\d+(?:\.\d+)*)(?![\w.])")

DEIXIS_SINGULAR_RE = re.compile(
    r"(?<![\w])(?i:el|del|al|dicho)\s+(?i:art[íi]culo)\s+(?P<dir>(?i:anterior|precedente|siguiente|inmediato\s+anterior))(?![\w])"
)
DEIXIS_PLURAL_RE = re.compile(
    r"(?<![\w])(?i:los|de\s+los|a\s+los)\s+(?i:art[íi]culos)\s+(?P<dir>(?i:anteriores|precedentes|siguientes))(?![\w])"
)
ESTRUCTURA_RE = re.compile(
    r"(?<![\w])(?i:el|la|del|de\s+la|al|a\s+la|en\s+el|en\s+la)\s+(?i:presente)\s+"
    r"(?P<nivel>(?i:cap[íi]tulo|subcap[íi]tulo|t[íi]tulo|secci[óo]n|subsecci[óo]n|libro|parte))(?![\w])"
)
DISPOSICION_RE = re.compile(
    rf"(?<![\w])(?P<ord>(?i:{ORDINALES}))\s+(?i:disposici[óo]n)\s+(?i:complementaria)\s+"
    r"(?P<tipo>(?i:finale?s?|transitorias?|modificatorias?|derogatorias?))(?![\w])"
)

# Subdivisiones que a veces siguen al número de artículo ("artículo 325 numeral 1 literal a) del Estatuto...")
SUBDIV_POST_RE = re.compile(
    r"^\s*[°º]?(?:\s*,?\s*(?:numeral(?:es)?|incisos?|literal(?:es)?|par[áa]grafos?|p[áa]rrafos?)\s+"
    r"[0-9a-zñ]{1,4}(?:\.[0-9]+)*\)?(?:\s*(?:,|y|e)\s*(?!(?:de|del|la|las|los|el|en|que|y|e)\b)[0-9a-zñ]{1,4}(?:\.[0-9]+)*\)?)*)+",
    re.IGNORECASE,
)

# Contenedor que sigue a una referencia ("… de la presente Ley", "… de la Ley Nº 26702", "… de la Constitución")
CONTENEDOR_PRESENTE_RE = re.compile(
    r"^\s*[°º]?\s*,?\s*(?:del?|de\s+la|de\s+los|de\s+las)\s+(?:present[ea]|mism[oa]|referid[oa]|citad[oa])\b", re.IGNORECASE
)
CONTENEDOR_TP_RE = re.compile(r"^\s*[°º]?\s*,?\s*(?:del?|de\s+la)\s+T[íi]tulo\s+Preliminar\b", re.IGNORECASE)
CONTENEDOR_CONST_RE = re.compile(
    r"^\s*[°º]?\s*,?\s*(?:del?|de\s+la)\s+(?:la\s+)?Constituci[óo]n(?:\s+Pol[íi]tica)?\b", re.IGNORECASE
)
CONTENEDOR_EXTERNO_RE = re.compile(r"^\s*[°º]?\s*,?\s*(?:del?|de\s+la|de\s+los|de\s+las)\s+(?P<resto>.{0,160})", re.IGNORECASE | re.DOTALL)
# Cita de norma peruana con o sin "Nº" ("Ley Nº 27444", "Ley 27972", "Decreto Legislativo 1272")
CITA_NORMA_LAXA_RE = re.compile(
    r"^(?:la\s+|el\s+)?(?P<tipo>Ley\s+Org[áa]nica|Ley|Decreto\s+Legislativo|Decreto\s+de\s+Urgencia|Decreto\s+Supremo|"
    r"Decreto\s+Ley|Resoluci[óo]n\s+Suprema|Resoluci[óo]n\s+Ministerial|Resoluci[óo]n\s+SBS|Resoluci[óo]n\s+SMV|"
    r"Resoluci[óo]n\s+Legislativa|Resoluci[óo]n\s+de\s+Superintendencia|D\.\s*Leg(?:islativo)?\.?|D\.\s*S\.|D\.\s*U\.|D\.\s*Ley)"
    r"\s+(?:N(?:ro|[úu]m|o)?\s*\.?\s*[°º]?\s*\.?\s*|n[úu]m(?:ero)?\.?\s*)?(?P<num>\d+(?:-\d+)*(?:-[A-Z]+(?:/\d+(?:\.\d+)*)?)*)\b",
    re.IGNORECASE,
)
# Cita de norma colombiana ("Ley 964 de 2005", "Ley Estatutaria 1581 de 2012", "Decreto 2555 de 2010", "Decreto Ley 663 de 1993")
CITA_NORMA_CO_RE = re.compile(
    r"^(?:la\s+|el\s+)?(?P<tipo>Ley(?:\s+Estatutaria|\s+Org[áa]nica|\s+Marco)?|Decreto\s+Ley|Decreto(?:\s+Legislativo|\s+[ÚU]nico)?)"
    r"\s+(?:N[°º.o]?\s*)?(?P<num>\d+)\s+de\s+(?P<anio>\d{4})\b",
    re.IGNORECASE,
)
# Cita de norma chilena ("Ley N° 18.045", "ley 21.521", "Decreto Ley N° 211", "D.F.L. N° 3", "NCG N° 352")
CITA_NORMA_CL_RE = re.compile(
    r"^(?:la\s+|el\s+)?(?P<tipo>Ley(?:\s+Org[áa]nica\s+Constitucional)?|Decreto\s+con\s+Fuerza\s+de\s+Ley|D\.?\s*F\.?\s*L\.?|"
    r"Decreto\s+Ley|D\.?\s*L\.?|Decreto\s+Supremo|D\.?\s*S\.?|Decreto|Norma\s+de\s+Car[áa]cter\s+General|N\.?\s*C\.?\s*G\.?)"
    r"\s+(?:N(?:ro|[úu]m|o)?\s*\.?\s*[°º]?\s*\.?\s*|n[úu]m(?:ero)?\.?\s*)?(?P<num>\d{1,2}(?:\.\d{3})+|\d+(?:-\d+)?)\b",
    re.IGNORECASE,
)
# "artículos 219 y siguientes de la Ley 27444": la coletilla no forma parte del contenedor.
COLETILLA_POST_RE = re.compile(r"^\s*(?:,\s*)?(?:y\s+(?:siguientes|ss\.?)|et\s+seq\.?)", re.IGNORECASE)
# "del Texto Único Ordenado de la Ley Nº 27806" / "del TUO del Decreto Legislativo 1034" / "del Reglamento de la Ley 29733"
TUO_DE_RE = re.compile(
    r"^(?:la\s+|el\s+)?(?:Texto\s+[ÚU]nico\s+Ordenado|T\.?\s*U\.?\s*O\.?)\s*,?\s*(?:del?|de\s+la)\s+(?P<base>.{3,160})",
    re.IGNORECASE | re.DOTALL,
)
REGLAMENTO_DE_RE = re.compile(
    r"^(?:la\s+|el\s+)?Reglamento\s+(?:General\s+)?(?:del?|de\s+la)\s+(?P<base>.{3,160})", re.IGNORECASE | re.DOTALL
)
# Tras un nombre genérico ("la Ley"), solo es alias si no sigue un nombre propio o número ("la Ley General de …").
FIN_ALIAS_GENERICO_RE = re.compile(
    r"^\s*(?:$|[,.;:)\]”\"»]|(?:y|o|e|que|se|en|para|sobre|con|cuando|a|al|no|ni|como|mediante|así)\b)", re.IGNORECASE
)
ALIAS_NORMAS_CO: dict[str, str] = {
    "estatuto organico del sistema financiero": "co/dl/663-1993",
    "codigo de comercio": "co/decreto/410-1971",
    "codigo de procedimiento administrativo y de lo contencioso administrativo": "co/ley/1437-2011",
    "estatuto del consumidor": "co/ley/1480-2011",
    "ley de garantias mobiliarias": "co/ley/1676-2013",
    "regimen de insolvencia empresarial": "co/ley/1116-2006",
}
ALIAS_NORMAS_CL: dict[str, str] = {
    "ley general de bancos": "cl/dfl/3-1997",
    "ley de mercado de valores": "cl/ley/18045",
    "ley sobre mercado de valores": "cl/ley/18045",
    "ley sobre sociedades anonimas": "cl/ley/18046",
    "ley fintec": "cl/ley/21521",
}
CONTENEDOR_GENERICO_RE = re.compile(
    r"^(?:la\s+|el\s+)?(?P<nombre>Ley|TUO|Texto\s+[ÚU]nico\s+Ordenado|Reglamento|C[óo]digo(?:\s+\w+)?|Decreto(?:\s+\w+)?|Estatuto|Directiva|Resoluci[óo]n)\b",
    re.IGNORECASE,
)

# Bloques citados: texto de OTRA norma insertado por una disposición modificatoria/incorporatoria.
BLOQUE_CITADO_RE = re.compile(r"[“«\"]\s*(?=Art[íi]culo|ART[ÍI]CULO|\d+\.\d+\s|[A-Z])(?P<cuerpo>.{30,}?)[”»\"]", re.DOTALL)
INTRO_BLOQUE_RE = re.compile(
    r"(?:texto|redacci[óo]n|t[ée]rminos)\s+(?:siguiente|que\s+sigue)s?\s*:?\s*$|(?:modif[íi]case|sustit[úu]yase|incorp[óo]rase|ad[íi]ciónase)\b[^.]{0,200}$",
    re.IGNORECASE,
)

# ---------------------------------------------------------------------------------------------------------------
# Lexicón de clasificación. Se evalúa sobre la cláusula que precede a la referencia; gana el marcador más cercano.
# (tipo, ancla_en, fuerza, subtipo, solo_en_disposiciones, regla)
#   ancla_en='destino'  -> el texto está en el artículo ORIGEN del recorrido pero la semántica es "Y EXCEPCIONA X"
# ---------------------------------------------------------------------------------------------------------------
LEXICON: list[tuple[re.Pattern[str], str, str, str | None, str | None, bool, str]] = [
    (re.compile(r"\bsin\s+perjuicio\s+de\b", re.I), "REMITE_A", "origen", "referencial", None, False, "R-LEX-SINPERJ"),
    (re.compile(
        r"\b(?:salvo|excepto|con\s+excepci[óo]n\s+de|a\s+excepci[óo]n\s+de)\s+(?:en\s+)?(?:lo|los\s+(?:casos|supuestos))\s+"
        r"(?:dispuesto|previsto|establecido|se[ñn]alado|regulado|contemplado|previstos|establecidos|se[ñn]alados|regulados|contemplados)\s+(?:en|por)\b",
        re.I), "EXCEPCIONA", "destino", None, None, False, "R-LEX-SALVO"),
    (re.compile(
        r"\bexcept[úu]a(?:se|nse|n)?\b|\bno\s+(?:es|son|ser[áa]n?|resulta(?:n)?)\s+(?:de\s+)?aplica(?:ble|bles|ci[óo]n)\b|"
        r"\bno\s+se\s+aplica(?:n|r[áa]n?)?\b|\bno\s+rige(?:n)?\b|\bpor\s+excepci[óo]n\b|\binaplicables?\b|\bno\s+alcanza(?:n)?\b",
        re.I), "EXCEPCIONA", "origen", None, None, False, "R-LEX-EXCEPT"),
    (re.compile(r"\bsusp[ée]nd(?:ase|ese|ense|e|en)\b|\bsuspensi[óo]n\b", re.I),
     "MODULA_APLICACION", "origen", None, "suspende", True, "R-LEX-SUSP"),
    (re.compile(r"\bdif[ií][ée]r(?:ase|ese|e)\b|\bentra(?:r[áa]n?)?\s+en\s+vigencia\b|\bvigencia\s+de\b|\ben\s+tanto\s+no\s+se\b", re.I),
     "MODULA_APLICACION", "origen", None, "difiere_vigencia", True, "R-LEX-VIG"),
    (re.compile(r"\btransitoriamente\b|\bde\s+manera\s+transitoria\b|\bexcepcionalmente\b|\bplazo\s+de\s+adecuaci[óo]n\b|\bmientras\s+(?:no|se)\b", re.I),
     "MODULA_APLICACION", "origen", None, "transitorio", True, "R-LEX-TRANS"),
    (re.compile(
        r"\bconforme\s+(?:a|al|con)\b|\ben\s+conformidad\s+(?:a|al|con)\b|\bde\s+acuerdo\s+(?:a|al|con)\b|\bseg[úu]n\s+lo\b|"
        r"\ben\s+los\s+t[ée]rminos\s+(?:del?|de\s+la|previstos)\b|\bcon\s+arreglo\s+a\b|\bde\s+conformidad\s+con\b|"
        r"\bobservar\b|\bse\s+rige(?:n)?\s+por\b|\bse\s+sujeta(?:n)?\s+a\b|\bsupletori[oa]?(?:mente)?\b|"
        r"\bpara\s+(?:los\s+)?efectos\s+del?\b|\bconforme\s+lo\b|\bse\s+aplica(?:n|r[áa]n?)?\b|\bresulta(?:n)?\s+aplicables?\b",
        re.I), "REMITE_A", "origen", "integradora", None, False, "R-LEX-INTEG"),
    (re.compile(
        r"\ba\s+que\s+se\s+refiere(?:n)?\b|\breferid[oa]s?\s+en\b|\bmencionad[oa]s?\s+en\b|\bse[ñn]alad[oa]s?\s+en\b|"
        r"\bprevist[oa]s?\s+en\b|\bestablecid[oa]s?\s+en\b|\bcontemplad[oa]s?\s+en\b|\bregulad[oa]s?\s+en\b|\bindicad[oa]s?\s+en\b|"
        r"\bdescrit[oa]s?\s+en\b|\bconsagrad[oa]s?\s+en\b|\bdeterminad[oa]s?\s+en\b|"
        r"\bque\s+(?:se\s+)?(?:establece|contempla|se[ñn]ala|prev[ée]|dispone|regula|indica|describe)n?\s+(?:en\s+)?(?:el|la|los|las)?\b",
        re.I), "REMITE_A", "origen", "referencial", None, False, "R-LEX-REF"),
]

# Marcadores débiles: solo se usan si no hay ningún otro marcador cerca (la remisión existe, su fuerza no es clara).
LEXICON_DEBIL = re.compile(
    r"\blo\s+(?:dispuesto|previsto|establecido|se[ñn]alado|regulado)\s+(?:en|por)\b|\bde\s+que\s+tratan?\b|\bconforme\b",
    re.I,
)

DELIMITA_AMBITO_RE = re.compile(
    r"\b(?:las\s+)?disposiciones\s+(?:contenidas\s+en\s+)?(?:del|el|la|de\s+la)\s+presente\b.{0,40}\b(?:se\s+aplican|disciplinan|regulan|rigen|son\s+aplicables)\b",
    re.IGNORECASE,
)


_ORD_NUM: dict[str, str] = {
    "primer": "1", "primera": "1", "primero": "1",
    "segunda": "2", "segundo": "2",
    "tercer": "3", "tercera": "3", "tercero": "3",
    "cuarta": "4", "cuarto": "4",
    "quinta": "5", "quinto": "5",
    "sexta": "6", "sexto": "6",
    "septima": "7", "septimo": "7", "setima": "7", "setimo": "7",
    "octava": "8", "octavo": "8",
    "novena": "9", "noveno": "9",
    "decima": "10", "decimo": "10",
    "unica": "u", "unico": "u",
}


def slug_disposicion(ordinal: str, tipo: str) -> str:
    from ..spij_ingest import slugify

    prefijo = DISP_TIPO_SLUG.get(tipo.lower().strip(), "dc")
    ord_slug = slugify(ordinal)
    if ord_slug in _ORD_NUM:
        return f"{prefijo}-{_ORD_NUM[ord_slug]}"
    if ord_slug.startswith(("decima-", "decimo-")):
        resto = ord_slug.split("-", 1)[1]
        if resto in _ORD_NUM and _ORD_NUM[resto].isdigit():
            return f"{prefijo}-{10 + int(_ORD_NUM[resto])}"
    return f"{prefijo}-{ord_slug}"


def expandir_lista(lista: str, g: Gramatica) -> tuple[list[str], bool]:
    """'10 al 15' -> (['10', '15'], True) [el rango se expande luego con el orden del documento];
    '10, 12 y 15' -> (['10','12','15'], False)."""
    num_re = re.compile(rf"{g.num}|{ROMANO}")
    numeros = [re.sub(r"\s+", " ", m.group(0)).strip() for m in num_re.finditer(lista)]
    es_rango = bool(_SEP_RANGO_RE.search(lista)) and len(numeros) == 2
    return numeros, es_rango
