"""Extracción determinista de definiciones y alias normativos ("en adelante, la Ley").

Las definiciones NO se materializan como aristas (un término como "entidad" aparece en cientos de artículos):
se guardan en la tabla `definiciones` y se cruzan con el texto del artículo en el momento de la consulta.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from typing import Any

from ..models import linaje_de, separar_notas_editoriales

TITULO_DEFINICIONES_RE = re.compile(r"definici|glosario|t[ée]rminos|abreviatura|acr[óo]nimo", re.IGNORECASE)
INTRO_DEFINICIONES_RE = re.compile(
    r"se\s+entiende\s+por|ent[ié]ndase\s+por|se\s+entender[áa]\s+por|se\s+consideran?\s+las\s+siguientes\s+definiciones|"
    r"para\s+(?:los\s+)?efectos\s+de(?:l|\s+la)\s+presente[^:\n]{0,80}:",
    re.IGNORECASE,
)
ITEM_DEFINICION_RE = re.compile(
    r"^[ \t]*(?:\d+(?:\.\d+)*[.)\-]?|[a-zñ]\)|[-•*])?[ \t]*"
    r"(?P<term>[A-ZÁÉÍÓÚÑ][\wÁÉÍÓÚÑáéíóúñ ,/()'\-]{1,70}?)[ \t]*(?::|\.-|[ \t][-–—][ \t])[ \t]*(?P<def>\S.{3,})$",
    re.MULTILINE,
)
# Formato peruano frecuente: "4. Datos personales. Toda información sobre …" (término y definición separados por punto)
ITEM_DEFINICION_PUNTO_RE = re.compile(
    r"^[ \t]*(?:\d+(?:\.\d+)*[.)]|[a-zñ]\))[ \t]+"
    r"(?P<term>[A-ZÁÉÍÓÚÑ][\wÁÉÍÓÚÑáéíóúñ ,/()'\-]{1,70}?)[ \t]*\.[ \t]+(?P<def>[A-ZÁÉÍÓÚÑ].{3,})$",
    re.MULTILINE,
)
ALIAS_RE = re.compile(
    r"\(\s*en\s+adelante,?\s+(?:la|el|los|las)?\s*[\"“'«]?(?P<alias>[^\"”'»)]{2,40}?)[\"”'»]?\s*\)",
    re.IGNORECASE,
)


# "Octava Disposición Complementaria Final.- Información sensible" es el rótulo de la disposición, no un término.
_ES_ENCABEZADO_RE = re.compile(
    r"^(?:(?:primer[oa]?|segund[oa]|tercer[oa]?|cuart[oa]|quint[oa]|sext[oa]|s[ée]ptim[oa]|octav[oa]|noven[oa]|"
    r"d[ée]cim[oa](?:\s+\w+)?|[úu]nic[oa])\s+disposici[óo]n|disposici[óo]n\s+(?:complementaria|final|transitoria)|"
    r"(?:t[íi]tulo|cap[íi]tulo|secci[óo]n|libro)\s+[IVXLC\d]+\b)",
    re.IGNORECASE,
)
# "Los accionistas, socios, directores, administradores y miembros del" (término cortado por el salto de línea)
_FINAL_TRUNCO_RE = re.compile(r"(?:\s(?:del?|la|las|los|el|y|o|en|con|por|para|que|a|al)|,)\s*$", re.IGNORECASE)


def normalizar_termino(term: str) -> str:
    t = "".join(c for c in unicodedata.normalize("NFD", term.lower()) if unicodedata.category(c) != "Mn")
    t = re.sub(r"^(?:la|el|los|las)\s+", "", t.strip())
    return re.sub(r"\s+", " ", t)


def _variantes(term_norm: str) -> list[str]:
    vs = {term_norm}
    if not term_norm.endswith("s"):
        vs.add(term_norm + ("es" if term_norm[-1:] in "rldnz" else "s"))
    return sorted(vs)


def _resolver_cita_norma(texto: str, jurisdiccion: str) -> str | None:
    from ..spij_ingest import CITA_NORMA_RE, build_canonical_norm_id

    matches = list(CITA_NORMA_RE.finditer(texto))
    if not matches or jurisdiccion != "pe":
        return None
    m = matches[-1]
    return build_canonical_norm_id(m.group(1), m.group(2))


def extraer_definiciones(articulo: dict[str, Any]) -> list[dict[str, Any]]:
    texto, _ = separar_notas_editoriales(articulo.get("contenido_md") or "")
    titulo = str(articulo.get("titulo_articulo") or "")
    jurisdiccion = str(articulo.get("jurisdiccion") or str(articulo.get("id", "pe")).split("/", 1)[0])
    out: list[dict[str, Any]] = []

    def _add(term: str, fragmento: str | None, es_alias: bool, destino: str | None, regla: str, contexto: str = "") -> None:
        tn = normalizar_termino(term)
        if not tn or len(tn) < 2 or tn.startswith(("articulo", "art.")) or len(tn.split()) > 8:
            return
        key = f"{articulo['id']}|{tn}"
        out.append(
            {
                "id": "def/" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:10],
                "articulo_id": articulo["id"],
                "norma_id": articulo.get("norma_id"),
                "linaje_id": linaje_de(articulo),
                "termino": term.strip(),
                "termino_normalizado": tn,
                "variantes": _variantes(tn),
                "fragmento": fragmento,
                "ambito": "capitulo" if re.search(r"presente\s+cap[íi]tulo", texto, re.I) else "norma",
                "es_alias_normativo": es_alias,
                "alias_destino_id": destino,
                "nivel_confianza": "parser",
                "regla_parser": regla,
                # Solo para resolver alias a normas en `extraer_relaciones` (no se persiste en la tabla)
                "contexto_alias": contexto,
            }
        )

    # 1) Alias "(en adelante, la Ley)" en cualquier artículo
    for m in ALIAS_RE.finditer(texto):
        destino = _resolver_cita_norma(texto[max(0, m.start() - 200) : m.start()], jurisdiccion)
        _add(m.group("alias"), None, destino is not None, destino, "R-ALIAS", texto[max(0, m.start() - 200) : m.start()])

    # 2) Artículos de definiciones / glosario
    if TITULO_DEFINICIONES_RE.search(titulo) or INTRO_DEFINICIONES_RE.search(texto):
        vistos: set[int] = set()
        coincidencias = list(ITEM_DEFINICION_RE.finditer(texto))
        vistos = {m.start() for m in coincidencias}
        coincidencias += [m for m in ITEM_DEFINICION_PUNTO_RE.finditer(texto) if m.start() not in vistos]
        for m in coincidencias:
            term, definicion = m.group("term").strip(), m.group("def").strip()
            if re.match(r"(?i)art[íi]culo\b", term) or _ES_ENCABEZADO_RE.match(term) or _FINAL_TRUNCO_RE.search(term):
                continue  # encabezado del propio artículo/disposición o frase cortada, no un término definido
            destino = None
            if re.match(r"(?i)(?:ley|decreto|reglamento|resoluci[óo]n|c[óo]digo|tuo|texto)", definicion):
                destino = _resolver_cita_norma(definicion[:160], jurisdiccion)
            num = re.match(r"^\s*(\d+(?:\.\d+)*|[a-zñ]\))", m.group(0))
            _add(term, num.group(1) if num else None, destino is not None, destino, "R-DEF", definicion[:200])
    # deduplicar por id
    return list({d["id"]: d for d in out}.values())
