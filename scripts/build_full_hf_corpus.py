#!/usr/bin/env python3
"""Construye `corpus_full/` (ignorado por Git) con los artículos COMPLETOS del SPIJ + núcleo curado de `vault/`,
valida integridad, compila a `dist/` (Parquet + SQLite FTS5) y deja listo para publicar en Hugging Face Hub.
"""

from __future__ import annotations

import asyncio
import json
import re
import shutil
import sys
from datetime import date
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from lexgraph_pe.compiler import compile_vault  # noqa: E402
from lexgraph_pe.spij_ingest import ARTICULO_RE, slugify  # noqa: E402
from lexgraph_pe.validator import validate_vault  # noqa: E402


def segmentar_todos_articulos_spij(texto_limpio: str) -> list[dict[str, str]]:
    """Segmenta todos los artículos de un texto SPIJ completo (incluso con índice inicial o DS aprobatorio + anexo)."""
    matches = list(ARTICULO_RE.finditer(texto_limpio))
    out: list[dict[str, str]] = []
    for idx, m in enumerate(matches):
        start = m.start()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(texto_limpio)
        body = texto_limpio[start:end].strip()
        # Ignorar líneas de índice (tienen menos de 45 chars o solo encabezado sin cuerpo)
        if "\n" not in body and len(body) < 80:
            continue
        numero = re.sub(r"\s+", " ", m.group(1).strip())
        out.append(
            {
                "numero_articulo": numero,
                "slug_articulo": slugify(numero),
                "titulo_articulo": m.group(2).strip().rstrip(".-"),
                "contenido": body,
            }
        )
    return out

SPIJ_SERVER = Path(r"C:\Users\D\Documents\GitHub\spijmcp\src\server.js")
CACHE_DIR = ROOT / "corpus_full" / "_spij_cache"
CORPUS_DIR = ROOT / "corpus_full" / "vault"
AUDIT_DATE = date.today().isoformat()

# Normas peruanas cuyo texto completo se segmenta determinísticamente desde SPIJ
FULL_PE_NORMS = [
    ("pe-const-1993", "pe/const/1993", "H682678", "1993-12-31", ["materia/constitucional", "materia/constitucional/regimen-economico"]),
    ("pe-ds-006-2026-jus", "pe/ds/006-2026-jus", "H1437910", "2026-05-01", ["materia/administrativo", "materia/administrativo/procedimiento-sancionador"]),
    ("pe-ds-020-2023-ef", "pe/ds/020-2023-ef", "H1340226", "2023-02-11", ["materia/mercado-valores", "materia/mercado-valores/transparencia"]),
    ("pe-ley-26702", "pe/ley/26702", "H773064", "1996-12-10", ["materia/financiero/sistema-financiero"]),
    ("pe-ley-29571", "pe/ley/29571", "H682697", "2010-10-02", ["materia/consumidor"]),
    ("pe-ley-28587", "pe/ley/28587", "H896572", "2005-07-22", ["materia/consumidor/financiero", "materia/financiero/sistema-financiero"]),
    ("pe-ley-26887", "pe/ley/26887", "H777285", "1998-01-01", ["materia/societario"]),
    ("pe-ley-29733", "pe/ley/29733", "H1034642", "2011-07-04", ["materia/datos-personales"]),
    ("pe-ds-016-2024-jus", "pe/ds/016-2024-jus", "H1390746", "2025-03-30", ["materia/datos-personales"]),
    ("pe-res-sbs-789-2018", "pe/res-sbs/789-2018", "H1201862", "2018-03-04", ["materia/financiero/lavado-activos"]),
]


def clean_official_text(txt: str) -> str:
    txt = re.sub(r"\(\*\)\s*NOTA\s+SPIJ[^\n]*", "", txt, flags=re.IGNORECASE)
    txt = re.sub(r"\[H\d+\]", "", txt)
    txt = txt.replace("\u00a0", " ")
    # Normaliza sangría inicial de SPIJ para que `segmentar_articulos` detecte todos los encabezados
    txt = re.sub(r"(?m)^[ \t]+", "", txt)
    txt = re.sub(r"\n{3,}", "\n\n", txt)
    return txt.strip()


async def fetch_spij_full_text(spij_id: str) -> str:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_file = CACHE_DIR / f"{spij_id}.txt"
    if cache_file.exists() and cache_file.stat().st_size > 1000:
        return cache_file.read_text(encoding="utf-8")

    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    params = StdioServerParameters(command="node", args=[str(SPIJ_SERVER)])
    chunks: list[str] = []
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            desde = 0
            total = None
            while total is None or desde < total:
                res = await session.call_tool(
                    "obtener_documento",
                    {"id": spij_id, "desde": desde, "max_caracteres": 100000},
                )
                payload = json.loads(res.content[0].text)
                chunk = payload.get("texto") or ""
                chunks.append(chunk)
                total = int(payload.get("total_caracteres") or len(chunk))
                if not chunk:
                    break
                desde += len(chunk)
                if desde >= total:
                    break
    full_text = "".join(chunks)
    cache_file.write_text(full_text, encoding="utf-8")
    return full_text


