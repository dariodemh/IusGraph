"""Utilidades para ingesta, segmentación normativa y extracción de aristas (SPIJ / El Peruano)."""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path
from typing import Any

import yaml

# Mapeo entre nombres de dispositivos del SPIJ / El Peruano y tipos canónicos
SPIJ_TIPO_MAP: dict[str, tuple[str, str, int]] = {
    "CONSTITUCION": ("const", "CONSTITUCION", 1),
    "CONSTITUCION POLITICA": ("const", "CONSTITUCION", 1),
    "CONSTITUCION POLITICA DEL PERU": ("const", "CONSTITUCION", 1),
    "TRATADO DE DERECHOS HUMANOS": ("tdh", "TRATADO_DDHH", 1),
    "LEY": ("ley", "LEY", 2),
    "LEY ORGANICA": ("lo", "LEY_ORGANICA", 2),
    "DECRETO LEGISLATIVO": ("dl", "DECRETO_LEGISLATIVO", 2),
    "DECRETO LEY": ("dley", "DECRETO_LEY", 2),
    "DECRETO DE URGENCIA": ("du", "DECRETO_URGENCIA", 2),
    "ORDENANZA REGIONAL": ("or", "ORDENANZA_REGIONAL", 2),
    "ORDENANZA MUNICIPAL": ("om", "ORDENANZA_MUNICIPAL", 2),
    "DECRETO SUPREMO": ("ds", "DECRETO_SUPREMO", 3),
    "RESOLUCION SUPREMA": ("rs", "RESOLUCION_SUPREMA", 4),
    "RESOLUCION MINISTERIAL": ("rm", "RESOLUCION_MINISTERIAL", 5),
    "RESOLUCION SBS": ("rsbs", "RESOLUCION_SBS", 5),
    "RESOLUCION SMV": ("rsmv", "RESOLUCION_SMV", 5),
    "RESOLUCION DIRECTORAL": ("rd", "RESOLUCION_DIRECTORAL", 6),
    "DIRECTIVA": ("dir", "DIRECTIVA", 6),
}

ARTICULO_RE = re.compile(
    r"(?m)^(?:Art[íi]culo|ART[ÍI]CULO)\s+"
    r"((?:\d+(?:-[A-Za-z0-9]+)?(?:\s+(?:bis|ter|quater))?)|[IVXLCDM]+|[ÚU]nico)\s*"
    r"[°º.]?\s*[-–—.]?\s*(.*)$"
)

SECCION_DISP_RE = re.compile(
    r"(?im)^DISPOSICI(?:Ó|O)N(?:ES)?\s+COMPLEMENTARIAS?\s+"
    r"(FINALES?|TRANSITORIAS?|MODIFICATORIAS?|DEROGATORIAS?)\s*$"
)

ORDINAL_DISP_RE = re.compile(
    r"(?m)^(Primera|Segunda|Tercera|Cuarta|Quinta|Sexta|S[ée]ptima|Octava|Novena|"
    r"D[ée]cima(?:\s+(?:Primera|Segunda|Tercera|Cuarta|Quinta))?|[ÚU]nica|"
    r"PRIMERA|SEGUNDA|TERCERA|CUARTA|QUINTA|SEXTA|S[ÉE]PTIMA|OCTAVA|NOVENA|"
    r"D[ÉE]CIMA(?:\s+(?:PRIMERA|SEGUNDA|TERCERA|CUARTA|QUINTA))?|[ÚU]NICA)"
    r"\s*[°º.]?\s*[-–—.]\s*(.*)$"
)

CITA_NORMA_RE = re.compile(
    r"\b("
    r"Ley\s+Org[áa]nica|"
    r"Ley|"
    r"Decreto\s+Legislativo|"
    r"Decreto\s+Ley|"
    r"Decreto\s+de\s+Urgencia|"
    r"Decreto\s+Supremo|"
    r"Resoluci[óo]n\s+Suprema|"
    r"Resoluci[óo]n\s+Ministerial|"
    r"Resoluci[óo]n\s+SBS|"
    r"Resoluci[óo]n\s+SMV|"
    r"Resoluci[óo]n\s+Directoral"
    r")\s+N[°º.]?\s*(\d+(?:-\d+)*(?:-[A-Z0-9]+)*)\b",
    re.IGNORECASE,
)

