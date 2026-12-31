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

from .parser import leer_yaml
from .models import (
    CANONICAL_ID_PATTERNS,
    hash_contenido,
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
    persistir: bool = True,
    linaje_id: str | None = None,
    origen_texto: str = "agente_mcp",
    existing_ids: dict[str, set[str]] | None = None,
    conn: sqlite3.Connection | None = None,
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

    existing = existing_ids if existing_ids is not None else _existing_ids_from_db(db_path)
    if articulo_id in existing["articulos"]:
        advertencias.append(f"El artículo '{articulo_id}' ya existe en el grafo; la propuesta sería una actualización.")
    if norma_id not in existing["normas"]:
        advertencias.append(f"La norma padre '{norma_id}' aún no existe en la base compilada (requerirá alta previa o conjunta).")
    for m in materias:
        if m not in existing["materias"]:
            advertencias.append(f"La materia '{m}' no existe aún en el grafo.")

    if db_path.exists() and not errores:
        _own_conn = conn is None
        _conn = conn if conn is not None else sqlite3.connect(db_path)
        lin = linaje_id or f"{norma_id}/prov/{articulo_id.split('/art/')[-1].split('@')[0]}"
        try:
            abiertas = _conn.execute(
                "SELECT id, vigente_desde FROM articulos WHERE linaje_id = ? AND vigente_hasta IS NULL AND id != ?",
                (lin, articulo_id),
            ).fetchall()
        except sqlite3.OperationalError:
            abiertas = []
        finally:
            if _own_conn:
                _conn.close()
        for aid, desde in abiertas:
            if v_desde and str(desde) < v_desde.isoformat() and not vigente_hasta:
                advertencias.append(
                    f"La versión {aid} del mismo linaje sigue abierta: al aplicar esta propuesta hay que cerrarla "
                    f"(vigente_hasta = día anterior a {v_desde.isoformat()}, estado SUSTITUIDO/MODIFICADO) o el validador fallará."
                )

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
            **({"linaje_id": linaje_id} if linaje_id else {}),
            "origen_texto": origen_texto,
            "hash_contenido": hash_contenido(contenido_md),
            "requiere_cotejo": origen_texto != "conector_servidor",
            "contenido_md": contenido_md.strip(),
        },
    }
    if not persistir:
        return {"aceptada": True, "proposal_id": proposal_id, "registro": record, "advertencias": advertencias}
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
    persistir: bool = True,
    extra: dict[str, Any] | None = None,
    existing_ids: dict[str, set[str]] | None = None,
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

    existing = existing_ids if existing_ids is not None else _existing_ids_from_db(db_path)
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
            **{k: v for k, v in (extra or {}).items() if v is not None},
        },
    }
    if not persistir:
        return {"aceptada": True, "proposal_id": proposal_id, "registro": record, "advertencias": advertencias}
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
    persistir: bool = True,
    existing_ids: dict[str, set[str]] | None = None,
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

    existing = existing_ids if existing_ids is not None else _existing_ids_from_db(db_path)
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
    if not persistir:
        return {"aceptada": True, "proposal_id": proposal_id, "registro": record, "advertencias": advertencias}
    path = _write_proposal(proposals_dir, record)
    return {
        "aceptada": True,
        "proposal_id": proposal_id,
        "archivo": str(path),
        "estado": "pendiente",
        "advertencias": advertencias,
        "mensaje": "Antinomia propuesta en proposals/. Pendiente de revisión humana.",
    }


