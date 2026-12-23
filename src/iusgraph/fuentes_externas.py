"""Segmentación de fuentes oficiales no-SPIJ: Secretaría del Senado (Colombia), BCN LeyChile y CAN (texto plano).

Mismo principio que ``consolidacion``: el texto normativo nunca se reescribe; las anotaciones del compilador
(``<Artículo modificado por …>``, ``Notas de Vigencia``, marcas ``[ … ] 2`` de exequibilidad condicionada) se
separan en ``notas`` y nunca se mezclan con el texto.
"""

from __future__ import annotations

import html as _html
import json
import re
import ssl
import urllib.error
import urllib.request
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from .consolidacion import _sin_tildes, slug_numero

_ETIQUETAS_SENADO = re.compile(
    r"^(?:Jurisprudencia Vigencia|Notas de Vigencia|Legislaci[óo]n Anterior|Concordancias|Notas del Editor|"
    r"Doctrina Concordante|Jurisprudencia Concordante|Notas de Vigencia Legislaci[óo]n Anterior)\s*$",
    re.IGNORECASE,
)
_HEAD_SENADO = re.compile(r"^[.\s]*ART[IÍ]CULO\s+(\d+(?:-[A-Z0-9]+|[A-Z])?|TRANSITORIO(?:\s+\d+)?)\s*[oº°]?\s*\.\s*(.*)$")
_HEAD_PLANO = re.compile(
    r"^Art[íi]culo\s+(\d+|[úu]nico)\s*[°ºo]?\s*(bis|ter|qu[aá]ter)?\s*[.\-–—]+\s*(.*)$", re.IGNORECASE
)
_ESTR_SENADO_RE = re.compile(
    r"^(?P<nivel>PARTE|LIBRO|SECCI[ÓO]N|T[ÍI]TULO|SUBT[ÍI]TULO|CAP[ÍI]TULO|SUBCAP[ÍI]TULO)\s+"
    r"(?P<id>PRELIMINAR|[ÚU]NIC[OA]|[IVXLCDM]+(?:\s*-\s*[A-Z])?|\d+(?:\s*-\s*[A-Z])?|"
    r"PRIMER[OA]|SEGUND[OA]|TERCER[OA]|CUART[OA]|QUINT[OA]|SEXT[OA]|S[ÉE]PTIM[OA]|OCTAV[OA]|NOVEN[OA]|D[ÉE]CIM[OA](?:\s+[A-ZÁÉÍÓÚÑ]+)?)"
    r"(?:\s*[:.\-–—]*\s*(?P<rotulo>.*))?$",
    re.IGNORECASE,
)
_ESTR_SENADO_RANK = {
    "parte": 0,
    "libro": 1,
    "seccion": 2,
    "titulo": 3,
    "subtitulo": 4,
    "capitulo": 5,
    "subcapitulo": 6,
}

SENADO_BASE_URL = "http://www.secretariasenado.gov.co/senado/basedoc/"


