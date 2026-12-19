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
from typing import Any

MESES = {
    "enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6, "julio": 7, "agosto": 8,
    "septiembre": 9, "setiembre": 9, "octubre": 10, "noviembre": 11, "diciembre": 12,
}

_NUM = r"(?:(?:APROB-)?(?:D[A-Z]{1,3}-(?:\d+|U)(?![\w])|\d+(?:\s*-\s*[A-Za-z](?![a-z]))?(?:\s+(?:bis|ter|qu[aá]ter))?)|[IVXLCDM]+|[ÚU]nico)"
HEADING_RE = re.compile(
    r"^(?P<q>[\"“«]\s*)?(?:Art[íi]culo|ART[ÍI]CULO)\s+(?P<num>" + _NUM + r")\s*[°º]?\s*"
    # «Artículo 53-A Prácticas abusivas», «Artículo 88 De los libros» o «Artículo 35 Negociación….» (SMV/SPIJ sin puntuación tras el número)
    r"(?:(?:[.\-–—]+\s*)+|(?<=\d-[A-Z])\s+(?=[A-ZÁÉÍÓÚÑ])|\s+(?=[A-ZÁÉÍÓÚÑ][a-záéíóúñ]+)(?!.{115})(?!.*[,:;]\s*$))(?P<rest>.*)$"
)
_NOTA_INICIO_NUM = (
    r"(?:Art[íi]culo|Numeral|Inciso|Literal|P[áa]rrafo|Ep[íi]grafe|Sumilla|"
    r"Disposici[óo]n|Cap[íi]tulo|Subcap[íi]tulo|T[íi]tulo|Secci[óo]n|Libro|"
    r"Extremo|Ac[áa]pite|(?:Primer|Segundo|Tercer|Cuarto|Quinto|[ÚU]ltimo)\w*\s+p[áa]rrafo|"
    r"De\s+conformidad|Confrontar|Rectificad[oa]|Fe\s+de\s+Erratas|Hacer\s+Click|"
    r"NOTA\b|Ver\b|El\s+presente|La\s+presente)\b"
)
NOTA_RE = re.compile(
    r"^(?:\(\*+\)\s*(?P<cuerpo>.+)|\(\d{1,2}\)\s*(?P<cuerpo_num>" + _NOTA_INICIO_NUM + r".+))$",
    re.IGNORECASE,
)
MARCA_RE = re.compile(r"(?:\s*\(\*+\)|\s*(?:\(\d{1,2}\)){2,}|(?<=[.;:\"”»])\s*\(\d{1,2}\))+\s*$")
_CONT_NOTA_RE = re.compile(
    r"^(?:La\s+citada|El\s+citado|Las\s+modificaciones|Los\s+procedimientos|La\s+reforma|"
    r"Dicha?\s+(?:norma|ley|resoluci[óo]n|disposici[óo]n|modificaci[óo]n)|Posteriormente|"
    r"Con\s+excepci[óo]n|Asimismo|En\s+ese\s+sentido|Vigente\s+a\s+partir|Entra\s+en\s+vigencia|"
    r"El\s+referido|La\s+referida|Para\s+tal\s+efecto|Cabe\s+precisar|Ver\b)",
    re.IGNORECASE,
)


def _nota_cuerpo(m: re.Match) -> str:
    return (m.group("cuerpo") or m.group("cuerpo_num") or "").strip()
