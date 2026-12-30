"""Consultas de solo lectura de la v0.3 (expansión de contexto, concepto, vacíos, tareas para el agente).

Filosofía: el servidor entrega CONTEXTO COMPLETO y DETERMINISTA; el agente MCP hace el análisis fino.
Todo lo que el parser no puede decidir se le entrega al agente como tarea (`tareas_para_agente`), con las
llamadas sugeridas al conector oficial (SPIJ MCP, etc.) y a la tool de IusGraph que recibe el resultado.
"""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from .intra.definiciones import normalizar_termino
from .models import is_active_at_date, separar_notas_editoriales
from .observaciones import LocalStore

DIAS_AUDITORIA = 90
PRIORIDADES = ("P1_excepciones", "P2_modulaciones", "P3_definiciones", "P4_ambito", "P5_remisiones_integradoras", "P6_remisiones_referenciales")


def _conn(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    return conn


def _art(conn: sqlite3.Connection, aid: str) -> dict[str, Any] | None:
    r = conn.execute("SELECT payload_json FROM articulos WHERE id = ?", (aid,)).fetchone()
    return json.loads(r[0]) if r else None


def _version_en_fecha(conn: sqlite3.Connection, aid: str, fecha: str | None) -> dict[str, Any] | None:
    """Si `aid` no rige en `fecha`, devuelve la versión del mismo linaje que sí rige."""
    art = _art(conn, aid)
    if art is None or not fecha:
        return art
    if is_active_at_date(art.get("vigente_desde"), art.get("vigente_hasta"), fecha):
        return art
    from .linajes import version_que_rige

    return version_que_rige(conn, aid, fecha) or art


def _obs(conn: sqlite3.Connection, ids: list[str], store: LocalStore | None) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    ids = [i for i in ids if i]
    if not ids:
        return out
    ph = ",".join("?" * len(ids))
    try:
        for r in conn.execute(f"SELECT payload_json, estado_anclaje FROM observaciones WHERE vigente = 1 AND (target_id IN ({ph}) OR linaje_id IN ({ph}))", ids * 2):
            o = json.loads(r[0])
            o["estado_anclaje"] = r[1]
            o["etiqueta"] = "pública"
            out.append(o)
    except sqlite3.OperationalError:
        pass
    if store is not None:
        for o in store.listar(target_ids=ids, linajes=ids):
            o["etiqueta"] = "tu nota (local)"
            out.insert(0, o)
    return out


def limpiar_sangria(texto: str) -> str:
    """Quita sangrías heredadas del HTML de origen (no cambia palabras): '\n      13.2 …' -> '\n13.2 …'."""
    t = re.sub(r"[ \t]+\n", "\n", texto or "")
    t = re.sub(r"\n[ \t]+", "\n", t)
    return re.sub(r"\n{3,}", "\n\n", t).strip()


def por_comprobar(articulo: dict[str, Any]) -> str | None:
    """Lo que falta comprobar de un artículo, para que nadie lo cite creyendo que todo está cotejado."""
    if not articulo.get("requiere_cotejo"):
        return None
    return "Por comprobar: " + str(articulo.get("nota_vigencia") or "un programa armó esta redacción con las notas de la fuente. Compárela con el texto oficial antes de citarla.")


def _texto(art: dict[str, Any], max_chars: int) -> str:
    normativo, _ = separar_notas_editoriales(art.get("contenido_md") or "")
    normativo = limpiar_sangria(normativo)
    if len(normativo) <= max_chars:
        return normativo
    corte = normativo.rfind("\n", 0, max_chars)
    corte = corte if corte > max_chars * 0.7 else max_chars
    return normativo[:corte] + " […]"


# ----------------------------------------------------------------------------------------------------------------
def expandir_contexto(
    db_path: Path,
    articulo: dict[str, Any],
    fecha: str | None = None,
    nivel: str = "esencial",
    max_chars: int = 12000,
    store: LocalStore | None = None,
) -> dict[str, Any]:
    """BFS con prioridades sobre aristas intra/inter: excepciones > modulaciones > definiciones > ámbito > remisiones."""
    conn = _conn(db_path)
    aid = articulo["id"]
    presupuesto = max(0, max_chars - len(articulo.get("contenido_md") or ""))
    vistos = {aid}
    items: list[dict[str, Any]] = []
    truncado = False

    def agregar(nodo_id: str, motivo: str, prioridad: str, arista: dict[str, Any] | None, ruta: list[str]) -> dict[str, Any] | None:
        nonlocal presupuesto, truncado
        v = _version_en_fecha(conn, nodo_id, fecha)
        if v is None or v["id"] in vistos:
            return None
        vistos.add(v["id"])
        texto = _texto(v, 2500)
        incluye = len(texto) <= presupuesto
        if incluye:
            presupuesto -= len(texto)
        else:
            truncado = True
        item = {
            "id": v["id"], "norma_id": v.get("norma_id"), "numero_articulo": v.get("numero_articulo"),
            "titulo_articulo": v.get("titulo_articulo"), "motivo": motivo, "prioridad": prioridad, "ruta": ruta,
            "nivel_confianza": (arista or {}).get("nivel_confianza", "parser"),
            "arista_id": (arista or {}).get("id"), "ancla_texto": (arista or {}).get("ancla_texto"),
            "texto": texto if incluye else None,
        }
        if v["id"] != nodo_id:
            item["nota_vigencia"] = f"La arista apunta a {nodo_id}; a la fecha consultada rige {v['id']}."
        items.append(item)
        return item

    def aristas(sql: str, params: tuple) -> list[dict[str, Any]]:
        try:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]
        except sqlite3.OperationalError:
            return []

    cols = "id, origen_id, destino_id, tipo, subtipo, fuerza, nivel_confianza, ancla_texto, alcance"
    # P1 excepciones (ambos sentidos, profundidad 2)
    frontera = [aid]
    for prof in range(2):
        siguiente = []
        for nid in frontera:
            for a in aristas(f"SELECT {cols} FROM aristas WHERE tipo = 'EXCEPCIONA' AND estado = 'activa' AND (origen_id = ? OR destino_id = ?)", (nid, nid)):
                otro = a["destino_id"] if a["origen_id"] == nid else a["origen_id"]
                motivo = f"{'establece una excepción a' if a['origen_id'] == nid else 'excepciona a'} {nid.split('/art/')[-1]}"
                if agregar(otro, motivo, PRIORIDADES[0], a, [nid, otro]):
                    siguiente.append(otro)
        frontera = siguiente
    # P2 modulaciones entrantes (suspensiones, transitorias)
    for a in aristas(f"SELECT {cols} FROM aristas WHERE tipo = 'MODULA_APLICACION' AND estado = 'activa' AND destino_id = ?", (aid,)):
        agregar(a["origen_id"], f"modula la aplicación ({a.get('subtipo') or 's/subtipo'})", PRIORIDADES[1], a, [a["origen_id"], aid])
    # P3 definiciones usadas en el artículo
    definiciones_usadas = []
    texto_norm = " " + normalizar_termino(_texto(articulo, 100000)) + " "
    try:
        defs = conn.execute(
            "SELECT articulo_id, termino, termino_normalizado, variantes_json, fragmento, es_alias_normativo FROM definiciones WHERE norma_id = ?",
            (articulo.get("norma_id"),),
        ).fetchall()
    except sqlite3.OperationalError:
        defs = []
    for d in defs:
        if d["articulo_id"] == aid or d["es_alias_normativo"]:
            continue
        variantes = json.loads(d["variantes_json"] or "[]") or [d["termino_normalizado"]]
        usos = sum(len(re.findall(rf"(?<![\w]){re.escape(v)}(?![\w])", texto_norm)) for v in variantes)
        if usos:
            definiciones_usadas.append({"termino": d["termino"], "definido_en": d["articulo_id"], "fragmento": d["fragmento"], "usos": usos})
    for d in sorted(definiciones_usadas, key=lambda x: -x["usos"])[:8]:
        agregar(d["definido_en"], f"define '{d['termino']}' (usado {d['usos']} vez/veces)", PRIORIDADES[2], None, [d["definido_en"], aid])
    # P4 ámbito estructural
    for a in aristas(f"SELECT {cols} FROM aristas WHERE tipo = 'DELIMITA_AMBITO' AND estado = 'activa' AND destino_id IN (SELECT id FROM estructura WHERE articulos_json LIKE ?)", (f'%"{aid}"%',)):
        agregar(a["origen_id"], "delimita el ámbito del capítulo/título que contiene al artículo", PRIORIDADES[3], a, [a["origen_id"], a["destino_id"]])
    # P5 remisiones integradoras (profundidad 2) / P6 referenciales (profundidad 1)
    if nivel in ("esencial", "amplio"):
        frontera = [aid]
        for prof in range(2 if nivel == "amplio" else 1):
            siguiente = []
            for nid in frontera:
                for a in aristas(f"SELECT {cols} FROM aristas WHERE tipo = 'REMITE_A' AND estado = 'activa' AND origen_id = ? AND (fuerza = 'integradora' OR fuerza IS NULL)", (nid,)):
                    if agregar(a["destino_id"], "remisión integradora" if a.get("fuerza") else "remisión (fuerza por clasificar)", PRIORIDADES[4], a, [nid, a["destino_id"]]):
                        siguiente.append(a["destino_id"])
            frontera = siguiente
    if nivel == "amplio":
        for a in aristas(f"SELECT {cols} FROM aristas WHERE tipo = 'REMITE_A' AND estado = 'activa' AND origen_id = ? AND fuerza = 'referencial'", (aid,)):
            agregar(a["destino_id"], "remisión referencial", PRIORIDADES[5], a, [aid, a["destino_id"]])

    try:
        no_res = [dict(r) for r in conn.execute("SELECT texto_referencia, motivo, norma_destino_id, regla_parser FROM referencias_no_resueltas WHERE origen_id = ?", (aid,)).fetchall()]
    except sqlite3.OperationalError:
        no_res = []
    advertencias = [por_comprobar(articulo)] if por_comprobar(articulo) else []
    if str(articulo.get("estado", "")).upper() in {"SUSTITUIDO", "DEROGADO", "INCONSTITUCIONAL", "MODIFICADO"} or articulo.get("vigente_hasta"):
        vigente = _version_en_fecha(conn, aid, date.today().isoformat())
        if vigente and vigente["id"] != aid:
            advertencias.append(f"Esta versión NO es la vigente hoy: rige {vigente['id']}. Cítela solo para hechos ocurridos entre {articulo.get('vigente_desde')} y {articulo.get('vigente_hasta')}.")
    observaciones = _obs(conn, [aid, articulo.get("linaje_id")] + [i["id"] for i in items], store)
    for o in observaciones:
        if o.get("tipo") == "alerta_vigencia":
            advertencias.append(f"Observación de alerta de vigencia ({o.get('etiqueta')}): {str(o.get('contenido_md'))[:200]}")
    conn.close()
    return {
        "contexto_expandido": items,
        "definiciones_usadas": definiciones_usadas,
        "observaciones": observaciones,
        "completitud": {
            "truncado_por_presupuesto": truncado,
            "referencias_no_resueltas": no_res,
            "advertencias": advertencias,
            "nota": "Lo que no está aquí no está en el grafo: dilo en la respuesta en vez de asumirlo.",
        },
    }


