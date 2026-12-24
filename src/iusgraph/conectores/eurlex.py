"""Unión Europea: actos y versiones consolidadas de la Oficina de Publicaciones, en su formato estructurado (Formex).

Cada versión consolidada lleva en el nombre la fecha desde la que rige (02015L2366-20250117), y dentro del texto señala
qué acto cambió cada párrafo. Las correcciones de errores se marcan aparte: arreglan el texto y no cambian la vigencia.
https://op.europa.eu/es/web/cellar · Reutilización permitida: Decisión 2011/833/UE.
"""

from __future__ import annotations

import csv
import io
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from .base import FuenteNoDisponible, leer_xml
from .boe import _plano

RECURSO = "https://publications.europa.eu/resource/celex/"
CONSULTA = "https://publications.europa.eu/webapi/rdf/sparql?"
_AGENTE = {"User-Agent": "IusGraph (https://github.com/dariodemh/IusGraph)"}
_CDM = "PREFIX cdm: <http://publications.europa.eu/ontology/cdm#> PREFIX xsd: <http://www.w3.org/2001/XMLSchema#> "
_CELEX = re.compile(r"^[13]\d{4}[A-Z]{1,2}(?:\d{4}|/TXT)$")
_TIPOS = {"R": "Reglamento", "L": "Directiva", "D": "Decisión"}
_NIVELES = {"parte", "titulo", "capitulo", "seccion", "subseccion"}
# Lo que no es texto de la norma: notas a pie de página (referencias al Diario Oficial) e índices
_FUERA = {"NOTE", "TOC", "GR.NOTES", "BIB.INSTANCE", "BIB.DATA", "INCL.ELEMENT"}
_SUPRIMIDO = re.compile(r"(?i)[\s—–\-_.()]*(?:suprimid[oa]|derogad[oa])?[\s—–\-_.()]*")
_HUECO = re.compile(r"[\s—–_-]{3,}")  # «—————»: la señal de que ahí hubo un texto, no el texto
_ORDEN_CELDA = " | "
_MARCA = re.compile(r'<\?CLG\.MDFO\b[^?]*?ACTIVE\.DOC="([^"]*)"[^?]*\?>')


# ---------------------------------------------------------------------------------------------- descarga

def _pedir(url: str, **cabeceras: str) -> bytes | None:
    for intento in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=_AGENTE | cabeceras), timeout=60) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code in (404, 406):  # no existe, o no existe en este formato
                return None
            if intento == 3:
                raise
        except (urllib.error.URLError, TimeoutError):
            if intento == 3:
                raise
        time.sleep(3 * (intento + 1))
    return None


def _filas(consulta: str) -> list[dict[str, str]]:
    crudo = _pedir(CONSULTA + urllib.parse.urlencode({"query": _CDM + consulta, "format": "text/csv"}))
    return list(csv.DictReader(io.StringIO((crudo or b"").decode("utf-8"))))


def _formex(celex: str) -> bytes | None:
    """El acto y sus anexos en un solo XML."""
    crudo = _pedir(RECURSO + urllib.parse.quote(celex, safe=""), Accept="application/zip;mtype=fmx4", **{"Accept-Language": "es"})
    if not crudo:
        return None
    with zipfile.ZipFile(io.BytesIO(crudo)) as z:
        partes = [re.sub(r"^\s*<\?xml[^>]*\?>", "", z.read(n).decode("utf-8-sig")) for n in sorted(z.namelist()) if n.endswith(".xml") and ".doc." not in n]
    todo = f'<?xml version="1.0" encoding="utf-8"?>\n<DOCUMENTO celex="{celex}">{"".join(partes)}</DOCUMENTO>'.encode()
    if not partes:
        return None
    leer_xml(todo)  # si no es XML válido, avisa ahora
    return todo