_FECHA_PUB_RE = re.compile(
    r"publicad[oa]s?\s+el\s+(\d{1,2})(?:\s+(?:de\s+)?([a-záéíóú]+)\s+(?:de\s+|del\s+)?|[-/.](\d{1,2})[-/.])(\d{4})", re.IGNORECASE
)
_FECHA_VIG_RE = re.compile(
    r"(?:entr[óo] en vigencia|vigente a partir de|rige a partir de)[^.]*?\bel\s+(\d{1,2})\s+(?:de\s+)?([a-záéíóú]+)\s+(?:de\s+|del\s+)?(\d{4})",
    re.IGNORECASE,
)
# «La citada resolución entra en vigencia a los trescientos sesenta días (360) de su publicación»,
# «…a los treinta (30) días siguientes de su publicación»: plazo en días calendario; rige al día siguiente de vencido.
# Los días hábiles no se computan aquí (dependen del calendario de feriados): quedan como fecha incierta.
_PLAZO_VIG_RE = re.compile(
    r"entr(?:a|ar[áa]|[óo])\s+en\s+vigencia\s+a\s+los\s+[^.()\d]*?(?:\((\d+)\)\s*|(\d+)\s*)?d[ií]as\s*(?:\((\d+)\)\s*)?"
    r"(?:calendario\s+)?(?:siguientes\s+)?(?:a|de)\s+(?:la\s+fecha\s+de\s+)?su\s+publicaci[óo]n",
    re.IGNORECASE,
)
_NORMA_RE = re.compile(
    r"(Ley|Decreto Legislativo|Decreto Supremo|Decreto de Urgencia|Decreto Ley|Resoluci[óo]n[A-Za-z .]*)\s+N[º°o.]*\s*([\d\-A-Z/]+)",
    re.IGNORECASE,
)
_ACCION_RE = re.compile(
    r"^(?P<alcance>.+?)\s+(?P<accion>modificad[oa]s?|sustituid[oa]s?|derogad[oa]s?|incorporad[oa]s?|adicionad[oa]s?|agregad[oa]s?)\s+(?:por|seg[úu]n|mediante)\b",
    re.IGNORECASE,
)
_RUIDO_RE = re.compile(
    r"^(?:CONCORDANCIAS?\b|PROCESOS? CONSTITUCIONAL(?:ES)?\b|JURISPRUDENCIA\b|Enlace Web:|NOTA:|\(Incluye además)",
    re.IGNORECASE,
)
_ENTRADA_CONCORDANCIA_RE = re.compile(r"\[H\d+\]")
_ABREV_NORMA_RE = re.compile(
    r"^(?:R\.|D\.\s?S\.|D\.\s?Leg|D\.\s?Ley|D\.\s?U\.|LEY\b|Ley N|Res\.|RESOLUCI|R\.M\.|R\.S\.|R\.J\.|DIRECTIVA|Directiva|"
    r"Acuerdo\b|Ordenanza|Decreto Supremo|Decreto Legislativo|Resoluci[óo]n|Art\.\s?\d)"
)
_CIERRE_COMILLA_RE = re.compile(r"[\"”»]\s*(?:\(\*+\))?\s*$")


def _fecha(m: re.Match | None) -> date | None:
    if not m:
        return None
    try:
        g = m.groups()
        dia, anio = g[0], g[-1]
        mes = next(x for x in g[1:-1] if x).lower()
        return date(int(anio), int(mes) if mes.isdigit() else MESES[mes], int(dia))
    except (KeyError, ValueError):
        return None


def _estado_cerrada(hasta: date | None) -> str:
    """Una versión con sucesora sigue VIGENTE mientras la reforma no entre en vigencia (vacatio legis)."""
    return "VIGENTE" if hasta and hasta >= date.today() else "SUSTITUIDO"


