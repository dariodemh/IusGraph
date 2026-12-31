"""Consolidación determinística de textos del SPIJ con notas de modificación.

El SPIJ publica las normas con su historia incrustada: el texto original de un artículo va seguido de una nota
``(*) Artículo modificado por … publicada el 10 julio 2000, cuyo texto es el siguiente:`` y luego del texto nuevo
entre comillas. Si se segmenta ingenuamente se mezclan textos derogados con vigentes (error grave).

Este módulo reconstruye, para cada artículo, la cadena de versiones con sus fechas de vigencia:

- Modificación/sustitución total → versión nueva; la anterior queda ``SUSTITUIDO`` hasta el día previo.
- Modificación/derogación/incorporación parcial (numeral, inciso, párrafo, literal) → se aplica sobre la línea
  marcada con ``(*)`` y la versión resultante se marca ``requiere_cotejo`` (consolidación automática parcial).
- Derogación total → última versión ``DEROGADO``.
- Incorporación → la versión comienza en la fecha de la norma incorporante.
- Notas que no cambian el texto (``De conformidad con…``, interpretaciones del TC, ``NOTA SPIJ``) se conservan
  aparte en ``notas`` y nunca se mezclan con el texto normativo.

Regla de fechas: salvo que la nota indique otra fecha de entrada en vigencia, la norma modificatoria rige desde el
día siguiente de su publicación (art. 109 de la Constitución). Se registra en ``nota_vigencia``.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, timedelta
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

import yaml

MESES = {
    "enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6, "julio": 7, "agosto": 8,
    "septiembre": 9, "setiembre": 9, "octubre": 10, "noviembre": 11, "diciembre": 12,
}

_NUM = r"(?:ANEXO(?:-\d+)?(?![\w])|(?:APROB-)?(?:D[A-Z]{1,3}-(?:\d+|U)(?![\w])|\d+(?:\s*-\s*[A-Za-zÑñ](?![a-z]))?(?:\s+(?:bis|ter|qu[aá]ter))?)|[IVXLCDM]+(?:-[A-Z](?=\s*[.\-]))?|[ÚU]nico)"
HEADING_RE = re.compile(
    r"^(?P<q>[\"“«]\s*)?(?:Art[íi]culo|ART[ÍI]CULO)\s+(?P<num>" + _NUM + r")\s*[°º]?\s*"
    # «Artículo 53-A Prácticas abusivas», «Artículo 88 De los libros» o «Artículo 35 Negociación….» (SMV/SPIJ sin puntuación tras el número)
    r"(?:(?:[.\-–—]+\s*)+|(?<=\d-[A-Z])\s+(?=[A-ZÁÉÍÓÚÑ])|\s+(?=[A-ZÁÉÍÓÚÑ][a-záéíóúñ]+)(?!.{115})(?!.*[,:;]\s*$)"
    # «Artículo 16 Potestad jurisdiccional.- La potestad…» (Código Procesal Penal)
    r"|\s+(?=[A-ZÁÉÍÓÚÑ][^.:;]{2,140}\.\s?-))(?P<rest>.*)$"
)
_NOTA_INICIO_NUM = (
    r"(?:Art[íi]culo|Numeral(?:es)?|In(?:ic|c)isos?|Literal(?:es)?|P[áa]rrafos?|Ep[íi]grafe|Sumilla|Encabezado|Texto\s+modificad|Nombre\s+modificad|"
    r"Disposici[óo]n|Cap[íi]tulo|Subcap[íi]tulo|T[íi]tulo|Secci[óo]n|Libro|"
    r"Extremo|Ac[áa]pite|(?:Primer|Segundo|Tercer|Cuarto|Quinto|[ÚU]ltimo)\w*(?:\s+y\s+\w+)?\s+p[áa]rrafos?|"
    r"De\s+conformidad|Posteriormente|Confrontar|Rectificad[oa]|Fe\s+de\s+Erratas|Hacer\s+Click|"
    r"Mediante\s+(?:el\s+|la\s+)?(?:Oficio|Carta|Resoluci[óo]n|Ley|Decreto)|El\s+Art[íi]culo\s+\d+\s+del|Este\s+art[íi]culo\s+ser[áa]|"
    r"NOTA\b|Ver\b|El\s+presente|La\s+presente)\b"
)
NOTA_RE = re.compile(
    r"^(?:\(\*+\)\s*(?P<cuerpo>.+)|\(\d{1,2}\)\s*(?P<cuerpo_num>" + _NOTA_INICIO_NUM + r".+))$",
    re.IGNORECASE,
)
MARCA_RE = re.compile(r"(?:\s*\(\*+\)|\s*(?:\(\d{1,2}\)){2,}|(?<=[\"”».])\s*(?:\(\d\)\s*){2,}|(?<=; y)\s\(\d\)|(?:(?<=[.;:\"”»])|(?<=\*\)))\s*\(\d{1,2}\))+\s*$")
# «…que aprueba la modificación de la⏎“Directiva que establece…”»: la comilla del renglón siguiente abre un nombre, no el texto nuevo
_PIDE_NOMBRE_RE = re.compile(r"\b(?:del?|el|la|los|las|denominad[oa]s?|y)\s*$")
_CONT_NOTA_RE = re.compile(
    r"^(?:La\s+citada|El\s+citado|Las\s+modificaciones|Los\s+procedimientos|La\s+reforma|"
    r"Dicha?\s+(?:norma|ley|resoluci[óo]n|disposici[óo]n|modificaci[óo]n)|Posteriormente|"
    r"Con\s+excepci[óo]n|Asimismo|En\s+ese\s+sentido|Vigente\s+a\s+partir|Entra\s+en\s+vigencia|"
    r"El\s+referido|La\s+referida|Para\s+tal\s+efecto|Cabe\s+precisar|Ver\b)",
    re.IGNORECASE,
)


# Hoja de estilos de Word pegada dentro del texto de la fuente: sus comillas cerraban antes de tiempo la cita de la ley
_ESTILOS_WORD_RE = re.compile(
    r"^[^\S\n]*Normal\s+0\s+(?:(?:\d+|false|true|[A-Z]{2}-[A-Z]{2}|X-NONE|MicrosoftInternetExplorer\d)\s+)+"
    r"|/\*\s*Style Definitions\s*\*/\s*(?:[\w.]+\s*\{[^{}]*\}\s*)+",
    re.MULTILINE,
)
# «"Artículo» en una línea y «5A. Requerimientos…» en la siguiente
_ARTICULO_PARTIDO_RE = re.compile(r"(?m)^([ \t]*[\"“«]?[ \t]*Art[íi]culo)[ \t]*\n[ \t]*(\d+(?:-?[A-Z])?[ \t]*[.°º])")
# «Artículo 196A.-»: el mismo rótulo que «Artículo 196-A.-»
_ARTICULO_SIN_GUION_RE = re.compile(r"(?m)^([ \t]*[\"“«]?[ \t]*Art[íi]culo[ \t]+\d+)([A-Z])(?=[ \t]*\.)")
# Lo que sigue a la última disposición y no es suyo: avisos del editor, promulgación y los demás artículos de la resolución aprobatoria
_BASE_LEGAL_RE = re.compile(
    r"(?P<previo>\S)[ \t]*\n\s*Base legal[ \t]*:?[ \t]*\n(?P<origen>(?:\s*(?:Texto original\b[^\n]*|(?:Ley|Decreto[ \t]+(?:Legislativo|Ley|Supremo))[ \t]+N[^\n]*"
    r"|Art[íi]culo[ \t]+(?:\d+|[úu]nico)[ \t]*(?:\(\*\))?|\w+\.?(?:[ \t]+y[ \t]+\w+)?[ \t]+disposici[óo]n(?:es)?[^\n]*)[ \t]*(?=\n))+)", re.IGNORECASE)
_COLA_RE = re.compile(
    r"\d*\s*En la presente edici[óo]n de Normas Legales\b|Comun[íi][cq]\w+\s+(?:a la|al)\s+se[ñn]or|En Lima, a los\b|"
    r"Art[íi]culo\s+(?:Segundo|Tercero|Cuarto|Quinto|Sexto|S[ée]p?timo|Octavo|Noveno|D[ée]cimo)\s*\.\s*-",
    re.IGNORECASE,
)
# La nota que acaba en la fecha de publicación está completa aunque le falte el punto
_NOTA_ACABADA_RE = re.compile(r"(?:\.|publicad[oa]\s+el\s+\d{1,2}\s+(?:de\s+)?[a-záéíóú]+\s+(?:de\s+|del\s+)?\d{4})\s*$", re.IGNORECASE)


def _nota_cuerpo(m: re.Match) -> str:
    return (m.group("cuerpo") or m.group("cuerpo_num") or "").strip()
_FECHA_PUB_RE = re.compile(
    r"publicad[oa]s?\s+el\s+(\d{1,2})(?:\s+(?:de\s+)?([a-záéíóú]+)\s+(?:de\s+|del\s+)?|[-/.](\d{1,2})[-/.])(\d{4}|\d{2}(?!\d))", re.IGNORECASE
)
_FECHA_VIG_RE = re.compile(
    r"(?:entr(?:[óo]|an?|ar[áa]n?) en (?:vigencia|vigor)|(?:vigente|rige|rigi[óo])\s+a partir|vigente(?=\s+el\s+\d))[^.]*?"
    r"\bd?el\s+(\d{1,2})(?:\s+(?:de\s+)?([a-záéíóú]+)\s+(?:de\s+|del\s+)?|-(\d{1,2})-)(\d{4})",
    re.IGNORECASE,
)
# «SE PRECISA que, a partir del 3 de marzo de 2025, ENTRA EN VIGENCIA la citada norma»
_FECHA_PRECISADA_RE = re.compile(
    r"se\s+precisa\s+que,?\s+a\s+partir\s+del\s+(\d{1,2})\s+(?:de\s+)?([a-záéíóú]+)\s+(?:de\s+|del\s+)?(\d{4}),?\s+entra\s+en\s+vigencia\s+la\s+citada",
    re.IGNORECASE,
)
# «La citada resolución entra en vigencia a los trescientos sesenta días (360) de su publicación»,
# «…a los treinta (30) días siguientes de su publicación»: plazo en días calendario; rige el día N (publicación + N).
# Los días hábiles no se computan aquí (dependen del calendario de feriados): quedan como fecha incierta.
_PLAZO_VIG_RE = re.compile(
    r"(?:entr(?:a|ar[áa]|[óo])\s+en\s+(?:vigencia|vigor)|vigente)\s+(?:a\s+nivel\s+nacional\s+)?(?:a(?:\s+partir\s+de)?\s+los|luego\s+de|en\s+un\s+plazo\s+de|(?P<dentro>dentro\s+de\s+los))\s+"
    r"(?P<letras>[a-záéíóú ]*?)\s*(?:\((?P<n1>\d+)\)\s*|(?P<n2>\d+)\s*(?:\([a-záéíóú ]+\)\s*)?)?"
    r"(?P<unidad>d[ií]as|meses)\s*(?:\((?P<n3>\d+)\)\s*(?:d[ií]as\s*)?)?(?:calendarios?\s*,?\s*)?(?:siguientes\s+|contados\s+|despu[ée]s\s+|posteriores\s+)?"
    r"(?:a\s+partir\s+|desde\s+)?(?:del?\s+|al?\s+)?(?:(?:el\s+)?d[íi]a\s+siguiente\s+(?:de|a)\s+)?(?:la\s+fecha\s+de\s+)?"
    r"(?:su\s+publicaci[óo]n|publicada\s+(?:en\s+el\s+Diario|la\s+citada\s+ley)|(?:la\s+)?publicaci[óo]n\s+(?:de\s+la\s+(?:citada|misma)|en\s+el\s+Diario))",
    re.IGNORECASE,
)
# «entró en vigencia el primer día calendario del mes siguiente al de su publicación»
_PRIMER_DIA_MES_RE = re.compile(
    r"(?:entr\w+\s+en\s+(?:vigencia|vigor)|rige)\s+(?:a\s+partir\s+del|desde\s+el|el)\s+primer\s+d[íi]a\s+(?:calendario\s+)?del\s+mes\s+siguiente\s+(?:al?\s+)?(?:de|la\s+fecha\s+de)\s+"
    r"su\s+publicaci[óo]n", re.IGNORECASE)
_NUM_LETRAS = {"quince": 15, "treinta": 30, "cuarenta y cinco": 45, "sesenta": 60, "noventa": 90, "ciento veinte": 120,
               "ciento ochenta": 180, "trescientos sesenta": 360, "tres": 3, "seis": 6}


# Reformas cuya entrada en vigencia dependía de otro hecho (su reglamento, días hábiles, otra ley) y que la nota no
# expresa como fecha. Clave: número de la ley que reforma; valor: (patrón que debe cumplir la nota, fecha, sustento).
# Un sustento que empieza con «?» no fija el día con certeza: la versión queda además para cotejo.
_VIGENCIA_DECLARADA: dict[str, list[tuple[str, date, str]]] = {
    "27287": [("", date(2000, 10, 17), "la propia fuente: «entró en vigencia a partir del 17-10-2000»")],
    "27649": [("", date(2002, 3, 24), "Decimosexta Disposición de la Ley 27649: a los 60 días calendario de su publicación, el 23-01-2002")],
    "25940": [("", date(1993, 7, 28), "retoca las reformas al Código Civil que hizo el Código Procesal Civil, vigente desde el 28-07-1993")],
    "010-93-JUS": [("", date(1993, 7, 28), "reformas hechas por el Código Procesal Civil, vigente desde el 28-07-1993 (Decreto Ley 25940, art. 7)")],
    "26102": [("", date(1993, 6, 22), "a los 180 días de su promulgación, el 24-12-1992")],
    "653": [("", date(1991, 8, 31), "a los treinta días de su publicación, el 01-08-1991")],
    "757": [("", date(1991, 12, 13), "treinta días después de su publicación, el 13-11-1991")],
    "1212": [(r"art[íi]culo\s+6\s+del\s+citado", date(2017, 6, 29), "su artículo 6 rige con la publicación del DS 071-2017-PCM, el 29-06-2017")],
    "1352": [("", date(2018, 1, 1), "«entra en vigencia el 1 de enero del 2018»")],
    "5570-2019": [("", date(2021, 1, 1), "Res. SBS 1278-2020, que cambió su cláusula: «entra en vigencia el 1 de enero de 2021»")],
    "0272-2026-SUNARP/SN": [("", date(2027, 1, 1), "«entran en vigencia el 1 de enero de 2027»")],
    "29091": [("reglamento", date(2008, 1, 19), "DS 004-2008-PCM, que aprobó su reglamento, publicado el 18-01-2008")],
    "1203": [("Reglamento", date(2018, 3, 24), "DS 031-2018-PCM, que aprobó su reglamento, publicado el 23-03-2018")],
    # Los capítulos III a VI del Título II del Libro IV de la Ley 27337 se siguen aplicando a los procesos de adolescentes hasta que el
    # Código nuevo llegue a cada distrito judicial (su Disposición Complementaria Transitoria)
    # Impuesto de periodicidad anual: rige desde el 1 de enero siguiente. La SUNAT anota lo mismo en su texto del artículo 57:
    # «Artículo modificado por el artículo único de la Ley N.° 32430, publicada el 21.8.2025, vigente a partir del 1.1.2026»
    "32430": [("", date(2026, 1, 1), "Constitución, artículo 74: «Las leyes relativas a tributos de periodicidad anual rigen a partir del primero de enero del año siguiente a su promulgación»")],
    "27444": [("", date(2001, 10, 11), "«Esta Ley entrará en vigor a los seis meses de su publicación», el 11-04-2001")],
    "29571": [("treinta", date(2010, 10, 2), "a los treinta días calendario de su publicación, el 02-09-2010")],
    "30741": [("reglamento", date(2018, 9, 6), "DS 202-2018-EF, que aprobó su reglamento, publicado el 05-09-2018")],
    "1353": [("Reglamento", date(2017, 9, 16), "DS 019-2017-JUS, que aprobó su reglamento, publicado el 15-09-2017; el ROF, el 22-06-2017")],
    "1297": [("reglamento", date(2018, 2, 11), "DS 001-2018-MIMP, que aprobó su reglamento, publicado el 10-02-2018")],
    "30224": [("doscientos\\s+setenta", date(2015, 4, 8), "concluidos los 270 días calendario de vigencia de la Ley 30224, que rige desde el 12-07-2014")],
    "1511": [("reglamento", date(2020, 6, 8), "DS 102-2020-PCM, que aprobó su reglamento, publicado el 07-06-2020")],
    "1400": [(r"SIGM|Disposici[óo]n\s+Complementaria\s+Modificatoria", date(2025, 3, 3), "Res. 00011-2025-SUNARP: «a partir del 3 de marzo de 2025, entran en vigencia»")],
    "1397": [("reglamente", date(2021, 11, 16), "DS 170-2021-PCM, publicado el 16-11-2021; rige «con la publicación» de ese decreto")],
    "31112": [("", date(2021, 6, 14), "15 días desde la Res. 060-2021-PRE-INDECOPI, publicada el 30-05-2021")],
    "032-2021-PCM": [("31112", date(2021, 6, 14), "rige junto con la Ley 31112")],
    # RD 0001-2026-EF/54.01, publicada el 13-01-2026: https://busquedas.elperuano.pe/dispositivo/NL/2476159-1
    "001-2026-EF": [("", date(2026, 1, 14), "«a partir del día siguiente de la publicación en el diario oficial El Peruano de la Resolución Directoral que aprueba la modificación» de las bases estándar, que fue la 0001-2026-EF/54.01, del 13-01-2026")],
    "013-2019": [("", date(2021, 3, 1), "DL 1510, que lo prorrogó: «entra en vigencia el 1 de marzo de 2021»")],
    "1510": [("", date(2020, 5, 12), "publicado el 11-05-2020, sin cláusula de vigencia (Constitución, art. 109)")],
    "1070": [("", date(2008, 8, 27), "?Primera Disposición Final del DL 1070: a los 60 días calendario de su publicación (28-06-2008) en Lima, Trujillo, Arequipa y el Cono Norte de Lima; en los demás distritos, según los calendarios oficiales aprobados por decreto supremo")],
    "31165": [("adec[úu]a", date(2021, 6, 6), "15 días calendario desde el DS 008-2021-JUS, que adecuó el reglamento, publicado el 22-05-2021")],
    "1348": [("[Rr]eglamento", date(2018, 3, 25), "DS 004-2018-JUS, que aprobó su reglamento, publicado el 24-03-2018")],
    "30524": [("mes siguiente", date(2017, 3, 1), "primer día del mes siguiente al DS 026-2017-EF, que aprobó sus normas reglamentarias, publicado el 16-02-2017")],
    "27584": [("", date(2002, 4, 15), "Ley 27684, art. 5: a los 30 días de su publicación, el 16-03-2002")],
    "30293": [
        (r"treinta\s+d[ií]as\s+h[áa]biles", date(2015, 2, 10), "?30 días hábiles desde el 28-12-2014, contados con el calendario de feriados"),
        (r"ciento\s+veinte\s+d[ií]as\s+h[áa]biles", date(2015, 6, 19), "?120 días hábiles desde el 28-12-2014, contados con el calendario de feriados"),
    ],
    "1189": [("", date(2015, 10, 20), "«entró en vigencia a los sesenta (60) días calendarios siguientes de su publicación», el 21-08-2015")],
    "31763": [("h[áa]biles", date(2023, 8, 29), "60 días hábiles desde el 05-06-2023")],
    "32006": [("h[áa]biles", date(2024, 6, 6), "30 días hábiles desde el 25-04-2024")],
    "30201": [("h[áa]biles", date(2014, 8, 1), "45 días hábiles desde el 29-05-2014")],
    "32327": [(r"art[íi]culo\s+1\s+de\s+la\s+Ley", date(2025, 8, 8), "90 días calendario desde el 11-05-2025")],
    "259-2017-EF": [("al t[ée]rmino", date(2017, 12, 7), "al término de los 90 días que corrieron desde el 08-09-2017")],
    "100-2016-EF": [("", date(2016, 4, 25), "al día siguiente de su publicación, el 24-04-2016")],
    "465-2017": [("", date(2017, 4, 1), "«a partir del 1 de abril de 2017»")],
    "2891-2018": [("", date(2018, 10, 1), "«a partir del 1 de octubre de 2018»")],
    # Dependían de un reglamento o de otra resolución: la fecha es la que resulta de la publicación de ese acto
    "1010": [("Reglamento", date(2008, 10, 11), "?DS 054-2008-EM, que aprobó su reglamento, publicado el 10-10-2008; la ley dice «a partir de la aprobación de su Reglamento»")],
    "1200": [("Inspecciones", date(2018, 1, 24), "DS 002-2018-PCM, art. 4: el reglamento nuevo de inspecciones rige «al día siguiente de la publicación de los instrumentos aprobados por el Cenepred», que fue el 23-01-2018 (R.J. 016-2018-CENEPRED-J)")],
    "1271": [("Inspecciones", date(2018, 1, 24), "DS 002-2018-PCM, art. 4: el reglamento nuevo de inspecciones rige «al día siguiente de la publicación de los instrumentos aprobados por el Cenepred», que fue el 23-01-2018 (R.J. 016-2018-CENEPRED-J)")],
    "1373": [("reglamento", date(2019, 2, 2), "DS 007-2019-JUS, que aprobó su reglamento, publicado el 01-02-2019")],
    "1711": [("Decreto\\s+Supremo", date(2026, 5, 2), "DS 076-2026-EF, publicado el 01-05-2026: «entra en vigencia al día siguiente de su publicación»")],
    "044-2019": [("(?:primer|segundo)\\s+p[áa]rrafo\\s+de\\s+la\\s+Primera", date(2020, 2, 11), "DS 009-2020-TR, sobre el seguro de vida, y DS 008-2020-TR, sobre la inspección del trabajo, publicados el 10-02-2020")],
    "05-95-TR": [("derogad\\w+\\s+por\\s+la\\s+Tercera", date(1995, 7, 29), "Ley 26513, que ya había hecho la misma derogación, publicada el 28-07-1995")],
    "29037": [("normas\\s+reglamentarias", date(2007, 11, 20), "DS 092-2007-PCM, que aprobó sus normas reglamentarias, publicado el 19-11-2007")],
    "29463": [("resoluci[óo]n\\s+SBS", date(2010, 10, 8), "Res. SBS 12321-2010, publicada el 07-10-2010")],
    "29492": [("norma\\s+reglamentaria", date(2010, 1, 22), "DS 011-2010-EF, art. 3, que fijó ese plazo, publicado el 21-01-2010")],
    "29903": [("120", date(2013, 8, 1), "?Res. SBS 4476-2013: los 120 días desde el reglamento se cumplen «a partir del 1 de agosto del presente año»; algunas reglas de la ley empezaron en otra fecha")],
    "30230": [("norma\\s+que\\s+reglamente", date(2014, 8, 22), "DS 244-2014-EF, que reglamentó ese literal, publicado el 21-08-2014")],
    "30296": [
        ("Tabla\\s+de\\s+Sanciones\\s+aplicables", date(2016, 10, 29), "DS 295-2016-EF, que modificó la Tabla de Sanciones, publicado el 28-10-2016"),
        (r"120\s+d[ií]as\s+h[áa]biles", date(2015, 6, 23), "?120 días hábiles desde el 01-01-2015, contados con el calendario de feriados"),
    ],
    "32123": [("reglamento", date(2025, 9, 6), "DS 189-2025-EF, que aprobó su reglamento, publicado el 05-09-2025")],
    "32069": [("reglamento", date(2025, 4, 22), "DS 067-2025-EF: «tanto la ley como el reglamento inician su vigencia el 22 de abril de 2025»")],
    "1439": [("reglamento", date(2019, 10, 13), "90 días calendario desde su reglamento, el DS 217-2019-EF, publicado el 15-07-2019")],
    "1542": [("adec[úu]a\\s+el\\s+Reglamento", date(2022, 12, 4), "DS 278-2022-EF, publicado el 03-12-2022: «entra en vigencia al día siguiente de su publicación en el Diario Oficial El Peruano»")],
    "1535": [("reglamento", date(2023, 12, 31), "DS 320-2023-EF, que aprobó su reglamento, publicado el 30-12-2023")],
    "1499": [("normas\\s+reglamentaria", date(2021, 7, 5), "DS 014-2021-TR, que modificó el reglamento de la Ley 28806, publicado el 04-07-2021")],
    "013-2020": [
        (r"por\s+la\s+Primera\s", date(2020, 11, 23), "Título I (factura): diez meses desde su publicación, el 23-01-2020"),
        (r"por\s+la\s+(?:Segunda|Tercera)\s", date(2020, 4, 22), "Título IV (financiamiento participativo): noventa días desde su publicación, el 23-01-2020"),
        (r"por\s+la\s+Cuarta\s", date(2020, 4, 22), "?rige según los Títulos I o IV del DU 013-2020: 22-04-2020 si es el IV, 23-11-2020 si es el I"),
        (r"por\s+la\s+(?:Quinta|Sexta)\s", date(2020, 11, 23), "?rige según los Títulos I o IV del DU 013-2020: 22-04-2020 si es el IV, 23-11-2020 si es el I"),
    ],
}

# Fecha que llevan mientras se arma el artículo las reformas que no rigen; ninguna versión sale con ella (_quitar_sin_regir)
SIN_REGIR = date(9000, 1, 1)
# Reformas publicadas que todavía no rigen porque falta el decreto del que dependen, o que se derogaron antes de regir. No
# cambian el texto: solo dejan su nota.
# Clave: número de la ley que reforma; valor: lo que debe decir la nota. Se quitan de aquí cuando sale ese decreto.
_REFORMAS_PENDIENTES: dict[str, str] = {
    # no consta ese reglamento: el SPIJ solo anota la publicación de su proyecto (RM 417-2024-VIVIENDA)
    "1533": r"publicaci[óo]n\s+en\s+el\s+diario\s+oficial\s+.El\s+Peruano.\s+del\s+decreto\s+supremo",
    "1595": r"siguientes\s+a\s+la\s+publicaci[óo]n\s+de\s+su\s+Reglamento",
    "1757": r"decreto\s+supremo\s+que\s+adec[úu]a\s+el\s+reglamento",
    "1222": "",
    "1236": "",
    # buscados el 25-12-2026 en el SPIJ, El Peruano y las páginas de la SUNAT sin que conste el acto del que dependen
    "1669": r"Resoluci[óo]n\s+de\s+Superintendencia",
    "32329": "reglamento",
    "32353": "reglamento",
    "1568": "reglamento",
    # el resto del DL 1542 ya rige; la derogación de los arts. 31 y 32 de la Ley 28008 espera el procedimiento de su art. 30
    "1542": r"procedimiento\s+se[ñn]alado\s+en\s+el\s+art[íi]culo\s+30",
}
# De las anteriores, las que se derogaron sin haber regido, con su razón
_NO_RIGIERON: dict[str, str] = {
    # exposición de motivos del DL 1290: «no ha entrado en vigencia pues estaba condicionada al emisión de su reglamento (no promulgado)»
    "1222": "el Decreto Legislativo 1222 dependía de unos reglamentos que no se publicaron, y el Decreto Legislativo 1290 lo derogó el 29-12-2016.",
    # su Primera Disposición Complementaria Final lo ata a la publicación del reglamento; no consta que se publicara
    "1236": "el Decreto Legislativo 1236 dependía de un reglamento que no consta publicado, y el Decreto Legislativo 1350 lo derogó desde el 01-03-2017.",
}


# Fechas de la reforma de cada artículo (vigencias/pe.yaml), para lo que no se puede decidir leyendo solo la nota
_POR_ARTICULO: dict[str, list[dict[str, Any]]] = yaml.safe_load((Path(__file__).parent / "vigencias" / "pe.yaml").read_text(encoding="utf-8"))
_DONDE = {"norma": "", "articulo": ""}  # el artículo que se está armando


def _vigencia_del_articulo(numero: str) -> dict[str, Any] | None:
    """La regla de ``pe.yaml`` para el cambio que la norma ``numero`` hizo al artículo que se está armando."""
    m = re.match(r"0*(\d+(?:-\d{4})?)(?!\d)", numero)
    reglas = [r for r in _POR_ARTICULO.get(m.group(1), []) if r["norma"] == _DONDE["norma"]] if m else []
    return next((r for r in reglas if _DONDE["articulo"] in str(r["articulos"]).split()), None) or next((r for r in reglas if r["articulos"] == "todos"), None)


def _vigencia_declarada(cuerpo: str) -> tuple[date | None, str] | None:
    nm = _NORMA_RE.search(cuerpo)  # la primera norma que nombra la nota es la que reforma
    if nm and (regla := _vigencia_del_articulo(nm.group(2))):
        rige = regla.get("rige")
        return SIN_REGIR if rige == "no rige" else rige, ("?" if regla.get("por_comprobar") else "") + regla.get("sustento", "")
    num = re.sub(r"^0+(?=\d{4,})", "", nm.group(2).upper()) if nm else ""
    for patron, fecha, sustento in _VIGENCIA_DECLARADA.get(num, []):
        if re.search(patron, cuerpo, re.IGNORECASE):
            return fecha, sustento
    return None


def _vencimiento(plazo: re.Match, publicada: date) -> date | None:
    """Primer día de vigencia de lo que rige «a los N días (o meses) de su publicación»: publicación + N, como lo contaron
    las fechas oficiales de la Ley 27287 (17-10-2000), la 27809 (07-10-2002), la 29571 (02-10-2010) y la 31112
    (14-06-2021). «Luego de N días» rige al día siguiente."""
    n = next((int(g) for g in plazo.group("n1", "n2", "n3") if g), None) or _NUM_LETRAS.get(_sin_tildes(plazo.group("letras")).lower().strip())
    if not n:
        return None
    vencido = 1 if re.search(r"\bluego\s+de\b", plazo.group(0), re.IGNORECASE) else 0
    if plazo.group("unidad").lower() != "meses":
        return publicada + timedelta(days=n + vencido)
    m = publicada.month - 1 + n
    anio, mes = publicada.year + m // 12, m % 12 + 1
    ultimo = (date(anio + mes // 12, mes % 12 + 1, 1) - timedelta(days=1)).day
    return date(anio, mes, min(publicada.day, ultimo)) + timedelta(days=vencido)


_NORMA_RE = re.compile(
    r"(Ley|Decreto Legislativo|Decreto Supremo|Decreto de Urgencia|Decreto Ley|Resoluci[óo]n[A-ZÁÉÍÓÚÑ .]*)\s+N[º°o.]*\s*(\d[\d\-A-Z/]*)",
    re.IGNORECASE,
)
_ACCION_RE = re.compile(
    r"^(?P<alcance>.+?)\s+(?P<accion>modificad[oa]s?|sustituid[oa]s?|derogad[oa]s?|incorporad[oa]s?|adicionad[oa]s?|agregad[oa]s?|"
    r"a[ñn]adid[oa]s?|incluid[oa]s?|eliminad[oa]s?|suprimid[oa]s?|dejad[oa]s?\s+sin\s+efecto|declarad[oa]s?\s+inconstitucional(?:es)?)"
    r"\s+(?:por|seg[úu]n|mediante)\b",
    re.IGNORECASE,
)
_RUIDO_RE = re.compile(
    r"^(?-i:(?=[A-ZÁÉÍÓÚ(]))(?:CONCORDANCIAS?\b|PROCESOS? CONSTITUCIONAL(?:ES)?\b|JURISPRUDENCIA\b|Enlace Web:|NOTA:|\(Incluye además)",
    re.IGNORECASE,
)
# El rótulo de la disposición que se incorpora en otra norma es texto de la ley («TRIGÉSIMA PRIMERA:»), no un encabezado de página
_ROTULO_CITADO_RE = re.compile(r"^[\"“«]?\s*(?:(?:VIG|TRIG|CUADRAG|QUINCUAG|D)[ÉE]CIM[OA]|(?:VIG|TRIG|CUADRAG|QUINCUAG)[ÉE]SIM[OA]|PRIMER[OA]|SEGUND[OA]|TERCER[OA]|CUART[OA]|QUINT[OA]|SEXT[OA]|S[ÉE]TIM[OA]|S[ÉE]PTIM[OA]|OCTAV[OA]|NOVEN[OA]|UND[ÉE]CIM[OA]|DUOD[ÉE]CIM[OA])(?:\s+[A-ZÁÉÍÓÚ]+)?\s*[:.]", re.IGNORECASE)
_ENTRADA_CONCORDANCIA_RE = re.compile(r"\[H\d+\]")
_ABREV_NORMA_RE = re.compile(
    r"^(?:CIRCULAR\s+N|Circular\s+N|R\.|D\.\s?S\.|D\.\s?Leg|D\.\s?Ley|D\.\s?U\.|LEY\b|Ley N|Res\.|RESOLUCI|R\.M\.|R\.S\.|R\.J\.|DIRECTIVA|Directiva|"
    r"Acuerdo\b|Ordenanza|Decreto Supremo|Decreto Legislativo|Resoluci[óo]n|Art\.\s?\d)"
)
# «…», «… ”.», «…”(1)», «…" (*) RECTIFICADO POR FE DE ERRATAS»
# «Ley Nº 31756, Art. 6 (Donación de órganos…) [H1350694]» fuera de su lista, o «D.L. Nº 25475, Art. 1, 3 y 21» sin enlace
_CONCORDANCIA_SUELTA_RE = re.compile(
    r"^(?:Ley|D\.\s?(?:L|S|U)\.|D\.\s?LEG\.?|D\.LEG\.|R\.\s?(?:SBS|SMV|M|S|N)\.?)\s*N[°º]\s*[\w.\-/]+,\s*Arts?\.\s*\d[\d ,y]*(?:\([^()]*\)\s*)?(?:\[H\d+\])?\s*$", re.IGNORECASE)
_CIERRE_COMILLA_RE = re.compile(r"[\"”»]\s*\.?\s*(?:\((?:\*+|\d{1,2})\)\s*)*(?:RECTIFICAD[OA] POR FE DE ERRATAS\s*)?$")


def _fecha(m: re.Match | None) -> date | None:
    if not m:
        return None
    try:
        g = m.groups()
        dia, anio = g[0], g[-1]
        mes = next(x for x in g[1:-1] if x).lower()
        anio = int(anio) + (0 if len(anio) == 4 else 1900 if int(anio) > 50 else 2000)  # «publicada el 06-05-99»
        return date(anio, int(mes) if mes.isdigit() else MESES[mes], int(dia))
    except (KeyError, ValueError):
        return None


def _estado_cerrada(hasta: date | None) -> str:
    """Una versión con sucesora sigue VIGENTE mientras la reforma no entre en vigencia (vacatio legis)."""
    return "VIGENTE" if hasta and hasta >= date.today() else "SUSTITUIDO"


def _sin_tildes(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


def slug_numero(numero: str) -> str:
    s = _sin_tildes(re.sub(r"(?<=\d-)[Ññ](?![A-Za-z])", "enie", numero)).lower()  # el 129-Ñ no es el 129-N
    s = re.sub(r"\s*-\s*", "-", s)
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return s or "unico"


def _es_mayusculas(linea: str) -> bool:
    letras = [c for c in linea if c.isalpha()]
    return len(letras) >= 4 and sum(c.isupper() for c in letras) / len(letras) > 0.85


@dataclass
class Evento:
    tipo: str  # modificacion | derogacion | incorporacion | nota
    total: bool
    fecha: date | None
    norma: str | None
    texto_nota: str
    texto_nuevo: list[str] | None = None  # líneas del texto que reemplaza (parcial) o que se incorpora


@dataclass
class Version:
    texto: str
    desde: date | None
    hasta: date | None = None
    estado: str = "VIGENTE"
    origen: str | None = None  # norma que introdujo esta versión
    requiere_cotejo: bool = False
    nota_vigencia: str | None = None  # de dónde sale la fecha cuando la nota de la fuente no la da
    titulo: str | None = None  # epígrafe de esta versión, si después cambió


@dataclass
class ArticuloConsolidado:
    numero: str
    slug: str
    titulo: str
    versiones: list[Version] = field(default_factory=list)
    notas: list[str] = field(default_factory=list)
    advertencias: list[str] = field(default_factory=list)
    ultima_fecha: date | None = None
    ultima_norma: str | None = None
    ruta_estructural: list[dict[str, str]] = field(default_factory=list)
    orden_documento: int | None = None


_ANULA_FRASES_RE = re.compile(r"(?i)^\W*frases?\s+declaradas?\s+inconstitucional|fundada\s+en\s+parte\s+la\s+demanda\s+de\s+inconstitucionalidad.*contra\s+el\s+presente\s+art[íi]culo")
_ESTRUCTURA_RE = re.compile(r"^(?:sub)?(?:cap[ií]tulo|t[ií]tulo|secci[oó]n|libro|subt[ií]tulo)\b", re.IGNORECASE)
_ESTRUCTURA_HDR_RE = re.compile(
    r"^(?P<nivel>LIBRO|SECCI[ÓO]N|T[ÍI]TULO|SUBT[ÍI]TULO|CAP[ÍI]TULO|SUBCAP[ÍI]TULO)\s+"
    r"(?P<id>PRELIMINAR|[ÚU]NICO|[IVXLCDM]+(?:\s*-\s*[A-Z])?|\d+(?:\s*-\s*[A-Z])?|"
    r"PRIMERO|SEGUNDO|TERCERO|CUARTO|QUINTO|SEXTO|S[ÉE]PTIMO|S[ÉE]TIMO|OCTAVO|NOVENO|D[ÉE]CIMO(?:\s+[A-ZÁÉÍÓÚÑ]+)?)"
    r"(?:\s*[:.\-–—]+\s*(?P<rotulo>.*))?$",
    re.IGNORECASE,
)
_ESTRUCTURA_RANK = {
    "libro": 1,
    "seccion": 2,
    "titulo": 3,
    "subtitulo": 4,
    "capitulo": 5,
    "subcapitulo": 6,
}
_LISTA_RE = re.compile(r"^(?:\d{1,3}[.)\-]|[a-z][.)]|[IVX]+[.)])\s")


# «cuyo texto es el siguiente», «El texto del numeral sustituido es el siguiente», «quedando redactado de la siguiente manera»
_ANUNCIA_TEXTO_RE = re.compile(
    r"(?:texto(?:\s+\w+){0,3}\s+es\s+el\s+siguiente|texto\s+queda\s+redactado\s+como\s+sigue|quedando\s+redactad[oa]\s+en\s+su\s+integridad\s+en\s+los\s+siguientes\s+t[ée]rminos|quedando\s+redactad[oa]s?\b.{0,60}?\s+de\s+la\s+siguiente\s+manera)\s*:?\s*$",
    re.IGNORECASE,
)
# «De conformidad con el Artículo 2 de la Ley N° 30708, publicada el …, se modifica el literal o) del artículo 243 …»
_CONFORMIDAD_MODIFICA_RE = re.compile(
    r"^De\s+conformidad\s+con\b.*?\bse\s+(?:modifica|sustituye)n?\s+(?P<alcance>.+)$", re.IGNORECASE
)
_PARTE_RE = re.compile(r"\b(?:parrafo|literal|inciso|numeral|acapite|epigrafe|extremo)", re.IGNORECASE)


# «la Cámara de⏎Diputados», «superen a⏎US$ 100»: el renglón se cortó a mitad de la frase
_RENGLON_CORTADO_RE = re.compile(
    r"(?<=[ ](?:de|la|el|al|en|su|un))\s*\n\s*(?=[A-ZÁÉÍÓÚÑ][\wáéíóúñ$])"
    r"|(?<=[ ](?:del|los|las|con|por|que|sus|una))\s*\n\s*(?=[A-ZÁÉÍÓÚÑ][\wáéíóúñ$])"
    r"|(?<=[ ]para)\s*\n\s*(?=[A-ZÁÉÍÓÚÑ][\wáéíóúñ$])"
    r"|(?<=[ ]a)\s*\n\s*(?=[A-ZÁÉÍÓÚÑ][\wáéíóúñ$])"
    r"|(?<=[a-záéíóúñ])[ \t]*\n\s*(?=\((?![ivx]+\))[a-záéíóúñ]{3,})"
)


def _info_nota(cuerpo: str) -> dict[str, Any]:
    """Clasifica una nota SPIJ."""
    cuerpo = re.sub(r"\s*\[H\d+\]\s*", " ", cuerpo).strip()  # «entra en vigencia [H1444482] a los…»
    # Dígitos que la fuente separa: «publicada el 0 6 mayo 1999», «publicada el 26 junio 201 3»
    cuerpo = re.sub(r"(publicad[oa]s?\s+el\s+)(\d)\s(\d)(?=\s+(?:de\s+)?[a-z]{4,})", r"\1\2\3", cuerpo, flags=re.IGNORECASE)
    cuerpo = re.sub(r"(publicad[oa]s?\s+el\s+\d{1,2}\s+(?:de\s+)?[a-z]{4,}\s+(?:de\s+)?)(\d{3})\s(\d)\b", r"\1\2\3", cuerpo, flags=re.IGNORECASE)
    cuerpo = re.sub(r"\bentr[óo] vigencia\b", "entró en vigencia", cuerpo)
    cuerpo = re.sub(r"\s*\(\*+\)\s*RECTIFICAD[OA]\s+POR\s+FE\s+DE\s+ERRATAS\s*$", "", cuerpo)
    cuerpo = re.sub(r"^(?:El|La)\s+(?:presente\s+)?((?:Art[íi]culo|Disposici[óo]n|T[íi]tulo|Cap[íi]tulo|P[áa]rrafo|In(?:ic|c)iso|Literal|Numeral)"
                    r"(?:\s+\w{1,3}\))?)\s+qued[óo]\s+(?=derogad)", r"\1 ", cuerpo, flags=re.IGNORECASE)  # «El presente Artículo quedó derogado por…»
    cuerpo = re.sub(r"^Posteriormente,?\s+de\s+conformidad\b", "De conformidad", cuerpo, flags=re.IGNORECASE)
    cuerpo = re.sub(r"^De conformidad al\b", "De conformidad con el", cuerpo)
    # «Artículo modificado al agregarse párrafo final de conformidad con el Artículo 2 de la Ley N° 28730»: se transcribe entero
    cuerpo = re.sub(r"^(Art[íi]culo\s+modificado)\s+al\s+agregarse\s+.{3,60}?\s+de\s+conformidad\s+con\b", r"\1 por", cuerpo, flags=re.IGNORECASE)
    # «Epígrafe precisado por el Artículo 56…, cuyo texto es el siguiente»: trae el nombre nuevo, es un cambio como los demás
    m = _ACCION_RE.match(re.sub(r"^(Ep[íi]grafe\s+)precisado(?=.*\btexto\s+es\s+el\s+siguiente\s*:?\s*$)", r"\1modificado", cuerpo, flags=re.IGNORECASE))
    fecha_pub = _fecha(_FECHA_PUB_RE.search(cuerpo))
    fecha_vig = _fecha(_FECHA_PRECISADA_RE.search(cuerpo) or _FECHA_VIG_RE.search(cuerpo))
    plazo = _PLAZO_VIG_RE.search(cuerpo)
    if not fecha_vig and plazo and fecha_pub:
        # Ley 27809, publicada el 08/08/2002 «a los sesenta (60) días siguientes» → vigente desde el 07/10/2002.
        fecha_vig = _vencimiento(plazo, fecha_pub)
    if not fecha_vig and fecha_pub and _PRIMER_DIA_MES_RE.search(cuerpo):
        fecha_vig = date(fecha_pub.year + fecha_pub.month // 12, fecha_pub.month % 12 + 1, 1)
    if declarada := _vigencia_declarada(cuerpo):
        fecha_vig = declarada[0] or fecha_vig
    if not fecha_vig and re.search(r"entr[aóá]\w*\s+en\s+(?:vigencia|vigor)\s+(?:desde\s+)?el\s+(?:mismo\s+)?d[íi]a\s+de\s+su\s+publicaci[óo]n", cuerpo, re.IGNORECASE):
        fecha_vig = fecha_pub
    vig = fecha_vig or (fecha_pub + timedelta(days=1) if fecha_pub else None)
    # Lo que dice el texto nuevo, o una segunda nota «(**)», no habla de la vigencia de esta reforma
    propia = re.split(r"\(\*{2,}\)|texto\s+es\s+el\s+siguiente|\d{4}\s*\.\s*[“\"]", cuerpo, maxsplit=1, flags=re.IGNORECASE)[0]
    nm = _NORMA_RE.search(cuerpo)
    pendiente = _REFORMAS_PENDIENTES.get(nm.group(2)) if nm else None
    pendiente = bool(pendiente is not None and re.search(pendiente, cuerpo, re.IGNORECASE))
    if pendiente or vig == SIN_REGIR:
        pendiente, vig = True, SIN_REGIR
    info: dict[str, Any] = {
        "pendiente": pendiente,
        "tipo": "nota",
        "total": False,
        "estructura": bool(_ESTRUCTURA_RE.match(cuerpo)),
        "epigrafe": False,
        "fecha": vig,
        "norma": f"{nm.group(1)} N° {nm.group(2)}" if nm else None,
        "sigue_texto": bool(_ANUNCIA_TEXTO_RE.search(cuerpo)),
        "texto": re.sub(r"\s*\[H\d+\]\s*", " ", cuerpo).strip(),
        # "La citada ley entra en vigencia a los 15 días de la adecuación…": fecha no computable → cotejo
        "fecha_incierta": bool(re.search(
            r"entr(?:a|ó|ar[áa])\s+en\s+(?:vigencia|vigor)|rige\s+a\s+partir|se\s+aplica\s+a\s+partir|a\s+partir\s+de\s+las\s+elecciones",
            propia, re.IGNORECASE)) and not fecha_vig
            and not re.search(  # «entra en vigencia al día siguiente de su publicación»: es la regla general
                r"entr\w+\s+en\s+(?:vigencia|vigor)\s+(?:a\s+partir\s+del|desde\s+el|al|el)\s+d[íi]a\s+siguiente\s+de\s+su\s+publicaci[óo]n(?!.*excepci)",
                cuerpo, re.IGNORECASE)
            # «…a los 360 días de su publicación; con excepción de …, que entran en vigencia al día siguiente»: dos fechas
            or bool(plazo and plazo.group("dentro"))  # «dentro de los 120 días»: pudo regir antes
            or bool(plazo and re.search(r"con\s+excepci[óo]n", cuerpo[plazo.end():], re.IGNORECASE)),
        "sustento": None,
    }
    if declarada:
        info["fecha_incierta"], info["sustento"] = declarada[1].startswith("?"), declarada[1].lstrip("?")
    if re.search(r"inconstitucional", cuerpo, re.IGNORECASE) and re.search(r"redacci[óo]n.*\bque\s+es\s+la\s+siguiente\s*:?\s*$", cuerpo, re.IGNORECASE):
        # El TC dejó sin efecto la reforma: vuelve el texto anterior, que la fuente transcribe a continuación
        info.update(tipo="modificacion", sigue_texto=True, restituye=True)
        return info
    if re.search(r"(?:recobrando|restituy\w+|recobra)\s+(?:la\s+)?vigencia\b.*(?:texto\s+es\s+el\s+siguiente|la\s+siguiente\s+redacci[óo]n)\s*:?\s*$|^Vigencia\s+restituida\s+por\b.*\btexto\s*:?\s*$", cuerpo, re.IGNORECASE):
        info.update(tipo="modificacion", total=True, sigue_texto=True, restituye=True)
        return info
    if re.search(r"(?:recobrando|restituy\w+|recobra)\s+(?:la\s+)?vigencia\b.*(?:texto\s+es\s+el\s+siguiente|la\s+siguiente\s+redacci[óo]n)\s*:?\s*$", cuerpo, re.IGNORECASE):
        # Se derogó la ley que lo había cambiado y se restituyó el texto anterior, que se transcribe a continuación
        info.update(tipo="modificacion", total=True, sigue_texto=True, restituye=True)
        return info
    if re.search(r"quedando\s+redactado\s+en\s+su\s+integridad\b", cuerpo, re.IGNORECASE) and info["sigue_texto"]:
        info.update(tipo="modificacion", total=True)
        return info
    if not info["sigue_texto"] and re.search(r"\bse\s+deroga\s+la\s+Ley\b[^,]{3,30},\s+la\s+misma\s+que\s+(?:sustitu[ií]a|modificaba)\s+el\s+Art[íi]culo\s+\d+(?:-[A-Z])?\s*\.?$", cuerpo, re.IGNORECASE):
        info.update(tipo="derogacion", total=True)  # cae el texto que esa ley había puesto; el anterior no revive (Código Civil, art. I)
        return info
    if mt := re.match(r"^Art[íi]culo\s+reubicado\s+y\s+(?:renumerado|reformado)\b", cuerpo, re.IGNORECASE):
        destino = re.search(r"\bcomo\s+art[íi]culo\s+(\d+(?:-[A-ZÑ])?)\b|\bpor\s+el\s+art[íi]culo\s+(\d+(?:-[A-ZÑ])?)\s*\(", cuerpo[mt.end():], re.IGNORECASE)
        info.update(tipo="derogacion", total=True, traslado=destino[1] or destino[2]) if destino else info.update(tipo="incorporacion", total=True)
        return info
    if info["sigue_texto"] and (mc := _CONFORMIDAD_MODIFICA_RE.match(cuerpo)):
        alcance = _sin_tildes(mc.group("alcance")).lower()
        info.update(tipo="modificacion", total=bool(re.match(r"el articulo\b", alcance)) and not _PARTE_RE.search(alcance))
        return info
    if not m or re.match(r"^(?:Mediante|Posteriormente|El\s+Art[íi]culo|Este\s+art[íi]culo)\b", cuerpo, re.IGNORECASE):
        return info
    if re.match(r"^De\s+conformidad\s+con\b", cuerpo, re.IGNORECASE) and not info["sigue_texto"] and not re.search(
        r"\bse\s+(?:modifica|sustituye|deroga|incorpora)n?\b", cuerpo, re.IGNORECASE
    ):
        return info  # regla de aplicación o excepción temporal: el texto del artículo no cambia
    alcance = _sin_tildes(m.group("alcance")).lower().strip()
    accion = _sin_tildes(m.group("accion")).lower()
    info["estructura"] = bool(_ESTRUCTURA_RE.match(alcance)) or alcance.startswith("denominacion")  # la del capítulo
    info["epigrafe"] = bool(re.match(r"^(?:epigrafe|sumilla|nombre|titulo\s+del\s+articulo)\b", alcance))
    info["total"] = bool(re.match(r"^(?:articulo|anexo|(?:(?:unica|primera|segunda|tercera|cuarta|quinta|sexta|setima|septima|octava|novena|decim\w+)\s+){0,2}disposicion)\b", alcance)) and "parrafo" not in alcance
    if re.search(r"quedando redactado el art[íi]culo\b", cuerpo, re.IGNORECASE):
        info["total"] = True  # se modificó un párrafo, pero la fuente transcribe el artículo entero
    info["alcance"] = alcance
    if accion.startswith(("modific", "sustitu")):
        info["tipo"] = "modificacion"
    elif accion.startswith(("derog", "elimin", "suprim", "dejad", "declarad")):
        info["tipo"] = "derogacion"
        info["inconstitucional"] = accion.startswith("declarad")  # deja de regir al día siguiente de publicado el fallo
        if alcance.startswith("frase"):
            info["tipo"] = "nota"  # la fuente no dice qué frases: el texto se conserva con su nota
    else:
        info["tipo"] = "incorporacion"
    return info


_NOTA_PARCIAL_RE = re.compile(
    r"^(?:\(\*+\)|\(\d{1,2}\))\s*(?:P[áa]rrafo|Numeral|In(?:ic|c)iso|Literal|Extremo|Ac[áa]pite|Ep[íi]grafe|Sumilla|Encabezado|Texto\s+modificad\w+|Nombre\s+modificad\w+|(?:Primer|Segundo|Tercer|Cuarto|Quinto|[ÚU]ltimo)\w*(?:\s+y\s+\w+)?\s+p[áa]rrafos?)\b",
    re.IGNORECASE,
)


def _quitar_sin_regir(art: ArticuloConsolidado) -> None:
    """Saca las versiones de reformas que no rigen, deja en su lugar la anterior y lo dice en la que queda."""
    _DONDE["articulo"] = art.slug
    if not any(v.desde and v.desde >= SIN_REGIR or v.hasta and v.hasta >= SIN_REGIR - timedelta(days=1) for v in art.versiones):
        return
    art.versiones = [v for v in art.versiones if not (v.desde and v.desde >= SIN_REGIR)]
    for v, sigue in zip(art.versiones, [*art.versiones[1:], None]):
        if v.hasta and v.hasta >= SIN_REGIR - timedelta(days=1):
            v.hasta = sigue.desde - timedelta(days=1) if sigue and sigue.desde else None
            v.estado = "SUSTITUIDO" if sigue else "VIGENTE"
    nota = next((n for n in reversed(art.notas) if _info_nota(n)["pendiente"]), None)
    if art.versiones and nota:
        razon = _NO_RIGIERON.get(_NORMA_RE.search(nota).group(2))
        propia = (_vigencia_del_articulo(_NORMA_RE.search(nota).group(2)) or {}).get("sustento")
        aviso = (f"{propia}." if propia else f"Una reforma publicada nunca llegó a regir: {razon}" if razon else "Hay una reforma publicada que no mostramos como vigente: depende de un acto que no consta publicado.")
        nota = re.sub(r",?\s*cuyo\s+texto\s+es\s+el\s+siguiente\s*:?.*$", "", nota, flags=re.DOTALL).strip()
        aviso += f" Nota de la fuente: «{nota}»"
        ult = art.versiones[-1]
        ult.nota_vigencia = f"{ult.nota_vigencia.rstrip()} {aviso}" if ult.nota_vigencia else aviso


def _anuncia_parte(lineas: list[str], i: int) -> bool:
    """¿La nota de lineas[i] modifica solo una parte del artículo?"""
    nota = lineas[i].strip()
    for ln in lineas[i + 1:i + 10]:
        if not ln.strip() or ln.strip()[0] in "\"“«(" or re.search(r"siguiente(?: manera)?\s*:?$", nota):
            break
        nota += " " + ln.strip()
    m = NOTA_RE.match(nota)
    if m and _CONFORMIDAD_MODIFICA_RE.match(_nota_cuerpo(m)):
        info = _info_nota(_nota_cuerpo(m))
        return info["tipo"] == "modificacion" and not info["total"]
    return bool(_NOTA_PARCIAL_RE.match(nota)) and not re.search(r"quedando redactado el art[íi]culo\b", nota, re.IGNORECASE)


_CAPITULO_NUEVO = "\u2060"  # marca invisible: el renglón es el rótulo de un capítulo que se incorpora, no texto del artículo anterior


def _bloques(lineas: list[str]) -> list[tuple[re.Match, list[str], list[dict[str, str]]]]:
    out: list[tuple[re.Match, list[str], list[dict[str, str]]]] = []
    actual: tuple[re.Match, list[str], list[dict[str, str]]] | None = None
    tras_nota_parcial = False  # la reforma de un párrafo transcribe a veces el encabezado: «"Artículo 104. El…»
    stack: list[dict[str, str]] = []
    n_lineas = len(lineas)
    for idx, ln in enumerate(lineas):
        st = ln.strip()
        m = HEADING_RE.match(ln)
        if m and actual and tras_nota_parcial and m.group("q") and slug_numero(m.group("num")) == slug_numero(actual[0].group("num")):
            actual[1].append(ln)  # texto del párrafo sustituto: sigue dentro del mismo artículo
            tras_nota_parcial = False
            continue
        if NOTA_RE.match(st):
            tras_nota_parcial = _anuncia_parte(lineas, idx)
        elif (st and st[0] in "\"“«") or m:
            tras_nota_parcial = False

        # Rastrear encabezados estructurales (Libro / Sección / Título / Capítulo / Subcapítulo) fuera de citas y notas
        if not m and st and st[0] not in "\"“«(" and not NOTA_RE.match(st):
            me = _ESTRUCTURA_HDR_RE.match(st)
            if me and len(st) <= 160:
                nivel = _sin_tildes(me.group("nivel")).lower()
                eid = slug_numero(me.group("id"))
                rotulo = (me.group("rotulo") or "").replace(_CAPITULO_NUEVO, "").strip().strip(".-–— ")
                if not rotulo:
                    j = idx + 1
                    while j < n_lineas and not lineas[j].strip():
                        j += 1
                    if j < n_lineas:
                        nxt = lineas[j].strip()
                        if (
                            len(nxt) <= 140
                            and nxt[0] not in "\"“«("
                            and not HEADING_RE.match(nxt)
                            and not NOTA_RE.match(nxt)
                            and not _ESTRUCTURA_HDR_RE.match(nxt)
                            and not _RUIDO_RE.match(nxt)
                            and not _LISTA_RE.match(nxt)
                            and not nxt.endswith(";")
                        ):
                            rotulo = MARCA_RE.sub("", nxt).strip().strip(".-–— ")
                rank = _ESTRUCTURA_RANK.get(nivel, 99)
                stack = [x for x in stack if _ESTRUCTURA_RANK.get(x["nivel"], 99) < rank]
                stack.append({"nivel": nivel, "id": eid, "rotulo": rotulo or f"{nivel.capitalize()} {eid.upper()}"})

        if m:
            if actual:
                out.append(actual)
            ruta = [dict(x) for x in stack] if not m.group("num").startswith("APROB-") else []
            actual = (m, [], ruta)
        elif actual and not (_CAPITULO_NUEVO in ln):
            actual[1].append(ln)
    if actual:
        out.append(actual)
    return out


# Determinantes que el SPIJ a veces deja solos al final del encabezado ("Artículo 104.- El").
_PALABRAS_SUELTAS = {"El", "La", "Los", "Las", "Lo", "Un", "Una", "Unos", "Unas", "Toda", "Todo", "Todos", "Todas"}


def tilde_ion(t: str) -> str:
    """«Direccion» → «Dirección»: los epígrafes en mayúsculas de la fuente van sin tilde."""
    return re.sub(r"(?<=[a-zñ][cs])ion\b", "ión", t)


def _titulo_y_cuerpo(rest: str) -> tuple[str, list[str]]:
    r = rest.strip()
    r = re.sub(r"\s*\(\*+\)\s*RECTIFICAD[OA] POR FE DE ERRATAS\s*\.?", "", r, flags=re.IGNORECASE).strip()
    marcado = bool(MARCA_RE.search(r))
    r_sin = MARCA_RE.sub("", r).strip().rstrip("\"”»").strip()
    limpio = r_sin.rstrip(".-–— ").strip()
    if not limpio:
        return "", (["(*)"] if marcado else [])
    m_lmv = re.match(r"^([A-ZÁÉÍÓÚÑ][^.:;]{1,90}?)\s*\.-\s*(\S.*)$", r)
    if m_lmv:  # "Finalidad.- El Registro es aquel…"
        return m_lmv.group(1).strip(), [m_lmv.group(2)]
    if _es_mayusculas(limpio) and len(limpio) <= 300:  # "ALCANCE DE LA PROHIBICIÓN."
        t = limpio.rstrip(". ")
        t = t[:1] + t[1:].lower()
        return tilde_ion(t), (["(*)"] if marcado else [])  # las mayúsculas de la fuente van sin tilde
    if limpio in _PALABRAS_SUELTAS:  # "Artículo 104.- El" + salto + "Congreso puede…": es el inicio del cuerpo
        return "", [r_sin]
    if re.match(r"(?:El|La|Los|Las)\s+que\b", limpio) or re.search(r"\bser[áa]n?\s+reprimid", limpio):
        return "", [r]  # «El que causa daño… no mayor de tres (*)»: es el delito, aunque le falte el punto final
    es_titulo = len(limpio) <= 240 and (r_sin.endswith((".-", "-")) or not re.search(r"[.;:,]\d?$", r_sin))  # «…al Tesoro Público.0»
    if es_titulo:
        return limpio, (["(*)"] if marcado else [])
    return "", [r]


def _epigrafe_con_punto(primeras: list[str], siguientes: list[str]) -> tuple[str, list[str]]:
    """«Artículo 52-A.- Examen de forma.» y el texto en la línea de abajo, sin línea en blanco: la frase es el epígrafe."""
    frase = primeras[0].strip() if len(primeras) == 1 else ""
    if (
        re.fullmatch(r"[A-ZÁÉÍÓÚÑ][^.,:;]{3,140}\.", frase)
        and siguientes and re.match(r"[\"“«]?[A-ZÁÉÍÓÚÑ]", siguientes[0].strip())
        and not re.search(r"(?i)\b(?:es|son|será|serán|se considera|debe|deben|puede|pueden|tiene|tienen|rige|entra)\b|^\w+[ae]n?se\b|\bse\b", frase)
    ):
        return frase.rstrip("."), []
    return "", primeras


def _epigrafe_debajo(siguientes: list[str]) -> tuple[str, int]:
    """«"Artículo 69.» y, en el renglón de abajo, «Rehabilitación automática»: devuelve el epígrafe y cuántos renglones ocupa."""
    escritas = [(k, x.strip()) for k, x in enumerate(siguientes) if x.strip()][:2]
    if len(escritas) < 2:
        return "", 0
    (k, linea), (_, despues) = escritas
    limpio = MARCA_RE.sub("", linea).strip()
    if (
        limpio == linea and re.fullmatch(r"[A-ZÁÉÍÓÚÑ][^.;:\"“”«»]{4,140}:?", linea) and not NOTA_RE.match(despues)
        and re.match(r"[\"“«]?\s*(?:[A-ZÁÉÍÓÚÑ]|\d+[.)\-])", despues) and not (linea.endswith(":") and (_LISTA_RE.match(despues) or len(linea) > 70))
        and not re.match(r"(?:El|La|Los|Las)\s+que\b", linea) and not re.search(r"\b(?:será|serán|puede|pueden|debe|deben|está|están|tiene|tienen)\b", linea)
        and not _ESTRUCTURA_HDR_RE.match(linea) and not _RUIDO_RE.match(linea)
    ):
        return linea.rstrip(": "), k + 1
    return "", 0