def proponer_jurisprudencia(
    db_path: Path,
    proposals_dir: Path,
    *,
    jurisprudencia_id: str,
    organo: str,
    expediente: str,
    fecha_resolucion: str,
    materias: list[str],
    ratio_decidendi_resumen: str,
    contenido_md: str,
    fuente_oficial: str,
    organo_codigo: str | None = None,
    tipo_pronunciamiento: str = "sentencia",
    fuerza_vinculante: str = "criterio_relevante",
    es_precedente_vinculante: bool = False,
    doctrina_jurisprudencial: bool = False,
    efecto: str = "INTERPRETA",
    articulos_vinculados: list[str] | None = None,
    citas_articulos: list[dict[str, Any]] | None = None,
    id_fuente: str | None = None,
    propuesto_por: str = "agente-mcp",
    persistir: bool = True,
) -> dict[str, Any]:
    """Valida y registra una propuesta de jurisprudencia en `proposals/`."""
    errores: list[str] = []
    advertencias: list[str] = []

    if not CANONICAL_ID_PATTERNS["jurisprudencia"].match(jurisprudencia_id):
        errores.append(
            f"jurisprudencia_id '{jurisprudencia_id}' no cumple el patrón '<jur>/jur/<organo>/<slug>' (ej. 'pe/jur/tc/00004-2004-ai-tc')."
        )
    if not organo.strip():
        errores.append("organo es obligatorio (ej. 'Tribunal Constitucional').")
    if not expediente.strip():
        errores.append("expediente es obligatorio (ej. '00004-2004-AI/TC').")
    try:
        fr = parse_iso_date(fecha_resolucion)
    except ValueError:
        fr = None
        errores.append(f"fecha_resolucion inválida: '{fecha_resolucion}' (esperado YYYY-MM-DD).")
    if not ratio_decidendi_resumen.strip():
        errores.append("ratio_decidendi_resumen es obligatorio.")
    if not contenido_md.strip():
        errores.append("contenido_md no puede estar vacío.")
    if not fuente_oficial.strip():
        errores.append("fuente_oficial es obligatoria (ej. 'SPIJ', 'TC').")

    existing = _existing_ids_from_db(db_path)
    nodes = existing["normas"] | existing["articulos"]
    for ref in articulos_vinculados or []:
        if ref not in nodes:
            advertencias.append(f"articulos_vinculados: '{ref}' no existe aún en la base compilada.")
    for mat in materias:
        if mat not in existing["materias"]:
            advertencias.append(f"La materia '{mat}' no existe aún en el grafo.")

    # Chequeo de anacronismo en citas_articulos contra la base compilada
    if db_path.exists() and citas_articulos and fr is not None:
        conn = sqlite3.connect(db_path)
        for i, cita in enumerate(citas_articulos):
            vid = cita.get("articulo_version_id")
            lin = cita.get("linaje_id")
            if not vid and not lin:
                errores.append(f"citas_articulos[{i}]: debe indicar articulo_version_id o linaje_id.")
                continue
            if vid:
                row = conn.execute("SELECT vigente_desde FROM articulos WHERE id = ?", (vid,)).fetchone()
                if not row:
                    advertencias.append(f"citas_articulos[{i}]: articulo_version_id '{vid}' no existe en la base.")
                elif row[0]:
                    vd = parse_iso_date(row[0])
                    if vd and vd > fr:
                        errores.append(
                            f"citas_articulos[{i}]: anacronismo — sentencia ({fr}) no pudo interpretar '{vid}' (vigente desde {vd}). "
                            "Usa linaje_id con articulo_version_id=null o la versión vigente en la fecha de la sentencia."
                        )
            if lin:
                has_lin = conn.execute("SELECT 1 FROM articulos WHERE linaje_id = ? LIMIT 1", (lin,)).fetchone()
                if not has_lin:
                    advertencias.append(f"citas_articulos[{i}]: linaje_id '{lin}' no tiene versiones en la base.")
        conn.close()

    if errores:
        return {"aceptada": False, "errores": errores, "advertencias": advertencias}

    proposal_id = _new_proposal_id("jurisprudencia")
    entidad: dict[str, Any] = {
        "entity_type": "jurisprudencia",
        "id": jurisprudencia_id,
        "organo": organo.strip(),
        "organo_codigo": organo_codigo or jurisprudencia_id.split("/")[0] + "-" + jurisprudencia_id.split("/")[2],
        "tipo_pronunciamiento": tipo_pronunciamiento,
        "fuerza_vinculante": fuerza_vinculante,
        "expediente": expediente.strip(),
        "fecha_resolucion": fecha_resolucion,
        "es_precedente_vinculante": bool(es_precedente_vinculante),
        "doctrina_jurisprudencial": bool(doctrina_jurisprudencial),
        "efecto": efecto,
        "articulos_vinculados": list(articulos_vinculados or []),
        "citas_articulos": list(citas_articulos or []),
        "materias": list(materias),
        "ratio_decidendi_resumen": ratio_decidendi_resumen.strip(),
        "ratio_nivel_confianza": "llm",
        "fuente_oficial": fuente_oficial.strip(),
        "contenido_md": contenido_md.strip(),
    }
    if id_fuente:
        entidad["id_fuente"] = id_fuente

    record = {
        "proposal_id": proposal_id,
        "tipo_propuesta": "jurisprudencia",
        "estado": "pendiente",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "propuesto_por": propuesto_por,
        "nivel_confianza_asignado": "llm",
        "fuente_oficial": fuente_oficial,
        "advertencias": advertencias,
        "entidad": entidad,
    }
    if not persistir:
        return {"aceptada": True, "proposal_id": proposal_id, "registro": record, "advertencias": advertencias}
    path = _write_proposal(proposals_dir, record)
    return {
        "aceptada": True,
        "proposal_id": proposal_id,
        "archivo": str(path),
        "estado": "pendiente",
        "advertencias": advertencias,
        "mensaje": "Jurisprudencia propuesta en proposals/. Pendiente de revisión humana.",
    }