def _sin_tildes(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


def slug_numero(numero: str) -> str:
    s = _sin_tildes(numero).lower()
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


def _info_nota(cuerpo: str) -> dict[str, Any]:
    """Clasifica una nota SPIJ."""
    cuerpo = re.sub(r"\s*\[H\d+\]\s*", " ", cuerpo).strip()  # «entra en vigencia [H1444482] a los…»
    m = _ACCION_RE.match(cuerpo)
    fecha_pub = _fecha(_FECHA_PUB_RE.search(cuerpo))
    fecha_vig = _fecha(_FECHA_VIG_RE.search(cuerpo))
    plazo = _PLAZO_VIG_RE.search(cuerpo)
    if not fecha_vig and plazo and fecha_pub:
        # el plazo corre desde el día siguiente a la publicación (art. 183 CC) y la norma rige al vencer:
        # Ley 27809, publicada el 08/08/2002 «a los sesenta (60) días siguientes» → vigente desde el 08/10/2002.
        fecha_vig = fecha_pub + timedelta(days=int(next(g for g in plazo.groups() if g)) + 1)
    vig = fecha_vig or (fecha_pub + timedelta(days=1) if fecha_pub else None)
    nm = _NORMA_RE.search(cuerpo)
    info: dict[str, Any] = {
        "tipo": "nota",
        "total": False,
        "estructura": bool(_ESTRUCTURA_RE.match(cuerpo)),
        "epigrafe": False,
        "fecha": vig,
        "norma": f"{nm.group(1)} N° {nm.group(2)}" if nm else None,
        "sigue_texto": bool(re.search(r"texto es el siguiente\s*:?\s*$", cuerpo, re.IGNORECASE)),
        "texto": re.sub(r"\s*\[H\d+\]\s*", " ", cuerpo).strip(),
        # "La citada ley entra en vigencia a los 15 días de la adecuación…": fecha no computable → cotejo
        "fecha_incierta": bool(re.search(
            r"entr(?:a|ó|ar[áa])\s+en\s+(?:vigencia|vigor)|rige\s+a\s+partir|se\s+aplica\s+a\s+partir|a\s+partir\s+de\s+las\s+elecciones",
            cuerpo, re.IGNORECASE)) and not fecha_vig
            # «…a los 360 días de su publicación; con excepción de …, que entran en vigencia al día siguiente»: dos fechas
            or bool(plazo and re.search(r"con\s+excepci[óo]n", cuerpo[plazo.end():], re.IGNORECASE)),
    }
    if not m:
        return info
    alcance = _sin_tildes(m.group("alcance")).lower().strip()
    accion = _sin_tildes(m.group("accion")).lower()
    info["estructura"] = bool(_ESTRUCTURA_RE.match(alcance))
    info["epigrafe"] = bool(re.match(r"^(?:epigrafe|sumilla|titulo\s+del\s+articulo)\b", alcance))
    info["total"] = bool(re.match(r"^(articulo|disposicion)\b", alcance)) and "parrafo" not in alcance
    if accion.startswith(("modific", "sustitu")):
        info["tipo"] = "modificacion"
    elif accion.startswith("derog"):
        info["tipo"] = "derogacion"
    else:
        info["tipo"] = "incorporacion"
    return info


_NOTA_PARCIAL_RE = re.compile(
    r"^(?:\(\*+\)|\(\d{1,2}\))\s*(?:P[áa]rrafo|Numeral|Inciso|Literal|Extremo|Ac[áa]pite|Ep[íi]grafe|Sumilla|(?:Primer|Segundo|Tercer|Cuarto|Quinto|[ÚU]ltimo)\w*\s+p[áa]rrafo)\b",
    re.IGNORECASE,
)


def _bloques(lineas: list[str]) -> list[tuple[re.Match, list[str], list[dict[str, str]]]]:
    out: list[tuple[re.Match, list[str], list[dict[str, str]]]] = []
    actual: tuple[re.Match, list[str], list[dict[str, str]]] | None = None
    tras_nota_parcial = False  # la reforma de un párrafo transcribe a veces el encabezado: «"Artículo 104. El…»
    stack: list[dict[str, str]] = []
    n_lineas = len(lineas)
    for idx, ln in enumerate(lineas):
        st = ln.strip()
        m = HEADING_RE.match(ln)
        if m and actual and tras_nota_parcial and m.group("q"):
            actual[1].append(ln)  # texto del párrafo sustituto: sigue dentro del mismo artículo
            tras_nota_parcial = False
            continue
        if NOTA_RE.match(st):
            tras_nota_parcial = bool(_NOTA_PARCIAL_RE.match(st))
        elif (st and st[0] in "\"“«") or m:
            tras_nota_parcial = False

        # Rastrear encabezados estructurales (Libro / Sección / Título / Capítulo / Subcapítulo) fuera de citas y notas
        if not m and st and st[0] not in "\"“«(" and not NOTA_RE.match(st):
            me = _ESTRUCTURA_HDR_RE.match(st)
            if me and len(st) <= 160:
                nivel = _sin_tildes(me.group("nivel")).lower()
                eid = slug_numero(me.group("id"))
                rotulo = (me.group("rotulo") or "").strip().strip(".-–— ")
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
        elif actual:
            actual[1].append(ln)
    if actual:
        out.append(actual)
    return out


# Determinantes que el SPIJ a veces deja solos al final del encabezado ("Artículo 104.- El").
_PALABRAS_SUELTAS = {"El", "La", "Los", "Las", "Lo", "Un", "Una", "Unos", "Unas", "Toda", "Todo", "Todos", "Todas"}


def _titulo_y_cuerpo(rest: str) -> tuple[str, list[str]]:
    r = rest.strip()
    marcado = bool(MARCA_RE.search(r))
    r_sin = MARCA_RE.sub("", r).strip().rstrip("\"”»").strip()
    limpio = r_sin.rstrip(".-–— ").strip()
    if not limpio:
        return "", (["(*)"] if marcado else [])
    m_lmv = re.match(r"^([A-ZÁÉÍÓÚÑ][^.:;]{1,90}?)\s*\.-\s*(\S.*)$", r)
    if m_lmv:  # "Finalidad.- El Registro es aquel…"
        return m_lmv.group(1).strip(), [m_lmv.group(2)]
    if _es_mayusculas(limpio) and len(limpio) <= 140:  # "ALCANCE DE LA PROHIBICIÓN."
        t = limpio.rstrip(". ")
        return t[:1] + t[1:].lower(), (["(*)"] if marcado else [])
    if limpio in _PALABRAS_SUELTAS:  # "Artículo 104.- El" + salto + "Congreso puede…": es el inicio del cuerpo
        return "", [r_sin]
    es_titulo = len(limpio) <= 150 and (r_sin.endswith((".-", "-")) or not re.search(r"[.;:,]$", r_sin))
    if es_titulo:
        return limpio, (["(*)"] if marcado else [])
    return "", [r]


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
    ult = raw_ult.strip("\"“”«»").strip()
    if (
        ult
        and ult[:1].isupper()
        and len(ult) <= 100
        and not NOTA_RE.match(ult)
        and not _es_mayusculas(ult)
        and not re.search(r"[.;:,)\]]$", ult)
        and not MARCA_RE.search(cuerpo[-1])
        and not _LISTA_RE.match(ult)
        and not re.search(r"\[H\d+\]", cuerpo[-1])
    ):
        return cuerpo[:-1], ult
    return cuerpo, ""


def _texto_entre_comillas(lineas: list[str], i: int) -> tuple[list[str], int, bool]:
    """Desde lineas[i] (que abre comillas) hasta la línea que cierra comillas. → (líneas, siguiente_i, cerrado)."""
    out: list[str] = []
    j = i
    while j < len(lineas):
        ln = lineas[j]
        out.append(ln)
        if _CIERRE_COMILLA_RE.search(ln) and not (j == i and re.match(r"^\s*[\"“«]\s*$", ln)):
            return out, j + 1, True
        j += 1
        if j < len(lineas) and (NOTA_RE.match(lineas[j].strip()) or _RUIDO_RE.match(lineas[j].strip())):
            return out, j, False
    return out, j, False


def _limpiar(lineas: list[str]) -> str:
    out: list[str] = []
    for ln in lineas:
        s = ln.strip()
        if not s:
            if out and out[-1] != "":
                out.append("")
            continue
        if re.search(r"Style Definitions|mso-|^Normal$|^false false", s):
            break
        if _RUIDO_RE.match(s) or (_es_mayusculas(s) and len(s) < 90 and not re.match(r"^[\"“«]?\s*(?:\d|[a-z]\))", s)):
            continue
        s = MARCA_RE.sub("", s)
        s = re.sub(r"\(\*+\)", "", s)
        s = re.sub(r"\s*RECTIFICADO POR FE DE ERRATAS\s*", " ", s, flags=re.IGNORECASE)
        s = re.sub(r"\s*\[H\d+\]\s*", " ", s)
        s = s.strip().strip("\"“”«»").strip()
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
        out.append(s)
    # Encabezados de sección/libro en minúsculas que quedaron al final ("Sucesión en General")
    while out and (out[-1] == "" or (
        len(out[-1]) < 70 and out[-1][:1].isupper() and not re.search(r"[.;:)\]]$", out[-1])
        and not _LISTA_RE.match(out[-1]) and len(out) > 1
    )):
        out.pop()
    return "\n".join(out).strip()


_ROTULO_RE = re.compile(r"^\s*([a-zñ]{1,2}\)|\d+(?:\.\d+)*\s*[.)\-]|[IVX]+[.)])\s")


def _fusionar_parcial(previo: str, nuevo: str) -> str:
    """Aplica una modificación transcrita con «(...)»: reemplaza (o agrega) los incisos por su rótulo."""
    out = previo.split("\n")
    for linea in nuevo.split("\n"):
        s = linea.strip()
        m = _ROTULO_RE.match(s)
        if not s or re.fullmatch(r"\(\s*\.\.\.\s*\)", s) or not m:
            continue
        clave = re.sub(r"\s+", "", m.group(1))
        idx = next((i for i, pl in enumerate(out) if (pm := _ROTULO_RE.match(pl.strip())) and re.sub(r"\s+", "", pm.group(1)) == clave), None)
        if idx is None:
            out.append(s)
        else:
            out[idx] = s
    return "\n".join(out)


def _quitar_cola_estructural(lineas: list[str]) -> list[str]:
    """Quita encabezados de capítulo incorporados que quedaron al final del bloque del artículo previo."""
    k = len(lineas)
    while k > 0:
        s = lineas[k - 1].strip()
        if not s or (len(s) < 100 and not re.search(r"[.;:]\s*(?:\(\*+\))?$", s)):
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
    r"^(?P<q>[\"“«]\s*)?(?P<unica>[ÚU]NICA\s+)?DISPOSICI[ÓO]N(?:ES)?\s+(?P<comp>COMPLEMENTARIAS?\s+)?(?P<kind>[A-ZÁÉÍÓÚ ]+?)\s*:?\s*$", re.IGNORECASE)
