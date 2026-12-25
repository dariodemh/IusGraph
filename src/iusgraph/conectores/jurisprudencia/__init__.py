"""Lectores de jurisprudencia: uno por tribunal, para sentencias y resoluciones publicadas en su sitio oficial.

Un lector es una clase con datos del tribunal y dos funciones que no tocan la red ni el disco:

- ``direcciones(id)`` dice qué páginas oficiales hay que bajar;
- ``leer(id, copias)`` recibe esas páginas y devuelve una ``Resolucion``.

Este módulo baja las páginas (solo de los dominios declarados y con pausas), comprueba que cada frase esté en la fuente
y escribe la ficha. Así un lector de un tercero se puede revisar leyendo un solo archivo.

La guía está en ``docs/SUMAR_JURISPRUDENCIA.md``.
"""

from __future__ import annotations

import ast
import html
import importlib
import io
import pkgutil
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Iterable

import yaml

from ..base import UA, FuenteNoDisponible, limpiar

__all__ = ["LectorJurisprudencia", "Pagina", "Resolucion", "FuenteNoDisponible", "bajar", "citas", "comprobar", "documentos_zip", "fecha_en", "ficha", "lector", "lectores", "normas_nombradas", "resumen",
           "parrafos_html", "revisar_codigo"]

MAX_BYTES = 40_000_000
# Lo único que un lector puede importar: leer texto, fechas y formatos. Nada de red, disco ni procesos.
IMPORTES = {"__future__", "re", "html", "json", "datetime", "dataclasses", "typing", "unicodedata", "xml.etree.ElementTree", "iusgraph.conectores.jurisprudencia",
            "iusgraph.conectores.base", "", ".base", "..base"}
PROHIBIDO = {"eval", "exec", "compile", "open", "__import__", "globals", "locals", "vars", "getattr", "setattr", "delattr", "input", "breakpoint"}


@dataclass(frozen=True)
class Pagina:
    url: str
    cabeceras: dict[str, str] = field(default_factory=dict)


@dataclass
class Resolucion:
    expediente: str
    fecha: str  # AAAA-MM-DD, la que dice la propia resolución
    decision: list[str]  # la parte que decide, párrafo por párrafo y literal
    titulo: str
    tipo: str = "sentencia"
    temas: list[str] = field(default_factory=list)  # solo los que anota el tribunal
    publicada: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)  # sala, ECLI… van a la ficha


class LectorJurisprudencia:
    nombre = ""  # co_corte_constitucional: el mismo del archivo
    pais = ""
    organo = ""  # Corte Constitucional de Colombia
    codigo = ""  # corte-constitucional: va en el identificador
    dominios: tuple[str, ...] = ()  # sitios oficiales de donde se puede bajar
    condiciones = ""  # dirección donde el sitio dice qué permite (aviso legal o robots.txt)
    pausa = 1.0  # segundos entre página y página
    ejemplo = ""  # un número de resolución que sirva de prueba

    def identificador(self, numero: str) -> str:
        """Última parte del id: «C-030-24» → «c-030-24»."""
        return re.sub(r"[^a-z0-9]+", "-", numero.lower()).strip("-")

    def direcciones(self, numero: str) -> dict[str, Pagina]:
        raise NotImplementedError

    def leer(self, numero: str, copias: dict[str, bytes]) -> Resolucion:
        raise NotImplementedError

    def enlace(self, numero: str) -> str:
        """La página que puede abrir una persona."""
        return next(iter(self.direcciones(numero).values())).url


def lectores() -> dict[str, LectorJurisprudencia]:
    salida = {}
    for m in sorted(pkgutil.iter_modules(__path__), key=lambda m: m.name):
        for x in vars(importlib.import_module(f"{__name__}.{m.name}")).values():
            if isinstance(x, type) and issubclass(x, LectorJurisprudencia) and x is not LectorJurisprudencia:
                salida[x.nombre] = x()
    return salida