def proponer_solicitud_norma(
    db_path: Path,
    proposals_dir: Path,
    *,
    norma_id: str,
    titulo: str,
    tipo_dispositivo: str,
    spij_id: str,
    vigente_desde: str,
    materias: list[str],
    fuente_oficial: str = "SPIJ",
    tuo_de: str | None = None,
    marcador_cuerpo: str | None = None,
    justificacion: str = "",
    propuesto_por: str = "agente-mcp",
    persistir: bool = True,
    existing_ids: dict[str, set[str]] | None = None,
) -> dict[str, Any]:
    """Propuesta ligera para ingestar una norma peruana completa vía el consolidador determinista del SPIJ."""
    from .models import get_piramide_for_jurisdiccion

    errores: list[str] = []
    advertencias: list[str] = []

    if not CANONICAL_ID_PATTERNS["norma"].match(norma_id):
        errores.append(f"norma_id '{norma_id}' no cumple el patrón canónico (ej. 'pe/ley/27809').")
    jur = infer_jurisdiccion(norma_id)
    piramide = get_piramide_for_jurisdiccion(jur)
    if tipo_dispositivo not in piramide:
        errores.append(f"tipo_dispositivo '{tipo_dispositivo}' desconocido para '{jur}'. Válidos: {sorted(piramide)}.")
    if not re.fullmatch(r"H\d+", str(spij_id).strip()):
        errores.append(f"spij_id '{spij_id}' debe tener formato 'H<dígitos>' (ej. 'H811096').")
    try:
        parse_iso_date(vigente_desde)
    except ValueError:
        errores.append(f"vigente_desde inválida: '{vigente_desde}' (esperado YYYY-MM-DD).")
    if not titulo.strip():
        errores.append("titulo es obligatorio.")

    existing = existing_ids if existing_ids is not None else _existing_ids_from_db(db_path)
    if norma_id in existing["normas"]:
        advertencias.append(f"La norma '{norma_id}' ya existe en el grafo; la solicitud la re-consolidaría.")
    for m in materias:
        if m not in existing["materias"]:
            advertencias.append(f"La materia '{m}' no existe aún en el grafo.")

    if errores:
        return {"aceptada": False, "errores": errores, "advertencias": advertencias}

    proposal_id = _new_proposal_id("solicitud-norma")
    record = {
        "proposal_id": proposal_id,
        "tipo_propuesta": "solicitud_norma",
        "estado": "pendiente",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "propuesto_por": propuesto_por,
        "fuente_oficial": fuente_oficial,
        "justificacion": justificacion,
        "advertencias": advertencias,
        "entidad": {
            "entity_type": "solicitud_norma",
            "id": norma_id,
            "folder": _slugify(norma_id),
            "norma_id": norma_id,
            "jurisdiccion": jur,
            "titulo": titulo.strip(),
            "tipo_dispositivo": tipo_dispositivo,
            "rango_jerarquico": piramide.get(tipo_dispositivo),
            "spij_id": str(spij_id).strip(),
            "vigente_desde": vigente_desde,
            "materias": list(materias),
            "tuo_de": tuo_de,
            "marcador_cuerpo": marcador_cuerpo,
        },
    }
    if not persistir:
        return {"aceptada": True, "proposal_id": proposal_id, "registro": record, "advertencias": advertencias}
    path = _write_proposal(proposals_dir, record)
    return {
        "aceptada": True,
        "proposal_id": proposal_id,
        "archivo": str(path),
        "estado": "pendiente",
        "advertencias": advertencias,
        "mensaje": "Solicitud de norma completa registrada en proposals/ para consolidación determinista.",
    }


