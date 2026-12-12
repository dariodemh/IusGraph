"""Motor de propuestas de agentes (staging validado en `proposals/` para revisión humana / PR)."""

from __future__ import annotations

import json
import re
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

from .models import (
    CANONICAL_ID_PATTERNS,
    CRITERIOS_ANTINOMIA,
    ESTADOS_ANTINOMIA,
    JURISDICCIONES_VALIDAS,
    TIPOS_ANTINOMIA,
    TIPOS_ARISTA_VALIDOS,
    infer_jurisdiccion,
    parse_iso_date,
)


def _existing_ids_from_db(db_path: Path) -> dict[str, set[str]]:
    if not db_path.exists():
        return {"materias": set(), "normas": set(), "articulos": set(), "jurisprudencia": set(), "aristas": set(), "antinomias": set()}
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    result: dict[str, set[str]] = {}
    for table in ("materias", "normas", "articulos", "jurisprudencia", "aristas", "antinomias"):
        try:
            result[table] = {r[0] for r in cur.execute(f"SELECT id FROM {table}").fetchall()}
        except sqlite3.OperationalError:
            result[table] = set()
    conn.close()
    return result


def _new_proposal_id(tipo: str) -> str:
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    short = uuid.uuid4().hex[:8]
    return f"prop-{tipo}-{ts}-{short}"


def _write_proposal(proposals_dir: Path, payload: dict[str, Any]) -> Path:
    proposals_dir.mkdir(parents=True, exist_ok=True)
    path = proposals_dir / f"{payload['proposal_id']}.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def proponer_articulo(
    db_path: Path,
    proposals_dir: Path,
    *,
    articulo_id: str,
    norma_id: str,
    numero_articulo: str,
    titulo_articulo: str,
    vigente_desde: str,
    contenido_md: str,
    materias: list[str],
    fuente_oficial: str,
    propuesto_por: str = "agente-mcp",
    vigente_hasta: str | None = None,
    estado: str = "VIGENTE",
    id_fuente: str | None = None,
    justificacion: str = "",
) -> dict[str, Any]:
    """Valida y registra una propuesta de nuevo artículo o versión bitemporal en `proposals/`."""
    errores: list[str] = []
    advertencias: list[str] = []

    if not CANONICAL_ID_PATTERNS["articulo"].match(articulo_id):
        errores.append(f"articulo_id '{articulo_id}' no cumple el patrón canónico (ej. 'pe/ley/29733/art/1@2011-07-03').")
    if not CANONICAL_ID_PATTERNS["norma"].match(norma_id):
        errores.append(f"norma_id '{norma_id}' no cumple el patrón canónico.")

    jur = infer_jurisdiccion(articulo_id)
    if jur not in JURISDICCIONES_VALIDAS:
        errores.append(f"Jurisdicción inválida inferida: '{jur}'.")
    if not articulo_id.startswith(f"{norma_id}/art/"):
        errores.append(f"articulo_id '{articulo_id}' debe comenzar con '{norma_id}/art/'.")

    try:
        v_desde = parse_iso_date(vigente_desde)
    except ValueError:
        v_desde = None
        errores.append(f"vigente_desde inválida: '{vigente_desde}' (esperado YYYY-MM-DD).")

    v_hasta = None
    if vigente_hasta:
        try:
            v_hasta = parse_iso_date(vigente_hasta)
        except ValueError:
            errores.append(f"vigente_hasta inválida: '{vigente_hasta}' (esperado YYYY-MM-DD).")
    if v_desde and v_hasta and v_desde > v_hasta:
        errores.append("vigente_desde no puede ser posterior a vigente_hasta.")
    if v_desde and "@" in articulo_id and articulo_id.rsplit("@", 1)[-1] != v_desde.isoformat():
        errores.append("El sufijo '@YYYY-MM-DD' de articulo_id debe coincidir exactamente con vigente_desde.")
    if not contenido_md.strip():
        errores.append("contenido_md no puede estar vacío.")
    if not fuente_oficial.strip():
        errores.append("fuente_oficial es obligatoria (ej. 'SPIJ', 'SUIN-Juriscol', 'El Peruano').")

    existing = _existing_ids_from_db(db_path)
    if articulo_id in existing["articulos"]:
        advertencias.append(f"El artículo '{articulo_id}' ya existe en el grafo; la propuesta sería una actualización.")
    if norma_id not in existing["normas"]:
        advertencias.append(f"La norma padre '{norma_id}' aún no existe en la base compilada (requerirá alta previa o conjunta).")
    for m in materias:
        if m not in existing["materias"]:
            advertencias.append(f"La materia '{m}' no existe aún en el grafo.")

    if errores:
        return {"aceptada": False, "errores": errores, "advertencias": advertencias}

    proposal_id = _new_proposal_id("articulo")
    record = {
        "proposal_id": proposal_id,
        "tipo_propuesta": "articulo",
        "estado": "pendiente",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "propuesto_por": propuesto_por,
        "nivel_confianza_asignado": "llm",
        "fuente_oficial": fuente_oficial,
        "id_fuente": id_fuente,
        "justificacion": justificacion,
        "advertencias": advertencias,
        "entidad": {
            "entity_type": "articulo",
            "id": articulo_id,
            "jurisdiccion": jur,
            "norma_id": norma_id,
            "numero_articulo": str(numero_articulo),
            "titulo_articulo": titulo_articulo,
            "vigente_desde": vigente_desde,
            "vigente_hasta": vigente_hasta,
            "estado": estado,
            "materias": materias,
            "contenido_md": contenido_md.strip(),
        },
    }
    path = _write_proposal(proposals_dir, record)
    return {
        "aceptada": True,
        "proposal_id": proposal_id,
        "archivo": str(path),
        "estado": "pendiente",
        "advertencias": advertencias,
        "mensaje": "Propuesta validada y guardada en staging (proposals/). Requiere revisión humana o PR para ingresar a vault/.",
    }


