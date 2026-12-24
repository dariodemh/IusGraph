"""Tribunal de Justicia de la Unión Europea: sentencias, por su número CELEX, desde la Oficina de Publicaciones."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET

from ..base import limpiar
from . import FuenteNoDisponible, LectorJurisprudencia, Pagina, Resolucion, documentos_zip

_NOTAS = {"NOTE"}
_RENGLON = {"P", "NP", "NO.P", "TXT", "ITEM", "LIST", "ALINEA", "INTRO", "LINE", "BR"}  # empiezan renglón: no se pegan al texto de al lado
_COMILLAS = {"00AB": "«", "00BB": "»", "201C": "“", "201D": "”", "2018": "‘", "2019": "’"}


def _texto(e: ET.Element, guion: bool = False) -> str:
    """Texto de un elemento Formex. Las comillas vienen como etiquetas con su código."""
    if e.tag in _NOTAS:
        return ""
    t = _COMILLAS.get(str(e.get("CODE")), "") if e.tag in ("QUOT.START", "QUOT.END") else e.text or ""
    t += "".join(_texto(h, e.tag == "LIST" and e.get("TYPE") == "DASH") + (h.tail or "") for h in e)
    if e.tag == "ITEM" and guion:
        t = f"– {t.strip()}"
    return f" {t} " if e.tag in _RENGLON else t


class TribunalDeJusticia(LectorJurisprudencia):
    nombre = "ue_tribunal_justicia"
    pais = "ue"
    organo = "Tribunal de Justicia de la Unión Europea"
    codigo = "tjue"
    dominios = ("publications.europa.eu", "eur-lex.europa.eu")
    condiciones = "https://eur-lex.europa.eu/content/legal-notice/legal-notice.html"
    ejemplo = "62012CJ0131"

    def direcciones(self, numero: str) -> dict[str, Pagina]:
        if not re.fullmatch(r"6\d{4}C[JO]\d{4}", numero):
            raise ValueError(f"«{numero}» no es el CELEX de una sentencia: se escribe 62012CJ0131 (asunto C-131/12).")
        return {"sentencia.zip": Pagina(f"https://publications.europa.eu/resource/celex/{numero}", {"Accept": "application/zip;mtype=fmx4", "Accept-Language": "es"})}

    def enlace(self, numero: str) -> str:
        return f"https://eur-lex.europa.eu/legal-content/ES/TXT/?uri=CELEX:{numero}"

    def identificador(self, numero: str) -> str:
        return f"c-{int(numero[7:])}-{numero[3:5]}"

    def leer(self, numero: str, copias: dict[str, bytes]) -> Resolucion:
        raiz = next((r for d in documentos_zip(copias["sentencia.zip"]) if (r := ET.fromstring(d)).tag in ("JUDGMENT", "ORDER")), None)
        if raiz is None:
            raise FuenteNoDisponible(f"La Oficina de Publicaciones no trae el texto en español de {numero}.")
        asunto = limpiar(raiz.findtext(".//REF.CASE/NO.CASE")).replace("\u2011", "-")
        fecha = next((d.get("ISO") for t in raiz.findall("TITLE") for d in t.iter("DATE")), None) or next(d.get("ISO") for d in raiz.iter("DATE"))
        parte = raiz.find(".//JURISDICTION")
        if parte is None:
            raise ValueError(f"{numero}: no se encontró la parte que decide.")
        decision = []
        for e in parte:
            decision += [t for x in (e if e.tag == "LIST" else [e]) if (t := limpiar(_texto(x)))]
        partes = limpiar(_texto(raiz.findall(".//PAGE.HEADER/P")[1])) if len(raiz.findall(".//PAGE.HEADER/P")) > 1 else ""
        ecli = raiz.find(".//BIB.JUDGMENT/NO.ECLI")
        return Resolucion(expediente=asunto, fecha=f"{fecha[:4]}-{fecha[4:6]}-{fecha[6:8]}", decision=decision,
                          titulo=f"Sentencia del Tribunal de Justicia, asunto {asunto}" + (f", {partes}" if partes else ""),
                          temas=[t for k in raiz.findall("./INDEX/KEYWORD") if (t := limpiar(_texto(k)))], extra={"ecli": ecli.get("ECLI")} if ecli is not None else {})
