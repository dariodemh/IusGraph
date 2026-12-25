"""España: legislación consolidada del BOE (API abierta, sin clave), con todas las versiones de cada artículo.

https://www.boe.es/datosabiertos/documentos/APIconsolidada.pdf
"""

from __future__ import annotations

import json
import re
import unicodedata
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import date, timedelta
from typing import Any, Iterable

from .base import ArticuloFuente, Conector, FuenteNoDisponible, NormaFuente, descargar, iso, leer_xml, limpiar

BASE = "https://www.boe.es/datosabiertos/api/legislacion-consolidada"
FUENTE = "BOE · Legislación consolidada (España)"
_ID = re.compile(r"^[A-Z]{3,5}-[A-Za-z]-\d{4}-\d+$")
_FUERA = re.compile(r"^\(?\s*(derogad|suprimid|sin contenido|anulad)", re.IGNORECASE)
_SOLO_FUERA = re.compile(r"\(?\s*(?:derogad[oa]s?|suprimid[oa]s?|sin contenido|anulad[oa]s?)\s*\)?\.?", re.IGNORECASE)  # «(Derogado)» y nada más
_TITULO_FUERA = re.compile(r"\((?:derogad|suprimid|sin contenido|anulad)[^)]{0,12}\)\.?$", re.IGNORECASE)  # «Modificación de la Ley 22/2003 (Derogada).»
_SUFIJO = r"(?:bis|ter|qu[aá]ter|quinquies|sexies|septies|octies|nonies|(?:un|duo|ter|quater|quin(?:quies)?|sex(?:ies)?|sept(?:ies|en)?|oct(?:o|ies)|nonies|novo)?(?:decies|vicies|tricies))"
# tras «bis» puede venir una letra («283 bis a)», «588 bis a.») o una cifra («504 bis 2.»); «cuarter» y «quinque» son grafías del propio BOE
_TRAS_SUFIJO = r"(?:\s+(?:\d{1,2}(?=\.(?:\s|$)|\s*$)|[a-z](?=\)|\.|\s*$)))?"
_NUMERO = re.compile(rf"^Art(?:[íi]culos?|s?\.?)\s*(?P<num>\d+(?:\.\d+)*[.ºª]*(?:\s*(?:{_SUFIJO}|cuarter|quinque)\b{_TRAS_SUFIJO})?(?:\s+\d+(?!\d*\s*[.)]))?|[úu]nico)(?:(?<=\s[a-z])\))?", re.IGNORECASE)
_RANGO = re.compile(r"^Art(?:[íi]culos?|s?\.?)\s*(\d+|[a-záéíóú]+(?:\s+[a-záéíóú]+){0,3}?)(\s+bis)?\s+(al?|y(?=\s+\d))\s+(\d+|[a-záéíóú]+(?:\s+[a-záéíóú]+){0,3})(\s+bis)?(?=\s*(?:[.(]|$))", re.IGNORECASE)
_DIVISION = re.compile(r"^(?P<nivel>Libro|Parte|T[íi]tulo|Cap[íi]tulo|Subsecci[óo]n|Secci[óo]n)\s+(?P<id>[\wáéíóúÁÉÍÓÚ]+)[.ªº]*\s*(?P<rotulo>.*)$", re.IGNORECASE | re.DOTALL)
_CLASES_DIVISION = {"libro_num", "libro", "titulo_num", "capitulo_num", "capitulo", "seccion", "subseccion", "anexo_num", "anexo"}
_RANGOS = ("parte", "libro", "titulo", "capitulo", "seccion", "subseccion")
_DISPOSICION = re.compile(r"^Disposici[óo]n(?:es)?\s+(?P<tipo>adicional|transitoria|derogatoria|final)(?:es|s)?\b\s*(?P<ord>[\wáéíóú]+(?:\s+(?:primer|segund|tercer|cuart|quint|sext|s[ée]ptim|octav|noven)[ao])?(?:\s+" + _SUFIJO + r"\b)?)?", re.IGNORECASE)
_DECENAS = {"decim": 10, "vigesim": 20, "trigesim": 30, "cuadragesim": 40, "quincuagesim": 50, "sexagesim": 60, "septuagesim": 70, "octogesim": 80, "nonagesim": 90, "centesim": 100}
_UNIDADES = {"primera": 1, "segunda": 2, "tercera": 3, "cuarta": 4, "quinta": 5, "sexta": 6, "septima": 7, "octava": 8, "novena": 9}
_NORMA = re.compile(r"((?:Ley Org[áa]nica|Ley|Real Decreto Legislativo|Real Decreto-ley|Decreto-ley|Real Decreto|Decreto|Orden [A-Z]{2,4}|Sentencia(?: del TC)?|Reforma|Resoluci[óo]n|Circular)\s+(?:\d+/\d{4}|de \d{1,2} de [a-z]+ de \d{4}))")