# ----------------------------------------------------------------------------------------------------------------
def buscar_jurisprudencia(
    db_path: Path,
    texto: str | None = None,
    norma_id: str | None = None,
    materia_id: str | None = None,
    jurisdiccion: str | None = None,
    organo: str | None = None,
    solo_vinculante: bool = False,
    limite: int = 10,
) -> dict[str, Any]:
    """Resoluciones y sentencias por texto, norma, materia, país u órgano (más recientes primero; con texto, por relevancia)."""
    from .jurisdicciones import sin_tildes

    conn = _conn(db_path)
    orden: dict[str, int] | None = None
    if texto and texto.strip():
        palabras = [p for p in re.findall(r"\w+", texto) if len(p) > 2 or p.isdigit()]
        orden = {}
        for union in (" AND ", " OR "):  # primero todo lo pedido; si no hay, lo que más se parezca
            if palabras and not orden:
                consulta = union.join(f'"{p}"*' for p in palabras)
                filas = conn.execute("SELECT id FROM jurisprudencia_fts WHERE jurisprudencia_fts MATCH ? ORDER BY rank", (consulta,))
                orden = {r[0]: i for i, r in enumerate(filas)}
    citas: dict[str, set[str]] = {}
    for jid, lin in conn.execute("SELECT jur_id, linaje_id FROM jur_citas WHERE linaje_id IS NOT NULL"):
        citas.setdefault(jid, set()).add(str(lin).split("/prov/", 1)[0])
    out = []
    for (payload,) in conn.execute("SELECT payload_json FROM jurisprudencia ORDER BY fecha_resolucion DESC, id"):
        j = json.loads(payload)
        normas = {str(a).split("/art/", 1)[0] for a in j.get("articulos_vinculados") or []} | citas.get(j["id"], set())
        vinculante = j.get("es_precedente_vinculante") in (True, 1, "true", "True")
        if (orden is not None and j["id"] not in orden) or (norma_id and norma_id not in normas) or (solo_vinculante and not vinculante):
            continue
        if jurisdiccion and not j["id"].startswith(f"{jurisdiccion}/"):
            continue
        if materia_id and not any(m == materia_id or str(m).startswith(f"{materia_id}/") for m in j.get("materias") or []):
            continue
        if organo and sin_tildes(organo).lower() not in sin_tildes(f"{j.get('organo')} {j.get('organo_codigo')}").lower():
            continue
        out.append({
            "id": j["id"], "organo": j.get("organo"), "expediente": j.get("expediente"), "resolucion": j.get("resolucion"),
            "fecha_resolucion": j.get("fecha_resolucion"), "es_precedente_vinculante": vinculante,
            "fuerza_vinculante": j.get("fuerza_vinculante"), "estado_doctrina": j.get("estado_doctrina"),
            "ratio_decidendi_resumen": j.get("ratio_decidendi_resumen") or j.get("ratio_decidendi"),
            "normas": sorted(normas), "url_oficial": j.get("url_oficial"),
        })
    conn.close()
    if orden is not None:
        out.sort(key=lambda x: orden[x["id"]])
    res: dict[str, Any] = {"total": len(out), "jurisprudencia": out[:max(1, limite)]}
    if not out:
        res["nota"] = "Sin resultados en el grafo. No significa que no exista jurisprudencia: puede no estar cargada."
    return res


