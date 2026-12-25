"""Validación de integridad referencial, jerárquica, canónica y bitemporal del vault."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .models import (
    ALCANCES_ARISTA,
    ANCLA_EN,
    CANONICAL_ID_PATTERNS,
    ESTADOS_ARTICULO_NO_VIGENTE,
    ESTADOS_WIKI,
    NIVELES_CONFIANZA_GRAFO,
    CRITERIOS_ANTINOMIA,
    ESTADOS_ANTINOMIA,
    JURISDICCIONES_VALIDAS,
    NIVELES_CONFIANZA,
    TIPOS_ANTINOMIA,
    TIPOS_ARISTA_VALIDOS,
    VIAS_FUNDAMENTO,
    VaultData,
    get_piramide_for_jurisdiccion,
    infer_jurisdiccion,
    linaje_de,
    normalizar_texto,
    parse_iso_date,
    rango_esperado,
    separar_notas_editoriales,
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


# Versiones cuyos párrafos parecidos están así en la ley que las aprobó. Cada una se comprobó en el texto de esa ley.
_REPETIDOS_EN_LA_LEY = {
    # DL 1623, incisos c) y g): «…la residencia habitual del usuario…» y «…la residencia habitual del adquirente…»
    "pe/ds/055-99-ef/art/3@2024-08-05",
    # DL 1559, literal e): «El plazo anterior puede ser incrementado…», una vez por el plazo general y otra por el de 90 días
    "pe/dl/1192/art/20@2023-05-26",
}


def parrafos_mezclados(art: dict[str, Any]) -> bool:
    """¿El texto vigente trae juntos un párrafo y el que lo reemplazó?

    Ocurre cuando la fuente no cierra las comillas de la modificación y no se sabe dónde termina el texto nuevo,
    o cuando transcribe otra vez el párrafo entero.
    """
    if art.get("vigente_hasta"):
        return False
    texto, _ = separar_notas_editoriales(art.get("contenido_md") or "")
    parrafos = [normalizar_texto(p).lower() for p in texto.split("\n") if p.strip()]
    if any(a == b and len(a) >= 80 for a, b in zip(parrafos, parrafos[1:])):
        return True
    if "sin cierre de comillas" not in str(art.get("notas_fuente") or "") or art.get("id") in _REPETIDOS_EN_LA_LEY:
        return False
    inicios = [p[:45] for p in parrafos if len(p) > 25]
    return len(inicios) != len(set(inicios))


_ROTULO_ART_RE = re.compile(r"^\s*[\"“«]?\s*A\s?rt\S{0,2}[íi]culo\s*(\d+)(?:\s*-?\s*([A-Z]))?\s*[°º]?\s*\.\s*[-–—]", re.IGNORECASE)


def anio_de_norma(nombre: Any) -> int | None:
    """Año de «Ley 1676 de 2013» o de «Resolución SBS N° 1234-2020»; ``None`` si el nombre no lo dice («Ley N° 31112»)."""
    if m := re.search(r"\((?:UE|UE, Euratom)\)\s*((?:19|20)\d{2})/\d+", str(nombre or "")):  # la Unión Europea pone primero el año: 2019/2034
        return int(m.group(1))
    m = re.search(r"(?:\b(?:de|del)\s+|\d[-/])((?:19|20)\d{2})(?![\d.])", str(nombre or ""))
    return int(m.group(1)) if m else None


def articulo_tragado(art: dict[str, Any]) -> str | None:
    """Número del artículo siguiente de la misma norma que quedó metido dentro del texto de este, si lo hay."""
    propio = re.match(r"(\d+)", str(art.get("numero_articulo") or ""))
    if not propio or art.get("consolidacion") != "spij-automatica":
        return None
    lineas = [x for x in (art.get("contenido_md") or "").split("\n") if x.strip()]
    for ln in lineas[1:]:
        m = _ROTULO_ART_RE.match(ln)
        if m and (int(m.group(1)) == int(propio.group(1)) + 1 or (m.group(2) and m.group(1) == propio.group(1))):
            return m.group(1) + (f"-{m.group(2)}" if m.group(2) else "")
    return None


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


_SOLO_DEROGADO = re.compile(r"(?i)(?:.*\()?\s*(?:art[íi]culo\s+)?(?:derogad|suprimid|anulad)[oa]s?(?:\s+(?:por|según|mediante)\s[^\n]{5,260}?)?\s*\)?\s*\.?")


def dice_derogado(art: dict[str, Any]) -> bool:
    """En vigor según su ficha, pero su único texto es «(Derogado)»."""
    if art.get("vigente_hasta") or str(art.get("estado") or "VIGENTE").upper() != "VIGENTE":
        return False
    lineas = [x.strip(" *_") for x in (art.get("contenido_md") or "").split("\n") if x.strip()]
    sola = len(lineas) == 1 and ("(" in lineas[0] or re.match(r"(?i)(?:art[íi]culo )?derogad[oa] (?:por|según|mediante) .{0,120}\b(?:ley|decreto)\b", lineas[0]))
    return (len(lineas) == 2 or bool(sola)) and bool(_SOLO_DEROGADO.fullmatch(lineas[-1]))


def validate_vault_data(data: VaultData, *, completo: bool = False) -> list[str]:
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

    articulos_por_id = {a["id"]: a for a in data.articulos if isinstance(a.get("id"), str)}
    normas_por_id = {n["id"]: n for n in data.normas if isinstance(n.get("id"), str)}
    por_linaje: dict[str, list[dict[str, Any]]] = {}
    for a in articulos_por_id.values():
        lin = linaje_de(a)
        if lin:
            por_linaje.setdefault(lin, []).append(a)
    linajes = set(por_linaje)
    all_legal_nodes = norma_ids | articulo_ids | jur_ids | linajes
    sustituidas = _versiones_sustituidas(por_linaje)
    for a in data.aristas:  # la disposición de un TUO derogado continúa en el TUO que lo reemplazó
        if a.get("tipo") in {"CONTINUA_EN", "RENUMERADO_COMO"} and a.get("origen_id") not in sustituidas and \
                (articulos_por_id.get(a.get("origen_id")) or {}).get("vigente_hasta") and a.get("destino_id") in articulos_por_id:
            sustituidas[a["origen_id"]] = sustituidas.get(a["destino_id"], a["destino_id"])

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
        prefijo = str(nid).split("/", 1)[0]
        if prefijo not in JURISDICCIONES_VALIDAS:
            errors.append(f"Norma {nid}: el país '{prefijo}' no está registrado. Crea `paises/{prefijo}.yaml` (ver docs/PAISES.md).")
            continue
        if jur not in JURISDICCIONES_VALIDAS:
            errors.append(f"Norma {nid}: jurisdiccion inválida '{jur}'.")
        elif isinstance(nid, str) and not nid.startswith(f"{jur}/"):
            errors.append(f"Norma {nid}: jurisdiccion '{jur}' no coincide con el prefijo del ID.")
        piramide = get_piramide_for_jurisdiccion(jur)
        tipo = n.get("tipo_dispositivo")
        if tipo not in piramide:
            errors.append(f"Norma {nid}: tipo_dispositivo desconocido '{tipo}' para jurisdicción '{jur}'.")
        else:
            esperado = rango_esperado(n, normas_por_id)
            rango_actual = n.get("rango_jerarquico")
            if n.get("tuo_de") and n["tuo_de"] not in normas_por_id:
                errors.append(f"Norma {nid}: tuo_de apunta a una norma inexistente '{n['tuo_de']}'.")
            if externa := n.get("tuo_de_externa"):
                if externa in normas_por_id:
                    errors.append(f"Norma {nid}: la ley que ordena ({externa}) ya está en la base; use tuo_de en vez de tuo_de_externa.")
                elif esperado is None:
                    errors.append(f"Norma {nid}: tuo_de_externa debe ser el identificador de una ley, como pe/dl/728 (dice '{externa}').")
            if rango_actual is not None and esperado is not None and int(rango_actual) != esperado:
                motivo = (f"el TUO tiene el rango de la norma que ordena ({n.get('tuo_de') or n['tuo_de_externa']})" if n.get("tuo_de") or n.get("tuo_de_externa")
                          else f"tipo_dispositivo '{tipo}'")
                errors.append(
                    f"Norma {nid}: rango_jerarquico ({rango_actual}) inconsistente con {motivo} (esperado {esperado})."
                )
        encabezado = normalizar_texto(str(n.get("encabezado_oficial") or "")).lower()
        for fe in n.get("fundamentos_externos") or []:
            if not isinstance(fe, dict) or not fe.get("norma") or not fe.get("cita"):
                errors.append(f"Norma {nid}: cada fundamento_externo requiere `norma` y `cita` literal.")
            elif normalizar_texto(str(fe["cita"])).lower() not in encabezado:
                errors.append(f"Norma {nid}: la cita del fundamento externo '{fe['norma']}' no aparece en `encabezado_oficial`.")
        _safe_parse_date(n.get("fecha_publicacion"), f"Norma {nid}", "fecha_publicacion", errors)
        _safe_parse_date(n.get("fecha_ultima_modificacion"), f"Norma {nid}", "fecha_ultima_modificacion", errors)
        _safe_parse_date(n.get("fecha_auditoria_fuente"), f"Norma {nid}", "fecha_auditoria_fuente", errors)
        v_desde = _safe_parse_date(n.get("vigente_desde"), f"Norma {nid}", "vigente_desde", errors)
        v_hasta = _safe_parse_date(n.get("vigente_hasta"), f"Norma {nid}", "vigente_hasta", errors)
        if v_desde and v_hasta and v_desde > v_hasta:
            errors.append(f"Norma {nid}: vigente_desde ({v_desde}) > vigente_hasta ({v_hasta}).")
        for mat in (n.get("materias") or []):
            if mat not in materia_ids:
                errors.append(f"Norma {nid}: materia inexistente '{mat}'.")

    # 3. Artículos
    for a in data.articulos:
        aid = a.get("id")
        if dentro := articulo_tragado(a):
            errors.append(f"Artículo {aid}: lleva dentro el artículo {dentro} de la misma norma; sepáralos.")
        if dice_derogado(a):
            errors.append(f"Artículo {aid}: figura en vigor y su texto solo dice que está derogado; ponle la fecha en que dejó de regir.")
        if parrafos_mezclados(a):
            errors.append(f"Artículo {aid}: su texto vigente repite párrafos (el anterior y el que lo reemplazó); compáralo con la fuente oficial.")
        if a.get("norma_id") not in norma_ids:
            errors.append(f"Artículo {aid}: norma_id inexistente '{a.get('norma_id')}'.")
        v_desde = _safe_parse_date(a.get("vigente_desde"), f"Artículo {aid}", "vigente_desde", errors)
        v_hasta = _safe_parse_date(a.get("vigente_hasta"), f"Artículo {aid}", "vigente_hasta", errors)
        if v_desde and v_hasta and v_desde > v_hasta:
            errors.append(f"Artículo {aid}: rango de vigencia inválido.")
        anio = anio_de_norma(a.get("version_introducida_por"))
        if v_desde and anio and v_desde.year < anio:
            errors.append(f"Artículo {aid}: rige desde {v_desde.isoformat()}, antes de que existiera la norma que lo introdujo ({a['version_introducida_por']}).")
        if isinstance(aid, str) and "@" in aid and v_desde is not None:
            id_date_str = aid.rsplit("@", 1)[-1]
            if id_date_str != v_desde.isoformat():
                errors.append(
                    f"Artículo {aid}: sufijo de fecha '@{id_date_str}' no coincide con vigente_desde ({v_desde.isoformat()})."
                )
        for mat in a.get("materias", []):
            if mat not in materia_ids:
                errors.append(f"Artículo {aid}: materia inexistente '{mat}'.")

    # 3b. Linaje y vigencia por disposición (detecta dos versiones "vigentes" en paralelo, como el TUO 2019 vs 2026)
    for lin, versiones in por_linaje.items():
        explicit = [v for v in versiones if v.get("linaje_id")]
        for v in explicit:
            if not CANONICAL_ID_PATTERNS["linaje"].match(str(v["linaje_id"])) or not str(v["linaje_id"]).startswith(f"{v.get('norma_id')}/prov/"):
                errors.append(f"Artículo {v['id']}: linaje_id '{v['linaje_id']}' inválido (esperado '{v.get('norma_id')}/prov/<n>').")
        orden = sorted(versiones, key=lambda r: str(r.get("vigente_desde") or ""))
        for prev, nxt in zip(orden, orden[1:]):
            ph = _safe_parse_date(prev.get("vigente_hasta"), f"Artículo {prev['id']}", "vigente_hasta", [])
            nd = _safe_parse_date(nxt.get("vigente_desde"), f"Artículo {nxt['id']}", "vigente_desde", [])
            if nd and (ph is None or ph >= nd):
                errors.append(
                    f"Linaje {lin}: la versión {prev['id']} sigue abierta (vigente_hasta={prev.get('vigente_hasta')}) "
                    f"aunque {nxt['id']} rige desde {nd}. Cierre la versión anterior (vigente_hasta) y márquela SUSTITUIDO."
                )

    # 4. Aristas
    for ar in data.aristas:
        arid = ar.get("id")
        if ar.get("origen_id") not in all_legal_nodes:
            errors.append(f"Arista {arid}: origen_id inexistente '{ar.get('origen_id')}'.")
        if ar.get("destino_id") not in all_legal_nodes:
            errors.append(f"Arista {arid}: destino_id inexistente '{ar.get('destino_id')}'.")
        if ar.get("tipo") not in TIPOS_ARISTA_VALIDOS:
            errors.append(f"Arista {arid}: tipo inválido '{ar.get('tipo')}'.")
        if ar.get("nivel_confianza") not in NIVELES_CONFIANZA_GRAFO:
            errors.append(f"Arista {arid}: nivel_confianza inválido '{ar.get('nivel_confianza')}'.")
        if ar.get("alcance_declarado") and ar["alcance_declarado"] not in ALCANCES_ARISTA:
            errors.append(f"Arista {arid}: alcance inválido '{ar['alcance_declarado']}'.")
        if ar.get("ancla_en") and ar["ancla_en"] not in ANCLA_EN:
            errors.append(f"Arista {arid}: ancla_en inválido '{ar['ancla_en']}'.")
        if ar.get("derivada"):
            errors.append(f"Arista {arid}: las aristas derivadas por el parser no se persisten en vault/ (se recalculan al compilar).")

    # 4b. Contenido vigente no puede apuntar a versiones sustituidas (salvo relaciones históricas declaradas)
    for ar in data.aristas:
        extremos = [x for x in (ar.get("origen_id"), ar.get("destino_id")) if x in sustituidas]
        if ar.get("tipo") in TIPOS_ARISTA_EVENTO:
            extremos = []  # describen el cambio mismo: apuntan legítimamente a la versión modificada/derogada
        if extremos and not ar.get("vigencia_historica"):
            for x in extremos:
                errors.append(
                    f"Arista {ar.get('id')}: apunta a la versión sustituida '{x}' (hoy rige '{sustituidas[x]}'). "
                    "Actualícela a la versión vigente o declare `vigencia_historica: true` si describe el pasado."
                )
        if ar.get("vigencia_historica") and not extremos:
            errors.append(f"Arista {ar.get('id')}: `vigencia_historica: true` pero ninguno de sus extremos es una versión sustituida.")
        if ar.get("nivel_confianza") == "llm" and ar.get("ancla_texto") and ar.get("ancla_en") in {"origen", "destino"}:
            nodo = articulos_por_id.get(ar.get(f"{ar['ancla_en']}_id"))
            if nodo and normalizar_texto(ar["ancla_texto"]) not in normalizar_texto(separar_notas_editoriales(nodo.get("contenido_md") or "")[0]):
                errors.append(f"Arista {ar.get('id')}: ancla_texto no aparece literalmente en el texto oficial de {nodo['id']}.")
        # 4c. Relaciones que afirman "el texto lo dice" deben ser trazables: artículo de origen + cita literal
        if ar.get("tipo") in TIPOS_REQUIEREN_ANCLA and ar.get("nivel_confianza") != "parser":
            origen = str(ar.get("origen_id") or "")
            implicita = ar.get("ancla_en") == "ninguna"  # relación implícita declarada: sin cita, con justificación
            if implicita:
                if not str(ar.get("justificacion") or "").strip():
                    errors.append(f"Arista {ar.get('id')}: relación implícita (`ancla_en: ninguna`) sin justificación.")
            elif "/art/" not in origen:
                errors.append(
                    f"Arista {ar.get('id')}: una relación {ar.get('tipo')} debe partir del artículo que la contiene, "
                    f"no de la norma entera ('{origen}'). Indique el artículo y cite su texto en `ancla_texto`."
                )
            elif not str(ar.get("ancla_texto") or "").strip():
                errors.append(
                    f"Arista {ar.get('id')}: falta `ancla_texto`: cite literalmente el fragmento del artículo de origen "
                    f"donde se produce la relación {ar.get('tipo')}."
                )
            else:
                origen = str(ar.get("destino_id") or "") if ar.get("ancla_en") == "destino" else origen
                nodo = articulos_por_id.get(origen)
                texto_origen = normalizar_texto(separar_notas_editoriales((nodo or {}).get("contenido_md") or "")[0]).lower()
                if nodo and normalizar_texto(ar["ancla_texto"]).lower() not in texto_origen:
                    errors.append(f"Arista {ar.get('id')}: ancla_texto no aparece literalmente en el texto oficial de {origen}.")
        # 4d. Fundamento normativo: cita literal del encabezado (o artículo) de origen, en una norma de rango
        #     igual o superior, en la versión que regía cuando se dictó la norma de origen.
        if ar.get("tipo") == "SE_FUNDAMENTA_EN":
            _check_fundamento(ar, normas_por_id, articulos_por_id, errors)
    for ant in data.antinomias:
        if ant.get("estado") == "resuelta" or ant.get("vigencia_historica"):
            continue
        for k in ("norma_a_id", "norma_b_id"):
            if ant.get(k) in sustituidas:
                errors.append(
                    f"Antinomia {ant.get('id')}: {k} apunta a la versión sustituida '{ant[k]}' (hoy rige '{sustituidas[ant[k]]}'). "
                    "Un análisis vigente debe citar el texto vigente."
                )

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
        if ant.get("nivel_confianza") not in NIVELES_CONFIANZA_GRAFO:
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
        emitida = _safe_parse_date(j.get("fecha_resolucion"), f"Jurisprudencia {jid}", "fecha_resolucion", errors)
        publicada = _safe_parse_date(j.get("fecha_publicacion"), f"Jurisprudencia {jid}", "fecha_publicacion", errors)
        if emitida and publicada and publicada < emitida:
            errors.append(f"Jurisprudencia {jid}: se publicó ({publicada}) antes de emitirse ({emitida}); revisa ambas fechas.")
        for ref in j.get("articulos_vinculados", []):
            if ref not in (norma_ids | articulo_ids):
                errors.append(f"Jurisprudencia {jid}: artículo/norma inexistente '{ref}'.")
        for c in j.get("citas_articulos", []) or []:
            vid, lin = c.get("articulo_version_id"), c.get("linaje_id")
            if vid and vid not in articulo_ids:
                errors.append(f"Jurisprudencia {jid}: citas_articulos.articulo_version_id inexistente '{vid}'.")
            if not vid and not lin:
                errors.append(f"Jurisprudencia {jid}: cada cita debe indicar articulo_version_id o linaje_id.")
            # El núcleo guarda de muchas leyes solo la ficha: sus artículos están en la base publicada, y ahí los comprueba revisar_aporte
            if lin and lin not in linajes and (completo or lin.split("/prov/", 1)[0] not in norma_ids):
                errors.append(f"Jurisprudencia {jid}: linaje_id '{lin}' no corresponde a ninguna versión ingestada.")
            if vid and lin and vid in articulos_por_id and linaje_de(articulos_por_id[vid]) != lin:
                errors.append(f"Jurisprudencia {jid}: la versión '{vid}' no pertenece al linaje '{lin}'.")
            fr = parse_iso_date(j.get("fecha_resolucion")) if j.get("fecha_resolucion") else None
            vd = parse_iso_date(articulos_por_id[vid].get("vigente_desde")) if vid in articulos_por_id else None
            if fr and vd and vd > fr:
                errors.append(
                    f"Jurisprudencia {jid}: anacronismo — la sentencia ({fr}) no pudo interpretar la versión '{vid}' "
                    f"(vigente desde {vd}). Ancle la cita al linaje o a la versión vigente en la fecha de la resolución."
                )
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

    # 8. Wiki
    from .wiki import RELACIONES_WIKI, extraer_citas_literales, revisar_citas

    seen_wiki: set[str] = set()
    for w in data.wiki:
        wid = w.get("id")
        if not isinstance(wid, str) or not CANONICAL_ID_PATTERNS["wiki"].match(wid):
            errors.append(f"Wiki en '{w.get('_source_file')}': id inválido '{wid}' (esperado wiki/<slug>).")
            continue
        if wid in seen_wiki:
            errors.append(f"Wiki duplicada: '{wid}'.")
        seen_wiki.add(wid)
        if w.get("slug") and wid != f"wiki/{w['slug']}":
            errors.append(f"Wiki {wid}: slug '{w['slug']}' no coincide con el id.")
        if w.get("estado") not in ESTADOS_WIKI:
            errors.append(f"Wiki {wid}: estado inválido '{w.get('estado')}'.")
        if w.get("nivel_confianza") not in NIVELES_CONFIANZA_GRAFO:
            errors.append(f"Wiki {wid}: nivel_confianza inválido '{w.get('nivel_confianza')}'.")
        for mat in w.get("materias", []) or []:
            if mat not in materia_ids:
                errors.append(f"Wiki {wid}: materia inexistente '{mat}'.")
        for rel in w.get("wikis_relacionadas", []) or []:
            rel_id = rel if isinstance(rel, str) else (rel.get("id") if isinstance(rel, dict) else None)
            if not isinstance(rel_id, str) or not CANONICAL_ID_PATTERNS["wiki"].match(rel_id):
                errors.append(f"Wiki {wid}: wikis_relacionadas contiene id inválido '{rel_id}' (esperado wiki/<slug>).")
            if isinstance(rel, dict) and rel.get("relacion") and rel["relacion"] not in RELACIONES_WIKI:
                errors.append(f"Wiki {wid}: wikis_relacionadas relación inválida '{rel['relacion']}'.")
        for col in w.get("colaboradores", []) or []:
            if not isinstance(col, dict) or not str(col.get("nombre") or "").strip():
                errors.append(f"Wiki {wid}: cada colaborador debe ser un objeto con 'nombre' no vacío.")
                continue
            curl = str(col.get("url") or "").strip()
            if curl and not curl.startswith(("http://", "https://")):
                errors.append(f"Wiki {wid}: colaborador '{col.get('nombre')}' tiene url inválida (debe iniciar con http:// o https://).")
        for cid, cita in extraer_citas_literales(w.get("contenido_md") or ""):
            art = articulos_por_id.get(cid)
            if art is None:
                errors.append(f"Wiki {wid}: cita literal a un artículo inexistente '{cid}'.")
            else:
                from .wiki import verificar_cita_literal

                if not verificar_cita_literal(cita, art.get("contenido_md") or ""):
                    errors.append(f"Wiki {wid}: la cita literal atribuida a {cid} no coincide con el texto oficial (no se admite paráfrasis como cita).")

        errors.extend(
            f"Wiki {wid}: {e}"
            for e in revisar_citas(w.get("contenido_md") or "", w.get("citas"), lambda i: (articulos_por_id.get(i) or {}).get("contenido_md"), completo=completo)
        )

    # 9. Observaciones públicas
    from .observaciones import validar_observacion

    seen_obs: set[str] = set()
    for o in data.observaciones:
        errors.extend(validar_observacion(o))
        if o.get("visibilidad") != "publica":
            errors.append(f"Observación {o.get('id')}: en vault/ solo se admiten observaciones públicas (visibilidad: publica).")
        if o.get("id") in seen_obs:
            errors.append(f"Observación duplicada: '{o.get('id')}'.")
        seen_obs.add(o.get("id"))

    # 10. Supresiones de aristas derivadas
    for s in data.supresiones:
        if not str(s.get("id", "")).startswith(("arista/intra/", "arista/ref/")):
            errors.append(f"Supresión '{s.get('id')}': solo se suprimen aristas derivadas (arista/intra/… o arista/ref/…).")
        if not s.get("motivo_supresion"):
            errors.append(f"Supresión '{s.get('id')}': falta motivo_supresion.")

    return errors


TIPOS_REQUIEREN_ANCLA = {
    "REMITE_A", "EXCEPCIONA", "APLICA_SUPLETORIAMENTE", "DEFINE_TERMINO", "MODULA_APLICACION",
    "DELIMITA_AMBITO", "ENCARGA_REGLAMENTACION",
}

def _norma_de(nid: str, normas_por_id: dict[str, dict[str, Any]], articulos_por_id: dict[str, dict[str, Any]]):
    if nid in normas_por_id:
        return normas_por_id[nid]
    art = articulos_por_id.get(nid)
    return normas_por_id.get(art.get("norma_id")) if art else None


def _check_fundamento(ar, normas_por_id, articulos_por_id, errors: list[str]) -> None:
    arid, origen, destino = ar.get("id"), str(ar.get("origen_id") or ""), str(ar.get("destino_id") or "")
    if ar.get("via") not in VIAS_FUNDAMENTO:
        errors.append(f"Arista {arid}: SE_FUNDAMENTA_EN requiere `via` válida ({', '.join(sorted(VIAS_FUNDAMENTO))}).")
    cita = normalizar_texto(str(ar.get("ancla_texto") or "")).lower()
    if not cita:
        errors.append(f"Arista {arid}: falta `ancla_texto`: cite literalmente dónde la norma invoca su fundamento.")
    else:
        if origen in normas_por_id:
            texto, donde = normas_por_id[origen].get("encabezado_oficial") or "", "el encabezado oficial (`encabezado_oficial`)"
        else:
            texto = separar_notas_editoriales((articulos_por_id.get(origen) or {}).get("contenido_md") or "")[0]
            donde = "el texto del artículo de origen"
        if cita not in normalizar_texto(texto).lower():
            errors.append(f"Arista {arid}: ancla_texto no aparece literalmente en {donde} de {origen}.")
    n_o, n_d = _norma_de(origen, normas_por_id, articulos_por_id), _norma_de(destino, normas_por_id, articulos_por_id)
    if n_o and n_d and n_o.get("rango_jerarquico") is not None and n_d.get("rango_jerarquico") is not None:
        if int(n_d["rango_jerarquico"]) > int(n_o["rango_jerarquico"]):
            errors.append(
                f"Arista {arid}: {n_o['id']} (rango {n_o['rango_jerarquico']}) no puede fundarse en "
                f"{n_d['id']} (rango {n_d['rango_jerarquico']}), de rango inferior."
            )
    art_d = articulos_por_id.get(destino)
    fecha = str((n_o or {}).get("fecha_publicacion") or "")
    if art_d and fecha:
        desde, hasta = str(art_d.get("vigente_desde") or ""), str(art_d.get("vigente_hasta") or "")
        if (desde and fecha < desde) or (hasta and fecha > hasta):
            errors.append(
                f"Arista {arid}: {destino} no regía cuando se dictó {n_o['id']} ({fecha}); "
                "apunte a la versión del artículo vigente en esa fecha."
            )


TIPOS_ARISTA_EVENTO = {
    "MODIFICA", "DEROGA_EXPRESAMENTE", "DEROGA_TACITAMENTE", "SISTEMATIZA_TUO", "RENUMERADO_COMO", "CONTINUA_EN",
    "DECLARA_INCONSTITUCIONAL", "INCORPORA", "FIJA_PRECEDENTE",
    "SE_FUNDAMENTA_EN",  # apunta a la versión que regía al dictarse la norma (hecho histórico)
}


def _versiones_sustituidas(por_linaje: dict[str, list[dict[str, Any]]]) -> dict[str, str]:
    """{version_id: version_que_hoy_rige} para versiones cerradas que tienen sucesora en su linaje."""
    from datetime import date

    hoy = date.today().isoformat()
    out: dict[str, str] = {}
    for versiones in por_linaje.values():
        orden = sorted(versiones, key=lambda r: str(r.get("vigente_desde") or ""))
        vigente = next(
            (v["id"] for v in reversed(orden)
             if str(v.get("vigente_desde") or "") <= hoy and (not v.get("vigente_hasta") or str(v["vigente_hasta"]) >= hoy)
             and str(v.get("estado", "")).upper() not in ESTADOS_ARTICULO_NO_VIGENTE),
            None,
        )
        if not vigente:
            continue
        for v in orden:
            if v["id"] != vigente and (v.get("vigente_hasta") or str(v.get("estado", "")).upper() in ESTADOS_ARTICULO_NO_VIGENTE):
                out[v["id"]] = vigente
    return out


def validate_vault(vault_dir: Path, *, completo: bool = False) -> list[str]:
    """`completo`: el corpus trae todas las normas enteras, así que citar un artículo que no está es un error."""
    return validate_vault_data(load_vault(vault_dir), completo=completo)