def proponer_arista(
    db_path: Path,
    proposals_dir: Path,
    *,
    arista_id: str,
    origen_id: str,
    destino_id: str,
    tipo: str,
    justificacion: str,
    fuente_oficial: str,
    propuesto_por: str = "agente-mcp",
) -> dict[str, Any]:
    """Valida y registra una propuesta de relación jurídica (arista) en `proposals/`."""
    errores: list[str] = []
    advertencias: list[str] = []

    if not CANONICAL_ID_PATTERNS["arista"].match(arista_id):
        errores.append(f"arista_id '{arista_id}' no cumple el patrón 'arista/<slug>'.")
    if tipo not in TIPOS_ARISTA_VALIDOS:
        errores.append(f"tipo '{tipo}' inválido. Válidos: {sorted(TIPOS_ARISTA_VALIDOS)}.")
    if not justificacion.strip():
        errores.append("justificacion es obligatoria.")
    if not fuente_oficial.strip():
        errores.append("fuente_oficial es obligatoria.")

    existing = _existing_ids_from_db(db_path)
    legal_nodes = existing["normas"] | existing["articulos"] | existing["jurisprudencia"]
    if arista_id in existing["aristas"]:
        advertencias.append(f"La arista '{arista_id}' ya existe en el grafo.")
    if origen_id not in legal_nodes:
        advertencias.append(f"origen_id '{origen_id}' no existe aún en la base compilada.")
    if destino_id not in legal_nodes:
        advertencias.append(f"destino_id '{destino_id}' no existe aún en la base compilada.")

    if errores:
        return {"aceptada": False, "errores": errores, "advertencias": advertencias}

    proposal_id = _new_proposal_id("arista")
    record = {
        "proposal_id": proposal_id,
        "tipo_propuesta": "arista",
        "estado": "pendiente",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "propuesto_por": propuesto_por,
        "nivel_confianza_asignado": "llm",
        "fuente_oficial": fuente_oficial,
        "justificacion": justificacion,
        "advertencias": advertencias,
        "entidad": {
            "id": arista_id,
            "origen_id": origen_id,
            "destino_id": destino_id,
            "tipo": tipo,
            "nivel_confianza": "llm",
            "justificacion": justificacion,
        },
    }
    path = _write_proposal(proposals_dir, record)
    return {
        "aceptada": True,
        "proposal_id": proposal_id,
        "archivo": str(path),
        "estado": "pendiente",
        "advertencias": advertencias,
        "mensaje": "Arista propuesta con nivel_confianza='llm' en proposals/. Pendiente de revisión humana.",
    }