def jurisprudencia_por_linaje(db_path: Path, linaje_id: str | None, version_id: str | None = None) -> list[dict[str, Any]]:
    if not linaje_id:
        return []
    conn = _conn(db_path)
    out = []
    try:
        filas_raw = conn.execute("SELECT DISTINCT jur_id, articulo_version_id, numeracion_citada, efecto FROM jur_citas WHERE linaje_id = ?", (linaje_id,)).fetchall()
    except sqlite3.OperationalError:
        filas_raw = []
    # Deduplicar por jur_id prefiriendo la cita más rica (con numeracion_citada y articulo_version_id)
    mejor_por_jur: dict[str, Any] = {}
    for f in filas_raw:
        jid = f["jur_id"]
        prev = mejor_por_jur.get(jid)
        score_f = (bool(f["numeracion_citada"]), bool(f["articulo_version_id"]))
        score_p = (bool(prev["numeracion_citada"]), bool(prev["articulo_version_id"])) if prev else (False, False)
        if prev is None or score_f > score_p:
            mejor_por_jur[jid] = f
    filas = list(mejor_por_jur.values())
    for f in filas:
        r = conn.execute("SELECT payload_json FROM jurisprudencia WHERE id = ?", (f["jur_id"],)).fetchone()
        if not r:
            continue
        j = json.loads(r[0])
        cont = None
        if version_id:
            c = conn.execute("SELECT continuidad, similitud FROM jur_continuidad WHERE jur_id = ? AND version_posterior_id = ?", (f["jur_id"], version_id)).fetchone()
            cont = dict(c) if c else ({"continuidad": "misma_version"} if f["articulo_version_id"] == version_id else None)
        out.append({
            "id": j["id"], "organo": j.get("organo"), "expediente": j.get("expediente"), "fecha_resolucion": j.get("fecha_resolucion"),
            "fuerza_vinculante": j.get("fuerza_vinculante"), "estado_doctrina": j.get("estado_doctrina"),
            "version_interpretada": f["articulo_version_id"], "numeracion_citada": f["numeracion_citada"], "efecto": f["efecto"],
            "continuidad_con_version_consultada": cont,
            "ratio_decidendi_resumen": j.get("ratio_decidendi_resumen") or j.get("ratio_decidendi"),
        })
    conn.close()
    return sorted(out, key=lambda j: str(j.get("fecha_resolucion") or ""), reverse=True)