def _separar_sumilla_siguiente(cuerpo: list[str]) -> tuple[list[str], str]:
    """En el Código Civil la sumilla del artículo siguiente va en la línea previa al encabezado."""
    while cuerpo and not cuerpo[-1].strip():
        cuerpo = cuerpo[:-1]
    if not cuerpo:
        return cuerpo, ""
    raw_ult = cuerpo[-1].strip()
    # Si cierra una cita modificatoria ("...persona jurídica”"), pertenece al cuerpo del artículo, no a la sumilla siguiente.
    if _CIERRE_COMILLA_RE.search(raw_ult):
        return cuerpo, ""
    # «CAPÍTULO II⏎Condiciones especiales para la adquisición…»: es el nombre del capítulo
    if (previa := next((x.strip() for x in reversed(cuerpo[:-1]) if x.strip()), "")) and (me := _ESTRUCTURA_HDR_RE.match(previa)) and not me.group("rotulo") and me.group("id").upper() != "PRELIMINAR" and not raw_ult.endswith("."):
        return cuerpo[:-1], ""
    ult = raw_ult.strip("\"“”«»").strip()
    if (
        ult
        and ult[:1].isupper()
        and len(ult) <= 140
        and not NOTA_RE.match(ult)
        and not _CONCORDANCIA_SUELTA_RE.match(ult)
        and not _es_mayusculas(ult)
        and not re.search(r"[.;:,)\]]$", ult)
        and not MARCA_RE.search(cuerpo[-1])
        and not _LISTA_RE.match(ult)
        and not re.search(r"\[H\d+\]", cuerpo[-1])
    ):
        return cuerpo[:-1], ult
    return cuerpo, ""


