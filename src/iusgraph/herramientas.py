"""Herramientas de escritura (`*_preparar`) del MCP v0.3. Ninguna escribe: preparan una revisión HITL.

El agente hace el trabajo previo (buscar en el SPIJ, clasificar relaciones, redactar la síntesis de la wiki);
IusGraph valida lo verificable de forma determinista (IDs, vigencia, citas literales) y el humano confirma.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
import sqlite3
from datetime import date
from pathlib import Path
from typing import Any

from .compiler import alcance_de_arista
from .models import (
    CANONICAL_ID_PATTERNS,
    TIPOS_ARISTA_VALIDOS,
    hash_contenido,
    is_active_at_date,
    normalizar_texto,
    separar_notas_editoriales,
)
from .observaciones import LocalStore, chequear_confidencialidad, construir_observacion, inferir_target_tipo, validar_observacion
from .proposals import (
    _existing_ids_from_db,
    proponer_antinomia,
    proponer_arista,
    proponer_articulo,
    proponer_jurisprudencia,
    proponer_solicitud_norma,
    proponer_solicitud_norma_externa,
)
from .revisiones import Revisiones, hash_archivo
from .spij_ingest import slugify
from .wiki import (
    componer_pagina,
    construir_esqueleto,
    extraer_citas_literales,
    extraer_dependencias,
    verificar_cita_literal,
)


def _conn(db_path: Path) -> sqlite3.Connection:
    c = sqlite3.connect(db_path)
    c.row_factory = sqlite3.Row
    return c


def _articulo(db_path: Path, aid: str) -> dict[str, Any] | None:
    c = _conn(db_path)
    r = c.execute("SELECT payload_json FROM articulos WHERE id = ?", (aid,)).fetchone()
    c.close()
    return json.loads(r[0]) if r else None


def _existe(db_path: Path, node_id: str) -> bool:
    c = _conn(db_path)
    for tabla in ("articulos", "normas", "jurisprudencia", "aristas", "antinomias", "wiki", "estructura", "materias"):
        try:
            if c.execute(f"SELECT 1 FROM {tabla} WHERE id = ?", (node_id,)).fetchone():
                c.close()
                return True
        except sqlite3.OperationalError:
            pass
    try:
        if c.execute("SELECT 1 FROM articulos WHERE linaje_id = ?", (node_id,)).fetchone():
            c.close()
            return True
    except sqlite3.OperationalError:
        pass
    c.close()
    return False


def version_vigente_de(db_path: Path, aid: str) -> str | None:
    """Si `aid` es una versión sustituida, devuelve la que rige hoy en su linaje."""
    art = _articulo(db_path, aid)
    if not art:
        return None
    hoy = date.today().isoformat()
    if is_active_at_date(art.get("vigente_desde"), art.get("vigente_hasta"), hoy) and str(art.get("estado", "")).upper() not in {"SUSTITUIDO", "DEROGADO"}:
        return None
    from .linajes import version_que_rige

    c = _conn(db_path)
    try:
        v = version_que_rige(c, aid, hoy)  # sigue el linaje y, si la norma fue reemplazada, CONTINUA_EN
    finally:
        c.close()
    return v["id"] if v and v["id"] != aid else None


def verificar_ancla(db_path: Path, ancla_texto: str | None, ancla_en: str | None, origen_id: str, destino_id: str) -> str | None:
    """Devuelve un error si el ancla no aparece literalmente en el texto oficial del extremo indicado."""
    if not ancla_texto or ancla_en in (None, "ninguna"):
        return None
    nodo = origen_id if ancla_en == "origen" else destino_id
    art = _articulo(db_path, nodo)
    if art is None:
        return None
    normativo, _ = separar_notas_editoriales(art.get("contenido_md") or "")
    if normalizar_texto(ancla_texto) not in normalizar_texto(normativo):
        return f"ancla_texto no aparece literalmente en el texto oficial de {nodo} (anti-alucinación). Copia el fragmento exacto."
    return None


# ----------------------------------------------------------------------------------------------------------------
def articulo_preparar(db_path: Path, rev: Revisiones, **kw: Any) -> dict[str, Any]:
    res = proponer_articulo(db_path, rev.proposals_dir, persistir=False, **kw)
    if not res.get("aceptada"):
        return res
    reg = res["registro"]
    puntos = [{"ref": kw["articulo_id"], "pregunta": a, "nivel_confianza": "parser"} for a in res.get("advertencias", [])]
    if reg["entidad"].get("requiere_cotejo"):
        puntos.insert(0, {"ref": kw["articulo_id"], "nivel_confianza": "llm",
                          "pregunta": f"El texto llegó vía {reg['entidad']['origen_texto']}: ¿coincide con la fuente oficial ({kw.get('fuente_oficial')}, {kw.get('id_fuente') or 's/id'})? "
                                      "¿Es la versión VIGENTE (no derogada, sin TUO o modificación posterior)?"})
    return rev.preparar(
        proceso="articulo", resumen=f"Propuesta de versión {kw['articulo_id']} (staging en proposals/).",
        acciones=[{"tipo": "propuesta", "registro": reg}],
        cambios=[{"op": "crear_propuesta", "id": reg["proposal_id"], "entidad": {k: v for k, v in reg["entidad"].items() if k != "contenido_md"}}],
        puntos_de_revision=puntos, objetos=[kw["articulo_id"]],
    )


def articulos_preparar(
    db_path: Path,
    rev: Revisiones,
    *,
    articulos: list[dict[str, Any]],
    norma: dict[str, Any] | None = None,
    fuente_oficial: str | None = None,
    propuesto_por: str = "agente-mcp",
    existing_ids: dict[str, set[str]] | None = None,
) -> dict[str, Any]:
    """Prepara hasta 250 artículos (+ ficha norma opcional) en UNA sola revisión HITL y UN solo PR."""
    from datetime import datetime, timezone
    import uuid

    if not articulos:
        return {"aceptada": False, "errores": ["articulos no puede estar vacío."]}
    if len(articulos) > 250:
        return {"aceptada": False, "errores": [f"Máximo 250 artículos por lote (recibidos {len(articulos)})."]}

    errores: list[str] = []
    advertencias: list[str] = []
    entidades: list[dict[str, Any]] = []
    objetos: list[str] = []
    ex_ids = existing_ids if existing_ids is not None else _existing_ids_from_db(db_path)
    conn = sqlite3.connect(db_path) if db_path.exists() else None

    try:
        for i, item in enumerate(articulos):
            kw = dict(item)
            kw.setdefault("propuesto_por", propuesto_por)
            if fuente_oficial and not kw.get("fuente_oficial"):
                kw["fuente_oficial"] = fuente_oficial
            faltantes = [
                k for k in ("articulo_id", "norma_id", "numero_articulo", "titulo_articulo", "vigente_desde", "contenido_md", "materias", "fuente_oficial")
                if not kw.get(k)
            ]
            if faltantes:
                errores.append(f"articulos[{i}]: faltan campos obligatorios {faltantes}.")
                continue
            res = proponer_articulo(db_path, rev.proposals_dir, persistir=False, existing_ids=ex_ids, conn=conn, **kw)
            if not res.get("aceptada"):
                for e in res.get("errores", []):
                    errores.append(f"articulos[{i}] ({kw.get('articulo_id')}): {e}")
                continue
            entidades.append(res["registro"]["entidad"])
            objetos.append(kw["articulo_id"])
            for adv in res.get("advertencias", []):
                if adv not in advertencias:
                    advertencias.append(adv)
    finally:
        if conn is not None:
            conn.close()

    norma_ent: dict[str, Any] | None = None
    if norma:
        nid = str(norma.get("id") or norma.get("norma_id") or "").strip()
        if not nid or not CANONICAL_ID_PATTERNS["norma"].match(nid):
            errores.append(f"norma.id '{nid}' no cumple el patrón canónico.")
        else:
            norma_ent = dict(norma)
            norma_ent["entity_type"] = "norma"
            norma_ent["id"] = nid
            norma_ent.pop("norma_id", None)
            objetos.insert(0, nid)

    if errores:
        return {"aceptada": False, "errores": errores, "advertencias": advertencias[:10]}

    normas_tocadas = sorted({e["norma_id"] for e in entidades})
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    proposal_id = f"prop-lote-articulos-{ts}-{uuid.uuid4().hex[:8]}"
    registro = {
        "proposal_id": proposal_id,
        "tipo_propuesta": "lote_articulos",
        "estado": "pendiente",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "propuesto_por": propuesto_por,
        "fuente_oficial": fuente_oficial or entidades[0].get("fuente_oficial", ""),
        "normas": normas_tocadas,
        "total_articulos": len(entidades),
        "norma": norma_ent,
        "articulos": entidades,
        "advertencias": advertencias[:15],
    }
    puntos = [{"ref": normas_tocadas[0], "nivel_confianza": "llm",
               "pregunta": f"Lote de {len(entidades)} artículos ({', '.join(normas_tocadas)}): ¿corresponden al texto oficial vigente sin recortes?"}]
    for adv in advertencias[:4]:
        puntos.append({"ref": normas_tocadas[0], "nivel_confianza": "parser", "pregunta": adv})

    return rev.preparar(
        proceso="lote_articulos",
        resumen=f"Lote de {len(entidades)} artículos ({', '.join(normas_tocadas)}) en 1 propuesta.",
        acciones=[{"tipo": "propuesta", "registro": registro}],
        cambios=[{"op": "crear_lote_articulos", "id": proposal_id, "normas": normas_tocadas, "total_articulos": len(entidades),
                  "articulos_ids": [e["id"] for e in entidades]}],
        puntos_de_revision=puntos,
        objetos=objetos,
    )


def jurisprudencia_preparar(db_path: Path, rev: Revisiones, **kw: Any) -> dict[str, Any]:
    res = proponer_jurisprudencia(db_path, rev.proposals_dir, persistir=False, **kw)
    if not res.get("aceptada"):
        return res
    reg = res["registro"]
    puntos = [{"ref": kw["jurisprudencia_id"], "nivel_confianza": "llm",
               "pregunta": f"Revisa la ratio decidendi y vinculación por linaje de {kw.get('expediente')} ({kw.get('organo')}): ¿refleja el criterio real del fallo?"}]
    for adv in res.get("advertencias", [])[:4]:
        puntos.append({"ref": kw["jurisprudencia_id"], "nivel_confianza": "parser", "pregunta": adv})
    return rev.preparar(
        proceso="jurisprudencia",
        resumen=f"Jurisprudencia {kw.get('expediente')} ({kw.get('organo')}) -> {kw['jurisprudencia_id']}.",
        acciones=[{"tipo": "propuesta", "registro": reg}],
        cambios=[{"op": "crear_propuesta_jurisprudencia", "id": reg["proposal_id"],
                  "entidad": {k: v for k, v in reg["entidad"].items() if k != "contenido_md"}}],
        puntos_de_revision=puntos,
        objetos=[kw["jurisprudencia_id"]],
    )


def solicitar_norma_spij(db_path: Path, rev: Revisiones, **kw: Any) -> dict[str, Any]:
    res = proponer_solicitud_norma(db_path, rev.proposals_dir, persistir=False, **kw)
    if not res.get("aceptada"):
        return res
    reg = res["registro"]
    ent = reg["entidad"]
    puntos = [{"ref": ent["norma_id"], "nivel_confianza": "parser",
               "pregunta": f"Se consolidará {ent['norma_id']} completa desde SPIJ ({ent['spij_id']}) por el motor determinista local (sin copiar artículos por tokens). ¿Correcto el ID y vigencia ({ent['vigente_desde']})?"}]
    for adv in res.get("advertencias", [])[:4]:
        puntos.append({"ref": ent["norma_id"], "nivel_confianza": "parser", "pregunta": adv})
    return rev.preparar(
        proceso="solicitud_norma",
        resumen=f"Solicitud de ingesta completa SPIJ {ent['spij_id']} -> {ent['norma_id']} ({ent['titulo']}).",
        acciones=[{"tipo": "propuesta", "registro": reg}],
        cambios=[{"op": "solicitar_norma_spij", "id": reg["proposal_id"], "entidad": ent}],
        puntos_de_revision=puntos,
        objetos=[ent["norma_id"]],
    )


def reemplazadas_por_refundido(db_path: Path, normas: list[dict[str, Any]], clave_cl: str | None = None) -> list[str]:
    """Avisos de las normas chilenas pedidas que un texto refundido ya reemplazó. Con `fecha` se pide a propósito el texto antiguo.

    Mira primero la base y, si hay clave, también LeyChile. Sin clave ni red se sigue: la solicitud se vuelve a comprobar al traer el texto.
    """
    from . import fuentes_vivo as fv

    avisos = []
    for n in normas:
        if not isinstance(n, dict) or n.get("fecha") or not (m := re.fullmatch(r"cl/(ley|dl)/(\d+)", str(n.get("norma_id") or "").strip())):
            continue
        tipo, numero = {"ley": "ley", "dl": "decreto ley"}[m[1]], m[2]
        with contextlib.closing(sqlite3.connect(db_path)) as c:
            en_base = next((f"{m[0]}: la reemplazó un texto refundido que ya está en la base, {i} ({t}). No hace falta sumarla."
                            for i, t in c.execute("SELECT id, titulo FROM normas WHERE jurisdiccion = 'cl'") if i != m[0] and fv.refunde(t or "", tipo, numero)), None)
        if en_base:
            avisos.append(en_base)
            continue
        try:
            r = fv.buscar_norma_externa("cl", tipo=tipo, numero=numero, **({"bcn_api_key": clave_cl} if clave_cl else {}))
        except fv.FuenteNoDisponible:
            continue
        x = next((x for x in r.get("resultados") or [] if x["norma_id_sugerido"] == m[0]), None)
        if x and (x.get("texto_refundido") or {}).get("reemplaza"):
            avisos.append(f"{x['aviso']} Propón esa en su lugar, con norma_id '{x['texto_refundido']['norma_id_sugerido']}'.")
    return avisos


def solicitar_norma_externa(db_path: Path, rev: Revisiones, **kw: Any) -> dict[str, Any]:
    res = proponer_solicitud_norma_externa(db_path, rev.proposals_dir, persistir=False, **kw)
    if not res.get("aceptada"):
        return res
    reg = res["registro"]
    ent = reg["entidad"]
    fuente_ref = f"BCN id_norma={ent['id_norma']}" if ent["pais"] == "cl" else (
        ent.get("nombre") or f"{ent.get('tipo') or 'ley'} {ent.get('numero')} de {ent.get('anio')}"
    )
    puntos = [{"ref": ent["norma_id"], "nivel_confianza": "parser",
               "pregunta": f"Se consolidará {ent['norma_id']} completa desde {reg['fuente_oficial']} ({fuente_ref}) por el motor determinista local sin copiar artículos por tokens. ¿Correcto el ID y materias?"}]
    for adv in res.get("advertencias", [])[:4]:
        puntos.append({"ref": ent["norma_id"], "nivel_confianza": "parser", "pregunta": adv})
    return rev.preparar(
        proceso="solicitud_norma_externa",
        resumen=f"Solicitud de ingesta completa {ent['pais'].upper()} ({fuente_ref}) -> {ent['norma_id']} ({ent['titulo']}).",
        acciones=[{"tipo": "propuesta", "registro": reg}],
        cambios=[{"op": "solicitar_norma_externa", "id": reg["proposal_id"], "entidad": ent}],
        puntos_de_revision=puntos,
        objetos=[ent["norma_id"]],
    )


def arista_preparar(db_path: Path, rev: Revisiones, *, ancla_texto: str | None = None, ancla_en: str | None = None, **kw: Any) -> dict[str, Any]:
    error = verificar_ancla(db_path, ancla_texto, ancla_en, kw["origen_id"], kw["destino_id"])
    if error:
        return {"aceptada": False, "errores": [error]}
    puntos = []
    for extremo in (kw["origen_id"], kw["destino_id"]):
        vv = version_vigente_de(db_path, extremo)
        if vv:
            puntos.append({"ref": extremo, "nivel_confianza": "parser",
                           "pregunta": f"{extremo} ya no rige (hoy rige {vv}). ¿La relación es histórica (vigencia_historica) o debe apuntar a la versión vigente?"})
    extra = {"ancla_texto": ancla_texto, "ancla_en": ancla_en, "alcance": alcance_de_arista(kw["origen_id"], kw["destino_id"]),
             "vigencia_historica": True if kw.pop("vigencia_historica", False) else None}
    res = proponer_arista(db_path, rev.proposals_dir, persistir=False, extra=extra, **kw)
    if not res.get("aceptada"):
        return res
    reg = res["registro"]
    return rev.preparar(
        proceso="arista", resumen=f"Arista {kw['tipo']}: {kw['origen_id']} → {kw['destino_id']} (nivel llm).",
        acciones=[{"tipo": "propuesta", "registro": reg}],
        cambios=[{"op": "crear_propuesta", "entidad": reg["entidad"]}],
        puntos_de_revision=puntos + [{"ref": kw["arista_id"], "pregunta": a, "nivel_confianza": "parser"} for a in res.get("advertencias", [])],
        objetos=[kw["arista_id"], kw["origen_id"], kw["destino_id"]],
    )


def antinomia_preparar(db_path: Path, rev: Revisiones, **kw: Any) -> dict[str, Any]:
    errores = []
    for k in ("norma_a_id", "norma_b_id"):
        vv = version_vigente_de(db_path, kw[k])
        if vv and kw.get("estado", "en_debate") != "resuelta":
            errores.append(f"{k}='{kw[k]}' es una versión que ya no rige (hoy rige '{vv}'). Un análisis vigente debe citar el texto vigente.")
    if re.search(r"\*\*\s*Norma\s+[AB]\b", kw.get("analisis_md", "")):
        errores.append("En analisis_md nombra cada norma por su nombre real (p. ej. 'Ley General del Sistema Financiero, art. 361'), no 'Norma A/B'.")
    if errores:
        return {"aceptada": False, "errores": errores}
    res = proponer_antinomia(db_path, rev.proposals_dir, persistir=False, **kw)
    if not res.get("aceptada"):
        return res
    reg = res["registro"]
    return rev.preparar(
        proceso="antinomia", resumen=f"Antinomia {kw['antinomia_id']}: {kw['titulo']}",
        acciones=[{"tipo": "propuesta", "registro": reg}],
        cambios=[{"op": "crear_propuesta", "entidad": {k: v for k, v in reg["entidad"].items() if k != "contenido_md"}}],
        puntos_de_revision=[{"ref": kw["antinomia_id"], "nivel_confianza": "llm",
                             "pregunta": "¿El criterio derrotable propuesto refleja cómo lo resuelven en la práctica el regulador y los tribunales?"}],
        objetos=[kw["antinomia_id"], kw["norma_a_id"], kw["norma_b_id"]],
    )


# ----------------------------------------------------------------------------------------------------------------
def _resumen_relaciones(nuevas: int, revisadas: int, quitadas: int) -> str:
    partes = [f"{n} {uno if n == 1 else varios}" for n, uno, varios in (
        (nuevas, "relación nueva", "relaciones nuevas"), (revisadas, "confirmada o corregida", "confirmadas o corregidas"), (quitadas, "que se quita", "que se quitan")) if n]
    return "Relaciones entre artículos: " + ", ".join(partes) + "."


def relaciones_preparar(
    db_path: Path,
    rev: Revisiones,
    *,
    candidatas: list[dict[str, Any]] | None = None,
    reclasificaciones: list[dict[str, Any]] | None = None,
    supresiones: list[dict[str, Any]] | None = None,
    destino: str = "proposals",
    propuesto_por: str = "agente-mcp",
    nodos_lote: set[str] | None = None,
) -> dict[str, Any]:
    """El agente propone relaciones (incluidas implícitas), reclasifica las del parser o suprime falsos positivos."""
    errores: list[str] = []
    entradas: list[dict[str, Any]] = []
    puntos: list[dict[str, Any]] = []
    c = _conn(db_path)
    extra_nodos: set[str] = set(nodos_lote or set())
    for p in rev.pendientes():
        for obj in p.get("objetos") or []:
            if isinstance(obj, str) and obj:
                extra_nodos.add(obj)
    exist_cache: dict[str, bool] = {}

    def _en_lote_o_staging(nid: str) -> bool:
        if nid in extra_nodos:
            return True
        if "/art/" in nid and nid.split("/art/", 1)[0] in extra_nodos:
            return True
        if "/prov/" in nid and nid.split("/prov/", 1)[0] in extra_nodos:
            return True
        return False

    def _id_canonico_valido(nid: str) -> bool:
        return any(
            CANONICAL_ID_PATTERNS[k].match(nid)
            for k in ("norma", "articulo", "jurisprudencia", "linaje")
            if k in CANONICAL_ID_PATTERNS
        )

    def _existe_rapido(nid: str) -> bool:
        if _en_lote_o_staging(nid):
            return True
        if nid in exist_cache:
            return exist_cache[nid]
        ok = False
        for tabla in ("articulos", "normas", "jurisprudencia", "aristas", "antinomias", "wiki", "estructura", "materias"):
            try:
                if c.execute(f"SELECT 1 FROM {tabla} WHERE id = ?", (nid,)).fetchone():
                    ok = True
                    break
            except sqlite3.OperationalError:
                pass
        if not ok:
            try:
                ok = bool(c.execute("SELECT 1 FROM articulos WHERE linaje_id = ?", (nid,)).fetchone())
            except sqlite3.OperationalError:
                pass
        exist_cache[nid] = ok
        return ok

    def _arista_llm(o: str, d: str, tipo: str, item: dict[str, Any]) -> dict[str, Any]:
        h = hashlib.sha1(f"{o}|{d}|{tipo}|{normalizar_texto(item.get('ancla_texto') or '')}".encode()).hexdigest()[:10]
        return {
            "id": f"arista/agente/{h}", "origen_id": o, "destino_id": d, "tipo": tipo,
            "subtipo": item.get("subtipo"), "fuerza": item.get("fuerza"), "ancla_en": item.get("ancla_en", "ninguna"),
            "ancla_texto": item.get("ancla_texto"), "nivel_confianza": "llm", "propuesto_por": propuesto_por,
            "justificacion": item.get("justificacion", ""), "alcance_declarado": alcance_de_arista(o, d),
            **({"vigencia_historica": True} if item.get("vigencia_historica") else {}),
        }

    for i, cand in enumerate(candidatas or []):
        o, d, tipo = cand.get("origen_id"), cand.get("destino_id"), cand.get("tipo")
        if tipo not in TIPOS_ARISTA_VALIDOS:
            errores.append(f"candidatas[{i}]: tipo inválido '{tipo}'.")
            continue
        for x in (o, d):
            if not x:
                errores.append(f"candidatas[{i}]: falta origen_id o destino_id.")
                continue
            if not _existe_rapido(x):
                if destino != "vault" and _id_canonico_valido(x):
                    puntos.append({
                        "ref": x,
                        "nivel_confianza": "parser",
                        "pregunta": f"'{x}' aún no está compilado en iusgraph.db (se integrará junto con su norma en el PR).",
                    })
                else:
                    errores.append(f"candidatas[{i}]: nodo inexistente '{x}'.")
        if not cand.get("justificacion"):
            errores.append(f"candidatas[{i}]: falta justificacion.")
        err = verificar_ancla(db_path, cand.get("ancla_texto"), cand.get("ancla_en"), o, d)
        if err:
            errores.append(f"candidatas[{i}]: {err}")
        if cand.get("ancla_en", "ninguna") == "ninguna":
            puntos.append({"ref": f"{o} → {d}", "nivel_confianza": "llm",
                           "pregunta": f"Relación implícita ({tipo}) sin texto que la ancle: ¿la compartes? Justificación del agente: {cand.get('justificacion', '')[:200]}"})
        entradas.append(_arista_llm(o, d, tipo, cand))

    for i, rc in enumerate(reclasificaciones or []):
        r = c.execute("SELECT * FROM aristas WHERE id = ?", (rc.get("arista_id"),)).fetchone()
        if not r or not r["derivada"]:
            errores.append(f"reclasificaciones[{i}]: '{rc.get('arista_id')}' no es una arista derivada existente.")
            continue
        if rc.get("tipo") not in TIPOS_ARISTA_VALIDOS:
            errores.append(f"reclasificaciones[{i}]: tipo inválido '{rc.get('tipo')}'.")
            continue
        o, d = r["origen_id"], r["destino_id"]
        if rc.get("invertir"):
            o, d = d, o
        nueva = _arista_llm(o, d, rc["tipo"], {**rc, "ancla_texto": r["ancla_texto"], "ancla_en": rc.get("ancla_en") or r["ancla_en"]})
        entradas.append(nueva)
        entradas.append({"id": r["id"], "estado": "suprimida", "motivo_supresion": f"Reclasificada por el agente como {rc['tipo']} ({nueva['id']}): {rc.get('justificacion', '')}"[:300]})
        puntos.append({"ref": r["id"], "nivel_confianza": "llm",
                       "pregunta": f"El parser la marcó {r['tipo']}; el agente propone {rc['tipo']}. Ancla: «{(r['ancla_texto'] or '')[-160:]}». ¿De acuerdo?"})

    for i, sp in enumerate(supresiones or []):
        r = c.execute("SELECT derivada FROM aristas WHERE id = ?", (sp.get("arista_id"),)).fetchone()
        if not r or not r["derivada"]:
            errores.append(f"supresiones[{i}]: '{sp.get('arista_id')}' no es una arista derivada existente.")
            continue
        if not sp.get("motivo"):
            errores.append(f"supresiones[{i}]: falta motivo.")
        entradas.append({"id": sp["arista_id"], "estado": "suprimida", "motivo_supresion": sp.get("motivo", "")})
    c.close()
    if errores:
        return {"aceptada": False, "errores": errores}
    if not entradas:
        return {"aceptada": False, "errores": ["No hay candidatas, reclasificaciones ni supresiones."]}

    acciones: list[dict[str, Any]] = []
    por_norma: dict[str, list[dict[str, Any]]] = {}
    for e in entradas:
        ref = e.get("origen_id") or next((r for r in [e["id"]]), "")
        if e.get("estado") == "suprimida":
            ref = e["id"]
            c2 = _conn(db_path)
            row = c2.execute("SELECT origen_id FROM aristas WHERE id = ?", (e["id"],)).fetchone()
            c2.close()
            ref = row[0] if row else ref
        norma = str(ref).split("/art/")[0]
        por_norma.setdefault(norma, []).append(e)
    for norma, ents in por_norma.items():
        intra = [x for x in ents if x.get("estado") == "suprimida" or x.get("alcance_declarado") == "intra_norma"]
        otras = [x for x in ents if x not in intra]
        if intra:
            acciones.append({"tipo": "lote_aristas", "ruta": f"aristas/intra/{slugify(norma)}.md", "entradas": intra, "alcance": "intra_norma", "norma_id": norma})
        if otras:
            acciones.append({"tipo": "lote_aristas", "ruta": "aristas/aristas-agente.md", "entradas": otras})
    if destino != "vault":
        puntos.append({"ref": "destino", "nivel_confianza": "parser",
                       "pregunta": "Se guardará en proposals/ para revisión por PR. Si eres mantenedor y quieres escribir directo en vault/, prepara con destino='vault'."})
    salida = rev.preparar(
        proceso="relaciones", resumen=_resumen_relaciones(len(candidatas or []), len(reclasificaciones or []), len(supresiones or [])),
        acciones=acciones if destino == "vault" else [{"tipo": "propuesta", "registro": {
            "proposal_id": f"prop-relaciones-{hashlib.sha1(json.dumps(entradas, sort_keys=True, default=str).encode()).hexdigest()[:12]}",
            "tipo_propuesta": "lote_aristas", "estado": "pendiente", "propuesto_por": propuesto_por, "acciones": acciones}}],
        cambios=[{"op": "lote_aristas", "ruta": a["ruta"], "entradas": a["entradas"]} for a in acciones],
        puntos_de_revision=puntos, objetos=[e["id"] for e in entradas],
    )
    return salida


# ----------------------------------------------------------------------------------------------------------------
def _parece_slug_memo(slug: str) -> str | None:
    """Detecta slugs tipo memo puntual o comparativa larga en lugar de artículo enciclopédico canónico."""
    partes = [p for p in slug.split("-") if p]
    if any(tok in partes for tok in ("vs", "versus", "frente", "diferencias", "requisitos", "como")):
        return (
            f"El slug '{slug}' parece un memo puntual o comparativa. En una wiki enciclopédica usa un slug canónico "
            "por institución o régimen (p. ej. 'crowdfunding-pe', 'pagare-pe', 'coopac-pe') y coloca la comparativa o "
            "el caso específico como un subcapítulo (`subcapitulos=[...]`) enlazando a las demás wikis con `wikis_relacionadas`."
        )
    if len(partes) > 5 or len(slug) > 42:
        return (
            f"El slug '{slug}' es muy específico/largo ({len(partes)} términos). Evalúa usar un nombre canónico más amplio "
            "o agregar este contenido como subcapítulo dentro de una wiki existente (`wiki_listar`)."
        )
    return None


def _wikis_similares(db_path: Path, slug: str, materias: list[str] | None, titulo: str | None) -> list[dict[str, str]]:
    """Busca wikis existentes que comparten materias o palabras clave para evitar páginas duplicadas o hiper-específicas."""
    c = _conn(db_path)
    try:
        rows = c.execute("SELECT id, slug, titulo, materias_json FROM wiki").fetchall()
    except sqlite3.OperationalError:
        c.close()
        return []
    c.close()
    mats = set(materias or [])
    toks = {t for t in re.findall(r"[a-z0-9áéíóúñ]{4,}", f"{slug} {titulo or ''}".lower()) if t not in {"peru", "derecho", "regimen", "normas"}}
    candidatas: list[dict[str, str]] = []
    for r in rows:
        if r["slug"] == slug:
            continue
        w_mats = set(json.loads(r["materias_json"] or "[]"))
        w_toks = {t for t in re.findall(r"[a-z0-9áéíóúñ]{4,}", f"{r['slug']} {r['titulo'] or ''}".lower())}
        overlap_mat = bool(mats and (mats & w_mats))
        overlap_tok = bool(toks and (toks & w_toks))
        if overlap_mat or overlap_tok:
            candidatas.append({"id": r["id"], "slug": r["slug"], "titulo": r["titulo"]})
    return candidatas[:5]


def _wiki_md_desde_db(db_path: Path, slug: str) -> str | None:
    """Reconstruye el Markdown completo (frontmatter + cuerpo) de una wiki existente desde `iusgraph.db`.

    Garantiza que `wiki_preparar` pueda actualizar wikis existentes (preservando síntesis, subcapítulos,
    enlaces, colaboradores y metadatos) incluso en el MCP público donde `vault/` no está montado en disco.
    """
    import yaml

    c = _conn(db_path)
    try:
        row = c.execute(
            "SELECT payload_json, contenido_md FROM wiki WHERE slug = ? OR id = ?",
            (slug, f"wiki/{slug}"),
        ).fetchone()
    except sqlite3.OperationalError:
        row = None
    finally:
        c.close()
    if not row:
        return None
    payload = json.loads(row["payload_json"] or "{}")
    cuerpo = row["contenido_md"] or payload.get("contenido_md") or ""
    if not cuerpo.strip():
        return None
    meta = {
        k: v
        for k, v in payload.items()
        if k not in {"contenido_md", "_source_file", "estado_calculado", "subcapitulos"}
    }
    meta.setdefault("entity_type", "wiki")
    meta.setdefault("id", f"wiki/{slug}")
    meta.setdefault("slug", slug)
    fm = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True).strip()
    return f"---\n{fm}\n---\n\n{cuerpo.lstrip()}"


def wiki_preparar(
    db_path: Path,
    rev: Revisiones,
    *,
    slug: str,
    titulo: str | None = None,
    consulta: str | None = None,
    materias: list[str] | None = None,
    articulos_ids: list[str] | None = None,
    jurisdicciones: list[str] | None = None,
    fecha_corte: str | None = None,
    sintesis: dict[str, str] | None = None,
    subcapitulos: list[dict[str, Any]] | None = None,
    wikis_relacionadas: list[Any] | None = None,
    alias_consulta: list[str] | None = None,
    colaborador: Any = None,
    citas: list[dict[str, Any]] | None = None,
    reemplazar: list[str] | None = None,
) -> dict[str, Any]:
    from .wiki import _hash, _slug_seccion, _split_frontmatter, articulos_afirmados, parsear_secciones, revisar_citas

    if sintesis and "contenido_md" in sintesis:  # así lo pedía el esquema de la herramienta
        sintesis = {"sintesis": sintesis["contenido_md"], **{k: v for k, v in sintesis.items() if k != "contenido_md"}}
    slug = slugify(slug)
    if not CANONICAL_ID_PATTERNS["wiki"].match(f"wiki/{slug}"):
        return {"aceptada": False, "errores": [f"slug inválido '{slug}'."]}

    errores: list[str] = []
    textos_a_validar: list[tuple[str, str]] = list((sintesis or {}).items())
    for i, sc in enumerate(subcapitulos or []):
        if not isinstance(sc, dict) or not (sc.get("contenido_md") or sc.get("contenido")):
            errores.append(f"subcapitulos[{i}]: requiere 'titulo' y 'contenido_md'.")
            continue
        label = str(sc.get("id") or sc.get("titulo") or f"subcapitulo-{i}")
        textos_a_validar.append((f"subcapitulos['{label}']", str(sc.get("contenido_md") or sc.get("contenido"))))

    for sid, texto in textos_a_validar:
        if re.search(r"\*\*\s*Norma\s+[AB]\b", texto):
            errores.append(f"{sid}: nombra las normas por su nombre real, no 'Norma A/B'.")
        if re.search(r"\bPRs?\s*#\d+", texto):
            errores.append(f"{sid}: evita jerga interna del repositorio ('PR #…') en páginas wiki enciclopédicas.")
        for cid, cita in extraer_citas_literales(texto):
            art = _articulo(db_path, cid)
            if art is None:
                errores.append(f"{sid}: cita literal a artículo inexistente '{cid}'.")
            elif not verificar_cita_literal(cita, art.get("contenido_md") or ""):
                errores.append(f"{sid}: la cita atribuida a {cid} no es literal. Usa el texto exacto o quita el bloque [!cita].")
            elif version_vigente_de(db_path, cid):
                errores.append(f"{sid}: {cid} ya no rige (hoy rige {version_vigente_de(db_path, cid)}).")
    if errores:
        return {"aceptada": False, "errores": errores}

    ruta = f"wiki/{slug}.md"
    destino = rev.vault_dir / ruta
    en_disco = destino.exists()
    existente = destino.read_text(encoding="utf-8") if en_disco else _wiki_md_desde_db(db_path, slug)
    meta_prev, _ = _split_frontmatter(existente) if existente else ({}, "")

    # Una sección escrita a mano no se pisa sin querer, y quien la envía tiene que enterarse: antes su texto se descartaba en silencio
    enviadas = {k if k == "sintesis" else _slug_seccion(k) for k, v in (sintesis or {}).items() if v}
    enviadas |= {_slug_seccion(str(sc.get("id") or sc.get("titulo") or "")) for sc in subcapitulos or []}
    amano = []
    for sid, sec in parsear_secciones(_split_frontmatter(existente)[1]).items() if existente else ():
        at = sec["attrs"]
        if sid in enviadas and at.get("managed") == "false":
            errores.append(f"la sección '{sid}' la escribe solo una persona. Envía el cambio como observación.")
        elif sid in enviadas and sid not in (reemplazar or []) and at.get("hash") and at["hash"] != _hash(sec["body"]):
            amano.append(sid)
    if amano:
        errores.append(f"una persona editó a mano: {', '.join(amano)}. Lee su texto actual, conserva lo que siga siendo correcto y repite el envío con `reemplazar`: {json.dumps(amano, ensure_ascii=False)}.")
    if errores:
        return {"aceptada": False, "errores": errores}

    # En actualizaciones parciales (p. ej. solo agregar un subcapítulo), heredar metadatos y artículos previos
    materias_eff = materias if materias is not None else list(meta_prev.get("materias") or [])
    jurisdicciones_eff = jurisdicciones if jurisdicciones is not None else list(meta_prev.get("jurisdicciones") or [])
    alias_eff = alias_consulta if alias_consulta is not None else list(meta_prev.get("alias_consulta") or ([consulta] if consulta else []))
    articulos_prev = [d for d in (meta_prev.get("dependencias") or []) if isinstance(d, str) and "/art/" in d]
    articulos_eff = list(dict.fromkeys(list(articulos_ids or []) + articulos_prev)) or None
    titulo_eff = titulo or meta_prev.get("titulo") or (consulta or slug).strip().capitalize()

    esq = construir_esqueleto(
        db_path,
        materias=materias_eff or None,
        consulta=consulta or titulo_eff,
        jurisdicciones=jurisdicciones_eff or None,
        fecha_corte=fecha_corte,
        articulos_ids=articulos_eff,
    )

    # Calcular hashes tanto para los artículos del esqueleto como para los citados en síntesis/subcapítulos
    deps_preview = set(esq["articulos"])
    for _, txt in textos_a_validar:
        deps_preview.update(extraer_dependencias(f"<!-- iusgraph:section id=\"tmp\" -->\n{txt}\n<!-- /iusgraph:section -->"))
    hashes: dict[str, str] = {}
    for aid in sorted(deps_preview):
        if "/art/" not in aid:
            continue
        art = _articulo(db_path, aid)
        if art:
            hashes[aid] = hash_contenido(art.get("contenido_md") or "")

    pagina = componer_pagina(
        slug=slug,
        titulo=titulo_eff,
        secciones=esq["secciones"],
        sintesis=sintesis,
        subcapitulos=subcapitulos,
        wikis_relacionadas=wikis_relacionadas,
        existente=existente,
        hashes_dependencias=hashes,
        colaboradores=colaborador,
        citas=citas,
        reemplazar=reemplazar,
        meta_extra={"fecha_corte": esq["fecha_corte"], "jurisdicciones": jurisdicciones_eff, "materias": materias_eff,
                    "alias_consulta": alias_eff},
    )
    # Asegurar hashes de dependencias preservadas de la versión anterior si no se incluyeron arriba
    if any(d not in hashes and "/art/" in d for d in pagina["dependencias"]):
        for d in pagina["dependencias"]:
            if d not in hashes and "/art/" in d:
                art = _articulo(db_path, d)
                if art:
                    hashes[d] = hash_contenido(art.get("contenido_md") or "")
        pagina = componer_pagina(
            slug=slug,
            titulo=titulo_eff,
            secciones=esq["secciones"],
            sintesis=sintesis,
            subcapitulos=subcapitulos,
            wikis_relacionadas=wikis_relacionadas,
            existente=existente,
            hashes_dependencias=hashes,
            colaboradores=colaborador,
            citas=citas,
            reemplazar=reemplazar,
            meta_extra={"fecha_corte": esq["fecha_corte"], "jurisdicciones": jurisdicciones_eff, "materias": materias_eff,
                        "alias_consulta": alias_eff},
        )

    # Se comprueba la página entera, tal como quedaría. Una base parcial puede no traer lo que ya se citaba; lo nuevo sí tiene que estar
    meta_final, cuerpo_final = _split_frontmatter(pagina["contenido"])
    antes = set(articulos_afirmados(_split_frontmatter(existente)[1])) if existente else set()
    errores = revisar_citas(cuerpo_final, meta_final.get("citas"), lambda i: (_articulo(db_path, i) or {}).get("contenido_md"))
    errores += [f"cita un artículo inexistente '{i}'." for i in articulos_afirmados(cuerpo_final) if i not in antes and not _articulo(db_path, i)]
    if errores:
        return {"aceptada": False, "errores": errores}

    puntos = []
    if not existente:
        aviso_memo = _parece_slug_memo(slug)
        if aviso_memo:
            puntos.append({"ref": f"wiki/{slug}", "nivel_confianza": "parser", "pregunta": aviso_memo})
        similares = _wikis_similares(db_path, slug, materias, titulo)
        if similares:
            nombres = ", ".join(f"{s['id']} ({s['titulo']})" for s in similares[:3])
            puntos.append({
                "ref": f"wiki/{slug}",
                "nivel_confianza": "parser",
                "pregunta": f"Ya existen wikis relacionadas: {nombres}. ¿Conviene agregar este tema como subcapítulo en una de ellas en lugar de crear una página nueva?",
            })
    if not (sintesis or {}).get("sintesis") and not existente:
        puntos.append({"ref": "sintesis", "nivel_confianza": "parser",
                       "pregunta": "La página no trae síntesis. ¿Quieres que el agente la redacte antes de guardar?"})
    elif (sintesis or {}).get("sintesis") or subcapitulos:
        puntos.append({"ref": "sintesis", "nivel_confianza": "llm",
                       "pregunta": "Revisa la síntesis y subcapítulos del agente: ¿interpretan correctamente el marco normativo? ¿falta algún matiz o enlace a otra wiki?"})
    for cf in pagina["conflictos"]:
        puntos.append({"ref": cf["seccion"], "nivel_confianza": "parser",
                       "pregunta": f"La sección '{cf['seccion']}' fue editada a mano: se conserva tu versión. ¿Quieres reemplazarla por la regenerada?"})
    deps_previas = set(esq["articulos"]) | set(esq["normas"])
    vacios = [d for d in deps_previas if not d]
    return rev.preparar(
        proceso="wiki", resumen=f"{'Actualizar' if existente else 'Crear'} {ruta}: {len(esq['articulos'])} artículos, {len(pagina['wikis_relacionadas'])} enlaces wiki, {len(esq['jurisprudencia'])} sentencias.",
        acciones=[{"tipo": "archivo_vault", "ruta": ruta, "contenido": pagina["contenido"], "base_contenido_hash": hash_archivo(destino) if en_disco else None}],
        cambios=[{"op": "actualizar" if existente else "crear", "ruta": f"vault/{ruta}", "dependencias": pagina["dependencias"],
                  "wikis_relacionadas": pagina["wikis_relacionadas"], "vista_previa": pagina["contenido"][:6000]}],
        puntos_de_revision=puntos, objetos=[f"wiki/{slug}"],
        extra={"observaciones_sugeridas": [
            {"target_id": f"wiki/{slug}", "tipo": "nota_personal", "texto_usuario": t.strip(), "nota": "Texto que escribiste dentro del bloque de observaciones; se conservará como observación."}
            for t in pagina["capturas_observaciones"] if t.strip()
        ], "vacios": vacios},
    )


# ----------------------------------------------------------------------------------------------------------------
def observacion_preparar(
    db_path: Path,
    rev: Revisiones,
    *,
    target_id: str,
    tipo: str,
    texto_usuario: str,
    visibilidad: str = "local",
    autor: str | None = None,
    fragmento: str | None = None,
    ambito_desde: str | None = None,
    ambito_hasta: str | None = None,
    fuentes: list[str] | None = None,
    etiquetas: list[str] | None = None,
    accion_solicitada: dict[str, Any] | None = None,
    resumen_llm: str | None = None,
) -> dict[str, Any]:
    puntos = []
    if not _existe(db_path, target_id):
        puntos.append({"ref": target_id, "nivel_confianza": "parser", "pregunta": f"'{target_id}' no existe en el grafo compilado. ¿Es correcto el destino de la observación?"})
    linaje, h = None, None
    art = _articulo(db_path, target_id) if inferir_target_tipo(target_id) == "articulo" else None
    if art:
        linaje, h = art.get("linaje_id"), hash_contenido(art.get("contenido_md") or "")
    rec = construir_observacion(target_id=target_id, tipo=tipo, texto_usuario=texto_usuario, autor=autor, visibilidad=visibilidad,
                                linaje_id=linaje, target_hash=h, target_fragmento=fragmento, ambito_desde=ambito_desde,
                                ambito_hasta=ambito_hasta, fuentes=fuentes, etiquetas=etiquetas, accion_solicitada=accion_solicitada,
                                resumen_llm=resumen_llm)
    errores = validar_observacion(rec)
    if errores:
        return {"aceptada": False, "errores": errores}
    if visibilidad == "publica":
        for hz in chequear_confidencialidad(texto_usuario):
            puntos.append({"ref": "confidencialidad", "nivel_confianza": "parser",
                           "pregunta": f"La observación pública contiene un posible dato confidencial ({hz['tipo']}: «{hz['fragmento']}»). ¿Seguro que quieres publicarlo?"})
    return rev.preparar(
        proceso="observacion", resumen=f"Observación {tipo} ({visibilidad}) sobre {target_id}.",
        acciones=[{"tipo": "observacion", "registro": rec}],
        cambios=[{"op": "crear_observacion", "registro": rec}], puntos_de_revision=puntos, objetos=[target_id],
    )


def observacion_publicar_preparar(db_path: Path, rev: Revisiones, *, obs_id: str, store: LocalStore | None = None) -> dict[str, Any]:
    store = store or rev.store
    obs = next((o for o in store.listar(solo_vigentes=False) if o["id"] == obs_id), None)
    if not obs:
        return {"aceptada": False, "errores": [f"Observación local '{obs_id}' no encontrada."]}
    publica = construir_observacion(
        target_id=obs["target_id"], tipo=obs["tipo"], texto_usuario=obs["contenido_md"], autor=obs.get("autor"), visibilidad="publica",
        origen="usuario_local", linaje_id=obs.get("linaje_id"), target_hash=obs.get("target_hash"), target_fragmento=obs.get("target_fragmento"),
        fuentes=obs.get("fuentes"), etiquetas=obs.get("etiquetas"), accion_solicitada=obs.get("accion_solicitada"),
    )
    publica["deriva_de"] = obs_id
    puntos = [{"ref": "confidencialidad", "nivel_confianza": "parser",
               "pregunta": f"Posible dato confidencial ({hz['tipo']}: «{hz['fragmento']}»). ¿Lo publicas igual?"} for hz in chequear_confidencialidad(obs["contenido_md"])]
    puntos.insert(0, {"ref": obs_id, "nivel_confianza": "parser", "pregunta": "Se publicará vía proposals/ (PR comunitario) con tu alias como autor. ¿Confirmas?"})
    return rev.preparar(proceso="observacion_publicar", resumen=f"Publicar {obs_id} como observación pública.",
                        acciones=[{"tipo": "observacion", "registro": publica}], cambios=[{"op": "crear_propuesta_observacion", "registro": publica}],
                        puntos_de_revision=puntos, objetos=[obs["target_id"]])


# ----------------------------------------------------------------------------------------------------------------
def lote_preparar(
    db_path: Path,
    rev: Revisiones,
    *,
    normas_spij: list[dict[str, Any]] | None = None,
    normas_externas: list[dict[str, Any]] | None = None,
    articulos: list[dict[str, Any]] | None = None,
    norma: dict[str, Any] | None = None,
    fuente_oficial: str | None = None,
    observaciones: list[dict[str, Any]] | None = None,
    relaciones: dict[str, Any] | None = None,
    aristas: list[dict[str, Any]] | None = None,
    antinomias: list[dict[str, Any]] | None = None,
    jurisprudencia: list[dict[str, Any]] | None = None,
    wikis: list[dict[str, Any]] | None = None,
    propuesto_por: str = "agente-mcp",
) -> dict[str, Any]:
    """Prepara múltiples cambios heterogéneos (normas SPIJ, normas externas CO/CL, artículos, jurisprudencia, wikis, observaciones, relaciones, aristas, antinomias)
    en UNA sola llamada MCP, acumulando las revisiones listas para confirmarse juntas en 1 solo PR."""
    creadas: list[dict[str, Any]] = []
    errores: list[dict[str, Any]] = []
    ex_ids = _existing_ids_from_db(db_path)
    nodos_lote: set[str] = set()

    def _registrar(etiqueta: str, res: dict[str, Any]) -> None:
        if res.get("revision_id"):
            creadas.append({
                "bloque": etiqueta,
                "revision_id": res["revision_id"],
                "proceso": res.get("proceso"),
                "resumen": res.get("resumen"),
                "puntos_de_revision": res.get("puntos_de_revision") or [],
            })
            for obj in res.get("objetos") or []:
                if isinstance(obj, str) and obj:
                    nodos_lote.add(obj)
        else:
            errores.append({"bloque": etiqueta, "errores": res.get("errores") or [res.get("error") or str(res)]})

    for i, item in enumerate(normas_spij or []):
        kw = {"propuesto_por": propuesto_por, "existing_ids": ex_ids, **item}
        _registrar(f"normas_spij[{i}]", solicitar_norma_spij(db_path, rev, **kw))

    for i, item in enumerate(normas_externas or []):
        kw = {"propuesto_por": propuesto_por, "existing_ids": ex_ids, **item}
        _registrar(f"normas_externas[{i}]", solicitar_norma_externa(db_path, rev, **kw))

    if articulos:
        _registrar(
            "articulos",
            articulos_preparar(
                db_path, rev, articulos=articulos, norma=norma,
                fuente_oficial=fuente_oficial, propuesto_por=propuesto_por,
                existing_ids=ex_ids,
            ),
        )

    for i, item in enumerate(jurisprudencia or []):
        kw = {"propuesto_por": propuesto_por, **item}
        _registrar(f"jurisprudencia[{i}]", jurisprudencia_preparar(db_path, rev, **kw))

    for i, item in enumerate(wikis or []):
        _registrar(f"wikis[{i}]", wiki_preparar(db_path, rev, **item))

    for i, item in enumerate(observaciones or []):
        _registrar(f"observaciones[{i}]", observacion_preparar(db_path, rev, **item))

    if relaciones:
        kw = {"propuesto_por": propuesto_por, "nodos_lote": nodos_lote, **relaciones}
        _registrar("relaciones", relaciones_preparar(db_path, rev, **kw))

    for i, item in enumerate(aristas or []):
        kw = {"propuesto_por": propuesto_por, "existing_ids": ex_ids, **item}
        _registrar(f"aristas[{i}]", arista_preparar(db_path, rev, **kw))

    for i, item in enumerate(antinomias or []):
        kw = {"propuesto_por": propuesto_por, "existing_ids": ex_ids, **item}
        _registrar(f"antinomias[{i}]", antinomia_preparar(db_path, rev, **kw))

    if not creadas and not errores:
        return {"aceptada": False, "errores": ["Envía al menos uno de: normas_spij, normas_externas, articulos, jurisprudencia, wikis, observaciones, relaciones, aristas o antinomias."]}

    return {
        "aceptada": bool(creadas) and not errores,
        "parcial": bool(creadas) and bool(errores),
        "total_revisiones_creadas": len(creadas),
        "revisiones_creadas": creadas,
        "errores": errores,
        "siguiente_paso": (
            "Muestra el resumen al usuario. Tras su confirmación, llama UNA sola vez a "
            "confirmar_revisiones(todas=True, decision='aprobar', respuesta_observaciones='sin_observaciones') "
            "para enviar todo en un único Pull Request en GitHub."
        ) if creadas else "Corrige los errores indicados y vuelve a llamar a lote_preparar.",
    }