# ----------------------------------------------------------------------------------------------------------------
def detectar_vacios(
    db_path: Path,
    articulo_ids: list[str] | None = None,
    norma_id: str | None = None,
    limite: int = 50,
) -> dict[str, Any]:
    conn = _conn(db_path)
    conds, params = [], []
    if articulo_ids:
        conds.append(f"origen_id IN ({','.join('?' * len(articulo_ids))})")
        params += articulo_ids
    if norma_id:
        conds.append("origen_id LIKE ?")
        params.append(f"{norma_id}/art/%")
    sql = "SELECT * FROM referencias_no_resueltas" + (" WHERE " + " OR ".join(conds) if conds else "")
    try:
        filas = [dict(r) for r in conn.execute(sql, params).fetchall()]
    except sqlite3.OperationalError:
        filas = []
    conn.close()
    normas_faltantes: dict[str, list[str]] = {}
    articulos_faltantes: dict[str, set[str]] = {}
    ambiguas = []
    for f in filas:
        if f["motivo"] == "norma_no_ingestada" and f["norma_destino_id"]:
            normas_faltantes.setdefault(f["norma_destino_id"], []).append(f["origen_id"])
        elif f["motivo"] == "articulo_no_ingestado" and f["norma_destino_id"]:
            articulos_faltantes.setdefault(f["norma_destino_id"], set()).add(f.get("slug_buscado") or "?")
        else:
            ambiguas.append(f)
    vacios = []
    for nid, origenes in sorted(normas_faltantes.items(), key=lambda kv: -len(kv[1]))[:limite]:
        vacios.append({"tipo": "norma_no_ingestada", "norma_id": nid, "citada_por": sorted(set(origenes))[:10],
                       "sugerencia_conector": sugerencia_spij(nid)})
    for nid, slugs in sorted(articulos_faltantes.items(), key=lambda kv: -len(kv[1]))[:limite]:
        vacios.append({"tipo": "articulos_no_ingestados", "norma_id": nid, "articulos": sorted(slugs)[:40],
                       "sugerencia_conector": sugerencia_spij(nid)})
    return {"total_referencias_no_resueltas": len(filas), "vacios": vacios, "ambiguas": ambiguas[:limite]}


def sugerencia_spij(norma_id: str, id_spij: str | None = None) -> dict[str, Any] | None:
    """Con qué herramienta traer el texto oficial de una norma, y la llamada ya escrita."""
    s = _sugerencia(norma_id, id_spij)
    if s and s["servidor"] == "IusGraph MCP":
        args = {k: v for k, v in s["args"].items() if k != "pais" and v is not None}
        s["llamada"] = f"consultar(accion='{s['tool']}', pais='{s['args']['pais']}', params={args})"
        if s.get("luego"):
            s["luego"] = f"consultar(accion='obtener_norma_externa', pais='{s['args']['pais']}', params={{'id_norma': '<id_norma>'}})"
    return s


def _sugerencia(norma_id: str, id_spij: str | None) -> dict[str, Any] | None:
    if not norma_id.startswith("pe/"):
        pais = norma_id.split("/", 1)[0]
        if pais == "co":
            partes = norma_id.split("/")
            args: dict[str, Any] = {"pais": "co"}
            m = re.fullmatch(r"(\d+)-(\d{4})", partes[2]) if len(partes) > 2 else None
            if partes[1] == "const":
                args["nombre"] = "constitucion"
            elif m and partes[1] in ("ley", "decreto", "dl", "acto-legislativo"):
                args.update(tipo={"dl": "decreto", "acto-legislativo": "acto legislativo"}.get(partes[1], partes[1]),
                            numero=m.group(1), anio=int(m.group(2)))
            return {"servidor": "IusGraph MCP", "tool": "obtener_norma_externa", "args": args,
                    "nota": "Secretaría del Senado; si no está (algunos decretos), pide el texto oficial de SUIN-Juriscol al usuario."}
        if pais == "cl":
            partes = norma_id.split("/")
            tipo_cl = {"ley": "ley", "dl": "decreto ley", "dfl": "decreto con fuerza de ley", "ds": "decreto supremo",
                       "ncg": "norma de caracter general"}.get(partes[1] if len(partes) > 1 else "", None)
            num_cl = partes[2].split("-")[0] if len(partes) > 2 else None
            return {"servidor": "IusGraph MCP", "tool": "buscar_norma_externa",
                    "args": {"pais": "cl", "tipo": tipo_cl, "numero": num_cl},
                    "luego": "obtener_norma_externa(pais='cl', id_norma=<id_norma>)",
                    "nota": "BCN LeyChile; requiere la API-KEY personal del usuario (en la app, «Conectar mi IA»; o parámetro bcn_api_key). Sin ella, pide el texto oficial al usuario y envíalo con proponer(articulos=[…])."}
        from .fuentes_vivo import paises_en_vivo

        if pais in paises_en_vivo():  # otro país cuya ficha declara una fuente oficial en línea
            from .jurisdicciones import obtener

            seg, _, resto = norma_id.partition("/")[2].partition("/")
            j = obtener(pais)
            args = {"pais": pais, "tipo": j.nombres_tipo.get(j.segmentos.get(seg, ""), None) if j else None,
                    "numero": re.sub(r"^(\d+)-(\d{4})$", r"\1/\2", resto)}
            return {"servidor": "IusGraph MCP", "tool": "buscar_norma_externa", "args": args,
                    "luego": f"obtener_norma_externa(pais='{pais}', id_norma=<id_norma>)"}
        return {"servidor": "fuente oficial", "nota": "Conector aún no integrado: trae el texto oficial y envíalo con proponer(articulos=[…])."}
    if id_spij:
        return {"servidor": "SPIJ MCP", "tool": "obtener_documento", "args": {"id": id_spij}}
    numero = norma_id.split("/", 2)[-1].upper()
    return {"servidor": "SPIJ MCP", "tool": "buscar_normas", "args": {"numero": numero},
            "luego": "obtener_documento(id) → si dice DEROGADO abre la norma derogatoria; envía el texto con proponer(articulos=[{…, origen_texto: 'spij_mcp', id_fuente: <H…>}])"}


