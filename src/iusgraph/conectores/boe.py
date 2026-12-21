"""España: legislación consolidada del BOE (API abierta, sin clave), con todas las versiones de cada artículo.

https://www.boe.es/datosabiertos/documentos/APIconsolidada.pdf
"""

from __future__ import annotations

import json
import re
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import date, timedelta
from typing import Any, Iterable

from .base import ArticuloFuente, Conector, FuenteNoDisponible, NormaFuente, descargar, iso, leer_xml, limpiar

BASE = "https://www.boe.es/datosabiertos/api/legislacion-consolidada"
FUENTE = "BOE · Legislación consolidada (España)"
_ID = re.compile(r"^[A-Z]{3,5}-[A-Za-z]-\d{4}-\d+$")
_DEROGADO = re.compile(r"^\(?\s*(derogad|suprimid|sin contenido|anulad)", re.IGNORECASE)
_TITULO = re.compile(r"^(?P<num>Art[íi]culo\s+[^.]+?|Disposici[óo]n\s+[^.]+?)\s*[.:]\s*(?P<resto>.*)$", re.IGNORECASE | re.DOTALL)


def _id_sugerido(tipo: str, numero: str, ident: str, anio: str) -> str | None:
    from ..jurisdicciones import obtener

    es = obtener("es")
    disp = es.tipo_desde(tipo) if es else None
    if not es or not disp:
        return None
    if disp == "CONSTITUCION":
        return f"es/const/{anio}"
    n = re.sub(r"[^a-z0-9]+", "-", (numero or ident).lower()).strip("-")
    return f"es/{es.segmento_de(disp)}/{n}"


def _parrafos(version: ET.Element) -> tuple[str, str, list[str]]:
    """(epígrafe, texto, notas) de una versión de un artículo."""
    cabeza, cuerpo, notas = "", [], []

    def recorrer(e: ET.Element, en_nota: bool) -> None:
        nonlocal cabeza
        for h in e:
            clase = h.get("class") or ""
            if h.tag == "blockquote":
                recorrer(h, clase != "soloTexto")
            elif h.tag == "table":
                for fila in h.iter("tr"):
                    celdas = [limpiar("".join(c.itertext())) for c in fila if c.tag in ("td", "th")]
                    if any(celdas):
                        cuerpo.append(" | ".join(celdas))
            elif h.tag in ("p", "li"):
                t = limpiar("".join(h.itertext()))
                if not t:
                    continue
                if en_nota or clase.startswith("nota"):
                    notas.append(t)
                elif clase == "articulo" and not cabeza:
                    cabeza = t
                else:
                    cuerpo.append(t)
            else:
                recorrer(h, en_nota)

    recorrer(version, False)
    return cabeza, "\n\n".join(cuerpo), notas