def proponer_solicitud_norma_externa(
    db_path: Path,
    proposals_dir: Path,
    *,
    pais: str = "",
    norma_id: str = "",
    titulo: str = "",
    tipo_dispositivo: str = "",
    materias: list[str] | None = None,
    id_norma: str | int | None = None,
    tipo: str | None = None,
    numero: str | int | None = None,
    anio: int | None = None,
    nombre: str | None = None,
    nombre_corto: str | None = None,
    fecha_publicacion: str | None = None,
    vigente_desde: str | None = None,
    fecha: str | None = None,
    fuente_oficial: str | None = None,
    justificacion: str = "",
    propuesto_por: str = "agente-mcp",
    persistir: bool = True,
    existing_ids: dict[str, set[str]] | None = None,
) -> dict[str, Any]:
    """Propuesta ligera para ingestar una norma completa desde la fuente oficial de su país, sin copiar artículos por tokens."""
    from .models import get_piramide_for_jurisdiccion

    errores: list[str] = []
    advertencias: list[str] = []
    materias = materias or []

    from .conectores import conector_oficial
    from .fuentes_vivo import _codigo, paises_en_vivo

    p = _codigo(pais)
    fuente_pais = conector_oficial(p)
    if fuente_pais is None:
        errores.append(f"pais '{pais}' no tiene fuente oficial en línea. Disponibles: {', '.join(paises_en_vivo())}. Para Perú usa normas_spij.")
    if not CANONICAL_ID_PATTERNS["norma"].match(norma_id):
        errores.append(f"norma_id '{norma_id}' no cumple el patrón canónico (ej. 'cl/ley/21521' o 'co/ley/1676-2013').")
    jur = infer_jurisdiccion(norma_id)
    if fuente_pais and jur != p:
        errores.append(f"norma_id '{norma_id}' pertenece a '{jur}', no coincide con pais='{p}'.")
    piramide = get_piramide_for_jurisdiccion(p if fuente_pais else jur)
    if tipo_dispositivo not in piramide:
        errores.append(f"tipo_dispositivo '{tipo_dispositivo}' desconocido para '{p or jur}'. Válidos: {sorted(piramide)}.")
    if p == "cl" and not id_norma and not (tipo and numero) and not nombre:
        errores.append("Para Chile ('cl') indica id_norma (BCN LeyChile, ej. '1187323'), tipo+numero o nombre.")
    if p == "co" and not nombre and not (numero and anio):
        errores.append("Para Colombia ('co') indica numero+anio (ej. tipo='ley', numero='1676', anio=2013) o nombre.")
    for campo, valor in (("vigente_desde", vigente_desde), ("fecha", fecha), ("fecha_publicacion", fecha_publicacion)):
        if valor:
            try:
                parse_iso_date(valor)
            except ValueError:
                errores.append(f"{campo} inválida: '{valor}' (esperado YYYY-MM-DD).")
    if not titulo.strip():
        errores.append("titulo es obligatorio.")

    existing = existing_ids if existing_ids is not None else _existing_ids_from_db(db_path)
    if norma_id in existing["normas"]:
        advertencias.append(f"La norma '{norma_id}' ya existe en el grafo; la solicitud la re-consolidaría.")
    for m in materias:
        if m not in existing["materias"]:
            advertencias.append(f"La materia '{m}' no existe aún en el grafo.")

    if errores:
        return {"aceptada": False, "errores": errores, "advertencias": advertencias}

    fuente_eff = (fuente_oficial or {"cl": "BCN LeyChile", "co": "Secretaría del Senado (Colombia)"}.get(p) or fuente_pais.descripcion.split(",")[0]).strip()
    proposal_id = _new_proposal_id("solicitud-norma-externa")
    record = {
        "proposal_id": proposal_id,
        "tipo_propuesta": "solicitud_norma_externa",
        "estado": "pendiente",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "propuesto_por": propuesto_por,
        "fuente_oficial": fuente_eff,
        "justificacion": justificacion,
        "advertencias": advertencias,
        "entidad": {
            "entity_type": "solicitud_norma_externa",
            "id": norma_id,
            "folder": _slugify(norma_id),
            "norma_id": norma_id,
            "pais": p,
            "jurisdiccion": p,
            "titulo": titulo.strip(),
            "nombre_corto": (nombre_corto or "").strip() or None,
            "fecha_publicacion": fecha_publicacion,
            "tipo_dispositivo": tipo_dispositivo,
            "rango_jerarquico": piramide.get(tipo_dispositivo),
            "id_norma": str(id_norma).strip() if id_norma is not None else None,
            "tipo": tipo,
            "numero": str(numero).strip() if numero is not None else None,
            "anio": int(anio) if anio is not None else None,
            "nombre": nombre,
            "vigente_desde": vigente_desde,
            "fecha": fecha,
            "materias": list(materias),
        },
    }
    if not persistir:
        return {"aceptada": True, "proposal_id": proposal_id, "registro": record, "advertencias": advertencias}
    path = _write_proposal(proposals_dir, record)
    return {
        "aceptada": True,
        "proposal_id": proposal_id,
        "archivo": str(path),
        "estado": "pendiente",
        "advertencias": advertencias,
        "mensaje": f"Solicitud de norma externa ({p.upper()}) registrada en proposals/ para consolidación determinista.",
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


def fusionar_lote(target_file: Path, entradas: list[dict[str, Any]], alcance: str | None = None, norma_id: str | None = None) -> Path:
    """Añade/reemplaza (por id) entradas en un archivo `aristas_lote`, preservando el resto del archivo."""
    target_file.parent.mkdir(parents=True, exist_ok=True)
    meta: dict[str, Any] = {"entity_type": "aristas_lote"}
    body = f"# Aristas {'intra-norma de `' + norma_id + '`' if norma_id else 'promovidas'}\n\nAristas LLM/verificadas y supresiones humanas de aristas derivadas por el parser."
    if target_file.exists():
        raw = target_file.read_text(encoding="utf-8")
        parts = raw.split("---", 2)
        if len(parts) >= 3:
            meta = yaml.safe_load(parts[1]) or meta
            body = parts[2].strip()
    if alcance:
        meta["alcance"] = alcance
    if norma_id:
        meta["norma_id"] = norma_id
    ids = {e["id"] for e in entradas}
    meta["aristas"] = [a for a in meta.get("aristas", []) if a.get("id") not in ids] + entradas
    fm = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True).strip()
    target_file.write_text(f"---\n{fm}\n---\n\n{body}\n", encoding="utf-8")
    return target_file