_ORD_UNIDADES = {"primera": 1, "segunda": 2, "tercera": 3, "cuarta": 4, "quinta": 5, "sexta": 6, "septima": 7, "setima": 7,
                 "octava": 8, "novena": 9}
_ORD_RE = re.compile(
    r"^(?P<q>[\"“«]\s*)?(?P<ord>(?:(?:d[eé]cim[oa]|vig[eé]sim[oa])\s*)?(?:primera|segunda|tercera|cuarta|quinta|sexta|s[eé]ptima|s[eé]tima|octava|novena)"
    r"|d[eé]cima|und[eé]cima|duod[eé]cima|vig[eé]sima|[úu]nica)\s*(?:[.\-–—:]+)\s*(?P<rest>.*)$", re.IGNORECASE)
_FIRMA_RE = re.compile(
    r"^(?:POR TANTO\b|Comun[íi]quese al se[ñn]or Presidente|Mando se publique y cumpla|Dado en la Casa de Gobierno|"
    r"Reg[íi]strese,?\s+comun[íi]quese)", re.IGNORECASE)
_ORD_NOMBRE = {1: "Primera", 2: "Segunda", 3: "Tercera", 4: "Cuarta", 5: "Quinta", 6: "Sexta", 7: "Sétima", 8: "Octava",
               9: "Novena", 10: "Décima", 11: "Undécima", 12: "Duodécima", 20: "Vigésima"}