CITA_CONST_RE = re.compile(
    r"\bConstituci[óo]n\s+Pol[íi]tica(?:\s+del\s+Per[úu])?(?:\s+de\s+1993)?\b",
    re.IGNORECASE,
)

DISP_TIPO_SLUG: dict[str, str] = {
    "FINAL": "dcf",
    "FINALES": "dcf",
    "TRANSITORIA": "dct",
    "TRANSITORIAS": "dct",
    "MODIFICATORIA": "dcm",
    "MODIFICATORIAS": "dcm",
    "DEROGATORIA": "dcd",
    "DEROGATORIAS": "dcd",
}


def _strip_accents(text: str) -> str:
    return "".join(
        ch for ch in unicodedata.normalize("NFD", text) if unicodedata.category(ch) != "Mn"
    )


def slugify(value: str) -> str:
    clean = _strip_accents(value.lower())
    clean = re.sub(r"[^a-z0-9]+", "-", clean).strip("-")
    return clean or "item"


def build_canonical_norm_id(tipo_spij: str, numero: str) -> str:
    normalized_type = re.sub(r"\s+", " ", _strip_accents(tipo_spij).upper().strip())
    slug, _, _ = SPIJ_TIPO_MAP.get(normalized_type, ("norma", "LEY", 2))
    clean_num = re.sub(r"[^0-9a-zA-Z\-]+", "-", numero.strip().lower()).strip("-")
    return f"pe/{slug}/{clean_num}"


def segmentar_articulos(texto_oficial: str) -> list[dict[str, str]]:
    """Divide texto normativo oficial en bloques por artículo (incluye Título Preliminar)."""
    seccion_match = SECCION_DISP_RE.search(texto_oficial)
    cuerpo_articulos = texto_oficial[: seccion_match.start()] if seccion_match else texto_oficial

    matches = list(ARTICULO_RE.finditer(cuerpo_articulos))
    articulos: list[dict[str, str]] = []
    for idx, m in enumerate(matches):
        start = m.start()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(cuerpo_articulos)
        numero = re.sub(r"\s+", " ", m.group(1).strip())
        articulos.append(
            {
                "numero_articulo": numero,
                "slug_articulo": slugify(numero),
                "titulo_articulo": m.group(2).strip().rstrip(".-"),
                "contenido": cuerpo_articulos[start:end].strip(),
                "clase_disposicion": "ARTICULO",
            }
        )
    return articulos


def segmentar_disposiciones_complementarias(texto_oficial: str) -> list[dict[str, str]]:
    """Segmenta Disposiciones Complementarias (Finales, Transitorias, Modificatorias, Derogatorias)."""
    sec_matches = list(SECCION_DISP_RE.finditer(texto_oficial))
    disposiciones: list[dict[str, str]] = []
    for s_idx, sec in enumerate(sec_matches):
        categoria_raw = _strip_accents(sec.group(1)).upper()
        prefix = DISP_TIPO_SLUG.get(categoria_raw, "dc")
        sec_start = sec.end()
        sec_end = sec_matches[s_idx + 1].start() if s_idx + 1 < len(sec_matches) else len(texto_oficial)
        bloque = texto_oficial[sec_start:sec_end]

        ord_matches = list(ORDINAL_DISP_RE.finditer(bloque))
        for o_idx, om in enumerate(ord_matches):
            o_start = om.start()
            o_end = ord_matches[o_idx + 1].start() if o_idx + 1 < len(ord_matches) else len(bloque)
            ordinal = re.sub(r"\s+", " ", om.group(1).strip())
            disposiciones.append(
                {
                    "numero_articulo": f"{prefix.upper()}-{o_idx + 1} ({ordinal})",
                    "slug_articulo": f"{prefix}-{slugify(ordinal)}",
                    "titulo_articulo": om.group(2).strip().rstrip(".-"),
                    "contenido": bloque[o_start:o_end].strip(),
                    "clase_disposicion": f"COMPLEMENTARIA_{categoria_raw}",
                }
            )
    return disposiciones


def segmentar_norma(texto_oficial: str) -> dict[str, list[dict[str, str]]]:
    """Devuelve tanto artículos principales como disposiciones complementarias."""
    return {
        "articulos": segmentar_articulos(texto_oficial),
        "disposiciones_complementarias": segmentar_disposiciones_complementarias(texto_oficial),
    }


