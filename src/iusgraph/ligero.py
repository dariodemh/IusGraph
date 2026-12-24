"""Respuestas ligeras para la herramienta `consultar`.

Un agente paga (en tiempo y en contexto) por cada carácter que recibe. Por defecto se entrega lo necesario para responder
y el total de lo que falta; `detalle='completo'` devuelve todo, y `offset`/`limite` recorren las listas largas.
"""

from __future__ import annotations

import re
from typing import Any

LIMITES = {"normas": 60, "materia": 25, "norma": 80, "jerarquia": 40, "antinomias": 20, "comparar": 8, "vacios": 15}
_COLUMNAS_ARISTA = ("id", "origen_id", "destino_id", "tipo", "nivel_confianza", "ancla_texto")


def recorte(texto: Any, n: int) -> str:
    t = re.sub(r"\s+", " ", str(texto or "")).strip()
    return t if len(t) <= n else t[: t.rfind(" ", 0, n) if " " in t[:n] else n] + " […]"


def limpiar(x: Any) -> Any:
    """Quita claves sin valor (None, '', [], {}); conserva 0 y False, que sí informan."""
    if isinstance(x, dict):
        return {k: v2 for k, v in x.items() if (v2 := limpiar(v)) is not None and v2 != "" and v2 != [] and v2 != {}}
    if isinstance(x, list):
        return [limpiar(v) for v in x]
    return x


def pagina(res: dict[str, Any], clave: str, limite: int, offset: int = 0) -> None:
    """Deja en `res[clave]` una página y anota el total y el siguiente `offset` si quedan más."""
    lista = res.get(clave) or []
    res[f"total_{clave}"] = len(lista)
    offset = max(0, offset)
    res[clave] = lista[offset: offset + limite]
    if offset + limite < len(lista):
        res.setdefault("siguiente_offset", {})[clave] = offset + limite


def cortar_por_peso(res: dict[str, Any], clave: str, offset: int = 0, maximo: int = 24_000) -> None:
    """Una respuesta enorme traba a varios asistentes: la página termina antes si ya pesa mucho."""
    suma, lista = 0, res.get(clave) or []
    for i, x in enumerate(lista):
        suma += len(str(x))
        if suma > maximo and i:
            res[clave] = lista[:i]
            res.setdefault("siguiente_offset", {})[clave] = max(0, offset) + i
            return


def _definiciones(res: dict[str, Any], maximo: int = 12) -> None:
    """Cada término una sola vez en toda la respuesta, con su definición más reciente."""
    ultima: dict[str, dict[str, Any]] = {}
    for r in res["resultados"]:
        for d in r.get("definiciones_usadas") or []:
            k = str(d.get("termino")).lower()
            if k not in ultima or str(d.get("definido_en")).split("@")[-1] > str(ultima[k].get("definido_en")).split("@")[-1]:
                ultima[k] = d
    quedan = {k for k, _ in sorted(ultima.items(), key=lambda x: -int(x[1].get("usos") or 0))[:maximo]}
    for r in res["resultados"]:
        propias = []
        for d in r.get("definiciones_usadas") or []:
            k = str(d.get("termino")).lower()
            if k in quedan:
                quedan.discard(k)
                propias.append(ultima[k])
        r["definiciones_usadas"] = propias


def arista(e: dict[str, Any]) -> dict[str, Any]:
    out = {k: e.get(k) for k in _COLUMNAS_ARISTA}
    out["ancla_texto"] = recorte(e.get("ancla_texto"), 180)
    return out


def antinomia(a: dict[str, Any], chars: int = 420) -> dict[str, Any]:
    out = {k: a.get(k) for k in ("id", "titulo", "norma_a_id", "norma_b_id", "tipo_antinomia", "estado", "prevalece_id", "coincide_por")}
    cuerpo = re.sub(r"^#.*$", "", str(a.get("contenido_md") or ""), flags=re.MULTILINE)
    out["resumen"] = recorte(a.get("conflicto_deontico") or cuerpo, chars)
    return out


def _norma(n: dict[str, Any] | None) -> dict[str, Any] | None:
    if not n:
        return None
    return {k: n.get(k) for k in ("id", "titulo", "tipo_dispositivo", "estado", "vigente_desde", "vigente_hasta",
                                  "fuente_oficial", "fecha_auditoria_fuente", "advertencias")}