def bajar(celex: str, carpeta: Path, pausa: float = 1.0) -> Path:
    """Guarda las fechas del acto, su texto y el de cada versión consolidada; lo ya guardado no se vuelve a pedir."""
    if not _CELEX.match(celex):
        raise ValueError(f"«{celex}» no es un número CELEX de un acto o un tratado")
    base = celex.replace("/", "_")
    datos = carpeta / f"{base}.json"
    if not datos.exists():
        fechas: dict[str, list[str]] = {}
        for f in _filas(f'SELECT DISTINCT ?p ?v WHERE {{ ?w cdm:resource_legal_id_celex "{celex}"^^xsd:string . ?w ?p ?v . FILTER(CONTAINS(STR(?p),"date")) }}'):
            fechas.setdefault(f["p"].rsplit("#", 1)[1], []).append(f["v"])
        propias = "0" + celex[1:]
        filas = _filas(f'SELECT DISTINCT ?celex WHERE {{ ?w cdm:resource_legal_id_celex "{celex}"^^xsd:string . ?c cdm:act_consolidated_consolidates_resource_legal ?w . '
                       "?c cdm:resource_legal_id_celex ?celex }")
        versiones = sorted({f["celex"] for f in filas if f["celex"].startswith(f"{propias}-")})
        if not fechas and not versiones:
            raise FuenteNoDisponible(f"La Oficina de Publicaciones no tiene {celex}.")
        carpeta.mkdir(parents=True, exist_ok=True)
        datos.write_text(json.dumps({"celex": celex, "fechas": {k: sorted(v) for k, v in fechas.items()}, "versiones": versiones}, ensure_ascii=False, indent=1), encoding="utf-8")
    d = json.loads(datos.read_text(encoding="utf-8"))
    for c in [celex, *d["versiones"]]:
        destino = carpeta / f"{c.replace('/', '_')}.xml"
        if destino.exists() or c in d.get("sin_texto", []):
            continue
        xml = _formex(c)
        time.sleep(pausa)
        if xml:
            destino.write_bytes(xml)
        else:
            d.setdefault("sin_texto", []).append(c)
            datos.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    if "actos" not in d:  # desde cuándo rige o se aplica cada acto que lo modificó, para comprobar la fecha de la versión
        marcas = {_celex_largo(m) for c in d["versiones"] if (r := carpeta / f"{c.replace('/', '_')}.xml").exists() for m in _MARCA.findall(r.read_text(encoding="utf-8")) if _CELEX.match(_celex_largo(m))}
        d["actos"] = {m: sorted({f["v"] for f in _filas(f'SELECT DISTINCT ?v WHERE {{ ?w cdm:resource_legal_id_celex "{m}"^^xsd:string . ?w ?p ?v . '
                                                        'FILTER(CONTAINS(STR(?p),"entry-into-force") || CONTAINS(STR(?p),"date_transposition") || CONTAINS(STR(?p),"date_application")) }')}) for m in sorted(marcas)}
        # La lista oficial de versiones consolidadas a veces se salta alguna: se prueba en las fechas de cada reforma
        conocidas = {c[-8:] for c in d["versiones"]}
        for f in sorted({x.replace("-", "") for v in d["actos"].values() for x in v} - conocidas):
            if min(conocidas, default="9") < f <= date.today().strftime("%Y%m%d") and (xml := _formex(c := f"0{celex[1:]}-{f}")):
                (carpeta / f"{c}.xml").write_bytes(xml)
                d["versiones"] = sorted({*d["versiones"], c})
            time.sleep(pausa / 2)
        # Un acto que se aplica por partes dice las fechas en su texto y no siempre en sus datos
        for c in d["versiones"]:
            dia = f"{c[-8:-4]}-{c[-4:-2]}-{c[-2:]}"
            if not (r := carpeta / f"{c}.xml").exists():
                continue
            for m in {_celex_largo(x) for x in _MARCA.findall(r.read_text(encoding="utf-8"))} & set(d["actos"]):
                if dia in d["actos"][m] or any(dia in d["actos"][x] for x in d["actos"] if x != m and x in r.read_text(encoding="utf-8")):
                    continue
                copia = carpeta / f"{m}.xml"
                if not copia.exists() and (xml := _formex(m)):
                    copia.write_bytes(xml)
                    time.sleep(pausa)
                escrita = rf"\b{int(c[-2:])}\s*(?:\.\s*[ºo]\s*)?de {_MESES[int(c[-4:-2]) - 1]} de {c[-8:-4]}\b"
                if copia.exists() and re.search(escrita, " ".join(a["texto"] for a in _leer_version(copia.read_bytes()) if re.search(r"(?i)aplicaci|aplicab|vigor|transposici", a["titulo"]))):
                    d["actos"][m] = sorted({*d["actos"][m], dia})
        datos.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    return datos


# ---------------------------------------------------------------------------------------------- lectura

