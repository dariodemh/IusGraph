"""Akoma Ntoso (OASIS LegalDocML): el formato en que varios parlamentos y diarios oficiales publican sus normas.

Lee un archivo o una dirección (p. ej. ``https://www.legislation.gov.uk/ukpga/1998/42/data.akn``) y escribe cualquier
norma del grafo en el mismo formato, para llevársela a otra herramienta.
"""

from __future__ import annotations

import json
import re
import sqlite3
import xml.etree.ElementTree as ET
from datetime import date
from pathlib import Path
from typing import Any, Iterable

from .base import ArticuloFuente, Conector, NormaFuente, descargar, iso, leer_xml, limpiar, local

AKN = "http://docs.oasis-open.org/legaldocml/ns/akn/3.0"
_SALTAR = {"noteRef", "authorialNote", "del", "meta"}
_BLOQUES = {"p", "li", "block", "tr", "item", "listIntroduction", "listWrapUp"}
_UNIDADES = ("article", "section", "rule", "paragraph")


def _linea(e: ET.Element) -> str:
    """Texto corrido de un elemento, sin llamadas a notas ni texto tachado."""
    partes = [e.text or ""]
    for h in e:
        if local(h) not in _SALTAR:
            partes.append(_linea(h))
        partes.append(h.tail or "")
    return "".join(partes)


def _hijo(e: ET.Element, *nombres: str) -> ET.Element | None:
    return next((h for h in e if local(h) in nombres), None)


def _texto(e: ET.Element, raiz: bool = True) -> list[str]:
    """Párrafos de una unidad; el rótulo de cada inciso va delante de su primer párrafo."""
    out: list[str] = []
    if not raiz:
        num, tit = _hijo(e, "num"), _hijo(e, "heading")
        cabeza = " ".join(x for x in (limpiar(_linea(num)) if num is not None else "", limpiar(_linea(tit)) if tit is not None else "") if x)
    else:
        cabeza = ""
    for h in e:
        n = local(h)
        if n in _SALTAR or n in ("num", "heading"):
            continue
        if n == "tr":
            out.append(" | ".join(limpiar(_linea(c)) for c in h))
        elif n in _BLOQUES and not any(local(x) in _BLOQUES for x in h.iter() if x is not h):
            t = limpiar(_linea(h))
            if t:
                out.append(t)
        else:
            out += _texto(h, raiz=n in ("content", "intro", "wrapUp", "list", "blockList", "table", "tbody", "body", "mainBody"))
    if not len(e) and limpiar(e.text):
        out.append(limpiar(e.text))
    if cabeza:
        if out and _hijo(e, "heading") is None:
            out[0] = f"{cabeza} {out[0]}"
        else:
            out.insert(0, cabeza)
    return out