class BoeEspana(Conector):
    nombre = "boe_es"
    oficial = True
    descripcion = "España: legislación consolidada del BOE, con el historial de cada artículo (sin clave)"
    opciones = {"id_norma": "identificador BOE-A-…", "tipo": "Ley, Real Decreto…", "numero": "39/2015, o 39 con anio", "anio": "",
                "nombre": "palabras del título"}

    def buscar(self, tipo: str | None = None, numero: Any = None, anio: Any = None, nombre: str | None = None,
               id_norma: str | None = None, cantidad: int = 10, **_: Any) -> dict[str, Any]:
        limpio = lambda s: re.sub(r'["\\]+', " ", str(s)).strip()  # noqa: E731
        partes = []
        if id_norma:
            partes.append(f'identificador:"{limpio(id_norma)}"')
        if numero:
            n = limpio(numero)
            partes.append(f'numero_oficial:"{n if "/" in n or not anio else f"{n}/{anio}"}"')
        elif anio:
            partes.append(f"fecha_disposicion:[{int(anio)}0101 TO {int(anio)}1231]")
        if nombre:
            partes += [f"titulo:{p}" for p in re.findall(r"\w+", nombre) if len(p) > 2]
        if not partes:
            raise ValueError("Indica numero (39/2015), nombre o id_norma (BOE-A-…).")
        consulta = json.dumps({"query": {"query_string": {"query": " and ".join(partes)}}}, ensure_ascii=False)
        raw = descargar(f"{BASE}?{urllib.parse.urlencode({'query': consulta, 'limit': max(1, min(int(cantidad), 50))})}",
                        "application/json")
        try:
            data = json.loads(raw).get("data") or []
        except ValueError as e:
            raise FuenteNoDisponible("El BOE devolvió una respuesta que no es JSON.") from e
        res = []
        for d in data if isinstance(data, list) else [data]:
            rango = (d.get("rango") or {}).get("texto") or ""
            res.append({"id_norma": d["identificador"], "tipo": rango, "numero": d.get("numero_oficial") or "", "titulo": d.get("titulo"),
                        "fecha_publicacion": iso(d.get("fecha_publicacion")), "url": d.get("url_html_consolidada"),
                        "norma_id_sugerido": _id_sugerido(rango, d.get("numero_oficial") or "", d["identificador"],
                                                          str(d.get("fecha_disposicion") or "")[:4])})
        if tipo:  # el tipo ordena, no filtra: cada quien lo escribe distinto
            res.sort(key=lambda r: limpiar(r["tipo"]).lower() != limpiar(tipo).lower())
        return {"fuente": FUENTE, "total": len(res), "resultados": res,
                "siguiente_paso": "obtener_norma_externa(pais='es', id_norma=<id_norma>) para el texto por artículo."}

    def obtener(self, id_norma: str | None = None, norma_id: str | None = None, **o: Any) -> Iterable[NormaFuente]:
        if not id_norma:
            hallado = self.buscar(**{k: v for k, v in o.items() if k in ("tipo", "numero", "anio", "nombre")})["resultados"]
            if not hallado:
                raise FuenteNoDisponible("El BOE no tiene una norma consolidada con esos datos.")
            exactas = [h for h in hallado if o.get("tipo") and limpiar(h["tipo"]).lower() == limpiar(o["tipo"]).lower()] or hallado
            if len(exactas) > 1:
                lista = "; ".join(f"{h['id_norma']} ({limpiar(h['titulo'])[:80]})" for h in exactas[:6])
                raise ValueError(f"Hay varias normas con esos datos. Elige una con id_norma: {lista}")
            id_norma = exactas[0]["id_norma"]
        id_norma = str(id_norma).strip()
        if not _ID.match(id_norma):
            raise ValueError(f"'{id_norma}' no es un identificador del BOE (ej. BOE-A-2015-10565).")
        meta = leer_xml(descargar(f"{BASE}/id/{id_norma}/metadatos", "application/xml")).find("data/metadatos")
        texto = leer_xml(descargar(f"{BASE}/id/{id_norma}/texto", "application/xml")).find("data/texto")
        if meta is None or texto is None:
            raise FuenteNoDisponible(f"El BOE no devolvió el texto consolidado de {id_norma}.")
        m = lambda k: limpiar(meta.findtext(k))  # noqa: E731
        publicada, rige = iso(m("fecha_publicacion")), iso(m("fecha_vigencia"))
        arts: list[ArticuloFuente] = []
        for b in texto.iter("bloque"):
            if b.get("tipo") != "precepto":
                continue
            rotulo = limpiar(b.get("titulo"))
            if re.match(r"(secci[óo]n|cap[íi]tulo|t[íi]tulo|libro)\b", rotulo, re.IGNORECASE):
                continue  # rótulo de división mal clasificado en el origen
            numero = re.sub(r"^art[íi]culo\s+", "", rotulo, flags=re.IGNORECASE)
            por_fecha: dict[str, ArticuloFuente] = {}
            for v in b.findall("version"):
                # Sin fecha propia rige desde que se publicó, pero nunca antes que la norma misma
                desde = iso(v.get("fecha_vigencia")) or max(iso(v.get("fecha_publicacion")) or "", rige or publicada or "") or None
                cabeza, cuerpo, notas = _parrafos(v)
                mt = _TITULO.match(cabeza)
                epigrafe = limpiar(mt.group("resto")).rstrip(".") if mt else ("" if cabeza.rstrip(".") == rotulo else cabeza)
                if not cuerpo and epigrafe:  # disposiciones de una sola línea
                    cuerpo, epigrafe = epigrafe, ""
                fuera = bool(_DEROGADO.match(cuerpo or cabeza)) and len(cuerpo) < 200
                por_fecha[desde or ""] = ArticuloFuente(numero=numero, clave=str(b.get("id")), titulo=epigrafe, texto=cuerpo or cabeza, notas=notas,
                                                        estado="DEROGADO" if fuera else "VIGENTE", vigente_desde=desde,
                                                        extra={"modificado_por": v.get("id_norma")} if por_fecha else {})
            filas = [por_fecha[f] for f in sorted(por_fecha)]
            for a, sig in zip(filas, filas[1:]):
                a.vigente_hasta = (date.fromisoformat(sig.vigente_desde) - timedelta(days=1)).isoformat()  # type: ignore[arg-type]
            arts += filas
        yield NormaFuente(
            jurisdiccion="es", titulo=m("titulo"), articulos=arts,
            norma_id=norma_id or _id_sugerido(m("rango"), m("numero_oficial"), id_norma, m("fecha_disposicion")[:4]),
            tipo=m("rango"), numero=m("numero_oficial") or None, fecha_publicacion=publicada, vigente_desde=rige or publicada,
            version_a=iso(m("fecha_actualizacion")), derogada=m("estatus_derogacion") == "S", emisor=m("departamento"),
            fuente=FUENTE, fuente_oficial=m("url_html_consolidada") or f"https://www.boe.es/buscar/act.php?id={id_norma}",
            con_historial=True, extra={"id_boe": id_norma},
        )