def _linea(n: ET.Element) -> str:
    """Texto corrido de un elemento, sin notas al pie y con las comillas que declara el formato."""
    if n.tag in _FUERA:
        return n.tail or ""
    if n.tag in ("QUOT.START", "QUOT.END"):
        cuerpo = chr(int(n.get("CODE") or "22", 16))
    else:
        cuerpo = (n.text or "") + "".join(_linea(h) for h in n)
        if n.tag == "HT" and n.get("TYPE") == "SUP" and cuerpo.strip() in ("o", "a", "os", "as", "er"):
            cuerpo = {"o": "º", "a": "ª"}.get(cuerpo.strip(), cuerpo)
        elif n.tag == "HT" and n.get("TYPE") == "SUP" and cuerpo.strip().isdigit():
            cuerpo = cuerpo.translate(str.maketrans("0123456789", "⁰¹²³⁴⁵⁶⁷⁸⁹"))
        elif n.tag in ("P", "ALINEA", "TXT", "TERM", "DEFINITION", "NO.P", "NO.PARAG", "STI", "TI"):
            cuerpo += " "
    return cuerpo + (n.tail or "")


def _limpio(t: str) -> str:
    return re.sub(r"\s+([,;:.)»”])", r"\1", re.sub(r"\s+", " ", t)).replace("« ", "«").strip()


def _propio(n: ET.Element) -> str:
    return _limpio((n.text or "") + "".join(_linea(h) for h in n))


_BLOQUES = {"P", "ALINEA", "PARAG", "LIST", "ITEM", "NP", "DLIST", "DLIST.ITEM", "TBL", "GR.SEQ", "QUOT.S", "ARTICLE", "SUBDIV", "DIVISION", "ENACTING.TERMS", "GR.TBL", "TITLE",
            "PL.DATE", "FINAL", "ACT.GEN", "FORMULA", "ANNEX", "CONTENTS", "COMMENT", "NO.PARAG", "STI.ART", "TI.ART", "UNNUMBERED.LIST", "TI", "STI", "CORPUS", "ROW", "LETTER", "P.CONTENTS"}


def _parrafos(n: ET.Element) -> list[str]:
    """Los párrafos de un elemento, en orden. La letra o el número de cada inciso va delante de su texto."""
    if n.tag in _FUERA:
        return []
    if n.tag == "ROW":
        celdas = [" ".join(_parrafos(c)) for c in n if c.tag == "CELL"]
        return [_ORDEN_CELDA.join(celdas)] if any(celdas) else []
    if n.tag in ("NP", "PARAG", "DLIST.ITEM"):
        partes = {"NP": ("NO.P",), "PARAG": ("NO.PARAG",), "DLIST.ITEM": ("PREFIX",)}[n.tag]
        marca = " ".join(_propio(h) for h in n if h.tag in partes)
        resto = [h for h in n if h.tag not in partes]
        if n.tag == "DLIST.ITEM":
            termino = next((_propio(h) for h in resto if h.tag == "TERM"), "")
            definicion = [p for h in resto if h.tag == "DEFINITION" for p in _parrafos(h)]
            separa = "" if termino.endswith(":") or not termino else ": "
            cuerpo = [f"{termino}{separa}{definicion[0] if definicion else ''}".strip(), *definicion[1:]]
        else:
            cuerpo = [p for h in resto for p in _parrafos(h)]
        return [f"{marca} {cuerpo[0]}".strip(), *cuerpo[1:]] if cuerpo else [marca] if marca else []
    if not any(h.tag in _BLOQUES for h in n.iter() if h is not n):
        t = _propio(n)
        return [t] if t else []
    out: list[str] = []
    corrido = n.text or ""
    for h in n:
        if h.tag in _BLOQUES or any(x.tag in _BLOQUES for x in h.iter() if x is not h) and h.tag not in _FUERA:
            if t := _limpio(corrido):
                out.append(t)
            out += _parrafos(h)
            corrido = h.tail or ""
        else:
            corrido += _linea(h)
    if t := _limpio(corrido):
        out.append(t)
    return out


def _division(n: ET.Element) -> dict[str, str] | None:
    titulo = n.find("TITLE")
    if titulo is None:
        return None
    ti, sti = (_propio(x) if (x := titulo.find(k)) is not None else "" for k in ("TI", "STI"))
    m = re.match(r"(?i)(parte|t[íi]tulo|cap[íi]tulo|secci[óo]n|subsecci[óo]n)\s+([\wáéíóú]+)(?:\s*[.:\-–]?\s*(.*))?$", ti)
    if not m:
        return {"nivel": "seccion", "id": re.sub(r"[^a-z0-9]+", "-", _plano(ti)).strip("-")[:40] or "s", "rotulo": sti or ti} if ti or sti else None
    nivel = _plano(m[1])
    return {"nivel": nivel if nivel in _NIVELES else "seccion", "id": _plano(m[2]), "rotulo": sti or m[3] or ""}


