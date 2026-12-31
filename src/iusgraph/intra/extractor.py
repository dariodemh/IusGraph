"""Lexer + resolver de referencias a artículos. Produce aristas derivadas (`nivel_confianza: parser`).

Reglas de resolución temporal: una referencia se resuelve contra la numeración de la VERSIÓN que la contiene
(fecha = `vigente_desde` del artículo origen), nunca contra la numeración vigente al consultar. Así el art. 247.2
del TUO 2019 ("artículo 248") y el art. 229.2 del TUO 2026 ("artículo 230") apuntan cada uno a su par correcto.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Any, Iterable

from ..jurisdicciones import obtener
from ..models import (
    infer_jurisdiccion,
    is_active_at_date,
    linaje_de,
    normalizar_texto,
    separar_notas_editoriales,
)
from .definiciones import extraer_definiciones, normalizar_termino
from .gramatica import (
    BLOQUE_CITADO_RE,
    COLETILLA_POST_RE,
    CONTENEDOR_CONST_RE,
    CONTENEDOR_EXTERNO_RE,
    CONTENEDOR_GENERICO_RE,
    CONTENEDOR_PRESENTE_RE,
    CONTENEDOR_TP_RE,
    DEIXIS_PLURAL_RE,
    DEIXIS_SINGULAR_RE,
    DELIMITA_AMBITO_RE,
    DISPOSICION_RE,
    ESTRUCTURA_RE,
    FIN_ALIAS_GENERICO_RE,
    INTRO_BLOQUE_RE,
    LEXICON,
    LEXICON_DEBIL,
    NUMERAL_DECIMAL_RE,
    REGLAMENTO_DE_RE,
    SUBDIV_POST_RE,
    TUO_DE_RE,
    Gramatica,
    expandir_lista,
    gramatica_para,
    lee_citas,
    regex_articulos,
    regex_fragmentos_previos,
    regex_sigue_lista,
    slug_disposicion,
)
from . import idiomas
from .idiomas import IDIOMAS
from .normas_ref import ResolutorNormas

PARSER_VERSION = "intra-0.2.0"
DISTANCIA_MAX_MARCADOR = 90  # caracteres entre el fin del marcador léxico y la referencia

_ROMANOS = {"i": 1, "v": 5, "x": 10, "l": 50, "c": 100}


def _romano_a_int(s: str) -> int:
    total, prev = 0, 0
    for ch in reversed(s.lower()):
        v = _ROMANOS.get(ch, 0)
        total = total - v if v < prev else total + v
        prev = max(prev, v)
    return total


def _slug(numero: str) -> str:
    from ..spij_ingest import slugify

    return slugify(numero.replace("°", "").replace("º", ""))


def _slug_en(numero: str, propios: dict[str, Any]) -> str:
    """El artículo con letra como lo guarda la norma: 151c o 151-c. Si «27 B» no existe, la letra no era del número."""
    s = _slug(numero)
    if s in propios or not (m := re.fullmatch(r"(\d+)-?([a-z])", s)):
        return s
    return next((x for x in (f"{m[1]}{m[2]}", f"{m[1]}-{m[2]}") if x in propios), m[1] if re.search(r"\s", numero.strip()) else s)


def _orden_natural(slug: str) -> tuple:
    if re.fullmatch(r"[ivxlc]+", slug):
        return (0, _romano_a_int(slug), "")
    if slug.startswith("dc"):
        return (2, 0, slug)
    partes = re.findall(r"\d+|[a-z]+", slug)
    nums = tuple(int(p) if p.isdigit() else 0 for p in partes)
    letras = "".join(p for p in partes if not p.isdigit())
    return (1, nums, letras)


def _h(*parts: str) -> str:
    return hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()[:10]


class IndiceArticulos:
    """Índice bitemporal de artículos: norma -> slug -> versiones."""

    def __init__(self, articulos: Iterable[dict[str, Any]], normas_ids: Iterable[str] = ()):
        self.por_norma: dict[str, dict[str, list[dict[str, Any]]]] = {}
        for a in articulos:
            aid, nid = a.get("id"), a.get("norma_id")
            if not isinstance(aid, str) or "/art/" not in aid or not nid:
                continue
            slug = aid.split("/art/", 1)[1].split("@", 1)[0]
            self.por_norma.setdefault(nid, {}).setdefault(slug, []).append(a)
        for versiones in (v for d in self.por_norma.values() for v in d.values()):
            versiones.sort(key=lambda r: str(r.get("vigente_desde") or ""))
        self.normas = set(normas_ids) | set(self.por_norma)

    def _orden(self, norma_id: str, fecha: str | None, hasta: str | None = None) -> list[str]:
        """Artículos en el orden de la norma. Con `hasta`, suma los que solo se tienen en una redacción posterior
        a `fecha`, menos los de letra (31-A), que se añadieron después."""
        slugs = self.por_norma.get(norma_id, {})
        vivos = [s for s, vs in slugs.items()
                 if any(is_active_at_date(v.get("vigente_desde"), v.get("vigente_hasta"), fecha) for v in vs)
                 or hasta and s[-1].isdigit() and self.primera_durante(norma_id, s, fecha, hasta)]

        def key(s: str) -> tuple:
            od = next((v.get("orden_documento") for v in slugs[s] if v.get("orden_documento") is not None), None)
            return (0, od, ()) if od is not None else (1, 0, _orden_natural(s))

        return sorted(vivos, key=key)

    def version(self, norma_id: str, slug: str, fecha: str | None) -> tuple[dict[str, Any] | None, str | None, list[str]]:
        if norma_id not in self.normas:
            return None, "norma_no_ingestada", []
        versiones = self.por_norma.get(norma_id, {}).get(slug)
        if not versiones:
            prefijo = [f"{norma_id}/art/{s}" for s in self.por_norma.get(norma_id, {}) if s.startswith(slug + "-")]
            return None, ("ambigua_subdivision" if prefijo else "articulo_no_ingestado"), sorted(prefijo)[:12]
        activas = [v for v in versiones if is_active_at_date(v.get("vigente_desde"), v.get("vigente_hasta"), fecha)]
        if not activas:
            return None, "sin_version_en_fecha", [v["id"] for v in versiones]
        return activas[-1], None, []

    def primera_durante(self, norma_id: str, slug: str, desde: str | None, hasta: str | None) -> dict[str, Any] | None:
        """Primera versión que empezó a regir mientras regía quien la cita. Para fuentes que solo traen el texto actual: la sección 10
        (de 2000) sigue remitiendo a la 4 aunque de esta solo se tenga la redacción de 2026."""
        return next((v for v in self.por_norma.get(norma_id, {}).get(slug, [])
                     if str(v.get("vigente_desde") or "") >= str(desde or "") and (not hasta or str(v.get("vigente_desde") or "") < hasta)), None)

    def vecino(self, norma_id: str, slug: str, fecha: str | None, paso: int, hasta: str | None = None) -> str | None:
        inmediato = self._contiguo(slug, self._orden(norma_id, fecha), paso)
        return inmediato or (self._contiguo(slug, self._orden(norma_id, fecha, hasta), paso) if hasta else None)

    @staticmethod
    def _contiguo(slug: str, orden: list[str], paso: int) -> str | None:
        if slug in orden:
            i = orden.index(slug) + paso
            if 0 <= i < len(orden):
                vecino = orden[i]
                # Solo aceptamos el vecino si es contiguo (evita "anterior" = artículo 140 cuando solo hay 1 y 140 ingestados)
                a, b = _orden_natural(slug), _orden_natural(vecino)
                if a[0] == b[0] == 1 and a[2] == b[2] == "" and len(a[1]) == len(b[1]) == 1 and abs(a[1][0] - b[1][0]) != 1:
                    return None
                return vecino
        return None

    # Un rango mayor describe un bloque de la norma («Libro I: artículos 1 al 139»), no una remisión: no se expande.
    MAX_RANGO = 60

    def rango(self, norma_id: str, desde: str, hasta: str, fecha: str | None) -> list[str]:
        # si la fuente solo trae la redacción posterior de uno de los extremos, el rango sigue siendo el mismo
        for orden in (self._orden(norma_id, fecha), self._orden(norma_id, fecha, "9999")):
            if desde in orden and hasta in orden:
                i, j = orden.index(desde), orden.index(hasta)
                return orden[i : j + 1] if i <= j and j - i < self.MAX_RANGO else []
        a, b = _orden_natural(desde), _orden_natural(hasta)
        if a[0] == b[0] == 1 and len(a[1]) == len(b[1]) == 1 and a[1][0] <= b[1][0] and b[1][0] - a[1][0] < self.MAX_RANGO:
            return [str(n) for n in range(a[1][0], b[1][0] + 1)]
        return [desde, hasta]


@dataclass
class Ref:
    start: int
    end: int
    norma_id: str | None
    slugs: list[str]
    fragmento: str | None
    regla: str
    motivo_no_resuelta: str | None = None
    estructura: str | None = None
    candidatos: list[str] = field(default_factory=list)


def _spans_citados(texto: str) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    for m in BLOQUE_CITADO_RE.finditer(texto):
        previo = texto[max(0, m.start() - 250) : m.start()]
        if INTRO_BLOQUE_RE.search(previo) or re.match(r"[“«\"]\s*(?:Art[íi]culo|ART[ÍI]CULO)", m.group(0)):
            spans.append((m.start(), m.end()))
    return spans


def _dentro(pos: int, spans: list[tuple[int, int]]) -> bool:
    return any(a <= pos < b for a, b in spans)


_SIGUE_ENUMERACION_RE = re.compile(r"^\s*[°º]?\s*(?:\.\d+)*\s*(?:,|\by\b|\be\b)", re.IGNORECASE)
_FIN_ORACION_RE = re.compile(r"(?<!\d)[.;:](?:\s|$)|\n")
_CONTENEDOR_EN_ENUM_RE = re.compile(
    r"\b(?:del?|de\s+la|de\s+los|de\s+las)\s+(?=(?:la\s+|el\s+)?(?:Ley|Real\s+Decreto|Decreto|C[óo]digo|Reglamento|Directiva|Decisi[óo]n|Orden|Resoluci[óo]n|"
    r"Constituci[óo]n|TUO|Texto|Estatuto|presente|mism[oa]|(?-i:[A-ZÁÉÍÓÚÑ]{2,})\b))",
    re.IGNORECASE,
)
_TOKENS_ENUM = {
    "el", "los", "la", "las", "y", "e", "o", "del", "de", "articulo", "articulos", "parrafo", "parrafos", "numeral", "apartado", "apartados", "letra", "letras", "a", "quater",
    "numerales", "inciso", "incisos", "literal", "literales", "primer", "primero", "primera", "segundo", "segunda",
    "tercer", "tercero", "tercera", "ultimo", "ultima", "penultimo", "penultima", "final", "finales", "bis", "ter",
    "cuarto", "cuarta", "quinto", "quinta", "sexto", "sexta", "septimo", "septima", "octavo", "octava", "noveno",
    "novena", "decimo", "decima", "unica", "unico", "disposicion", "disposiciones", "complementaria", "complementarias",
    "transitoria", "transitorias", "modificatoria", "modificatorias", "derogatoria", "derogatorias", "encabezado",
    "punto", "puntos", "parte", "partes", "sub", "subnumeral", "subnumerales", "acapite", "acapites",
}


def _contenedor_diferido(
    texto: str, pos: int, norma_origen: str, jurisdiccion: str, alias: dict[str, str],
    resolutor: ResolutorNormas | None, fecha: str | None,
) -> tuple[str | None, str | None, bool, list[str]] | None:
    """En una enumeración ("el artículo 97, el artículo 255 y los artículos 262-C y 262-I de la Ley General de
    Sociedades") la norma contenedora aparece al final: la busca, siempre que lo intermedio sea solo enumeración."""
    seg = texto[pos : pos + 400]
    fin = _FIN_ORACION_RE.search(seg)
    seg = seg[: fin.start()] if fin else seg
    for c in _CONTENEDOR_EN_ENUM_RE.finditer(seg):
        intermedio = normalizar_termino(seg[: c.start()])
        tokens = re.findall(r"[a-z]+|\d[\w.\-]*|[ivxlc]+", intermedio)
        if all(t in _TOKENS_ENUM or re.fullmatch(r"\d[\w.\-]*|[ivxlc]+|[a-z]", t) for t in tokens):
            r = _contenedor(" " + seg[c.start():], norma_origen, jurisdiccion, alias, resolutor, fecha)
            return r
        return None  # el primer "de …" ya no es enumeración: no adivinar
    return None


# «dicho Reglamento», «la citada Directiva», «la misma Ley»: la norma que se nombró antes, no la propia
_ANAFORA_RE = re.compile(
    r"^\s*[°º]?\s*,?\s*(?:del?|de\s+la)\s+(?P<cual>dich[oa]|es[ea](?:\s+mism[oa])?|mism[oa]|citad[oa]|referid[oa]|mencionad[oa]|indicad[oa]|aludid[oa]|propi[oa])\s+"
    r"(?P<tipo>Ley|Reglamento|Directiva|Decisi[óo]n|Decreto|Real\s+Decreto|C[óo]digo|Estatuto|Constituci[óo]n|Resoluci[óo]n|Texto|Orden)\b", re.IGNORECASE)
_NOMBRE_PROPIO_RE = re.compile(r"^(?:\s+(?:Delegado|Legislativo|de\s+Ejecuci[óo]n|Org[áa]nica|Supremo|Ley|\([A-Z]+\)|n\S{0,3}|No))*\s+(?:\d|(?-i:[A-ZÁÉÍÓÚ])|del?\s+(?:la\s+)?(?-i:[A-ZÁÉÍÓÚ]))", re.IGNORECASE)


def _nombrada_antes(
    texto: str, pos: int, tipo: str, norma_origen: str, jurisdiccion: str, alias: dict[str, str], resolutor: ResolutorNormas | None, fecha: str | None,
) -> tuple[str | None, str | None, bool, list[str]] | None:
    """La norma de ese tipo nombrada con número o nombre más cerca hacia atrás. None si antes no se nombró ninguna."""
    for x in reversed(list(re.finditer(rf"(?<!\w)(?i:{tipo})(?!\w)", texto[:pos]))):
        previo = texto[max(0, x.start() - 40) : x.start()]
        if re.search(r"(?i)\b(?:deroga|modifica)n?\s+(?:el|la)\s+$|\b(?:presente|est[ea])\s+$", previo) or not _NOMBRE_PROPIO_RE.match(texto[x.end() : x.end() + 60]):
            continue
        return _contenedor(" de " + texto[x.start() : x.start() + 160], norma_origen, jurisdiccion, alias, resolutor, fecha)
    return None


def _de_que_norma(
    texto: str, fin: int, norma_origen: str, jurisdiccion: str, alias: dict[str, str], resolutor: ResolutorNormas | None, fecha: str | None,
) -> tuple[str | None, str | None, bool, list[str]]:
    """A qué norma pertenece la cita que termina en `fin`: la que sigue, la del final de la enumeración o la nombrada antes."""
    trailing = texto[fin : fin + 200]
    resto = SUBDIV_POST_RE.sub("", re.sub(r"^(?:\.\d+)+(?:\.?\s?[a-zñ]\))?|^\.[a-zñ]\)", "", trailing, count=1), count=1)
    if a := _ANAFORA_RE.match(resto):
        antes = _nombrada_antes(texto, fin, re.sub(r"\s+", r"\\s+", a["tipo"]), norma_origen, jurisdiccion, alias, resolutor, fecha)
        if antes is not None:
            return antes
        if not re.match(r"(?i)mism|propi|citad|referid", a["cual"]):
            return None, "contenedor_indeterminado", False, []
    r = _contenedor(trailing, norma_origen, jurisdiccion, alias, resolutor, fecha)
    if r[0] == norma_origen and not r[1] and _SIGUE_ENUMERACION_RE.match(trailing):
        diferido = _contenedor_diferido(texto, fin, norma_origen, jurisdiccion, alias, resolutor, fecha)
        if diferido is not None:
            return diferido
    return r


def _entero(numero: str) -> int:
    m = re.match(r"\d+", numero)
    return int(m[0]) if m else 0


def _alias_prefijo(resto: str, alias: dict[str, str]) -> str | None:
    """Alias definido por la propia norma con el que empieza `resto` ("Ley General", "LMV", "Reglamento de la Ley UIF"),
    el más largo, y solo si termina ahí ("la Ley General de Sociedades" NO es el alias "Ley General")."""
    if not alias:
        return None
    t = normalizar_termino(resto)
    mejor: tuple[int, str] | None = None
    for clave, nid in alias.items():
        if t.startswith(clave) and FIN_ALIAS_GENERICO_RE.match(t[len(clave):]):
            if mejor is None or len(clave) > mejor[0]:
                mejor = (len(clave), nid)
    return mejor[1] if mejor else None


def _contenedor(
    trailing: str,
    norma_origen: str,
    jurisdiccion: str,
    alias: dict[str, str],
    resolutor: ResolutorNormas | None = None,
    fecha: str | None = None,
) -> tuple[str | None, str | None, bool, list[str]]:
    """Devuelve (norma_destino, motivo_no_resuelta, es_titulo_preliminar, candidatos)."""
    res = resolutor or ResolutorNormas()
    trailing = re.sub(r"^(?:\.\d+)+(?:\.?\s?[a-zñ]\)(?:\.?\d+[ªº°]?\)?)?)?|^\.[a-zñ]\)", "", trailing, count=1)  # «31.2.a) de la Ley…»
    trailing = SUBDIV_POST_RE.sub("", trailing, count=1)
    incorporacion = re.match(r"^\s*,?\s*(?:a\s+la|al|en\s+la|en\s+el)\s+(?P<resto>.{0,160})", trailing, re.IGNORECASE | re.DOTALL)
    pais = obtener(jurisdiccion)
    if incorporacion and pais and pais.tuo_y_reglamentos:
        incorporada = res.por_cita(incorporacion.group("resto"), jurisdiccion)
        if incorporada:
            return incorporada, None, False, []
    trailing = COLETILLA_POST_RE.sub("", trailing, count=1)
    trailing = SUBDIV_POST_RE.sub("", trailing, count=1)
    if CONTENEDOR_PRESENTE_RE.match(trailing):
        return norma_origen, None, False, []
    tp = CONTENEDOR_TP_RE.match(trailing)
    if tp:
        # "artículo I del Título Preliminar de la Ley 27444" -> el TP es de OTRA norma
        externo, motivo, _, cand = _contenedor(trailing[tp.end():], norma_origen, jurisdiccion, alias, res, fecha)
        return externo, motivo, True, cand
    if CONTENEDOR_CONST_RE.match(trailing):
        const = pais.constitucion if pais else None
        return (const, None, False, []) if const else (None, "contenedor_indeterminado", False, [])
    m = CONTENEDOR_EXTERNO_RE.match(trailing)
    if not m:
        return norma_origen, None, False, []
    resto = m.group("resto")
    alias_nid = _alias_prefijo(resto, alias)
    if alias_nid:
        if alias_nid not in res.ids:  # la norma leyó mal su propia definición: manda el nombre oficial de la ficha
            alias_nid = res.por_alias(resto, jurisdiccion) or alias_nid
        return alias_nid, None, False, []
    if pais and pais.tuo_y_reglamentos:
        tm = TUO_DE_RE.match(resto)
        if tm:
            tuo, base = res.tuo_de(tm.group("base"), fecha, jurisdiccion)
            if tuo:
                return tuo, None, False, []
            return None, "tuo_no_ingestado", False, [base] if base else []
        rm = REGLAMENTO_DE_RE.match(resto)
        if rm:
            reg, base = res.reglamento_de(rm.group("base"), fecha, jurisdiccion)
            if reg:
                return reg, None, False, []
            if base:
                return None, "reglamento_no_ingestado", False, [base]
    externa = res.por_alias(resto, jurisdiccion) or res.por_cita(resto, jurisdiccion) or res.por_nombre(resto, jurisdiccion)
    if externa:
        return res.refundida(externa, fecha), None, False, []
    gm = CONTENEDOR_GENERICO_RE.match(resto)
    sigla = re.match(r"^(?:la\s+|el\s+)?(?P<s>[A-ZÁÉÍÓÚÑ]{2,}(?:-[A-Z]+)?)\b", resto)
    clave = normalizar_termino(gm.group("nombre")) if gm else (normalizar_termino(sigla.group("s")) if sigla else None)
    if clave:
        tras = resto[(gm or sigla).end():]
        # "la Ley" es alias del reglamento solo si va sola ("… de la Ley, …"); "la Ley General de X" es otra norma
        if clave in alias and (sigla and not gm or FIN_ALIAS_GENERICO_RE.match(tras)):
            return alias[clave], None, False, []
        return None, "contenedor_indeterminado", False, []
    return norma_origen, None, False, []


_INICIO_CITA_RE = re.compile(
    r"(?:Texto\s+[ÚU]nico\s+Ordenado|TUO|Reglamento|Ley|Decreto|C[óo]digo|Resoluci[óo]n|Constituci[óo]n)\b", re.IGNORECASE
)


def _parece_alias_de_norma(termino: str) -> bool:
    t = termino.strip()
    return bool(re.fullmatch(r"[A-ZÁÉÍÓÚÑ]{2,}(?:-[A-Z]+)?", t)) or bool(
        re.match(r"(?i)(?:ley|reglamento|tuo|texto\s+[úu]nico|c[óo]digo|decreto|resoluci[óo]n|constituci[óo]n|estatuto)\b", t)
    ) and len(t.split()) <= 6


def _resolver_en_texto(texto: str, res: ResolutorNormas, ultima: bool, jurisdiccion: str = "pe") -> str | None:
    """Norma que nombra `texto` ("Texto Único Ordenado de la Ley del Mercado de Valores, aprobado por …").
    Para un alias "(en adelante, X)" la cita es la ÚLTIMA antes del paréntesis; para un glosario, la primera."""
    inicios = [m.start() for m in _INICIO_CITA_RE.finditer(texto)]
    pais = obtener(jurisdiccion)
    usa_tuo = bool(pais and pais.tuo_y_reglamentos)
    if ultima:
        inicios = list(reversed(inicios))
    for i in inicios[:4]:
        frag = texto[i:]
        if usa_tuo:
            tm = TUO_DE_RE.match(frag)
            if tm:
                tuo, _ = res.tuo_de(tm.group("base"), None, jurisdiccion)
                if tuo:
                    return tuo
                continue
            rm = REGLAMENTO_DE_RE.match(frag)
            if rm:
                reg, _ = res.reglamento_de(rm.group("base"), None, jurisdiccion)
                if reg:
                    return reg
        nid = res.por_cita(frag, jurisdiccion=jurisdiccion) or res.por_nombre(frag, jurisdiccion=jurisdiccion)
        if nid:
            return nid
    return None


def _snippet(texto: str, start: int, end: int) -> str:
    """Contexto legible de la cita: sin cortar palabras ni números ("Ley 2780" en vez de "Ley 27806")."""
    a = max(0, start - 70)
    b = min(len(texto), end + 110)
    if a > 0:
        sp = texto.find(" ", a)
        a = sp + 1 if 0 <= sp < start else a
    if b < len(texto):
        sp = texto.rfind(" ", end, b)
        b = sp if sp > end else b
    return normalizar_texto(texto[a:b])


def _es_disposicion(art: dict[str, Any]) -> bool:
    slug = str(art.get("id", "")).split("/art/", 1)[-1].split("@", 1)[0]
    return slug.startswith("dc") or "DISPOSICI" in str(art.get("titulo_articulo", "")).upper()


def _lexer(
    texto: str, art: dict[str, Any], g: Gramatica, idx: IndiceArticulos, alias: dict[str, str],
    resolutor: ResolutorNormas | None = None,
) -> list[Ref]:
    norma_origen = art["norma_id"]
    jurisdiccion = g.jurisdiccion
    fecha = art.get("vigente_desde")
    slug_origen = art["id"].split("/art/", 1)[1].split("@", 1)[0]
    pais = obtener(jurisdiccion)
    if pais and pais.idioma in IDIOMAS:
        return _lexer_idioma(texto, norma_origen, slug_origen, fecha, g, pais, idx, resolutor or ResolutorNormas())
    citados = _spans_citados(texto)
    frag_re = regex_fragmentos_previos(g)
    sigue_lista = regex_sigue_lista(g)
    refs: list[Ref] = []
    ocupado: list[tuple[int, int]] = []

    # R-ABS / R-FRAG / R-RANGO / R-EXT / R-TP
    for m in regex_articulos(g).finditer(texto):
        if _dentro(m.start(), citados):
            continue
        inicio_linea = texto.rfind("\n", 0, m.start()) + 1
        if inicio_linea == 0 and not texto[: m.start()].strip():
            continue  # encabezado del propio artículo ("Artículo 1 transitorio.- ..."), nunca una remisión
        if not re.sub(r"[›»«“”\"'>\s*_]", "", texto[inicio_linea : m.start()]) and re.match(r"\s*[°º]?\s*[.:]?\s*[-–—.]", texto[m.end() : m.end() + 6]):
            continue  # encabezado "Artículo N.-" (también citado: '› “Artículo 97.- …' de una modificatoria), no una remisión
        previo = texto[max(0, m.start() - 160) : m.start()]
        fm = frag_re.search(previo)
        start = m.start() - (len(previo) - fm.start()) if fm else m.start()
        fragmento = re.sub(r"\s+(?:del|de\s+la|de\s+los|de\s+las)$", "", re.sub(r"\s+", " ", fm.group("frags")).strip(), flags=re.I) if fm else None
        numeros, es_rango = expandir_lista(m.group("lista"), g)
        if es_rango and slug_origen.startswith("aprob-"):
            continue  # el dispositivo aprobatorio describe cómo se divide la norma («Libro II: artículos 140 a 232»)
        trailing = texto[m.end() : m.end() + 200]
        destino_norma, motivo, es_tp, candidatos = _de_que_norma(texto, m.end(), norma_origen, jurisdiccion, alias, resolutor, fecha)
        regla = "R-FRAG" if fragmento else ("R-RANGO" if es_rango else "R-ABS")
        if destino_norma and destino_norma != norma_origen:
            regla = "R-EXT"
        if es_tp:
            regla = "R-TP"
        slugs: list[str] = []
        if destino_norma:
            fecha_res = fecha
            base = [_slug_en(n, idx.por_norma.get(destino_norma, {})) for n in numeros]
            if g.numeral_decimal_es_fragmento:
                base = [b.split("-", 1)[0] if re.fullmatch(r"\d+-\d+", b) else b for b in base]
            slugs = idx.rango(destino_norma, base[0], base[1], fecha_res) if es_rango else base
            if fragmento and len(slugs) == 1 and slugs[0] not in idx.por_norma.get(destino_norma, {}):
                ids = re.findall(r"(?<=\s)([0-9a-zñ]{1,3})(?:\)|\s|$)", " " + fragmento)
                compuesto = "-".join([slugs[0]] + list(reversed(ids)))
                if compuesto in idx.por_norma.get(destino_norma, {}):
                    slugs = [compuesto]
        refs.append(Ref(start, m.end(), destino_norma, slugs, fragmento, regla, motivo, candidatos=candidatos))
        ocupado.append((start, m.end()))
        # Lo que sigue de la lista después de un apartado o una letra: «artículos 6, apartado 1, y 7, apartado 1, de la Directiva»
        fin, mas, ultimo = m.end(), [], _entero(numeros[-1]) if numeros else 0
        while (not es_rango and re.match(r"(?i)art[íi]culos|arts", m.group(0))) and (sigue := sigue_lista.match(texto, fin)):
            nuevos = expandir_lista(sigue.group("lista"), g)[0]
            if not nuevos or _entero(nuevos[0]) <= ultimo:
                break  # las listas de artículos van en orden: un número menor es otro apartado
            mas.append((sigue.start("lista"), sigue.end(), nuevos))
            fin, ultimo = sigue.end(), _entero(nuevos[-1])
        if mas:
            destino_mas, motivo_mas, _, candidatos_mas = _de_que_norma(texto, fin, norma_origen, jurisdiccion, alias, resolutor, fecha)
            for ini, hasta, nuevos in mas:
                nuevos = [_slug_en(n, idx.por_norma.get(destino_mas, {})) for n in nuevos] if destino_mas else []
                refs.append(Ref(ini, hasta, destino_mas, nuevos, None, "R-EXT" if destino_mas != norma_origen else "R-ABS", motivo_mas, candidatos=candidatos_mas))

    # El propio texto avisa de que las citas de ese párrafo son de otra norma, ya derogada
    for aviso in re.finditer(r"\(\s*Los\s+art[íi]culos\s+citados\s+en\s+el\s+p[áa]rrafo\s+precedente\s+corresponden\b", texto, re.IGNORECASE):
        desde = texto.rfind("\n", 0, len(texto[: aviso.start()].rstrip())) + 1
        for r in refs:
            if desde <= r.start < aviso.start():
                r.norma_id, r.slugs, r.motivo_no_resuelta = None, [], "cita_de_norma_anterior"

    # R-NUMDEC (PE): "numeral 248.4" sin "del artículo"
    if g.numeral_decimal_es_fragmento:
        for m in NUMERAL_DECIMAL_RE.finditer(texto):
            if _dentro(m.start(), citados) or any(a <= m.start() < b for a, b in ocupado):
                continue
            trailing = texto[m.end() : m.end() + 200]
            if re.match(r"^\s*(?:del?|de\s+la)\s+(?:art[íi]culo|presente\s+art[íi]culo)", trailing, re.I):
                continue
            destino_norma, motivo, _, candidatos = _contenedor(trailing, norma_origen, jurisdiccion, alias, resolutor, fecha)
            refs.append(Ref(m.start(), m.end(), destino_norma, [m.group("art")], f"numeral {m.group('art')}.{m.group('resto')}", "R-NUMDEC", motivo, candidatos=candidatos))

    # R-DEIX singular
    for m in DEIXIS_SINGULAR_RE.finditer(texto):
        if _dentro(m.start(), citados):
            continue
        paso = 1 if "siguiente" in m.group("dir").lower() else -1
        vecino = idx.vecino(norma_origen, slug_origen, fecha, paso, art.get("vigente_hasta") or "9999")
        refs.append(
            Ref(m.start(), m.end(), norma_origen, [vecino] if vecino else [], None, "R-DEIX",
                None if vecino else "deixis_sin_vecino_ingestado")
        )
    for m in DEIXIS_PLURAL_RE.finditer(texto):
        if not _dentro(m.start(), citados):
            refs.append(Ref(m.start(), m.end(), norma_origen, [], None, "R-DEIX", "deixis_plural"))

    # R-ESTR: "el presente Capítulo"
    rutas = art.get("ruta_estructural") or []
    for m in ESTRUCTURA_RE.finditer(texto):
        if _dentro(m.start(), citados):
            continue
        nivel = normalizar_termino(m.group("nivel"))
        tramo = []
        estructura_id = None
        for nodo in rutas:
            tramo.append(f"{normalizar_termino(str(nodo.get('nivel', '')))}-{str(nodo.get('id', '')).lower()}")
            if normalizar_termino(str(nodo.get("nivel", ""))) == nivel:
                estructura_id = f"{norma_origen}/estr/{'/'.join(tramo)}"
                break
        refs.append(
            Ref(m.start(), m.end(), norma_origen, [], None, "R-ESTR",
                None if estructura_id else "estructura_no_modelada", estructura=estructura_id)
        )

    # R-DISP
    for m in DISPOSICION_RE.finditer(texto):
        if _dentro(m.start(), citados):
            continue
        trailing = texto[m.end() : m.end() + 200]
        destino_norma, motivo, _, candidatos = _contenedor(trailing, norma_origen, jurisdiccion, alias, resolutor, fecha)
        refs.append(Ref(m.start(), m.end(), destino_norma, [slug_disposicion(m.group("ord"), m.group("tipo"))], None, "R-DISP", motivo, candidatos=candidatos))

    return sorted(refs, key=lambda r: r.start)


def _lexer_idioma(texto: str, norma_origen: str, slug_origen: str, fecha: str | None, g: Gramatica, pais: Any, idx: IndiceArticulos,
                  res: ResolutorNormas) -> list[Ref]:
    """Lo mismo que `_lexer` para textos en portugués e inglés."""
    refs: list[Ref] = []
    for c in idiomas.leer(texto, pais.idioma, g.palabra_articulo):
        destino, motivo, de = norma_origen, None, c["de"]
        if de == "constitucion":
            destino = pais.constitucion
        elif de == "indeterminada":
            destino = None
        elif de != "propia":
            destino = res.por_alias(de, pais.codigo) or res.por_cita(de, pais.codigo) or res.por_nombre(de, pais.codigo)
        if not destino:
            motivo = "contenedor_indeterminado"
        base = [_slug(n) for n in c["numeros"]]
        slugs = idx.rango(destino, base[0], base[1], fecha) if destino and c["rango"] else base if destino else []
        regla = "R-EXT" if destino != norma_origen else "R-RANGO" if c["rango"] else "R-FRAG" if c["fragmento"] else "R-ABS"
        refs.append(Ref(c["inicio"], c["fin"], destino, slugs, c["fragmento"], regla, motivo))
    i = idiomas.IDIOMAS[pais.idioma]
    for m in re.finditer(i.vecino, texto, re.IGNORECASE):
        vecino = idx.vecino(norma_origen, slug_origen, fecha, 1 if re.fullmatch(i.adelante, m.group("dir"), re.IGNORECASE) else -1)
        refs.append(Ref(m.start(), m.end(), norma_origen, [vecino] if vecino else [], None, "R-DEIX", None if vecino else "deixis_sin_vecino_ingestado"))
    return sorted(refs, key=lambda r: r.start)


def _clasificar(texto: str, ref: Ref, es_disposicion: bool, lexico: Any = None) -> tuple[str, str, str | None, str | None, int, str | None]:
    """Devuelve (tipo, ancla_en, fuerza, subtipo, inicio_ancla, regla_lexicon)."""
    cortes = [m.end() for m in re.finditer(r"[.;]\s|\n", texto[: ref.start])]
    inicio_clausula = cortes[-1] if cortes else 0
    clausula = texto[inicio_clausula : ref.start]
    if ref.regla == "R-ESTR" and DELIMITA_AMBITO_RE.search(texto[inicio_clausula : ref.end + 120]):
        return "DELIMITA_AMBITO", "origen", None, None, inicio_clausula, "R-LEX-AMBITO"
    mejor = None
    for patron, tipo, ancla_en, fuerza, subtipo, solo_disp, regla in lexico or LEXICON:
        if solo_disp and not es_disposicion:
            continue
        for m in patron.finditer(clausula):
            if len(clausula) - m.end() > DISTANCIA_MAX_MARCADOR:
                continue  # marcador demasiado lejos de la referencia: no contamina la clasificación
            if mejor is None or m.end() > mejor[0]:
                mejor = (m.end(), m.start(), tipo, ancla_en, fuerza, subtipo, regla)
    if mejor is None:
        debiles = [m for m in LEXICON_DEBIL.finditer(clausula) if len(clausula) - m.end() <= DISTANCIA_MAX_MARCADOR]
        if debiles:
            return "REMITE_A", "origen", "referencial", None, inicio_clausula + debiles[-1].start(), "R-LEX-DEBIL"
        return "REMITE_A", "origen", None, None, inicio_clausula, None
    _, ini, tipo, ancla_en, fuerza, subtipo, regla = mejor
    return tipo, ancla_en, fuerza, subtipo, inicio_clausula + ini, regla


def extraer_relaciones(
    articulos: list[dict[str, Any]],
    normas_ids: Iterable[str] = (),
    aristas_manuales: Iterable[dict[str, Any]] = (),
    supresiones: Iterable[dict[str, Any]] = (),
    normas: Iterable[dict[str, Any]] = (),
) -> dict[str, list[dict[str, Any]]]:
    """Recorre todos los artículos y devuelve `aristas` derivadas, `no_resueltas` y `definiciones`.

    `normas` (payloads completos) permite resolver citas por nombre, TUO y reglamento; `normas_ids` basta para lo demás.
    """
    normas = list(normas)
    normas_ids = list(normas_ids) + [str(n["id"]) for n in normas if isinstance(n, dict) and n.get("id")]
    idx = IndiceArticulos(articulos, normas_ids)
    resolutor = ResolutorNormas(normas, idx.normas)
    aristas_manuales = list(aristas_manuales)
    manuales = {(a.get("origen_id"), a.get("destino_id"), a.get("tipo")) for a in aristas_manuales}
    suprimidas = {s.get("id") for s in supresiones}

    definiciones: list[dict[str, Any]] = []
    for art in articulos:
        definiciones.extend(extraer_definiciones(art))
    alias_por_norma: dict[str, dict[str, str]] = {}
    # Un reglamento llama "la Ley" a la ley que reglamenta (arista REGLAMENTA a nivel de norma ya verificada).
    for a in aristas_manuales:
        if a.get("tipo") == "REGLAMENTA" and "/art/" not in str(a.get("origen_id")) and "/art/" not in str(a.get("destino_id")):
            alias_por_norma.setdefault(a["origen_id"], {}).setdefault("ley", a["destino_id"])
    # Un reglamento llama "la Ley" a la ley que reglamenta, aunque no haya arista manual (título "Reglamento de la Ley Nº X").
    for base, regs in resolutor._reglamento_de.items():
        for reg in regs:
            alias_por_norma.setdefault(reg, {}).setdefault("ley", base)
    # "el presente Reglamento", "del Reglamento" dentro de un reglamento: la propia norma.
    for n in resolutor.normas.values():
        primera = normalizar_termino(str(n.get("titulo") or "")).split(" ", 1)[0]
        if primera in ("reglamento", "norma", "normas", "directiva", "estatuto", "codigo"):
            alias_por_norma.setdefault(str(n["id"]), {}).setdefault(primera, str(n["id"]))
    for d in definiciones:
        contexto = d.pop("contexto_alias", "") or ""
        if not d["alias_destino_id"] and contexto and _parece_alias_de_norma(d["termino"]):
            jur_d = infer_jurisdiccion(d.get("norma_id"))
            destino = _resolver_en_texto(contexto, resolutor, d["regla_parser"] == "R-ALIAS", jurisdiccion=jur_d)
            if destino:
                d["es_alias_normativo"], d["alias_destino_id"] = True, destino
        if d["es_alias_normativo"] and d["alias_destino_id"]:
            alias_por_norma.setdefault(d["norma_id"], {})[d["termino_normalizado"]] = d["alias_destino_id"]

    aristas: dict[str, dict[str, Any]] = {}
    no_resueltas: dict[str, dict[str, Any]] = {}
    for art in articulos:
        aid, norma_origen = art.get("id"), art.get("norma_id")
        if not isinstance(aid, str) or "/art/" not in aid or not norma_origen:
            continue
        texto, _ = separar_notas_editoriales(art.get("contenido_md") or "")
        jur = art.get("jurisdiccion") or infer_jurisdiccion(aid)
        if not lee_citas(jur):
            continue
        g = gramatica_para(jur)
        pais = obtener(jur)
        lexico = idiomas.IDIOMAS[pais.idioma].lexico if pais and pais.idioma in idiomas.IDIOMAS else None
        es_disp = _es_disposicion(art)
        linaje_origen = linaje_de(art) or aid
        fecha = art.get("vigente_desde")

        for ref in _lexer(texto, art, g, idx, alias_por_norma.get(norma_origen, {}), resolutor):
            snippet = _snippet(texto, ref.start, ref.end)
            if ref.motivo_no_resuelta or not ref.norma_id or (not ref.slugs and not ref.estructura):
                rid = "ref/" + _h(aid, str(ref.start), ref.regla)
                no_resueltas[rid] = {
                    "id": rid,
                    "origen_id": aid,
                    "norma_destino_id": ref.norma_id,
                    "texto_referencia": snippet,
                    "motivo": ref.motivo_no_resuelta or "sin_destino",
                    "candidatos": ref.candidatos,
                    "regla_parser": ref.regla,
                }
                continue
            tipo, ancla_en, fuerza, subtipo, ini_ancla, regla_lex = _clasificar(texto, ref, es_disp, lexico)
            ancla = normalizar_texto(texto[ini_ancla : ref.end])[-400:]
            destinos: list[tuple[str, str]] = []
            if ref.estructura:
                destinos.append((ref.estructura, ref.estructura))
            for slug in ref.slugs:
                version, motivo, candidatos = idx.version(ref.norma_id, slug, fecha)
                if version is None and motivo == "sin_version_en_fecha":
                    version = idx.primera_durante(ref.norma_id, slug, fecha, art.get("vigente_hasta"))
                if version is None:
                    rid = "ref/" + _h(aid, str(ref.start), slug)
                    no_resueltas[rid] = {
                        "id": rid,
                        "origen_id": aid,
                        "norma_destino_id": ref.norma_id,
                        "texto_referencia": snippet,
                        "motivo": motivo,
                        "candidatos": candidatos,
                        "regla_parser": ref.regla,
                        "slug_buscado": slug,
                    }
                    continue
                if version["id"] == aid:
                    continue  # autorreferencia (p. ej. "numeral 3 del presente artículo")
                destinos.append((version["id"], linaje_de(version) or version["id"]))

            for destino_id, linaje_destino in destinos:
                if ancla_en == "destino":
                    o, d = destino_id, aid
                else:
                    o, d = aid, destino_id
                alcance = "intra_norma" if destino_id.startswith(norma_origen + "/") else "inter_norma"
                eid = f"arista/{'intra' if alcance == 'intra_norma' else 'ref'}/" + _h(linaje_origen, linaje_destino, tipo, ancla)
                if eid in suprimidas or (o, d, tipo) in manuales:
                    continue
                aristas[eid] = {
                    "id": eid,
                    "origen_id": o,
                    "destino_id": d,
                    "tipo": tipo,
                    "subtipo": subtipo,
                    "alcance": alcance,
                    "nivel_confianza": "parser",
                    "derivada": True,
                    "estado": "activa",
                    "ancla_en": ancla_en,
                    "ancla_texto": ancla,
                    "fuerza": fuerza,
                    "destino_fragmento": ref.fragmento,
                    "regla_parser": ref.regla + (f"+{regla_lex}" if regla_lex else ""),
                    "requiere_clasificacion": regla_lex is None,
                    "parser_version": PARSER_VERSION,
                    "justificacion": f"Detectado por parser ({ref.regla}{'+' + regla_lex if regla_lex else ''}): «{ancla[-220:]}»",
                }
    return {
        "aristas": list(aristas.values()),
        "no_resueltas": list(no_resueltas.values()),
        "definiciones": definiciones,
    }