_TIPO_DISP = {"DCF": "Disposición Complementaria Final", "DCT": "Disposición Complementaria Transitoria",
              "DCM": "Disposición Complementaria Modificatoria", "DCD": "Disposición Complementaria Derogatoria",
              "DF": "Disposición Final", "DT": "Disposición Transitoria", "DFT": "Disposición Final y Transitoria",
              "DM": "Disposición Modificatoria", "DD": "Disposición Derogatoria", "DC": "Disposición Complementaria"}


def _ordinal_a_numero(o: str) -> int | str:
    k = _sin_tildes(o).lower().replace(" ", "")
    if k == "unica":
        return "U"
    fijos = {"decima": 10, "undecima": 11, "duodecima": 12, "vigesima": 20}
    if k in fijos:
        return fijos[k]
    base = 20 if k.startswith("vigesim") else 10 if k.startswith("decim") else 0
    resto = re.sub(r"^(?:decim[oa]|vigesim[oa])", "", k)
    return base + _ORD_UNIDADES.get(resto.replace("septima", "setima"), 0)


def nombre_disposicion(numero: str) -> str | None:
    """'DCF-1' -> 'Primera Disposición Complementaria Final' (None si no es una disposición)."""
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
            ord_ = "Vigésimo " + _ORD_NOMBRE[v - 20].lower()
    return f"{ord_} {_TIPO_DISP[m.group(1)]}"


def _sigla_seccion(m: re.Match) -> str | None:
    k = _sin_tildes(m.group("kind")).upper()
    final, trans = "FINAL" in k, "TRANSITORIA" in k
    if final and trans:
        sig = "DFT"
    elif final:
        sig = "DF"
    elif trans:
        sig = "DT"
    elif "MODIFICATORIA" in k:
        sig = "DM"
    elif "DEROGATORIA" in k:
        sig = "DD"
    elif m.group("comp") and not k.strip("S "):
        sig = "D"
    else:
        return None
    return ("DC" + sig[1:]) if m.group("comp") else sig


_INTRO_MOD_RE = re.compile(
    r"\b(?:modif[íi]c(?:ase|anse|a|an)|modif[íi]qu(?:ese|ense)|sustit[úu]y(?:ese|ense|ase|anse|e|en)|"
    r"incorp[óo]r(?:ase|anse|ese|ense|a|an)|adici[óo]n(?:ase|anse|ese|ense|a|an)|agr[ée]g(?:uese|uense|ase|anse)|"
    r"reempl[áa]z(?:ase|anse|ese|ense)|se\s+(?:modifican?|sustituyen?|incorporan?|adicionan?|agregan?))\b",
    re.IGNORECASE,
)
_CIERRE_CITA_MOD_RE = re.compile(r"[\"”»]\s*[.;]?\s*(?:\(\*+\)|\(\d{1,2}\))*\s*$")
_INCORP_DESPUES_RE = re.compile(
    r"^(?:\(\*+\)|\(\d{1,2}\))\s*(?:Art[íi]culo|Disposici[óo]n)\b.*\b(?:incorporad|adicionad|agregad)",
    re.IGNORECASE,
)


def _es_articulo_incorporado_propio(lineas: list[str], start: int) -> bool:
    """Devuelve True si el bloque citado que abre en `start` cierra seguido de `(*) Artículo/Disposición incorporado por…`."""
    j = start
    while j < len(lineas):
        st = lineas[j].strip()
        if j > start and _CIERRE_CITA_MOD_RE.search(st):
            k = j + 1
            while k < len(lineas) and not lineas[k].strip():
                k += 1
            return k < len(lineas) and bool(_INCORP_DESPUES_RE.match(lineas[k].strip()))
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
    for idx, ln in enumerate(lineas):
        st = ln.strip()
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
            if re.search(r"texto\s+es\s+el\s+siguiente\s*:?\s*$", st, re.IGNORECASE):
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