class AkomaNtoso(Conector):
    nombre = "akoma_ntoso"
    descripcion = "Akoma Ntoso / LegalDocML desde un archivo o una dirección"
    opciones = {"origen": "archivo .xml/.akn o dirección https", "pais": "código del país en el grafo (obligatorio)",
                "norma_id": "ID en el grafo, ej. gb/act/1998-42", "tipo": "tipo de norma si el archivo no lo dice",
                "unidad": "article, section, rule… (si no, se deduce)", "titulo": ""}

    def obtener(self, origen: str | None = None, pais: str | None = None, norma_id: str | None = None, tipo: str | None = None,
                unidad: str | None = None, titulo: str | None = None, id_norma: str | None = None, numero: Any = None,
                **_: Any) -> Iterable[NormaFuente]:
        origen = str(origen or id_norma or "")
        if not origen:
            raise ValueError("Indica `origen`: un archivo Akoma Ntoso o su dirección.")
        jur = pais or (norma_id or "").split("/", 1)[0]
        if not jur:
            raise ValueError("Indica `pais` (código del país en el grafo).")
        en_red = re.match(r"^https?://", origen)
        raiz = leer_xml(descargar(origen, "application/akn+xml, application/xml") if en_red else Path(origen).read_bytes())
        if local(raiz) != "akomaNtoso":
            raise ValueError(f"{origen} no es Akoma Ntoso (su raíz es <{local(raiz)}>).")
        doc = next(iter(raiz), None)
        if doc is None:
            raise ValueError(f"{origen} está vacío.")
        cuerpo = next((e for e in doc.iter() if local(e) in ("body", "mainBody")), None)
        if cuerpo is None:
            raise ValueError(f"{origen} no tiene cuerpo (<body>).")

        def frbr(nivel: str, campo: str) -> ET.Element | None:
            n = next((e for e in doc.iter() if local(e) == nivel), None)
            return _hijo(n, campo) if n is not None else None

        def valor(e: ET.Element | None, atributo: str = "value") -> str:
            return (e.get(atributo) or "") if e is not None else ""

        obra = iso(valor(frbr("FRBRWork", "FRBRdate"), "date"))
        version = iso(valor(frbr("FRBRExpression", "FRBRdate"), "date"))
        num = str(numero or valor(frbr("FRBRWork", "FRBRnumber")) or "")
        eventos = {f"#{e.get('eId') or e.get('id')}": iso(e.get("date")) for e in doc.iter() if local(e) == "eventRef"}
        periodos: dict[str, tuple[str | None, str | None]] = {}
        for g in doc.iter():
            if local(g) == "temporalGroup":
                t = _hijo(g, "timeInterval")
                if t is not None:
                    periodos[f"#{g.get('eId') or g.get('id')}"] = (eventos.get(t.get("start") or ""), eventos.get(t.get("end") or ""))
        por_elemento = {r.get("href"): r.get("refersTo") for r in doc.iter() if local(r) == "restriction" and r.get("refersTo") in periodos}

        def periodo(e: ET.Element) -> tuple[str | None, str | None]:
            ref = e.get("period") or por_elemento.get(f"#{e.get('eId') or e.get('id')}")
            if ref in periodos:
                return periodos[ref]
            return eventos.get(e.get("start") or ""), eventos.get(e.get("end") or "")

        nombres = {local(e) for e in cuerpo.iter()}
        unidad = unidad or next((u for u in _UNIDADES if u in nombres), None)
        arts: list[ArticuloFuente] = []

        def recorrer(e: ET.Element, anexo: bool) -> None:
            for h in e:
                es_anexo = local(h) == "hcontainer" and (h.get("name") or "") in ("schedule", "annex", "appendix")
                if (local(h) == unidad and not anexo) or es_anexo:
                    n, t = _hijo(h, "num"), _hijo(h, "heading")
                    rotulo = limpiar(_linea(n)) if n is not None else ""
                    rotulo = re.sub(r"^(art[íi]culo|article|section|rule|art\.|s\.|§)\s*", "", rotulo, flags=re.IGNORECASE).rstrip(".")
                    rotulo = rotulo or re.sub(r"^.*?[-_](?=[^-_]+$)", "", h.get("eId") or h.get("id") or str(len(arts) + 1))
                    texto = "\n\n".join(_texto(h))
                    fuera = h.get("status") in ("removed", "repealed") or not re.sub(r"[\s.…·]+", "", texto)
                    desde, hasta = periodo(h)
                    arts.append(ArticuloFuente(numero=rotulo, titulo=limpiar(_linea(t)).rstrip(".") if t is not None else "",
                                               texto=texto, estado="DEROGADO" if fuera else "VIGENTE",
                                               vigente_desde=desde or obra or version, vigente_hasta=hasta))
                else:
                    recorrer(h, anexo)

        recorrer(cuerpo, False)
        for e in doc:
            if local(e) in ("attachments", "components", "schedules"):
                recorrer(e, False)
        if not arts:  # documento sin divisiones: entra como un solo texto
            arts = [ArticuloFuente(numero="Texto", texto="\n\n".join(_texto(cuerpo)), vigente_desde=obra or version)]
        nombre = next((e for e in doc.iter() if local(e) in ("docTitle", "shortTitle")), None)
        titulo = titulo or limpiar(_linea(nombre) if nombre is not None else "") or valor(frbr("FRBRWork", "FRBRalias"))
        uri = valor(frbr("FRBRWork", "FRBRuri"))
        yield NormaFuente(
            jurisdiccion=jur, titulo=titulo or norma_id or uri or origen, articulos=arts, norma_id=norma_id,
            tipo=tipo or valor(frbr("FRBRWork", "FRBRsubtype")) or (None if norma_id else local(doc)),
            numero=(f"{num}-{obra[:4]}" if obra and num.isdigit() else num) or None, fecha_publicacion=obra,
            vigente_desde=obra or version, version_a=version,
            fuente="Akoma Ntoso", fuente_oficial=origen if en_red else (uri if uri.startswith("http") else ""),
            con_historial=len({a.numero for a in arts}) < len(arts), extra={"uri_akn": uri} if uri else {},
        )