ACEPTADAS = Path("aristas/aceptadas")
_ID_ARISTA = re.compile(r"^\s*(?:- )?id:\s*['\"]?(arista/[^\s'\"]+)", re.MULTILINE)


def sumar_aceptadas(proposals_dir: Path, vault_dir: Path) -> tuple[list[str], list[str]]:
    """Lleva al corpus completo las relaciones aceptadas que siguen en `proposals/`, sin tocar la propuesta.

    Quedan en su propia carpeta, un archivo por propuesta, y se rehacen cada vez: si en GitHub se revierte una
    propuesta, sus relaciones salen del corpus. Solo suma: no reemplaza una relación que ya está ni da por verificada
    ninguna. Devuelve las propuestas que sumó y las que dejó para que las vea una persona.
    """
    destino = vault_dir / ACEPTADAS
    for viejo in destino.glob("*.md"):
        viejo.unlink()
    ya = {i for f in (vault_dir / "aristas").rglob("*.md") for i in _ID_ARISTA.findall(f.read_text(encoding="utf-8"))}
    sumadas: list[str] = []
    dejadas: list[str] = []
    for ruta in sorted(proposals_dir.glob("prop-*.json")):
        rec = json.loads(ruta.read_text(encoding="utf-8"))
        tipo = rec.get("tipo_propuesta")
        if rec.get("estado") != "pendiente" or tipo not in ("lote_aristas", "arista", "supresion"):
            continue
        acciones = [{"entradas": [rec["entidad"]]}] if tipo != "lote_aristas" else rec.get("acciones") or [rec]
        entradas = [{**({"alcance_declarado": a["alcance"]} if a.get("alcance") else {}), **e} for a in acciones for e in a.get("entradas") or []]
        ids = {e["id"] for e in entradas}
        if not ids or len(ids) < len(entradas) or ya & ids:
            dejadas.append(ruta.stem)
            continue
        ya |= ids
        for e in entradas:
            if e.get("estado") != "suprimida":
                e["nivel_confianza"] = "llm"
        fusionar_lote(destino / f"{_slugify(ruta.stem)}.md", entradas)
        sumadas.append(ruta.stem)
    return sumadas, dejadas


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
        ent.pop("hash_contenido", None)  # se recalcula al compilar
        fm = yaml.safe_dump(ent, sort_keys=False, allow_unicode=True).strip()
        target_file.write_text(f"---\n{fm}\n---\n\n{body}\n", encoding="utf-8")
    elif tipo in ("arista", "supresion") and (ent.get("alcance") == "intra_norma" or tipo == "supresion"):
        if promover_verificado and tipo == "arista":
            ent["nivel_confianza"] = "verificado_humano"
        ref = str(ent.get("origen_id") or "")
        norma = rec.get("norma_id") or (ref.split("/art/")[0] if "/art/" in ref else None)
        target_file = vault_dir / "aristas" / "intra" / (f"{_slugify(norma)}.md" if norma else "_supresiones.md")
        fusionar_lote(target_file, [ent], alcance="intra_norma", norma_id=norma)
    elif tipo == "lote_aristas":
        archivos = []
        acciones_lote = list(rec.get("acciones") or [])
        if not acciones_lote and rec.get("ruta") and rec.get("entradas"):
            acciones_lote = [{"ruta": rec["ruta"], "entradas": rec["entradas"], "alcance": rec.get("alcance"), "norma_id": rec.get("norma_id")}]
        for acc in acciones_lote:
            if promover_verificado:
                for e in acc["entradas"]:
                    if e.get("nivel_confianza") == "llm":
                        e["nivel_confianza"] = "verificado_humano"
            archivos.append(fusionar_lote(vault_dir / acc["ruta"], acc["entradas"], acc.get("alcance"), acc.get("norma_id")))
        target_file = archivos[0] if archivos else vault_dir
    elif tipo == "observacion":
        from .observaciones import escribir_observacion

        ent.setdefault("contenido_md", rec.get("texto", ""))
        ent["proposal_id"] = proposal_id
        target_file = escribir_observacion(vault_dir / "observaciones", ent)
    elif tipo == "wiki":
        target_file = vault_dir / "wiki" / f"{ent['slug']}.md"
        target_file.parent.mkdir(parents=True, exist_ok=True)
        target_file.write_text(ent["contenido"], encoding="utf-8")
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
                meta = leer_yaml(parts[1]) or {}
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
    elif tipo == "jurisprudencia":
        if promover_verificado:
            ent["ratio_nivel_confianza"] = "verificado_humano"
        parts = ent["id"].split("/")
        slug = _slugify("-".join(parts[2:])) if len(parts) >= 4 else _slugify(ent["id"])
        target_file = vault_dir / "jurisprudencia" / f"{slug}.md"
        target_file.parent.mkdir(parents=True, exist_ok=True)
        body = ent.pop("contenido_md", "")
        fm = yaml.safe_dump(ent, sort_keys=False, allow_unicode=True).strip()
        target_file.write_text(f"---\n{fm}\n---\n\n{body}\n", encoding="utf-8")
    elif tipo == "norma":
        norma_folder = _slugify(ent["id"])
        target_dir = vault_dir / "normas" / norma_folder
        target_dir.mkdir(parents=True, exist_ok=True)
        target_file = target_dir / "norma.md"
        body = ent.pop("contenido_md", f"# {ent.get('titulo', ent['id'])}")
        fm = yaml.safe_dump(ent, sort_keys=False, allow_unicode=True).strip()
        target_file.write_text(f"---\n{fm}\n---\n\n{body}\n", encoding="utf-8")
    elif tipo == "lote_articulos":
        escritos_lote: list[Path] = []
        norma_ent = rec.get("norma")
        if isinstance(norma_ent, dict) and norma_ent.get("id"):
            n_ent = dict(norma_ent)
            norma_folder = _slugify(n_ent["id"])
            n_dir = vault_dir / "normas" / norma_folder
            n_dir.mkdir(parents=True, exist_ok=True)
            n_file = n_dir / "norma.md"
            n_body = n_ent.pop("contenido_md", f"# {n_ent.get('titulo', n_ent['id'])}")
            n_fm = yaml.safe_dump(n_ent, sort_keys=False, allow_unicode=True).strip()
            n_file.write_text(f"---\n{n_fm}\n---\n\n{n_body}\n", encoding="utf-8")
            escritos_lote.append(n_file)
        for item in rec.get("articulos", []):
            a_ent = dict(item)
            norma_folder = _slugify(a_ent["norma_id"])
            art_slug = _slugify(f"art-{a_ent['numero_articulo']}-{a_ent['vigente_desde']}")
            t_dir = vault_dir / "normas" / norma_folder
            t_dir.mkdir(parents=True, exist_ok=True)
            t_file = t_dir / f"{art_slug}.md"
            a_body = a_ent.pop("contenido_md", "")
            a_ent.pop("hash_contenido", None)
            a_fm = yaml.safe_dump(a_ent, sort_keys=False, allow_unicode=True).strip()
            t_file.write_text(f"---\n{a_fm}\n---\n\n{a_body}\n", encoding="utf-8")
            escritos_lote.append(t_file)
        target_file = escritos_lote[0] if escritos_lote else vault_dir
    else:
        return {"ok": False, "error": f"Tipo de propuesta no soportado: {tipo}"}

    rec["estado"] = "aplicada"
    rec["aplicada_utc"] = datetime.now(timezone.utc).isoformat()
    rec["archivo_vault"] = str(target_file)
    prop_path.write_text(json.dumps(rec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"ok": True, "proposal_id": proposal_id, "archivo_vault": str(target_file)}


ESTADOS_PROPUESTA_CERRADA = frozenset({"aplicada", "superada", "rechazada"})


def limpiar_propuestas_cerradas(proposals_dir: Path) -> list[str]:
    """Elimina de `proposals/` las propuestas ya cerradas (aplicada/superada/rechazada) tras publicar en HF."""
    if not proposals_dir.exists():
        return []
    eliminadas: list[str] = []
    for path in sorted(proposals_dir.glob("prop-*.json")):
        try:
            rec = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if rec.get("estado") in ESTADOS_PROPUESTA_CERRADA:
            path.unlink()
            eliminadas.append(path.name)
    return eliminadas