def _marcar_disposiciones(lineas: list[str]) -> list[str]:
    out: list[str] = []
    sigla: str | None = None
    en_disp = False
    cerrado = False  # tras la fórmula de promulgación (firmas) hasta el siguiente encabezado
    prev_non_empty = ""
    for ln in lineas:
        st = ln.strip()
        ms = _SECCION_DISP_RE.match(st) if st and not st.startswith("(") else None
        # Ignorar menciones dentro de cuadros/esquemas numerados (p. ej. "3.4\nDISPOSICIONES COMPLEMENTARIAS DEROGATORIAS")
        es_item_esquema = bool(re.fullmatch(r"\d+(?:\.\d+)*\.?", prev_non_empty))
        sig = _sigla_seccion(ms) if (ms and not es_item_esquema) else None
        if sig:
            sigla, cerrado = sig, False
            en_disp = bool(ms.group("unica"))
            out.append("")  # el rótulo de la sección no es texto de ningún artículo
            if ms.group("unica"):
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
        out.append("" if cerrado and not HEADING_RE.match(st) else ln)
        if st:
            prev_non_empty = st
    return out


def consolidar(
    texto: str,
    vigencia_original: date,
    marcador_cuerpo: str | None = None,
    marcador_fin: str | None = r"^FE DE ERRATAS\s*$",
) -> list[ArticuloConsolidado]:
    """Consolida un texto SPIJ en artículos con su cadena de versiones.

    ``marcador_cuerpo``: regex de la línea donde empieza el cuerpo principal (p.ej. ``TITULO PRELIMINAR`` en el
    Código Civil); los artículos previos son del dispositivo aprobatorio y reciben el prefijo ``aprob-``.
    ``marcador_fin``: regex de la línea donde termina el texto normativo (p.ej. ``FE DE ERRATAS`` al final).
    """
    texto = re.sub(r"\([ \t]*(\*+)[ \t]*\)", r"(\1)", texto)
    texto = re.sub(r"[ \t]*\(\*+\)[ \t]*NOTA[ \t]+SPIJ[ \t]*", " ", texto)
    lineas = [re.sub(r"[ \t]+", " ", ln.replace(" ", " ")).strip() for ln in texto.splitlines()]
    # "(*)" solo en una línea y la nota en la siguiente: se reúnen para que la nota se reconozca
    for k in range(len(lineas) - 1):
        if lineas[k] is not None and re.fullmatch(r"\(\*+\)", lineas[k]):
            j = k + 1
            while j < len(lineas) and not lineas[j]:
                j += 1
            if j < len(lineas) and re.match(
                r"^(?:Art[íi]culo|P[áa]rrafo|Numeral|Inic?iso|Literal|Extremo|Ac[áa]pite|Ep[íi]grafe|Sumilla|"
                r"(?:Primer|Segundo|Tercer|Cuarto|Quinto|[ÚU]ltimo)\w*\s+p[áa]rrafo|"
                r"Disposici[óo]n|Cap[íi]tulo|T[íi]tulo|De conformidad)\b.*\b"
                r"(?:modificad|derogad|incorporad|sustituid|suspendid|adicionad|agregad|conformidad)",
                lineas[j],
                re.IGNORECASE,
            ):
                lineas[k] = f"{lineas[k]} {lineas[j]}"
                lineas[k + 1:j + 1] = [None] * (j - k)  # se quitan (no se dejan en blanco: la nota sigue en las líneas siguientes)
    lineas = [ln for ln in lineas if ln is not None]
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

    articulos: dict[str, ArticuloConsolidado] = {}
    orden: list[str] = []
    sumilla_pendiente = ""
    esperando: dict[str, dict[str, Any]] = {}
    estructura: dict[str, Any] | None = None
    bloque_previo = ""

    for m, cuerpo, ruta_estr in _bloques(lineas):
        numero = re.sub(r"\s+", " ", re.sub(r"\s*-\s*", "-", m.group("num"))).strip()
        titulo_h, primeras = _titulo_y_cuerpo(m.group("rest"))
        primera_cuerpo = next((x.strip() for x in cuerpo if x.strip()), "")
        if titulo_h and primera_cuerpo[:1].islower() and not _LISTA_RE.match(primera_cuerpo):
            titulo_h, primeras = "", [m.group("rest").strip()]
        cuerpo, sumilla_sig = _separar_sumilla_siguiente(list(cuerpo))
        titulo = titulo_h or sumilla_pendiente
        sumilla_pendiente = sumilla_sig
        slug = slug_numero(numero)
        base_slug = slug

        citado = bool(m.group("q"))
        reemplazo = esperando.pop(slug, None)
        colision = False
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
            continue

        # --- Recorrido del cuerpo aplicando notas
        texto_lineas: list[str] = [*primeras]
        eventos: list[dict[str, Any]] = []
        fin_mod: dict[str, Any] | None = None
        derog: dict[str, Any] | None = None
        incorp: dict[str, Any] | None = None
        notas: list[str] = []
        omitir = False
        i = 0
        while i < len(cuerpo):
            ln = cuerpo[i]
            st = ln.strip()
            nm = NOTA_RE.match(st)
            if not nm:
                if re.match(r"^CONCORDANCIAS?\b", st, re.IGNORECASE):
                    omitir = True
                elif omitir and st and not (_ENTRADA_CONCORDANCIA_RE.search(st) or _ABREV_NORMA_RE.match(st)):
                    omitir = False  # terminó la lista de concordancias: el texto normativo continúa
                if not omitir:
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
                    or nxt[0] in "\"“«"
                    or _LISTA_RE.match(nxt)
                ):
                    break
                if re.search(r"\.\s*$", cn):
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
                resto = [x for x in cuerpo[i:] if x.strip()]
                if not resto or (len(resto) <= 3 and all(len(x) < 100 for x in resto)):
                    nuevo_titulo = " ".join(x.strip().strip("\"“”«» ") for x in resto).strip()
                    fin_mod = {**info, "titulo": nuevo_titulo}
                    i = len(cuerpo)
                else:
                    eventos.append({**info, "nuevo": cuerpo[i:]})
                    i = len(cuerpo)
                continue
            if info["total"] and info["tipo"] == "derogacion":
                derog = info
                continue
            if info["total"] and info["tipo"] == "incorporacion":
                incorp = info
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
                nuevo, i, cerrado = _texto_entre_comillas(cuerpo, k)
                if nuevo and len(nuevo) >= 2 and re.fullmatch(r"[\"“«]?\s*Art[íi]culo\s*", nuevo[0].strip(), re.IGNORECASE):
                    nuevo = [nuevo[0].rstrip() + " " + nuevo[1].lstrip(), *nuevo[2:]]
                hm = HEADING_RE.match(nuevo[0].strip()) if nuevo else None
                if hm and not info["total"] and not info.get("epigrafe"):  # «"Artículo 104. El / Congreso puede…»: el encabezado no es texto del párrafo
                    nuevo[0] = (hm.group("q") or "") + hm.group("rest")
                if not cerrado:
                    notas.append(f"[consolidación] texto nuevo sin cierre de comillas: {info['texto'][:100]}")
            eventos.append({**info, "nuevo": nuevo})
            texto_lineas.append(f"\x00EVT{len(eventos) - 1}")

        if fin_mod and sumilla_sig:
            fin_mod["titulo"] = (fin_mod.get("titulo", "") + " " + sumilla_sig).strip()
            sumilla_pendiente = ""
        fechas_bloque = [x for x in [*(e.get("fecha") for e in eventos), (derog or {}).get("fecha"), (incorp or {}).get("fecha")] if x]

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
                art.titulo = titulo
            if ruta_estr and not art.ruta_estructural:
                art.ruta_estructural = ruta_estr

        desde = vigencia_original
        origen = None
        if reemplazo is not None:
            desde = reemplazo["fecha"]
            origen = reemplazo["norma"]
            if reemplazo.get("titulo"):
                art.titulo = reemplazo["titulo"]
            if art.versiones:
                prev = art.versiones[-1]
                if reemplazo["fecha"]:
                    prev.hasta = reemplazo["fecha"] - timedelta(days=1)
                prev.estado = _estado_cerrada(prev.hasta)
        elif incorp:
            desde, origen = incorp["fecha"] or desde, incorp["norma"]
            notas.append(incorp["texto"])
        elif estructura and re.match(rf"^{re.escape(estructura['base'])}-[a-z]+$", base_slug):
            desde, origen = estructura["fecha"] or desde, estructura["norma"]
        elif estructura and base_slug != estructura["base"] and not base_slug.startswith(estructura["base"] + "-"):
            estructura = None

        version = Version(
            texto="", desde=desde, origen=origen,
            requiere_cotejo=bool((reemplazo and (reemplazo.get("cotejo") or reemplazo.get("fecha_incierta")))
                                 or (incorp and incorp.get("fecha_incierta"))),
        )
        nuevas: list[Version] = [version]
        actuales = list(texto_lineas)

        def _rotulo_norm(linea: str) -> str | None:
            m_r = re.match(
                r"^\s*[\"“«]?\s*([a-zñ]{1,2}[.)]|\([a-zñ]{1,2}\)|\d+\.\d+(?:\.\d+)*[.)\-]?|\d+\s*[.)\-]|[IVXLCDM]+[.)])(?:\s|$)",
                linea,
            )
            if not m_r:
                return None
            tok = re.sub(r"\s+", "", m_r.group(1)).lower()
            if tok[0].isdigit():
                return tok.rstrip(".-)")
            return tok.strip("().").rstrip(")") + ")"

        def _ubicar_afectado(lines: list[str], pos: int, nuevo_blk: list[str] | None) -> tuple[int, int] | None:
            j = pos - 1
            while j >= 0 and (not lines[j].strip() or lines[j].startswith("\x00EVT")):
                j -= 1
            if j < 0:
                return None
            rot_nuevo = None
            for nl in (nuevo_blk or []):
                if nl.strip():
                    rot_nuevo = _rotulo_norm(nl)
                    break
            if rot_nuevo:
                for k in range(j, max(-1, j - 80), -1):
                    if lines[k].startswith("\x00EVT"):
                        continue
                    if _rotulo_norm(lines[k]) == rot_nuevo:
                        return (k, j)
            if MARCA_RE.search(lines[j]):
                k = j
                while k > 0 and lines[k - 1].strip() and not lines[k - 1].startswith("\x00EVT"):
                    # Si lines[k] ya abre cita o tiene rótulo propio, o la línea previa cierra otra cita, no absorberla
                    if lines[k].strip()[:1] in "\"“«" or _rotulo_norm(lines[k]) or _CIERRE_COMILLA_RE.search(lines[k - 1]):
                        break
                    k -= 1
                return (k, j)
            return None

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
                        if tit_tot:
                            art.titulo = tit_tot
                        nuevo_tot[first_ne : first_ne + 1] = rest_tot
                actuales = nuevo_tot
                version = Version(texto="", desde=ev["fecha"], origen=ev["norma"], requiere_cotejo=bool(ev.get("fecha_incierta")))
                nuevas.append(version)
                continue

            # Para incorporaciones sin `sigue_texto` (texto incorporado escrito entre comillas encima de la nota),
            # extraerlo de `actuales` antes del snapshot inicial para que aparezca solo desde su fecha de incorporación.
            for idx in seg_idxs:
                ev = eventos[idx]
                marcador = f"\x00EVT{idx}"
                if (
                    ev["tipo"] == "incorporacion"
                    and not ev["nuevo"]
                    and ev["fecha"]
                    and (not version.desde or ev["fecha"] > version.desde)
                    and marcador in actuales
                ):
                    pos = actuales.index(marcador)
                    j = pos - 1
                    while j >= 0 and (not actuales[j].strip() or actuales[j].startswith("\x00EVT")):
                        j -= 1
                    if j >= 0 and MARCA_RE.search(actuales[j]):
                        k = j
                        while k > 0 and actuales[k - 1].strip() and not actuales[k - 1].startswith("\x00EVT"):
                            if actuales[k].strip()[:1] in "\"“«":
                                break
                            k -= 1
                        if actuales[k].strip()[:1] in "\"“«" or _rotulo_norm(actuales[k]):
                            ev["nuevo"] = list(actuales[k : j + 1])
                            for m_i in range(k, j + 1):
                                if not actuales[m_i].startswith("\x00EVT"):
                                    actuales[m_i] = ""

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
                    if ev.get("epigrafe"):
                        nuevo_tit = _extraer_titulo_epigrafe(ev.get("nuevo"))
                        if nuevo_tit:
                            art.titulo = nuevo_tit
                        actuales[pos] = ""
                        if ev.get("fecha_incierta"):
                            art.advertencias.append(f"Entrada en vigencia diferida no computable: {ev['texto'][:110]}")
                        notas.append(ev["texto"])
                        continue
                    if ev["tipo"] in ("modificacion", "derogacion"):
                        span = _ubicar_afectado(actuales, pos, ev.get("nuevo"))
                        if span is not None:
                            for m_i in range(span[0], span[1] + 1):
                                if not actuales[m_i].startswith("\x00EVT"):
                                    actuales[m_i] = ""
                        else:
                            art.advertencias.append(f"No se ubicó el texto afectado por: {ev['texto'][:110]}")
                    actuales[pos : pos + 1] = ev["nuevo"] or [""]
                    if ev.get("fecha_incierta"):
                        art.advertencias.append(f"Entrada en vigencia diferida no computable: {ev['texto'][:110]}")
                    notas.append(ev["texto"])
        version.texto = materializar(actuales)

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
            ult.estado = "DEROGADO"
            if derog["fecha"]:
                ult.hasta = derog["fecha"] - timedelta(days=1)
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
    resultado = [articulos[s] for s in orden if articulos[s].versiones]
    for art in resultado:
        for k in range(1, len(art.versiones)):
            prev, v = art.versiones[k - 1], art.versiones[k]
            if re.search(r"^\s*\(\s*\.\.\.\s*\)\s*$", v.texto, re.MULTILINE):
                # La norma modificatoria transcribe solo los incisos cambiados ("(...)" = el resto no cambia)
                v.texto = _fusionar_parcial(prev.texto, v.texto)
                v.requiere_cotejo = True
                art.advertencias.append(f"Modificación parcial con «(...)» fusionada por rótulos de inciso (versión {v.desde}).")
            elif prev.texto and len(v.texto) < 0.5 * len(prev.texto):
                v.requiere_cotejo = True
                art.advertencias.append(f"El texto sustituto (versión {v.desde}) es mucho más breve que el anterior: posible sustitución parcial.")
        for v in art.versiones:
            if re.search(r"texto es el siguiente", v.texto, re.IGNORECASE):
                v.requiere_cotejo = True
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