def exportar(db_path: Path, norma_id: str, fecha: str | None = None) -> str:
    """Una norma del grafo en Akoma Ntoso 3.0, con el texto que rige hoy o el que regía en ``fecha``."""
    from ..jurisdicciones import cargar_db, obtener
    from ..models import is_active_at_date

    corte = fecha or date.today().isoformat()
    if not iso(corte):
        raise ValueError(f"Fecha inválida: {corte!r} (AAAA-MM-DD).")
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        cargar_db(conn)
        n = conn.execute("SELECT * FROM normas WHERE id = ?", (norma_id,)).fetchone()
        if n is None:
            raise ValueError(f"No existe la norma '{norma_id}' en la base.")
        filas = [dict(r) for r in conn.execute("SELECT * FROM articulos WHERE norma_id = ? ORDER BY rowid", (norma_id,))]
    finally:
        conn.close()
    n = {**json.loads(n["payload_json"] or "{}"), **{k: v for k, v in dict(n).items() if v is not None}}
    filas = [a for a in filas if is_active_at_date(a["vigente_desde"], a["vigente_hasta"], corte)]
    filas.sort(key=lambda a: _orden(a))
    jur, seg, num = norma_id.split("/", 2)
    pais = obtener(jur)
    idioma = {"es": "spa", "en": "eng", "pt": "por", "fr": "fra", "it": "ita", "de": "deu", "ca": "cat"}.get(pais.idioma if pais else "es", "und")
    emitida = str(n.get("fecha_publicacion") or n.get("vigente_desde") or corte)
    uri = f"/akn/{jur}/act/{seg}/{emitida}/{num}"

    ET.register_namespace("", AKN)
    q = lambda t: f"{{{AKN}}}{t}"  # noqa: E731
    raiz = ET.Element(q("akomaNtoso"))
    act = ET.SubElement(raiz, q("act"), {"name": str(n.get("tipo_dispositivo") or "act").lower(), "contains": "singleVersion"})
    ident = ET.SubElement(ET.SubElement(act, q("meta")), q("identification"), {"source": "#iusgraph"})
    for nivel, sufijo, dia, nombre in (("FRBRWork", "", emitida, "publicacion"), ("FRBRExpression", f"/{idioma}@{corte}", corte, "vigencia"),
                                       ("FRBRManifestation", f"/{idioma}@{corte}/main.xml", date.today().isoformat(), "exportacion")):
        f = ET.SubElement(ident, q(nivel))
        ET.SubElement(f, q("FRBRthis"), {"value": f"{uri}{sufijo if nivel != 'FRBRWork' else ''}" + ("" if nivel == "FRBRManifestation" else "/!main")})
        ET.SubElement(f, q("FRBRuri"), {"value": f"{uri}{sufijo}"})
        if nivel == "FRBRWork":
            ET.SubElement(f, q("FRBRalias"), {"value": str(n.get("titulo") or norma_id), "name": "titulo"})
        ET.SubElement(f, q("FRBRdate"), {"date": dia, "name": nombre})
        ET.SubElement(f, q("FRBRauthor"), {"href": "#autoridad" if nivel != "FRBRManifestation" else "#iusgraph"})
        if nivel == "FRBRWork":
            ET.SubElement(f, q("FRBRcountry"), {"value": jur})
            ET.SubElement(f, q("FRBRsubtype"), {"value": str(n.get("tipo_dispositivo") or "")})
            ET.SubElement(f, q("FRBRnumber"), {"value": str(n.get("numero") or num)})
        elif nivel == "FRBRExpression":
            ET.SubElement(f, q("FRBRlanguage"), {"language": idioma})
    refs = ET.SubElement(act[0], q("references"), {"source": "#iusgraph"})
    ET.SubElement(refs, q("TLCOrganization"), {"eId": "iusgraph", "href": "/ontology/organization/iusgraph", "showAs": "IusGraph"})
    ET.SubElement(refs, q("TLCOrganization"), {"eId": "autoridad", "href": f"/ontology/organization/{jur}/autoridad",
                                               "showAs": str(n.get("sector") or (pais.nombre if pais else jur))})
    pre = ET.SubElement(ET.SubElement(act, q("preface")), q("p"))
    ET.SubElement(pre, q("docTitle")).text = str(n.get("titulo") or norma_id)
    cuerpo = ET.SubElement(act, q("body"))
    for a in filas:
        slug = a["id"].split("/art/", 1)[1].split("@", 1)[0]
        art = ET.SubElement(cuerpo, q("article"), {"eId": f"art_{slug}"})
        numero = str(a.get("numero_articulo") or slug)
        ET.SubElement(art, q("num")).text = f"Artículo {numero}" if idioma == "spa" and re.match(r"\d", numero) else numero
        tit = str(a.get("titulo_articulo") or "")
        if tit and tit != f"Artículo {numero}":
            ET.SubElement(art, q("heading")).text = tit
        cont = ET.SubElement(ET.SubElement(art, q("paragraph"), {"eId": f"art_{slug}__para_1"}), q("content"))
        for p in _parrafos_md(str(a.get("contenido_md") or "")) or ["—"]:
            ET.SubElement(cont, q("p")).text = p
    ET.indent(raiz)
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(raiz, encoding="unicode") + "\n"


def _orden(a: dict[str, Any]) -> int:
    try:
        return int(json.loads(a.get("payload_json") or "{}").get("orden_documento") or 10**6)
    except (ValueError, TypeError):
        return 10**6


def _parrafos_md(md: str) -> list[str]:
    """Texto plano por párrafos, sin el rótulo repetido del artículo ni marcas de Markdown."""
    out = [limpiar(re.sub(r"(\*\*|__|^#+\s*|^>\s*)", "", p, flags=re.MULTILINE)) for p in re.split(r"\n\s*\n", md)]
    out = [p for p in out if p]
    if len(out) > 1 and re.match(r"^(art[íi]culo|article|section|disposici[óo]n)\b", out[0], re.IGNORECASE) and len(out[0]) < 220:
        out = out[1:]
    return out
