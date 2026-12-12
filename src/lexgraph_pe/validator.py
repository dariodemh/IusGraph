"""Validación de integridad referencial, jerárquica, canónica y bitemporal del vault."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .models import (
    CANONICAL_ID_PATTERNS,
    CRITERIOS_ANTINOMIA,
    ESTADOS_ANTINOMIA,
    JURISDICCIONES_VALIDAS,
    NIVELES_CONFIANZA,
    TIPOS_ANTINOMIA,
    TIPOS_ARISTA_VALIDOS,
    VaultData,
    get_piramide_for_jurisdiccion,
    infer_jurisdiccion,
    parse_iso_date,
)
from .parser import load_vault


def _check_duplicates_and_ids(
    records: list[dict[str, Any]],
    entity_label: str,
    pattern_key: str,
    errors: list[str],
) -> set[str]:
    seen: set[str] = set()
    pattern = CANONICAL_ID_PATTERNS.get(pattern_key)
    for rec in records:
        rec_id = rec.get("id")
        src = rec.get("_source_file", "<desconocido>")
        if not rec_id or not isinstance(rec_id, str):
            errors.append(f"{entity_label} en '{src}': falta campo 'id' válido.")
            continue
        if rec_id in seen:
            errors.append(f"{entity_label} duplicado: '{rec_id}' (en '{src}').")
        else:
            seen.add(rec_id)
        if pattern and not pattern.match(rec_id):
            errors.append(f"{entity_label} '{rec_id}': no cumple convención de ID canónico ({pattern_key}).")
    return seen


def _safe_parse_date(value: Any, context: str, field_name: str, errors: list[str]):
    try:
        return parse_iso_date(value)
    except ValueError:
        errors.append(f"{context}: fecha inválida en '{field_name}': '{value}'.")
        return None


def _detect_materia_cycles(materias: list[dict[str, Any]], errors: list[str]) -> None:
    parent_map: dict[str, str | None] = {}
    for m in materias:
        mid = m.get("id")
        if mid and mid not in parent_map:
            parent_map[mid] = m.get("padre_id")
    for mat_id in parent_map:
        visited: set[str] = set()
        curr = mat_id
        while curr:
            if curr in visited:
                errors.append(f"Materia '{mat_id}': ciclo detectado en jerarquía padre_id.")
                break
            visited.add(curr)
            curr = parent_map.get(curr)


def validate_vault_data(data: VaultData) -> list[str]:
    errors: list[str] = []

    for unk in data.unknown_entities:
        errors.append(
            f"Archivo '{unk['_source_file']}': entity_type desconocido '{unk['entity_type']}'."
        )

    materia_ids = _check_duplicates_and_ids(data.materias, "Materia", "materia", errors)
    norma_ids = _check_duplicates_and_ids(data.normas, "Norma", "norma", errors)
    articulo_ids = _check_duplicates_and_ids(data.articulos, "Artículo", "articulo", errors)
    _check_duplicates_and_ids(data.aristas, "Arista", "arista", errors)
    _check_duplicates_and_ids(data.antinomias, "Antinomia", "antinomia", errors)
    jur_ids = _check_duplicates_and_ids(data.jurisprudencia, "Jurisprudencia", "jurisprudencia", errors)
    _check_duplicates_and_ids(data.proyectos_ley, "Proyecto de Ley", "proyecto_ley", errors)

    all_legal_nodes = norma_ids | articulo_ids | jur_ids

    # 1. Materias
    for m in data.materias:
        padre = m.get("padre_id")
        if padre and padre not in materia_ids:
            errors.append(f"Materia {m.get('id')}: padre_id inexistente '{padre}'.")
    _detect_materia_cycles(data.materias, errors)

    # 2. Normas
    for n in data.normas:
        nid = n.get("id")
        jur = n.get("jurisdiccion") or infer_jurisdiccion(nid)
        if jur not in JURISDICCIONES_VALIDAS:
            errors.append(f"Norma {nid}: jurisdiccion inválida '{jur}'.")
        elif isinstance(nid, str) and not nid.startswith(f"{jur}/"):
            errors.append(f"Norma {nid}: jurisdiccion '{jur}' no coincide con el prefijo del ID.")
        piramide = get_piramide_for_jurisdiccion(jur)
        tipo = n.get("tipo_dispositivo")
        if tipo not in piramide:
            errors.append(f"Norma {nid}: tipo_dispositivo desconocido '{tipo}' para jurisdicción '{jur}'.")
        else:
            rango_esperado = piramide[tipo]
            rango_actual = n.get("rango_jerarquico")
            if rango_actual is not None and int(rango_actual) != rango_esperado:
                errors.append(
                    f"Norma {nid}: rango_jerarquico ({rango_actual}) inconsistente con "
                    f"tipo_dispositivo '{tipo}' (esperado {rango_esperado})."
                )
        _safe_parse_date(n.get("fecha_publicacion"), f"Norma {nid}", "fecha_publicacion", errors)
        _safe_parse_date(n.get("fecha_ultima_modificacion"), f"Norma {nid}", "fecha_ultima_modificacion", errors)
        _safe_parse_date(n.get("fecha_auditoria_fuente"), f"Norma {nid}", "fecha_auditoria_fuente", errors)
        v_desde = _safe_parse_date(n.get("vigente_desde"), f"Norma {nid}", "vigente_desde", errors)
        v_hasta = _safe_parse_date(n.get("vigente_hasta"), f"Norma {nid}", "vigente_hasta", errors)
        if v_desde and v_hasta and v_desde > v_hasta:
            errors.append(f"Norma {nid}: vigente_desde ({v_desde}) > vigente_hasta ({v_hasta}).")
        for mat in n.get("materias", []):
            if mat not in materia_ids:
                errors.append(f"Norma {nid}: materia inexistente '{mat}'.")

    # 3. Artículos
    for a in data.articulos:
        aid = a.get("id")
        if a.get("norma_id") not in norma_ids:
            errors.append(f"Artículo {aid}: norma_id inexistente '{a.get('norma_id')}'.")
        v_desde = _safe_parse_date(a.get("vigente_desde"), f"Artículo {aid}", "vigente_desde", errors)
        v_hasta = _safe_parse_date(a.get("vigente_hasta"), f"Artículo {aid}", "vigente_hasta", errors)
        if v_desde and v_hasta and v_desde > v_hasta:
            errors.append(f"Artículo {aid}: rango de vigencia inválido.")
        if isinstance(aid, str) and "@" in aid and v_desde is not None:
            id_date_str = aid.rsplit("@", 1)[-1]
            if id_date_str != v_desde.isoformat():
                errors.append(
                    f"Artículo {aid}: sufijo de fecha '@{id_date_str}' no coincide con vigente_desde ({v_desde.isoformat()})."
                )
        for mat in a.get("materias", []):
            if mat not in materia_ids:
                errors.append(f"Artículo {aid}: materia inexistente '{mat}'.")

    # 4. Aristas
    for ar in data.aristas:
        arid = ar.get("id")
        if ar.get("origen_id") not in all_legal_nodes:
            errors.append(f"Arista {arid}: origen_id inexistente '{ar.get('origen_id')}'.")
        if ar.get("destino_id") not in all_legal_nodes:
            errors.append(f"Arista {arid}: destino_id inexistente '{ar.get('destino_id')}'.")
        if ar.get("tipo") not in TIPOS_ARISTA_VALIDOS:
            errors.append(f"Arista {arid}: tipo inválido '{ar.get('tipo')}'.")
        if ar.get("nivel_confianza") not in NIVELES_CONFIANZA:
            errors.append(f"Arista {arid}: nivel_confianza inválido '{ar.get('nivel_confianza')}'.")

    # 5. Antinomias
    for ant in data.antinomias:
        ant_id = ant.get("id")
        for field_name in ("norma_a_id", "norma_b_id"):
            ref = ant.get(field_name)
            if ref not in (norma_ids | articulo_ids):
                errors.append(f"Antinomia {ant_id}: {field_name} inexistente '{ref}'.")
        prevalece = ant.get("prevalece_id")
        if prevalece and prevalece not in {ant.get("norma_a_id"), ant.get("norma_b_id")}:
            errors.append(f"Antinomia {ant_id}: prevalece_id debe ser norma_a_id o norma_b_id.")
        for crit in ant.get("criterios_aplicables", []):
            if crit not in CRITERIOS_ANTINOMIA:
                errors.append(f"Antinomia {ant_id}: criterio inválido '{crit}'.")
        if ant.get("nivel_confianza") not in NIVELES_CONFIANZA:
            errors.append(f"Antinomia {ant_id}: nivel_confianza inválido '{ant.get('nivel_confianza')}'.")
        tipo_ant = ant.get("tipo_antinomia")
        if tipo_ant and tipo_ant not in TIPOS_ANTINOMIA:
            errors.append(f"Antinomia {ant_id}: tipo_antinomia inválido '{tipo_ant}'.")
        estado_ant = ant.get("estado")
        if estado_ant and estado_ant not in ESTADOS_ANTINOMIA:
            errors.append(f"Antinomia {ant_id}: estado inválido '{estado_ant}'.")
        for mat in ant.get("materias", []):
            if mat not in materia_ids:
                errors.append(f"Antinomia {ant_id}: materia inexistente '{mat}'.")
        for jref in ant.get("jurisprudencia_apoyo", []):
            if jref not in jur_ids:
                errors.append(f"Antinomia {ant_id}: jurisprudencia_apoyo inexistente '{jref}'.")

    # 6. Jurisprudencia
    for j in data.jurisprudencia:
        jid = j.get("id")
        _safe_parse_date(j.get("fecha_resolucion"), f"Jurisprudencia {jid}", "fecha_resolucion", errors)
        for ref in j.get("articulos_vinculados", []):
            if ref not in (norma_ids | articulo_ids):
                errors.append(f"Jurisprudencia {jid}: artículo/norma inexistente '{ref}'.")
        for mat in j.get("materias", []):
            if mat not in materia_ids:
                errors.append(f"Jurisprudencia {jid}: materia inexistente '{mat}'.")

    # 7. Proyectos de Ley
    for pl in data.proyectos_ley:
        pl_id = pl.get("id")
        _safe_parse_date(pl.get("fecha_presentacion"), f"Proyecto de Ley {pl_id}", "fecha_presentacion", errors)
        for ref in pl.get("articulos_objetivo", []):
            if ref not in (norma_ids | articulo_ids):
                errors.append(f"Proyecto de Ley {pl_id}: objetivo inexistente '{ref}'.")
        for mat in pl.get("materias", []):
            if mat not in materia_ids:
                errors.append(f"Proyecto de Ley {pl_id}: materia inexistente '{mat}'.")

    return errors


def validate_vault(vault_dir: Path) -> list[str]:
    return validate_vault_data(load_vault(vault_dir))