def _celex_largo(c: str) -> str:
    """Las versiones antiguas escriben el año con dos cifras: 309L0136 → 32009L0136."""
    m = re.match(r"^3(\d\d)([A-Z]{1,2}\d{4}.*)$", c)
    return f"3{'19' if m[1] > '50' else '20'}{m[1]}{m[2]}" if m else c


def _nombre_acto(celex: str) -> str | None:
    """32024R0886 → Reglamento (UE) 2024/886."""
    m = re.match(r"^3(\d{4})([RLD])(\d{4})$", celex)
    if not m:
        return None
    anio, tipo, n = int(m[1]), _TIPOS[m[2]], int(m[3])
    if anio >= 2015:
        return f"{tipo} (UE) {anio}/{n}"
    sigla = "UE" if anio >= 2010 else "CE"
    return f"{tipo} ({sigla}) nº {n}/{anio}" if m[2] == "R" else f"{tipo} {anio}/{n}/{sigla}"


def _quitar_suprimido(raiz: ET.Element) -> None:
    """La versión consolidada conserva escrito lo que otro acto suprimió y solo lo señala. Se quita, y queda la raya que muestra EUR-Lex."""
    abiertos: set[str] = set()

    def visitar(n: ET.Element) -> None:
        if n.tag == "BORRA":
            abiertos.add(n.get("id") or "")
            n.text = " ————— "
        elif n.tag == "FINBORRA":
            abiertos.discard(n.get("id") or "")
        elif n.tag in ("ARTICLE", "ANNEX", "CONS.ANNEX") and abiertos and not any(x.get("id") in abiertos for x in n.iter("FINBORRA")):
            n.set("SUPRIMIDO", "1")  # entero: se conserva su número para saber cuál es
        elif abiertos and n.tag not in ("TI.ART", "QUOT.START", "QUOT.END"):
            n.text = None
        elif abiertos and n.tag != "TI.ART":
            n.tag = "SIN.COMILLA"
        if not n.get("SUPRIMIDO") and n.tag != "TI.ART":
            for h in n:
                visitar(h)
                if abiertos:
                    h.tail = None

    visitar(raiz)


