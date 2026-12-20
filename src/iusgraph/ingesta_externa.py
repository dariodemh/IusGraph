"""Ingesta determinista local de normas de Colombia (Secretaría del Senado) y Chile (BCN LeyChile).

Escribe `norma.md` y `art-<slug>-<fecha>.md` directamente en `vault/normas/<carpeta>/` (o `corpus_full/vault/...`)
sin pasar el articulado por tokens de LLM ni truncar textos.
"""

from __future__ import annotations

import json
import os
import re
from datetime import date
from pathlib import Path
from typing import Any

import yaml

from . import fuentes_vivo


def _resolver_bcn_api_key(explicit: str | None = None) -> str | None:
    if explicit and explicit.strip():
        return explicit.strip()
    env_k = os.environ.get(fuentes_vivo.BCN_ENV, "").strip()
    if env_k:
        return env_k
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    candidatos = []
    if local_app:
        candidatos.extend([
            Path(local_app) / "IusGraph" / "desktop_config.json",
            Path(local_app) / "com.dariomorales.iusgraph" / "desktop_config.json",
        ])
    candidatos.append(Path.home() / ".iusgraph" / "desktop_config.json")
    for cfg in candidatos:
        if cfg.exists():
            try:
                data = json.loads(cfg.read_text(encoding="utf-8"))
                k = str(data.get("bcn_api_key") or "").strip()
                if k:
                    return k
            except Exception:
                pass
    return None
from .consolidacion import slug_numero
from .models import CANONICAL_ID_PATTERNS, get_piramide_for_jurisdiccion, parse_iso_date
from .spij_ingest import slugify

_TIPO_DISPOSITIVO_CL: dict[str, str] = {
    "ley": "LEY",
    "ley organica constitucional": "LEY_ORGANICA_CONSTITUCIONAL",
    "decreto ley": "DECRETO_LEY",
    "decreto con fuerza de ley": "DECRETO_CON_FUERZA_DE_LEY",
    "decreto": "DECRETO_SUPREMO",
    "decreto supremo": "DECRETO_SUPREMO",
    "constitucion": "CONSTITUCION",
    "norma de caracter general": "NORMA_CARACTER_GENERAL",
    "circular": "CIRCULAR",
}

_TIPO_DISPOSITIVO_CO: dict[str, str] = {
    "ley": "LEY",
    "ley estatutaria": "LEY_ESTATUTARIA",
    "ley organica": "LEY_ORGANICA",
    "ley marco": "LEY_MARCO",
    "decreto": "DECRETO",
    "decreto ley": "DECRETO_LEY",
    "decreto legislativo": "DECRETO_LEGISLATIVO",
    "decreto unico": "DECRETO_UNICO",
    "acto legislativo": "ACTO_LEGISLATIVO",
    "constitucion": "CONSTITUCION",
}


def _iso_o_none(val: Any) -> str | None:
    if not val:
        return None
    s = str(val).strip()[:10]
    try:
        return parse_iso_date(s).isoformat()
    except ValueError:
        return None


def _dump_md(meta: dict[str, Any], body: str) -> str:
    fm = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True).strip()
    return f"---\n{fm}\n---\n\n{body.strip()}\n"


def _inferir_tipo_dispositivo(pais: str, tipo_raw: str | None, norma_id: str) -> str:
    p = pais.lower()[:2]
    mapa = _TIPO_DISPOSITIVO_CL if p == "cl" else _TIPO_DISPOSITIVO_CO
    if tipo_raw:
        k = fuentes_vivo._sin_tildes(tipo_raw)
        if k in mapa:
            return mapa[k]
        up = re.sub(r"[^A-Z0-9]+", "_", k.upper()).strip("_")
        if up in get_piramide_for_jurisdiccion(p):
            return up
    seg = norma_id.split("/")[1] if norma_id.count("/") >= 2 else "ley"
    por_seg = {
        "ley": "LEY",
        "dl": "DECRETO_LEY",
        "dfl": "DECRETO_CON_FUERZA_DE_LEY" if p == "cl" else "DECRETO_LEY",
        "ds": "DECRETO_SUPREMO",
        "decreto": "DECRETO" if p == "co" else "DECRETO_SUPREMO",
        "const": "CONSTITUCION",
        "ncg": "NORMA_CARACTER_GENERAL",
        "circular": "CIRCULAR",
        "acto-legislativo": "ACTO_LEGISLATIVO",
    }
    return por_seg.get(seg, "LEY")