def _vacios(v: Any, limite: int, offset: int = 0) -> Any:
    if not isinstance(v, dict) or not isinstance(v.get("vacios"), list):
        return v
    out = dict(v)
    ambiguas = v.get("ambiguas") or []
    out["ambiguas"] = [{"origen_id": a.get("origen_id"), "texto": recorte(a.get("texto_referencia"), 140), "motivo": a.get("motivo")} for a in ambiguas[: min(limite, 10)]]
    out["total_ambiguas"] = len(ambiguas)
    pagina(out, "vacios", limite, offset)
    return out


def _articulo(res: dict[str, Any], offset: int = 0) -> dict[str, Any]:
    if "articulos" in res and "articulo" not in res:
        return {**res, "articulos": [_articulo(x, offset) for x in res["articulos"]]}
    if "articulo" not in res:
        return res
    out = dict(res)
    art = {k: v for k, v in (res["articulo"] or {}).items() if k not in ("entity_type", "_source_file", "hash_contenido", "orden_documento")}
    out["articulo"] = art
    out["norma"] = _norma(res.get("norma"))
    en_contexto = {i.get("arista_id") for v in res.values() if isinstance(v, list) for i in v if isinstance(i, dict)}
    out["aristas"] = [arista(e) for e in res.get("aristas") or [] if e.get("id") not in en_contexto]
    pagina(out, "aristas", 20)
    out["antinomias"] = [antinomia(a, 900) for a in res.get("antinomias") or []]
    if isinstance(res.get("jurisprudencia"), list):  # un artículo puede tener decenas de sentencias: van primero las más recientes
        out["jurisprudencia"] = [{**j, "ratio_decidendi_resumen": recorte(j.get("ratio_decidendi_resumen"), 700)} for j in res["jurisprudencia"]]
        pagina(out, "jurisprudencia", 8, offset)
    return out


def _subgrafo(res: dict[str, Any], limite: int, offset: int, puntual: bool) -> dict[str, Any]:
    out = dict(res)
    aristas = res.get("aristas_intra") or []
    if puntual:
        out["aristas_intra"] = [arista(e) for e in aristas]
        pagina(out, "aristas_intra", 30)
        out.pop("estructura", None)
    else:
        por_tipo: dict[str, int] = {}
        for e in aristas:
            por_tipo[e["tipo"]] = por_tipo.get(e["tipo"], 0) + 1
        out.pop("aristas_intra", None)
        out["relaciones_internas_por_tipo"] = por_tipo
        out["articulos"] = [
            {k: a.get(k) for k in ("id", "numero_articulo", "titulo_articulo", "estado", "texto", "texto_truncado")
             if not (k == "estado" and str(a.get(k)).upper() == "VIGENTE")}
            for a in res.get("articulos") or []
        ]
        pagina(out, "articulos", limite, offset)
        cortar_por_peso(out, "articulos", offset)
        out["definiciones"] = sorted({str(d.get("termino")) for d in res.get("definiciones") or [] if d.get("termino")})
        pagina(out, "definiciones", 40)
        out["estructura"] = [e.get("rotulo") for e in res.get("estructura") or []]
        pagina(out, "estructura", 40)
        out["como_leer"] = "Pide artículos concretos con articulos=['5','6'] e incluir_texto=True."
    out["vacios"] = _vacios(res.get("vacios"), 5)
    return out