def _plano(t: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", t) if unicodedata.category(c) != "Mn").lower()


def _ordinales() -> dict[str, int]:
    out = {"unica": 0, "undecima": 11, "duodecima": 12, **_UNIDADES}
    for raiz, n in _DECENAS.items():
        out[raiz + "a"] = n
        for u, k in _UNIDADES.items():
            for union in ("a", "o"):
                out[raiz + union + u] = n + k
            if u[0] == "o":
                out[raiz + u] = n + k  # «vigesimoctava»
    return out


_ORDINALES = _ordinales()
_CARDINALES = {p: n for n, p in enumerate(("cero uno dos tres cuatro cinco seis siete ocho nueve diez once doce trece catorce quince dieciseis diecisiete dieciocho diecinueve veinte "
                                           "veintiuno veintidos veintitres veinticuatro veinticinco veintiseis veintisiete veintiocho veintinueve").split())}
_CARDINALES |= {p: 10 * n for n, p in enumerate("treinta cuarenta cincuenta sesenta setenta ochenta noventa".split(), 3)}
_CARDINALES |= {"cien": 100, "ciento": 100, "doscientos": 200, "trescientos": 300, "cuatrocientos": 400, "quinientos": 500}
_PALABRA = rf"(?!{_SUFIJO}\b)[a-záéíóú]+"
_EN_LETRAS = re.compile(rf"^Art[íi]culo\s+(?P<num>{_PALABRA}(?:\s+{_PALABRA}){{0,4}})(?:\s+(?P<suf>{_SUFIJO})\b{_TRAS_SUFIJO})?\s*(?=[.\-–]|$)", re.IGNORECASE)
# «Artículo setenta y seis. a)»: artículo añadido que se distingue con una letra
_EN_LETRAS_CON_LETRA = re.compile(rf"^Art[íi]culo\s*(?P<num>{_PALABRA}(?:\s+{_PALABRA}){{0,4}}?)\s*\.?\s*(?P<letra>[a-z])\)", re.IGNORECASE)
_SERIE = ("bis", "ter", "quater", "quinquies", "sexies", "septies", "octies", "nonies", "decies")
# «Artículos 163 bis a 163 quáter.»: un solo número y varias letras
_RANGO_DE_SUFIJOS = re.compile(rf"^Art[íi]culos\s+(\d+)\s+({_SUFIJO})\s+a\s+\1\s+({_SUFIJO})(?=\s*(?:[.(]|$))", re.IGNORECASE)


def ordinal(texto: str) -> int | None:
    """«vigésima primera» → 21; «decimotercera» → 13; «vigesimoctava» → 28; «única» → 0. ``None`` si no es un ordinal."""
    return _ORDINALES.get(re.sub(r"[^a-z]", "", _plano(texto)))


def en_letras(texto: str) -> int | None:
    """«ciento cincuenta y uno» → 151; «décimo» → 10. ``None`` si no es un número escrito con palabras."""
    palabras = _plano(texto).split()
    if (n := ordinal(re.sub(r"o$", "a", " ".join(palabras)))):
        return n
    cifras = [_CARDINALES.get(p) for p in palabras if p != "y"]
    return sum(c for c in cifras if c) if cifras and None not in cifras else None


def _cifra(texto: str) -> int | None:
    return int(texto) if texto.isdigit() else en_letras(texto)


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
    """(encabezado, texto, notas del editor) de una versión de un artículo."""
    cabeza, cuerpo, notas = "", [], []

    def recorrer(e: ET.Element, en_nota: bool) -> None:
        nonlocal cabeza
        for h in e:
            clase = h.get("class") or ""
            if h.tag == "blockquote":
                es_nota = not clase.startswith(("sangrado", "cita"))  # solo la sangría y las citas son texto de la ley
                if len(h):
                    if es_nota and (suelto := limpiar(h.text)):
                        notas.append(limpiar("".join(h.itertext())) if not h.findall("p") else suelto)
                    recorrer(h, es_nota or en_nota)
                elif t := limpiar("".join(h.itertext())):
                    (notas if es_nota else cuerpo).append(t)
            elif h.tag == "table":
                for fila in h.iter("tr"):
                    celdas = [limpiar("".join(c.itertext())) for c in fila if c.tag in ("td", "th")]
                    if any(celdas) and not en_nota:
                        cuerpo.append(" | ".join(celdas))
            elif h.tag in ("p", "li"):
                t = limpiar("".join(h.itertext()))
                if not t:
                    continue
                if en_nota or clase.startswith("nota") or clase == "textoCompleto":
                    notas.append(t)
                elif clase == "articulo" and not cabeza:
                    cabeza = t
                else:
                    cuerpo.append(t)
            elif h.tag not in ("a", "ins", "strong", "em", "sup", "span"):
                recorrer(h, en_nota)

    recorrer(version, False)
    return cabeza, "\n\n".join(cuerpo), list(dict.fromkeys(notas))


def _cabeza_de_anexo(version: ET.Element, cuerpo: str) -> tuple[str, str]:
    """Los anexos no traen el encabezado de un artículo: «ANEXO III» y su título van en párrafos propios."""
    ps = version.findall("p")
    if not ps or ps[0].get("class") not in ("anexo", "anexo_num"):
        return "", cuerpo
    cabeza = [limpiar("".join(ps[0].itertext()))]
    if len(ps) > 1 and ps[1].get("class") == "anexo_tit":
        cabeza.append(limpiar("".join(ps[1].itertext())))
    parrafos = cuerpo.split("\n\n")
    if parrafos[: len(cabeza)] != cabeza:
        return "", cuerpo
    return ". ".join(x.rstrip(".") for x in cabeza), "\n\n".join(parrafos[len(cabeza) :])


_DISPOSICION_SUELTA = re.compile(r"(?i)(disposici[óo]n (?:adicional|transitoria|derogatoria|final)[^\n]{0,80})\n\n(?=\S)")


def _imagenes(version: ET.Element) -> int:
    """Fórmulas y figuras que el BOE publica como imagen dentro del texto (no en sus notas)."""
    return sum(len(list(h.iter("img"))) for h in version if h.tag != "blockquote" or (h.get("class") or "").startswith(("sangrado", "cita")))


def nombre_norma(texto: str) -> str | None:
    """Última norma nombrada en un texto: «…por el art. 2 de la Ley 8/2021, de 2 de junio» → «Ley 8/2021»."""
    hallados = _NORMA.findall(texto or "")
    return re.sub(r"\s+", " ", hallados[-1]) if hallados else None


def _nombres(texto: ET.Element, analisis: ET.Element | None) -> dict[str, str]:
    """Identificador del BOE → nombre corto de la norma, según las notas y el análisis jurídico del propio BOE."""
    out: dict[str, str] = {}
    for x in analisis.iter("posterior") if analisis is not None else ():
        if n := nombre_norma(limpiar(x.findtext("texto"))):
            out.setdefault(limpiar(x.findtext("id_norma")), n)
    for p in texto.iter():
        if p.tag in ("p", "blockquote"):
            t = limpiar("".join(p.itertext()))
            for m in re.finditer(r"([^#]{0,400}?)Ref\.\s*(BOE-A-\d{4}-\d+)", t):
                if n := nombre_norma(m.group(1)):
                    out.setdefault(m.group(2), n)
    return out


def _identificar(rotulo: str, cabeza: str, contexto: str) -> tuple[str, str, str] | None:
    """(número, tramo del identificador, lo que sigue al número en el encabezado)."""
    from ..consolidacion import slug_numero

    base = cabeza or rotulo
    suelto = re.match(r"^([\wáéíóú]+)(?:\s+(bis|ter))?\s*[.\-–]*\s*", base)
    if not re.match(r"(?i)art|disposici", base) and contexto and suelto and ordinal(suelto[1]) is not None:
        base = f"{contexto} {suelto[1].lower()}. {base[suelto.end():]}"  # «Primera.» bajo «DISPOSICIONES TRANSITORIAS»
    if "[sic]" in base.lower() and "[sic]" not in rotulo.lower() and (r := _DISPOSICION.match(rotulo)) and r["ord"] and ordinal(r["ord"]) is not None:
        # el BOE avisa de que el encabezado numera mal («Disposición adicional nueva [sic]»): vale el número de su índice
        resto = re.split(r"(?i)\[sic\]", base, maxsplit=1)[1]
        return (*_identificar(rotulo, rotulo, "")[:2], resto)
    if m := _DISPOSICION.match(base):
        tipo, orden = m["tipo"].lower(), m["ord"] or "única"
        letra = re.search(r"\s+(" + _SUFIJO + r")$", orden, re.IGNORECASE)
        n = ordinal(orden[: letra.start()] if letra else orden)
        if n is None:
            n, m, orden = 0, re.match(r"Disposici[óo]n(?:es)?\s+\w+", base, re.IGNORECASE), "única"  # «Disposición derogatoria. Quedan…»
        slug = f"d{tipo[0]}-{n or 'u'}" + (f"-{slug_numero(letra[1])}" if letra else "")
        return f"Disposición {tipo} {orden.lower()}", slug, base[m.end():]
    # solo si el índice del BOE también lleva la letra: así no se confunde con un primer inciso «a)»
    if (m := _EN_LETRAS_CON_LETRA.match(base)) and (n := en_letras(m["num"])) and rotulo.lower().rstrip(". ").endswith(f"{m['letra'].lower()})"):
        numero = f"{n} {m['letra'].lower()}"
        return numero, slug_numero(numero), base[m.end():]
    if m := _NUMERO.match(base):
        numero = re.sub(r"\s+", " ", re.sub(r"[.ºª]+$|[ºª]", "", m["num"])).strip()
        return numero, slug_numero(numero), base[m.end():]
    if (m := _EN_LETRAS.match(base)) and (n := en_letras(m["num"])):
        numero = f"{n} {m['suf'].lower()}" if m["suf"] else str(n)
        return numero, slug_numero(numero), base[m.end():]
    if m := re.match(r"(?i)^anexo\b\s*([IVXLC]+|\d+|[úu]nico)?\b", base):
        return f"Anexo {m[1] or 'único'}", slug_numero(f"anexo {m[1] or 'unico'}"), base[m.end():]
    return None


def leer_consolidada(texto: ET.Element, publicada: str, rige: str, analisis: ET.Element | None = None, hoy: str | None = None) -> list[dict[str, Any]]:
    """Una entrada por cada versión de cada artículo del texto consolidado, en el orden de la norma.

    Las fechas son las que el BOE anota en cada versión. Una redacción sin fecha todavía no ha entrado en vigor (o nunca
    entró): no se publica como texto, solo se avisa. Lo que la fuente no permite saber lleva ``duda``.
    """
    hoy = hoy or date.today().isoformat()
    nombres = _nombres(texto, analisis)
    bloques = list(texto.iter("bloque"))
    es_articulo = lambda b: any((p.get("class") == "articulo") for v in b.findall("version") for p in v.iter("p")) or b.get("tipo") == "precepto" and any(_DISPOSICION_SUELTA.match(_parrafos(v)[1]) for v in b.findall("version"))  # noqa: E731
    firma = next((i for i, b in enumerate(bloques) if b.get("tipo") == "firma"), 0)
    # en un texto refundido, lo que va antes de la firma es el real decreto que lo aprueba
    aprobatorio = firma if sum(es_articulo(b) for b in bloques[firma:]) > 3 else 0
    # la norma que se lee es la que publicó sus propias primeras redacciones; el primer bloque puede ser una nota que añadió una reforma
    # (si el BOE no conserva ninguna, como en los códigos del siglo XIX, vale la del primer bloque)
    firmadas = [v for v in texto.iter("version") if v.get("id_norma")]
    propia = next((v.get("id_norma") for v in [*(v for v in firmadas if iso(v.get("fecha_publicacion")) == publicada), *firmadas]), None)
    fechas_de: dict[str, set[str]] = {}
    for v in texto.iter("version"):
        if iso(v.get("fecha_vigencia")):
            fechas_de.setdefault(v.get("fecha_publicacion") or "", set()).add(str(iso(v.get("fecha_vigencia"))))
    # hay textos antiguos que el BOE consolida desde una fecha posterior: esa fecha es la del archivo, no la de una reforma
    comienzo = {iso(v.get("fecha_vigencia")) for v in texto.iter("version") if publicada and (iso(v.get("fecha_publicacion")) or publicada) != publicada and v.get("id_norma") == propia} - {None, rige}
    pila: list[dict[str, str]] = []
    contexto, out, por_slug, rangos = "", [], {}, []
    for k, b in enumerate(bloques):
        versiones = b.findall("version")
        if not versiones or b.get("tipo") in ("preambulo", "firma", "nota_inicial", "parte_dispositiva"):
            continue
        if k == aprobatorio + 1:
            pila, contexto = [], ""
        rotulo = limpiar(b.get("titulo"))
        if not es_articulo(b) and not re.match(r"(?i)anexo", rotulo):
            en_vigor = [v for v in versiones if (iso(v.get("fecha_vigencia")) or "9") <= hoy] or versiones[:1]
            lineas = [limpiar("".join(p.itertext())) for p in en_vigor[-1].findall("p")]
            lineas = [x for x in lineas if x]
            cab = " ".join(lineas[:2]) if lineas else rotulo
            if m := re.match(r"(?i)disposici[óo]n(?:es)?\s+(adicional|transitoria|derogatoria|final)", cab):
                contexto, pila = f"Disposición {m[1].lower()}", []
            elif m := _DIVISION.match(cab):
                nivel = _plano(m["nivel"])
                pila = [x for x in pila if _RANGOS.index(x["nivel"]) < _RANGOS.index(nivel)]
                pila.append({"nivel": nivel, "id": re.sub(r"[^a-z0-9]+", "-", _plano(m["id"])).strip("-"), "rotulo": m["rotulo"].strip(" .-–—") or f"{m['nivel'].capitalize()} {m['id']}"})
                contexto = ""
            continue
        es_anexo = not es_articulo(b) and re.match(r"(?i)anexo", rotulo)
        if es_anexo:
            pila, contexto = [], ""
        filas: list[dict[str, Any]] = []
        pendiente = None
        identidad = None
        for v in versiones:
            cabeza, cuerpo, notas = _parrafos(v)
            if es_anexo and not cabeza:
                cabeza, cuerpo = _cabeza_de_anexo(v, cuerpo)
            if not cabeza and (m := _DISPOSICION_SUELTA.match(cuerpo)):
                pila, contexto = [], " ".join(m[1].split()[:2]).capitalize()  # tras ella ya no hay libros ni capítulos
                cabeza, cuerpo = m[1], cuerpo[m.end() :]  # «DISPOSICIÓN ADICIONAL» escrita con el estilo de un capítulo
            if not cabeza and not cuerpo:
                continue
            if not cabeza and any((p.get("class") or "") in _CLASES_DIVISION for p in v.findall("p")):
                continue  # el bloque guardó antes el rótulo de un título
            if (m := _RANGO_DE_SUFIJOS.match(cabeza)) and (letras := [_plano(x) for x in m.group(2, 3)])[0] in _SERIE and letras[1] in _SERIE:
                if not _FUERA.match(cabeza[m.end():].strip(" .") or cuerpo):
                    raise FuenteNoDisponible(f"El BOE junta varios artículos en un bloque que no es de derogados: «{cabeza[:80]}».")
                serie = _SERIE[_SERIE.index(letras[0]) : _SERIE.index(letras[1]) + 1]
                rangos.append(([f"{m[1]}-{x}" for x in serie], "", iso(v.get("fecha_vigencia")), v.get("id_norma"), notas, k, [dict(x) for x in pila]))
                continue
            if (m := _RANGO.match(cabeza)) and (ini := _cifra(m[1])) and (fin_r := _cifra(m[4])) and fin_r > ini:
                if not _FUERA.match(cabeza[m.end():].strip(" .") or cuerpo):
                    raise FuenteNoDisponible(f"El BOE junta varios artículos en un bloque que no es de derogados: «{cabeza[:80]}».")
                rangos.append(([ini, fin_r] if m[3].lower() == "y" else list(range(ini, fin_r + 1)), "-bis" if m[2] and m[5] else "", iso(v.get("fecha_vigencia")), v.get("id_norma"), notas, k, [dict(x) for x in pila]))
                continue
            esta = _identificar(rotulo, cabeza, contexto)
            if esta is None:
                raise FuenteNoDisponible(f"El BOE trae un bloque que el lector no reconoce: {b.get('id')} «{(cabeza or cuerpo)[:80]}».")
            numero, slug, resto = identidad = esta
            if "[sic]" in cabeza.lower() and re.match(r"(?i)disposici", cabeza):
                notas = [f"El BOE marca «[sic]» en este encabezado: «{cabeza}». Se usa la numeración de su índice: «{rotulo}».", *notas]
            resto = re.sub(r"(?i)^\[sic\]", "", limpiar(resto).lstrip(" .-–—ºª")).lstrip(" .-–—ºª").rstrip()
            solo = cuerpo if _SOLO_FUERA.fullmatch(cuerpo) else t[0].lstrip("(") if not cuerpo and (t := _TITULO_FUERA.search(resto)) else resto or cuerpo
            fuera = bool(_FUERA.match(solo)) and len(cuerpo) < 200
            if not cuerpo:  # disposiciones de una sola línea
                cuerpo, resto = resto, ""
            f = {"numero": numero, "slug": slug, "titulo": "" if fuera else resto.rstrip("."), "texto": cuerpo, "notas": notas, "fuera": fuera, "anulado": bool(re.match(r"(?i)\(?\s*anulad", solo)),
                 "desde": iso(v.get("fecha_vigencia")), "publicada": iso(v.get("fecha_publicacion")), "id_norma": v.get("id_norma"), "imagenes": _imagenes(v)}
            if not f["desde"]:
                pendiente = f
                continue
            pendiente = None
            if v is not versiones[0] and f["desde"] < publicada:  # errata del BOE («09980101», «20061203» en una reforma de 2016)
                dia = f["publicada"] or publicada
                f["imposible"] = f"El BOE fecha esta redacción el {f['desde']}, antes de que existiera la norma. Se ordena por el día en que se publicó ({dia}); falta comprobar desde qué día rige."
                f["desde"] = dia
            # la primera redacción no rige antes que la norma, salvo que el BOE anote un día posterior a la publicación: hay partes que entran antes
            f["desde"] = max(f["desde"], rige) if v is versiones[0] and not publicada < f["desde"] else f["desde"]
            if filas and f["desde"] < rige and f["desde"] <= filas[0]["desde"] and (filas[0]["publicada"] or "") < (f["publicada"] or ""):
                # se reformó antes de que la norma empezara a regir: el texto original nunca rigió
                f["antes"] = f"El texto se reformó antes de que la norma empezara a regir (norma publicada el {f['publicada']}, con efectos desde el {f['desde']}); el original no llegó a aplicarse."
                f["desde"] = filas[0]["desde"]
            filas = [x for x in filas if x["desde"] != f["desde"]] + [f]
        if identidad is None:
            continue
        ultima = filas[-1] if filas else None
        filas.sort(key=lambda x: x["desde"])
        if k < aprobatorio:
            for f in filas:
                f["slug"], f["numero"] = f"aprob-{f['slug']}", f"{f['numero']} del real decreto que aprueba el texto"
        salida: list[dict[str, Any]] = []
        for f in filas:
            origen = None if f is filas[0] and f["desde"] == rige else nombres.get(f["id_norma"])
            if f["fuera"]:
                if salida and salida[-1]["estado"] != "DEROGADO":
                    salida[-1].update(vigente_hasta=_vispera(f["desde"]), estado="INCONSTITUCIONAL" if f["anulado"] else "DEROGADO", cerrado_por=origen)
                    salida[-1]["notas"] += [n for n in f["notas"] if n not in salida[-1]["notas"]]
                elif not salida:
                    salida.append(_entrada(f, k, pila, "DEROGADO", f["desde"], origen) | {"texto": "Derogado.", "nota": "El BOE ya no muestra el texto que tuvo."})
                continue
            if salida and not salida[-1]["vigente_hasta"]:
                salida[-1].update(vigente_hasta=_vispera(f["desde"]), estado="SUSTITUIDO" if f["desde"] <= hoy else "VIGENTE")
            salida.append(_entrada(f, k, pila, "VIGENTE", None, origen))
        fin = salida[-1] if salida else None
        if fin and ultima is not filas[-1] and not fin["vigente_hasta"]:
            fin["duda"] = "El BOE ordena las redacciones de este artículo de una forma y las fecha de otra; falta comprobar cuál rige."
        if fin and pendiente:
            quien = nombres.get(pendiente["id_norma"]) or "una norma posterior"
            aviso = next((n for n in pendiente["notas"] if re.search(r"(?i)entrar[áa]? en vigor|entrada en vigor|surtir", n)), "")
            fin["nota"] = f"Hay una redacción posterior ({quien}) a la que el BOE todavía no pone fecha de entrada en vigor." + (f" «{aviso.partition(' Redacción anterior')[0][:400]}»" if aviso else "")
        caduca = iso(b.get("fecha_caducidad"))
        if fin and caduca and fin["estado"] == "VIGENTE" and not fin["vigente_hasta"]:
            efectos = {x for x in fechas_de.get(caduca.replace("-", ""), set()) if x >= caduca}
            hasta = efectos.pop() if len(efectos) == 1 else None
            fin.update(estado="DEROGADO", vigente_hasta=_vispera(hasta or caduca), caduca=caduca)
            if not hasta:
                fin["duda"] = f"El BOE indica que la norma que puso fin a este artículo se publicó el {caduca}; falta comprobar desde qué día dejó de regir."
        if salida and filas[0]["desde"] in comienzo:
            salida[0]["duda"] = _desde_el_archivo(filas[0]["desde"])
        for f, e in ((f, e) for e in salida for f in filas if f["desde"] == e["desde"] and f.get("imposible")):
            e["duda"] = f["imposible"]
        for e in salida:  # efectos anteriores a la propia reforma: la nombra la nota, no el dato de quién la introdujo
            anio = re.search(r"/(\d{4})$|\bde (\d{4})$", e["introducida_por"] or "")
            if anio and int(anio[1] or anio[2]) > int(e["desde"][:4]):
                e["nota"], e["introducida_por"] = f"Redacción dada por {e['introducida_por']}, con efectos anteriores a su publicación.", None
        for f, e in ((f, e) for e in salida for f in filas if f["desde"] == e["desde"] and f.get("antes")):
            e["nota"] = f["antes"]
        # un texto que dejó de regir antes de empezar nunca rigió
        salida = [e for e in salida if e["estado"] == "DEROGADO" and e["texto"] == "Derogado." or not e["vigente_hasta"] or e["vigente_hasta"] >= e["desde"]]
        for f, e in ((f, e) for e in salida for f in filas if f["desde"] == e["desde"] and f["imagenes"] and f["texto"] == e["texto"]):
            aviso = f"El texto oficial trae {f['imagenes']} fórmula(s) o figura(s) como imagen, que aquí no se ven; hay que leerlas en el BOE."
            e["duda"] = f"{e['duda']} {aviso}" if e["duda"] else aviso
        # la propia ley repite un número y el BOE lo marca en su índice («Disposición transitoria trigésima quinta [sic]»): son dos disposiciones
        if "[sic]" in rotulo.lower() and salida and por_slug.get(salida[0]["slug"], k) != k:
            for e in salida:
                e["slug"], e["numero"] = f"{e['slug']}-sic", f"{e['numero']} [sic]"
        for e in salida:
            previa = next((p for p in reversed(out) if p["slug"] == e["slug"]), None) if por_slug.get(e["slug"], k) != k else None
            if previa and previa["desde"] < e["desde"]:  # una reforma dio ese número a un artículo nuevo y el BOE lo pone en otro bloque
                if not previa["vigente_hasta"]:
                    previa.update(vigente_hasta=_vispera(e["desde"]), estado="SUSTITUIDO" if e["desde"] <= hoy else "VIGENTE", cerrado_por=e["introducida_por"])
                previa = None if previa["vigente_hasta"] < e["desde"] else previa
            if previa:
                raise FuenteNoDisponible(f"El BOE trae dos artículos con el mismo número: {e['numero']}.")
            por_slug[e["slug"]] = k
        out += salida
    for numeros, bis, desde, quien, notas, k, ruta in rangos:
        for n in numeros:
            todas = [e for e in out if e["slug"] == f"{n}{bis}"]
            # si el número lo lleva ahora un artículo posterior a la derogación, la derogación sigue haciendo falta
            previas = [e for e in todas if not desde or e["desde"] <= desde]
            if previas:
                if previas[-1]["estado"] == "VIGENTE" and not previas[-1]["vigente_hasta"] and desde:
                    previas[-1].update(estado="DEROGADO", vigente_hasta=_vispera(desde), cerrado_por=nombres.get(quien or ""))
                    previas[-1]["notas"] += notas
                continue
            f = {"numero": f"{n}{bis}".replace("-", " "), "slug": f"{n}{bis}", "titulo": "", "texto": "Derogado.", "notas": notas, "desde": desde, "id_norma": quien}
            out.append(_entrada(f, k, ruta, "DEROGADO", desde, nombres.get(quien or "")) | {"nota": "El BOE ya no muestra el texto que tuvo.", "duda": _desde_el_archivo(desde) if desde in comienzo else None})
    out.sort(key=lambda e: e["orden_documento"])
    return out


def _desde_el_archivo(f: str) -> str:
    return f"El BOE muestra el historial de este artículo desde el {f}. No dice desde qué día rige esta redacción, que puede ser anterior."


def _vispera(f: str) -> str:
    return (date.fromisoformat(f) - timedelta(days=1)).isoformat()


def _entrada(f: dict[str, Any], k: int, pila: list[dict[str, str]], estado: str, hasta: str | None, origen: str | None) -> dict[str, Any]:
    return {"numero": f["numero"], "slug": f["slug"], "titulo": f["titulo"], "texto": f["texto"], "desde": f["desde"], "vigente_hasta": hasta, "estado": estado,
            "ruta_estructural": [dict(x) for x in pila], "orden_documento": k + 1, "introducida_por": origen, "notas": list(f["notas"]), "nota": None, "duda": None}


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
        arts = [ArticuloFuente(numero=a["numero"], clave=a["slug"], titulo=a["titulo"], texto=a["texto"], notas=[x for x in (a["duda"], a["nota"], *a["notas"]) if x],
                               estado=a["estado"], vigente_desde=a["desde"], vigente_hasta=a["vigente_hasta"], extra={"modificado_por": a["introducida_por"]} if a["introducida_por"] else {})
                for a in leer_consolidada(texto, publicada or "", rige or publicada or "")]
        yield NormaFuente(
            jurisdiccion="es", titulo=m("titulo"), articulos=arts,
            norma_id=norma_id or _id_sugerido(m("rango"), m("numero_oficial"), id_norma, m("fecha_disposicion")[:4]),
            tipo=m("rango"), numero=m("numero_oficial") or None, fecha_publicacion=publicada, vigente_desde=rige or publicada,
            version_a=iso(m("fecha_actualizacion")), derogada=m("estatus_derogacion") == "S", emisor=m("departamento"),
            fuente=FUENTE, fuente_oficial=m("url_html_consolidada") or f"https://www.boe.es/buscar/act.php?id={id_norma}",
            con_historial=True, extra={"id_boe": id_norma},
        )