def _inferir_tipo_arista(contexto: str) -> str:
    ctx = _strip_accents(contexto.lower())
    if re.search(r"\b(derog[a-z]+|deja(?:se)?\s+sin\s+efecto)\b", ctx):
        return "DEROGA_EXPRESAMENTE"
    if re.search(r"\b(modific[a-z]+|sustituy[a-z]+)\b", ctx):
        return "MODIFICA"
    if re.search(r"\b(incorpor[a-z]+|adicion[a-z]+)\b", ctx):
        return "INCORPORA"
    if re.search(r"\b(texto\s+unico\s+ordenado|sistematiz[a-z]+)\b", ctx):
        return "SISTEMATIZA_TUO"
    if re.search(r"\b(reglament[a-z]+)\b", ctx):
        return "REGLAMENTA"
    return "REMITE_A"


def _extract_sentence_context(texto: str, start: int, end: int) -> str:
    """Extrae el contexto de la misma oración/línea alrededor de una cita normativa."""
    left_nl = texto.rfind("\n", 0, start)
    left_dot = texto.rfind(". ", 0, start)
    ctx_start = max(left_nl + 1, left_dot + 2 if left_dot != -1 else 0, start - 120)

    right_nl = texto.find("\n", end)
    right_dot = texto.find(". ", end)
    candidates = [c for c in (right_nl, right_dot) if c != -1]
    ctx_end = min(candidates) if candidates else min(len(texto), end + 120)
    return re.sub(r"\s+", " ", texto[ctx_start:ctx_end]).strip()


def extraer_citas_preliminares(texto: str) -> list[dict[str, Any]]:
    """Extrae remisiones normativas explícitas con confianza `parser` y tipo de arista sugerido."""
    hallazgos: list[dict[str, Any]] = []
    vistos: set[tuple[str, str]] = set()

    for match in CITA_NORMA_RE.finditer(texto):
        tipo = re.sub(r"\s+", " ", _strip_accents(match.group(1)).upper())
        numero = match.group(2)
        destino = build_canonical_norm_id(tipo, numero)
        contexto = _extract_sentence_context(texto, match.start(), match.end())
        tipo_arista = _inferir_tipo_arista(contexto)
        key = (destino, tipo_arista)
        if key in vistos:
            continue
        vistos.add(key)
        hallazgos.append(
            {
                "tipo_mencionado": tipo,
                "numero": numero,
                "destino_sugerido": destino,
                "tipo_arista_sugerido": tipo_arista,
                "extracto": contexto,
                "nivel_confianza": "parser",
            }
        )

    if CITA_CONST_RE.search(texto):
        m = CITA_CONST_RE.search(texto)
        assert m is not None
        contexto = _extract_sentence_context(texto, m.start(), m.end())
        key = ("pe/const/1993", "REMITE_A")
        if key not in vistos:
            hallazgos.append(
                {
                    "tipo_mencionado": "CONSTITUCION",
                    "numero": "1993",
                    "destino_sugerido": "pe/const/1993",
                    "tipo_arista_sugerido": "REMITE_A",
                    "extracto": contexto,
                    "nivel_confianza": "parser",
                }
            )

    return hallazgos