def _concepto(res: dict[str, Any]) -> dict[str, Any]:
    out = dict(res)
    vistos: set[str] = {r["articulo"]["id"] for r in res.get("resultados") or [] if r.get("articulo")}
    resultados = []
    for r in res.get("resultados") or []:
        r2 = dict(r)
        r2["jurisprudencia"] = [{**j, **({"ratio_decidendi_resumen": recorte(j["ratio_decidendi_resumen"], 500)} if j.get("ratio_decidendi_resumen") else {})}
                                for j in r.get("jurisprudencia") or []][:4]
        for clave, val in r.items():
            if clave in ("articulo", "jurisprudencia", "texto") or not isinstance(val, list):
                continue
            nuevos = []
            for it in val:
                if isinstance(it, dict) and it.get("texto") and it.get("id"):
                    it = {k: v for k, v in it.items() if k not in ("arista_id", "ruta", "prioridad", "norma_id")}
                    # el mismo artículo suele ser contexto de varios resultados: su texto va una sola vez
                    it["texto"] = None if it["id"] in vistos else recorte(it["texto"], 700)
                    vistos.add(it["id"])
                nuevos.append(it)
            r2[clave] = nuevos
        resultados.append(r2)
    out["resultados"] = resultados
    _definiciones(out)
    out["jurisprudencia_relacionada"] = [{**j, "ratio_decidendi_resumen": recorte(j.get("ratio_decidendi_resumen"), 400)} for j in res.get("jurisprudencia_relacionada") or []]
    out["antinomias"] = [antinomia(a, 700) for a in res.get("antinomias") or []]
    out["vacios"] = _vacios(res.get("vacios"), 4)
    out.pop("acciones_sugeridas", None)
    out["instruccion_cliente"] = "Cita los IDs con su fecha. Si `antinomias` trae algo, dilo. No propongas cambios salvo que el usuario lo pida."
    return out


def aligerar(accion: str, res: Any, *, limite: int | None = None, offset: int = 0, puntual: bool = False) -> Any:
    """Versión breve de la respuesta de `accion`. `puntual`: se pidieron artículos concretos de una norma."""
    if not isinstance(res, dict) or "error" in res:
        return res
    n = max(1, int(limite or LIMITES.get(accion, 20)))
    out = dict(res)
    if accion == "concepto":
        out = _concepto(res)
    elif accion == "articulo":
        out = _articulo(res, offset)
    elif accion == "norma":
        out = _subgrafo(res, n, offset, puntual)
    elif accion == "normas":
        out["normas"] = [{k: x.get(k) for k in ("id", "titulo", "estado", "articulos_vigentes", "fecha_auditoria_fuente", "posibles_truncados")
                          if not (k == "estado" and str(x.get(k)).upper() == "VIGENTE")} for x in res.get("normas") or []]
        pagina(out, "normas", n, offset)
    elif accion == "materia":
        out["articulos"] = [{"id": a["id"], "titulo": a.get("titulo")} for a in res.get("articulos") or [] if not a.get("vigente_hasta")]
        out["normas"] = [{k: x.get(k) for k in ("id", "titulo")} for x in res.get("normas") or []]
        out["jurisprudencia"] = [{**j, "ratio_decidendi": recorte(j.get("ratio_decidendi"), 220)} for j in res.get("jurisprudencia") or []]
        for clave in ("normas", "articulos", "jurisprudencia"):
            pagina(out, clave, n, offset)
    elif accion == "jerarquia":
        out["relaciones"] = [{k: e.get(k) for k in ("origen_id", "destino_id", "tipo")} for e in res.get("relaciones") or []]
        out["piramide_ordenada"] = [{k: x.get(k) for k in ("id", "titulo", "nivel")} for x in res.get("piramide_ordenada") or []]
        for clave in ("piramide_ordenada", "relaciones"):
            pagina(out, clave, n, offset)
    elif accion == "antinomias":
        out["antinomias"] = [antinomia(a) for a in res.get("antinomias") or []]
        pagina(out, "antinomias", n, offset)
    elif accion == "comparar":
        out["por_jurisdiccion"] = {
            j: {"normas": [{k: x.get(k) for k in ("id", "titulo", "articulos_en_materia")} for x in b.get("normas") or []],
                "articulos_total": b.get("articulos_total"),
                "articulos": [{"id": a["id"], "titulo": a.get("titulo_articulo")} for a in (b.get("articulos") or [])[:n]]}
            for j, b in (res.get("por_jurisdiccion") or {}).items()
        }
        out["aristas_comparadas"] = [{**arista(e), "justificacion": recorte(e.get("justificacion"), 260)} for e in res.get("aristas_comparadas") or []]
        pagina(out, "aristas_comparadas", 25, offset)
    elif accion == "tareas":
        pagina(out, "tareas", min(n, 10) if not limite else n, offset)
    elif accion == "vacios":
        out = _vacios(res, n, offset)
    else:
        return res
    if out.get("siguiente_offset"):
        out["hay_mas"] = "Repite la consulta con `offset` para la página siguiente, o detalle='completo' para todo."
    return limpiar(out)