_ROTULO_LINEA_RE = re.compile(
    r"^\s*[\"“«]?\s*(?P<r>\d+\s*[.\-]\s*[A-Z]\s*\.\s*\d+|\d+\s*-\s*[A-Z](?=[.)])|[a-zñ]\.\s*[\-–]|[a-zñ]\.\d+(?=\))|[a-zñ]{1,2}[.)]|\([a-zñ]{1,2}\)|\d+\.\d+(?:\.\d+)*[.)\-]?"
    r"|\d+\s*\.\s*[\-–]|\d+\s*[.)\-]|[IVXLCDM]+[.)]|[A-Z][.)])(?:[.)]?(?:\s|$)|(?<=[.)])(?=[A-ZÁÉÍÓÚÑ][a-záéíóúñ]))"
)


def _rotulo_norm(linea: str) -> str | None:
    """Rótulo de un inciso en forma comparable: «9-A.9.» y «9.A.9» → «9a9»; «c.» y «c)» → «c)»; «A.» → «A)»."""
    m = _ROTULO_LINEA_RE.match(linea)
    if not m:
        return None
    tok = re.sub(r"\s+", "", m.group("r"))
    if re.match(r"\d+[.\-]?[A-Z]", tok):
        return re.sub(r"[.\-]", "", tok).lower()
    if tok[0].isdigit():
        return tok.rstrip(".-–)")
    return tok.strip("().-–") + ")"


def _signo_rotulo(linea: str) -> str:
    m = _ROTULO_LINEA_RE.match(linea)
    return re.sub(r"[\w\s]", "", m.group("r"))[-1:] if m else ""


def _rotulo_siguiente(rot: str) -> str | None:
    """«7» → «8», «66.7» → «66.8», «c)» → «d)»."""
    if m := re.match(r"^(.*?)(\d+)$", rot):
        return f"{m.group(1)}{int(m.group(2)) + 1}"
    if re.fullmatch(r"[a-yA-Y]\)", rot):
        return chr(ord(rot[0]) + 1) + ")"
    return None


def _comillas_abiertas(texto: str) -> int:
    """Comillas que se abrieron dentro del texto y siguen sin cerrar."""
    n = 0
    for m in re.finditer(r"[“«]|[”»]|\"", texto):
        c = m.group(0)
        if c == '"':
            antes, despues = texto[m.start() - 1:m.start()], texto[m.end():m.end() + 1]
            abre = (not antes or antes in " (\n") and bool(despues.strip())
        else:
            abre = c in "“«"
        n = n + 1 if abre else max(0, n - 1)
    return n


def _cierra_cita(previas: list[str], ln: str) -> bool:
    """¿La línea cierra el texto citado que empezó en `previas` (o en ella misma), y no una cita interior?"""
    m = _CIERRE_COMILLA_RE.search(ln)
    if not m or re.match(r"^\s*[\"“«]\s*$", ln) and not previas:
        return False
    dentro = re.sub(r"^\s*(?:(?:\d+|[a-zñ])[.)]\s*)?[\"“«]", "", "\n".join([*previas, ln[:m.start()]]), count=1)
    return _comillas_abiertas(dentro) == 0


def _texto_entre_comillas(lineas: list[str], i: int, varios: bool = False) -> tuple[list[str], int, bool]:
    """Desde lineas[i] (que abre comillas) hasta la línea que cierra comillas. → (líneas, siguiente_i, cerrado)."""
    out: list[str] = []
    j = i
    while j < len(lineas):
        ln = lineas[j]
        cierra = _cierra_cita(out, ln)
        out.append(ln)
        if cierra:
            return out, j + 1, True
        j += 1
        if j < len(lineas) and (NOTA_RE.match(lineas[j].strip()) or _RUIDO_RE.match(lineas[j].strip())):
            break
    # Sin cierre: si más abajo empieza el inciso que sigue al citado, ahí terminaba el texto nuevo
    rot = _rotulo_norm(out[0]) if out else None
    sig = _rotulo_siguiente(rot) if rot and not varios else None  # «Numerales 21 al 51»: el 22 sigue siendo texto nuevo
    vistos: set[str] = set()
    for k in range(1, len(out)):
        rk = _rotulo_norm(out[k])
        if rk and rk == sig and not vistos & {"1", "a)", "i)"}:
            return out[:k], i + k, True
        if rk:
            vistos.add(rk)
    return out, j, False


def _continua_cita(lineas: list[str], i: int, primera: str) -> bool:
    """Una nota interrumpió un texto citado: ¿sigue después de ella y se cierra más abajo?"""
    rot = _rotulo_norm(primera)
    sig = _rotulo_siguiente(rot) if rot else None
    tras_nota = False
    previas: list[str] = []
    while i < len(lineas):
        st = lineas[i].strip()
        if not st:
            i += 1
        elif NOTA_RE.match(st):
            tras_nota = True
            i += 1
        elif tras_nota and st[0] not in "\"“«":
            # renglones de la propia nota, hasta el texto que anuncia; si no anuncia ninguno, ya es texto normativo
            hay = next((k for k in range(i, min(i + 12, len(lineas))) if lineas[k].strip()[:1] in ("\"", "“", "«")), None)
            anuncia = hay is not None and any(re.search(r"siguiente\s*:?\s*$", x, re.IGNORECASE) for x in lineas[i - 1:hay])
            i, tras_nota = (hay, True) if anuncia else (i, False)
        elif tras_nota:
            _, i, _ = _texto_entre_comillas(lineas, i)
            tras_nota = False
        elif st[0] in "\"“«" or HEADING_RE.match(st) or (sig and _rotulo_norm(st) == sig):
            return False
        else:
            if _CIERRE_COMILLA_RE.search(st) and _comillas_abiertas("\n".join([*previas, st[:_CIERRE_COMILLA_RE.search(st).start()]])) == 0:
                return True
            previas.append(st)
            i += 1
    return False