def _leer_version(xml: bytes) -> list[dict[str, Any]]:
    """Artículos y anexos de una versión: rótulo, título, párrafos y qué actos tocaron cada uno."""
    # ElementTree no guarda las instrucciones de proceso: se convierten en elementos para saber qué acto cambió cada parte
    t = re.sub(r'(<\?CLG\.MDFO ID="(\w+)"[^?]*ACTION="DELETED"[^?]*\?>)', r'\1<BORRA id="\2"/>', xml.decode("utf-8"))
    t = re.sub(r'<\?CLG\.MDFC [^?]*IDREF="(\w+)"[^?]*\?>', r'<FINBORRA id="\1"/>', _MARCA.sub(r'<MARCA doc="\1"/>', t))
    raiz = leer_xml(re.sub(r"<\?(?!xml\b)[^>]*\?>", "", t).encode("utf-8"))
    _quitar_suprimido(raiz)
    out: list[dict[str, Any]] = []
    actos: list[str] = []

    def anota(n: ET.Element, texto: list[str], numero: str, slug: str, titulo: str, ruta: list[dict[str, str]]) -> None:
        antes = [p for h in n if h.tag not in ("TI.ART", "STI.ART", "MARCA", "TITLE", *_FUERA) for p in _parrafos(h)] if n.get("SUPRIMIDO") else []
        dentro = [m.get("doc") or "" for m in n.iter("MARCA")]
        out.append({"numero": numero, "slug": slug, "titulo": titulo, "texto": "\n\n".join(p for p in texto if not _HUECO.fullmatch(p)), "ruta_estructural": [dict(x) for x in ruta], "antes": "\n\n".join(antes), "formula": next(n.iter("FORMULA"), None) is not None, "actos": {_celex_largo(a) for a in [*actos, *dentro] if a}})
        actos.clear()

    def articulo(n: ET.Element, ruta: list[dict[str, str]]) -> None:
        rotulo = _propio(ti) if (ti := n.find("TI.ART")) is not None else ""
        m = re.match(r"(?i)art[íi]culo\s*(\d+|[úu]nico|primero)\s*((?:(?:bis|ter|qu[aá]ter|[a-z]+ies|[a-z])\b\s*)*)$", rotulo)
        if not m:
            raise FuenteNoDisponible(f"Hay un artículo con un rótulo que el lector no reconoce: «{rotulo[:80]}».")
        numero = " ".join(x.strip() for x in (m[1], m[2]) if x)
        titulo = _propio(sti) if (sti := n.find("STI.ART")) is not None else ""
        anota(n, [] if n.get("SUPRIMIDO") else [p for h in n if h.tag not in ("TI.ART", "STI.ART", "MARCA") for p in _parrafos(h)], numero, re.sub(r"\s+", "-", _plano(numero)), titulo, ruta)

    def anexo(n: ET.Element) -> None:
        titulo = n.find("TITLE")
        ti, sti = (_propio(x) if titulo is not None and (x := titulo.find(k)) is not None else "" for k in ("TI", "STI"))
        m = re.match(r"(?i)anexo\b\s*([IVXLC]+\b|\d+)?(?:\s*([a-z]|bis|ter|qu[aá]ter)\b)?\s*[.:–-]?\s*(.*)$", ti)
        if not m:
            if ti and not re.match(r"(?i)declaraci[óo]n", ti):  # las declaraciones de las instituciones no son parte del acto
                raise FuenteNoDisponible(f"Hay un anexo con un rótulo que el lector no reconoce: «{ti[:80]}».")
            return
        numero = " ".join(x for x in ("Anexo", m[1], m[2]) if x)
        cuerpo = [] if n.get("SUPRIMIDO") else [p for h in n if h.tag not in ("TITLE", "MARCA", *_FUERA) for p in _parrafos(h)]
        anota(n, cuerpo, numero, re.sub(r"\s+", "-", _plano(numero)), sti or m[3], [{"nivel": "titulo", "id": "anexos", "rotulo": "Anexos"}])

    def recorrer(n: ET.Element, ruta: list[dict[str, str]]) -> None:
        for h in n:
            if h.tag == "MARCA":
                actos.append(h.get("doc") or "")
            elif h.tag == "ARTICLE":
                articulo(h, ruta)
            elif h.tag in ("ANNEX", "CONS.ANNEX"):
                anexo(h)
            elif h.tag == "DIVISION":
                d = _division(h)
                recorrer(h, [*ruta, d] if d else ruta)
            elif h.tag not in ("QUOT.S", "PREAMBLE", "GR.CORRIG", "GR.MOD.ACT", "GR.AMENDED.BY", "TITLE", *_FUERA):
                recorrer(h, ruta)

    recorrer(raiz, [])
    return out


def _solo_letras(t: str) -> str:
    return re.sub(r"[\W_]+", "", _plano(t))


def _huella(a: dict[str, Any]) -> str:
    return re.sub(r"[\W_]+", "", _plano(f"{a['titulo']} {a['texto']}").replace("º", "o").replace("ª", "a"))


def _vispera(d: str) -> str:
    return (date.fromisoformat(d) - timedelta(days=1)).isoformat()


_MESES = "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre".split()
_PLAZOS = (  # cómo dice un acto de la Unión desde cuándo rige, contado desde su publicación
    (re.compile(r"(?i)a los (?:veinte|20) d[íi]as de su publicaci[óo]n|(?:el|al) vig[ée]simo d[íi]a siguiente al? de su publicaci[óo]n|(?:el|al) vig[ée]simo d[íi]a siguiente al de su publicaci[óo]n"), 20),
    (re.compile(r"(?i)a los tres d[íi]as de su publicaci[óo]n|(?:el|al) tercer d[íi]a siguiente al de su publicaci[óo]n"), 3),
    (re.compile(r"(?i)(?:el|al) d[íi]a siguiente (?:al )?de su publicaci[óo]n"), 1),
    (re.compile(r"(?i)el d[íi]a de su publicaci[óo]n"), 0),
)
_VIGOR = re.compile(r"(?i)entrar[áa]\s+en\s+vigor[^.]*")


