"""Consulta EN VIVO de fuentes oficiales no-SPIJ.

- Colombia: Secretaría del Senado (HTML público, segmentado con ``fuentes_externas``).
- Chile: BCN LeyChile API v1 (``https://www.bcn.cl/leychile/api/v1``, XML estructurado). Exige API-KEY,
  enviada como parámetro de consulta ``secret`` (esquema oficial ``ApiKeyAuth``); se lee del parámetro
  ``bcn_api_key``, de la URL personal ``?u=…`` o de la variable de entorno IUSGRAPH_BCN_API_KEY.

Solo lectura: nada se escribe en el grafo; para incorporarlo, el agente envía cada artículo con ``articulo_preparar``.
"""

from __future__ import annotations

import re
import threading
import time
import unicodedata
import urllib.error
import urllib.request
from typing import Any

from .fuentes_externas import segmentar_senado_co

_CACHE_TTL_SECONDS = 300.0
_CACHE_MAX_ENTRIES = 32
_CACHE_LOCK = threading.Lock()
_CACHE_EXTERNAS: dict[tuple[Any, ...], tuple[float, dict[str, Any]]] = {}


def _cache_get(key: tuple[Any, ...]) -> dict[str, Any] | None:
    ahora = time.monotonic()
    with _CACHE_LOCK:
        hit = _CACHE_EXTERNAS.get(key)
        if not hit:
            return None
        ts, val = hit
        if ahora - ts > _CACHE_TTL_SECONDS:
            _CACHE_EXTERNAS.pop(key, None)
            return None
        return dict(val)


def olvidar_respuestas() -> None:
    """Quien importa o actualiza quiere lo que la fuente dice ahora, no lo de hace unos minutos."""
    with _CACHE_LOCK:
        _CACHE_EXTERNAS.clear()


def _cache_set(key: tuple[Any, ...], val: dict[str, Any]) -> None:
    if not val or val.get("encontrada") is False or val.get("disponible") is False or "error" in val:
        return
    with _CACHE_LOCK:
        if len(_CACHE_EXTERNAS) >= _CACHE_MAX_ENTRIES:
            viejo = min(_CACHE_EXTERNAS.items(), key=lambda kv: kv[1][0])[0]
            _CACHE_EXTERNAS.pop(viejo, None)
        _CACHE_EXTERNAS[key] = (time.monotonic(), dict(val))