class _Linea(str):
    """Renglón que introdujo una modificación (`ev`), para poder retirar entero lo que esta agregó."""

    ev: int = -1


def _marcar(lineas: list[str], ev: int) -> list[str]:
    out: list[str] = []
    for ln in lineas:
        if ln.startswith("\x00EVT"):
            out.append(ln)
            continue
        x = _Linea(ln)
        x.ev = ev
        out.append(x)
    return out


def _quitar_cierre_suelto(s: str) -> str:
    """«…de su titular”.» → «…de su titular.»: comilla que cerraba la cita de la modificación, no parte del texto."""
    m = re.search(r"\s*[\"”»]\s*(\.?)$", s)
    if not m or not m.group(1) or _comillas_abiertas(re.sub(r"^[\"“«]\s*", "", s[:m.start()])) > 0:
        return s
    base = s[:m.start()].rstrip()
    return base if re.search(r"[.;:,]$", base) else base + "."


def sin_cierre_suelto(texto: str) -> str:
    """Quita del final del artículo la comilla que cerraba la cita de la ley que lo aprobó o modificó, si aquí nada la abre."""
    t = texto.rstrip()
    m = re.search(r"\s*([”»\"])\s*\.?$", t)
    if not m or (t.count('"') % 2 == 0 if m[1] == '"' else t.count("”" if m[1] == "”" else "»") <= t.count("“" if m[1] == "”" else "«")):
        return texto
    base = t[:m.start()].rstrip()
    return base if re.search(r"[.;:,\"”»]$", base) else base + "."


# Los TUO cierran cada artículo diciendo de dónde salió: «(Artículo 27 según el texto original del Decreto Legislativo Nº 1034)»
_PROCEDENCIA_RE = re.compile(
    r"^\((?:Art[íi]culo\s+\S+\s+según\s+el\s+texto\s+(?:original\s+)?de|El\s+texto\s+de(?:l|\s+la|\s+los)\s[^\n]*\bfue\s+(?:modificad|incorporad|sustituid|agregad))[^\n]*\)\.?$",
    re.IGNORECASE)


def _limpiar(lineas: list[str]) -> str:
    lineas = [ln for ln in lineas if not _PROCEDENCIA_RE.match(ln.strip())]
    out: list[str] = []
    for ln in lineas:
        s = ln.strip()
        if not s:
            if out and out[-1] != "":
                out.append("")
            continue
        if re.search(r"Style Definitions|mso-|^Normal$|^false false", s):
            break
        if out and out[-1] and re.fullmatch(r"[A-ZÁÉÍÓÚÑ]{4,}[.,;]?", s) and re.search(r"\b(?:de|del|la|el|los|las|al|y|e|por|en|con|ante)$", out[-1]):
            out[-1] += " " + s  # «…el Consejo Directivo del / INDECOPI.»: renglón cortado, no un encabezado
            continue
        if _RUIDO_RE.match(s) or (_es_mayusculas(s) and len(s) < 90 and not _ROTULO_CITADO_RE.match(s) and not re.match(r"^[\"“«]?\s*(?:\d|[a-z]\)|[A-HJ-UWYZ]\.\s)|.*\bS/", s)):
            continue
        s = MARCA_RE.sub("", s)
        s = re.sub(r"\(\*+\)", "", s)
        s = re.sub(r"\s*RECTIFICADO POR FE DE ERRATAS\s*", " ", s, flags=re.IGNORECASE)
        s = re.sub(r"\s*\[H\d+\]\s*", " ", s)
        s = _quitar_cierre_suelto(s.strip()).strip("\"“”«»").strip()
        if not s:
            continue
        # Unir renglones cortados (textos recientes del SPIJ vienen con saltos de línea duros)
        prev_i = len(out) - 1
        j = prev_i - 1 if out and out[-1] == "" else prev_i
        if j >= 0 and (
            out[j] in _PALABRAS_SUELTAS
            or re.fullmatch(r"(?:\d+(?:\.\d+)*[.)\-]?|[a-zñ]\)|\([a-zñ]\)|[IVXLCDM]+\.)", out[j])
            or re.fullmatch(r"Art[íi]culo", out[j], re.IGNORECASE)
        ):  # "El" + "Congreso puede…" o "32.2." + "La apelación…" → unidos en la misma línea
            del out[j + 1:]
            out[j] = out[j] + " " + s
            continue
        if out and out[-1] == "" and len(out) >= 2 and s[:1].islower() and not _LISTA_RE.match(s) \
                and not re.search(r"[.:;]$", out[-2]):
            out.pop()
            prev_i = len(out) - 1
        if prev_i >= 0 and out[prev_i] and s[:1].islower() and not _LISTA_RE.match(s) \
                and not re.search(r"[.:;]$", out[prev_i]):
            out[prev_i] = out[prev_i] + " " + s
            continue
        if len(s) >= 80 and s == next((x for x in reversed(out) if x), None):
            continue  # el SPIJ repite el párrafo al incorporar la sumilla del artículo
        if not out and not any(re.match(r"[-–]\s", x.strip()) for x in lineas if x.strip() and x is not ln):
            s = re.sub(r"^[-–]\s+(?=[A-ZÁÉÍÓÚÑ])", "", s)  # «Artículo 395.⏎- El Juez…»: la raya es del encabezado
        out.append(s)
    # Encabezados de sección/libro en minúsculas que quedaron al final ("Sucesión en General")
    if out:  # «…del mercado de valores.” Capítulo II»
        out[-1] = re.sub(r"(?<=[.”\"»])\s*(?:Cap[íi]tulo|T[íi]tulo|Secci[óo]n|Subcap[íi]tulo)\s+[IVXLC]+$", "", out[-1])
        out[-1] = _quitar_cierre_suelto(out[-1])
    # «Del procedimiento trilateral… / (Denominación modificada por el artículo 3 del…)»: el título de lo que sigue y su nota
    while out and out[-1] == "":
        out.pop()
    if len(out) > 3 and re.fullmatch(r"\((?:Denominaci[óo]n|T[íi]tulo|Cap[íi]tulo|Subcap[íi]tulo|Secci[óo]n)\s+(?:modificad|incorporad|agregad|sustituid|según)[^\n]*\)\.?", out[-1], re.IGNORECASE):
        out.pop()
        while out and out[-1] == "":
            out.pop()
        if out and not re.search(r"[.;:)\]”\"]$", out[-1]) and not _LISTA_RE.match(out[-1]):
            out.pop()
    while out and (out[-1] == "" or (
        len(out) > 1 and len(out[-1]) >= 20 and _es_mayusculas(out[-1]) and not re.search(r"[.;:]$|\d", out[-1])
    ) or (
        len(out[-1]) < 70 and out[-1][:1].isupper() and not re.search(r"[.;:)\]]$", out[-1])
        and not _LISTA_RE.match(out[-1]) and len(out) > 1
    )):
        out.pop()
    return sin_cierre_suelto("\n".join(out).strip())


_ROTULO_RE = re.compile(r"^\s*([a-zñ]{1,2}\)|\d+(?:\.\d+)*\s*[.)\-]|[IVX]+[.)])\s")


_ELIPSIS = r"[(\[]\s*(?:\.\s*\.\s*\.|…)\s*[)\]]"


_ROTULO_FUSION_RE = re.compile(r"^\s*([a-zñ]\.\d+[.)]?|[a-zñ]{1,2}[.)]|\([a-zñ]{1,2}\)|\d+(?:\.\d+)*\s*[.)\-]|\d+(?:\.\d+)+|[IVX]+[.)])\s")
_SOLO_ELIPSIS_RE = re.compile(rf"^\W*{_ELIPSIS}\W*$")


def _parecido(a: str, b: str) -> float:
    pa, pb = re.findall(r"\w+", a.lower()), re.findall(r"\w+", b.lower())
    corto = min(len(pa), len(pb))
    if corto >= 8 and pa[:corto] == pb[:corto]:  # el mismo párrafo con algo agregado al final
        return 1.0
    return SequenceMatcher(None, pa, pb, autojunk=False).ratio()


def _niveles(lineas: list[str]) -> list[tuple[str, tuple[str, ...]] | None]:
    """Para cada renglón con rótulo, su clave («44.8», «a») y los tipos de rótulo que lo contienen, con el suyo al final."""
    salida: list[tuple[str, tuple[str, ...]] | None] = []
    pila: list[str] = []
    letra = ""
    for ln in lineas:
        m = _ROTULO_FUSION_RE.match(ln.strip())
        if not m:
            salida.append(None)
            continue
        clave = re.sub(r"[\s()\-]|[.)]+$", "", m.group(1)).rstrip(".)")
        if re.fullmatch(r"\d+(?:\.\d+)*", clave):
            tipo = f"num{clave.count('.')}"
        elif re.fullmatch(r"[a-zñ]\.\d+", clave):
            tipo = "letra.num"
        elif re.fullmatch(r"[ivx]+", clave) and not (len(clave) == 1 and letra and ord(clave) - ord(letra) in (1, 2)):
            tipo = "romano"
        elif clave.isupper():
            tipo = "ROMANO"
        else:
            tipo, letra = "letra", clave[-1]
        if tipo in pila:
            del pila[pila.index(tipo) + 1 :]
        else:
            pila.append(tipo)
        if tipo.startswith("num"):
            letra = ""
        salida.append((clave, tuple(pila)))
    return salida


def _fusionar_parcial(previo: str, nuevo: str) -> tuple[str, list[str]]:
    """Aplica una modificación transcrita con «(...)»: cada inciso va al suyo por el rótulo y cada párrafo suelto, al que más se le parece.

    El inciso que la ley copia sin «(...)» dentro se cambia entero, con todo lo que tenía debajo.
    Devuelve también los párrafos que no se supo dónde poner: si hay alguno, el texto fusionado no sirve.
    """
    out = [x for x in previo.split("\n")]
    nuevas = [x.strip() for x in nuevo.split("\n") if x.strip()]
    niv = _niveles(nuevas)
    sin_lugar: list[str] = []
    desde = 0  # «4. El Ministerio del Interior⏎[…]⏎e) …»: la e) se busca después del 4
    puestos: dict[tuple[str, ...], int] = {}  # dónde quedó el último inciso de cada nivel
    encima: tuple[int, int] | None = None  # el inciso recién puesto y dónde termina: los párrafos que le siguen son suyos
    k = 0
    while k < len(nuevas):
        s = nuevas[k]
        if _SOLO_ELIPSIS_RE.match(s) or (niv[k] and re.fullmatch(rf"\s*{_ELIPSIS}\W*", _ROTULO_FUSION_RE.sub("", s, count=1).lstrip(".)- "))):
            encima = None
            k += 1
            continue
        if not niv[k]:
            a, b = encima or (0, len(out))
            candidatos = [(_parecido(s, out[i]), i) for i in range(a, min(b, len(out))) if out[i].strip() and not _ROTULO_FUSION_RE.match(out[i])]
            mejor = max(candidatos, default=(0, 0))
            if mejor[0] >= 0.5:
                out[mejor[1]] = s
                desde = mejor[1] + 1
                encima = (mejor[1] + 1, b) if encima else None
            elif encima:
                out.insert(a, s)
                encima = (a + 1, b + 1)
            else:
                sin_lugar.append(s)
            k += 1
            continue
        clave, pila = niv[k]
        viejos = _niveles(out)
        iguales = [i for i, x in enumerate(viejos) if x and x[0] == clave]
        padre = puestos.get(pila[:-1])
        if padre is not None:  # «10. Monitoreo…⏎(…)⏎a) …»: la a) es la del 10
            fin_p = next((i for i in range(padre + 1, len(out)) if viejos[i] and viejos[i][1][-1] in pila[:-1]), len(out))
            iguales = [i for i in iguales if padre < i < fin_p]
        idx = next((i for i in iguales if i >= desde), iguales[0] if iguales else None)
        # lo que la ley copia de este inciso: hasta otro de su mismo nivel o de uno superior
        fin_n = next((j for j in range(k + 1, len(nuevas)) if niv[j] and niv[j][1][-1] in pila), len(nuevas))
        corte = next((j for j in range(k + 1, fin_n) if _SOLO_ELIPSIS_RE.match(nuevas[j]) or re.search(rf"{_ELIPSIS}\W*$", nuevas[j])), None)
        if idx is None:  # inciso nuevo: después del último de su nivel que va antes
            hermanos = [i for i, x in enumerate(viejos) if x and x[1][-1] == pila[-1] and i >= desde - 1 and (padre is None or padre < i < fin_p)]
            if padre is not None and not hermanos:
                out[fin_p:fin_p] = ["", s]
                idx = fin_p + 1
            elif hermanos and (cierre := next((i for i in range(hermanos[-1] + 1, len(out)) if viejos[i] and viejos[i][1][-1] in viejos[hermanos[-1]][1]), None)):
                out[cierre:cierre] = [s, ""]
                idx = cierre
            else:
                out += ["", s]
                idx = len(out) - 1
            puestos = {p: i for p, i in puestos.items() if len(p) < len(pila)} | {pila: idx}
            desde, encima = idx + 1, (idx + 1, idx + 1)
            k += 1
            continue
        puestos = {p: i for p, i in puestos.items() if len(p) < len(pila)} | {pila: idx}
        pila_v = viejos[idx][1]
        fin_v = next((i for i in range(idx + 1, len(out)) if viejos[i] and viejos[i][1][-1] in pila_v), len(out))
        hermano = fin_v < len(out) and viejos[fin_v][1][-1] == pila_v[-1]
        ultimo_corte = corte is not None and corte == fin_n - 1 and _SOLO_ELIPSIS_RE.match(nuevas[corte]) and fin_n == len(nuevas)
        # «(...)» al final de todo: puede ser del artículo o de este inciso. Es del artículo si la ley ya copió todos los incisos que este tenía dentro
        dentro_v, dentro_n = {x[0] for x in viejos[idx + 1 : fin_v] if x}, {x[0] for x in niv[k + 1 : corte or fin_n] if x}
        if corte is None or (ultimo_corte and dentro_n and dentro_v <= dentro_n):
            tope = corte if corte is not None else fin_n
            bloque = nuevas[k:tope]
            # si no lo cierra otro inciso igual, los párrafos sueltos del final pueden ser del artículo y no del inciso: se quedan
            quedan = [] if hermano else [out[i] for i in range(idx + 1, fin_v) if out[i].strip() and not viejos[i] and i > max((j for j in range(idx, fin_v) if viejos[j]), default=idx)
                                         and max((_parecido(out[i], x) for x in bloque), default=0) < 0.5]
            nuevo_bloque = [y for x in [*bloque, *quedan] for y in (x, "")]
            out[idx:fin_v] = nuevo_bloque
            desde, encima = idx + 2 * len(bloque), None
            k = tope
            continue
        out[idx] = s
        desde, encima = idx + 1, (idx + 1, fin_v)
        k += 1
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip("\n"), sin_lugar


_REFORMA_ANOTADA_RE = re.compile(
    r"^De conformidad con\b.*?\bse\s+(?:(?:dispone|dispuso)\s+(?:la\s+)?(?:modific|derog|incorpor|sustit|elimin)\w*|(?:modific|derog|incorpor|sustituy|elimin)an?)\s+(?P<que>.+)",
    re.IGNORECASE | re.DOTALL)


_INCISO_RE = re.compile(r"^(\d+(?:\.\d+)*\s*[.)]|[a-zñ]{1,2}[.)])\s")


def inciso_repetido(texto: str) -> str | None:
    """Rótulo de un inciso escrito dos veces seguidas con casi las mismas palabras: una reforma que quedó junto a lo que reemplaza."""
    previo: tuple[str, str] | None = None
    for p in (x.strip() for x in texto.split("\n")):
        m = _INCISO_RE.match(p)
        if not m:
            continue
        if previo and previo[0] == m.group(1):
            a, b = previo[1][:300].lower().split(), p[:300].lower().split()
            if min(len(a), len(b)) > 3 and SequenceMatcher(None, a, b, autojunk=False).ratio() > 0.4:
                return m.group(1)
        previo = (m.group(1), p)
    return None


def _avisar_reforma_sin_texto(art: ArticuloConsolidado) -> None:
    """La nota dice que una ley cambió el artículo y ninguna versión lo recoge: el texto que se muestra puede no ser el vigente."""
    for nota in art.notas:
        m, publicada = _REFORMA_ANOTADA_RE.match(nota), _fecha(_FECHA_PUB_RE.search(nota))
        if not m or not publicada or art.versiones[-1].estado == "DEROGADO" or any(v.desde and v.desde >= publicada and v.origen for v in art.versiones):
            continue
        que = _sin_tildes(m.group("que")).lower()
        if not re.search(r"\bcorrespondiendo\b|\b(?:presente|citado)\s+(?:articulo|disposicion|numeral|literal|parrafo|inciso)|\btabla\b|\ba?l?\s*articulo\s+" + re.escape(art.numero.lower()) + r"\b", que[:400]):
            continue
        if re.search(r"^(?:la\s+)?denominacion|no propone el texto", que):
            continue
        ult = art.versiones[-1]
        ult.requiere_cotejo = True
        aviso = f"La fuente anota una reforma publicada el {publicada:%d-%m-%Y} y no dice si este texto ya la recoge. Nota de la fuente: «{nota.strip()}»"
        ult.nota_vigencia = f"{ult.nota_vigencia.rstrip()} {aviso}" if ult.nota_vigencia else aviso
        art.advertencias.append("Reforma anotada por la fuente sin texto nuevo.")


def _quitar_cola_estructural(lineas: list[str]) -> list[str]:
    """Quita encabezados de capítulo incorporados que quedaron al final del bloque del artículo previo."""
    k = len(lineas)
    while k > 0:
        s = lineas[k - 1].strip()
        if not s or (len(s) < 100 and not re.search(r"[.;:]\s*[\"”»]?\s*(?:\(\*+\))?$", s)):
            k -= 1
            continue
        break
    return lineas[:k]


_INICIO_CUERPO_RE = re.compile(
    r"^(?:T[ÍI]TULO PRELIMINAR|TEXTO [ÚU]NICO ORDENADO|REGLAMENTO\b|ANEXO\b|NORMA PARA\b|LEY DE\b|C[ÓO]DIGO\b)", re.IGNORECASE
)


def _detectar_inicio_cuerpo(lineas: list[str]) -> int | None:
    """Dispositivo aprobatorio + anexo (DS que aprueba un TUO/reglamento): ubica dónde empieza el anexo."""
    heads: list[tuple[int, str]] = []
    for k, ln in enumerate(lineas):
        m = HEADING_RE.match(ln)
        if m and not m.group("q"):
            heads.append((k, slug_numero(m.group("num"))))
    vistos: set[str] = set()
    segundo = None
    for k, sl in heads:
        if sl == "1" and "1" in vistos:
            segundo = k
            break
        vistos.add(sl)
    if segundo is None:
        return None
    numericos = [k for k, sl in heads if k < segundo and sl[:1].isdigit()]
    desde = numericos[0] if numericos else 0
    # último artículo numérico del dispositivo aprobatorio antes de cualquier romano / reinicio
    ultimo_ds = desde
    for k, sl in heads:
        if k >= segundo or not sl[:1].isdigit():
            break
        ultimo_ds = k
    for k in range(ultimo_ds + 1, segundo + 1):
        s = lineas[k].strip().strip("\"“«").strip()
        if s and _es_mayusculas(s) and _INICIO_CUERPO_RE.match(s):
            return k
    return segundo


# --- Disposiciones complementarias -----------------------------------------------------------------------------
# El SPIJ no numera las disposiciones complementarias como artículos ("PRIMERA.- Vigencia"). Sin este paso el último
# artículo de la norma se tragaba todas sus disposiciones, los artículos de OTRAS leyes que las modificatorias
# transcriben ("Artículo 52. Fuentes de financiamiento del INDECOPI") y hasta las firmas. Aquí se convierten en
# unidades propias con un número sintético ("DCF-1" = Primera Disposición Complementaria Final).
_SECCION_DISP_RE = re.compile(
    r"^(?P<q>[\"“«]\s*)?(?:[IVXL]{1,5}\.\s*)?(?P<unica>[ÚU]NICA\s+)?DISPOSICI[ÓO]N(?:ES)?\s+(?P<comp>COMPLEMENTARIAS?\s*,?\s+)?(?P<kind>[A-ZÁÉÍÓÚ ,]+?)\s*:?\s*(?:\(\*+\))?\s*$", re.IGNORECASE)
_ORD_UNIDADES = {"primera": 1, "segunda": 2, "tercera": 3, "cuarta": 4, "quinta": 5, "sexta": 6, "septima": 7, "setima": 7,
                 "octava": 8, "novena": 9}
_ORD_RE = re.compile(
    r"^(?P<q>[\"“«]\s*)?(?P<ord>(?:(?:d[eé]cim[oa]|(?:vig|trig|cuadrag)[eé]sim[oa])\s*)?(?:primera|segunda|tercera|cuarta|quinta|sexta|s[eé]ptima|s[eé]tima|octava|novena)"
    r"|decimoctava|d[eé]cima|und[eé]cima|duod[eé]cima|(?:vig|trig|cuadrag)[eé]sima|[úu]nica)\s*(?:[.\-–—:]+)\s*(?P<rest>.*)$", re.IGNORECASE)
_FIRMA_RE = re.compile(
    r"^(?:POR TANTO\b|Comun[íi]quese al se[ñn]or Presidente|Mando se publique y cumpla|Dado en la Casa de Gobierno|"
    r"Reg[íi]strese,?\s+comun[íi]quese)", re.IGNORECASE)
_ORD_NOMBRE = {1: "Primera", 2: "Segunda", 3: "Tercera", 4: "Cuarta", 5: "Quinta", 6: "Sexta", 7: "Sétima", 8: "Octava",
               9: "Novena", 10: "Décima", 11: "Undécima", 12: "Duodécima", 20: "Vigésima", 30: "Trigésima", 40: "Cuadragésima"}
_TIPO_DISP = {"DCF": "Disposición Complementaria Final", "DCT": "Disposición Complementaria Transitoria",
              "DCM": "Disposición Complementaria Modificatoria", "DCD": "Disposición Complementaria Derogatoria",
              "DF": "Disposición Final", "DT": "Disposición Transitoria", "DTE": "Disposición Transitoria Especial",
              "DCFT": "Disposición Complementaria, Transitoria y Final", "DFT": "Disposición Final y Transitoria",
              "DM": "Disposición Modificatoria", "DD": "Disposición Derogatoria", "DC": "Disposición Complementaria"}