# ----------------------------------------------------------------------------------------------------------------
_SALVEDAD = re.compile(r"(?i)\b(?:salvo|excepto|a excepci[óo]n|con excepci[óo]n|no obstante|no ser[áa] (?:de aplicaci[óo]n|aplicable)|no se aplicar[áa]n?|no regir[áa]n?)\b")


def tareas_para_agente(db_path: Path, norma_id: str | None = None, tipos: list[str] | None = None, limite: int = 25) -> dict[str, Any]:
    """Trabajo que el parser no puede decidir y que el agente sí: clasificar, resolver, auditar vigencia, completar.

    Va primero lo más útil: lo que puede cambiar una respuesta (una posible excepción) y lo que toca a las normas más citadas."""
    conn = _conn(db_path)
    citada: dict[str, int] = {}  # cuántas veces citan otros artículos a cada norma y a cada artículo
    for destino, n in conn.execute("SELECT destino_id, count(*) FROM aristas GROUP BY destino_id"):
        citada[destino] = citada.get(destino, 0) + n
        if "/art/" in destino:
            citada[destino.split("/art/")[0]] = citada.get(destino.split("/art/")[0], 0) + n
    vigentes = {r[0] for r in conn.execute("SELECT id FROM articulos WHERE vigente_hasta IS NULL")}
    tareas: list[dict[str, Any]] = []
    quiere = (lambda t: not tipos or t in tipos)
    filtro_norma = " AND origen_id LIKE ?" if norma_id else ""
    p_norma = (f"{norma_id}/art/%",) if norma_id else ()

    if quiere("auditar_vigencia"):
        limite_fecha = (date.today() - timedelta(days=DIAS_AUDITORIA)).isoformat()
        sql = "SELECT payload_json FROM normas WHERE (fecha_auditoria_fuente IS NULL OR fecha_auditoria_fuente < ?)" + (" AND id = ?" if norma_id else "")
        for r in conn.execute(sql, (limite_fecha,) + ((norma_id,) if norma_id else ())).fetchall()[:limite]:
            n = json.loads(r[0])
            if str(n.get("estado", "")).upper() == "DEROGADO":
                continue
            tareas.append({
                "tipo": "auditar_vigencia",
                "objetivo": n["id"],
                "por_que": "Hace tiempo que nadie compara esta norma con su fuente oficial.",
                "detalle": f"Última auditoría contra la fuente oficial: {n.get('fecha_auditoria_fuente') or 'nunca'}. "
                           "Verifica que no esté derogada, que no exista un TUO o modificación posterior y que las versiones del vault coincidan.",
                "pasos": [sugerencia_spij(n["id"], n.get("id_spij"))],
                "entregar_con": "proponer(articulos=[…]) si hay una versión nueva, o proponer(observaciones=[{target_id, tipo: 'alerta_vigencia', texto_usuario}]) si algo no cuadra",
            })
    if quiere("clasificar_relacion"):
        for r in conn.execute(f"SELECT id, origen_id, destino_id, tipo, ancla_texto, regla_parser FROM aristas WHERE derivada = 1 AND requiere_clasificacion = 1{filtro_norma}", p_norma).fetchall():
            if r["origen_id"] not in vigentes:
                continue
            salvedad = _SALVEDAD.search((r["ancla_texto"] or "")[-260:])
            tareas.append({
                "tipo": "clasificar_relacion", "objetivo": r["id"],
                "_orden": (900 if salvedad else 300) + min(99, citada.get(r["destino_id"], 0)),
                "por_que": f"La frase dice «{salvedad.group(0)}»: puede ser una excepción y cambiar la respuesta." if salvedad
                           else f"Otros artículos citan {n} veces al artículo de destino." if (n := citada.get(r["destino_id"], 0)) > 1 else "El programa no sabe qué relación hay entre los dos artículos.",
                "detalle": f"El parser detectó una remisión sin marcador claro: «{(r['ancla_texto'] or '')[-200:]}». "
                           "¿Es REMITE_A (integradora/referencial), EXCEPCIONA, MODULA_APLICACION o un falso positivo?",
                "datos": dict(r),
                "entregar_con": "proponer(relaciones={reclasificaciones: [{arista_id, tipo, justificacion}]}), o supresiones: [{arista_id, motivo}] si no hay relación. "
                                "Lee el artículo entero: si remite a otros que faltan, agrégalos en candidatas: [{origen_id, destino_id, tipo, ancla_texto, ancla_en, justificacion}]",
            })
    if quiere("resolver_referencia"):
        for r in conn.execute(f"SELECT * FROM referencias_no_resueltas WHERE motivo IN ('ambigua_subdivision','contenedor_indeterminado','deixis_plural','estructura_no_modelada','deixis_sin_vecino_ingestado'){filtro_norma}", p_norma).fetchall():
            if r["origen_id"] not in vigentes or r["texto_referencia"].startswith("Artículo") and r["motivo"] == "ambigua_subdivision":
                continue  # el encabezado del propio artículo no es una remisión
            tareas.append({
                "tipo": "resolver_referencia", "objetivo": r["origen_id"],
                "_orden": (250 if r["motivo"] == "contenedor_indeterminado" else 600) + min(99, citada.get(r["origen_id"].split("/art/")[0], 0) // 10),
                "por_que": "El artículo remite a otro y el programa no sabe a cuál.",
                "detalle": f"Referencia no resuelta ({r['motivo']}): «{r['texto_referencia']}».",
                "datos": {k: r[k] for k in r.keys()},
                "entregar_con": "proponer(relaciones={candidatas: [{origen_id, destino_id, tipo, ancla_texto, ancla_en, justificacion}]})",
            })
    if quiere("confirmar_continuidad"):
        try:
            for r in conn.execute("SELECT * FROM jur_continuidad WHERE continuidad IN ('cambio_menor','version_interpretada_no_ingestada') LIMIT ?", (limite,)).fetchall():
                tareas.append({
                    "tipo": "confirmar_continuidad", "objetivo": r["jur_id"],
                    "detalle": f"¿La interpretación de {r['jur_id']} sigue aplicando a {r['version_posterior_id']}? ({r['continuidad']})",
                    "datos": {k: r[k] for k in r.keys()},
                    "entregar_con": "proponer(observaciones=[{target_id: <jur_id>, tipo: 'critica_doctrinal' o 'alerta_vigencia', texto_usuario}])",
                })
        except sqlite3.OperationalError:
            pass
    if quiere("actualizar_wiki"):
        try:
            for r in conn.execute("SELECT w.id, group_concat(a.motivo || ': ' || a.target_id, ' | ') AS motivos, max(a.motivo NOT IN ('norma_sin_citar', 'jurisprudencia_sin_citar')) AS cambio FROM wiki w JOIN wiki_alertas a ON a.wiki_id = w.id GROUP BY w.id ORDER BY cambio DESC LIMIT ?", (limite,)).fetchall():
                tareas.append({"tipo": "actualizar_wiki", "objetivo": r["id"], "detalle": r["motivos"], "_orden": 1000 if r["cambio"] else 0,
                               "por_que": "Cambió el texto de un artículo que la página cita." if r["cambio"] else "Hay normas o sentencias del tema que la página no recoge.",
                               "entregar_con": "proponer(wikis=[{slug, sintesis, subcapitulos, citas:[{articulo_id, frase}]}]) solo con lo que cambia; lo demás se conserva"})
        except sqlite3.OperationalError:
            pass
    if quiere("traer_norma"):
        pedidas = conn.execute(f"SELECT norma_destino_id, count(DISTINCT origen_id) n, min(texto_referencia) FROM referencias_no_resueltas WHERE motivo = 'norma_no_ingestada' "
                               f"AND norma_destino_id IS NOT NULL{filtro_norma} GROUP BY 1 HAVING n > 2 ORDER BY n DESC", p_norma).fetchall()
        for nid, n, texto in pedidas[: max(limite, 40)]:
            tareas.append({"tipo": "traer_norma", "objetivo": nid, "_orden": 500 + min(99, n), "por_que": f"La citan {n} artículos y todavía no está.",
                           "detalle": f"Falta {nid}. Por ejemplo: «{str(texto)[-220:]}».", "pasos": [sugerencia_spij(nid)],
                           "entregar_con": "proponer(normas_spij=[{spij_id, titulo}]) si es peruana, o proponer(normas_externas=[{pais, tipo, numero, anio}])"})
    if quiere("completar_vacios"):
        for v in detectar_vacios(db_path, norma_id=norma_id, limite=5)["vacios"]:
            tareas.append({"tipo": "completar_vacios", "objetivo": v["norma_id"], "detalle": v["tipo"], "pasos": [v["sugerencia_conector"]],
                           "entregar_con": "proponer(articulos=[{…, origen_texto: 'spij_mcp', id_fuente: <H…>}])"})
    conn.close()
    base = {"confirmar_continuidad": 800, "auditar_vigencia": 700, "actualizar_wiki": 650, "completar_vacios": 550}
    tareas.sort(key=lambda t: -(t.pop("_orden", 0) or base.get(t["tipo"], 0) + min(49, citada.get(str(t["objetivo"]).split("/art/")[0], 0) // 20)))
    return {
        "total": len(tareas),
        "tareas": tareas[: limite * 3],
        "principio": "El parser es el piso, no el techo: tu análisis entra como nivel_confianza='llm' y un humano lo confirma.",
    }


# ----------------------------------------------------------------------------------------------------------------
def _fts(texto: str) -> str:
    toks = [t for t in re.findall(r"[\wáéíóúñü]+", texto.lower()) if len(t) > 3]
    return " OR ".join(f'"{t}"' for t in toks[:12])


def consultar_concepto(
    db_path: Path,
    pregunta: str,
    jurisdicciones: list[str] | None = None,
    fecha: str | None = None,
    max_articulos: int = 6,
    max_chars: int = 16000,
    store: LocalStore | None = None,
) -> dict[str, Any]:
    """Respuesta de SOLO LECTURA a una consulta jurídica. Nunca escribe. Ofrece (no ejecuta) convertirla en wiki."""
    fecha = fecha or date.today().isoformat()
    conn = _conn(db_path)
    from .busqueda import buscar_articulos, conceptos, paises_nombrados
    from .citado import articulos_citados, aviso_ausentes

    articulos, wikis = buscar_articulos(conn, pregunta, jurisdicciones, fecha, max_articulos)
    paises = jurisdicciones or paises_nombrados(pregunta) or None
    citados = articulos_citados(conn, pregunta, paises, fecha)
    aviso = aviso_ausentes(conn, pregunta, paises, fecha, citados, bool(articulos))
    if citados:
        propios = {a["id"] for a in citados}
        articulos = (citados + [a for a in articulos if a["id"] not in propios])[:max(max_articulos, len(citados))]
    wiki_existente = [dict(r) for w in wikis for r in conn.execute("SELECT id, titulo, estado_calculado FROM wiki WHERE id = ?", (w,))]
    # Sentencias y antinomias solo de los países de la pregunta (o de los artículos hallados) y de sus comunidades
    from .intra.normas_ref import _comunidades

    propias = [str(p) for p in paises] if paises else sorted({str(a["id"]).split("/", 1)[0] for a in articulos})
    ambito = list(dict.fromkeys(propias + [c for p in propias for c in _comunidades(p)])) or None
    q = " OR ".join(conceptos(pregunta))
    jur_fts = []
    if q:
        halladas = [r[0] for r in conn.execute("SELECT id FROM jurisprudencia_fts WHERE jurisprudencia_fts MATCH ? ORDER BY rank", (q,))]
        for jid in [x for x in halladas if not ambito or x.split("/", 1)[0] in ambito][:5]:
            r = conn.execute("SELECT payload_json FROM jurisprudencia WHERE id = ?", (jid,)).fetchone()
            if r:
                j = json.loads(r[0])
                jur_fts.append({"id": j["id"], "organo": j.get("organo"), "expediente": j.get("expediente"),
                                "ratio_decidendi_resumen": j.get("ratio_decidendi_resumen") or j.get("ratio_decidendi")})
    from .antinomias import antinomias_relacionadas

    antinomias = antinomias_relacionadas(
        conn, articulos_ids=[a["id"] for a in articulos], normas_ids={a["norma_id"] for a in articulos},
        texto=pregunta, jurisdicciones=ambito, limite=5,
    )
    conn.close()

    presupuesto = max_chars // max(1, len(articulos)) if articulos else max_chars
    resultados = []
    for a in articulos:
        ctx = expandir_contexto(db_path, a, fecha=fecha, nivel="esencial", max_chars=presupuesto, store=store)
        resultados.append({
            "articulo": {k: a.get(k) for k in ("id", "norma_id", "numero_articulo", "titulo_articulo", "vigente_desde", "vigente_hasta", "estado")},
            "texto": _texto(a, presupuesto // 2),
            "jurisprudencia": jurisprudencia_por_linaje(db_path, a.get("linaje_id"), a["id"]),
            **ctx,
        })
    vacios = detectar_vacios(db_path, articulo_ids=[a["id"] for a in articulos], limite=10) if articulos else {"vacios": []}
    acciones = []
    if articulos:
        if wiki_existente:
            primera = wiki_existente[0]
            acciones.append({
                "tool": "wiki_preparar",
                "args": {"slug": str(primera["id"]).replace("wiki/", ""), "consulta": pregunta, "articulos_ids": [a["id"] for a in articulos], "jurisdicciones": jurisdicciones, "fecha_corte": fecha},
                "requiere_confirmacion_usuario": True,
                "ofrecer_como": f"Ya existe la wiki «{primera['titulo']}» (`{primera['id']}`). ¿Quieres que incorpore este análisis como un subcapítulo dentro de esa página?",
            })
        else:
            acciones.append({
                "tool": "wiki_preparar",
                "args": {"consulta": pregunta, "articulos_ids": [a["id"] for a in articulos], "jurisdicciones": jurisdicciones, "fecha_corte": fecha},
                "requiere_confirmacion_usuario": True,
                "ofrecer_como": "¿Quieres que incorpore este análisis a la wiki jurídica (creando una página canónica sobre la institución o añadiéndolo como subcapítulo)?",
            })
    for v in vacios["vacios"][:5]:
        acciones.append({"tool": "articulo_preparar", "motivo": f"{v['tipo']}: {v['norma_id']}", "pasos_previos": [v["sugerencia_conector"]], "requiere_confirmacion_usuario": True})
    return {
        "pregunta": pregunta,
        "fecha_consulta": fecha,
        **({"aviso": aviso} if aviso else {}),
        "resultados": resultados,
        "jurisprudencia_relacionada": jur_fts,
        "antinomias": antinomias,
        "wiki_existente": wiki_existente,
        "vacios": vacios,
        "acciones_sugeridas": acciones,
        "instruccion_cliente": (
            "Responde la pregunta con estos datos citando los IDs bitemporales. Si faltan normas, dilo y ofrece traerlas "
            "(SPIJ MCP). Las acciones_sugeridas son OFERTAS: no llames wiki_preparar ni *_preparar salvo que el usuario lo pida o confirme."
        ),
    }


def subgrafo_norma(
    db_path: Path,
    norma_id: str,
    fecha: str | None = None,
    tipos: list[str] | None = None,
    min_confianza: str | None = None,
    articulos: list[str] | None = None,
    incluir_texto: bool = False,
    incluir_historicas: bool = False,
    max_chars_por_articulo: int | None = None,
) -> dict[str, Any]:
    """Subgrafo de una norma. Por defecto solo la versión que rige (hoy o en `fecha`), en el orden del documento.

    Si se piden `articulos` concretos con texto, se entrega el texto COMPLETO de cada uno (hasta `max_chars_por_articulo`,
    20 000 por defecto); sin lista, un extracto de 4 000. Lo que no se encuentre se informa en `no_encontrados`."""
    conn = _conn(db_path)
    todos = [json.loads(r[0]) for r in conn.execute("SELECT payload_json FROM articulos WHERE norma_id = ?", (norma_id,)).fetchall()]

    def _orden(a: dict[str, Any]) -> tuple:
        od = a.get("orden_documento")
        return (0 if isinstance(od, int) else 1, od if isinstance(od, int) else 0, str(a.get("id")), str(a.get("vigente_desde") or ""))

    todos.sort(key=_orden)
    fecha_filtro = fecha or (None if incluir_historicas else date.today().isoformat())
    arts = todos
    if fecha_filtro:
        arts = [a for a in arts if is_active_at_date(a.get("vigente_desde"), a.get("vigente_hasta"), fecha_filtro)]
        if not fecha:
            # Sin fecha explícita, "vigente" también excluye estados terminales con vigente_hasta abierto
            arts = [a for a in arts if str(a.get("estado", "")).upper() not in {"DEROGADO", "SUSTITUIDO", "INCONSTITUCIONAL"}] or arts
    no_encontrados: list[dict[str, Any]] = []
    if articulos:
        import fnmatch

        from .consultas_grafo import slugs_candidatos

        elegidos: list[dict[str, Any]] = []
        for pedido in [str(x).strip() for x in articulos if str(x).strip()]:
            limpio = re.sub(r"^(?:art[íi]culo|art\.?)\s*", "", pedido, flags=re.IGNORECASE).strip().rstrip(".").replace("°", "").replace("º", "")
            pats = [c.replace("%", "*") for c in slugs_candidatos(limpio)]

            def _coincide(a: dict[str, Any]) -> bool:
                slug = str(a.get("id", "")).split("/art/", 1)[-1].split("@", 1)[0]
                return (
                    str(a.get("id", "")).lower() == pedido.lower()
                    or str(a.get("numero_articulo", "")).strip().lower() in (pedido.lower(), limpio.lower())
                    or any(fnmatch.fnmatchcase(slug, pt) for pt in pats)
                )

            hallados = [a for a in arts if _coincide(a)]
            if not hallados:
                otras = [a for a in todos if _coincide(a)]
                no_encontrados.append({
                    "pedido": pedido,
                    "motivo": "sin_version_en_fecha" if otras else "no_esta_en_el_grafo",
                    **({"versiones_disponibles": [{"id": a["id"], "vigente_desde": a.get("vigente_desde"), "vigente_hasta": a.get("vigente_hasta"), "estado": a.get("estado")} for a in otras]} if otras else {}),
                })
            for a in hallados:
                if a not in elegidos:
                    elegidos.append(a)
        arts = sorted(elegidos, key=_orden)
    ids = {a["id"] for a in arts}
    sql = "SELECT id, origen_id, destino_id, tipo, subtipo, fuerza, nivel_confianza, ancla_en, ancla_texto, regla_parser, requiere_clasificacion, derivada FROM aristas WHERE alcance = 'intra_norma' AND estado = 'activa' AND origen_id LIKE ?"
    aristas = [dict(r) for r in conn.execute(sql, (f"{norma_id}/%",)).fetchall()]
    aristas = [a for a in aristas if (not ids or a["origen_id"] in ids or a["destino_id"] in ids) and (not tipos or a["tipo"] in tipos)]
    if min_confianza == "verificado_humano":
        aristas = [a for a in aristas if a["nivel_confianza"] == "verificado_humano"]
    elif min_confianza == "llm":
        aristas = [a for a in aristas if a["nivel_confianza"] in ("llm", "verificado_humano")]
    try:
        estructura = [dict(r) for r in conn.execute("SELECT id, nivel, rotulo, padre_id FROM estructura WHERE norma_id = ?", (norma_id,)).fetchall()]
        definiciones = [dict(r) for r in conn.execute("SELECT termino, articulo_id, fragmento, es_alias_normativo, alias_destino_id FROM definiciones WHERE norma_id = ?", (norma_id,)).fetchall()]
    except sqlite3.OperationalError:
        estructura, definiciones = [], []
    conn.close()
    if ids and definiciones:
        definiciones = [d for d in definiciones if d["articulo_id"] in ids] if articulos else definiciones
    limite = max_chars_por_articulo or (20000 if articulos else 4000)
    art_out = []
    truncados = []
    for a in arts:
        item = {k: a.get(k) for k in ("id", "numero_articulo", "titulo_articulo", "vigente_desde", "vigente_hasta", "estado", "linaje_id")}
        if aviso := por_comprobar(a):
            item["por_comprobar"] = aviso
        if incluir_texto:
            item["texto"] = _texto(a, limite)
            if item["texto"].endswith(" […]"):
                item["texto_truncado"] = True
                truncados.append(a["id"])
        art_out.append(item)
    out: dict[str, Any] = {
        "norma_id": norma_id,
        "fecha_consulta": fecha or (None if incluir_historicas else "hoy (solo versiones vigentes)"),
        "total_articulos": len(art_out),
        "articulos": art_out,
        "estructura": estructura,
        "aristas_intra": aristas,
        "definiciones": definiciones,
        "vacios": detectar_vacios(db_path, norma_id=norma_id, limite=20),
    }
    if no_encontrados:
        out["no_encontrados"] = no_encontrados
    if truncados:
        out["textos_truncados"] = {
            "ids": truncados,
            "como_leer_completo": "obtener_contexto_articulo(articulo_id=<id>, expandir='ninguno', max_chars=60000) o pide menos artículos por llamada / sube max_chars_por_articulo.",
        }
    if not incluir_historicas and not fecha:
        hist = sum(1 for a in todos if a["id"] not in ids and (not articulos or a.get("linaje_id") in {x.get("linaje_id") for x in arts}))
        if hist:
            out["versiones_historicas_omitidas"] = hist
    return out