def proponer_antinomia(
    db_path: Path,
    proposals_dir: Path,
    *,
    antinomia_id: str,
    titulo: str,
    norma_a_id: str,
    norma_b_id: str,
    tipo_antinomia: str,
    criterios_aplicables: list[str],
    materias: list[str],
    analisis_md: str,
    fuente_oficial: str,
    prevalece_id: str | None = None,
    estado: str = "en_debate",
    propuesto_por: str = "agente-mcp",
) -> dict[str, Any]:
    """Valida y registra una propuesta de antinomia en `proposals/`."""
    errores: list[str] = []
    advertencias: list[str] = []

    if not CANONICAL_ID_PATTERNS["antinomia"].match(antinomia_id):
        errores.append(f"antinomia_id '{antinomia_id}' no cumple el patrón 'antinomia/<slug>'.")
    if tipo_antinomia not in TIPOS_ANTINOMIA:
        errores.append(f"tipo_antinomia inválido '{tipo_antinomia}'. Válidos: {sorted(TIPOS_ANTINOMIA)}.")
    if estado not in ESTADOS_ANTINOMIA:
        errores.append(f"estado inválido '{estado}'. Válidos: {sorted(ESTADOS_ANTINOMIA)}.")
    for c in criterios_aplicables:
        if c not in CRITERIOS_ANTINOMIA:
            errores.append(f"criterio inválido '{c}'. Válidos: {sorted(CRITERIOS_ANTINOMIA)}.")
    if prevalece_id and prevalece_id not in {norma_a_id, norma_b_id}:
        errores.append("prevalece_id debe coincidir con norma_a_id o norma_b_id (o ser null).")
    if not analisis_md.strip():
        errores.append("analisis_md no puede estar vacío.")

    existing = _existing_ids_from_db(db_path)
    nodes = existing["normas"] | existing["articulos"]
    if norma_a_id not in nodes:
        advertencias.append(f"norma_a_id '{norma_a_id}' no existe aún en la base compilada.")
    if norma_b_id not in nodes:
        advertencias.append(f"norma_b_id '{norma_b_id}' no existe aún en la base compilada.")

    if errores:
        return {"aceptada": False, "errores": errores, "advertencias": advertencias}

    proposal_id = _new_proposal_id("antinomia")
    record = {
        "proposal_id": proposal_id,
        "tipo_propuesta": "antinomia",
        "estado": "pendiente",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "propuesto_por": propuesto_por,
        "nivel_confianza_asignado": "llm",
        "fuente_oficial": fuente_oficial,
        "advertencias": advertencias,
        "entidad": {
            "entity_type": "antinomia",
            "id": antinomia_id,
            "titulo": titulo,
            "norma_a_id": norma_a_id,
            "norma_b_id": norma_b_id,
            "tipo_antinomia": tipo_antinomia,
            "prevalece_id": prevalece_id,
            "estado": estado,
            "criterios_aplicables": criterios_aplicables,
            "nivel_confianza": "llm",
            "materias": materias,
            "contenido_md": analisis_md.strip(),
        },
    }
    path = _write_proposal(proposals_dir, record)
    return {
        "aceptada": True,
        "proposal_id": proposal_id,
        "archivo": str(path),
        "estado": "pendiente",
        "advertencias": advertencias,
        "mensaje": "Antinomia propuesta en proposals/. Pendiente de revisión humana.",
    }