def _slug_articulo_seguro(numero: str, orden: int, usados: set[str]) -> str:
    base = slug_numero(numero or f"art-{orden}")
    base = re.sub(r"[^a-z0-9\-]+", "-", base.lower()).strip("-")
    if not base:
        base = f"item-{orden}"
    cand = base
    n = 2
    while cand in usados:
        cand = f"{base}-p{n}"
        n += 1
    usados.add(cand)
    return cand


def ingestar_norma_externa(
    vault_dir: Path,
    *,
    pais: str,
    materias: list[str],
    norma_id: str | None = None,
    titulo: str | None = None,
    nombre_corto: str | None = None,
    tipo_dispositivo: str | None = None,
    vigente_desde: str | None = None,
    fecha_publicacion: str | None = None,
    sector: str | None = None,
    resumen_md: str | None = None,
    id_norma: str | int | None = None,
    tipo: str | None = None,
    numero: str | int | None = None,
    anio: int | None = None,
    nombre: str | None = None,
    fecha: str | None = None,
    bcn_api_key: str | None = None,
    incluir_derogados: bool = False,
    limpiar_carpeta: bool = True,
) -> dict[str, Any]:
    """Descarga una norma completa desde BCN LeyChile (`cl`) o Secretaría del Senado (`co`) y la escribe en `vault_dir`."""
    p = fuentes_vivo._sin_tildes(pais)[:2]
    if p not in {"co", "cl"}:
        raise ValueError(f"País no soportado para ingesta externa: {pais!r} (usa 'co' o 'cl').")

    bcn_key = _resolver_bcn_api_key(bcn_api_key) if p == "cl" else bcn_api_key
    datos = fuentes_vivo.obtener_norma_externa(
        p,
        tipo=tipo,
        numero=numero,
        anio=anio,
        nombre=nombre,
        id_norma=id_norma,
        fecha=fecha,
        incluir_texto=True,
        bcn_api_key=bcn_key,
    )
    if datos.get("encontrada") is False or datos.get("disponible") is False or datos.get("error"):
        raise RuntimeError(str(datos.get("error") or datos.get("motivo") or datos.get("nota") or datos))

    arts_raw = list(datos.get("articulos") or [])
    if not arts_raw:
        raise RuntimeError(f"La fuente oficial no devolvió artículos para {norma_id or id_norma or nombre or numero}.")

    nid = (norma_id or datos.get("norma_id_sugerido") or "").strip().lower()
    if not CANONICAL_ID_PATTERNS["norma"].match(nid):
        raise ValueError(f"norma_id inválido '{nid}' (sugerido por fuente: {datos.get('norma_id_sugerido')!r}).")

    tipo_disp = tipo_dispositivo or _inferir_tipo_dispositivo(p, datos.get("tipo") or tipo, nid)
    piramide = get_piramide_for_jurisdiccion(p)
    if tipo_disp not in piramide:
        raise ValueError(f"tipo_dispositivo '{tipo_disp}' inválido para '{p}'. Válidos: {sorted(piramide)}.")
    rango = int(piramide[tipo_disp])

    version_a = _iso_o_none(datos.get("version_a"))
    hoy = date.today().isoformat()
    v_norma = _iso_o_none(vigente_desde) or _iso_o_none(fecha_publicacion) or (f"{int(anio)}-01-01" if anio else None) or version_a or hoy
    f_pub = _iso_o_none(fecha_publicacion) or v_norma

    titulo_eff = (titulo or datos.get("titulo") or datos.get("titulo_pagina") or nid).strip()
    num_eff = str(numero or datos.get("numero") or nid.rsplit("/", 1)[-1]).strip()
    if p == "co" and anio and f"-{anio}" not in num_eff:
        num_eff = f"{num_eff}-{anio}"

    folder = vault_dir / "normas" / slugify(nid)
    folder.mkdir(parents=True, exist_ok=True)
    if limpiar_carpeta:
        for viejo in folder.glob("art-*.md"):
            viejo.unlink(missing_ok=True)

    norma_meta: dict[str, Any] = {
        "entity_type": "norma",
        "id": nid,
        "jurisdiccion": p,
        "titulo": titulo_eff,
        "nombre_corto": (nombre_corto or titulo_eff[:110]).strip(),
        "tipo_dispositivo": tipo_disp,
        "numero": num_eff,
        "rango_jerarquico": rango,
        "ambito_competencial": "NACIONAL",
        "sector": (sector or ("Congreso de la República de Colombia" if p == "co" else "Congreso Nacional de Chile")).strip(),
        "fecha_publicacion": f_pub,
        "vigente_desde": v_norma,
        "vigente_hasta": None,
        "estado": "DEROGADA" if datos.get("norma_derogada") else "VIGENTE",
        "fuente_oficial": datos.get("fuente_oficial") or "",
        "fecha_ultima_modificacion": version_a or v_norma,
        "nota_vigencia": (
            f"Texto consolidado oficial ({datos.get('fuente')}) al {version_a or hoy}. "
            "Ingestado automáticamente por iusgraph ingest-externa."
        ),
        "materias": list(materias),
        "fecha_auditoria_fuente": hoy,
    }
    if p == "cl" and datos.get("id_norma"):
        norma_meta["id_bcn"] = str(datos["id_norma"])

    cuerpo_norma = resumen_md.strip() if resumen_md else f"# {titulo_eff}\n\nTexto consolidado oficial obtenido de {datos.get('fuente')} ({datos.get('fuente_oficial')})."
    (folder / "norma.md").write_text(_dump_md(norma_meta, cuerpo_norma), encoding="utf-8")

    usados: set[str] = set()
    escritos = 0
    omitidos_derogados = 0
    omitidos_vacios = 0

    for idx_ord, a in enumerate(arts_raw, 1):
        estado = str(a.get("estado") or "VIGENTE").upper()
        if estado == "DEROGADO" and not incluir_derogados:
            omitidos_derogados += 1
            continue
        texto = str(a.get("texto") or "").strip()
        if not texto:
            omitidos_vacios += 1
            continue

        num_art = str(a.get("numero") or idx_ord).strip()
        slug = _slug_articulo_seguro(num_art, idx_ord, usados)
        v_art = _iso_o_none(a.get("version_desde")) or version_a or v_norma
        aid = f"{nid}/art/{slug}@{v_art}"
        if not CANONICAL_ID_PATTERNS["articulo"].match(aid):
            slug = _slug_articulo_seguro(f"art-{idx_ord}", idx_ord, usados)
            aid = f"{nid}/art/{slug}@{v_art}"

        tit_raw = str(a.get("titulo") or "").strip()
        tit_art = tit_raw if tit_raw else f"Artículo {num_art}"
        encabezado = f"Artículo {num_art}" + (f".- {tit_raw}" if tit_raw and not tit_raw.lower().startswith("art") else "")

        art_meta: dict[str, Any] = {
            "entity_type": "articulo",
            "id": aid,
            "jurisdiccion": p,
            "norma_id": nid,
            "numero_articulo": num_art,
            "titulo_articulo": tit_art,
            "vigente_desde": v_art,
            "vigente_hasta": None,
            "estado": estado,
            "materias": list(materias),
            "consolidacion": "bcn-automatica" if p == "cl" else "senado-automatica",
            "orden_documento": idx_ord,
        }
        if a.get("id_parte_bcn"):
            art_meta["id_parte_bcn"] = str(a["id_parte_bcn"])
        if a.get("notas_vigencia"):
            art_meta["notas_fuente"] = list(a["notas_vigencia"])

        cuerpo_art = f"{encabezado}\n\n{texto}"
        fname = f"art-{slug}-{v_art}.md"
        (folder / fname).write_text(_dump_md(art_meta, cuerpo_art), encoding="utf-8")
        escritos += 1

    return {
        "ok": True,
        "norma_id": nid,
        "pais": p,
        "carpeta": str(folder),
        "titulo": titulo_eff,
        "fuente_oficial": datos.get("fuente_oficial"),
        "version_a": version_a,
        "articulos_escritos": escritos,
        "omitidos_derogados": omitidos_derogados,
        "omitidos_vacios": omitidos_vacios,
    }
