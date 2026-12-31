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
                     "Pide al usuario el texto oficial y envíalo con proponer(articulos=[…])."),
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
                       "proponer(articulos=[{…, origen_texto: 'bcn_leychile'}])."),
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
    guardar = (f"péguela en {s.web_url.rstrip('/')}/es/participa/#leychile y use en su IA la dirección personal que recibirá"
               if s.web_url and s.mcp_url else f"péguela en «Conectar mi IA», si usa la app, o en la variable {BCN_ENV} de su servidor")
    return ("Para traer normas de Chile, la Biblioteca del Congreso pide una clave gratuita y personal. 1) Entre con su cuenta a "
            f"{_INFO_CLAVE['como_obtenerla']} y pida la «API KEY para servicios web». 2) Péguela en este chat. Se usa para esta consulta y {s.nombre} no la guarda, "
            f"aunque queda escrita en la conversación. 3) Si prefiere guardarla para no repetirla, {guardar}.")


def _sin_clave_cl() -> dict[str, Any]:
    return {"disponible": False, "falta_clave": True, "pide_al_usuario": pedir_clave_cl(), "fuente": "BCN LeyChile (Chile)",
            "motivo": ("La BCN exige una API-KEY personal para su servicio web y no hay ninguna configurada "
                       "para este usuario. Explícale `pide_al_usuario` con tus palabras. Cuando te dé la clave, repite la llamada con "
                       "params.bcn_api_key y ponla en cada consulta a LeyChile de esta conversación. No la repitas en tus respuestas "
                       "ni la pongas en una propuesta, que es pública."),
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


def refunde(titulo: str, tipo: str, numero: str | int, nombre: str = "", anio: str = "") -> bool:
    """El título es el de la norma que fija el texto refundido de esa ley: «Fija texto refundido, coordinado y sistematizado de la Ley N° 19.496…».

    Algunos títulos dicen el nombre y no el número («… de la Ley de Tránsito»): para esos sirve `nombre`. `anio` separa los números repetidos.
    """
    llano = lambda x: re.sub(r"\s+", " ", re.sub(r"(?<=\d)\.(?=\d{3}\b)", "", _sin_tildes(x)))  # noqa: E731
    m = re.match(r"\W*(?:.{0,40}?\W )?fija\s+(?:el\s+)?texto refundido\b(.*)", llano(titulo))
    clase = {"ley": r"(?<!decreto )(?<!fuerza de )ley", "dl": r"decreto ley"}.get(_TIPO_CL.get(_sin_tildes(tipo), _sin_tildes(tipo)))
    if not m or not clase or re.match(r"\W*(?:modifica|rectifica|deroga|complementa)", llano(titulo)):
        return False
    alcance = re.split(r"\bcon las normas\b", m.group(1))[0]  # «… con las normas no derogadas del DFL 1»: esas no se refunden enteras
    if c := re.search(rf"\b{clase}\s+(?:n\S{{0,3}}\s*)?{re.sub(r'[^0-9]', '', str(numero))}\b(?:,? (?:de|del) (?:\d+ de \w+ de )?(\d{{4}}))?", alcance):
        return not (anio and c.group(1) and abs(int(anio) - int(c.group(1))) > 1)
    propio = llano(nombre).strip(" .")
    return bool(re.match(r"ley (?:general |organica |sobre |de )", propio) and len(propio) > 12 and re.search(rf"\b(?:de|del) (?:la )?{re.escape(propio)}\W*$", alcance))


def texto_refundido_cl(tipo: str, numero: str | int, version_a: str | None, titulo: str = "", publicada: str | None = None) -> dict[str, Any] | None:
    """La norma que fijó el texto refundido de una ley o decreto ley, si la hay.

    LeyChile no dice en la ley antigua que la reemplazaron: la deja como estaba y la muestra «no derogada».
    `reemplaza` es cierto cuando la ley antigua dejó de cambiar y el texto refundido es el que se sigue reformando.
    """
    if _TIPO_CL.get(_sin_tildes(tipo), _sin_tildes(tipo)) not in ("ley", "dl") or not (n := re.sub(r"\D", "", str(numero))):
        return None
    clave = ("cl-refundido", _sin_tildes(tipo), n, (publicada or "")[:4])
    hallado = _cache_get(clave)
    if hallado is None:
        base = "fija texto refundido coordinado y sistematizado"
        pedidos = [f"{base} de la {_sin_tildes(tipo)} {int(n):,}".replace(",", ".")]
        if _sin_tildes(titulo).startswith("ley "):
            pedidos.append(f"{base} de la {_sin_tildes(titulo)}")
        normas: list[dict[str, Any]] = []
        for q in pedidos:
            normas = normas or [x for x in _leer_busqueda_cl(q, 20)["resultados"]
                                if _sin_tildes(x["tipo"]).startswith("decreto") and refunde(x["titulo"], tipo, n, titulo, (publicada or "")[:4])
                                and (x["fecha_publicacion"] or "") > (publicada or "")]
        hallado = {"normas": normas}
        _cache_set(clave, hallado)
    if not hallado["normas"]:
        return None
    x = max(hallado["normas"], key=lambda x: x["fecha_publicacion"] or "")
    dia = x["fecha_publicacion"] or ""
    nid = f"{x['norma_id_sugerido']}-{dia[:4]}" if x["norma_id_sugerido"] and dia else x["norma_id_sugerido"]  # los DFL repiten número cada año
    return {**x, "norma_id_sugerido": nid, "reemplaza": not version_a or version_a <= dia or version_a < (x["version_vigente_desde"] or "")}


def aviso_refundido(nombre: str, x: dict[str, Any], version_a: str | None = None) -> str:
    otra = f"{x['tipo']} {x['numero']} («{x['titulo'].strip()}»), publicado el {x['fecha_publicacion']}"
    if x["reemplaza"]:
        return (f"{nombre} no es el texto vigente. La reemplazó un texto refundido: {otra}. LeyChile la conserva como estaba"
                + (f" el {version_a}" if version_a else "") + f". Usa id_norma={x['id_norma']}.")
    return f"Hay un texto refundido de {nombre}: {otra}, id_norma={x['id_norma']}. Comprueba cuál corresponde citar."


def buscar_norma_cl(tipo: str | None = None, numero: str | int | None = None, anio: str | int | None = None,
                    nombre: str | None = None, cantidad: int = 10) -> dict[str, Any]:
    """Busca en BCN LeyChile por tipo+número o por texto libre (nombre)."""
    if not _bcn_key():
        return _sin_clave_cl()
    cadena = " ".join(str(x) for x in (tipo, numero, nombre) if x) or ""
    if not cadena.strip():
        raise ValueError("Indica tipo+numero (p. ej. ley 20009) o un nombre/texto a buscar.")
    r = _leer_busqueda_cl(cadena, cantidad)
    res = r["resultados"]
    if numero:
        exactos = [x for x in res if re.sub(r"\D", "", x["numero"]) == re.sub(r"\D", "", str(numero))
                   and (not tipo or _sin_tildes(tipo) in _sin_tildes(x["tipo"]))
                   and (not anio or (x["fecha_publicacion"] or "").startswith(str(anio)))]
        r["resultados"] = exactos + [x for x in res if x not in exactos]
        for x in exactos[:2]:
            try:
                nueva = texto_refundido_cl(x["tipo"], x["numero"], x["version_vigente_desde"], x["titulo"], x["fecha_publicacion"])
            except FuenteNoDisponible:
                continue  # al pedir el texto se vuelve a comprobar, y ahí sí se avisa si no se pudo
            if nueva:
                x["texto_refundido"] = nueva
                x["aviso"] = aviso_refundido(f"{x['tipo']} {x['numero']}", nueva, x["version_vigente_desde"])
    return r


def _leer_busqueda_cl(cadena: str, cantidad: int) -> dict[str, Any]:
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
    return {"fuente": "BCN LeyChile (Chile)", "total": root.get("total"), "resultados": res,
            "siguiente_paso": "obtener_norma_externa(pais='cl', id_norma=<id_norma>) para el texto por artículo."}


def _texto_bcn(t: str) -> str:
    """El XML trae el texto partido a ~55 columnas y con sangría al comenzar cada párrafo o literal: une las demás líneas."""
    t = t.replace("\r", "").replace("\xa0", " ")
    out: list[str] = []
    for p in re.split(r"\n\s*\n|\n(?=[ \t]{3,}\S)", t):
        p = re.sub(r"\s+", " ", p).strip()
        if out and p[:1].islower() and not re.match(r"[a-zñ]{1,2}\s?[).\-]|[ivxl]+\s?[).\-]", p):
            out[-1] += f" {p}"  # una frase no empieza en minúscula: la sangría era del original impreso
        elif p:
            out.append(p)
    return "\n\n".join(out)


# Algunas normas traen las notas del editor en una columna aparte, a la derecha del texto y a partir de la columna 68
_COLUMNA_NOTAS = 66
_MARGEN_DERECHO = re.compile(r"^(?:.{%d,}(?<=  )| {%d,})(?=\S)" % (_COLUMNA_NOTAS, _COLUMNA_NOTAS - 6))
# Tras una línea corta la nota empieza antes: hace falta un hueco ancho y que lo que sigue se lea como nota
_NOTA_ADELANTADA = re.compile(
    r"(?<=\S)( {4,})(?=(?:CPR\b|LEY N|Ley N|L\. ?\d|D\.O|D\.F\.L|D\.L\.|Arts?\. ?(?:\d|único|séptimo)|ART\. ?\d|N[°º] ?\d|\d{1,2}[°º] N|"
    r"único\b|letras? [a-z]\)|DISPOSICION\b|TRANSITORIA\b|\d{2}\.\d{2}\.\d{4}))")

# Y la línea que, corrida hacia el texto, solo trae la referencia de una nota
_SOLO_NOTA = re.compile(r"^ {6,}(?:CPR Art\.? ?\d[^a-z]{0,20}|LEY N[°º] ?\d{2}\.\d{3}(?: Art\.)?|L\. ?\d{1,2}\.\d{3}|Art\. \d+[°º] N[°º] ?\d+\)?|D\.O\. ?\d{2}\.\d{2}\.\d{4})$")


def quitar_columna_de_notas(texto: str) -> str:
    """Corta lo que cada línea tiene en la columna de las notas; la línea que era solo nota desaparece."""
    salida = []
    for linea in texto.replace("\r", "").split("\n"):
        linea = linea.rstrip()
        if _SOLO_NOTA.match(linea):
            continue
        corte = m.end() if (m := _MARGEN_DERECHO.match(linea)) else None
        if (m := _NOTA_ADELANTADA.search(linea)) and len(linea[m.end():]) <= 30 and (corte is None or m.start(1) < corte):
            corte = m.start(1)
        if corte is None:
            salida.append(linea)
        elif resto := linea[:corte].rstrip():
            salida.append(resto)
    return "\n".join(salida)


# Encabezado que BCN repite al inicio del cuerpo: «Artículo 1° A las…», «Art. 11. …», «"Artículo 1º.- En…»
_HEAD_BCN = re.compile(
    r"^[\"“«]?\s*(?:Art[íi]culo|ART[ÍI]CULO|Art\.|ART\.)\s+"
    r"((?:\d+|[úu]nico|primero|segundo|tercero|cuarto|quinto|sexto|s[eé]ptimo|octavo|noveno|d[eé]cimo(?:\s?(?:primero|segundo|tercero))?"
    r"|und[eé]cimo|duod[eé]cimo)(?:\s*[°º])?(?:\s*(?:bis|ter|qu[aá]ter)\b)?(?:\s+[A-ZÑ](?=\s*[.\-–—]))?)"
    r"(?:\s+transitorio)?\s*[°º]?\s*[.\-–—:]*\s*",
    re.IGNORECASE,
)


def quitar_encabezado_repetido(texto: str, numero: str = "") -> str:
    """Quita el «Artículo N.-» con que empieza el cuerpo, solo si es el del propio artículo."""
    from .consolidacion import slug_numero

    m = _HEAD_BCN.match(texto)
    if not m:
        return texto
    base = lambda x: re.sub(r"-(?:transitorio|del-art.*|p\d+)$", "", slug_numero(re.sub(r"[°º]|\(.*?\)", "", x)))
    if numero and base(numero) != base(m.group(1)):
        return texto
    return texto[m.end():]


def quitar_ordinal_repetido(texto: str, numero: str) -> str:
    """Quita el «VIGÉSIMA.-» con que empieza una disposición transitoria, solo si es su propio número."""
    m = re.match(r"\s*([^\W\d_]+(?:\s+[^\W\d_]+){0,2})\s*\.\s*-?\s*", texto)
    propio = lambda x: re.sub(r"\s|transitori[oa]", "", _sin_tildes(x).lower())
    return texto[m.end():] if m and propio(m.group(1)) == propio(numero) else texto


_ENCABEZADO_DEROGADO = (
    r"Art(?:[íi]culo\s+|\.\s*)(?:\d+(?:[\s\-–—]+[A-Z]\b|\s+(?:bis|ter|qu[áa]ter|quinquies|sexies|septies|octies|nonies|decies)\b)?"
    r"(?:\s*[.°º\-–—]+)*(?:\s*\(\d+[^)]{0,12}\))?\s*[.°º\-–—]+[\s.\-–—]*)?")


def es_texto_derogado(texto: str) -> bool:
    """El artículo entero es «Derogado.», «Suprimido.» o «Eliminado.», lo diga o no el atributo del XML.

    Puede conservar su encabezado: «Artículo 145-L. Eliminado.», «Art. 31 (32). Derogado.», «ART. 366 quinquies. Derogado.»,
    o solo el número antiguo si ya se quitó el resto: «(32). Derogado.».
    """
    return bool(re.fullmatch(rf"\s*(?:{_ENCABEZADO_DEROGADO}|\(\d+[^)]{{0,12}}\)[\s.°º\-–—]*)?(?:Derogad|Suprimid|Eliminad)[oa][\s.\-–—]*", texto, re.IGNORECASE))


def parece_cortado(texto: str) -> bool:
    """El servicio de LeyChile corta algunos artículos a mitad de palabra, casi siempre tras una tilde («en el artí»)."""
    return bool(re.search(r"[a-záéíóúüñ,]$", texto.rstrip()))


# --- Notas al margen de BCN («Ley N° 19.496 Art. 10 D.O. 07.03.1997») intercaladas en el texto ----------------------
_HAY_NOTAS = re.compile(r"D\.O\. ?\d{2}\.\d{2}\.\d{4}|D\.F\.L\.? ?\d{3}\b|\bART\. ?\d|\bD\.L\. \d\.\d{3}")
_NOTA_FIRME = re.compile(
    r"D\.O\. ?\d{2}\.\d{2}\.\d{3,4}"
    r"|\b(?:Ley|LEY) N[°º] ?\d{2}\.\d{3}(?![\d.]|\s*,| de \d{4}| pas[óo])"
    r"|\bLey N°(?= (?!\d))"
    r"|\bD\.F\.L\.? ?\d{3}(?!\d)"
    r"|\bD\.L\. \d\.\d{3}(?!\d)"
    r"|\bERT\. \d{1,3}"  # errata de «ART.» en el propio margen
    r"|\bART\.(?: ?\d{1,3}°?(?: (?:bis|ter)\b)?(?: [A-D](?=\s+[a-záéíóúñ]|\s*$|\s+RECT))?)?"
    r"|\bArt\.(?: (?:\d{1,3}°?|único|noveno|Duodécimo)(?![\w]))?(?: transitorio)?(?: N[°º](?: ?\d{1,3}\)?(?![\d.]))?)?"
    r"(?: letras?\b(?: [a-z]\)(?!\w))?)?"
    r"|\bRECTIFICACION\b|\bTransit\b\.?|(?<=[a-záéíóú] )Inciso \d°"
    # restos de «Art. 1 N° 44 letra b) numerales i y ii» cuando la columna los parte
    r"|\bDuodécimo N° ?\d\)|\bN° ?\d{1,2}\)|\bN° ?\d{1,2} letra [a-z]\)(?= D\.O\.)"
    r"|(?<![\w.])\d{1,2} N° ?\d{1,2} letra\b|\bnumerales [ivx]+(?:, [ivx]+)* y [ivx]+\b(?! del)"
)
_LINEA_MARGEN = 80  # la columna del texto mide unas 55 letras: la nota sigue como mucho una línea después


def _continuacion(texto: str, desde: int, patron: str, ocupado: list[tuple[int, int]]) -> tuple[Any, bool]:
    """Resto de una nota partida en la línea siguiente. Devuelve ``(coincidencia, dudosa)``."""
    cercanos = [m for m in re.compile(patron).finditer(texto, desde, min(len(texto), desde + _LINEA_MARGEN + 30))
                if m.start() - desde <= _LINEA_MARGEN]
    # «lo señalado en la letra c) D.O. 21.10.2011 del artículo 2 bis»: la letra es de la ley y solo la fecha es nota
    cercanos = [m for m in cercanos if not (m.group().startswith("letra") and texto[:m.start()].endswith((" la ", "\nla "))
                                            and re.match(r"\s*(?:D\.O\. ?[\d.]+)?\s*(?:del?|anterior|precedente)\b", texto[m.end():]))]
    hallados = [m for m in cercanos if not any(a < m.end() and m.start() < b for a, b in ocupado)]
    if not hallados:
        return None, not cercanos  # si ya se quitó como nota firme, no hay duda
    ante_fecha = [m for m in hallados if texto[m.end():].lstrip().startswith("D.O.")]
    if ante_fecha:
        return ante_fecha[0], False
    # un literal de la propia ley empieza párrafo o sigue a «.», «:» o «;»
    sueltos = [m for m in hallados if not re.search(r"(?:^|[.:;]|\n)[ \t]*$", texto[:m.start()])] or hallados
    return (sueltos[0], False) if len(sueltos) == 1 else (None, True)


def _tramos_de_notas(texto: str) -> tuple[list[tuple[int, int]], bool]:
    tramos = [m.span() for m in _NOTA_FIRME.finditer(texto)]
    if "ART." in texto:  # DFL 3 de 1997: el margen escribe «N° 4 bis» y el articulado «Nº»
        tramos += [m.span() for m in re.finditer(r"\bN° ?\d{1,2}(?: bis| ter)?(?![\d.°º\w])", texto)
                   if not re.search(r"(?:[Ll]eye?s?|artículos?|Decreto) $", texto[:m.start()])
                   and not any(a <= m.start() < b for a, b in tramos)]
        tramos += [m.span() for m in re.finditer(r"\bLey \d{2}\.\d{3}(?= que\b)", texto)]
    dudoso = False
    if re.search(r"\bArt\. (?:\d+°?|único) N°", texto):
        # «letra c)» suelta: es nota, salvo que la frase la cite («la letra c) del inciso», «se refiere la letra c)»)
        tramos += [
            m.span() for m in re.finditer(r"\bletra [a-z]\)(?!\s*(?:del?|anterior|precedente)\b|\s*D\.O\. ?[\d.]+\s+del?\b|\s*[.,;:])", texto)
            if not re.search(r"(?:refieren?|señalad\w+ en|indicad\w+ en|dispuesto en|establecid\w+ en|contemplad\w+ en) (?:la )?$", texto[:m.start()])
            and not any(a < m.end() and m.start() < b for a, b in tramos)
        ]
    for a, b in sorted(tramos):
        nota, fin = texto[a:b], b
        pasos: list[tuple[str, bool]] = []  # (patrón, obligatorio)
        letra = (r"(?<![\wáéíóú(])[a-z]\)(?!\w)", True)
        if nota == "ART.":  # «ART. Décimo / Cuarto»
            pasos = [(r"\b(?:Décimo|Cuarto)\b", False), (r"\b(?:Décimo|Cuarto)\b", False)]
        elif re.fullmatch(r"Art\.", nota):
            pasos = [(r"(?<![\w.°º])(?:Duodécimo N° ?\d\)|\d{1,2} N° ?\d{1,2} letra\b|\d{1,3}(?![\d.)])|único\b)", True)]
        elif nota.endswith("Duodécimo N°"):  # «Art. Duodécimo N°» / «4) letra c)»
            pasos = [(r"(?<![\w.])\d\)", True), (r"(?<!\w)letra [a-z]\)", True)]
        elif nota.endswith(("N°", "Nº")) and nota.startswith("Art."):
            pasos = [(r"(?<![\w.])\d{1,3}\)?(?![\d.°º\w])", True)]
        elif nota.endswith("letra"):
            pasos = [letra]
        elif nota.endswith("letras"):  # «letras a), b) y c)» partido en dos líneas
            pasos = [(r"(?<![\w(])[a-z]\)(?: y [a-z]\)|,)?", True)]
            tramos += [m.span() for m in re.compile(r"(?<![\w(])[a-z]\) y [a-z]\)(?= D\.O\.)").finditer(texto, b, b + 3 * _LINEA_MARGEN)]
        elif nota.endswith("Duodécimo"):
            pasos = [(r"(?<!\w)N°", True), (r"(?<![\w.])\d\)", True), (r"(?<!\w)letra [a-z]\)", True)]
        elif nota == "Ley N°":
            n = re.compile(r"(\d{2}\.\d{3}) \1").search(texto, b, b + 200)
            if n:
                tramos.append((n.start() + len(n.group(1)) + 1, n.end()))
            else:
                n, d = _continuacion(texto, b, r"(?<![\w.])\d{2}\.\d{3}(?![\d])", tramos)
                tramos += [n.span()] if n else []
                dudoso |= d
            continue
        elif nota.startswith("Duodécimo"):
            pasos = [(r"(?<!\w)letra [a-z]\)", False)]
        elif nota.startswith("Art."):
            pasos = [(r"(?<![\w])(?:transitorio )?N[°º] ?\d{1,3}(?![\d.])(?= D\.O\.)|(?<!\w)(?:letra )?[a-z]\)(?= D\.O\.)|(?<!\w)letra [a-z]\)(?= D\.O\.)", False)]
        for patron, obligatorio in pasos:
            m, d = _continuacion(texto, fin, patron, tramos)
            if not obligatorio and m is None:
                continue
            if m is None:
                dudoso |= d
                break
            tramos.append(m.span())
            fin = m.end()
            if m.group().startswith("Duodécimo"):
                pasos.append((r"(?<!\w)letra [a-z]\)", True))
            if m.group().endswith("letra"):
                pasos.append(letra)
        if re.search(r"letra [a-z]\)$", nota):  # «d) párrafo 2°.» cierra algunas notas
            m = re.compile(r"párrafo \d°\.(?= D\.O\.)").search(texto, b, b + _LINEA_MARGEN + 30)
            tramos += [m.span()] if m else []
    return sorted(set(tramos)), dudoso


def quitar_notas_margen(texto: str) -> tuple[str, list[str], bool]:
    """Devuelve ``(texto sin notas, notas quitadas, dudoso)``; no toca textos sin rastro inequívoco de margen."""
    if not _HAY_NOTAS.search(texto):
        return texto, [], False
    tramos, dudoso = _tramos_de_notas(texto)
    quitadas = [texto[a:b] for a, b in tramos]
    limpio, ult = [], 0
    for a, b in tramos:
        entre = texto[ult:a]
        if ult and entre.strip() == "," and re.search(r"N°$|N° ?\d+$", texto[:ult]):  # «N° 7, N° 2)»: la coma es de la nota
            entre = ""
        limpio.append(entre)
        ult = max(ult, b)
        if texto[ult:].lstrip(" ")[:1] in (",", ".", ";", ":"):  # la nota caía antes de un signo: sin espacio suelto
            limpio[-1] = limpio[-1].rstrip(" ")
        else:
            limpio.append(" ")
    limpio.append(texto[ult:])
    parrafos = [re.sub(r"[ \t]+", " ", p).strip() for p in "".join(limpio).split("\n\n")]
    salida = "\n\n".join(p for p in parrafos if p)
    dudoso |= bool(re.search(r"\bArt\.|\bART\.|D\.O\.|D\.F\.L|\bDFL N°|\bLey N°(?! ?\d{2}\.\d{3}\s*,)", salida))
    # La copia de BCN a veces pierde el principio del párrafo que lleva la nota («Las multas impuestas» → «impuestas»)
    dudoso |= bool(re.search(
        r"(?:^|\n\n)[a-záéíóú]{2,}\b|[a-záéíóú]{3}\. [a-záéíóú]{2,}\b|\b\d\.- [a-záéíóú]{2,}\b|\bciso derogado\b|\bNone\b"
        r"|(?<![\w(“\"])[bcdf-hj-np-tvxz] (?=[a-záéíóú])|(?<!artículo )\b\d+ bis (?=mediante)", salida))
    return salida, quitadas, dudoso


# --- Vigencia diferida --------------------------------------------------------------------------------------------
_NOMBRES_MES = "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre".split()
_NUM_MESES = {"tres": 3, "seis": 6, "nueve": 9, "doce": 12, "dieciocho": 18, "veinticuatro": 24}
_ENTRA = re.compile(r"entrar[áa]n? en (?:vigencia|vigor)\s+(?:el )?(?:(\d{1,2})[°º]? de (\w+) de (\d{4})|(\w+) meses después de su publicación)", re.IGNORECASE)


def _sumar_meses(iso: str, n: int) -> str:
    """El día siguiente de cumplirse el plazo: la Ley 20.720, publicada el 09-01-2014, rige en LeyChile desde el 10-10-2014."""
    from calendar import monthrange
    from datetime import date, timedelta

    d = date.fromisoformat(iso)
    a, m = divmod(d.year * 12 + d.month - 1 + n, 12)
    return (date(a, m + 1, min(d.day, monthrange(a, m + 1)[1])) + timedelta(days=1)).isoformat()


def vigencia_diferida(articulos: list[dict[str, Any]], publicacion: str | None) -> None:
    """Si el primer transitorio aplaza la ley, los artículos no quedan vigentes desde su ``fechaVersion``.

    Solo corrige los que aún llevan la fecha de publicación. Con excepciones («salvo…») la fecha se calcula pero se
    marca para cotejo; si no se puede saber a qué artículos alcanza, solo se marca.
    """
    primero = next((a for a in articulos if re.match(r"(?:primero|1)(?: \(.*\))? transitorio$", str(a.get("numero", "")), re.IGNORECASE)), None)
    m = _ENTRA.search(str((primero or {}).get("texto") or ""))
    if not m or not publicacion:
        return
    frase = primero["texto"][:m.end()]
    if m.group(1):
        mes = m.group(2).lower().replace("setiembre", "septiembre")
        if mes not in _NOMBRES_MES:
            return
        fecha = f"{m.group(3)}-{_NOMBRES_MES.index(mes) + 1:02d}-{int(m.group(1)):02d}"
    elif m.group(4).lower() in _NUM_MESES:
        fecha = _sumar_meses(publicacion, _NUM_MESES[m.group(4).lower()])
    else:
        return
    alcance = re.search(r"en los artículos ([\w, ]+?) permanentes", frase)
    if alcance:
        quienes = set(re.split(r",\s*|\s+y\s+", alcance.group(1).lower()))
    elif re.search(r"\b(?:La presente ley|Esta ley) entrar", frase):
        quienes = None
    else:
        quienes = set()
    salvedad = bool(re.search(r"\bsalvo\b|sin perjuicio|excepci", primero["texto"], re.IGNORECASE))
    for a in articulos:
        numero = str(a.get("numero", "")).lower()
        if "transitorio" in numero or a.get("version_desde") != publicacion:
            continue
        if quienes is None or numero in quienes:
            a["version_desde"] = fecha
        if salvedad or quienes == set():
            a.setdefault("notas_vigencia", []).append(f"Cotejar: vigencia diferida según el artículo primero transitorio («{m.group(0)}»).")


_UNIDAD_BCN = re.compile(
    r"^[\"“]?\s*(LIBRO|T[ÍI]TULO|CAP[ÍI]TULO|P[ÁA]RRAFO|SECCI[ÓO]N)\s+((?:[IVXLC]+|\d+|PRELIMINAR|FINAL|ÚNICO|PRIMERO|SEGUNDO|TERCERO|CUARTO|QUINTO)(?![^\W_ºª])(?:\s?[A-Z]\b)?)"
    r"[°º]?\s*[.:\-–—]*\s*(.{0,200})", re.IGNORECASE | re.DOTALL,
)


def leer_xml_cl(raw: bytes, columna: bool = False) -> dict[str, Any]:
    """Ficha y artículos de una norma en el XML de LeyChile (recién pedido o guardado).

    Con ``columna`` las notas del editor se cortan por el lugar que ocupan en cada línea, antes de unir los párrafos.
    """
    import xml.etree.ElementTree as ET

    from .consolidacion import slug_numero

    try:
        root = ET.fromstring(raw)
    except ET.ParseError as e:
        raise FuenteNoDisponible("BCN LeyChile devolvió una respuesta no XML o incompleta.") from e
    ns = _NS_BCN
    tn = root.find(f"{ns}Identificador/{ns}TiposNumeros/{ns}TipoNumero")
    tipo_desc = (tn.findtext(f"{ns}Tipo") if tn is not None else "") or ""
    num = (tn.findtext(f"{ns}Numero") if tn is not None else "") or ""
    norma_id = _norma_id_cl(tipo_desc, num)

    def es_art(e: Any) -> bool:
        return _sin_tildes(e.get("tipoParte") or "") in ("articulo", "disposicion transitoria")

    padre = {h: p for p in root.iter() for h in p}

    def ruta(e: Any) -> list[dict[str, str]]:
        out: list[dict[str, str]] = []
        while (e := padre.get(e)) is not None:
            m = _UNIDAD_BCN.match(_texto_bcn(e.findtext(f"{ns}Texto") or "")) if e.tag == f"{ns}EstructuraFuncional" and not es_art(e) else None
            if m:
                nivel = _sin_tildes(m.group(1)).lower()
                rotulo = re.sub(r"\s+", " ", m.group(3)).strip(" .-–—")
                rotulo = re.sub(r"^A? ?L\. ?\d{1,2}\.\d{3} (?=[A-ZÁÉÍÓÚ]{4})", "", rotulo)  # nota al margen pegada al rótulo
                out.insert(0, {"nivel": nivel, "id": slug_numero(m.group(2)), "rotulo": rotulo[:160] or f"{m.group(1).capitalize()} {m.group(2)}"})
        return out

    def en_transitorias(e: Any) -> bool:
        """LeyChile a veces marca «no transitorio» lo que ella misma agrupa bajo «Disposiciones transitorias» (Ley 21.521)."""
        while (e := padre.get(e)) is not None:
            if e.tag == f"{ns}EstructuraFuncional" and re.match(r"(?i)\W*(?:disposiciones|art[íi]culos)\s+transitori[oa]s", (e.findtext(f"{ns}Texto") or "").strip()):
                return True
        return False

    salida = []
    for e in root.iter(f"{ns}EstructuraFuncional"):
        if not es_art(e) or any(es_art(d) for d in e.iter(f"{ns}EstructuraFuncional") if d is not e):
            continue  # solo hojas: 'Artículo único' de un DFL que contiene el articulado no cuenta
        crudo = e.findtext(f"{ns}Texto") or ""
        if columna:  # con las notas en su columna no se buscan dentro de las frases: se perderían leyes citadas en el texto
            texto, dudoso = _texto_bcn(quitar_columna_de_notas(crudo)), False
        else:
            texto, _, dudoso = quitar_notas_margen(_texto_bcn(crudo))
        m = _HEAD_BCN.match(texto)
        numero_art = (e.findtext(f"{ns}Metadatos/{ns}NombreParte") or "").strip() or (m.group(1) if m else "")
        if not numero_art:  # la disposición sin número propio lo lleva en su título
            titulo_parte = e.findtext(f"{ns}Metadatos/{ns}TituloParte") or ""
            numero_art = re.sub(r"(?i)^\s*disposici[óo]n transitoria\s+|\s+transitori[oa]\s*$", "", titulo_parte).strip()
        numero_art = re.sub(r"(\d)- +(?=\d)", r"\1-", re.sub(r"[°º]", "", numero_art).strip())  # «1792- 5»
        texto = quitar_encabezado_repetido(texto, numero_art)
        if e.get("transitorio") == "transitorio":
            texto = quitar_ordinal_repetido(texto, numero_art)
        if (e.get("transitorio") == "transitorio" or en_transitorias(e)) and "transit" not in numero_art.lower():
            numero_art = f"{numero_art} transitorio"
        slug = slug_numero(numero_art)
        derogado = e.get("derogado") == "derogado" or es_texto_derogado(texto)
        item = {
            "numero": numero_art,
            "estado": "DEROGADO" if derogado else "VIGENTE",
            "version_desde": e.get("fechaVersion"),
            "derogado_desde": fecha if derogado and re.match(r"(?:19|20)\d\d-", fecha := (e.findtext(f"{ns}Metadatos/{ns}FechaDerogacion") or "").strip()) else None,
            "id_parte_bcn": e.get("idParte"),
            "articulo_id_sugerido": f"{norma_id}/art/{slug}",
            "ruta_estructural": ruta(e),
            "texto": texto,
        }
        if dudoso:
            item["notas_vigencia"] = ["Cotejar: el texto trae notas al margen de BCN que no se pudieron separar con certeza."]
        if not derogado and parece_cortado(texto):
            item.setdefault("notas_vigencia", []).append("Cotejar: LeyChile parece haber entregado este artículo cortado; el texto completo está en la página de fuente_oficial.")
        salida.append(item)
    titulo = (root.findtext(f"{ns}Metadatos/{ns}TituloNorma") or "").strip()
    ident = root.find(f"{ns}Identificador")
    publicacion = (ident.get("fechaPublicacion") or ident.findtext(f"{ns}FechaPublicacion")) if ident is not None else None
    vigencia_diferida(salida, publicacion)
    return {"raiz": root, "norma_id": norma_id, "tipo": tipo_desc, "numero": num, "titulo": titulo,
            "publicacion": publicacion, "articulos": salida}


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
    n = leer_xml_cl(raw)
    root, salida, norma_id = n["raiz"], n["articulos"], n["norma_id"]
    tipo_desc, num, titulo, publicacion = n["tipo"], n["numero"], n["titulo"], n["publicacion"]
    version_a = root.get("fechaVersion")
    aviso, refundido = {}, None
    try:
        refundido = texto_refundido_cl(tipo_desc, num, version_a, titulo, publicacion) if num else None
    except FuenteNoDisponible:
        aviso = {"aviso": "No se pudo comprobar si LeyChile tiene un texto refundido que reemplace esta norma. Compruébalo antes de citarla."}
    if refundido:
        aviso = {"aviso": aviso_refundido(f"{tipo_desc} {num}", refundido, version_a), "texto_refundido": refundido}
        if refundido["reemplaza"] and not fecha:  # sin fecha se pide lo que rige hoy, y esto ya no rige
            for a in salida:
                a["estado"] = "SUSTITUIDO" if a["estado"] == "VIGENTE" else a["estado"]
    quiere = {slug_numero(str(a)) for a in articulos} if articulos else None
    # El filtro va después: la fecha diferida la dice un transitorio que quizá no se pidió
    if quiere is not None:
        salida = [a for a in salida if a["articulo_id_sugerido"].rsplit("/", 1)[1] in quiere]
    if not incluir_texto:
        for a in salida:
            del a["texto"]
    return {
        **aviso,
        "fuente": "BCN LeyChile (Chile)",
        "fuente_oficial": f"https://www.leychile.cl/Navegar?idNorma={int(id_norma)}&idVersion={version_a}",
        "id_norma": str(id_norma),
        "norma_id_sugerido": norma_id,
        "tipo": tipo_desc, "numero": num, "titulo": titulo,
        "norma_derogada": root.get("derogado") == "derogado",
        "fecha_publicacion": publicacion,
        "norma_reemplazada": bool(refundido and refundido["reemplaza"]),
        "version_a": version_a,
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