def listar_propuestas(
    proposals_dir: Path,
    estado: str | None = None,
    tipo: str | None = None,
) -> dict[str, Any]:
    """Lista las propuestas registradas en staging (`proposals/`)."""
    if not proposals_dir.exists():
        return {"total": 0, "propuestas": []}
    items: list[dict[str, Any]] = []
    for path in sorted(proposals_dir.glob("prop-*.json")):
        try:
            rec = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if estado and rec.get("estado") != estado:
            continue
        if tipo and rec.get("tipo_propuesta") != tipo:
            continue
        items.append(
            {
                "proposal_id": rec.get("proposal_id"),
                "tipo_propuesta": rec.get("tipo_propuesta"),
                "estado": rec.get("estado"),
                "timestamp_utc": rec.get("timestamp_utc"),
                "propuesto_por": rec.get("propuesto_por"),
                "fuente_oficial": rec.get("fuente_oficial"),
                "entidad_id": rec.get("entidad", {}).get("id"),
                "advertencias": rec.get("advertencias", []),
            }
        )
    return {"total": len(items), "propuestas": items}


def _slugify(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")


def aplicar_propuesta(
    proposal_id: str,
    vault_dir: Path,
    proposals_dir: Path,
    promover_verificado: bool = False,
) -> dict[str, Any]:
    """Acción de mantenedor (CLI): promueve una propuesta validada desde `proposals/` hacia `vault/`."""
    prop_path = proposals_dir / f"{proposal_id}.json"
    if not prop_path.exists():
        return {"ok": False, "error": f"Propuesta no encontrada: {prop_path}"}

    rec = json.loads(prop_path.read_text(encoding="utf-8"))
    tipo = rec.get("tipo_propuesta")
    ent = dict(rec.get("entidad", {}))

    if tipo == "articulo":
        norma_folder = _slugify(ent["norma_id"])
        art_slug = _slugify(f"art-{ent['numero_articulo']}-{ent['vigente_desde']}")
        target_dir = vault_dir / "normas" / norma_folder
        target_dir.mkdir(parents=True, exist_ok=True)
        target_file = target_dir / f"{art_slug}.md"
        body = ent.pop("contenido_md", "")
        fm = yaml.safe_dump(ent, sort_keys=False, allow_unicode=True).strip()
        target_file.write_text(f"---\n{fm}\n---\n\n{body}\n", encoding="utf-8")
    elif tipo == "arista":
        if promover_verificado:
            ent["nivel_confianza"] = "verificado_humano"
        target_file = vault_dir / "aristas" / "aristas-propuestas.md"
        target_file.parent.mkdir(parents=True, exist_ok=True)
        aristas_list: list[dict[str, Any]] = []
        if target_file.exists():
            raw = target_file.read_text(encoding="utf-8")
            parts = raw.split("---", 2)
            if len(parts) >= 3:
                meta = yaml.safe_load(parts[1]) or {}
                aristas_list = list(meta.get("aristas", []))
        aristas_list = [a for a in aristas_list if a.get("id") != ent["id"]]
        aristas_list.append(ent)
        fm = yaml.safe_dump(
            {"entity_type": "aristas_lote", "aristas": aristas_list},
            sort_keys=False,
            allow_unicode=True,
        ).strip()
        target_file.write_text(
            f"---\n{fm}\n---\n\n# Aristas promovidas desde propuestas de agentes\n",
            encoding="utf-8",
        )
    elif tipo == "antinomia":
        if promover_verificado:
            ent["nivel_confianza"] = "verificado_humano"
        slug = _slugify(ent["id"].replace("antinomia/", ""))
        target_file = vault_dir / "antinomias" / f"{slug}.md"
        target_file.parent.mkdir(parents=True, exist_ok=True)
        body = ent.pop("contenido_md", "")
        fm = yaml.safe_dump(ent, sort_keys=False, allow_unicode=True).strip()
        target_file.write_text(f"---\n{fm}\n---\n\n{body}\n", encoding="utf-8")
    else:
        return {"ok": False, "error": f"Tipo de propuesta no soportado: {tipo}"}

    rec["estado"] = "aplicada"
    rec["aplicada_utc"] = datetime.now(timezone.utc).isoformat()
    rec["archivo_vault"] = str(target_file)
    prop_path.write_text(json.dumps(rec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"ok": True, "proposal_id": proposal_id, "archivo_vault": str(target_file)}