def vigor_declarado(arts: list[dict[str, Any]], publicada: str | None) -> tuple[str | None, str | None, str | None]:
    """Desde cuándo rige según el propio acto, la frase que lo dice y lo que el mismo artículo dispone sobre su aplicación."""
    for a in reversed([x for x in arts if not x["slug"].startswith("anexo")]):
        parrafos = a["texto"].split("\n\n")
        for i, p in enumerate(parrafos):
            m = _VIGOR.search(p)
            if not m or not re.search(r"(?i)present[ea]|vigor", f"{a['titulo']} {p[:40]}"):
                continue
            desde = None
            if f := re.search(r"(?i)\bel (?:d[íi]a )?(\d{1,2})\.?[ºo]? de (" + "|".join(_MESES) + r") de (\d{4})", m[0]):
                desde = date(int(f[3]), _MESES.index(f[2].lower()) + 1, int(f[1])).isoformat()
            elif publicada:
                desde = next(((date.fromisoformat(publicada) + timedelta(days=n)).isoformat() for r, n in _PLAZOS if r.search(m[0])), None)
            if not desde:
                continue
            resto = " ".join([p[m.end():].lstrip(". "), *parrafos[i + 1:]]).strip()
            aplica = resto if re.search(r"(?i)aplicable|aplicar[áa]|aplicaci[óo]n", resto) else None
            return desde, p[: m.end()].strip(), f"Artículo {a['numero']}: «{aplica[:900].rsplit(' ', 1)[0] + '…' if aplica and len(aplica) > 900 else aplica}»" if aplica else None
    return None, None, None


def datos(celex: str, carpeta: Path) -> dict[str, Any]:
    ruta = carpeta / f"{celex.replace('/', '_')}.json"
    if not ruta.exists():
        raise ValueError(f"no hay copia guardada de {celex}")
    d = json.loads(ruta.read_text(encoding="utf-8"))
    f = d["fechas"]
    vigor = f.get("resource_legal_date_entry-into-force") or []
    publicada = f.get("official-journal-act_date_publication") or []
    for c in d["versiones"]:  # la versión consolidada trae la fecha del Diario Oficial en que salió el acto
        if (x := carpeta / f"{c.replace('/', '_')}.xml").exists() and (m := re.search(r'(?s)<BIB\.INSTANCE\.CONS>.*?<DATE ISO="(\d{4})(\d\d)(\d\d)"', x.read_text(encoding="utf-8"))):
            publicada = ["-".join(m.groups())]
            break
    publicada = publicada or f.get("date_creation_legacy") or f.get("work_date_creation_legacy") or []
    return {**d, "publicada": publicada[0] if publicada else None, "vigores": vigor, "termina": None if (fin := max(f.get("resource_legal_date_end-of-validity") or ["9999"]))[:4] == "9999" else fin, "notificada": (f.get("legislation_secondary_date_notification") or [None])[0]}


def cabecera(celex: str, carpeta: Path) -> dict[str, str]:
    """Título del acto y su identificador, que lleva el número tal como se cita: Reglamento (CE) nº 1/2003 → ue/reg/1-2003."""
    d = datos(celex, carpeta)
    for c in [celex, *reversed(d["versiones"])]:
        if not (ruta := carpeta / f"{c.replace('/', '_')}.xml").exists():
            continue
        ti = leer_xml(re.sub(rb"<\?(?!xml\b)[^>]*\?>", b"", ruta.read_bytes())).find(".//TITLE/TI")
        titulo = re.sub(r"\s*\(Texto pertinente a efectos del EEE\)", "", " ".join(_parrafos(ti))).strip() if ti is not None else ""
        if m := re.match(r"(Reglamento Delegado|Reglamento de Ejecuci[óo]n|Reglamento|Directiva|Decisi[óo]n)\s*(?:\([^)]*\))?\s*(?:n\.?\s*[ºo°]\s*)?(\d+)/(\d+)(?:/\w+)?", titulo, re.IGNORECASE):
            seg = {"reglamento": "reg", "reglamento delegado": "reg-del", "reglamento de ejecucion": "reg-eje", "directiva": "dir", "decision": "dec"}[_plano(m[1])]
            return {"id": f"ue/{seg}/{m[2]}-{m[3]}", "titulo": titulo, "nombre": m[0], "numero": f"{m[2]}/{m[3]}"}
    raise FuenteNoDisponible(f"El título de {celex} no dice qué norma es.")