async def main() -> None:
    # 1. Copiar núcleo curado de `vault/` a `corpus_full/vault/`
    if CORPUS_DIR.exists():
        shutil.rmtree(CORPUS_DIR)
    shutil.copytree(ROOT / "vault", CORPUS_DIR)

    # 2. Anotar `fecha_auditoria_fuente` en todas las normas de `corpus_full/vault/normas/*/norma.md`
    for norma_md in (CORPUS_DIR / "normas").glob("*/norma.md"):
        raw = norma_md.read_text(encoding="utf-8")
        if raw.startswith("---"):
            parts = raw.split("---", 2)
            fm = yaml.safe_load(parts[1]) or {}
            fm.setdefault("fecha_auditoria_fuente", AUDIT_DATE)
            header = yaml.safe_dump(fm, sort_keys=False, allow_unicode=True).strip()
            norma_md.write_text(f"---\n{header}\n---\n{parts[2]}", encoding="utf-8")

    # 3. Descargar (o usar caché) y segmentar todos los artículos de las 10 normas peruanas
    total_added = 0
    for folder, norma_id, spij_id, v_desde, materias in FULL_PE_NORMS:
        print(f"Procesando {norma_id} ({spij_id})...", flush=True)
        raw_text = await fetch_spij_full_text(spij_id)
        cleaned = clean_official_text(raw_text)
        articulos = segmentar_todos_articulos_spij(cleaned)

        norm_dir = CORPUS_DIR / "normas" / folder
        # Recolectar IDs ya curados en `vault/` para no pisar versiones bitemporales auditadas manualmente
        existing_ids: set[str] = set()
        for md in norm_dir.glob("*.md"):
            if md.name == "norma.md":
                continue
            txt = md.read_text(encoding="utf-8")
            if txt.startswith("---"):
                fm = yaml.safe_load(txt.split("---", 2)[1]) or {}
                if fm.get("id"):
                    existing_ids.add(fm["id"])

        added_here = 0
        seen_slugs: set[str] = set()
        for art in articulos:
            slug = art["slug_articulo"]
            if not slug or len(art["contenido"]) < 25:
                continue
            # Evitar colisiones cuando una norma incluye un DS aprobatorio (Art. 1..4) y luego el Reglamento (Art. 1..N)
            unique_slug = slug
            suffix = 2
            while unique_slug in seen_slugs:
                unique_slug = f"{slug}-r{suffix}"
                suffix += 1
            seen_slugs.add(unique_slug)

            aid = f"{norma_id}/art/{unique_slug}@{v_desde}"
            if aid in existing_ids:
                continue
            # También respetar si ya existe un artículo curado con el mismo número en la carpeta
            if any(eid.startswith(f"{norma_id}/art/{unique_slug}@") for eid in existing_ids):
                continue

            fname = f"full-art-{unique_slug}.md"
            fm = {
                "entity_type": "articulo",
                "id": aid,
                "jurisdiccion": "pe",
                "norma_id": norma_id,
                "numero_articulo": str(art["numero_articulo"]),
                "titulo_articulo": art["titulo_articulo"] or f"Artículo {art['numero_articulo']}",
                "vigente_desde": v_desde,
                "vigente_hasta": None,
                "estado": "VIGENTE",
                "materias": materias,
            }
            header = yaml.safe_dump(fm, sort_keys=False, allow_unicode=True).strip()
            (norm_dir / fname).write_text(f"---\n{header}\n---\n\n{art['contenido']}\n", encoding="utf-8")
            existing_ids.add(aid)
            added_here += 1
        total_added += added_here
        print(f"  -> {len(articulos)} detectados, +{added_here} artículos nuevos agregados.", flush=True)

    print(f"\nTotal artículos nuevos agregados: {total_added}", flush=True)
    errors = validate_vault(CORPUS_DIR)
    if errors:
        print(f"[ERROR] {len(errors)} errores de validación:", file=sys.stderr)
        for e in errors[:20]:
            print("  -", e, file=sys.stderr)
        raise SystemExit(1)

    counts = compile_vault(CORPUS_DIR, ROOT / "dist")
    print("Compilación completa exitosa en dist/:", json.dumps(counts, ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