def extraer_aristas_preliminares(
    origen_id: str,
    texto: str,
    nodos_existentes: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Convierte citas extraídas en registros de aristas compatibles con `aristas_lote`."""
    aristas: list[dict[str, Any]] = []
    origen_slug = slugify(origen_id)
    for cita in extraer_citas_preliminares(texto):
        destino = cita["destino_sugerido"]
        if destino == origen_id:
            continue
        if nodos_existentes is not None and destino not in nodos_existentes:
            continue
        tipo_arista = cita["tipo_arista_sugerido"]
        dest_slug = slugify(destino)
        aristas.append(
            {
                "id": f"arista/{origen_slug}-{slugify(tipo_arista)}-{dest_slug}",
                "origen_id": origen_id,
                "destino_id": destino,
                "tipo": tipo_arista,
                "nivel_confianza": "parser",
                "justificacion": f"Detectado automáticamente por parser: \"{cita['extracto']}\"",
            }
        )
    return aristas


def _dump_frontmatter(meta: dict[str, Any], body: str) -> str:
    yaml_str = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True).strip()
    return f"---\n{yaml_str}\n---\n\n{body.strip()}\n"


def write_norma_bundle_to_vault(
    vault_dir: Path,
    norma_meta: dict[str, Any],
    texto_oficial: str,
    nodos_existentes: set[str] | None = None,
) -> dict[str, Any]:
    """Escribe una norma, sus artículos/disposiciones segmentados y aristas `parser` en `vault/`."""
    tipo_raw = str(norma_meta.get("tipo_dispositivo", "LEY"))
    numero = str(norma_meta["numero"])
    norma_id = norma_meta.get("id") or build_canonical_norm_id(tipo_raw, numero)
    vigente_desde = str(norma_meta["vigente_desde"])
    materias = list(norma_meta.get("materias", []))

    folder_name = norma_id.replace("/", "-")
    norma_dir = vault_dir / "normas" / folder_name
    norma_dir.mkdir(parents=True, exist_ok=True)

    meta_out = {
        "entity_type": "norma",
        "id": norma_id,
        "titulo": norma_meta["titulo"],
        "tipo_dispositivo": tipo_raw,
        "numero": numero,
        "rango_jerarquico": int(norma_meta["rango_jerarquico"]),
        "ambito_competencial": norma_meta.get("ambito_competencial", "NACIONAL"),
        "sector": norma_meta.get("sector", ""),
        "fecha_publicacion": str(norma_meta.get("fecha_publicacion", vigente_desde)),
        "vigente_desde": vigente_desde,
        "vigente_hasta": norma_meta.get("vigente_hasta"),
        "estado": norma_meta.get("estado", "VIGENTE"),
        "id_spij": norma_meta.get("id_spij"),
        "materias": materias,
    }
    resumen = norma_meta.get("resumen") or f"# {norma_meta['titulo']}\n\nTexto oficial importado."
    (norma_dir / "norma.md").write_text(_dump_frontmatter(meta_out, resumen), encoding="utf-8")

    segmentado = segmentar_norma(texto_oficial)
    bloques = segmentado["articulos"] + segmentado["disposiciones_complementarias"]

    written_articles: list[str] = []
    aristas_extraidas: list[dict[str, Any]] = []
    for blk in bloques:
        art_slug = blk["slug_articulo"]
        art_id = f"{norma_id}/art/{art_slug}@{vigente_desde}"
        art_meta = {
            "entity_type": "articulo",
            "id": art_id,
            "norma_id": norma_id,
            "numero_articulo": blk["numero_articulo"],
            "titulo_articulo": blk["titulo_articulo"] or f"Artículo {blk['numero_articulo']}",
            "vigente_desde": vigente_desde,
            "vigente_hasta": norma_meta.get("vigente_hasta"),
            "estado": norma_meta.get("estado", "VIGENTE"),
            "materias": materias,
        }
        (norma_dir / f"art-{art_slug}.md").write_text(
            _dump_frontmatter(art_meta, blk["contenido"]), encoding="utf-8"
        )
        written_articles.append(art_id)
        aristas_extraidas.extend(
            extraer_aristas_preliminares(art_id, blk["contenido"], nodos_existentes=nodos_existentes)
        )

    aristas_file = None
    if aristas_extraidas:
        # Deduplicar por id
        unique_aristas = list({a["id"]: a for a in aristas_extraidas}.values())
        aristas_dir = vault_dir / "aristas"
        aristas_dir.mkdir(parents=True, exist_ok=True)
        aristas_file = aristas_dir / f"auto-{folder_name}.md"
        aristas_meta = {"entity_type": "aristas_lote", "aristas": unique_aristas}
        aristas_file.write_text(
            _dump_frontmatter(
                aristas_meta,
                f"# Aristas preliminares extraídas por parser para `{norma_id}`\n\nRequieren revisión humana para promover `nivel_confianza` a `verificado_humano`.",
            ),
            encoding="utf-8",
        )

    return {
        "norma_id": norma_id,
        "articulos_creados": len(written_articles),
        "aristas_extraidas": len(aristas_extraidas),
        "aristas_file": str(aristas_file) if aristas_file else None,
    }