SENADO_BASE = "http://www.secretariasenado.gov.co/senado/basedoc/"
_UA = "Mozilla/5.0 (compatible; IusGraph)"
_MAX_PAGINAS = 80
_MESES = {m: i for i, m in enumerate(
    ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"], 1)}

# Atajos para normas cuyo archivo en el Senado no sigue el patrón tipo_numero_año
_ALIAS_SENADO = {
    "constitucion": "constitucion_politica_1991",
    "constitucion politica": "constitucion_politica_1991",
    "codigo de comercio": "codigo_comercio",
    "codigo civil": "codigo_civil",
    "codigo penal": "ley_0599_2000",
    "codigo general del proceso": "ley_1564_2012",
    "cpaca": "ley_1437_2011",
    "codigo sustantivo del trabajo": "codigo_sustantivo_trabajo",
    "estatuto tributario": "estatuto_tributario",
    "estatuto organico del sistema financiero": "estatuto_organico_sistema_financiero",
}
_TIPOS_SENADO = {"ley": "ley", "decreto": "decreto", "decreto ley": "decreto", "decreto-ley": "decreto",
                 "decreto legislativo": "decreto", "acto legislativo": "acto_legislativo"}
_NORMA_ID_TIPO = {"ley": "ley", "decreto": "decreto", "acto_legislativo": "acto-legislativo"}


class FuenteNoDisponible(RuntimeError):
    pass


def _sin_tildes(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn").lower().strip()


def _get(url: str, timeout: int = 25) -> tuple[int, bytes]:
    req = urllib.request.Request(url, headers={"User-Agent": _UA, "Accept": "text/html,application/xhtml+xml"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, b""
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
        raise FuenteNoDisponible(f"No se pudo conectar con {url}: {e}") from e


def _decodificar(raw: bytes) -> str:
    m = re.search(rb"charset=([A-Za-z0-9_\-]+)", raw[:2000])
    enc = m.group(1).decode("ascii", "ignore") if m else "cp1252"
    if enc.lower() in ("iso-8859-1", "latin1", "latin-1"):
        enc = "cp1252"  # superconjunto: comillas y guiones tipográficos
    return raw.decode(enc, errors="replace")


def _fecha_actualizacion(html: str) -> str | None:
    import html as _h
    t = _h.unescape(re.sub(r"<[^>]+>", " ", html))
    m = re.search(r"[ÚU]ltima actualizaci[óo]n:\s*(\d{1,2}) de (\w+) de (\d{4})", t, re.IGNORECASE)
    if not m or _sin_tildes(m.group(2)) not in _MESES:
        return None
    return f"{m.group(3)}-{_MESES[_sin_tildes(m.group(2))]:02d}-{int(m.group(1)):02d}"


def _fecha_publicacion(html: str) -> str | None:
    """La del Diario Oficial que encabeza la ley. La de «Última actualización» es de la página, no de la ley."""
    import html as _h
    t = re.sub(r"\s+", " ", _h.unescape(re.sub(r"<[^>]+>", " ", html)))
    cabeza = re.split(r"ART[ÍI]CULO (?:1(?!\d)|PRIMERO)", t, maxsplit=1)[0]  # después, las notas citan los diarios de otras leyes
    m = re.search(r"Diario Oficial No\.? ?[\d.]+,? del? (\d{1,2})[o°º]?\.? de (\w+) de (\d{4})", cabeza)
    if not m or _sin_tildes(m.group(2)) not in _MESES:
        return None
    return f"{m.group(3)}-{_MESES[_sin_tildes(m.group(2))]:02d}-{int(m.group(1)):02d}"


def _titulo(html: str) -> str | None:
    import html as _h
    # El Senado usa el mismo <title> para todas las leyes: el nombre real va centrado al inicio del texto
    centrados = [re.sub(r"\s*\[\s*\d+\s*\]$", "", re.sub(r"\s+", " ", _h.unescape(re.sub(r"<[^>]+>", " ", p))).strip())  # sin la nota al pie
                 for p in re.findall(r"<p[^>]*class=\"centrado\"[^>]*>(.*?)</p>", html, re.IGNORECASE | re.DOTALL)[:12]]
    for i, c in enumerate(centrados):
        if re.match(r"(LEY|DECRETO|ACTO LEGISLATIVO)\b.*\d+ DE \d{4}$", c, re.IGNORECASE):
            objeto = next((x for x in centrados[i + 1:] if re.match(r"Por (medio d?el? |medio de )?(la|el|lo) cual\b", x, re.IGNORECASE)), "")
            nombre = c.capitalize()
            return f"{nombre}, {objeto[0].lower()}{objeto[1:].rstrip('.')}" if objeto else nombre
    m = re.search(r"<title>(.*?)</title>", html, re.IGNORECASE | re.DOTALL)
    return re.sub(r"\s+", " ", _h.unescape(m.group(1))).strip() if m else None


def archivo_senado(tipo: str | None = None, numero: str | int | None = None, anio: str | int | None = None,
                   nombre: str | None = None) -> str:
    """Nombre del archivo en secretariasenado.gov.co/senado/basedoc/ (sin .html)."""
    if nombre:
        clave = _sin_tildes(nombre)
        if clave in _ALIAS_SENADO:
            return _ALIAS_SENADO[clave]
        if re.fullmatch(r"[a-z0-9_]+", clave):
            return clave
    t = _TIPOS_SENADO.get(_sin_tildes(tipo or "ley"))
    if not t:
        raise ValueError(f"Tipo no soportado en el Senado: {tipo!r}. Usa ley, decreto o acto legislativo, o 'nombre'.")
    if not numero or not anio:
        raise ValueError("Indica numero y anio (p. ej. ley 1340 de 2009) o un 'nombre' (p. ej. 'constitucion').")
    num = re.sub(r"\D", "", str(numero))
    ancho = 2 if t == "acto_legislativo" else 4  # acto_legislativo_01_2023 / ley_0115_1994
    return f"{t}_{int(num):0{ancho}d}_{int(anio)}"


def _sin_rotulo_final(texto: str) -> str:
    """Quita rótulos de sección que el Senado pone tras el último inciso ('REGIMEN SANCIONATORIO.')."""
    partes = texto.split("\n\n")
    while len(partes) > 1:
        ult = partes[-1].strip()
        letras = [c for c in ult if c.isalpha()]
        if ult and len(ult) < 90 and "\n" not in ult and len(letras) >= 4 and ult.upper() == ult:
            partes.pop()
        else:
            break
    return "\n\n".join(partes).strip()


def _norma_id_co(archivo: str) -> str:
    m = re.fullmatch(r"(ley|decreto|acto_legislativo)_0*(\d+)_(\d{4})", archivo)
    if m:
        return f"co/{_NORMA_ID_TIPO[m.group(1)]}/{m.group(2)}-{m.group(3)}"
    if archivo == "constitucion_politica_1991":
        return "co/const/1991"
    return "co/" + archivo.replace("_", "-")


def buscar_norma_co(tipo: str | None = None, numero: str | int | None = None, anio: str | int | None = None,
                    nombre: str | None = None) -> dict[str, Any]:
    """Comprueba si la norma está publicada en la Secretaría del Senado y devuelve su ficha (sin el texto)."""
    archivo = archivo_senado(tipo, numero, anio, nombre)
    url = f"{SENADO_BASE}{archivo}.html"
    status, raw = _get(url)
    if status == 404 or not raw:
        return {
            "encontrada": False, "fuente": "Secretaría del Senado (Colombia)", "url_probada": url,
            "nota": ("No está en la base del Senado. Allí están la Constitución, las leyes y solo algunos decretos; "
                     "los demás decretos están en SUIN-Juriscol, que aún no admite consulta automática desde fuera de Colombia. "
                     "Pide al usuario el texto oficial y envíalo con articulo_preparar."),
        }
    html = _decodificar(raw)
    return {
        "encontrada": True,
        "fuente": "Secretaría del Senado (Colombia)",
        "url": url,
        "archivo": archivo,
        "norma_id_sugerido": _norma_id_co(archivo),
        "titulo_pagina": _titulo(html),
        "ultima_actualizacion": _fecha_actualizacion(html),
        "siguiente_paso": "obtener_norma_externa(pais='co', ...) con los mismos datos para traer el texto por artículo.",
    }


def obtener_norma_co(tipo: str | None = None, numero: str | int | None = None, anio: str | int | None = None,
                     nombre: str | None = None, articulos: list[str] | None = None,
                     incluir_texto: bool = True) -> dict[str, Any]:
    """Texto vigente de la Secretaría del Senado, segmentado por artículo (con notas de vigencia aparte)."""
    archivo = archivo_senado(tipo, numero, anio, nombre)
    cache_key = ("co", archivo)
    cached = _cache_get(cache_key)
    if cached is not None:
        base = cached
    else:
        url = f"{SENADO_BASE}{archivo}.html"
        status, raw = _get(url)
        if status == 404 or not raw:
            return buscar_norma_co(tipo, numero, anio, nombre)
        paginas = [_decodificar(raw)]
        urls = [url]
        for n in range(1, _MAX_PAGINAS + 1):
            u = f"{SENADO_BASE}{archivo}_pr{n:03d}.html"
            s, r = _get(u)
            if s != 200 or not r:
                break
            paginas.append(_decodificar(r))
            urls.append(u)
        arts_all = segmentar_senado_co(paginas)
        base = {
            "url": url,
            "urls": urls,
            "fecha": _fecha_actualizacion(paginas[0]),
            "publicada": _fecha_publicacion(paginas[0]),
            "titulo_pagina": _titulo(paginas[0]),
            "norma_id": _norma_id_co(archivo),
            "arts": arts_all,
        }
        _cache_set(cache_key, base)
    url = base["url"]
    urls = base["urls"]
    fecha = base["fecha"]
    norma_id = base["norma_id"]
    arts = list(base["arts"])
    if articulos:
        from .consolidacion import slug_numero
        quiere = {slug_numero(str(a)) for a in articulos}
        arts = [a for a in arts if a["slug"] in quiere]
    salida = []
    for a in arts:
        item = {
            "numero": a["numero"],
            "titulo": a["titulo"],
            "estado": a["estado"],
            "modificado": a["modificado"],
            "notas_vigencia": a["notas"],
            "articulo_id_sugerido": f"{norma_id}/art/{a['slug']}",
        }
        if incluir_texto:
            item["texto"] = _sin_rotulo_final(a["texto"])
        salida.append(item)
    return {
        "fuente": "Secretaría del Senado (Colombia)",
        "fuente_oficial": url,
        "paginas": urls,
        "norma_id_sugerido": norma_id,
        "titulo_pagina": base["titulo_pagina"],
        "fecha_publicacion": base["publicada"],
        "version_a": fecha,
        "total_articulos": len(salida),
        "articulos": salida,
        "advertencia": ("Texto vigente compilado por la Secretaría del Senado, con anotaciones del editor separadas en "
                        "notas_vigencia. Cita la versión indicada en version_a. Para incorporar la norma completa a "
                        "IusGraph sin copiar artículos usa proponer(normas_externas=[...])."),
    }


# ---------------------------------------------------------------------------------------------- Chile (BCN)
BCN_BASE = "https://www.bcn.cl/leychile/api/v1"
BCN_ENV = "IUSGRAPH_BCN_API_KEY"
_NS_BCN = "{http://www.leychile.cl/esquemas}"
_TIPO_CL = {"ley": "ley", "decreto ley": "dl", "decreto con fuerza de ley": "dfl", "decreto": "decreto",
            "decreto supremo": "ds", "constitucion": "const", "norma de caracter general": "ncg", "circular": "circular"}

_INFO_CLAVE = {
    "como_obtenerla": "https://www.bcn.cl/leychile/consulta/legislacion_abierta_web_service",
    "condiciones": "https://www.bcn.cl/leychile/api/condiciones-de-uso",
    "mientras_tanto": ("Pide al usuario el texto oficial (leychile.cl → Navegar?idNorma=…) y envíalo con "
                       "articulo_preparar(origen_texto='bcn_leychile')."),
}


# Clave del usuario para la consulta en curso (parámetro `bcn_api_key` de las herramientas MCP). Tiene
# prioridad sobre la variable de entorno, que solo usa el MCP local de la app de escritorio. Nunca se guarda.
from contextvars import ContextVar

_CLAVE_BCN: ContextVar[str] = ContextVar("iusgraph_bcn_api_key", default="")


def _bcn_key() -> str:
    import os
    return _CLAVE_BCN.get().strip() or os.environ.get(BCN_ENV, "").strip()


def pedir_clave_cl() -> str:
    """Lo que la IA le dice a quien pide una norma chilena y todavía no tiene clave."""
    from .proyecto import actual

    s = actual()
    final = (f"Péguela en {s.web_url.rstrip('/')}/participa/#leychile (o en «Conectar mi IA», si usa la app). Recibirá una dirección personal: póngala en su IA en lugar "
             "de la dirección general." if s.web_url and s.mcp_url else f"Péguela en «Conectar mi IA», si usa la app, o en la variable {BCN_ENV} de su servidor.")
    return ("Para traer normas de Chile, la Biblioteca del Congreso pide una clave gratuita y personal. 1) Entre con su cuenta a "
            f"{_INFO_CLAVE['como_obtenerla']} y pida la «API KEY para servicios web». 2) {final} No la escriba en este chat.")


def _sin_clave_cl() -> dict[str, Any]:
    return {"disponible": False, "falta_clave": True, "pide_al_usuario": pedir_clave_cl(), "fuente": "BCN LeyChile (Chile)",
            "motivo": ("La BCN exige una API-KEY personal para su servicio web y no hay ninguna configurada "
                       "para este usuario. Explícale `pide_al_usuario` con tus palabras y no le pidas que escriba la clave en el chat."),
            **_INFO_CLAVE}


def _get_bcn(endpoint: str) -> bytes:
    import urllib.parse

    key = _bcn_key()
    sep = "&" if "?" in endpoint else "?"
    url = f"{BCN_BASE}/{endpoint.lstrip('/')}{sep}secret={urllib.parse.quote(key, safe='')}"
    req = urllib.request.Request(url, headers={"User-Agent": _UA})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise FuenteNoDisponible(
                f"BCN LeyChile rechazó la consulta ({e.code}). La API-KEY puede no estar activa todavía, haber superado su "
                "límite de uso, o no ser válida. Revisa su estado en bcn.cl/leychile → «API KEY para servicios web». "
                + _INFO_CLAVE["mientras_tanto"]) from e
        if e.code == 429:
            raise FuenteNoDisponible("BCN LeyChile: límite de consultas alcanzado; reintenta más tarde.") from e
        raise FuenteNoDisponible(f"BCN LeyChile respondió {e.code}.") from e
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
        detalle = str(e).replace(key, "***") if key else str(e)
        raise FuenteNoDisponible(f"No se pudo conectar con BCN LeyChile: {detalle}") from e


def _fecha_dmy(s: str | None) -> str | None:
    meses = {"JAN": 1, "ENE": 1, "FEB": 2, "MAR": 3, "APR": 4, "ABR": 4, "MAY": 5, "JUN": 6, "JUL": 7, "AUG": 8,
             "AGO": 8, "SEP": 9, "OCT": 10, "NOV": 11, "DEC": 12, "DIC": 12}
    m = re.fullmatch(r"(\d{1,2})-([A-Z]{3})-(\d{4})", (s or "").strip().upper())
    return f"{m.group(3)}-{meses[m.group(2)]:02d}-{int(m.group(1)):02d}" if m and m.group(2) in meses else (s or None)


def _norma_id_cl(tipo_desc: str, numero: str) -> str:
    t = _TIPO_CL.get(_sin_tildes(tipo_desc), re.sub(r"[^a-z0-9]+", "-", _sin_tildes(tipo_desc)).strip("-") or "norma")
    num = re.sub(r"[^a-z0-9]+", "-", _sin_tildes(numero)).strip("-")
    return f"cl/{t}/{num}"


def buscar_norma_cl(tipo: str | None = None, numero: str | int | None = None, anio: str | int | None = None,
                    nombre: str | None = None, cantidad: int = 10) -> dict[str, Any]:
    """Busca en BCN LeyChile por tipo+número o por texto libre (nombre)."""
    if not _bcn_key():
        return _sin_clave_cl()
    cadena = " ".join(str(x) for x in (tipo, numero, nombre) if x) or ""
    if not cadena.strip():
        raise ValueError("Indica tipo+numero (p. ej. ley 19496) o un nombre/texto a buscar.")
    import urllib.parse
    import xml.etree.ElementTree as ET
    raw = _get_bcn(f"servicio/61/?cadena={urllib.parse.quote_plus(cadena)}&cantidad={max(1, min(int(cantidad), 100))}")
    if not raw.strip():
        return {"fuente": "BCN LeyChile (Chile)", "total": "0", "resultados": [],
                "siguiente_paso": "obtener_norma_externa(pais='cl', id_norma=<id_norma>) para el texto por artículo."}
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as e:
        raise FuenteNoDisponible("BCN LeyChile devolvió una respuesta no XML o incompleta.") from e
    res = []
    for n in root.findall("Norma"):
        tn = n.find("TiposNumeros/TipoNumero")
        desc = (tn.findtext("Descripcion") if tn is not None else "") or ""
        num = (tn.findtext("Numero") if tn is not None else "") or ""
        pub = _fecha_dmy(n.findtext("FechaPublicacion"))
        res.append({
            "id_norma": n.findtext("IdNorma"),
            "tipo": desc, "numero": num,
            "titulo": (n.findtext("TituloNorma") or "").strip(),
            "fecha_publicacion": pub,
            "version_vigente_desde": n.findtext("InicioDeVigencia"),
            "url": n.findtext("Url"),
            "norma_id_sugerido": _norma_id_cl(desc, num) if num else None,
        })
    if numero:
        exactos = [r for r in res if re.sub(r"\D", "", r["numero"]) == re.sub(r"\D", "", str(numero))
                   and (not tipo or _sin_tildes(tipo) in _sin_tildes(r["tipo"]))
                   and (not anio or (r["fecha_publicacion"] or "").startswith(str(anio)))]
        res = exactos + [r for r in res if r not in exactos]
    return {"fuente": "BCN LeyChile (Chile)", "total": root.get("total"), "resultados": res,
            "siguiente_paso": "obtener_norma_externa(pais='cl', id_norma=<id_norma>) para el texto por artículo."}


def _texto_bcn(t: str) -> str:
    """El XML trae el texto partido a ~55 columnas: une líneas dentro de cada párrafo."""
    parrafos = re.split(r"\n\s*\n", t.replace("\r", "").replace("\xa0", " "))
    out = [re.sub(r"\s+", " ", p).strip() for p in parrafos]
    return "\n\n".join(p for p in out if p)


_HEAD_BCN = re.compile(r"^Art[íi]culo\s+([^.\-–—]{1,40}?)\s*[.\-–—]+\s*", re.IGNORECASE)


def obtener_norma_cl(id_norma: str | int | None = None, tipo: str | None = None, numero: str | int | None = None,
                     anio: str | int | None = None, nombre: str | None = None, fecha: str | None = None,
                     articulos: list[str] | None = None, incluir_texto: bool = True) -> dict[str, Any]:
    """Texto de BCN LeyChile por artículo (versión vigente, o la vigente a `fecha` AAAA-MM-DD)."""
    if not _bcn_key():
        return _sin_clave_cl()
    if not id_norma:
        b = buscar_norma_cl(tipo, numero, anio, nombre, cantidad=10)
        if not b.get("resultados"):
            return {"encontrada": False, "fuente": "BCN LeyChile (Chile)", "nota": "Sin resultados en BCN LeyChile."}
        id_norma = b["resultados"][0]["id_norma"]
    import xml.etree.ElementTree as ET
    from .consolidacion import slug_numero
    params = f"servicio/7/?idNorma={int(id_norma)}" + (f"&idVersion={fecha}" if fecha else "")
    cache_key = ("cl", int(id_norma), fecha or "")
    cached_xml = _cache_get(cache_key)
    if cached_xml is not None:
        raw = cached_xml["raw"]
    else:
        raw = _get_bcn(params)
        if raw.strip():
            _cache_set(cache_key, {"raw": raw})
    if not raw.strip():
        return {"encontrada": False, "fuente": "BCN LeyChile (Chile)", "id_norma": str(id_norma),
                "nota": f"BCN LeyChile no devolvió contenido para id_norma={id_norma}."}
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as e:
        raise FuenteNoDisponible("BCN LeyChile devolvió una respuesta no XML o incompleta.") from e
    ns = _NS_BCN
    tn = root.find(f"{ns}Identificador/{ns}TiposNumeros/{ns}TipoNumero")
    tipo_desc = (tn.findtext(f"{ns}Tipo") if tn is not None else "") or ""
    num = (tn.findtext(f"{ns}Numero") if tn is not None else "") or ""
    norma_id = _norma_id_cl(tipo_desc, num)
    quiere = {slug_numero(str(a)) for a in articulos} if articulos else None

    def es_art(e: Any) -> bool:
        return _sin_tildes(e.get("tipoParte") or "") in ("articulo", "disposicion transitoria")

    salida = []
    for e in root.iter(f"{ns}EstructuraFuncional"):
        if not es_art(e) or any(es_art(d) for d in e.iter(f"{ns}EstructuraFuncional") if d is not e):
            continue  # solo hojas: 'Artículo único' de un DFL que contiene el articulado no cuenta
        texto = _texto_bcn(e.findtext(f"{ns}Texto") or "")
        m = _HEAD_BCN.match(texto)
        numero_art = (e.findtext(f"{ns}Metadatos/{ns}NombreParte") or "").strip() or (m.group(1) if m else "")
        numero_art = re.sub(r"[°º]", "", numero_art).strip()
        if m:
            texto = texto[m.end():]
        if e.get("transitorio") == "transitorio" and "transit" not in numero_art.lower():
            numero_art = f"{numero_art} transitorio"
        slug = slug_numero(numero_art)
        if quiere is not None and slug not in quiere:
            continue
        derogado = e.get("derogado") == "derogado"
        item = {
            "numero": numero_art,
            "estado": "DEROGADO" if derogado else "VIGENTE",
            "version_desde": e.get("fechaVersion"),
            "id_parte_bcn": e.get("idParte"),
            "articulo_id_sugerido": f"{norma_id}/art/{slug}",
        }
        if incluir_texto:
            item["texto"] = texto
        salida.append(item)
    titulo = (root.findtext(f"{ns}Metadatos/{ns}TituloNorma") or "").strip()
    ident = root.find(f"{ns}Identificador")
    return {
        "fuente": "BCN LeyChile (Chile)",
        "fuente_oficial": f"https://www.leychile.cl/Navegar?idNorma={int(id_norma)}&idVersion={root.get('fechaVersion')}",
        "id_norma": str(id_norma),
        "norma_id_sugerido": norma_id,
        "tipo": tipo_desc, "numero": num, "titulo": titulo,
        "norma_derogada": root.get("derogado") == "derogado",
        "fecha_publicacion": ident.get("fechaPublicacion") if ident is not None else None,
        "version_a": root.get("fechaVersion"),
        "total_articulos": len(salida),
        "articulos": salida,
        "advertencia": ("Texto oficial de BCN LeyChile. Cita la versión indicada en version_a (y version_desde de cada "
                        "artículo). Para incorporar la norma completa a IusGraph sin copiar artículos usa "
                        "proponer(normas_externas=[...])."),
    }


def _con_clave(fn, pais: str, kw: dict[str, Any]) -> dict[str, Any]:
    token = _CLAVE_BCN.set((kw.pop("bcn_api_key", None) or "").strip())
    try:
        return fn(pais, **kw)
    finally:
        _CLAVE_BCN.reset(token)


def buscar_norma_externa(pais: str, **kw: Any) -> dict[str, Any]:
    if "bcn_api_key" in kw:
        return _con_clave(buscar_norma_externa, pais, kw)
    p = _codigo(pais)
    if p == "co":
        kw.pop("id_norma", None)
        return buscar_norma_co(**kw)
    if p == "cl":
        kw.pop("id_norma", None)
        return buscar_norma_cl(**kw)
    c = _oficial(p)
    return c.buscar(**kw) if c else _sin_fuente(pais)


def obtener_norma_externa(pais: str, **kw: Any) -> dict[str, Any]:
    if "bcn_api_key" in kw:
        return _con_clave(obtener_norma_externa, pais, kw)
    p = _codigo(pais)
    if p == "co":
        kw.pop("id_norma", None)
        kw.pop("fecha", None)
        return obtener_norma_co(**kw)
    if p == "cl":
        return obtener_norma_cl(**kw)
    c = _oficial(p)
    return _como_dict(next(iter(c.obtener(**{k: v for k, v in kw.items() if k not in ("articulos", "incluir_texto", "fecha")}))), kw) if c else _sin_fuente(pais)


def _codigo(pais: str) -> str:
    from .jurisdicciones import resolver_codigo

    return resolver_codigo(str(pais or "")) or _sin_tildes(str(pais or "")).strip()[:2]


def _oficial(pais: str) -> Any:
    from .conectores import conector_oficial

    return conector_oficial(pais)


def _sin_fuente(pais: str) -> dict[str, Any]:
    return {"disponible": False, "nota": f"No hay consulta en vivo para {pais!r}. Para Perú usa el conector SPIJ; en línea están: {', '.join(paises_en_vivo())}."}


def paises_en_vivo() -> list[str]:
    from .jurisdicciones import todas

    return [j.codigo for j in todas() if _oficial(j.codigo)]


def _como_dict(n: Any, kw: dict[str, Any]) -> dict[str, Any]:
    """Una norma de un conector, con el texto que rige hoy (o en `fecha`), en el formato de esta herramienta."""
    from datetime import date

    from .consolidacion import slug_numero
    from .models import is_active_at_date

    corte = kw.get("fecha") or date.today().isoformat()
    quiere = {slug_numero(str(a)) for a in kw.get("articulos") or []}
    arts = []
    for a in n.articulos:
        slug = slug_numero(a.numero)
        if not is_active_at_date(a.vigente_desde, a.vigente_hasta, corte) or (quiere and slug not in quiere):
            continue
        item = {"numero": a.numero, "titulo": a.titulo, "estado": a.estado, "version_desde": a.vigente_desde, "notas_vigencia": a.notas,
                "articulo_id_sugerido": f"{n.norma_id}/art/{slug}"}
        if kw.get("incluir_texto", True):
            item["texto"] = a.texto
        arts.append(item)
    return {"fuente": n.fuente, "fuente_oficial": n.fuente_oficial, "norma_id_sugerido": n.norma_id, "tipo": n.tipo, "numero": n.numero,
            "titulo": n.titulo, "norma_derogada": n.derogada, "version_a": n.version_a, "total_articulos": len(arts), "articulos": arts,
            "advertencia": "Texto consolidado de la fuente oficial. Cita version_desde de cada artículo."}