def leer(celex: str, carpeta: Path, rige: str | None = None, cita: str | None = None, hoy: str | None = None) -> list[dict[str, Any]]:
    """Todas las redacciones de cada artículo, con la fecha desde la que rige cada una.

    La primera es la del acto (o la de la primera versión consolidada, si lleva la fecha de publicación: es la misma con
    las erratas corregidas). Las siguientes, las de cada versión consolidada en la que el texto cambió.
    """
    d, hoy = datos(celex, carpeta), hoy or date.today().isoformat()
    notificada = None
    lectura = {c: _leer_version(r.read_bytes()) for c in [celex, *d["versiones"]] if (r := carpeta / f"{c.replace('/', '_')}.xml").exists()}
    lectura = {c: arts for c, arts in lectura.items() if arts}  # algunas versiones antiguas solo traen el PDF
    if not lectura:
        raise ValueError(f"no hay texto guardado de {celex}")
    primera = next(iter(lectura.values()))
    if rige:
        inicio = str(rige)
        if not cita or _solo_letras(cita) not in _solo_letras(" ".join(a["texto"] for a in primera)):
            raise ValueError(f"{celex}: el acto no dice «{str(cita)[:90]}»")
    else:
        inicio, _, _ = vigor_declarado(primera, d["publicada"])
        if not inicio and d["notificada"] in d["vigores"]:  # las directivas antiguas no llevan cláusula: surten efecto al notificarse
            inicio = d["notificada"]
            notificada = f"La norma no dice desde cuándo rige. Se notificó a los Estados miembros el {inicio}, y la Oficina de Publicaciones da esa fecha como su entrada en vigor."
        if not inicio and celex[5] == "R" and d["publicada"] and (dia := (date.fromisoformat(d["publicada"]) + timedelta(days=20)).isoformat()) in d["vigores"]:
            inicio = dia
            notificada = f"El reglamento no dice cuándo entra en vigor. Los tratados fijan entonces el vigésimo día siguiente al de su publicación, que fue el {d['publicada']}."
        if not inicio:
            raise ValueError(f"{celex}: no se reconoce en el acto desde cuándo rige; anótelo con `rige` y `cita`")
        if inicio not in d["vigores"]:
            raise ValueError(f"{celex}: el acto da el {inicio} y los datos de la Oficina de Publicaciones {', '.join(d['vigores']) or 'ninguna fecha'}")
    fuentes = [(inicio, celex), *((f"{c[-8:-4]}-{c[-4:-2]}-{c[-2:]}", c) for c in d["versiones"])]
    lecturas: list[tuple[str, list[dict[str, Any]]]] = []
    for desde, c in fuentes:
        if c not in lectura:
            continue
        arts = lectura[c]
        repetidos = {a["slug"] for a in arts if sum(b["slug"] == a["slug"] for b in arts) > 1}
        if repetidos:
            raise FuenteNoDisponible(f"{c} trae dos veces el mismo artículo: {', '.join(sorted(repetidos)[:5])}.")
        if desde <= inicio and lecturas:
            lecturas[0] = (inicio, arts)  # la primera consolidada es el mismo texto con las erratas corregidas
        else:
            lecturas.append((max(desde, inicio), arts))
    # Una versión sin texto estructurado solo importa si es posterior a la vigencia: la de publicación repite el acto
    faltan = [c for desde, c in fuentes[1:] if c not in lectura and desde > inicio]

    filas: dict[str, list[dict[str, Any]]] = {}
    orden: list[str] = []
    for i, (desde, arts) in enumerate(lecturas):
        presentes = {a["slug"] for a in arts}
        previo = None
        aplica = vigor_declarado(arts, d["publicada"])[2]
        for hist in filas.values():  # lo que diga cada versión sobre la aplicación vale para lo que sigue rigiendo
            if hist and hist[-1]["estado"] == "VIGENTE":
                hist[-1]["aplica"] = aplica
        for a in arts:
            slug = a["slug"]
            if slug not in orden:
                orden.insert(orden.index(previo) + 1 if previo in orden else len(orden), slug)
            previo = slug
            hist = filas.setdefault(slug, [])
            vacio = bool(_SUPRIMIDO.fullmatch(a["texto"]))
            ultimo = hist[-1] if hist else None
            abierto = ultimo is not None and ultimo["estado"] == "VIGENTE"
            nuevos = a["actos"] - (ultimo["actos"] if ultimo else set())
            if not nuevos and i:  # un acto que se aplica por partes: ya había cambiado el artículo y lo vuelve a cambiar
                nuevos = {x for x in a["actos"] if desde in d.get("actos", {}).get(x, [])}
            de_otros = {x for x in nuevos if "R(" not in x}
            quien = next(iter(de_otros)) if len(de_otros) == 1 else None
            if i == 0 and desde > inicio and not de_otros:
                desde_este = inicio  # el acto original no está en este formato, y este artículo no lo cambió nadie
            else:
                desde_este = desde
            if vacio:
                if ultimo is None and i == 0 and desde > inicio and a["antes"]:  # la fuente ya no tiene el acto original, pero conserva lo suprimido
                    hist.append(ultimo := {**a, "texto": a["antes"], "desde": inicio, "estado": "VIGENTE", "introducida_por": None, "notas": [], "aplica": aplica, "duda": None})
                    abierto = True
                if abierto:
                    ultimo.update(estado="DEROGADO", vigente_hasta=_vispera(desde))
                    if de_otros and not any(desde in d.get("actos", {}).get(x, []) for x in de_otros):
                        ultimo["duda"] = ultimo["duda"] or f"La versión consolidada lo da por suprimido desde el {desde} y esa fecha no figura entre las de {', '.join(_nombre_acto(x) or x for x in sorted(de_otros))}, que lo suprimió; falta comprobarla."
                continue
            if abierto and _huella(ultimo) == _huella(a):
                ultimo["actos"] |= a["actos"]
                ultimo["texto"] = a["texto"]
                continue
            if abierto and nuevos and all("R(" in x for x in nuevos):  # solo una corrección de errores: vale desde el principio
                ultimo.update(texto=a["texto"], titulo=a["titulo"], actos=a["actos"])
                continue
            duda = None
            hueco = [c for f, c in fuentes[1:] if c in faltan and (lecturas[i - 1][0] if i else inicio) < f < desde]
            if hueco and (abierto or i == 0 and desde_este > inicio):
                duda = f"Cambió entre dos versiones consolidadas y la fuente no entrega el texto de la intermedia ({', '.join(c[-8:] for c in hueco)}); falta comprobar desde cuándo rige esta redacción."
            elif a["formula"]:
                duda = "Tiene una fórmula que aquí no se puede mostrar como en la fuente; hay que verla en EUR-Lex."
            elif de_otros and not any(desde_este in d.get("actos", {}).get(x, []) for x in de_otros):
                duda = f"La versión consolidada lo da por vigente desde el {desde_este} y esa fecha no figura entre las de {', '.join(_nombre_acto(x) or x for x in sorted(de_otros))}, que lo cambió; falta comprobarla."
            elif abierto and not nuevos and i:
                duda = "La versión consolidada cambia el texto y no señala qué acto lo hizo; falta comprobarlo."
            if ultimo and ultimo["desde"] == desde:
                hist.pop()
            elif abierto:
                ultimo.update(estado="SUSTITUIDO", vigente_hasta=_vispera(desde))
            hist.append({**a, "desde": desde_este, "vigente_hasta": None, "estado": "VIGENTE", "introducida_por": _nombre_acto(quien or ""), "notas": [], "aplica": aplica, "duda": duda})
        for slug, hist in filas.items():
            if slug not in presentes and hist and hist[-1]["estado"] == "VIGENTE":
                anexos = slug.startswith("anexo") and not any(a["slug"].startswith("anexo") for a in arts)
                if anexos:
                    raise FuenteNoDisponible(f"La versión de {desde} de {celex} no trae los anexos que traía la anterior.")
                hist[-1].update(estado="DEROGADO", vigente_hasta=_vispera(desde))
    ultimas = [c for f, c in fuentes[1:] if c in faltan and f > lecturas[-1][0]]
    out = [{**a, "orden_documento": k} for k, slug in enumerate(orden, 1) for a in filas[slug]]
    for a in out:
        if a["vigente_hasta"] and a["vigente_hasta"] >= hoy:
            a["estado"] = "VIGENTE"  # el cambio ya está aprobado y rige más adelante
        a["nota"] = f"Rige y se aplica en fechas distintas. {a['aplica']}." if a["aplica"] else None
        if notificada:
            a["nota"] = " ".join(x for x in (notificada, a["nota"]) if x)
        if ultimas and a["estado"] == "VIGENTE" and not a["duda"]:
            a["duda"] = f"La fuente no entrega el texto de su última versión consolidada ({ultimas[-1][-8:]}); falta comprobar si cambia este artículo."
    return out