def descargar_senado_co(
    base_slug: str,
    dest_dir: Path,
    max_paginas: int = 80,
    paginas_explicitas: list[str] | None = None,
    timeout: int = 20,
) -> list[Path]:
    """Descarga y cachea una norma de secretariasenado.gov.co siguiendo su paginación `_prNNN.html`.

    Si `paginas_explicitas` se indica (ej. `["codigo_comercio_pr019.html", ...]`), descarga solo esas páginas.
    Si ya existe el manifiesto `co-{base_slug}.pages.json` y todos los archivos están en disco, no hace peticiones HTTP.
    """
    dest_dir.mkdir(parents=True, exist_ok=True)
    headers = {"User-Agent": "Mozilla/5.0 (IusGraph; +https://github.com/dariodemh/IusGraph)"}

    def _fetch(remote_name: str, local_path: Path) -> str | None:
        if local_path.exists() and local_path.stat().st_size > 1500:
            return local_path.read_text(encoding="latin-1", errors="replace")
        req = urllib.request.Request(f"{SENADO_BASE_URL}{remote_name}", headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            raise
        local_path.write_bytes(raw)
        return raw.decode("latin-1", errors="replace")

    if paginas_explicitas:
        out: list[Path] = []
        for remote in paginas_explicitas:
            local = dest_dir / (remote if remote.startswith("co-") else f"co-{remote}")
            if _fetch(remote, local) is not None:
                out.append(local)
        return out

    manifest = dest_dir / f"co-{base_slug}.pages.json"
    if manifest.exists():
        nombres = json.loads(manifest.read_text(encoding="utf-8"))
        paths = [dest_dir / n for n in nombres]
        if paths and all(p.exists() and p.stat().st_size > 1500 for p in paths):
            return paths

    paths = []
    primera_remote = f"{base_slug}.html"
    primera_local = dest_dir / f"co-{base_slug}.html"
    html_cur = _fetch(primera_remote, primera_local)
    if html_cur is None:
        raise FileNotFoundError(f"No se encontró {SENADO_BASE_URL}{primera_remote}")
    paths.append(primera_local)

    pr_re = re.compile(rf"{re.escape(base_slug)}_pr(\d+)\.html", re.IGNORECASE)
    pr_idx = 1
    while pr_idx <= max_paginas:
        encontrados = [int(x) for x in pr_re.findall(html_cur)]
        if pr_idx not in encontrados:
            # Algunos documentos saltan a la última página en el menú; verificar secuencial solo si hay enlace > pr_idx-1
            siguientes = sorted(x for x in encontrados if x >= pr_idx)
            if not siguientes:
                break
            pr_idx = siguientes[0]
        remote = f"{base_slug}_pr{pr_idx:03d}.html"
        local = dest_dir / f"co-{remote}"
        html_nxt = _fetch(remote, local)
        if html_nxt is None:
            break
        paths.append(local)
        html_cur = html_nxt
        pr_idx += 1

    manifest.write_text(json.dumps([p.name for p in paths], ensure_ascii=False, indent=2), encoding="utf-8")
    return paths


def pestanas_senado_co(archivos: list[Path], timeout: int = 20) -> list[dict[int, list[str]]]:
    """Notas de vigencia de cada página: están en el js que la acompaña (se baja una vez y queda en caché)."""
    out: list[dict[int, list[str]]] = []
    for pagina in archivos:
        notas: dict[int, list[str]] = {}
        for src in re.findall(r'src="(js/[\w.\-]+\.js)"', pagina.read_text(encoding="latin-1", errors="replace")):
            if src.endswith("busqueda.js"):
                continue
            local = pagina.parent / src
            if not local.exists():
                local.parent.mkdir(parents=True, exist_ok=True)
                with urllib.request.urlopen(urllib.request.Request(f"{SENADO_BASE_URL}{src}"), timeout=timeout) as resp:
                    local.write_bytes(resp.read())
            notas.update(notas_vigencia_senado(local.read_text(encoding="latin-1", errors="replace")))
        out.append(notas)
    return out


def _html_a_lineas(raw: str) -> list[str]:
    t = _marcar_tachado_co(re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", raw))
    t = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</h\d>|</li>|</tr>", "\n", t)
    t = re.sub(r"(?i)</?(?:a|span|u|i|b|strong|em|font|sup|sub)\b[^>]*>", "", t)
    t = re.sub(r"<[^>]+>", " ", t)
    t = _html.unescape(t).replace(" ", " ")
    return [re.sub(r"[ \t]+", " ", ln).strip() for ln in t.splitlines()]


_CENTRADO = "\x02"  # marca de los párrafos centrados (rótulos y firmas): nunca son texto de un artículo
_ANCLADO = "\x03"  # el compilador puso ancla: es un artículo de la norma, no uno que reproduce
_FIRMA_CO = re.compile(
    r"^(?:EL PRESIDENTE|El Presidente|La Presidenta|Dad[ao] en|PUBL[ÍI]QUESE|Publ[íi]quese|REP[ÚU]BLICA DE COLOMBIA\s*[-–])",
    re.IGNORECASE,
)
_NOTA_CO = re.compile(r"<(?=[A-Za-zÁÉÍÓÚÑ¿\"“]|\d{1,2}>)[^<>]*>")


_TACHA_INI, _TACHA_FIN, _VIGENCIA = "\x04", "\x05", "\x06"
_FALLO = "\x07"  # párrafo de la pestaña «Jurisprudencia Vigencia»: solo explica lo tachado


def _marcar_tachado_co(t: str) -> str:
    """Lo tachado es texto derogado o inexequible: se delimita para retirarlo del texto vigente."""
    t = re.sub(r"(?i)<(?:s|strike|del)(?=[\s>])[^>]*>", _TACHA_INI, t)
    return re.sub(r"(?i)</(?:s|strike|del)\s*>", _TACHA_FIN, t)


def _retirar_tachado_co(t: str) -> tuple[str, list[str]]:
    retirados: list[str] = []

    def quitar(m: re.Match) -> str:
        frase = re.sub(r"\s+", " ", _NOTA_CO.sub(" ", re.sub("[\x04\x05]", "", m.group(1)))).strip()
        if re.search(r"\w", frase):
            retirados.append(frase)
        # una nota del compilador dentro de lo tachado se conserva
        return " ".join(x.group(0) for x in _NOTA_CO.finditer(m.group(1)))

    for _ in range(3):
        t = re.sub(r"\x04([^\x04\x05]*)\x05", quitar, t)
    return re.sub("[\x04\x05]", "", t), retirados


def notas_vigencia_senado(js: str) -> dict[int, list[str]]:
    """Párrafos de cada pestaña del js que acompaña a la página, por número de pestaña (``insRowN``)."""
    out: dict[int, list[str]] = {}
    for m in re.finditer(r'(?s)function insRow(\d+)\(\).*?description\[0\] = "((?:[^"\\]|\\.)*)"', js):
        parrafos = []
        for p in re.split(r"(?i)</p>", m.group(2).replace("\\'", "'").replace('\\"', '"')):
            limpio = re.sub(r"(?i)</?(?:a|span|u|i|b|s|strong|em|font|sup|sub|strike)\b[^>]*>", "", p)
            limpio = re.sub(r"\s+", " ", _html.unescape(re.sub(r"<[^>]+>", " ", limpio))).strip(" -\xa0")
            if limpio and not re.fullmatch(r"(?i)(?:resumen de )?notas de vigencia:?", limpio):
                parrafos.append(limpio)
        out[int(m.group(1))] = parrafos
    return out


def _lineas_senado(raw: str, pestanas: dict[int, list[str]] | None = None) -> list[str]:
    """Párrafos del documento de la Secretaría del Senado, sin navegación ni pestañas del compilador."""
    m = re.search(r"(?s)<!--\s*Inicio documento\s*-->(.*?)<!--\s*Fin documento\s*-->", raw)
    t = m.group(1) if m else raw
    t = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>|<!--.*?-->", " ", t)
    t = re.sub(r"\s+", " ", t)  # un salto dentro de un párrafo HTML es un espacio
    t = re.sub(r"(?i)<p\b[^>]*>(?:(?!</p>).)*?class=[\"']?antsig\b.*?</p>", " ", t)
    def pestana(m: re.Match) -> str:
        n = re.search(r"insRow(\d+)", m.group(0))
        tipo = re.search(r"(?i)(Notas de Vigencia|Jurisprudencia Vigencia)", m.group(0))
        if n and pestanas and tipo and pestanas.get(int(n.group(1))):
            marca = _FALLO if tipo.group(1).lower().startswith("juris") else ""
            return "\n" + _VIGENCIA + "\t".join(marca + x for x in pestanas[int(n.group(1))]).replace("<", "‹") + "\n"
        return " "

    t = re.sub(r"(?i)<div>\s*<a\b[^>]*class=[\"']?caja_vja.*?</div>", pestana, t)
    t = _marcar_tachado_co(t)
    t = re.sub(r"(?i)<p\b[^>]*class=[\"']?centrado\b[^>]*>", "\n" + _CENTRADO, t)
    t = re.sub(r"(?i)(?=<(?:p|div|tr|table|h\d|li)\b)|<br\s*/?>|</(?:p|div|tr|table|h\d|li)>", "\n", t)
    t = re.sub(r"(?i)<a\b[^>]*class=[\"']?bookmarkaj\b[^>]*name=[\"'](?!Nivel)[^>]*>", _ANCLADO, t)
    # las etiquetas de formato no separan palabras («<a>A</a>RTICULO»)
    t = re.sub(r"(?i)</?(?:a|span|u|i|b|s|strong|em|font|sup|sub|strike)\b[^>]*>", "", t)
    t = re.sub(r"<[^>]+>", " ", t)
    t = _html.unescape(t).replace("\xa0", " ")
    out: list[str] = []
    for ln in t.split("\n"):
        if ln.startswith(_VIGENCIA):
            out.append(ln)
            continue
        centrado = _CENTRADO in ln
        ln = re.sub(r"\s+", " ", ln.replace(_CENTRADO, "")).strip()
        out.append(_CENTRADO + ln if centrado and ln else ln)
    return out


_MESES_CO = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
             "noviembre", "diciembre")
_FECHA_RIGE_CO = re.compile(
    r"\b(?:rige|regir|a partir del?)\b[^.]{0,20}?\b(\d{1,2})\s*[oº°]?\.?\s+de\s+(" + "|".join(_MESES_CO) + r")\s+de\s+(\d{4})",
    re.IGNORECASE,
)
_NOTA_CAMBIA_TEXTO_CO = re.compile(
    r"^\s*(?:Art[íi]culo|Numeral|Literal|Inciso|Par[áa]grafo|Ordinal|Apartes?|Expresi[óo]n)\b.*?"
    r"(?:modificad|adicionad|sustituid|subrogad|corregid|derogad|suprimid|INEXEQUIBLE)",
    re.IGNORECASE | re.DOTALL,
)
_NOTA_ART_FUERA_CO = re.compile(
    r"^\s*Art[íi]culo\s+(?:original\s+)?(derogado|suprimido|(?:declarado\s+)?INEXEQUIBLE)\b(?![^.]{0,80}\bsalvo\b)", re.IGNORECASE
)
# derogación de todo un título o capítulo, repetida por el compilador al abrir cada uno de sus artículos
_NOTA_UNIDAD_FUERA_CO = re.compile(
    r"^\s*(?:Libro|Parte|T[íi]tulo|Cap[íi]tulo|Secci[óo]n)(?:\s+[\w.]{1,8}?)?\.?\s+(derogad[oa]|INEXEQUIBLE)\b(?![^.]{0,80}\bsalvo\b)",
    re.IGNORECASE,
)
_NORMA_CITADA_CO = re.compile(r"\b(Ley|Decreto(?:[- ]Ley)?)\s+(\d+)\s+de\s+(\d{4})", re.IGNORECASE)


def _fecha_rige_co(nota: str) -> date | None:
    m = _FECHA_RIGE_CO.search(nota)
    if not m:
        return None
    try:
        return date(int(m.group(3)), _MESES_CO.index(m.group(2).lower()) + 1, int(m.group(1)))
    except ValueError:
        return None


_PUBLICADA_CO = re.compile(
    r"\bpublicad[oa]s?\s+(?:en\s+)?(?:el\s+)?Diario\s+Oficial\b.{0,30}?\b(?:de|del)\s+(\d{1,2})\s*[oº°]?\.?\s+de\s+("
    + "|".join(_MESES_CO) + r")\s+(?:de|del)\s+(\d{4})", re.IGNORECASE)
_NORMA_MOD_CO = re.compile(
    r"\b(Acto Legislativo|Ley|Decreto(?:[- ]Ley)?)\s+(?:No\.?\s*)?(\d+)\s+de\s+(?:\d{1,2} de \w+ de )?(\d{4})", re.IGNORECASE)
_CAMBIO_CO = re.compile(
    r"^\s*(?:Art[íi]culo|Numeral|Literal|Inciso|Par[áa]grafo|Ordinal|Apartes?|Expresi[óo]n|Ep[íi]grafe|T[íi]tulo|Cap[íi]tulo|Parte|Secci[óo]n|Libro|Vi[ñn]eta)e?s?\b[^'‘]*?"
    r"\b(?:modificad|adicionad|sustituid|subrogad|corregid|derogad|suprimid|reemplazad)[oa]s?\b", re.IGNORECASE)
_RIGE_PUBLICADA_CO = re.compile(r"(?i)\brige a partir de (?:su|la fecha de su) (?:publicaci[óo]n|promulgaci[óo]n)")


# normas modificatorias cuyo artículo de vigencia dice que rigen desde su publicación (comprobado en la fuente)
RIGEN_AL_PUBLICARSE_CO: set[tuple[str, int, int]] = {
    ("ley", 100, 1993), ("ley", 226, 1995), ("ley", 365, 1997), ("ley", 510, 1999), ("ley", 603, 2000),
    ("ley", 795, 2003), ("ley", 1094, 2006), ("ley", 1121, 2006), ("ley", 1173, 2007), ("ley", 1340, 2009),
    ("ley", 1364, 2009), ("ley", 1429, 2010), ("ley", 1430, 2010), ("ley", 1555, 2012), ("ley", 1621, 2013),
    ("ley", 1702, 2013), ("ley", 1731, 2014), ("ley", 1735, 2014), ("ley", 1748, 2014), ("ley", 1753, 2015),
    ("ley", 1755, 2015), ("ley", 1762, 2015), ("ley", 2069, 2020), ("ley", 2186, 2022), ("ley", 2195, 2022),
    ("ley", 2225, 2022), ("ley", 2277, 2022), ("decreto", 1164, 1999), ("decreto", 4174, 2011), ("decreto", 19, 2012),
    ("acto", 2, 2015),
    ("ley", 2157, 2021),
}
# su artículo de vigencia difiere la entrada en vigor, aunque la nota del compilador diga «a partir de su publicación»
VIGENCIA_DIFERIDA_CO: set[tuple[str, int, int]] = {("ley", 2573, 2026)}


# la modificación que la Corte dejó sin efecto no cambió el texto
_CAIDA_CO = re.compile(r"INEXEQUIBLE\.?\s*$")


def _clave_norma_co(m: re.Match) -> tuple[str, int, int]:
    tipo = m.group(1).lower()
    return ("acto" if tipo.startswith("acto") else "ley" if tipo == "ley" else "decreto"), int(m.group(2)), int(m.group(3))


def _fechar_co(vigencia: list[str], notas: list[str], rigen_al_publicarse: set, fuera: bool = False) -> dict[str, Any]:
    """Última modificación del texto con su fecha de publicación; nada si alguna posterior no la trae."""
    fechados: dict[tuple, tuple[date, bool]] = {}
    for n in vigencia:
        if not _CAMBIO_CO.match(n) or re.search(r"INEXEQUIBLE(?!.{0,80}\bsalvo\b)", n):
            continue
        if not fuera and (_NOTA_ART_FUERA_CO.match(n) or _NOTA_UNIDAD_FUERA_CO.match(n)):
            continue  # derogar el artículo entero no cambia su texto
        norma, f = _NORMA_MOD_CO.search(n), _PUBLICADA_CO.search(n)
        if norma and f:
            try:
                dia = date(int(f.group(3)), _MESES_CO.index(f.group(2).lower()) + 1, int(f.group(1)))
            except ValueError:
                continue
            clave = _clave_norma_co(norma)
            fechados[clave] = (dia, clave not in VIGENCIA_DIFERIDA_CO and (bool(_RIGE_PUBLICADA_CO.search(n)) or clave in rigen_al_publicarse))
    if not fechados:
        return {}
    clave, (dia, confirmada) = max(fechados.items(), key=lambda x: x[1][0])
    # toda modificación sin fecha debe ser de una norma de un año anterior
    for n in notas:
        if _CAMBIO_CO.match(n) and not re.search(r"INEXEQUIBLE", n) and not _NOTA_UNIDAD_FUERA_CO.match(n):
            m = _NORMA_MOD_CO.search(n)
            if m and _clave_norma_co(m) not in fechados and int(m.group(3)) >= dia.year:
                return {}
    nombre = {"acto": "Acto Legislativo", "ley": "Ley", "decreto": "Decreto"}[clave[0]]
    return {"fecha": dia, "origen": f"{nombre} {clave[1]} de {clave[2]}", "confirmada": confirmada}


def _procesar_articulo_co(
    bruto: str, notas_extra: list[str], vigencia: list[str] | None = None, rigen_al_publicarse: set | None = None
) -> dict[str, Any]:
    """Separa las notas del compilador del texto y deduce estado y fechas solo de lo que ellas dicen."""
    bruto, retirados = _retirar_tachado_co(bruto.strip())
    bruto = bruto.strip()
    fallos = [n[1:] for n in vigencia or [] if n.startswith(_FALLO)]
    vigencia = [n for n in vigencia or [] if not n.startswith(_FALLO)]
    notas = list(notas_extra)
    posiciones: list[tuple[str, int]] = [(n, 0) for n in notas_extra]
    for m in _NOTA_CO.finditer(bruto):
        antes = _NOTA_CO.sub("", bruto[: m.start()])
        nota = re.sub(r"\s+", " ", m.group(0)[1:-1]).strip()
        if len(nota) >= 3:
            notas.append(nota)
            posiciones.append((nota, len(re.sub(r"\W", "", antes))))

    # el punto o los dos puntos que quedan sueltos al quitar la nota que abría la línea
    texto = re.sub(r"(?m)^(?:[^\S\n]*" + _NOTA_CO.pattern + r")+[^\S\n]*[.:](?!\.)", "", bruto)
    for _ in range(3):
        texto = _NOTA_CO.sub(" ", texto)
    texto = re.sub(r"\[\s*([^\[\]]+?)\s*\]\s*(?:\d+(?:\s*(?:y|,)\s*\d+)*\b)?", r"\1 ", texto)
    texto = re.sub(r"[ \t]+([,.;:])(?!\.)", r"\1", texto)
    texto = re.sub(r"[ \t]+", " ", texto)
    texto = re.sub(r"(?m)^ | $", "", texto)
    texto = re.sub(r"(?m)^[.:;\-]$", "", texto)
    texto = re.sub(r"\n\s*\n+", "\n\n", texto).strip()
    texto = re.sub(r"^\.(?!\.)\s*", "", texto)

    estado, hasta = "VIGENTE", None
    for nota, previo in posiciones:
        m = _NOTA_ART_FUERA_CO.match(nota) or _NOTA_UNIDAD_FUERA_CO.match(nota)
        if not m or (previo and re.search(r"\w", texto)):
            continue
        fecha = _fecha_rige_co(nota)
        if fecha:
            hasta = fecha - timedelta(days=1)
        if not fecha or fecha <= date.today():
            estado = "INCONSTITUCIONAL" if "INEXEQUIBLE" in m.group(1).upper() else "DEROGADO"
        break

    # a veces solo la pestaña de vigencia dice que el artículo salió
    if estado == "VIGENTE":
        for nota in vigencia:
            m = _NOTA_ART_FUERA_CO.match(nota)
            # «derogado por … INEXEQUIBLE»: la norma que lo derogaba cayó y el artículo sigue
            if not m or ("INEXEQUIBLE" not in m.group(1).upper() and "INEXEQUIBLE" in nota):
                continue
            salida = _PUBLICADA_CO.search(nota)
            anio = int(salida.group(3)) if salida else 9999
            if any(_CAMBIO_CO.match(n) and re.match(r"(?i)\s*art[íi]culo\s+(modificad|adicionad|sustituid|subrogad)", n)
                   and (f := _PUBLICADA_CO.search(n)) and int(f.group(3)) > anio for n in vigencia):
                continue
            fecha = _fecha_rige_co(nota)
            if fecha:
                hasta = fecha - timedelta(days=1)
            estado = "INCONSTITUCIONAL" if "INEXEQUIBLE" in m.group(1).upper() else "DEROGADO"
            break

    cambios = [n for n in notas if _NOTA_CAMBIA_TEXTO_CO.match(n) and not _NOTA_ART_FUERA_CO.match(n)
               and not _NOTA_UNIDAD_FUERA_CO.match(n)]
    modificado = bool(cambios) or any(
        re.search(r"modificad|adicionad|sustituid|subrogad", n, re.IGNORECASE) and not _NOTA_UNIDAD_FUERA_CO.match(n)
        and not _NOTA_ART_FUERA_CO.match(n) and not _CAIDA_CO.search(n) for n in notas
    )
    desde, origen = None, None
    fechadas = [(f, n) for n in cambios if (f := _fecha_rige_co(n)) and f <= date.today()]
    if fechadas:
        ultima, nota = max(fechadas, key=lambda x: x[0])
        # solo vale si toda modificación sin fecha es de una norma de un año anterior
        anios = [[int(x[2]) for x in _NORMA_CITADA_CO.findall(n)] for n in cambios if not _fecha_rige_co(n)]
        norma = _NORMA_CITADA_CO.search(nota)
        if norma and all(a and max(a) < ultima.year for a in anios):
            desde, origen = ultima, f"{norma.group(1)} {norma.group(2)} de {norma.group(3)}"
    # lo que la fuente muestra tachado salió del texto: se deja dicho qué y por qué
    dicho: list[str] = []
    if retirados:
        causa = [n for n in vigencia + notas if re.search(r"(?i)tachad|INEXEQUIBLE|derogad|suprimid", n)]
        sentencias = [n for n in fallos if re.search(r"INEXEQUIBLE", n) and re.search(r"(?i)tachad|aparte|expresi|parcial", n)]
        causa = list(dict.fromkeys(sentencias[:3] or causa[:1]))
        seguro = bool(sentencias) or any("tachad" in x.lower() for x in causa)
        rotulo = "Según las notas de la fuente" if seguro else "Nota de la fuente sobre el artículo, que no nombra ese aparte"
        porque = f" {rotulo}: {' / '.join(x[:300] for x in causa)}" if causa else \
            " Las notas de la fuente no dicen por qué norma o sentencia."
        dicho = [f"Se retiró del texto por figurar tachado en la fuente: «{'», «'.join(x[:120] for x in retirados)}».{porque}"]
        if estado == "VIGENTE" and not re.search(r"\w", texto) and causa:
            estado = "INCONSTITUCIONAL" if any("INEXEQUIBLE" in x for x in causa) else "DEROGADO"

    confirmada = desde is not None
    fecha = _fechar_co(vigencia, notas, rigen_al_publicarse or set())
    if fecha and fecha["fecha"] <= date.today() and (desde is None or fecha["fecha"] > desde):
        desde, origen, confirmada = fecha["fecha"], fecha["origen"], fecha["confirmada"]
    if estado != "VIGENTE" and hasta is None:
        fin = _fechar_co([n for n in vigencia if _NOTA_ART_FUERA_CO.match(n)], [], rigen_al_publicarse or set(), fuera=True)
        if fin and fin["confirmada"]:
            hasta = fin["fecha"] - timedelta(days=1)
    modificado = modificado or any(
        _CAMBIO_CO.match(n) and not _NOTA_ART_FUERA_CO.match(n) and not _NOTA_UNIDAD_FUERA_CO.match(n)
        and not _CAIDA_CO.search(n) for n in vigencia
    )
    return {
        "retirados": retirados,
        "fecha_confirmada": confirmada,
        "texto": texto,
        "notas": dicho + notas + [n for n in vigencia if _CAMBIO_CO.match(n) and n not in notas],
        "estado": estado,
        "modificado": modificado,
        "vigente_desde": desde,
        "vigente_hasta": hasta,
        "introducida_por": origen,
    }


# una frase en mayúsculas con verbo («SE ESTABLECERÁN…») es texto del artículo, no epígrafe
_ORACION_CO = re.compile(r"\b(?:SE [A-ZÁÉÍÓÚÑ]+(?:ÁN|Á)|SERÁN?|DEBERÁN?|PODRÁN?|TENDRÁN?)(?![A-ZÁÉÍÓÚÑ])")


def _titulo_senado(resto: str) -> tuple[str, str]:
    """Epígrafe entre «<…>» (Código de Comercio) o en mayúsculas al inicio del encabezado."""
    m = re.match(r"^<([^<>a-záéíóúñü]{3,300})>\s*\.?\s*(.*)$", resto)
    if not m:
        m = re.match(r"^([^a-záéíóúñü<>]{3,300}?)\s*\.(?=\s|$|<)\s*(.*)$", resto)
    if m and sum(c.isalpha() for c in m.group(1)) >= 3 and not _ORACION_CO.search(m.group(1)):
        t = m.group(1).strip()
        return t[:1] + t[1:].lower(), m.group(2)
    return "", resto


def _titulo_mayusculas(resto: str) -> tuple[str, str]:
    """'OBJETO. La presente ley…' → ('Objeto', 'La presente ley…')."""
    m = re.match(r"^([A-ZÁÉÍÓÚÑÜ0-9 ,;:\-()/]{3,160}?)\.\s+(.*)$", resto)
    if m and sum(c.isalpha() for c in m.group(1)) >= 3:
        t = m.group(1).strip()
        return t[:1] + t[1:].lower(), m.group(2)
    return "", resto


def _numero_entero_inicial(numero: str) -> int | None:
    m = re.match(r"^(\d+)", str(numero).strip())
    return int(m.group(1)) if m else None


def segmentar_senado_co(
    raw_html: str | list[str],
    art_desde: int | None = None,
    art_hasta: int | None = None,
    pestanas: list[dict[int, list[str]]] | None = None,
    rigen_al_publicarse: set | None = None,
) -> list[dict[str, Any]]:
    """Ley/decreto colombiano desde secretariasenado.gov.co (texto vigente con anotaciones del editor).

    Las normas largas vienen paginadas (``…_pr001.html``): pasar la lista de páginas en orden.
    Extrae además ``ruta_estructural`` (PARTE/LIBRO/SECCIÓN/TÍTULO/CAPÍTULO) y ``orden_documento``.
    Si ``art_desde`` o ``art_hasta`` se especifican, filtra por número entero inicial del artículo.
    """
    paginas = [raw_html] if isinstance(raw_html, str) else raw_html
    # ``pestanas``: ``notas_vigencia_senado`` del js de cada página, en el mismo orden
    lineas = [ln for i, pg in enumerate(paginas) for ln in _lineas_senado(pg, pestanas[i] if pestanas else None)]
    arts: list[dict[str, Any]] = []
    actual: dict[str, Any] | None = None
    stack: list[dict[str, str]] = []
    tras_rotulo = False
    skip_next_idx: set[int] = set()
    for i, ln in enumerate(lineas):
        if i in skip_next_idx:
            continue
        if not ln:
            if actual and actual["lineas"] and actual["lineas"][-1] != "":
                actual["lineas"].append("")
            continue
        if ln.startswith(_VIGENCIA):
            # la pestaña que sigue a un rótulo es del título o capítulo, no del artículo anterior
            if actual and not tras_rotulo:
                actual["vigencia"].extend(ln[1:].split("\t"))
            continue
        centrado = ln.startswith(_CENTRADO)
        anclado = _ANCLADO in ln
        ln = ln.lstrip(_CENTRADO).replace(_ANCLADO, "").strip()
        m_estr = _ESTR_SENADO_RE.match(ln) if len(ln) <= 180 else None
        if m_estr and not _HEAD_SENADO.match(ln):
            nivel = _sin_tildes(m_estr.group("nivel")).lower()
            eid = slug_numero(m_estr.group("id"))
            rotulo = (m_estr.group("rotulo") or "").strip().strip(".-–— ")
            if not rotulo:
                for k in range(i + 1, min(i + 4, len(lineas))):
                    nxt = lineas[k].strip().lstrip(_CENTRADO).replace(_ANCLADO, "")
                    if not nxt:
                        continue
                    if (
                        len(nxt) <= 150
                        and any(c.isalpha() for c in nxt)
                        and not _HEAD_SENADO.match(nxt)
                        and not _ESTR_SENADO_RE.match(nxt)
                        and not _ETIQUETAS_SENADO.match(nxt)
                        and not nxt.startswith("<")
                        and not re.search(r"Avance Jur[íi]dico|Casa Editorial|ISSN\b", nxt)
                    ):
                        rotulo = nxt.strip(".-–— ")
                        skip_next_idx.add(k)
                        # rótulo partido en dos párrafos centrados («… ESTABLECIMIENTOS» / «BANCARIOS.»)
                        if re.search(r"\b(?:DE|DEL|LOS|LAS|LA|Y|E|ESTABLECIMIENTOS|CORPORACIONES|ENTIDADES|ALMACENES)$", rotulo):
                            for j in range(k + 1, min(k + 3, len(lineas))):
                                if lineas[j].startswith(_CENTRADO) and not _ESTR_SENADO_RE.match(lineas[j][1:]):
                                    rotulo = f"{rotulo} {lineas[j][1:].replace(_ANCLADO, '').strip('.-–— ')}"
                                    skip_next_idx.add(j)
                                    break
                    break
            rank = _ESTR_SENADO_RANK.get(nivel, 99)
            stack = [x for x in stack if _ESTR_SENADO_RANK.get(x["nivel"], 99) < rank]
            stack.append({"nivel": nivel, "id": eid, "rotulo": rotulo or f"{nivel.capitalize()} {eid.upper()}"})
            tras_rotulo = True
            continue
        m = _HEAD_SENADO.match(ln)
        # tras «quedará así:», un encabezado sin ancla es el artículo citado: es texto del que lo modifica
        if m and actual and not anclado:
            antes = next((x for x in reversed(actual["lineas"]) if x), actual["epigrafe"])
            if actual.get("cita") or re.search(r"(?i)\b(?:quedar[áa]n? as[íi]|siguiente tenor)\s*:\s*$", antes):
                actual["cita"] = True
                actual["lineas"].append(ln)
                continue
        if m:
            tras_rotulo = False
            if actual:
                arts.append(actual)
            epigrafe, tachado_titulo = _retirar_tachado_co(m.group(2))
            titulo, resto = _titulo_senado(re.sub(r" {2,}", " ", epigrafe).strip())
            if tachado_titulo or _TACHA_INI in m.group(2) or _TACHA_FIN in m.group(2):
                # el tachado puede seguir en las líneas siguientes: se resuelve con el cuerpo entero
                titulo, resto = _titulo_senado(m.group(2))
            actual = {
                "numero": re.sub(r"\s+", " ", m.group(1)),
                "titulo": titulo,
                "epigrafe": m.group(2),
                "anclado": anclado,
                "vigencia": [],
                "lineas": [resto] if resto else [],
                "ruta_estructural": [dict(x) for x in stack],
            }
            continue
        if actual is None:
            continue
        if centrado:
            if _FIRMA_CO.match(ln):
                arts.append(actual)
                actual = None
            continue
        if _ETIQUETAS_SENADO.match(ln):
            continue
        if re.search(r"Avance Jur[íi]dico|Casa Editorial|ISSN\b|617-0729|normas de uso de la informaci", ln):
            arts.append(actual)
            actual = None
            continue
        actual["lineas"].append(ln)
    if actual:
        arts.append(actual)

    out: list[dict[str, Any]] = []
    vistos: set[str] = set()
    orden = 0
    # un número repetido sin ancla es un artículo de otra norma que el compilador reproduce
    anclados = {slug_numero(a["numero"]) for a in arts if a["anclado"]}
    for a in arts:
        if not a["anclado"] and slug_numero(a["numero"]) in anclados:
            continue
        num_int = _numero_entero_inicial(a["numero"])
        if art_desde is not None and (num_int is None or num_int < art_desde):
            continue
        if art_hasta is not None and (num_int is None or num_int > art_hasta):
            continue
        # la rúbrica a veces va en el párrafo siguiente al encabezado
        k = next((i for i, x in enumerate(a["lineas"]) if _NOTA_CO.sub("", x).strip(" .:")), None)
        if not a["titulo"] and k is not None:
            # delante de la rúbrica puede haber notas del compilador, que se quedan donde están
            antes, linea = re.match(r"^((?:\s*<[^<>]*>[\s.:]*)*)(.*)$", a["lineas"][k]).groups()
            titulo, resto = _titulo_senado(linea)
            if titulo and (resto or any(a["lineas"][k + 1:])):
                a["titulo"], a["lineas"][k] = titulo, antes + resto
        extra = (a["vigencia"], rigen_al_publicarse)
        p = _procesar_articulo_co("\n".join(a["lineas"]), [], *extra)
        if not p["texto"] and p["estado"] == "VIGENTE" and a["titulo"] and len(p["notas"]) and all(
            re.search(r"(?i)\b(INEXEQUIBLE|derogad)", n) and not re.search(r"(?i)salvo|parcial|aparte", n) for n in p["notas"]
        ):
            # solo queda el epígrafe: todos sus incisos salieron
            p["estado"] = "INCONSTITUCIONAL" if "INEXEQUIBLE" in p["notas"][0] else "DEROGADO"
        if not p["texto"] and p["estado"] == "VIGENTE":
            if not a["titulo"]:
                continue
            # todo el artículo estaba en la línea del encabezado, en mayúsculas: es texto, no epígrafe
            p = _procesar_articulo_co(a["epigrafe"], [], *extra)
            a["titulo"] = ""
        slug = slug_numero(a["numero"])
        if slug in vistos or (not p["texto"] and p["estado"] == "VIGENTE"):
            continue
        vistos.add(slug)
        orden += 1
        out.append(
            {
                "numero": a["numero"],
                "slug": slug,
                "titulo": re.sub(r" {2,}", " ", _retirar_tachado_co(a["titulo"])[0]).strip(),
                **p,
                "ruta_estructural": a.get("ruta_estructural") or [],
                "orden_documento": orden,
            }
        )
    return out


_HEAD_COMPILACION_CO = re.compile(
    r"^ART[IÍ]CULO\s+(\d+(?:\.\d+)+(?:-[A-Z0-9]+)?|\d+(?:-[A-Z0-9]+|[A-Z])?)\s*[oº°]?\s*(?:\.\s*|\s+|$)(.*)$",
    re.IGNORECASE,
)
_NOTA_PAREN_CO = re.compile(
    r"^\(\s*(?:Art[íi]culo|Inciso|Par[áa]grafo|Numeral|Literal|Libro|T[íi]tulo|Cap[íi]tulo|Secci[óo]n|Decreto|Ley|Sustituye)?[^()]{0,60}"
    r"(?:adicionad|modificad|sustituid|sustituye|derogad|subrogad|corregid|compilad|reglamentad|declarad|Decreto\s+\d+|Ley\s+\d+)[^()]{0,350}\)?\s*\.?\s*$",
    re.IGNORECASE,
)
_NOTA_ESTR_SIN_PAREN_CO = re.compile(
    r"^(?:Libro|T[íi]tulo|Cap[íi]tulo|Secci[óo]n|Parte)[\s,]+(?:adicionad|modificad|sustituid|derogad|subrogad)",
    re.IGNORECASE,
)


def descargar_url_oficial(
    url: str,
    dest_path: Path,
    timeout: int = 30,
) -> Path:
    """Descarga y cachea una fuente oficial (Función Pública, Normograma DIAN, etc.) usando TLS estándar."""
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    if dest_path.exists() and dest_path.stat().st_size > 1500:
        return dest_path
    ctx = ssl.create_default_context()
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0 (IusGraph; +https://github.com/dariodemh/IusGraph)"},
    )
    with urllib.request.urlopen(req, context=ctx, timeout=timeout) as resp:
        raw = resp.read()
    dest_path.write_bytes(raw)
    return dest_path


def _titulo_compilacion_co(resto: str) -> tuple[str, str]:
    """Extrae título breve al inicio del artículo (MAYÚSCULAS o Título con punto) sin reescribir el texto."""
    t_may, r_may = _titulo_mayusculas(resto)
    if t_may:
        return t_may, r_may
    m = re.match(r"^([A-ZÁÉÍÓÚÑ][^\.\n]{2,115}?)\s*\.\s+(.*)$", resto)
    if m:
        cand = m.group(1).strip()
        # Evitar tomar una oración completa como título (las oraciones suelen tener verbo conjugado o > 14 palabras)
        if len(cand.split()) <= 14 and not re.search(r"\b(?:el presente|la presente|para efectos|se entiende|los sistemas)\b", cand, re.I):
            return cand, m.group(2)
    return "", resto


def segmentar_html_compilacion_co(
    raw_html: str | list[str],
    prefijos_art: list[str] | None = None,
    arts_explicitos: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Segmenta normas oficiales colombianas desde Función Pública o Normograma DIAN (HTML nativo).

    Soporta numeración decimal multinivel (ej. ``2.17.1.1.1``, ``2.41.1.1.1``, ``1.6.11.1``) y entera,
    extrae ``ruta_estructural`` (PARTE/LIBRO/TÍTULO/CAPÍTULO) y separa notas de vigencia en ``notas``.
    """
    paginas = [raw_html] if isinstance(raw_html, str) else raw_html
    lineas = [ln for pg in paginas for ln in _html_a_lineas(pg)]
    arts: list[dict[str, Any]] = []
    actual: dict[str, Any] | None = None
    stack: list[dict[str, str]] = []
    skip_next_idx: set[int] = set()
    en_citas_modificatoria = False

    def _coincide_filtro(num: str) -> bool:
        if prefijos_art:
            return any(num.startswith(p) for p in prefijos_art)
        if arts_explicitos is not None:
            return num in arts_explicitos
        return True

    for i, ln in enumerate(lineas):
        if i in skip_next_idx:
            continue
        if not ln:
            if actual and actual["lineas"] and actual["lineas"][-1] != "":
                actual["lineas"].append("")
            continue
        if _ETIQUETAS_SENADO.match(ln):
            continue
        if re.search(r"Avance Jur[íi]dico|Casa Editorial|ISSN\b|Funci[óo]n P[úu]blica|Todos los derechos reservados", ln, re.I):
            continue

        ln_estr = ln.lstrip('“”"«\' ').rstrip('“”"»\' ')
        m_estr = _ESTR_SENADO_RE.match(ln_estr) if len(ln_estr) <= 180 else None
        if m_estr and not _HEAD_COMPILACION_CO.match(ln_estr):
            nivel = _sin_tildes(m_estr.group("nivel")).lower()
            eid = slug_numero(m_estr.group("id"))
            rotulo = (m_estr.group("rotulo") or "").strip().strip(".-–— ")
            if not rotulo:
                for k in range(i + 1, min(i + 7, len(lineas))):
                    nxt = lineas[k].strip()
                    if not nxt:
                        continue
                    # Saltar anotaciones editoriales intercaladas antes del título del Libro/Título/Capítulo
                    if (
                        _NOTA_PAREN_CO.match(nxt)
                        or _NOTA_ESTR_SIN_PAREN_CO.match(nxt)
                        or (nxt.startswith("(") and (nxt.endswith(")") or "Decreto" in nxt or "Ley" in nxt))
                        or (nxt.startswith("<") and nxt.endswith(">"))
                        or _ETIQUETAS_SENADO.match(nxt)
                    ):
                        skip_next_idx.add(k)
                        continue
                    if (
                        len(nxt) <= 160
                        and any(c.isalpha() for c in nxt)
                        and not _HEAD_COMPILACION_CO.match(nxt)
                        and not _ESTR_SENADO_RE.match(nxt.lstrip('“”"«\' '))
                    ):
                        rotulo = nxt.strip(".-–— ")
                        skip_next_idx.add(k)
                    break
            rank = _ESTR_SENADO_RANK.get(nivel, 99)
            stack = [x for x in stack if _ESTR_SENADO_RANK.get(x["nivel"], 99) < rank]
            stack.append({"nivel": nivel, "id": eid, "rotulo": rotulo or f"{nivel.capitalize()} {eid.upper()}"})
            continue

        m = _HEAD_COMPILACION_CO.match(ln)
        if m:
            num_cand = m.group(1).strip()
            resto_cand = m.group(2).strip()
            # Evitar falsos positivos de encabezados que son meras referencias en prosa ("Artículo 10 de la Ley...")
            if re.match(r"^(?:de\s+la\s+|del\s+|y\s+el\s+|al\s+|a\s+que\s+se\s+refiere)", resto_cand):
                if actual:
                    actual["lineas"].append(ln)
                continue
            # Evitar capturar artículos citados dentro de un artículo modificatorio ("quedar[áa] as[íi]:")
            if en_citas_modificatoria and "." not in num_cand:
                if actual:
                    actual["lineas"].append(ln)
                continue
            if actual:
                arts.append(actual)
            en_citas_modificatoria = False
            if _coincide_filtro(num_cand):
                titulo, resto = _titulo_compilacion_co(resto_cand)
                actual = {
                    "numero": num_cand,
                    "titulo": titulo,
                    "lineas": [resto] if resto else [],
                    "ruta_estructural": [dict(x) for x in stack],
                    "notas_extra": [],
                }
            else:
                actual = None
            continue

        if actual is None:
            continue
        if re.match(r"^(?:EL PRESIDENTE DE LA REP[ÚU]BLICA|PUBL[ÍI]QUESE Y C[ÚU]MPLASE|Dada en Bogot[áa]|Dado en Bogot[áa]|El Presidente del)", ln, re.I):
            arts.append(actual)
            actual = None
            continue
        if _NOTA_PAREN_CO.match(ln):
            actual["notas_extra"].append(ln.strip("() "))
            continue
        if re.search(r"quedar[áa]\s+as[íi]\s*:$|el\s+siguiente\s+tenor\s*:$", ln, re.I):
            en_citas_modificatoria = True
        actual["lineas"].append(ln)

    if actual:
        arts.append(actual)

    out: list[dict[str, Any]] = []
    vistos: set[str] = set()
    orden = 0
    for a in arts:
        p = _procesar_articulo_co("\n".join(a["lineas"]), list(a.get("notas_extra") or []))
        slug = slug_numero(a["numero"])
        if slug in vistos or (not p["texto"] and p["estado"] == "VIGENTE"):
            continue
        vistos.add(slug)
        orden += 1
        out.append(
            {
                "numero": a["numero"],
                "slug": slug,
                "titulo": a["titulo"],
                **p,
                "ruta_estructural": a.get("ruta_estructural") or [],
                "orden_documento": orden,
            }
        )
    return out


_HEAD_ORDINAL = re.compile(
    r"^(PRIMERA|SEGUNDA|TERCERA|CUARTA|QUINTA|SEXTA|S[EÉ]PTIMA|SETIMA|OCTAVA|NOVENA|D[EÉ]CIMA)\s*\.?\s*[-–—]\s*(.*)$"
)


_ITEM_PLANO = re.compile(r"^(?:[a-zñ]\)|\d+\)|[ivx]+\)|[-•\"“«])")


def _rotulos_de_seccion(lineas: list[str], cabecera) -> set[int]:
    """Índices de los rótulos de sección («Del Idioma») que preceden a un encabezado: no son del artículo anterior."""
    fuera: set[int] = set()
    for i, ln in enumerate(lineas):
        if not cabecera(ln):
            continue
        k = i - 1
        while k >= 0:
            prev = lineas[k]
            if prev and (len(prev) > 160 or cabecera(prev) or _ITEM_PLANO.match(prev) or re.search(r"(?:[.;:,!?)\"”»]|\s[yo])$", prev)):
                break
            fuera.add(k)
            k -= 1
    return fuera


def segmentar_texto_plano(
    texto: str, marcador_inicio: str | None = None, marcador_transitorias: str | None = None
) -> list[dict[str, Any]]:
    """Texto plano con encabezados 'Artículo N°.-' (BCN LeyChile, Gaceta CAN)."""
    lineas = [re.sub(r"[ \t]+", " ", ln.replace(" ", " ")).strip() for ln in texto.splitlines()]
    if marcador_inicio:
        rx = re.compile(marcador_inicio, re.IGNORECASE)
        k = next((i for i, ln in enumerate(lineas) if rx.search(ln)), 0)
        lineas = lineas[k:]
    trans_rx = re.compile(marcador_transitorias, re.IGNORECASE) if marcador_transitorias else None
    en_trans = False
    arts: list[dict[str, Any]] = []
    actual: dict[str, Any] | None = None
    rotulos = _rotulos_de_seccion(
        lineas,
        lambda ln: bool(_HEAD_PLANO.match(ln) or (trans_rx and (trans_rx.search(ln) or _HEAD_ORDINAL.match(ln)))),
    )
    for k, ln in enumerate(lineas):
        if k in rotulos:
            continue
        if trans_rx and trans_rx.search(ln):
            en_trans = True
            if actual:
                arts.append(actual)
                actual = None
            continue
        mo = _HEAD_ORDINAL.match(ln) if en_trans else None
        if mo:  # Disposiciones sin número de artículo: "PRIMERA.- …" (Decisiones andinas)
            if actual:
                arts.append(actual)
            actual = {"numero": f"{mo.group(1).capitalize()} transitoria", "titulo": "", "lineas": [mo.group(2)] if mo.group(2) else []}
            continue
        m = _HEAD_PLANO.match(ln)
        if m:
            if actual:
                arts.append(actual)
            num = m.group(1) + (f" {m.group(2).lower()}" if m.group(2) else "")
            actual = {"numero": (f"{num} transitorio" if en_trans else num), "titulo": "", "lineas": [m.group(3)] if m.group(3) else []}
            continue
        if actual is None:
            continue
        if re.match(r"^(?:CAP[IÍ]TULO|T[IÍ]TULO|DISPOSICI[OÓ]N(?:ES)?\b|DEFINICIONES$|P[áa]rrafo\s+\d)", ln) and len(ln) < 90 and ln.upper() == ln:
            continue
        if re.match(r"^(?:Dada en|An[óo]tese|T[óo]mese raz[óo]n)", ln):
            arts.append(actual)
            actual = None
            continue
        actual["lineas"].append(ln)
    if actual:
        arts.append(actual)
    out = []
    for a in arts:
        texto_a = "\n".join(a["lineas"]).strip()
        derogado = bool(re.match(r"^(?:Derogad|Suprimid)[oa]\.?$", texto_a, re.IGNORECASE))
        out.append(
            {
                "numero": a["numero"],
                "slug": slug_numero(a["numero"]),
                "titulo": a["titulo"],
                "texto": texto_a,
                "estado": "DEROGADO" if derogado else "VIGENTE",
                "modificado": False,
                "notas": [],
            }
        )
    return out