def lector(nombre: str) -> LectorJurisprudencia:
    todos = lectores()
    if nombre not in todos:
        raise ValueError(f"No existe el lector «{nombre}». Hay: {', '.join(todos)}.")
    return todos[nombre]


# ------------------------------------------------------------------ bajar


def _anfitrion_permitido(url: str, dominios: Iterable[str]) -> bool:
    p = urllib.parse.urlsplit(url)
    anfitrion = (p.hostname or "").lower()
    return p.scheme in ("http", "https") and any(anfitrion == d or anfitrion.endswith("." + d) for d in dominios)


class _SoloDominios(urllib.request.HTTPRedirectHandler):
    def __init__(self, dominios: tuple[str, ...]):
        self.dominios = dominios

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001, ANN201
        if not _anfitrion_permitido(newurl, self.dominios):
            raise FuenteNoDisponible(f"{req.full_url} lleva a {newurl}, que no es un sitio declarado por el lector.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def bajar(l: LectorJurisprudencia, numero: str, carpeta: Path) -> dict[str, bytes]:
    """Las páginas de una resolución. Lo que ya está en ``carpeta`` no se vuelve a pedir."""
    copias: dict[str, bytes] = {}
    for nombre, p in l.direcciones(numero).items():
        if not re.fullmatch(r"[A-Za-z0-9][\w.\-]*", nombre):
            raise ValueError(f"Nombre de copia no admitido: {nombre!r}.")
        destino = carpeta / l.nombre / l.identificador(numero) / nombre
        if not destino.exists():
            if not _anfitrion_permitido(p.url, l.dominios):
                raise FuenteNoDisponible(f"{p.url} no está en los sitios declarados por el lector: {', '.join(l.dominios)}.")
            pedido = urllib.request.Request(p.url, headers={"User-Agent": UA, "Accept-Language": "es", **p.cabeceras})
            try:
                with urllib.request.build_opener(_SoloDominios(l.dominios)).open(pedido, timeout=60) as r:
                    datos = r.read(MAX_BYTES + 1)
            except urllib.error.HTTPError as e:
                consejo = " El sitio no permite bajar esto con un programa: no busques un atajo, usa otra fuente oficial." if e.code in (401, 403, 429) else ""
                raise FuenteNoDisponible(f"{p.url} respondió {e.code}.{consejo}") from e
            except (urllib.error.URLError, TimeoutError, OSError) as e:
                raise FuenteNoDisponible(f"No se pudo conectar con {p.url}: {e}") from e
            finally:  # también después de un error: el siguiente pedido espera igual
                time.sleep(max(l.pausa, 1.0))
            if len(datos) > MAX_BYTES:
                raise FuenteNoDisponible(f"{p.url} pesa más de {MAX_BYTES // 1_000_000} MB.")
            destino.parent.mkdir(parents=True, exist_ok=True)
            destino.write_bytes(datos)
        copias[nombre] = destino.read_bytes()
    return copias


# ------------------------------------------------------------------ leer


def decodificar(datos: bytes) -> str:
    """UTF-8 y, si no lo es, windows-1252. Una página que mezcla los dos se lee letra por letra.

    La excepción son las páginas que declaran ``charset=macintosh``: con windows-1252 salen con los acentos rotos.
    """
    try:
        return datos.decode("utf-8")
    except UnicodeDecodeError:
        if re.search(rb"(?i)charset\s*=\s*[\"']?(?:x-mac-roman|macintosh)\b", datos[:5000]):
            return datos.decode("mac_roman")
        return re.sub(r"[ÂÃâ][\x80-\xbf‚ƒ„…†‡ˆ‰Š‹ŒŽ‘’“”•–—˜™š›œžŸ]{1,2}", _utf8_suelto, datos.decode("cp1252", "replace"))


def _utf8_suelto(m: re.Match[str]) -> str:
    try:
        return m[0].encode("cp1252").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return m[0]


def parrafos_html(datos: bytes) -> list[str]:
    """Los párrafos de una página, en orden, sin etiquetas ni espacios repetidos."""
    t = re.sub(r"(?is)<(script|style)\b.*?</\1>|<!--.*?-->", "", decodificar(datos))
    t = re.sub(r"(?i)</p>|<br[^>]*>|</h\d>|</tr>|</li>|</div>", "\x01", re.sub(r"\s+", " ", t))
    return [x for p in html.unescape(re.sub(r"<[^>]+>", "", t)).split("\x01") if (x := limpiar(p))]


def documentos_zip(datos: bytes) -> list[bytes]:
    """Los archivos que trae un ZIP."""
    with zipfile.ZipFile(io.BytesIO(datos)) as z:
        if sum(i.file_size for i in z.infolist()) > 10 * MAX_BYTES:
            raise FuenteNoDisponible("El ZIP descomprimido es demasiado grande.")
        return [z.read(n) for n in z.namelist()]


_MESES = "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre".split()
_DIAS = ("primero uno dos tres cuatro cinco seis siete ocho nueve diez once doce trece catorce quince dieciséis diecisiete dieciocho diecinueve veinte "
         "veintiuno veintidós veintitrés veinticuatro veinticinco veintiséis veintisiete veintiocho veintinueve treinta").split()
_DIA_EN_LETRAS = {**{re.sub("é", "e", re.sub("ó", "o", x)): max(k, 1) for k, x in enumerate(_DIAS)}, "treinta y uno": 31}
_MES = "(" + "|".join(_MESES) + "|setiembre)"
_LETRAS = "|".join(sorted(_DIA_EN_LETRAS, key=len, reverse=True))
_DECENAS = {"treinta": 3, "cuarenta": 4, "cincuenta": 5, "sesenta": 6, "setenta": 7, "ochenta": 8, "noventa": 9}
# «mil novecientos noventa y seis», «dos mil veinticuatro»
_ANIO_EN_LETRAS = re.compile(rf"\b(?:(mil novecientos)|dos mil)(?: ({'|'.join(_DECENAS)}))?(?: ?y? ?({_LETRAS}))?\b")
_FECHAS = (  # «ocho (8) de febrero de dos mil veinticuatro (2024)», «agosto treinta (30) de…», «enero 21 de 1993», «febrero cuatro de 1993»
    re.compile(rf"(?P<d>\d{{1,2}})(?:o\.?|[º°])?\s*\)?\s*(?:dias?\s+)?(?:del?\s+)?(?:mes\s+de\s+)?{_MES}\b[^\d]{{0,60}}?\(?(?P<a>(?:19|20)\d\d)\b"),
    re.compile(rf"\b{_MES}\s+[a-z ]{{0,20}}\(?(?P<d>\d{{1,2}})(?:o\.?|[º°])?\)?[^\d]{{0,60}}?\(?(?P<a>(?:19|20)\d\d)\b"),
    re.compile(rf"\b(?P<l>{_LETRAS})\s+(?:dias?\s+)?(?:del?\s+)?(?:mes\s+de\s+)?{_MES}\b[^\d]{{0,60}}?\(?(?P<a>(?:19|20)\d\d)\b"),
    re.compile(rf"\b{_MES}\s+(?P<l>{_LETRAS})\b[^\d]{{0,60}}?\(?(?P<a>(?:19|20)\d\d)\b"),
)


def fecha_en(texto: str) -> str | None:
    """La primera fecha en español que haya en un renglón, como AAAA-MM-DD."""
    t = re.sub(r"\s+", " ", texto.lower().translate(str.maketrans("áéíóú", "aeiou")))
    t = re.sub(r"\b([12])\.(\d{3})\b", r"\1\2", t)  # «(1.992)»
    if not re.search(r"(?:19|20)\d\d", t):
        t = _ANIO_EN_LETRAS.sub(lambda m: str((1900 if m[1] else 2000) + 10 * _DECENAS.get(m[2], 0) + (_DIA_EN_LETRAS.get(m[3], 0) if m[3] else 0)), t)
    halladas = [m for r in _FECHAS if (m := r.search(t))]
    for m in sorted(halladas, key=lambda m: m.start()):
        dia = _DIA_EN_LETRAS[m["l"]] if m.groupdict().get("l") else int(m["d"])
        mes = next(x for x in m.groups() if x == "setiembre" or x in _MESES)
        try:
            return date(int(m["a"]), _MESES.index(mes.replace("setiembre", "septiembre")) + 1, dia).isoformat()
        except ValueError:
            continue
    return None


# ------------------------------------------------------------------ comprobar


def _letras(t: str) -> str:
    return re.sub(r"[\W_]+", "", t).lower()


# Etiquetas que van dentro de un renglón. Las demás separan palabras.
_EN_RENGLON = r"(?:HT|DATE|REF[\w.]*|sup|sub|b|i|u|a|em|strong|span|font|small|big|o:p|st1:\w+|mark|ins|del|s|strike|tt|abbr|acronym|cite|bookmark|QUOT[\w.]*|FT)"


def _texto_crudo(copias: dict[str, bytes]) -> str:
    """Todo el texto de las copias, leído sin usar el lector que se quiere comprobar."""
    partes = []
    for datos in copias.values():
        if datos[:2] == b"PK":
            partes += [decodificar(x) for x in documentos_zip(datos)]
        else:
            partes.append(decodificar(datos))
    partes = [re.sub(rf"(?is)<!--.*?-->|</?{_EN_RENGLON}\b[^>]*>", "", p) for p in partes]
    return "\n".join(html.unescape(re.sub(r"(?s)<[^>]+>", " ", p)) for p in partes)


def _en_letras(dia: int) -> str:
    return "treintayuno" if dia == 31 else "(?:primero|uno)" if dia == 1 else _DIAS[dia]


def comprobar(r: Resolucion, copias: dict[str, bytes], hoy: date | None = None) -> list[str]:
    """Lo que no cuadra entre lo leído y la fuente. Lista vacía: todo lo leído está en la fuente."""
    fallas = []
    crudo = _texto_crudo(copias)
    fuente, palabras = _letras(crudo), set(re.findall(r"\w+", crudo.lower()))
    try:
        f = date.fromisoformat(r.fecha)
        mes = "sep?tiembre" if f.month == 9 else _MESES[f.month - 1]  # en el Perú se escribe «setiembre»
        if not date(1800, 1, 1) <= f <= (hoy or date.today()):
            fallas.append(f"La fecha {r.fecha} no puede ser: es futura o demasiado antigua.")
        # «ocho (8) de febrero de…», «agosto treinta (30) de…», «febrero cuatro de…», 20140513 o 13/05/2014
        elif not re.search(rf"(?<!\d)0?{f.day}(?!\d)\D{{0,25}}{mes}|{mes}\D{{0,25}}0?{f.day}(?!\d)"
                           rf"|{_en_letras(f.day)}(?:d[íi]as?)?(?:del?)?(?:mesde)?{mes}|{mes}{_en_letras(f.day)}"
                           rf"|{f:%Y%m%d}|{f:%d%m%Y}|(?<!\d){f.day}{f.month}{f.year}", fuente):
            fallas.append(f"La fecha {r.fecha} no aparece en la fuente.")
    except ValueError:
        fallas.append(f"La fecha {r.fecha!r} no es una fecha AAAA-MM-DD.")
    for x in re.split(r", | y ", r.expediente):  # «D-056 y D-092»
        if not _letras(x) or _letras(x) not in fuente:
            fallas.append(f"El expediente «{x}» no aparece en la fuente.")
    if not r.titulo.strip():
        fallas.append("Falta el título.")
    if not r.decision:
        fallas.append("No se encontró la parte que decide.")
    if r.decision and _letras("".join(r.decision)) not in fuente:
        fallas.append("A la decisión le falta o le sobra algo: sus párrafos no van seguidos en la fuente.")
    if pegadas := [x for p in r.decision for x in re.findall(r"\w+", p.lower()) if x not in palabras]:
        fallas.append(f"Hay palabras que la fuente no escribe así, quizá pegadas o cortadas: {', '.join(dict.fromkeys(pegadas[:6]))}.")
    for rotulo, frases in (("La decisión", r.decision), ("Los temas", r.temas)):
        for x in frases:
            if re.search(r"&\w+;|<[a-z/]", x) or "\ufffd" in x:
                fallas.append(f"{rotulo} trae restos de la página: «{x[:80]}».")
            elif not _letras(x) or _letras(x) not in fuente:
                fallas.append(f"{rotulo} no está igual en la fuente: «{x[:80]}».")
    return fallas


def revisar_codigo(codigo: str) -> list[str]:
    """Lo que un lector no puede hacer, visto sin ejecutarlo: importar otra cosa que lo permitido, abrir archivos o correr código."""
    try:
        arbol = ast.parse(codigo)
    except SyntaxError as e:
        return [f"El archivo no es Python válido: renglón {e.lineno}."]
    fallas = []
    for n in ast.walk(arbol):
        nombres = [a.name for a in n.names] if isinstance(n, ast.Import) else ["." * max(n.level - 1, 0) + (n.module or "")] if isinstance(n, ast.ImportFrom) else []
        fallas += [f"Renglón {n.lineno}: importa «{x}». Un lector solo lee texto; la descarga y los archivos los maneja IusGraph." for x in nombres if x not in IMPORTES]
        if isinstance(n, ast.Name) and n.id in PROHIBIDO:
            fallas.append(f"Renglón {n.lineno}: usa «{n.id}», que un lector no necesita.")
        if isinstance(n, ast.Attribute) and n.attr.startswith("__"):
            fallas.append(f"Renglón {n.lineno}: usa «{n.attr}», que un lector no necesita.")
    return fallas


# ------------------------------------------------------------------ escribir


class Base:
    """Las normas ya publicadas, para enlazar los artículos que nombra una decisión."""

    def __init__(self, db: Path):
        import json
        import sqlite3

        from ...intra.extractor import IndiceArticulos
        from ...intra.normas_ref import ResolutorNormas

        c = sqlite3.connect(db)
        normas = [json.loads(x) for (x,) in c.execute("SELECT payload_json FROM normas")]
        arts = [{"id": i, "norma_id": n, "vigente_desde": d, "vigente_hasta": h, "linaje_id": x} for i, n, d, h, x in
                c.execute("SELECT id, norma_id, vigente_desde, vigente_hasta, linaje_id FROM articulos")]
        c.close()
        self.linajes = {(a["norma_id"], a["id"].split("/art/", 1)[1].split("@", 1)[0]): a["linaje_id"] for a in arts}
        self.materias = {n["id"]: list(n.get("materias") or []) for n in normas}
        self.indice = IndiceArticulos(arts, [n["id"] for n in normas])
        self.resolutor = ResolutorNormas(normas, self.indice.normas)


def citas(pais: str, fecha: str, parrafos: Iterable[str], base: Base) -> list[dict[str, str]]:
    """Artículos de otras normas que la decisión nombra con su número y que ya están en la base. Cada uno lleva la frase literal.

    No dice qué redacción interpretó el tribunal: eso lo tiene que comprobar una persona.
    """
    from ...intra.extractor import _lexer, _snippet
    from ...intra.gramatica import gramatica_para

    salida: dict[str, dict[str, str]] = {}
    for p in parrafos:
        # «artículos 300-5 y 313-5 de la Constitución»: el guion separa el numeral
        texto = "Decisión\n\n" + re.sub(r"\b(\d{1,3})(-\d{1,2})\b(?=[^.;]{0,60}\bConstituci[óo]n)", lambda m: m[1] + " " * len(m[2]), _lo_que_decide(p, pais))
        art = {"id": f"{pais}/jur/decision/art/0@{fecha}", "norma_id": f"{pais}/jur/decision", "vigente_desde": fecha}
        for ref in _lexer(texto, art, gramatica_para(pais), base.indice, {}, base.resolutor):
            destino = ref.norma_id
            if destino == art["norma_id"]:  # «el artículo 54 de esta», «su artículo 15»: la única norma nombrada antes en el párrafo
                destino = _unica_nombrada(pais, texto, ref.start, ref.end, base)
            for s in ref.slugs if destino else ():
                if linaje := base.linajes.get((destino, s)):
                    salida.setdefault(linaje, {"numeracion_citada": _cita_corta(limpiar(_snippet(texto, ref.start, ref.end))), "linaje_id": linaje, "efecto": "INTERPRETA", "nivel_confianza": "parser"})
    return list(salida.values())


_BLANCO = lambda m: " " * len(m[0])  # noqa: E731
_NO_RESUELVE = re.compile(r"(?i)\binhib|ineptitud sustantiva")
_TRAMITE = re.compile(r"(?i)\b(?:rem[íi]t|comun[íi]|env[íi]|arch[íi]v|devolver|devu[eé]lv|d[ée]se (?:aplicaci|cumplimiento)|para los (?:fines|efectos))")


def _lo_que_decide(p: str, pais: str = "co") -> str:
    """El párrafo con lo demás en blanco: frases entre comillas, partes en que el tribunal no resuelve, trámites y las constituciones anteriores."""
    p = _sin_comillas(p)
    if pais == "co" and _TRAMITE.search(p) and not re.search(r"(?i)exequib|objeci|interpretarse", p):
        return " " * len(p)
    p = re.sub(r"(?:art[íi]culos?\s(?:(?!art[íi]culo)[^.;]){0,60}?)?\b(?:Constituci[óo]n|Carta)\b[^.;,]{0,20}\bde (?:1886|1920|1933|1979)\b", _BLANCO, p)
    partes = re.split(r"(;\s|(?<=[^;]),?\s[ey]\s(?=(?:declar\w+\s)?INHIB))", p)
    return "".join(" " * len(x) if _NO_RESUELVE.search(x) else x for x in partes)


def _sin_comillas(p: str) -> str:
    """El párrafo con los textos entre comillas en blanco: ahí van títulos y frases de la ley, no lo que decide el tribunal."""
    return re.sub(r"“[^”]{12,}”|«[^»]{12,}»|(?<!\w)\"[^\"]{12,}\"", lambda m: " " * len(m[0]), p)


_DE_ELLA = re.compile(r"^(?:\s*[°º]?,?\s*(?:apartados?|p[áa]rrafos?|letras?|puntos?|incisos?|numerales?|literales?|\d+\b|[a-z]\)|primero|segundo|tercero|[yea]\b(?!\))))*\s*,?\s*de(?:l| la)?\s+(?:est[ea]|aquell?a?|mism[oa]|propi[oa]\s+\w+)\s*(?=[,.;)]|debe|$)", re.IGNORECASE)


def _unica_nombrada(pais: str, texto: str, inicio: int, fin: int, base: Base) -> str | None:
    if not _DE_ELLA.match(texto[fin : fin + 90]) and not re.search(r"(?i)\bsus?\s+$", texto[max(0, inicio - 6) : inicio]):
        return None
    antes = re.sub(r"(?i)\b(?:deroga|modifica)n?\s+(?:el|la|los|las)\s+[^,()]{0,80}", " ", texto[:inicio])
    if len({x for x in re.findall(r"\d+/\d+", antes)}) > 1:
        return None  # nombró más de una: no se adivina
    normas = normas_nombradas(pais, [antes], base)
    return normas[0] if len(normas) == 1 else None


def _cita_corta(t: str) -> str:
    """La cita literal hasta donde ya se sabe de qué norma habla: sobra «del Parlamento Europeo y del Consejo, de 27 de…»."""
    return re.split(r",?\s+(?:del Parlamento|del Consejo|de la Comisi[óo]n|de \d{1,2}\b)", t.removeprefix("Decisión "))[0].strip(" ,;")


_NOMBRA_NORMA = re.compile(r"\b(?:Ley(?:es)?|Reglamento|Directiva|Decreto|Decisi[óo]n|C[óo]digo|Estatuto|Resoluci[óo]n)\b", re.IGNORECASE)


def normas_nombradas(pais: str, parrafos: Iterable[str], base: Base) -> list[str]:
    """Normas de la base que la decisión llama por su número o su nombre, aunque no señale un artículo."""
    salida: dict[str, None] = {}
    for p in map(_sin_comillas, parrafos):
        for m in _NOMBRA_NORMA.finditer(p):
            if re.search(r"(?i)\b(?:deroga|modifica)n?\s+(?:el|la|los|las)\s+$", p[: m.start()]):
                continue  # «… y por el que se deroga la Directiva 95/46/CE»: es parte del título de otra
            nid = base.resolutor.por_cita(p[m.start() : m.start() + 160], pais) or base.resolutor.por_nombre(p[m.start() : m.start() + 160], pais)
            if nid in base.materias:
                salida[nid] = None
    return list(salida)


def resumen(decision: list[str], maximo: int = 1500) -> str:
    """El comienzo literal de lo decidido, sin la fórmula de entrada («… declara:») y cortado entre palabras."""
    p = decision[1:] if len(decision) > 1 and re.search(r"(?i)\b(?:declara|decide|resuelve)\s*:\s*$", decision[0]) and not re.search(r"(?i)exequible", decision[0]) else decision
    t = "\n\n".join(p).strip()
    return t if len(t) <= maximo else t[:maximo].rsplit(None, 1)[0].rstrip(" ,;:") + " […]"


def ficha(l: LectorJurisprudencia, numero: str, r: Resolucion, materias: list[str], citados: list[dict[str, str]] = (), normas: Iterable[str] = ()) -> tuple[str, str]:
    """(nombre del archivo, contenido) de la ficha que va en ``vault/jurisprudencia/``."""
    slug = l.identificador(numero)
    fm = {
        "entity_type": "jurisprudencia", "id": f"{l.pais}/jur/{l.codigo}/{slug}", "jurisdiccion": l.pais, "organo": l.organo, "organo_codigo": f"{l.pais}-{l.codigo}",
        "tipo_pronunciamiento": r.tipo, "expediente": r.expediente, "fecha_resolucion": r.fecha, **({"fecha_publicacion": r.publicada} if r.publicada else {}), **r.extra,
        "fuente_oficial": l.organo, "url_oficial": l.enlace(numero), "consolidacion": f"{l.nombre}-automatica",
        "articulos_vinculados": sorted({*normas, *(c["linaje_id"].split("/prov/", 1)[0] for c in citados)}), "citas_articulos": list(citados), "materias": materias,
        "ratio_decidendi_resumen": resumen(r.decision), "ratio_nivel_confianza": "texto_oficial",
    }
    temas = ["## Temas, según el tribunal", *(f"- {t}" for t in r.temas), ""] if r.temas else []
    cuerpo = "\n".join([f"# {r.titulo}", "", *temas, "## Decisión", "", "\n\n".join(r.decision), "", f"[Texto completo en el sitio oficial]({l.enlace(numero)})"])
    return f"{l.pais}-{l.codigo}-{slug}.md", "---\n" + yaml.safe_dump(fm, sort_keys=False, allow_unicode=True, width=140) + "---\n\n" + cuerpo + "\n"