def _ordinal_a_numero(o: str) -> int | str:
    k = _sin_tildes(o).lower().replace(" ", "")
    if k == "unica":
        return "U"
    fijos = {"decima": 10, "undecima": 11, "duodecima": 12, "decimoctava": 18, "vigesima": 20, "trigesima": 30, "cuadragesima": 40}
    if k in fijos:
        return fijos[k]
    base = next((n for raiz, n in (("vigesim", 20), ("trigesim", 30), ("cuadragesim", 40), ("decim", 10)) if k.startswith(raiz)), 0)
    resto = re.sub(r"^(?:decim|vigesim|trigesim|cuadragesim)[oa]", "", k)
    return base + _ORD_UNIDADES.get(resto.replace("septima", "setima"), 0)


def nombre_disposicion(numero: str) -> str | None:
    """'DCF-1' -> 'Primera Disposición Complementaria Final' (None si no es una disposición)."""
    if m := re.fullmatch(r"ANEXO(?:-(\d+))?", numero.strip()):
        return f"Anexo {m.group(1)}" if m.group(1) else "Anexo"
    m = re.fullmatch(r"(?:APROB-)?(D[A-Z]{1,3})-(\d+|U)", numero.strip())
    if not m or m.group(1) not in _TIPO_DISP:
        return None
    n = m.group(2)
    if n == "U":
        ord_ = "Única"
    else:
        v = int(n)
        if v in _ORD_NOMBRE:
            ord_ = _ORD_NOMBRE[v]
        elif v < 20:
            ord_ = "Décimo " + _ORD_NOMBRE[v - 10].lower()
        else:
            ord_ = {2: "Vigésimo ", 3: "Trigésimo ", 4: "Cuadragésimo "}[v // 10] + _ORD_NOMBRE[v % 10].lower()
    return f"{ord_} {_TIPO_DISP[m.group(1)]}"


def _sigla_seccion(m: re.Match) -> str | None:
    k = _sin_tildes(m.group("kind")).upper()
    final, trans = "FINAL" in k, "TRANSITORIA" in k
    if final and trans:
        sig = "DFT"
    elif final:
        sig = "DF"
    elif trans:
        sig = "DTE" if "ESPECIAL" in k else "DT"
    elif "MODIFICATORIA" in k:
        sig = "DM"
    elif "DEROGATORIA" in k:
        sig = "DD"
    elif re.fullmatch(r"COMPLEMENTARIAS?", k.strip()):
        return "DC"
    else:
        return None
    return ("DC" + sig[1:]) if m.group("comp") else sig


_INTRO_MOD_RE = re.compile(
    r"\b(?:modif[íi]c(?:ase|anse|a|an)|modif[íi]qu(?:ese|ense)|sustit[úu]y(?:ese|ense|ase|anse|e|en)|"
    r"incorp[óo]r(?:ase|anse|ese|ense|a|an)|adici[óo]n(?:ase|anse|ese|ense|a|an)|agr[ée]g(?:uese|uense|ase|anse)|"
    r"reempl[áa]z(?:ase|anse|ese|ense)|se\s+(?:modifican?|sustituyen?|incorporan?|adicionan?|agregan?))\b",
    re.IGNORECASE,
)
_CIERRE_CITA_MOD_RE = re.compile(r"[\"”»]\s*[.;]?\s*(?:(?:\(\*+\)|\(\d{1,2}\))\s*)*(?:RECTIFICADO\s+POR\s+FE\s+DE\s+ERRATAS\s*)?$")
_INCORP_DESPUES_RE = re.compile(
    r"^(?:\(\*+\)|\(\d{1,2}\))\s*(?:Art[íi]culo|Disposici[óo]n)\b.*\b(?:incorporad|adicionad|agregad)",
    re.IGNORECASE,
)


_TITULO_PEGADO_RE = re.compile(
    r"^([ \t]*Art[íi]culo[ \t]+(\d+))[ \t]+(?:([A-ZÁÉÍÓÚÑ][^\n.:;]{4,110})\.[ \t]+(?=[A-ZÁÉÍÓÚÑ])|([A-ZÁÉÍÓÚÑ][A-ZÁÉÍÓÚÑ,\- ]{7,})[ \t]*$)"
)


def _separar_titulo_pegado(texto: str) -> str:
    """«Artículo 312 Medidas anticipadas. El Juez…» y «Artículo 146 REQUISITOS DE LA APELACIÓN»: el número no lleva punto ni guion.

    Solo si es el que sigue al último artículo de la norma, para no tomar una referencia por un encabezado."""
    lineas, anterior = texto.split("\n"), 0
    for k, ln in enumerate(lineas):
        m = _TITULO_PEGADO_RE.match(ln)
        if m and int(m.group(2)) == anterior + 1 and not HEADING_RE.match(ln.strip()):
            lineas[k] = f"{m.group(1)}.- {(m.group(3) or m.group(4)).strip()}.- {ln[m.end():]}".rstrip()
        m = re.match(r"^[ \t]*Art[íi]culo[ \t]+(\d+)(?!\d)", ln)
        if m and (HEADING_RE.match(lineas[k].strip())):
            anterior = int(m.group(1))
    return "\n".join(lineas)


def _es_articulo_incorporado_propio(lineas: list[str], start: int) -> bool:
    """Devuelve True si el bloque citado que abre en `start` cierra seguido de `(*) Artículo/Disposición incorporado por…`."""
    j = start
    while j < len(lineas):
        st = lineas[j].strip()
        if j > start and _CIERRE_CITA_MOD_RE.search(st):
            k = j + 1
            while k < len(lineas) and not lineas[k].strip():
                k += 1
            if k < len(lineas) and _INCORP_DESPUES_RE.match(lineas[k].strip()):
                return True
            # una comilla de cierre dentro del texto («…(nombre de la Sociedad)”.») no termina el artículo
            if k >= len(lineas) or NOTA_RE.match(lineas[k].strip()) or HEADING_RE.match(lineas[k].strip()) or _ORD_RE.match(lineas[k].strip()):
                return False
        elif j > start and (HEADING_RE.match(st) or _ORD_RE.match(st) or _SECCION_DISP_RE.match(st)):
            return False
        if j == start and _CIERRE_CITA_MOD_RE.search(st) and not re.match(r"^\s*[\"“«]\s*$", st):
            k = j + 1
            while k < len(lineas) and not lineas[k].strip():
                k += 1
            return k < len(lineas) and bool(_INCORP_DESPUES_RE.match(lineas[k].strip()))
        j += 1
    return False


def _proteger_citas_modificatorias(lineas: list[str]) -> list[str]:
    """Protege artículos/disposiciones de OTRAS normas transcritos entre comillas en una norma modificatoria."""
    out: list[str] = []
    en_modificatoria = False
    en_cita_ajena = False
    tras_nota_sigue = False
    n = len(lineas)
    ultimo_propio = 0
    for idx, ln in enumerate(lineas):
        st = ln.strip()
        mp = HEADING_RE.match(st)
        if mp and mp.group("num").isdigit():
            siguiente = int(mp.group("num")) == ultimo_propio + 1
            if siguiente and ultimo_propio and (en_cita_ajena or mp.group("q")):
                sig = next((x.strip() for x in lineas[idx + 1:idx + 4] if x.strip()), "")
                if not mp.group("q") or _INTRO_MOD_RE.match(sig):  # «Artículo 22.-» de la propia norma, tras una cita sin comilla de cierre
                    en_cita_ajena = False
                    if mp.group("q"):
                        ln = st = re.sub(r"^[\"“«]\s*", "", st)
                        mp = HEADING_RE.match(st)
            if mp and not mp.group("q") and not en_cita_ajena and (not ultimo_propio or 0 < int(mp.group("num")) - ultimo_propio <= 3):
                ultimo_propio = int(mp.group("num"))
        if en_cita_ajena:
            if HEADING_RE.match(st) or _SECCION_DISP_RE.match(st) or _ORD_RE.match(st):
                out.append("› " + ln)
            else:
                out.append(ln)
            if _CIERRE_CITA_MOD_RE.search(st) and not re.match(r"^\s*[\"“«]\s*$", st):
                en_cita_ajena = False
            continue

        if NOTA_RE.match(st):
            # Si es nota de modificación propia del SPIJ (que anuncia texto nuevo), no tratar la cita siguiente como ajena
            if _ANUNCIA_TEXTO_RE.search(st):
                tras_nota_sigue = True
            else:
                # Revisar si continúa en la línea siguiente con "cuyo texto es el siguiente:"
                k = idx + 1
                while k < n and lineas[k].strip() and not HEADING_RE.match(lineas[k]) and not NOTA_RE.match(lineas[k].strip()) and lineas[k].strip()[0] not in "\"“«":
                    if re.search(r"texto\s+es\s+el\s+siguiente\s*:?", lineas[k], re.IGNORECASE):
                        tras_nota_sigue = True
                        break
                    k += 1
            out.append(ln)
            continue

        if _FIRMA_RE.match(st):
            en_modificatoria = False
            tras_nota_sigue = False
            out.append(ln)
            continue

        # Nuevo encabezado NO citado de la propia norma: reinicia estado modificatorio
        m_head = HEADING_RE.match(st)
        if m_head and not m_head.group("q"):
            en_modificatoria = bool(_INTRO_MOD_RE.search(st))
            tras_nota_sigue = False
            out.append(ln)
            continue

        m_sec = _SECCION_DISP_RE.match(st) if st and not st.startswith("(") else None
        if m_sec and not m_sec.group("q"):
            en_modificatoria = False
            tras_nota_sigue = False
            out.append(ln)
            continue

        m_ord = _ORD_RE.match(st)
        if m_ord and not m_ord.group("q"):
            en_modificatoria = bool(_INTRO_MOD_RE.search(st))
            tras_nota_sigue = False
            out.append(ln)
            continue

        if en_modificatoria and not tras_nota_sigue and st and st[0] in "\"“«":
            if (
                (HEADING_RE.match(st) or _SECCION_DISP_RE.match(st) or _ORD_RE.match(st) or re.fullmatch(r"[\"“«]\s*", st))
                and not _es_articulo_incorporado_propio(lineas, idx)
            ):
                if HEADING_RE.match(st) or _SECCION_DISP_RE.match(st) or _ORD_RE.match(st):
                    out.append("› " + ln)
                else:
                    out.append(ln)
                if not (_CIERRE_CITA_MOD_RE.search(st) and not re.match(r"^\s*[\"“«]\s*$", st)):
                    en_cita_ajena = True
                continue

        if st and st[0] in "\"“«":
            tras_nota_sigue = False
        if _INTRO_MOD_RE.search(st) or re.search(r"(?:siguientes\s+t[ée]rminos|siguiente\s+texto|texto\s+siguiente|siguiente\s+manera|por\s+el\s+siguiente)\s*:\s*$", st, re.IGNORECASE):
            en_modificatoria = True
        out.append(ln)
    return out


def _a_media_frase(anterior: str, st: str) -> bool:
    """«…la Tercera y Décima Primera⏎Disposiciones Complementarias Transitorias correspondientes a…»: sigue la frase, no abre sección."""
    return not _es_mayusculas(st) and bool(re.search(r"[\wáéíóúñ,]$", anterior.strip())) and not _es_mayusculas(anterior)


def _marcar_disposiciones(lineas: list[str]) -> list[str]:
    out: list[str] = []
    sigla: str | None = None
    en_disp = False
    cerrado = False  # tras la fórmula de promulgación (firmas) hasta el siguiente encabezado
    prev_non_empty = ""
    for idx, ln in enumerate(lineas):
        st = ln.strip()
        ms = _SECCION_DISP_RE.match(st) if st and not st.startswith("(") and not (idx and _a_media_frase(lineas[idx - 1], st)) else None
        # Ignorar menciones dentro de cuadros/esquemas numerados (p. ej. "3.4\nDISPOSICIONES COMPLEMENTARIAS DEROGATORIAS")
        es_item_esquema = bool(re.fullmatch(r"\d+(?:\.\d+)*\.?", prev_non_empty))
        sig = _sigla_seccion(ms) if (ms and not es_item_esquema) else None
        if sig:
            sigla, cerrado = sig, False
            siguiente = next((x.strip() for x in lineas[idx + 1:] if x.strip()), "")
            # «DISPOSICIÓN FINAL⏎Derógase…»: una sola, sin decir «Única»
            una = bool(ms.group("unica")) or (bool(re.match(r"DISPOSICI[ÓO]N\s", st)) and bool(re.match(r"[A-ZÁÉÍÓÚ][a-záéíóúñ]", siguiente))
                                              and not _ORD_RE.match(siguiente) and not HEADING_RE.match(siguiente))
            en_disp = una
            out.append("")  # el rótulo de la sección no es texto de ningún artículo
            if una:
                out.append(f"Artículo {sigla}-U.- ")
            prev_non_empty = st
            continue
        if re.match(r"^(?:T[ÍI]TULO|CAP[ÍI]TULO|LIBRO|SECCI[ÓO]N)\b", st) and not NOTA_RE.match(st):
            sigla, en_disp, cerrado = None, False, False
        if HEADING_RE.match(st):
            if sigla in ("DCM", "DM", "DCD", "DD") and en_disp:
                # artículo de OTRA norma transcrito por una disposición modificatoria: es texto de la disposición
                out.append("› " + ln)
                if st:
                    prev_non_empty = st
                continue
            cerrado = False
            if not en_disp:
                sigla = None
        if sigla:
            mo = _ORD_RE.match(st)
            if mo:
                n = _ordinal_a_numero(mo.group("ord"))
                previa = next((int(m_p.group(1)) for x in reversed(out) if (m_p := re.match(rf"[\"“«]?\s*Artículo {re.escape(sigla)}-(\d+)\.- ", x))), None) if en_disp else None
                if isinstance(n, int) and previa and n > previa + 15 and not mo.group("q"):
                    # la tercera disposición transcribe «TRIGÉSIMA PRIMERA: …» de la ley que modifica
                    out.append("› " + ln)
                    prev_non_empty = st
                    continue
                if n:
                    out.append(f"{mo.group('q') or ''}Artículo {sigla}-{n}.- {mo.group('rest')}")
                    en_disp, cerrado = True, False
                    prev_non_empty = st
                    continue
        if _FIRMA_RE.match(st):
            cerrado, sigla, en_disp = True, None, False
            out.append("")
            prev_non_empty = st
            continue
        # la fe de erratas del final se conserva como marca de fin: lo que sigue no es una versión nueva
        out.append("" if cerrado and not HEADING_RE.match(st) and st != "FE DE ERRATAS" else ln)
        if st:
            prev_non_empty = st
    return out


def _titulo_que_cierra(lineas: list[str], fin: int) -> list[str]:
    """Artículos entre «“Título XV: …» y la nota que lo cierra; nada si antes hay otra nota de título o el rótulo no abre comillas."""
    dentro: list[str] = []
    m = re.match(r"[\W\d]*(T[ÍI]TULO|CAP[ÍI]TULO|SUBCAP[ÍI]TULO)\b", lineas[fin].replace("*", ""), re.IGNORECASE)
    if not m:
        return []
    nivel = re.sub(r"[ÍIíi]", "[ÍI]", m.group(1))
    for j in range(fin - 1, -1, -1):
        s = lineas[j].strip()
        if mh := HEADING_RE.match(s):
            dentro.append(slug_numero(re.sub(r"\s*-\s*", "-", mh.group("num")).strip()))
        elif re.match(rf"^[“\"«]\s*{nivel}\s+[IVXLC\d]", s, re.IGNORECASE):
            return dentro
        elif re.match(rf"^(?:LIBRO|{nivel})\s+[IVXLC\d]", s, re.IGNORECASE):
            return []
        elif (m := NOTA_RE.match(s)) and _info_nota(_nota_cuerpo(m))["estructura"]:
            return []
    return []


def _articulos_de_estructura_incorporada(lineas: list[str]) -> dict[str, dict[str, Any]]:
    """Artículos de un título o capítulo incorporado después: rigen desde esa incorporación, no desde la norma original."""
    out: dict[str, dict[str, Any]] = {}
    abierta: tuple[str, dict[str, Any], list[str]] | None = None
    vistos: set[str] = set()
    repetidos: set[str] = set()  # el capítulo nuevo usa un número que la ley ya tenía (Ley General de Aduanas, art. 46)
    for i, ln in enumerate(lineas):
        st = ln.strip()
        m = NOTA_RE.match(st)
        if m:
            texto = " ".join(x.strip() for x in [_nota_cuerpo(m), *lineas[i + 1:i + 3]] if x.strip())
            info = _info_nota(texto)
            if info["estructura"] and info["tipo"] == "incorporacion" and info["fecha"]:
                clave = _sin_tildes(re.sub(r"\W+", " ", texto)).lower()[:110]
                if dentro := _titulo_que_cierra(lineas, i):  # la nota va solo al final del título, que se abrió con comillas
                    sola = _info_nota(_nota_cuerpo(m))  # sin el rótulo del título que sigue
                    for s in dentro:
                        out[s] = sola if sola["fecha"] else info
                    abierta = None
                    continue
                if abierta and abierta[0][:90] == clave[:90]:
                    for s in abierta[2]:
                        out.setdefault(s, abierta[1])
                abierta = (clave, info, [])
            continue
        mh = HEADING_RE.match(st)
        if mh:
            s = slug_numero(re.sub(r"\s*-\s*", "-", mh.group("num")).strip())
            if abierta:
                if s in vistos and s not in abierta[2] and not mh.group("q"):
                    repetidos.add(s)
                abierta[2].append(s)
            vistos.add(s)
    return {s: {**info, "repetido": True} if s in repetidos else info for s, info in out.items()}


def _titulo_numerado_que_cierra(lineas: list[str], fin: int, nota: str) -> list[str]:
    """«(*) Capítulo VI derogado por…», escrito después de su último artículo: los artículos desde el encabezado «CAPÍTULO VI»."""
    m = re.match(r"^(SUBCAP[ÍI]TULO|CAP[ÍI]TULO|T[ÍI]TULO)\s+([IVXLC]+(?:-[A-Z])?|\d+)\s+derogad", nota, re.IGNORECASE)
    if not m:
        return []
    rango = _ESTRUCTURA_RANK[_sin_tildes(m.group(1)).lower()]
    dentro: list[str] = []
    for j in range(fin - 1, -1, -1):
        s = re.sub(r"\s*\(\*+\)$", "", lineas[j].strip().lstrip("\"“« "))
        if mh := HEADING_RE.match(s):
            dentro.append(slug_numero(re.sub(r"\s*-\s*", "-", mh.group("num")).strip()))
        elif (h := _ESTRUCTURA_HDR_RE.match(s)) and _ESTRUCTURA_RANK[_sin_tildes(h.group("nivel")).lower()] <= rango:
            mismo = _sin_tildes(h.group("nivel")).lower() == _sin_tildes(m.group(1)).lower() and re.sub(r"\s", "", h.group("id")).upper() == m.group(2).upper()
            return dentro if mismo else []
    return []


def _articulos_de_estructura_derogada(lineas: list[str]) -> dict[str, dict[str, Any]]:
    """Artículos de un título o capítulo derogado entero: la nota va debajo de su encabezado."""
    out: dict[str, dict[str, Any]] = {}
    for i, ln in enumerate(lineas):
        m = NOTA_RE.match(ln.strip())
        if not m:
            continue
        cuerpo_nota = _nota_cuerpo(m)
        # «CAPÍTULO III⏎ADOLESCENTE INFRACTOR⏎(*) DEROGADO por…»: la nota no dice qué, pero va bajo el encabezado
        sin_nombre = bool(re.match(r"^Derogad[oa]\s+por\b", cuerpo_nota, re.IGNORECASE))
        info = _info_nota(re.sub(r"^El\s+presente\s+(T[íi]tulo|Cap[íi]tulo)\s+qued[óo]\s+", r"\1 ", cuerpo_nota) if not sin_nombre else "Capítulo " + cuerpo_nota[0].lower() + cuerpo_nota[1:])
        if not (info["estructura"] and info["tipo"] == "derogacion" and info["fecha"]):
            continue
        if any("solo se deroga la menci" in x for x in lineas[i:i + 4]):
            continue  # se derogó el nombre del capítulo, no sus artículos
        previas = [re.sub(r"\s*\(\*+\)$", "", x.strip()) for x in lineas[max(0, i - 8):i] if x.strip()][-3:]
        cab = next((h for x in reversed(previas) if (h := _ESTRUCTURA_HDR_RE.match(x))), None)
        nivel_nota = re.match(r"^(SUBCAP[ÍI]TULO|CAP[ÍI]TULO|T[ÍI]TULO)\b", info["texto"], re.IGNORECASE)
        if cab and nivel_nota and not sin_nombre and _ESTRUCTURA_RANK[_sin_tildes(nivel_nota.group(1)).lower()] < _ESTRUCTURA_RANK[_sin_tildes(cab.group("nivel")).lower()]:
            # «TÍTULO V⏎CAPÍTULO I⏎(*) Título derogado por…»: alcanza al título, no solo a su primer capítulo
            rotulos = [h for x in lineas[max(0, i - 16):i] if (h := _ESTRUCTURA_HDR_RE.match(re.sub(r"\s*\(\*+\)$", "", x.strip())))]
            cab = next((h for h in reversed(rotulos) if _sin_tildes(h.group("nivel")).lower() == _sin_tildes(nivel_nota.group(1)).lower()), cab)
        if not cab and sin_nombre:
            continue
        if not cab:
            for s in _titulo_numerado_que_cierra(lineas, i, info["texto"]):
                out.setdefault(s, info)
            continue
        rango = _ESTRUCTURA_RANK[_sin_tildes(cab.group("nivel")).lower()]
        for x in lineas[i + 1:]:
            h = _ESTRUCTURA_HDR_RE.match(x.strip().lstrip("\"“« "))
            if (h and _ESTRUCTURA_RANK[_sin_tildes(h.group("nivel")).lower()] <= rango) or re.match(r"^DISPOSICI[ÓO]N", x.strip()):
                break
            if mh := HEADING_RE.match(x.strip()):
                out[slug_numero(re.sub(r"\s*-\s*", "-", mh.group("num")).strip())] = info
    return out


def _articulos_de_estructura_reemplazada(lineas: list[str]) -> dict[str, dict[str, Any]]:
    """Artículos de una sección, título o capítulo sustituido en bloque: el texto nuevo viene tras la nota, entre comillas."""
    out: dict[str, dict[str, Any]] = {}
    for i, ln in enumerate(lineas):
        m = NOTA_RE.match(ln.strip())
        if not m:
            continue
        texto, k = _nota_cuerpo(m), i + 1
        while k < len(lineas) and k < i + 6 and not _ANUNCIA_TEXTO_RE.search(texto) and (s := lineas[k].strip()) and s[0] not in "\"“«" and not NOTA_RE.match(s) and not HEADING_RE.match(s):
            texto, k = f"{texto} {s}", k + 1
        info = _info_nota(texto)
        if not (info["estructura"] and info["tipo"] == "modificacion" and info["fecha"] and info["sigue_texto"]):
            continue
        dentro: list[str] = []
        derogada = None
        # una sección trae sus títulos: llega hasta la comilla que la cierra, no hasta el título siguiente
        seccion, suelto = bool(re.match(r"secci[óo]n\b", texto, re.IGNORECASE)), False
        j = k
        while j < len(lineas):
            s = lineas[j].strip()
            if mh := HEADING_RE.match(s):
                if not mh.group("num")[0].isdigit():
                    break
                dentro.append(slug_numero(re.sub(r"\s*-\s*", "-", mh.group("num")).strip()))
                suelto = not mh.group("q")
            elif dentro and re.match(r"^(?:LIBRO|SECCI[ÓO]N|T[ÍI]TULO|DISPOSICI[ÓO]N)", s) and not (seccion and s.startswith("T")):
                break
            elif seccion and dentro and suelto and s[:1] not in "\"“«(" and _CIERRE_COMILLA_RE.search(s):
                break
            elif not dentro and (nd := re.match(r"^\(\*+\)\s*(DEROGAD[AO]S?\s+las\s+disposiciones\s+contenidas\s+en\s+el\s+presente.*)$", s, re.IGNORECASE)):
                nota = nd.group(1)
                while j + 1 < len(lineas) and lineas[j + 1].strip():
                    j += 1
                    nota += " " + lineas[j].strip()
                derogada = _info_nota(nota)
            elif not dentro and _CIERRE_COMILLA_RE.search(s) and len(s) > 1 and not NOTA_RE.match(s):
                break  # solo cambió el nombre del capítulo
            j += 1
        for s in dentro:
            out[s] = {**info, "derogada": derogada}
    return out


def _corregir_rotulos(texto: str) -> str:
    """Endereza los rótulos de artículo mal escritos en la fuente; sin esto, el artículo se pierde dentro del anterior."""
    texto = texto.replace("\r\n", "\n").replace("\xa0", " ")
    texto = re.sub(r"(?m)^([ \t]*[\"“«]?[ \t]*)A[ \t]+(?:A(?=rt))?(rt[íi]culo[ \t]+\d)", r"\1A\2", texto)  # «A rtículo 30», «A Artículo 21»
    texto = re.sub(r"(?m)^([ \t]*[\"“«]?[ \t]*)(?:Art[íi]culo(?=\d)|Artl[íi]culo[ \t]+(?=\d))", r"\1Artículo ", texto)  # «Articulo19.-», «Artlículo 36.-»
    texto = re.sub(r"(?m)^([ \t]*[\"“«]?[ \t]*Art[íi]culo)[ \t]*\n[ \t]*(\d+(?:-[A-Z])?[ \t]*\.[ \t]*-)", r"\1 \2", texto)  # «Artículo / 213.-»
    texto = re.sub(r"(?m)^([ \t]*[\"“«]?[ \t]*Art[íi]culo[ \t]+\d+)-\.([A-Z])(?=\.-)", r"\1-\2", texto)  # «Artículo 123-.A.-»
    texto = re.sub(r"(?m)^([ \t]*[\"“«]?[ \t]*Art[íi]culo[ \t]+\d+)[ \t]?([A-Z])(?=[ \t]*\.[ \t]*-)", r"\1-\2", texto)  # «Artículo 196A.-», «Artículo 4 B.-»
    texto = re.sub(r"(?m)^([ \t]*Art[íi]culo[ \t]+\d+)[ \t]+(?=[A-Z]{2,6} de [a-záéíóúñ]+[ \t]*$)", r"\1.- ", texto)  # «Artículo 40 FPF de préstamos»
    for m in re.finditer(r"(?m)^[ \t]*[\"“«]?[ \t]*Art[íi]culo[ \t]+(\d+)\.[ \t]*-[ \t]*([A-Z])\.[ \t]+(?=[A-ZÁÉÍÓÚÑ])", texto):  # «Artículo 36.- A. Procedimientos…», si sus numerales son 36-A.1
        if re.search(rf"(?m)^[ \t\"“«]*{m[1]}-{m[2]}\.1\b", texto[m.end():m.end() + 1500]):
            texto = texto[:m.start()] + re.sub(r"(\d+)\.[ \t]*-[ \t]*([A-Z])\.", r"\1-\2.-", m[0], count=1) + texto[m.end():]
    numeros = {int(x) for x in re.findall(r"(?m)^[ \t]*[\"“«]?[ \t]*Art[íi]culo[ \t]+(\d+)\b", texto)}

    def _sin_rotulo(m: re.Match) -> str:  # «51. Venta extrajudicial del bien / 51.1 …» tras el artículo 50
        n = int(m.group("n"))
        return f"Artículo {n}.- {m.group('t')}{m.group('sig')}" if n - 1 in numeros and n + 1 in numeros and n not in numeros else m.group(0)

    return re.sub(r"(?m)^[ \t]*(?P<n>\d+)\.[ \t]+(?P<t>[A-ZÁÉÍÓÚÑ][^.;:\n]{3,90}?)[ \t]*(?P<sig>\n\s*(?P=n)\.1\b)", _sin_rotulo, texto)


# «CAPÍTULO VI» y su título al final de un artículo: encabezan lo que sigue
_ROTULO_AL_FINAL_RE = re.compile(
    r"\n\s*(?:(?:sub)?cap[íi]tulo|t[íi]tulo|secci[óo]n)[ ]+(?:[IVXLC]+|\d{1,2}|[úu]nico)[ ]*\.?[ ]*(?:\n\s*[^\n]{3,200}[^\n.;”\"])?\s*\Z", re.IGNORECASE)


def _conservar_titulo(art: ArticuloConsolidado, nuevo: str, en_curso: list[Version] | None = None) -> None:
    """Pone el epígrafe nuevo y deja el anterior en las versiones que lo tuvieron."""
    for v in [*art.versiones, *(en_curso or [])]:
        v.titulo = v.titulo if v.titulo is not None else art.titulo
    art.titulo = nuevo


_VIGENCIA_TEMPORAL_RE = re.compile(r"tiene vigencia (?:\[H\d+\] )?hasta el (\d{1,2}) de ([a-z]+) (?:de|del) (\d{4})", re.IGNORECASE)


_AGREGA_A_OTRA_RE = re.compile(r"^(?:Incorp[óo]r|Modif[íi]qu|Modif[íi]c|Sustit[úu]y|Adici[óo]n|Agr[ée]g)\w*(?:se|nse)\b", re.IGNORECASE)


def _articulos_ajenos(lineas: list[str]) -> set[str]:
    """Artículos de otra ley que una norma modificatoria transcribe sin comillas.

    La Ley 27649 termina en el artículo 96, dice «Incorpórase al Título IX del Código Penal…» y copia el 243-B: un salto
    así en la numeración, después de esa orden, no es un artículo suyo.
    """
    ajenos: set[str] = set()
    ultimo, orden = 0, False
    for ln in lineas:
        st = ln.strip()
        orden = orden or bool(_AGREGA_A_OTRA_RE.match(st))
        m = HEADING_RE.match(st)
        if not m or not (d := re.match(r"\d+", m.group("num"))):
            continue
        n = int(d.group())
        if ultimo and orden and n - ultimo > 15:
            ajenos.add(slug_numero(re.sub(r"\s*-\s*", "-", m.group("num")).strip()))
        elif not m.group("q"):
            ultimo, orden = max(ultimo, n), bool(_AGREGA_A_OTRA_RE.match(m.group("rest").strip()))
    return ajenos


def _cerrar_version_temporal(art: ArticuloConsolidado) -> None:
    """Si la nota dice hasta qué día rigió la norma que cambió el artículo, después vuelve a regir el texto anterior."""
    if len(art.versiones) < 2 or art.versiones[-1].hasta or art.versiones[-1].estado != "VIGENTE":
        return
    v, previa = art.versiones[-1], art.versiones[-2]
    numero = (_NORMA_RE.search(v.origen or "") or [None, None, ""])[2]
    for nota in art.notas:
        m = _VIGENCIA_TEMPORAL_RE.search(nota)
        if not m or not numero or numero not in nota or m.group(2).lower() not in MESES:
            continue
        fin = date(int(m.group(3)), MESES[m.group(2).lower()], int(m.group(1)))
        if fin < date.today() and v.desde and v.desde <= fin:
            v.hasta, v.estado, v.requiere_cotejo = fin, _estado_cerrada(fin), False
            cita = re.sub(r" ?\[H\d+\]", "", m.group(0))
            art.versiones.append(Version(
                texto=previa.texto, desde=fin + timedelta(days=1), titulo=previa.titulo,
                nota_vigencia=f"Vuelve a regir el texto anterior: la norma que lo cambió ({v.origen}) «{cita}».",
            ))
        return


_LINEA_NUEVA_RE = re.compile(r"\(\*+\)|[\"“]?Art[íi]culo\s+[\dIVXLC][\w\-]*\s*[º°]?\s*\.|CONCORDANCIA|JURISPRUDENCIA|PROCESOS CONST|LIBRO |T[ÍI]TULO |CAP[ÍI]TULO |SECCI[ÓO]N ")


def _reunir_renglones(texto: str) -> str:
    """Une los renglones que la copia cortó a mitad de frase.

    En los documentos que el SPIJ tomó de Word cada párrafo empieza con un espacio y termina con otro; el renglón que
    sigue a uno sin espacio final, y que empieza en la primera columna, es la misma frase: «…de las Fuerzas⏎Armadas y…».
    """
    texto = re.sub(r"(?m)(?<=\.[”\"])[ \t]+(?=(?:Cap[íi]tulo|T[íi]tulo|Secci[óo]n)[ \t]+[IVXL]+[ \t]*\r?$)", "\n\n", texto)  # «…de valores.” Capítulo II»
    con_texto = [ln for ln in texto.splitlines() if ln.strip()]
    if sum(ln[0].isspace() for ln in con_texto) < len(con_texto) / 20:
        return texto  # sin la sangría del SPIJ no se distingue el renglón cortado del párrafo nuevo
    # «El⏎régimen especial de…», «“ Artículo⏎63-B.- SUJETOS…»: la primera palabra del párrafo quedó sola en su renglón
    texto = re.sub(r"(?m)^([ \t]+[\"“«]?[ \t]*(?:El|La|Los|Las|En|Al?|Artículo))[ \t]*\n[ \t]?(?=[a-záéíóúñ]|\d+(?:-[A-Z])?[ \t]*\.)", r"\1 ", texto)
    out: list[str] = []
    previo = ""
    for ln in texto.split("\n"):
        if (
            out and ln[:1].strip() and len(previo.strip()) >= 40 and previo[-1].isspace()
            # otros documentos dejan el espacio al final del corte; ahí solo sigue la frase si el renglón no cierra nada
            and not re.search(r"[.:;”\")\]»]\s*$", previo) and not _LINEA_NUEVA_RE.match(ln)
            and not re.match(r"[\"“«(]?(?:\d{1,3}(?:\.\d+)*\s*[.)\-]|[a-zñ]{1,2}[.)]|[IVX]+[.)])|(?:D\.\s?S|R\.\s?[MS]|Ley N|R\.N)", ln)
            and not _ESTRUCTURA_HDR_RE.match(previo.strip()) and not _RUIDO_RE.match(previo.strip())
        ):
            out[-1] = out[-1].rstrip() + " " + ln
        elif (
            out and ln[:1].strip() and previo.strip() and not previo[-1].isspace()
            and (not _LINEA_NUEVA_RE.match(ln) or re.search(r"\s(?:del?|el|al|los|las?|en|por|con|y|o|su)$", previo) and ln.startswith("Art"))
            and not _ESTRUCTURA_HDR_RE.match(previo.strip())
            # tras un punto solo sigue la frase si el renglón anterior tiene el ancho de un corte, y nunca si empieza una lista
            and not (previo[-1] in ".;:" and (not 45 <= len(previo) <= 105 or re.match(r"[\"“]?(?:\d{1,3}(?:\.\d+)*\s*[.)\-]|[a-zñ]{1,2}[.)]|[IVX]+[.)])", ln)))
        ):
            out[-1] += " " + ln
        else:
            out.append(ln)
        previo = ln
    return "\n".join(out)


def consolidar(
    texto: str,
    vigencia_original: date,
    marcador_cuerpo: str | None = None,
    marcador_fin: str | None = r"^(?:FE DE ERRATAS\s*|(?:Link de Acceso al )?CUADRO DE MODIFICACIONES DEL\b.*|Gr[áa]fico Web:.*)$",
    norma: str = "",
) -> list[ArticuloConsolidado]:
    """Consolida un texto SPIJ en artículos con su cadena de versiones.

    ``marcador_cuerpo``: regex de la línea donde empieza el cuerpo principal (p.ej. ``TITULO PRELIMINAR`` en el
    Código Civil); los artículos previos son del dispositivo aprobatorio y reciben el prefijo ``aprob-``.
    ``marcador_fin``: regex de la línea donde termina el texto normativo (p.ej. ``FE DE ERRATAS`` al final).
    ``norma``: su identificador (``pe/dl/1053``), para aplicar las fechas por artículo de ``vigencias/pe.yaml``.
    """
    _DONDE.update(norma=norma, articulo="")
    texto = _ESTILOS_WORD_RE.sub("\n", texto)
    texto = _reunir_renglones(texto)
    texto = re.sub(r"(?m)^([ \t]*\(\d{1,2}\))[ \t]*\n(?=[ \t]*" + _NOTA_INICIO_NUM + ")", r"\1 ", texto)  # «(1)» solo y debajo su nota
    texto = re.sub(r"(?m)^[ \t]*([\"“«])[ \t]*\n\s*(?=Art[íi]culo[ \t]+\d)", r"\1", texto)  # la comilla sola y el artículo en el renglón siguiente
    texto = _ARTICULO_PARTIDO_RE.sub(r"\1 \2", texto)
    # de dónde tomó el editor cada artículo de un TUO; la llamada «(*)» que cierra ese renglón es del artículo
    texto = _BASE_LEGAL_RE.sub(lambda m: m["previo"] + (" (*)" if re.search(r"\(\*\)\s*$", m["origen"]) else "") + "\n\n", texto)
    # «“Artículo 222. Devolución de bienes…» sin la comilla que cierra el epígrafe
    texto = re.sub(r"(?m)^([ \t]*\(\*+\)[ \t]*Ep[íi]grafe[ \t]+modificado[^\n]*siguiente[ \t]*:[ \t]*\n\s*[“\"][ \t]*Art[íi]culo[ \t]+\d[^\n“”\"]{4,300}?)[ \t]*$(?=\n\s*1\.)", r"\1”", texto)
    # nota del editor con una comilla que nada abrió
    texto = re.sub(r"(?m)^([ \t]*\(\*+\)[ \t]*De conformidad[^\n“”\"«»]*\.)[”\"][ \t]*$", r"\1", texto)
    # «" CAPITULO IX⏎De los administradores… (*)»: el rótulo que se incorpora no es parte del artículo anterior
    texto = re.sub(r"(?m)^[ \t]*[\"“«][ \t]*((?:CAP[IÍ]TULO|T[IÍ]TULO)[ \t]+[IVXLC]+)[ \t]*\n\s*([^\n]{4,200}?)[ \t]*[\"”]?[ \t]*\(\*+\)[ \t]*\n(?=\s*\(\*+\)[ \t]*(?:Cap[íi]tulo|T[íi]tulo)[^\n]{0,20}incorporado)", rf"\1.- \2{_CAPITULO_NUEVO}\n", texto)
    texto = re.sub(r"\(\*+\)[ \t]*RECTIFICAD[OA][ \t]+POR[ \t]+FE[ \t]+DE[ \t]+ERRATAS", " ", texto)  # aviso del editor en medio de una frase
    texto = re.sub(r"(?m)^([ \t]*[\"“«]?[ \t]*Art[íi]culo[ \t]+\d+)[ \t]*\.?-[ \t]+([A-Z])(?=[ \t]*\.[ \t]?-)", r"\1-\2", texto)  # «Artículo 296.- A.-»
    texto = re.sub(r"(?m)^([ \t]*[\"“«]?[ \t]*Art[íi]culo[ \t]+\d+(?:-[A-Z])?)[ \t]*:[ \t]*(?=\n|[A-ZÁÉÍÓÚÑ])", r"\1.- ", texto)  # «Artículo 413-A: Afectación…»
    texto = re.sub(r"(?m)^([ \t]*\((?:\*+|\d{1,2})\)[^\n]{0,60}\b[Ss]ustitu)í(?=d[oa]s?\b)", r"\1i", texto)  # «Artículo sustituído por…»
    texto = re.sub(r"(?m)^([ \t]*Art[íi]culo[ \t]+\d+)o(?=[ \t]*\.[ \t]*-)", r"\1", texto)  # «Artículo 18o.- RESPONSABLES»
    texto = re.sub(r"(?m)^([ \t]*[A-ZÁÉÍÓÚÑ][^\n.:;]{4,140}\.[ \t]*-)[ \t]*(?=Art[íi]culo[ \t]+\d+(?:-[A-Z])?[ \t]*\.[ \t]*-)", r"\1\n", texto)  # «Oposición.- Artículo 298.-»
    texto = re.sub(r"\bA cción\b", "Acción", texto)
    texto = _separar_titulo_pegado(texto)
    texto = _ARTICULO_SIN_GUION_RE.sub(r"\1-\2", texto)
    texto = re.sub(r"\([ \t]*(\*(?:[ \t]*\*)*)[ \t]*\)", lambda m: f"({re.sub(r'[^*]', '', m[1])})", texto)  # «( *)», «(* *)»
    texto = re.sub(r"(?m)^([ \t]*[\"“«]?[ \t]*Art[íi]culo)[ \t]*\.(?=[ \t]*\d)", r"\1", texto)  # «Artículo. 150.- Exigibilidad…»
    texto = re.sub(r"(?m)^([ \t]*[\"“]?[ \t]*\d{1,3}\.\d{1,2}\.?)[ \t]*\n(?=[ \t]*[A-ZÁÉÍÓÚÑ][^\n]{20,})", r"\1 ", texto)  # «"43.2» solo en su renglón
    texto = _corregir_rotulos(texto.replace("CONOCRDANCIAS", "CONCORDANCIAS"))
    texto = re.sub(r"(?m)^[ \t]*\(\*+\)[ \t]*NOTA[ \t]+SPIJ[ \t]*[.:\-].*$", "", texto)  # aclaración de los editores, no de la ley
    for _ in range(4):  # «DE LOS CENTROS DE CONCILIACION (*)⏎(*) Denominación modificada por…: “De los Centros…, Capacitadores y…”»: queda el último nombre
        nuevo_t = re.sub(r"(?mi)^[ \t]*[^\n]{4,200}\(\*+\)[ \t]*\n\s*\(\*+\)[ \t]*(?:Denominaci[óo]n[ \t]+modificada|Nombre[ \t]+del[ \t]+(?:t[íi]tulo|cap[íi]tulo)[ \t]+modificado)[ \t]+por\b(?:[^\n]|\n(?!\s*\n)){10,900}?texto\s+es\s+el\s+siguiente[ \t]*:\s*[\"“]([^\"”\n]{4,200})[\"”]",
                         lambda m: m.group(1).strip().upper(), texto)
        if nuevo_t == texto:
            break
        texto = nuevo_t
    texto = re.sub(r"(?m)^[ \t]*Nota[ \t]*\.-[ \t]*(?=Posteriormente\b)", "(*) ", texto)  # aviso del editor sobre los calendarios de una reforma
    texto = re.sub(r"(?m)^[ \t]*NOTA[ \t]+SPIJ[ \t]*[.:]?[ \t]*[\-:].*$", "", texto)
    texto = re.sub(r"(?m)(?<=[\"”»])[ \t]*\([ \t]+(\d)\)", r" (\1)", texto)  # «…años " ( 1)(2)»
    # aviso del editor en medio de una frase: se va el aviso y queda la puntuación del artículo («distribuibles (*) NOTA SPIJ , la sociedad»)
    texto = re.sub(r"[ \t]*\(\*+\)[ \t]*NOTA[ \t]+SPIJ[ \t]*([,;:]?)[ \t]*", r"\1 ", texto)
    lineas = [re.sub(r"[ \t]+", " ", ln.replace(" ", " ")).strip() for ln in texto.splitlines()]
    # "(*)" solo en una línea y la nota en la siguiente: se reúnen para que la nota se reconozca
    for k in range(len(lineas) - 1):
        if lineas[k] is not None and re.fullmatch(r"\(\*+\)", lineas[k]):
            j = k + 1
            while j < len(lineas) and not lineas[j]:
                j += 1
            if j < len(lineas) and re.match(
                r"^(?:Art[íi]culo|P[áa]rrafo|Numeral|In(?:ic|c)iso|Literal|Extremo|Ac[áa]pite|Ep[íi]grafe|Sumilla|"
                r"(?:Primer|Segundo|Tercer|Cuarto|Quinto|[ÚU]ltimo)\w*\s+p[áa]rrafo|"
                r"Disposici[óo]n|Cap[íi]tulo|T[íi]tulo)\b.*\b"
                r"(?:modificad|derogad|incorporad|sustituid|suspendid|adicionad|agregad|a[ñn]adid|incluid|eliminad|suprimid|sin efecto|declarad|conformidad)|^De conformidad con\b",
                lineas[j],
                re.IGNORECASE,
            ):
                lineas[k] = f"{lineas[k]} {lineas[j]}"
                lineas[k + 1:j + 1] = [None] * (j - k)  # se quitan (no se dejan en blanco: la nota sigue en las líneas siguientes)
    lineas = [ln for ln in lineas if ln is not None]
    # «"Texto añadido."» y debajo «(*) Párrafo incorporado por…», sin la llamada «(*)» al final del texto
    for k in range(1, len(lineas)):
        if re.match(r"^\(\*\)\s*(?:P[áa]rrafo|Numeral|In(?:ic|c)iso|Literal|Ac[áa]pite)\b[^.]{0,60}?\b(?:incorporad|adicionad|agregad|a[ñn]adid|incluid)", lineas[k], re.IGNORECASE):
            j = k - 1
            while j > 0 and not lineas[j]:
                j -= 1
            if re.search(r"[\"”]\s*\.?$", lineas[j]) and not NOTA_RE.match(lineas[j]):
                lineas[j] += " (*)"
    lineas = _proteger_citas_modificatorias(lineas)
    lineas = _marcar_disposiciones(lineas)
    corte = None
    if not marcador_cuerpo:
        corte = _detectar_inicio_cuerpo(lineas)
    if marcador_cuerpo:
        rx = re.compile(marcador_cuerpo, re.IGNORECASE)
        corte = next((k for k, ln in enumerate(lineas) if rx.search(ln)), None)
    if marcador_fin:
        rx = re.compile(marcador_fin, re.IGNORECASE)
        fin = next((k for k, ln in enumerate(lineas) if k > (corte or 0) and rx.search(ln)), None)
        if fin:
            lineas = lineas[:fin]
    if corte:
        lineas = [
            (re.sub(r"^((?:Art[íi]culo|ART[ÍI]CULO)\s+)", r"\1APROB-", ln) if k < corte and HEADING_RE.match(ln) else ln)
            for k, ln in enumerate(lineas)
        ]

    incorporados_en = _articulos_de_estructura_incorporada(lineas)
    reemplazados_en = _articulos_de_estructura_reemplazada(lineas)
    derogados_en = _articulos_de_estructura_derogada(lineas)
    for en_bloque in (incorporados_en, reemplazados_en, derogados_en):
        for s, info in en_bloque.items():  # la nota es del capítulo entero; pe.yaml puede dar otra fecha a uno de sus artículos
            _DONDE["articulo"] = s
            propia = _info_nota(info["texto"])
            en_bloque[s] = {**info, **{k: propia[k] for k in ("fecha", "pendiente", "fecha_incierta", "sustento")}} if propia["sustento"] is not None else info
    _DONDE["articulo"] = ""
    for s, inf in reemplazados_en.items():
        incorporados_en.setdefault(s, inf)
    numerados = [slug_numero(re.sub(r"\s*-\s*", "-", mh.group("num")).strip()) for ln in lineas if (mh := HEADING_RE.match(ln.strip()))]
    articulos: dict[str, ArticuloConsolidado] = {}
    orden: list[str] = []
    sumilla_pendiente = ""
    esperando: dict[str, dict[str, Any]] = {}
    estructura: dict[str, Any] | None = None
    bloque_previo = ""

    for m, cuerpo, ruta_estr in _bloques(lineas):
        numero = re.sub(r"\s+", " ", re.sub(r"\s*-\s*", "-", m.group("num"))).strip()
        titulo_h, primeras = _titulo_y_cuerpo(m.group("rest"))
        if not titulo_h and not sumilla_pendiente:
            titulo_h, primeras = _epigrafe_con_punto(primeras, cuerpo)
        if not titulo_h and len(primeras) == 1 and re.fullmatch(r"[^.:;]{3,150}\.", primeras[0].strip()) and re.match(
                rf"[\"“«]?\s*{re.escape(numero)}\.1\b", next((x.strip() for x in cuerpo if x.strip()), "")):
            titulo_h, primeras = primeras[0].strip().rstrip("."), []  # «Artículo 34. Procedimientos….» y debajo «34.1 …»
        if not titulo_h and not sumilla_pendiente and not "".join(primeras).strip():
            titulo_h, n_epi = _epigrafe_debajo(cuerpo)
            cuerpo = cuerpo[n_epi:]
        primera_cuerpo = next((x.strip() for x in cuerpo if x.strip()), "")
        if titulo_h and primera_cuerpo[:1].islower() and not _LISTA_RE.match(primera_cuerpo):
            titulo_h, primeras = "", [m.group("rest").strip()]
        if (cola := next((k for k, x in enumerate(cuerpo) if _COLA_RE.match(x.strip())), None)) is not None:
            cuerpo = cuerpo[:cola]
        cuerpo, sumilla_sig = _separar_sumilla_siguiente(list(cuerpo))
        titulo = titulo_h or sumilla_pendiente
        sumilla_pendiente = sumilla_sig
        slug = slug_numero(numero)
        base_slug = slug
        _DONDE["articulo"] = slug

        citado = bool(m.group("q"))
        reemplazo = esperando.pop(slug, None)
        unica = slug[:-1] + "u" if re.fullmatch(r"d[a-z]+-1", slug) else ""
        sustituye_unica = esperando.pop(unica, None) if unica and slug not in articulos else None
        if sustituye_unica and articulos.get(unica) and sustituye_unica["fecha"]:
            # la «Única» disposición pasó a ser la «Primera» de varias
            prev = articulos[unica].versiones[-1]
            prev.hasta = sustituye_unica["fecha"] - timedelta(days=1)
            prev.estado = _estado_cerrada(prev.hasta)
        colision = False
        if reemplazo is None and slug in articulos and (en_bloque := reemplazados_en.get(slug)):
            reemplazo = {**en_bloque, "titulo": "", "en_bloque": True}
            articulos[slug].notas.append(en_bloque["texto"])
            del reemplazados_en[slug]
        if reemplazo is None and slug in articulos and articulos[slug].versiones[-1].estado == "DEROGADO" and (
                vuelta := incorporados_en.get(slug)) and vuelta["fecha"] > (articulos[slug].versiones[-1].hasta or date.min):
            # El capítulo se derogó y otra ley creó después un título con los mismos números (Código Penal, art. 319)
            reemplazo = {**vuelta, "titulo": titulo, "recreado": True}
        if reemplazo is None and slug in articulos and citado and articulos[slug].versiones[-1].estado == "DEROGADO":
            # Se derogó y después otra norma volvió a crear el artículo con ese número
            for k_r in range(len(cuerpo)):
                x = " ".join(y.strip() for y in cuerpo[k_r:k_r + 3] if y.strip()) if NOTA_RE.match(cuerpo[k_r].strip()) else ""
                if (mr := NOTA_RE.match(x)) and re.search(
                    rf"^Art[íi]culo\s+incorporado\s+por\b|\bse\s+incorpora\s+el\s+art[íi]culo\s+{re.escape(numero)}\b", _nota_cuerpo(mr), re.IGNORECASE
                ):
                    inf_r = _info_nota(_nota_cuerpo(mr))
                    reemplazo = {"fecha": inf_r["fecha"], "norma": inf_r["norma"], "titulo": "", "texto": inf_r["texto"], "recreado": True}
                    break
        if reemplazo is None and slug in articulos and citado and slug == bloque_previo:
            # Texto posterior entre comillas sin nota de reemplazo inmediata (restitución, "extremo modificado"):
            # es una versión nueva del mismo artículo, con fecha de la última nota fechada; requiere cotejo.
            prev = articulos[slug]
            f = prev.ultima_fecha or ((prev.versiones[-1].hasta + timedelta(days=1)) if prev.versiones and prev.versiones[-1].hasta else None)
            reemplazo = {"fecha": f, "norma": prev.ultima_norma, "titulo": "", "cotejo": True, "texto": ""}
            if not prev.ultima_fecha:
                prev.advertencias.append("Fecha de la versión posterior no determinada con certeza.")
        bloque_previo = base_slug
        if reemplazo is None and slug in articulos:
            # Número repetido sin nota de modificación: texto ajeno a la norma (p. ej. el SPIJ anexa al final el texto
            # de resoluciones modificatorias de OTRAS normas). Se descarta con advertencia; nunca se publica como vigente.
            articulos[slug].advertencias.append("Bloque con número repetido en la fuente descartado (texto ajeno o anexo).")
            bloque_previo = ""  # lo que venga citado después modifica a ese otro artículo, no a este
            continue

        # --- Recorrido del cuerpo aplicando notas
        texto_lineas: list[str] = [*primeras]
        eventos: list[dict[str, Any]] = []
        fin_mod: dict[str, Any] | None = None
        derog: dict[str, Any] | None = None
        incorp: dict[str, Any] | None = None
        notas: list[str] = []
        omitir = False
        abierto: int | None = None  # modificación cuyo texto quedó interrumpido por la nota de otra posterior
        i = 0
        parentesis = 0  # abiertos en la lista de concordancias que se omite
        while i < len(cuerpo):
            ln = cuerpo[i]
            st = ln.strip()
            nm = NOTA_RE.match(st)
            if not nm:
                if re.match(r"^CONCORDANCIAS?\b", st, re.IGNORECASE) or _CONCORDANCIA_SUELTA_RE.match(st):
                    omitir, parentesis = True, st.count("(") - st.count(")")
                elif omitir and st and parentesis > 0 and any(")" in x for x in cuerpo[i:i + 4]) and not _LISTA_RE.match(st):
                    parentesis += st.count("(") - st.count(")")  # «(Ley que incorpora… de Seguros y / Administradoras de Pensiones)»
                elif omitir and st and (_ENTRADA_CONCORDANCIA_RE.search(st) or _ABREV_NORMA_RE.match(st)):
                    parentesis = st.count("(") - st.count(")")
                elif omitir and st and not (_ENTRADA_CONCORDANCIA_RE.search(st) or _ABREV_NORMA_RE.match(st)):
                    omitir = False  # terminó la lista de concordancias: el texto normativo continúa
                if not omitir and abierto is not None:
                    citado_abierto = eventos[abierto]["nuevo"]
                    desde_nota = max((k for k, x in enumerate(citado_abierto) if x.startswith("\x00EVT")), default=-1) + 1
                    previas = citado_abierto[desde_nota:]
                    citado_abierto.append(ln)
                    mc = _CIERRE_COMILLA_RE.search(ln)
                    if mc and _comillas_abiertas("\n".join([*previas, ln[:mc.start()]])) == 0:
                        abierto = None
                elif not omitir:
                    texto_lineas.append(ln)
                i += 1
                continue
            omitir = False
            cn = _nota_cuerpo(nm)
            while i + 1 < len(cuerpo) and not re.search(r"siguiente\s*:\s*$", cn, re.IGNORECASE):
                nxt = cuerpo[i + 1].strip()
                if (
                    not nxt
                    or HEADING_RE.match(cuerpo[i + 1])
                    or NOTA_RE.match(nxt)
                    or _RUIDO_RE.match(nxt)
                    or nxt[0] in "\"“«" and not _PIDE_NOMBRE_RE.search(cn)
                    or _LISTA_RE.match(nxt)
                ):
                    break
                fin_cn = re.sub(r"(?:\s*\(\*+\))+\s*$", "", cn)  # «… desde el 1 de enero de 2026. (*)»: la llamada a otra nota no la continúa
                if re.search(r"\.\s*$", fin_cn) or (_NOTA_ACABADA_RE.search(fin_cn) and nxt[0].isupper()):
                    # La nota terminó una oración con punto: continuar si sigue otra oración de la misma nota
                    # (p. ej. regla de transición "...bajo las normas anteriores..., cuyo texto es el siguiente:")
                    peek: list[str] = []
                    k_p = i + 1
                    while k_p < len(cuerpo):
                        pst = cuerpo[k_p].strip()
                        if (
                            not pst
                            or HEADING_RE.match(cuerpo[k_p])
                            or NOTA_RE.match(pst)
                            or _RUIDO_RE.match(pst)
                            or pst[0] in "\"“«"
                            or _LISTA_RE.match(pst)
                        ):
                            break
                        peek.append(pst)
                        k_p += 1
                    peek_txt = " ".join(peek)
                    if not (
                        re.search(r"texto\s+es\s+el\s+siguiente\s*:?", peek_txt, re.IGNORECASE)
                        or _CONT_NOTA_RE.match(nxt)
                    ):
                        break
                i += 1
                cn += " " + nxt
            info = _info_nota(cn)
            i += 1
            if info["tipo"] == "nota":
                notas.append(info["texto"])
                k = next((x for x in range(i, len(cuerpo)) if cuerpo[x].strip()), None)
                if k is not None and re.search(r"en los siguientes t[ée]rminos\s*:$", info["texto"], re.IGNORECASE) and cuerpo[k].strip()[0] in "\"“«":
                    citado_n, sig_n, cerrado_n = _texto_entre_comillas(cuerpo, k)
                    if cerrado_n:  # «se aprueba un precedente…, en los siguientes términos: “…”»: lo dice la resolución, no el artículo
                        notas[-1] += " " + " ".join(x.strip() for x in citado_n if x.strip())
                        i = sig_n
                continue
            if info["estructura"]:
                notas.append(info["texto"])
                if info["tipo"] == "incorporacion":
                    raiz = re.match(r"^[a-z0-9]+", base_slug)
                    estructura = {**info, "base": raiz.group(0) if raiz else base_slug}
                    cola = texto_lineas[len(_quitar_cola_estructural(texto_lineas)):]
                    if any(_ESTRUCTURA_RE.match(x.strip().lstrip("\"“«").strip()) or _es_mayusculas(x) for x in cola):
                        texto_lineas = _quitar_cola_estructural(texto_lineas)
                continue
            if info["total"] and info["tipo"] == "modificacion" and info["sigue_texto"]:
                # «Artículo modificado por la Ley N° 30323…: "h) Por haberse abierto…"»: solo se transcribe ese literal
                primera_n = next((x.strip() for x in cuerpo[i:] if x.strip()), "")
                m_lit = re.match(r"[\"“«]\s*(?:([b-zñ])\)|([2-9]|[1-9]\d)[.)])\s", primera_n)
                marca_n = (m_lit.group(1) or m_lit.group(2)) if m_lit else None
                if marca_n and any(re.match(rf"[\"“«]?\s*{re.escape(marca_n)}\s*[.)]", x.strip()) for x in texto_lineas):
                    info = {**info, "total": False, "alcance": f"{'literal' if m_lit.group(1) else 'numeral'} {marca_n})"}
            if info["total"] and info["tipo"] == "modificacion" and info["sigue_texto"]:
                resto = [x for x in cuerpo[i:] if x.strip()]
                if not resto or (len(resto) <= 3 and all(len(x) < 100 for x in resto)):
                    nuevo_titulo = " ".join(x.strip().strip("\"“”«» ") for x in resto).strip()
                    fin_mod = {**info, "titulo": nuevo_titulo}
                    i = len(cuerpo)
                else:
                    eventos.append({**info, "nuevo": cuerpo[i:]})
                    i = len(cuerpo)
                continue
            if info["total"] and info["tipo"] == "modificacion" and not info["sigue_texto"]:
                # «" En caso de que el agente tenga hijos… "(2)» y «(2) Artículo modificado por la Ley N° 30323»: se le añadió ese párrafo
                escritas = [x.strip() for x in texto_lineas if x.strip() and not x.startswith("\x00EVT")]
                if len(escritas) > 1 and escritas[-1][0] in "\"“«" and MARCA_RE.search(escritas[-1]):
                    info = {**info, "tipo": "incorporacion", "total": False}
            if info["total"] and info["tipo"] == "derogacion":
                derog = info
                continue
            if info["total"] and info["tipo"] == "incorporacion":
                incorp = info
                if mp := re.search(r"Posteriormente,?\s+dich[oa]\s+(?:Decreto|Ley)\b.{0,40}?\bfue\s+derogad[oa]\s+por\b.*", info["texto"], re.IGNORECASE):
                    # se incorporó con una norma que después se derogó: el artículo rigió solo entre las dos
                    if f_p := _fecha(_FECHA_PUB_RE.search(mp.group(0))):
                        derog = {**info, "fecha": f_p + timedelta(days=1)}
                continue
            if info["tipo"] == "modificacion" and info["sigue_texto"] and not info.get("epigrafe"):
                resto = [x for x in cuerpo[i:] if x.strip()]
                if not resto or (len(resto) <= 3 and all(len(x) < 100 for x in resto) and not any(_CIERRE_COMILLA_RE.search(x) for x in resto)):
                    fin_mod = {**info, "titulo": " ".join(x.strip().strip("\"“”«» ") for x in resto).strip(), "cotejo": True}
                    i = len(cuerpo)
                    continue
            nuevo = None
            if info["sigue_texto"] and i < len(cuerpo):
                k = i
                while k < len(cuerpo) and not cuerpo[k].strip():
                    k += 1
                varios = bool(re.match(r"(?:numerales|incisos|literales|parrafos|acapites)\b|.*\d\)?\s+al\s+\d|\w+\s+y\s+\w+\s+parrafos?\b", str(info.get("alcance") or "")))
                titulo_nuevo, sig_k = "", next((x for x in range(k + 1, len(cuerpo)) if cuerpo[x].strip()), None)
                if sig_k is not None and re.fullmatch(r"[A-ZÁÉÍÓÚÑ][^.:;\"“”«»]{3,140}", cuerpo[k].strip()) and re.match(
                        rf"[\"“«]\s*Art[íi]culo\s+{re.escape(numero)}\b", cuerpo[sig_k].strip()):
                    titulo_nuevo, k = cuerpo[k].strip(), sig_k  # «Nacionalidad⏎"Artículo 52.- Son peruanos…»
                nuevo, i, cerrado = _texto_entre_comillas(cuerpo, k, varios)
                if nuevo and cerrado:  # «22. “Financiamiento del terrorismo…”»: la comilla quedó después del número
                    nuevo[0] = re.sub(r"^(\s*(?:\d+|[a-zñ])[.)]\s*)[“«]", r"\1", nuevo[0])
                if nuevo and len(nuevo) >= 2 and re.fullmatch(r"[\"“«]?\s*Art[íi]culo\s*", nuevo[0].strip(), re.IGNORECASE):
                    nuevo = [nuevo[0].rstrip() + " " + nuevo[1].lstrip(), *nuevo[2:]]
                hm = HEADING_RE.match(nuevo[0].strip()) if nuevo else None
                if hm and not info["total"] and not info.get("epigrafe"):  # «"Artículo 104. El / Congreso puede…»: el encabezado no es texto del párrafo
                    tit_n, resto_n = _titulo_y_cuerpo(hm.group("rest"))
                    if not tit_n:
                        tit_n, resto_n = _epigrafe_con_punto(resto_n, nuevo[1:])
                    sigue_n = next((x.strip() for x in nuevo[1:] if x.strip()), "")
                    if tit_n and not (sigue_n[:1].islower() and not resto_n):
                        titulo_nuevo = tit_n
                        nuevo[0:1] = [(hm.group("q") or "") + x for x in resto_n[:1]] + resto_n[1:]
                    else:
                        nuevo[0] = (hm.group("q") or "") + hm.group("rest")
                sigue = not cerrado and abierto is None and bool(nuevo) and (varios or _continua_cita(cuerpo, i, nuevo[0]))
                if not cerrado and not sigue:
                    notas.append(f"[consolidación] texto nuevo sin cierre de comillas: {info['texto'][:100]}")
            else:
                sigue, titulo_nuevo = False, ""
            if info["pendiente"] and nuevo and not sigue:  # el texto que todavía no rige se conserva en la nota
                info = {**info, "texto": info["texto"] + " " + " ".join(x.strip() for x in nuevo if x.strip())}
            eventos.append({**info, "nuevo": nuevo, "titulo_nuevo": titulo_nuevo})
            (texto_lineas if abierto is None else eventos[abierto]["nuevo"]).append(f"\x00EVT{len(eventos) - 1}")
            if sigue:
                abierto = len(eventos) - 1

        if fin_mod and sumilla_sig:
            fin_mod["titulo"] = (fin_mod.get("titulo", "") + " " + sumilla_sig).strip()
            sumilla_pendiente = ""
        fechas_bloque = [x for x in [*(e.get("fecha") for e in eventos), (derog or {}).get("fecha"), (incorp or {}).get("fecha")] if x and x < SIN_REGIR]

        def materializar(ls: list[str]) -> str:
            return _limpiar([x for x in ls if not x.startswith("\x00EVT")])

        # --- Artículo destino
        art = articulos.get(slug)
        if art is None:
            art = ArticuloConsolidado(
                numero=numero,
                slug=slug,
                titulo=titulo,
                ruta_estructural=ruta_estr,
                orden_documento=len(orden) + 1,
            )
        else:
            if titulo:
                _conservar_titulo(art, titulo)
            if ruta_estr and not art.ruta_estructural:
                art.ruta_estructural = ruta_estr

        desde = vigencia_original
        origen = None
        if reemplazo is not None:
            desde = reemplazo["fecha"]
            origen = reemplazo["norma"]
            if reemplazo.get("en_bloque") and incorp and incorp["fecha"] and desde and incorp["fecha"] > desde:
                desde, origen = incorp["fecha"], incorp["norma"]  # el título se cambió sin este artículo, que se creó después
                notas.append(incorp["texto"])
            if reemplazo.get("titulo"):
                _conservar_titulo(art, reemplazo["titulo"])
            if art.versiones:
                prev = art.versiones[-1]
                if not reemplazo.get("recreado"):  # si se volvió a crear, la anterior sigue terminando el día en que se derogó
                    if reemplazo["fecha"]:
                        prev.hasta = reemplazo["fecha"] - timedelta(days=1)
                    prev.estado = _estado_cerrada(prev.hasta)
        elif sustituye_unica and sustituye_unica["fecha"]:
            desde, origen = sustituye_unica["fecha"], sustituye_unica["norma"]
            notas.append(sustituye_unica["texto"])
        elif incorp:
            desde, origen = incorp["fecha"] or desde, incorp["norma"]
            notas.append(incorp["texto"])
        elif (est_inc := incorporados_en.get(base_slug)) and not art.versiones and not est_inc.get("repetido") and not (
                (base_slug in reemplazados_en or base_slug in derogados_en) and numerados.count(base_slug) > 1):
            desde, origen = est_inc["fecha"], est_inc["norma"]
            notas.append(est_inc["texto"])
        elif estructura and re.match(rf"^{re.escape(estructura['base'])}-[a-z]+$", base_slug):
            desde, origen = estructura["fecha"] or desde, estructura["norma"]
        elif estructura and base_slug != estructura["base"] and not base_slug.startswith(estructura["base"] + "-"):
            estructura = None

        if (en_bloque := incorporados_en.get(base_slug)) and en_bloque.get("derogada") and desde == en_bloque["fecha"]:
            derog = derog or en_bloque["derogada"]
        if (en_cap := derogados_en.get(base_slug)) and en_cap["fecha"] > (desde or date.min):  # no alcanza a lo que se creó después
            derog = derog or en_cap

        version = Version(
            texto="", desde=desde, origen=origen,
            requiere_cotejo=bool((reemplazo and (reemplazo.get("cotejo") or reemplazo.get("fecha_incierta")))
                                 or (incorp and incorp.get("fecha_incierta"))),
        )
        nuevas: list[Version] = [version]
        actuales = list(texto_lineas)

        def _clave_inicio(lines: list[str], k: int = 0) -> str:
            """Primeras palabras desde el renglón k (la fuente a veces corta el párrafo: «"En / cualquier etapa…»)."""
            cab = ""
            for x in lines[k:k + 8]:
                if x.startswith("\x00EVT") or (cab and _rotulo_norm(x)):
                    break
                cab = re.sub(r"\W+", " ", f"{cab} {x}").strip().lower()
                if len(cab) >= 40:
                    break
            return cab[:40]

        def _ubicar_afectado(lines: list[str], pos: int, ev: dict[str, Any]) -> tuple[int, int] | None:
            j = pos - 1
            while j >= 0 and (not lines[j].strip() or lines[j].startswith("\x00EVT")):
                j -= 1
            if j < 0:
                return None
            nuevo_ev = [nl for nl in (ev.get("nuevo") or []) if nl.strip() and not nl.startswith("\x00EVT")]
            primera = nuevo_ev[0] if nuevo_ev else None
            clave = _clave_inicio(nuevo_ev)
            rot_nuevo = _rotulo_norm(primera) if primera else None
            m_o = re.match(r"^(primer|segundo|tercer|cuarto)o?\s+y\s+(segundo|tercer|cuarto|quinto)o?\s+parrafos?$", str(ev.get("alcance") or ""))
            if m_o and primera:  # «Primer y segundo párrafo modificado»
                ord_p = ["primer", "segundo", "tercer", "cuarto", "quinto"]
                ini = [k for k in range(j + 1) if lines[k].strip() and not lines[k].startswith("\x00EVT") and (k == 0 or not lines[k - 1].strip())]
                a_p, b_p = ord_p.index(m_o.group(1)), ord_p.index(m_o.group(2))
                if b_p < len(ini):
                    return (ini[a_p], ini[b_p + 1] - 1 if b_p + 1 < len(ini) else j)
            # Lo inmediatamente anterior lo introdujo otra modificación del mismo inciso: se retira completo
            previo = getattr(lines[j], "ev", None)
            if primera and previo is not None:
                bloque = [k for k in range(j + 1) if getattr(lines[k], "ev", None) == previo and lines[k].strip()]
                ini = lines[bloque[0]]
                if (rot_nuevo and _rotulo_norm(ini) == rot_nuevo) or (not rot_nuevo and _clave_inicio(lines, bloque[0]) == clave):
                    return (bloque[0], j)
            if rot_nuevo is None and not primera and ev["tipo"] == "derogacion":
                # «Numeral 38.2 derogado», «Literal d) derogado»: el rótulo está en la nota
                m_a = re.match(r"^(?:numeral|inciso|literal|parrafo|acapite)\s+([\w.\-]*[\w)])$", str(ev.get("alcance") or ""))
                rot_nuevo = _rotulo_norm(m_a.group(1).rstrip(")") + (") " if m_a.group(1)[0].isalpha() else ". ")) if m_a else None
            if rot_nuevo:
                cand = [k for k in range(j, -1, -1) if not lines[k].startswith("\x00EVT") and _rotulo_norm(lines[k]) == rot_nuevo]
                # Con listas anidadas hay varios «i)» o «5.»: vale el que empieza igual que el texto nuevo; si no, el que se
                # escribe igual («i)» no es «i.»); si no, el más cercano.
                if primera and cand:
                    signo = _signo_rotulo(primera)
                    cand = (
                        [k for k in cand if _clave_inicio(lines, k)[:30] == clave[:30]]
                        or [k for k in cand if _signo_rotulo(lines[k]) == signo]
                        or cand
                    )
                if cand:
                    return (cand[0], j)
            elif primera and len(clave) >= 20:
                for k in range(j, -1, -1):
                    if lines[k].strip() and not lines[k].startswith("\x00EVT") and _clave_inicio(lines, k)[:30] == clave[:30]:
                        return (k, j)
            if ev["tipo"] == "derogacion" and re.fullmatch(r"numeral|inciso|literal", str(ev.get("alcance") or "")) and not _rotulo_norm(lines[j]):
                # «2. Del sordomudo… / Empero, si aprenden… (*)» y «Numeral derogado»: se va el numeral con todos sus párrafos
                for k in range(j - 1, -1, -1):
                    if lines[k].startswith("\x00EVT") or MARCA_RE.search(lines[k]):
                        break
                    if (rot := _rotulo_norm(lines[k])) and (rot[0].isdigit() if ev["alcance"] == "numeral" else True):
                        return (k, j)
            if MARCA_RE.search(lines[j]):
                k = j
                while k > 0 and lines[k - 1].strip() and not lines[k - 1].startswith("\x00EVT"):
                    # Si lines[k] ya abre cita o tiene rótulo propio, o la línea previa cierra otra cita, no absorberla
                    if lines[k].strip()[:1] in "\"“«" or _rotulo_norm(lines[k]) or _CIERRE_COMILLA_RE.search(lines[k - 1]):
                        break
                    # Oración terminada y mayúscula: es el párrafo anterior, que no cambió, aunque no los separe un renglón en blanco
                    if re.search(r"[.:;]$", lines[k - 1].strip()) and lines[k].strip()[:1].isupper():
                        break
                    k -= 1
                return (k, j)
            # La fuente olvidó el «(*)»: «Tercer párrafo modificado», y lo que precede a la nota es justo el tercer párrafo
            m_o = re.match(r"^(primer|segundo|tercer|cuarto|quinto|sexto)o?\s+parrafo$", str(ev.get("alcance") or ""))
            if m_o and primera:
                ini = [k for k in range(j + 1) if lines[k].strip() and not lines[k].startswith("\x00EVT") and (k == 0 or not lines[k - 1].strip())]
                if len(ini) == ["primer", "segundo", "tercer", "cuarto", "quinto", "sexto"].index(m_o.group(1)) + 1:
                    return (ini[-1], j)
            return None

        def _cambiar_en_linea(lines: list[str], pos: int, ev: dict[str, Any]) -> bool:
            """«Acápite iv) modificado»: el acápite está dentro de un párrafo corrido, «(iii) …; (iv) …; (v) …»."""
            m_a = re.match(r"^(?:acapite|numeral|inciso|literal)\s+\(?([ivx]+)\)?$", str(ev.get("alcance") or ""))
            nuevo = re.sub(r"\s+", " ", " ".join(x.strip() for x in ev.get("nuevo") or [] if x.strip() and not x.startswith("\x00EVT"))).strip(" \"“”")
            if not m_a or not nuevo.lower().startswith(f"({m_a.group(1)})"):
                return False
            for k in range(pos - 1, -1, -1):
                m_l = re.search(rf"(?<=[;:,.] )\({m_a.group(1)}\) .*?(?=\s*\([ivx]+\) |$)", lines[k])
                if m_l and not lines[k].startswith("\x00EVT"):
                    cola = m_l.group(0).rstrip()
                    if cola[-1:] in ".;" and nuevo[-1:] in ".;":
                        nuevo = nuevo[:-1] + cola[-1]
                    lines[k] = lines[k][: m_l.start()] + nuevo + lines[k][m_l.end():]
                    return True
            return False

        def _cambiar_extremo(lines: list[str], pos: int, ev: dict[str, Any]) -> bool:
            """«Extremo modificado»: cambia un trozo del párrafo, y el resto del párrafo sigue igual."""
            nuevo = re.sub(r"\s+", " ", " ".join(x.strip() for x in ev.get("nuevo") or [] if x.strip() and not x.startswith("\x00EVT"))).strip(" \"“”")
            j = next((k for k in range(pos - 1, -1, -1) if lines[k].strip() and not lines[k].startswith("\x00EVT")), None)
            if j is None or len(nuevo) < 20 or not str(ev.get("alcance") or "").startswith("extremo"):
                return False
            for k in range(j, -1, -1):  # «…extranjera, que recibe (*) del sujeto obligado…»: la llamada dice hasta dónde llega el cambio
                m_x = re.search(r"\s*\(\*+\)(?=\s+[a-záéíóúñ])", lines[k])
                if m_x and _rotulo_norm(lines[k]) and _rotulo_norm(lines[k]) == _rotulo_norm(nuevo):
                    lines[k] = nuevo + lines[k][m_x.end():]
                    return True
            p = lines[j].find(nuevo[:25])
            if p > 0 and MARCA_RE.search(lines[j]):  # la frase nueva reemplaza a la que empieza igual, dentro del párrafo
                lines[j] = lines[j][:p] + nuevo
                return True
            return False

        def _apartar_incorporados(lines: list[str], idxs: list[int], rige: date | None) -> None:
            """Lo incorporado viene escrito encima de su nota: se guarda en el evento para que aparezca solo desde su fecha."""
            for idx in idxs:
                ev = eventos[idx]
                marcador = f"\x00EVT{idx}"
                if ev["tipo"] != "incorporacion" or ev["nuevo"] or not ev["fecha"] or (rige and ev["fecha"] <= rige) or marcador not in lines:
                    continue
                j = lines.index(marcador) - 1
                while j >= 0 and (not lines[j].strip() or lines[j].startswith("\x00EVT")):
                    j -= 1
                if j < 0 or not MARCA_RE.search(lines[j]):
                    continue
                k = j
                if _CIERRE_COMILLA_RE.search(lines[j]):  # «" 66.8 … a) … b) … " (*)»: desde donde se abrieron las comillas
                    while k > 0 and lines[k].strip()[:1] not in ("\"", "“", "«") and not (k < j and _CIERRE_COMILLA_RE.search(lines[k])):
                        k -= 1
                if lines[k].strip()[:1] not in ("\"", "“", "«"):
                    k = j
                    while k > 0 and lines[k - 1].strip() and not lines[k - 1].startswith("\x00EVT"):
                        k -= 1
                        if lines[k].strip()[:1] in "\"“«":
                            break
                while str(ev.get("alcance") or "").startswith(("parrafos", "incisos", "numerales", "literales")):
                    # «Párrafos adicionados»: también los de arriba, cada uno entre sus comillas y con su llamada
                    p_a = next((x for x in range(k - 1, -1, -1) if lines[x].strip() and not lines[x].startswith("\x00EVT")), None)
                    if p_a is None or lines[p_a].strip()[:1] not in ("\"", "“", "«") or not MARCA_RE.search(lines[p_a]):
                        break
                    k = p_a
                if lines[k].strip()[:1] in ("\"", "“", "«") or _rotulo_norm(lines[k]):
                    ev["nuevo"] = list(lines[k : j + 1])
                    for m_i in range(k, j + 1):
                        lines[m_i] = ""

        def _extraer_titulo_epigrafe(nuevo_blk: list[str] | None) -> str:
            if not nuevo_blk:
                return ""
            joined = " ".join(x.strip() for x in nuevo_blk if x.strip())
            joined = re.sub(r"\s+", " ", joined).strip().strip("\"“”«»").strip()
            joined = re.sub(r"^(?:Art[íi]culo|ART[ÍI]CULO)\s+" + _NUM + r"\s*[°º]?\s*[.\-–—]+\s*", "", joined)
            return joined.strip().rstrip(".-–— ")

        # Dividir eventos en segmentos separados por modificaciones totales
        segmentos: list[tuple[int | None, list[int]]] = []
        parciales_seg: list[int] = []
        for idx, ev in enumerate(eventos):
            if ev["total"]:
                if parciales_seg:
                    segmentos.append((None, parciales_seg))
                    parciales_seg = []
                segmentos.append((idx, []))
            else:
                parciales_seg.append(idx)
        if parciales_seg:
            segmentos.append((None, parciales_seg))

        for total_idx, seg_idxs in segmentos:
            if total_idx is not None:
                ev = eventos[total_idx]
                version.texto = materializar(actuales)
                if ev["fecha"]:
                    version.hasta = ev["fecha"] - timedelta(days=1)
                version.estado = _estado_cerrada(version.hasta)
                nuevo_tot = list(ev["nuevo"] or [])
                first_ne = next((k_n for k_n, x_n in enumerate(nuevo_tot) if x_n.strip()), None)
                if first_ne is not None:
                    hm_tot = HEADING_RE.match(nuevo_tot[first_ne].strip())
                    if hm_tot:
                        tit_tot, rest_tot = _titulo_y_cuerpo(hm_tot.group("rest"))
                        if not tit_tot:
                            tit_tot, rest_tot = _epigrafe_con_punto(rest_tot, nuevo_tot[first_ne + 1:])
                        if not tit_tot and not "".join(rest_tot).strip():
                            tit_tot, n_epi = _epigrafe_debajo(nuevo_tot[first_ne + 1:])
                            nuevo_tot[first_ne + 1 : first_ne + 1 + n_epi] = [""] * n_epi
                        if tit_tot:
                            _conservar_titulo(art, tit_tot, nuevas)
                        nuevo_tot[first_ne : first_ne + 1] = rest_tot
                actuales = nuevo_tot
                version = Version(texto="", desde=ev["fecha"], origen=ev["norma"], requiere_cotejo=bool(ev.get("fecha_incierta")))
                nuevas.append(version)
                continue

            _apartar_incorporados(actuales, seg_idxs, version.desde)

            # Aplicar eventos parciales en orden cronológico (agrupando los de la misma fecha en una sola versión)
            ordenados = sorted(seg_idxs, key=lambda idx: (eventos[idx]["fecha"] or version.desde or date.min, idx))
            grupos: list[list[int]] = []
            for idx in ordenados:
                f_ev = eventos[idx]["fecha"]
                if grupos and f_ev and eventos[grupos[-1][0]]["fecha"] == f_ev:
                    grupos[-1].append(idx)
                else:
                    grupos.append([idx])

            for grupo in grupos:
                f_grp = eventos[grupo[0]]["fecha"]
                norma_grp = next((eventos[i_g]["norma"] for i_g in grupo if eventos[i_g].get("norma")), None)
                if f_grp and version.desde and f_grp > version.desde:
                    version.texto = materializar(actuales)
                    version.hasta = f_grp - timedelta(days=1)
                    version.estado = _estado_cerrada(version.hasta)
                    version = Version(texto="", desde=f_grp, origen=norma_grp, requiere_cotejo=True)
                    nuevas.append(version)
                else:
                    version.requiere_cotejo = True
                    if not f_grp:
                        for i_g in grupo:
                            art.advertencias.append(f"Fecha no determinada en: {eventos[i_g]['texto'][:110]}")

                for idx in grupo:
                    ev = eventos[idx]
                    marcador = f"\x00EVT{idx}"
                    if marcador not in actuales:
                        continue
                    pos = actuales.index(marcador)
                    if ev.get("titulo_nuevo"):
                        _conservar_titulo(art, ev["titulo_nuevo"], nuevas[:-1])
                    if ev.get("epigrafe"):
                        nuevo_tit = _extraer_titulo_epigrafe(ev.get("nuevo"))
                        if nuevo_tit:
                            antes = [k_e for k_e in range(pos) if actuales[k_e].strip() and not actuales[k_e].startswith("\x00EVT")]
                            if len(antes) == 1 and not art.titulo and MARCA_RE.search(actuales[antes[0]]) and len(actuales[antes[0]]) < 250:
                                # epígrafe largo y con punto que quedó como primer párrafo: era el nombre anterior del artículo
                                art.titulo = MARCA_RE.sub("", actuales[antes[0]]).strip().rstrip(".")
                                actuales[antes[0]] = ""
                            _conservar_titulo(art, nuevo_tit, nuevas[:-1])
                            # nombre anterior partido en varios renglones: era el título, no texto del artículo
                            previo_tit = " ".join(x.strip() for x in actuales[:pos] if x.strip() and not x.startswith("\x00EVT"))
                            if ev.get("alcance", "").startswith("nombre") and len(previo_tit) < 250 and not re.search(r"[.:;]$", previo_tit):
                                for m_i in range(pos):
                                    if not actuales[m_i].startswith("\x00EVT"):
                                        actuales[m_i] = ""
                        actuales[pos] = ""
                        if ev.get("fecha_incierta"):
                            art.advertencias.append(f"Entrada en vigencia diferida no computable: {ev['texto'][:110]}")
                        notas.append(ev["texto"])
                        continue
                    if ev["tipo"] == "modificacion" and (_cambiar_en_linea(actuales, pos, ev) or _cambiar_extremo(actuales, pos, ev)):
                        actuales[pos] = ""
                        notas.append(ev["texto"])
                        continue
                    if ev["tipo"] in ("modificacion", "derogacion"):
                        span = _ubicar_afectado(actuales, pos, ev)
                        siguiente_ln = next((x.strip() for x in actuales[pos + 1:] if x.strip() and not x.startswith("\x00EVT")), "")
                        if (
                            ev["tipo"] == "modificacion" and not ev["sigue_texto"] and not ev["nuevo"] and span is not None
                            and (not siguiente_ln or siguiente_ln[0] not in "\"“«")
                            and _rotulo_norm(siguiente_ln) != _rotulo_norm(next((x for x in actuales[span[0]:span[1] + 1] if x.strip()), ""))
                        ):
                            # la fuente avisa del cambio pero no transcribe el texto nuevo: se conserva el conocido y se avisa
                            art.advertencias.append(f"Modificación sin texto nuevo en la fuente: {ev['texto'][:110]}")
                        elif span is not None:
                            for m_i in range(span[0], span[1] + 1):
                                if not actuales[m_i].startswith("\x00EVT"):
                                    actuales[m_i] = ""
                        else:
                            art.advertencias.append(f"No se ubicó el texto afectado por: {ev['texto'][:110]}")
                    bloque_nuevo = _marcar(ev["nuevo"] or [""], idx)
                    _apartar_incorporados(bloque_nuevo, seg_idxs, ev["fecha"])
                    actuales[pos : pos + 1] = bloque_nuevo
                    if ev.get("fecha_incierta"):
                        art.advertencias.append(f"Entrada en vigencia diferida no computable: {ev['texto'][:110]}")
                    notas.append(ev["texto"])
        version.texto = materializar(actuales)

        for v in nuevas:
            if not v.texto.strip():
                art.advertencias.append(f"Quedó sin texto la versión que rige desde {v.desde} ({v.origen}).")
        nuevas = [v for v in nuevas if v.texto.strip()]
        if colision:
            previo = articulos[base_slug]
            if previo.versiones and nuevas and previo.versiones[-1].texto == nuevas[-1].texto:
                continue  # repetición idéntica en la fuente (p.ej. fe de erratas)
            for v in nuevas:
                v.requiere_cotejo = True
            art.advertencias.append("Número de artículo repetido en la fuente sin nota de modificación.")
        if not nuevas and not art.versiones:
            continue
        art.versiones.extend(nuevas)
        art.notas.extend(notas)
        if fechas_bloque:
            art.ultima_fecha = max(fechas_bloque)
        if fin_mod:
            esperando[base_slug if reemplazo is None and not colision else slug] = fin_mod
            art.notas.append(fin_mod["texto"])
        if derog and art.versiones:
            ult = art.versiones[-1]
            ult.estado = "INCONSTITUCIONAL" if derog.get("inconstitucional") else "SUSTITUIDO" if derog.get("traslado") else "DEROGADO"
            if derog.get("traslado"):
                ult.nota_vigencia = f"Pasó a ser el artículo {derog['traslado']}. Nota de la fuente: «{derog['texto']}»"
            if derog["fecha"]:
                ult.hasta = derog["fecha"] - timedelta(days=1)
                if ult.hasta >= date.today():
                    ult.estado = "VIGENTE"  # la derogación ya está publicada, pero todavía no rige
            else:
                art.advertencias.append("Derogación sin fecha determinable.")
            art.notas.append(derog["texto"])
        if slug not in articulos:
            articulos[slug] = art
            orden.append(slug)

    for s, info in esperando.items():
        if s in articulos:
            articulos[s].advertencias.append("Modificación anunciada sin texto nuevo localizado.")
            articulos[s].versiones[-1].requiere_cotejo = True
    ajenos = _articulos_ajenos(lineas)
    resultado = [articulos[s] for s in orden if articulos[s].versiones and not (s in ajenos and not any("incorporad" in x.lower() for x in articulos[s].notas))]
    for art in resultado:
        _quitar_sin_regir(art)
    resultado = [art for art in resultado if art.versiones]  # se incorporó con una reforma que no rige: todavía no existe
    for art in resultado:
        _cerrar_version_temporal(art)
        if anulada := next((n for n in art.notas if _ANULA_FRASES_RE.search(n)), None):
            # La fuente avisa que se anularon palabras del artículo y las deja escritas: quien lo lea tiene que saberlo
            art.versiones[-1].requiere_cotejo = True
            art.versiones[-1].nota_vigencia = art.versiones[-1].nota_vigencia or f"El texto conserva palabras anuladas por el Tribunal Constitucional. Nota de la fuente: «{anulada.strip()}»"
        _avisar_reforma_sin_texto(art)
        for k in range(1, len(art.versiones)):
            prev, v = art.versiones[k - 1], art.versiones[k]
            if re.search(rf"^\W*{_ELIPSIS}\W*$", v.texto, re.MULTILINE) and not re.search(rf"^\W*{_ELIPSIS}\W*$", prev.texto, re.MULTILINE):
                # La norma modificatoria transcribe solo los incisos cambiados ("(...)" = el resto no cambia)
                v.texto, sin_lugar = _fusionar_parcial(prev.texto, v.texto)
                v.requiere_cotejo = True
                if sin_lugar:
                    v.nota_vigencia = v.nota_vigencia or ("La fuente copia esta reforma con «(…)» y no se sabe en qué parte del artículo van estos párrafos, que no se muestran arriba: "
                                                          + " · ".join(f"«{x[:300]}»" for x in sin_lugar))
                art.advertencias.append(f"Modificación parcial con «(...)» fusionada por rótulos de inciso (versión {v.desde}).")
            elif prev.texto and len(v.texto) < 0.5 * len(prev.texto):
                v.requiere_cotejo = True
                art.advertencias.append(f"El texto sustituto (versión {v.desde}) es mucho más breve que el anterior: posible sustitución parcial.")
        _DONDE["articulo"] = art.slug
        for v in art.versiones:
            v.texto = _RENGLON_CORTADO_RE.sub(" ", v.texto)
            while (sin_rotulo := _ROTULO_AL_FINAL_RE.sub("", v.texto)) != v.texto:  # «Título IV … / Capítulo I»: puede haber varios
                v.texto = sin_rotulo
            v.texto = re.sub(r"(?<![A-Z] )\bEI(?= \w)", "El", v.texto)  # errata de lectura de la fuente
            if re.search(r"texto es el siguiente", v.texto, re.IGNORECASE):
                v.requiere_cotejo = True
            num = re.sub(r"^0+(?=\d{4,})", "", (_NORMA_RE.search(v.origen or "") or [None, None, ""])[2].upper())
            if not v.nota_vigencia and (regla := _vigencia_del_articulo(num)) and regla.get("sustento") and regla.get("rige", v.desde) == v.desde:
                v.nota_vigencia = (f"Rige desde esa fecha según: {regla['sustento']}." if not regla.get("por_comprobar") else
                                   f"Fecha por comprobar: {regla['sustento']}.")
                v.requiere_cotejo = v.requiere_cotejo or bool(regla.get("por_comprobar"))
                if regla.get("hasta") and v is art.versiones[-1] and not v.hasta:  # la ley fijó un plazo y ninguna otra reformó el artículo
                    v.hasta, v.estado = regla["hasta"], "VIGENTE" if regla["hasta"] >= date.today() else "DEROGADO"
            v.nota_vigencia = v.nota_vigencia or next(
                (f"Rige desde esa fecha según: {s.lstrip('?')}." for _, f, s in _VIGENCIA_DECLARADA.get(num, []) if f == v.desde), None)
            if repetido := inciso_repetido(v.texto):
                v.requiere_cotejo = True
                aviso = f"El inciso «{repetido}» aparece dos veces seguidas: uno puede ser el texto anterior a una reforma."
                v.nota_vigencia = f"{v.nota_vigencia.rstrip()} {aviso}" if v.nota_vigencia else aviso
    return resultado


def a_registros(arts: list[ArticuloConsolidado]) -> list[dict[str, Any]]:
    """Convierte a dicts serializables (fechas ISO)."""
    out = []
    for a in arts:
        out.append(
            {
                "numero": a.numero,
                "slug": a.slug,
                "titulo": a.titulo,
                "notas": a.notas,
                "advertencias": a.advertencias,
                "versiones": [
                    {
                        "texto": v.texto,
                        "desde": v.desde.isoformat() if v.desde else None,
                        "hasta": v.hasta.isoformat() if v.hasta else None,
                        "estado": v.estado,
                        "origen": v.origen,
                        "requiere_cotejo": v.requiere_cotejo,
                    }
                    for v in a.versiones
                ],
            }
        )
    return out
