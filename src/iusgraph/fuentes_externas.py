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
from collections import Counter
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from .consolidacion import _sin_tildes, slug_numero

_ETIQUETAS_SENADO = re.compile(
    r"^(?:Jurisprudencia Vigencia|Notas de Vigencia|Legislaci[óo]n Anterior|Concordancias|Notas del Editor|"
    r"Doctrina Concordante|Jurisprudencia Concordante|Notas de Vigencia Legislaci[óo]n Anterior)\s*$",
    re.IGNORECASE,
)
_HEAD_SENADO = re.compile(
    r"^[.\s]*(?:ART[IÍ]CULO\s+|(?=\d+(?:\.\d+){3,}\s+[A-ZÁÉÍÓÚÑ]{4}))(\d+(?:\.\d+)*(?:-[A-ZÑ0-9]+|[A-ZÑ])?(?!\.\d)|TRANSITORIO(?:\s+\d+(?:-\d+)?)?)"
    r"(?:\s*[oº°]?\s*\.\s*|(?<=\.\d)\s+(?=\(?[A-ZÁÉÍÓÚÑ]{2})|(?<=\.\d\d)\s+(?=\(?[A-ZÁÉÍÓÚÑ]{2}))(.*)$"  # «5.2.4.1.1 OBLIGACIONES», sin punto
)
_HEAD_PLANO = re.compile(
    r"^Art[íi]culo\s+(\d+|[úu]nico)\s*[°ºo]?\s*(bis|ter|qu[aá]ter)?\s*[.\-–—]+\s*(.*)$", re.IGNORECASE
)
_ESTR_SENADO_RE = re.compile(
    r"^(?P<nivel>PARTE|LIBRO|SECCI[ÓO]N|T[ÍI]TULO|SUBT[ÍI]TULO|CAP[ÍI]TULO|SUBCAP[ÍI]TULO)\s+"
    r"(?P<id>PRELIMINAR|[ÚU]NIC[OA]|PRIMER[OA]|SEGUND[OA]|TERCER[OA]|CUART[OA]|QUINT[OA]|SEXT[OA]|S[ÉE]PTIM[OA]|"
    r"OCTAV[OA]|NOVEN[OA]|D[ÉE]CIM[OA](?:\s+[A-ZÁÉÍÓÚÑ]+)?|[IVXLCDM]+(?:\s*-\s*[A-Z])?(?![A-ZÁÉÍÓÚÑ])|\d+(?:\s*-\s*[A-Z])?)"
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
        for src in re.findall(r'src="(js/[\w.\-]+\.js)(?:\?[^"]*)?"', pagina.read_text(encoding="latin-1", errors="replace")):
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
# «<Artículo derogado…>», «<1>», «<11A>», «<*Texto corregido…>» y «<366, 367>»; una fórmula («< 50%») no es una nota
_NOTA_CO = re.compile(r"<(?=[A-Za-zÁÉÍÓÚÑ¿\"“]|\*Texto |\d{1,2}[A-Z]?>|\d+(?:\s*,\s*\d+)+>)[^<>]*>")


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

    # «<S>[concursos</S>]»: el corchete que quedó fuera sale con lo tachado
    t = re.sub(r"(\x04[^\x04\x05\]]*\[[^\x04\x05\]]*\x05)\s*\]", r"\1", t)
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


def _anclar_consecutivos(t: str) -> str:
    """Ancla el encabezado que el compilador dejó sin ancla cuando es el número que sigue al del artículo anterior.

    En el Decreto 2555 de 2010, «Artículo 2.30.1.1.3.» aparece como texto en negrita después del 2.30.1.1.2.
    """
    def poner(m: re.Match) -> str:
        previos = re.findall(re.escape(_ANCLADO) + r"\s*ART(?:Í|&Iacute;|I)CULO\s+([\d.]+\d)", t[:m.start()])
        if not previos:
            return m.group(0)
        base, _, ultimo = previos[-1].rpartition(".")
        return f"{_ANCLADO}ARTÍCULO {m.group(1)}. {_html.unescape(m.group(2)).upper()}. " if m.group(1) == f"{base}.{int(ultimo) + 1}" else m.group(0)

    return re.sub(r"<span class=[\"']?b_aj[\"']?>\s*Art(?:í|&iacute;)culo\s+(\d+(?:\.\d+){2,})\.\s*([^<]{3,200}?)\.?\s*</span>", poner, t)


# recuadros, resaltados y llaves internas del compilador, que no son de la norma
_PARRAFO_COMPILADOR_CO = re.compile(
    r"(?is)<p\b[^>]*\bclass=[\"']?fondo_gris\b[^>]*>.*?</p>|<p\b[^>]*\bclass=[\"']?borde_especial\b[^>]*>\s*-\s.*?</p>"
    r"|<p\b[^>]*>\s*<span class=[\"']?i_aj[\"']?>\s*L\d{4}_\d+\s*</span>\s*</p>")
# «Texto original de la Ley 1708 de 2014, …:» abre una redacción anterior que la página dejó fuera de su pestaña
_TEXTO_ANTERIOR_CO = re.compile(
    r"(?i)<p>\s*<span class=[\"']?b_aj[\"']?>\s*Texto (?:original|modificado|adicionado|corregido|subrogado) [^<]{0,200}:\s*</span>\s*</p>")
_PESTANA_ANTERIOR_CO = re.compile(r"(?i)Legislaci(?:ó|&oacute;)n anterior\s*</a>\s*</div>\s*<table\b[^>]*>\s*</table>")


def _solo_texto_co(parrafo: str) -> str:
    return re.sub(r"\W+", "", _html.unescape(re.sub(r"<[^>]+>", "", parrafo))).lower()


def _sin_redacciones_anteriores(t: str) -> str:
    """Quita las redacciones anteriores que quedan a la vista dentro del artículo, hasta el artículo siguiente."""
    while m := _TEXTO_ANTERIOR_CO.search(t):
        inicio, articulo = m.start(), t.rfind('class="bookmarkaj" name="', 0, m.start())
        pestanas = [x for x in _PESTANA_ANTERIOR_CO.finditer(t, max(articulo, 0), inicio)]
        if pestanas:
            # lo que sigue a la pestaña también es viejo si repite un párrafo que el artículo ya trajo
            suelto = re.search(r"(?is)<p\b.*?</p>", t[pestanas[-1].end():inicio])
            antes = {_solo_texto_co(x) for x in re.findall(r"(?is)<p\b.*?</p>", t[max(articulo, 0):pestanas[-1].start()])}
            if suelto and _solo_texto_co(suelto.group(0)) in antes:
                inicio = pestanas[-1].end()
        fin = re.search(r"(?i)<a\b[^>]*(?:class=\"bookmarkaj\"[^>]*name=|href=\"[^\"]*#top\")", t[m.end():])
        t = t[:inicio] + (t[m.end() + fin.start():] if fin else "")
    return t


# encabezado anclado cuyo número está incompleto: el ancla dice cuál es
_ENCABEZADO_ANCLADO_CO = re.compile(
    r"(?is)(<a\b[^>]*name=[\"'](\d+(?:-?[A-Za-z0-9]+)?)[\"'][^>]*>(?:\s|<(?:span|b|a)\b[^>]*>|</a>)*)"
    r"(ART(?:Í|&Iacute;|I)CULO)(S?)\b([^<]{0,400}?)(?=<|&lt;)((?:&lt;|<)(?:(?!</p>).){0,500})")


def _numerar_por_ancla(t: str) -> str:
    """«ARTICULOS 438.», «ARTICULO. DIRECTIVAS… <391-1.», «ARTICULO <185-A>.» y «623-2. <sic>» anclado como «623-2BIS»."""
    def poner(m: re.Match) -> str:
        inicio, ancla, palabra, plural, medio, cola = m.groups()
        cifra = re.match(r"\s*(\d+(?:-[A-Z0-9]+|[A-Z])?)", medio)
        if cifra:
            if ancla.lower() in (cifra[1].lower() + "bis", cifra[1].lower() + "sic"):
                medio = medio.replace(cifra[1], ancla.upper(), 1)
            if ancla.upper() == cifra[1]:  # «296-3 TARIFA.», sin punto tras el número
                medio = re.sub(rf"^(\s*{re.escape(cifra[1])})[ \t]+(?!BIS\b|TER\b)(?=(?:[A-ZÁÉÍÓÚÑ]|&[A-Z]acute;|&Ntilde;){{2}})", r"\1. ", medio)
            return inicio + palabra + medio + cola
        angulo = re.match(rf"(?i)&lt;{re.escape(ancla)}&gt;", cola) or re.match(rf"(?i)&lt;{re.escape(ancla[:-1])}-{re.escape(ancla[-1])}&gt;", cola)
        if angulo and not medio.strip():
            return f"{inicio}{palabra} {angulo[0][4:-4]}{cola[angulo.end():]}"
        if not medio.lstrip().startswith("."):
            return m.group(0)
        cola = re.sub(rf"(?i)&lt;{re.escape(ancla)}&gt;", " ", cola)
        cola = re.sub(rf"(?i)&lt;{re.escape(ancla)}\.\s+", "&lt;", cola)
        return f"{inicio}{palabra} {ancla.upper()}{medio}{cola}"

    return _ENCABEZADO_ANCLADO_CO.sub(poner, t)


# «<empleadores> <S>amos</S>»: lo que quedó en lugar de lo tachado es texto, aunque vaya entre ángulos
_HUECO_CO = r"(?:\s|&nbsp;|&#160;|</?(?:span|a|u|b|i)\b[^>]*>)*"
_REEMPLAZO_CO = (r"&lt;(?!(?i:sic\b|hoy |ver |contenido |notas? |textos? |(?:&Iacute;|[íÍ])tem |numeral|literal|inciso|par(?:á|&aacute;)grafo|art(?:í|&iacute;)culo|nombre |partida |aparte|expresi)"
                 r"|(?:(?!&gt;).){0,400}?(?i:INEXEQUIBLE|(?:modificad|adicionad|derogad|sustituid|eliminad|suprimid|corregid)[oa]s?\b))"
                 r"((?i:[a-záéíóúñ]|&[a-z](?:acute|tilde);)(?:(?!&gt;|&lt;|<).){2,400}?)&gt;")
_REEMPLAZO_ANTES_CO = re.compile(_REEMPLAZO_CO + rf"(?={_HUECO_CO}<(?i:s|strike)[\s>])")
_REEMPLAZO_DESPUES_CO = re.compile(rf"((?i:</(?:s|strike)>){_HUECO_CO})([,;]?)({_HUECO_CO})(?:\*{_HUECO_CO})?" + _REEMPLAZO_CO)


def _erratas_de_angulos(t: str) -> str:
    """Cierra los «<…» que la página dejó abiertos y abre las notas que perdieron el «<»."""
    t = _REEMPLAZO_DESPUES_CO.sub(r"\1\3\4\2", _REEMPLAZO_ANTES_CO.sub(r"\1", t))
    # «la distribución de <estos>* a los departamentos»: palabra que el compilador completa
    t = re.sub(r"&lt;([a-záéíóúñ]+(?: [a-záéíóúñ]+){0,4})&gt;(?=\*)(?<!sic&gt;)", r"\1", t)
    # «<S>régimen común</S>*»: el asterisco llama a una nota del compilador sobre lo tachado
    t = re.sub(rf"((?i:</(?:s|strike)>){_HUECO_CO})\*+", r"\1", t)
    # la llamada «<2>» de una nota quedó partida por lo tachado
    t = re.sub(r"(?i)<sup>&lt;</sup>(</(?:s|strike)>)<sup>\d{1,2}&gt;</sup>", r"\1", t)
    # «… &gt; Artículo incorporado en el Decreto 1818 de 1998, artículo 181>», sin el «<»
    t = re.sub(r"(&gt;(?:\s|</span>)*(?:&lt;Ver Notas del Editor&gt;\s*)?)(?=Art&iacute;culo incorporado (?:(?!&lt;|&gt;|</p>).){5,200}(?:<a\b[^>]*>[^<]*</a>)?&gt;)", r"\1&lt;", t)
    # «-corregido por el artículo 3 del Decreto 207 de 2022-.», sin el «>»
    t = re.sub(r"(-corregido por el art(?:[^<>]|<[^>]*>){0,120}?\d{4}-\.)(?!\s*(?:&gt;|El nuevo texto))", r"\1&gt;", t)
    # «<DAÑOS CAUSADOS POR LOS <TRABAJADORES>.>»
    t = re.sub(r"&lt;((?:[A-ZÑ ,]|&[A-Z](?:acute|tilde);)+)&lt;((?:[A-ZÑ ]|&[A-Z](?:acute|tilde);)+)&gt;", r"&lt;\1\2", t) if "&gt;.</A>" in t else t
    # «ARTÍCULO 2378. <TRANSMISIBILIDAD DE LA FIANZA</A>»
    t = re.sub(r"(?i)(ART(?:Í|&Iacute;|I)CULO [\w-]+\.\s*&lt;(?:(?!&gt;|&lt;|</p>|</a>).){3,200}?)(\s*</a>)", r"\1&gt;\2", t)
    # «ARTÍCULO 535.</A> </B>Artículo adicionado por … El nuevo texto es el siguiente:>»
    return re.sub(r"(?i)(</a>\s*(?:</(?:b|span)>\s*)*)(?=Art&iacute;culo (?:adicionado|modificado) por (?:(?!&lt;|&gt;|</p>).){10,400}?El nuevo texto es el siguiente:&gt;)", r"\1&lt;", t)


def _lineas_senado(raw: str, pestanas: dict[int, list[str]] | None = None) -> list[str]:
    """Párrafos del documento de la Secretaría del Senado, sin navegación ni pestañas del compilador."""
    m = re.search(r"(?s)<!--\s*Inicio documento\s*-->(.*?)<!--\s*Fin documento\s*-->", raw)
    t = m.group(1) if m else raw
    t = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>|<!--.*?-->", " ", t)
    t = re.sub(r"\s+", " ", t)  # un salto dentro de un párrafo HTML es un espacio
    t = re.sub(r"(?i)<p\b[^>]*>(?:(?!</p>).)*?class=[\"']?antsig\b.*?</p>", " ", t)
    t = _sin_redacciones_anteriores(_PARRAFO_COMPILADOR_CO.sub(" ", t))
    t = _erratas_de_angulos(_numerar_por_ancla(t))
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
    # una cifra o un signo suelto delante del encabezado («5ARTICULO 54», «+ARTICULO 52»)
    t = re.sub(r"(?i)(<p\b[^>]*>)\s*[\d+|]\s*(?=" + _ANCLADO + r"\s*ART)", r"\1", t)
    t = _anclar_consecutivos(t)
    # las etiquetas de formato no separan palabras («<a>A</a>RTICULO»)
    t = re.sub(r"(?i)</?(?:a|span|u|i|b|s|strong|em|font|sup|sub|strike)\b[^>]*>", "", t)
    t = re.sub(r"<[^>]+>", " ", t)
    t = _html.unescape(t).replace("\xa0", " ")
    # «ARTÍCULO 258 SISTEMA Y MÉTODO»: el número quedó sin punto
    t = re.sub(r"(" + _ANCLADO + r"\s*ART[IÍ]CULO\s+\d+(?:-\d+)?[A-Z]?)[ \t]+(?!BIS\b|TER\b)(?=[A-ZÁÉÍÓÚÑ]{2})", r"\1. ", t)
    out: list[str] = []
    for ln in t.split("\n"):
        if ln.startswith(_VIGENCIA):
            out.append(ln)
            continue
        centrado = _CENTRADO in ln
        ln = re.sub(r"\s+", " ", ln.replace(_CENTRADO, "")).strip()
        if re.fullmatch(r"(?i)l\d{4}_\d{2}\+\d+", ln):  # llave interna que quedó suelta como párrafo (Ley 1341, art. 72)
            continue
        out.append(_CENTRADO + ln if centrado and ln else ln)
    return out


_MESES_CO = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
             "noviembre", "diciembre")
_FECHA_RIGE_CO = re.compile(
    r"\b(?:rige|regir|a partir del?)\b[^.]{0,20}?\b(\d{1,2})\s*[oº°]?\.?\s+de\s+(" + "|".join(_MESES_CO) + r")\s+de\s+(\d{4})",
    re.IGNORECASE,
)
_ANIO_GRAVABLE_CO = re.compile(r"(?i)\ba partir del (?:año|per[íi]odo) gravable (?:de )?(\d{4})\b(?!-)")
_NOTA_CAMBIA_TEXTO_CO = re.compile(
    r"^\s*(?:Valores calculados en UVT por\b|Ajuste de (?:las cifras|salarios)[^.]{0,80}\bUVT por\b|(?:Art[íi]culo|Numeral|Literal|Inciso|Par[áa]grafo|Ordinal|Apartes?|Expresi[óo]n)\b.*?"
    r"(?:modificad|adicionad|sustituid|subrogad|corregid|derogad|suprimid|INEXEQUIBLE))",
    re.IGNORECASE | re.DOTALL,
)
_NOTA_ART_FUERA_CO = re.compile(
    r"^\s*(?:Art[íi]culo\s+(?:original\s+)?|(?=Derogado\s+por\b)|Seguro colectivo\s+(?=derogado como consecuencia))(derogado|suprimido|reubicado(?=\s+(?:como|en|al?)\b)|(?:declarado\s+)?INEXEQUIBLE)\b(?![^.]{0,80}\bsalvo\b)", re.IGNORECASE
)
# derogación de todo un título o capítulo, repetida por el compilador al abrir cada uno de sus artículos
# aviso al pie del título: la norma entera salió, aunque algún artículo no lo repita
_CODIGO_FUERA_CO = re.compile(
    r"(?i)NOTA DE VIGENCIA:(?:\s|<[^>]+>)*C(?:ó|&oacute;|o)digo derogado a partir del (\d{1,2}) de ([a-z]+) de (\d{4})")
_NOTA_UNIDAD_FUERA_CO = re.compile(
    r"^\s*(?:Libro|Parte|T[íi]tulo|Cap[íi]tulo|Secci[óo]n|C[óo]digo)(?:\s+[\w.]{1,8}?)?\.?\s+(der?ogad[oa]|INEXEQUIBLE)\b(?![^.]{0,80}\bsalvo\b)",
    re.IGNORECASE,
)
_NORMA_CITADA_CO = re.compile(r"\b(Ley|Decreto(?:[- ]Ley)?)\s+(\d+)\s+de\s+(\d{4})", re.IGNORECASE)


_SIN_TEXTO_CO = re.compile(
    r"(?i)^\s*(?:(Art[íi]culo\s+(?:subrogado|modificado)\s+por\b(?!.*nuevo texto))|(?:Ley|Decreto)\s+\d+\s+de\s+\d{4}\s+declarad[oa]\s+INEXEQUIBLE)")


def _fecha_rige_co(nota: str) -> date | None:
    m = _FECHA_RIGE_CO.search(nota)
    if not m:
        gravable = _ANIO_GRAVABLE_CO.search(nota)  # el año gravable es el calendario: rige desde el 1 de enero
        return date(int(gravable.group(1)), 1, 1) if gravable else None
    try:
        return date(int(m.group(3)), _MESES_CO.index(m.group(2).lower()) + 1, int(m.group(1)))
    except ValueError:
        return None


_PUBLICADA_CO = re.compile(
    r"\bpublicad[oa]s?\s+(?:en\s+)?(?:el\s+)?Diario\s+Oficial\b.{0,30}?\b(?:de|del)\s+(\d{1,2})\s*[oº°]?\.?\s+de\s+("
    + "|".join(_MESES_CO) + r")\s+(?:de|del)\s+(\d{4})", re.IGNORECASE)
_NORMA_MOD_CO = re.compile(
    r"\b(Acto Legislativo|Ley|Decreto(?:\s*-?\s*Ley|\s+Legislativo)?)\s+(?:extraordinario\s+)?(?:n[úu]mero\s+|No\.?\s*)?(\d+)(?:\s*(?:[ao]\b|[ºª°])\.?)?\s+(?:de\s+(?:\d{1,2} de \w+ de |\w+ \d{1,2} de )?|del\s+)(\d{4})", re.IGNORECASE)
_CAMBIO_CO = re.compile(
    r"^\s*\*?(?:Valores calculados en UVT por\b|Ajuste de (?:las cifras|salarios)[^.]{0,80}\bUVT por\b|(?:Art[íi]culo|Numeral|Literal|Inciso|Par[áa]grafo|Ordinal|Aparte|Texto(?=\s+(?:sustituid|adicionad|modificad|derogad|suprimid))|Expresi[óo]n|Ep[íi]grafe|T[íi]tulo|Cap[íi]tulo|Parte|Secci[óo]n|Libro|Vi[ñn]eta)e?s?\b[^'‘]*?"
    r"\b(?:modificad|adicionad|sustituid|subrogad|corregid|der?ogad|suprimid|reemplazad|reubicad)[oa]s?\b)", re.IGNORECASE)
_RIGE_PUBLICADA_CO = re.compile(r"(?i)\brige a partir de (?:su|la fecha de su) (?:publicaci[óo]n|promulgaci[óo]n)")


@lru_cache(maxsize=None)
def tabla_vigencias(pais: str) -> dict[tuple[str, int, int], dict[str, Any]]:
    """Cuándo empezó a regir cada norma modificatoria, con la frase que lo dice (``vigencias/<pais>/*.yaml``)."""
    datos: dict[str, dict[str, Any]] = {}
    for ruta in sorted((Path(__file__).parent / "vigencias" / pais).glob("*.yaml")):
        parte = yaml.safe_load(ruta.read_text(encoding="utf-8")) or {}
        if repetidas := datos.keys() & parte.keys():
            raise ValueError(f"{ruta.name} repite normas que ya están en otro archivo: {', '.join(sorted(repetidas))}.")
        datos |= parte
    if not datos:
        raise FileNotFoundError(f"No hay tablas de vigencia para «{pais}».")
    return {(t, int(n), int(a)): v for (t, n, a), v in ((k.split(), v) for k, v in datos.items())}


def articulo_en(numero: int | None, lista: str) -> bool:
    """¿Está el artículo en una lista como «1-22,35»?"""
    for parte in str(lista).split(","):
        a, _, b = parte.strip().partition("-")
        if numero is not None and int(a) <= numero <= int(b or a):
            return True
    return False


# la modificación que la Corte dejó sin efecto no cambió el texto
_CAIDA_CO = re.compile(r"INEXEQUIBLE\.?\s*$")


_DECRETADO_CO = re.compile(r"(?i),?\s*mientras dure el Estado de [^,]*?\d{4}\s*(?=,|\bpor\b)")


def _norma_mod_co(nota: str) -> re.Match | None:
    """La norma que hizo el cambio, y no la que declaró la emergencia durante la que rige."""
    previa = _DECRETADO_CO.search(nota)
    return _NORMA_MOD_CO.search(nota, previa.end()) if previa else _NORMA_MOD_CO.search(nota)


def _clave_norma_co(m: re.Match) -> tuple[str, int, int]:
    tipo = m.group(1).lower()
    return ("acto" if tipo.startswith("acto") else "ley" if tipo == "ley" else "decreto"), int(m.group(2)), int(m.group(3))


_ART_MOD_CO = re.compile(r"(?i)\b(?:por|seg[úu]n)\s+(?:del?\s+)?(?:el\s+)?art[íi]culo\s+(\d+)")
_RIGE_SIGUIENTE_CO = re.compile(r"(?i)\brige a partir del d[íi]a siguiente (?:a |de )?(?:su |la )?publicaci[óo]n")
_SENTENCIA_CO = re.compile(
    r"(?i)\bSentencia\s+(?:No\.?\s*)?([CSU]+-\d+[A-Z]?-?(?:\d{2,4})?(?:\s+de\s+\d{4})?)[^.]{0,40}?\b(?:de|del)\s+(\d{1,2})\s*[oº°]?\.?\s+de\s+("
    + "|".join(_MESES_CO) + r")\s+(?:de|del)\s+(\d{4})")


def _dia_co(d: str, mes: str, anio: str) -> date | None:
    try:
        return date(int(anio), _MESES_CO.index(mes.lower()) + 1, int(d))
    except ValueError:
        return None


def _sentencia_co(nota: str) -> tuple[date, str] | None:
    """Sentencia de inexequibilidad y su fecha. Rige desde el día siguiente (art. 45 de la Ley 270 de 1996)."""
    if "INEXEQUIBLE" not in nota or re.search(r"(?i)diferid|efectos? retroactiv|a partir del|hasta el", nota):
        return None
    # «declarado EXEQUIBLE mediante Sentencia C-029-18, salvo lo declarado INEXEQUIBLE en la C-285-16»: la que quitó texto es la otra
    if "INEXEQUIBLE" not in re.sub(r"(?<!IN)EXEQUIBLE[^|]*?\bsalvo\b[^|]*?\b(?:en|por|mediante) la (?:Sentencia )?C-\d[^|]*", "", nota):
        return None
    m = _SENTENCIA_CO.search(nota)
    dia = _dia_co(m.group(2), m.group(3), m.group(4)) if m else None
    return (dia, f"Sentencia {m.group(1).strip()}") if dia else None


def _rige_co(nota: str, tabla: dict) -> dict[str, Any] | None:
    """Desde cuándo rige el cambio que anuncia una nota: lo que ella diga, la tabla de vigencias o su publicación."""
    norma = _norma_mod_co(nota)
    if not norma:
        return None
    clave = _clave_norma_co(norma)
    nombre = {"acto": "Acto Legislativo", "ley": "Ley", "decreto": "Decreto"}[clave[0]]
    out: dict[str, Any] = {"clave": clave, "origen": f"{nombre} {clave[1]} de {clave[2]}", "fecha": None, "confirmada": False}
    dicha = _fecha_rige_co(nota)
    if dicha:
        return {**out, "fecha": dicha, "confirmada": True}
    regla = dict(tabla.get(clave) or {})
    if regla.get("sin_efecto"):
        return {**out, "sin_efecto": True}
    art = _ART_MOD_CO.search(nota)
    for lista, propia in (regla.get("articulos") or {}).items():
        if articulo_en(int(art.group(1)) if art else None, lista):
            regla = {"publicada": regla.get("publicada"), **propia}
            break
    f = _PUBLICADA_CO.search(nota)
    publicada = regla.get("publicada") or (_dia_co(f.group(1), f.group(2), f.group(3)) if f else None)
    if publicada and not clave[2] <= publicada.year <= clave[2] + 1:
        publicada = None  # el compilador también se equivoca: una norma de 2020 no se publicó en 2015
    if regla.get("rige"):
        nota_fecha = f"«{regla['cita']}» ({out['origen']}). Fecha calculada: {regla['computo']}." if regla.get("computo") else None
        return {**out, "fecha": regla["rige"], "confirmada": True, "nota": nota_fecha}
    if publicada and not regla.get("cita"):
        if _RIGE_SIGUIENTE_CO.search(nota):
            return {**out, "fecha": publicada + timedelta(days=1), "confirmada": True}
        if _RIGE_PUBLICADA_CO.search(nota):
            return {**out, "fecha": publicada, "confirmada": True}
    return {**out, "fecha": publicada, "nota": regla.get("nota")}


def _fechar_co(notas: list[str], tabla: dict, fuera: bool = False) -> dict[str, Any]:
    """El cambio más reciente que anuncian las notas; nada si otro sin fecha pudo ser posterior."""
    fechados: dict[tuple, dict[str, Any]] = {}
    sin_fecha: list[tuple] = []
    for n in notas:
        if not (_CAMBIO_CO.match(n) or (fuera and _NOTA_ART_FUERA_CO.match(n))) or re.search(r"INEXEQUIBLE(?!.{0,80}\bsalvo\b)", n):
            continue
        if re.search(r"(?i)\bcondicional(?:mente)?\b[^.]{0,30}\bexequible|\bexequible[^.]{0,30}\bcondiciona", n) and not _NORMA_MOD_CO.search(n):
            continue  # la Corte dijo cómo leer el texto, no lo cambió
        if "derogado como consecuencia" in n:
            continue  # la Corte dijo que una regulación posterior lo derogó, no desde qué día
        if not fuera and (_NOTA_ART_FUERA_CO.match(n) or _NOTA_UNIDAD_FUERA_CO.match(n)):
            continue  # derogar el artículo entero no cambia su texto
        r = _rige_co(n, tabla)
        if r and r.get("sin_efecto"):
            continue  # la Corte dejó sin efecto la norma que hizo el cambio
        if not r:  # «artículo 1o. de la Ley 6a. del 13 de enero de 1981»: no se sabe qué día rige, pero sí que no es posterior a ese año
            sin_fecha.append(("", 0, max((int(x) for x in re.findall(r"\b(?:1[89]|20)\d\d\b", n)), default=9999)))
        elif not r["fecha"]:
            sin_fecha.append(r["clave"])
        else:
            previo = fechados.get(r["clave"])
            if not previo or (r["confirmada"], r["fecha"]) > (previo["confirmada"], previo["fecha"]):
                fechados[r["clave"]] = r
    if not fechados:
        return {}
    ultimo = max(fechados.values(), key=lambda r: (r["fecha"], r["clave"][2], r["clave"][1]))
    if any(c not in fechados and c[2] >= ultimo["fecha"].year for c in sin_fecha):
        return {}
    return ultimo


def _sigue_el_articulo(lineas: list[str], desde: int) -> bool:
    """¿Lo que viene después de un párrafo centrado es texto del mismo artículo, y no otro artículo, rótulo o firma?"""
    for ln in lineas[desde:]:
        if ln.startswith(_VIGENCIA) or not ln.strip(_CENTRADO + " "):
            continue
        limpio = ln.replace(_ANCLADO, "").strip()
        if limpio.startswith(_CENTRADO):
            if _FIRMA_CO.match(limpio.strip(_CENTRADO)):
                return False
            continue
        return not (_ANCLADO in ln or _HEAD_SENADO.match(limpio) or _ESTR_SENADO_RE.match(limpio) or _ETIQUETAS_SENADO.match(limpio) or _FIRMA_CO.match(limpio))
    return False


_CITA_CO = re.compile(r"(?i)\b(?:quedar[áa]n? as[íi]|siguiente tenor)\s*:\s*$")


def _estado_fuera_co(palabra: str) -> str:
    p = palabra.upper()
    return "INCONSTITUCIONAL" if "INEXEQUIBLE" in p else "SUSTITUIDO" if p.startswith("REUBICAD") else "DEROGADO"


def _hecho_co(nota: str, tabla: dict | None = None) -> str:
    """El hecho que cuenta la nota (qué cambió, qué norma o sentencia y cuándo se publicó), sin el comentario del editor."""
    m = _norma_mod_co(nota) if not re.search(r"(?i)\bSentencia\b", nota[:200]) else None
    if m:
        f = _PUBLICADA_CO.search(nota)
        no = re.search(r"Diario Oficial No\.? ?([\d.]+\d)", nota) if f else None
        propia = (tabla or {}).get(_clave_norma_co(m))
        if propia:
            d = propia["publicada"]
            return nota[: m.end()] + f" ({'Diario Oficial ' + propia['diario'] + ', ' if propia.get('diario') else ''}{d.day} de {_MESES_CO[d.month - 1]} de {d.year})"
        cola = f" (Diario Oficial {no.group(1) + ' de ' if no else ''}{int(f.group(1))} de {f.group(2).lower()} de {f.group(3)})" if f else ""
        rige = _FECHA_RIGE_CO.search(nota, m.end())
        return nota[: m.end()] + cola + (f". {rige.group(0)[:1].upper()}{rige.group(0)[1:]}" if rige else "")
    m = _SENTENCIA_CO.search(nota)
    return nota[: m.end()] if m else nota[:200]


# doctrina y actos relacionados que el compilador lista al final de un artículo, sin pestaña
_REFERENCIA_CO = re.compile(
    r"(?:(?:Concepto|Directiva|Circular|Resoluci[óo]n) [A-ZÁÉÍÓÚÑ]{3,}(?: [A-ZÁÉÍÓÚÑ]+)* (?:\d{4}[A-Z]{2})?\d+ de \d{4}(?: - .*)?|\d{4}:"
    r"|Resoluci[óo]n \d+ de \d{4}(?:,| -) [Pp]or (?:medio de )?la cual .*|- Consejo de Estado\b.*\bConcepto No\..*)")
# la entidad que encabeza esa lista: solo se quita si debajo ya se quitó una referencia
_ENTIDAD_CO = re.compile(r"Secretaría Distrital de [A-ZÁÉÍÓÚÑ]\w+")


def _sin_referencias_finales(texto: str) -> str:
    lineas = texto.rstrip().split("\n")
    corte = len(lineas)
    while corte and (not lineas[corte - 1] or _REFERENCIA_CO.fullmatch(lineas[corte - 1].strip())
                     or corte < len(lineas) and _ENTIDAD_CO.fullmatch(lineas[corte - 1].strip())):
        corte -= 1
    return "\n".join(lineas[:corte]).rstrip()


def _procesar_articulo_co(
    bruto: str, notas_extra: list[str], vigencia: list[str] | None = None, tabla: dict | None = None
) -> dict[str, Any]:
    """Separa las notas del compilador del texto y deduce estado y fechas solo de lo que ellas dicen."""
    tabla = tabla_vigencias("co") if tabla is None else tabla
    bruto, retirados = _retirar_tachado_co(bruto.strip())
    # «<Superintendencia Financiera><1>»: nombre que el compilador pone en lugar del que una norma cambió
    bruto = re.sub(r"<([^<>]{3,120})>\s*<\d{1,2}>", r"\1", bruto).strip()
    # «<*en situación de discapacidad>»: lo que la Corte puso en lugar de lo tachado es texto; la nota «<*Texto corregido…>», no
    bruto = re.sub(r"<\*(?!Texto |Ver )([^<>*]{3,120})>", r"\1", bruto)
    bruto = re.sub(r"<sic\b,?(?![^<>]*>)", "", bruto)
    # «queda adicionado entre <>»: los ángulos vacíos son parte de la nota
    bruto = re.sub(r"<([^\S\n]*)>", "‹\\1›", bruto)
    bruto = re.sub(r"<\*+[^\S\n]*(?=Ver )", "<", bruto)  # «<** Ver Notas del Editor>»
    bruto = re.sub(r"(?m)^(<(?:Inciso|Numeral|Literal|Par[áa]grafo|Art[íi]culo) [^<>\n]*\bde \d{4}\.)$", r"\1>", bruto)
    bruto = re.sub(r"(<Fuente original compilada:[^<>\n]{0,60}?Art\. ?\d+[oº°]?\.?)(?= [A-ZÁÉÍÓÚÑ][a-z]* )(?![^<\n]*>)", r"\1>", bruto)
    bruto = re.sub(r"[^\S\n]?<\d{3}(?:-\d)?(?:[^\S\n]*[Cc]\.?[Ss]\.?[Tt]\.?)?>", "", bruto)  # «el artículo 20 <161>»: número que añade el editor
    fallos = [n[1:] for n in vigencia or [] if n.startswith(_FALLO)]
    vigencia = [n for n in vigencia or [] if not n.startswith(_FALLO)]
    notas = list(notas_extra)
    posiciones: list[tuple[str, int]] = [(n, 0) for n in notas_extra]
    for m in _NOTA_CO.finditer(bruto):
        antes = _NOTA_CO.sub("", bruto[: m.start()])
        nota = re.sub(r"\s+", " ", m.group(0)[1:-1]).strip()
        # «Fuente original compilada: … Modificado por…» cuenta la historia de la norma compilada, no la de este artículo
        if len(nota) >= 3 and not re.match(r"(?i)Fuente original compilada", nota):
            # «Ajuste… en términos de UVT por el artículo 51 de la Ley 1111 de 2006 (…). Artículo modificado por…»: son dos notas
            for una in re.split(r"(?<=[.)])\s+(?=(?:Art[íi]culo|Numeral|Inciso|Par[áa]grafo|Literal) (?:modificad|adicionad|subrogad))", nota) if nota.startswith("Ajuste de") else [nota]:
                notas.append(una)
                posiciones.append((una, len(re.sub(r"\W", "", antes))))

    # «Nota Aclaratoria / Artículo corregido según Aclaración de la Secretaría General de la Asamblea Nacional Constituyente…»
    bruto = re.sub(r"(?m)^[^\S\n]*Nota Aclaratoria[^\S\n]*(?:\n[^\S\n]*|\n.*(?:Asamblea Nacional Constituyente|Gaceta (?:Constitucional )?No\.).*)*$", "", bruto)
    # el punto o los dos puntos que quedan sueltos al quitar la nota que abría la línea
    texto = re.sub(r"(?m)^(?:[^\S\n]*" + _NOTA_CO.pattern + r")+[^\S\n]*[.:](?!\.)", "", bruto)
    for _ in range(3):
        texto = _NOTA_CO.sub(" ", texto)
    texto = re.sub(r"<\*+>", " ", texto)
    texto = re.sub(r"^[^<>\n]{0,80}El nuevo texto es el siguiente:>\s*", "", texto)
    texto = re.sub(r"(?m)^[^\S\n]*El nuevo texto es el siguiente:>[^\S\n]*", "", texto)  # tras un inciso, con el «<» perdido
    texto = re.sub(r"\[\s*([^\[\]]+?)\s*\]\s*(?:\d+(?:\s*(?:y|,)\s*\d+)*\b)?", r"\1 ", texto)
    texto = re.sub(r"(?<=[a-záéíóúñ])\*\d{1,2}(?=[\s,.;:)])", "", texto)  # «corporaciones de ahorro y vivienda*1»: llamada del compilador
    # «el carácter real* de la acción» remite a una nota del editor; si la norma trae su propia nota («*…»), se queda
    if not re.search(r"(?m)^\*", texto):
        texto = re.sub(r"(?:(?<=[A-Za-zÁÉÍÓÚÑáéíóúñ0-9.,%)\"”-])(?<!/\w)|(?<=[a-záéíóúñ])[ \t])\*{1,2}(?=[\s,.;:)]|$)(?![ \t]*[(\d])", "", texto)
    texto = re.sub(r"[ \t]+([,.;:])(?!\.)", r"\1", texto)
    texto = re.sub(r",(?:\s?,)+", ",", texto)  # «según las leyes, <S>…</S>, y los menores»
    texto = re.sub(r"[ \t]+", " ", texto)
    texto = re.sub(r"(?m)^ | $", "", texto)
    texto = re.sub(r"(?m)^[.:;\-]$", "", texto)
    texto = re.sub(r"\n\s*\n+", "\n\n", texto).strip()
    texto = _sin_referencias_finales(re.sub(r"^\.(?!\.)\s*", "", texto))

    estado, hasta = "VIGENTE", None
    for nota, previo in posiciones:
        m = _NOTA_ART_FUERA_CO.match(nota) or _NOTA_UNIDAD_FUERA_CO.match(nota)
        # la derogación del código entero vale aunque la nota venga después de un subepígrafe («REMATE.»)
        if not m or (previo and re.search(r"\w", texto) and not re.match(r"\s*C[óo]digo\b", nota)):
            continue
        fecha = _fecha_rige_co(nota)
        if fecha:
            hasta = fecha - timedelta(days=1)
        if not fecha or fecha <= date.today():
            estado = _estado_fuera_co(m.group(1))
        break

    # a veces solo la pestaña de vigencia dice que el artículo salió
    if estado == "VIGENTE":
        for nota in vigencia:
            m = _NOTA_ART_FUERA_CO.match(nota)
            # «derogado por … INEXEQUIBLE»: la norma que lo derogaba cayó y el artículo sigue
            if not m or ("INEXEQUIBLE" not in m.group(1).upper() and "INEXEQUIBLE" in nota):
                continue
            salida, por = _PUBLICADA_CO.search(nota), _NORMA_MOD_CO.search(nota)
            # «derogado por el artículo 698 del C.P.C.»: el código es de 1970, y una ley de 1976 volvió a crear el artículo
            anio = int(salida.group(3)) if salida else int(por.group(3)) if por else 1970 if re.search(r"\bC\.\s?P\.\s?C\.", nota) else 9999
            if any(_CAMBIO_CO.match(n) and re.match(r"(?i)\s*art[íi]culo\s+(modificad|adicionad|sustituid|subrogad)", n)
                   and (f := _PUBLICADA_CO.search(n) or _NORMA_MOD_CO.search(n)) and int(f.group(3)) > anio for n in vigencia):
                continue
            fecha = _fecha_rige_co(nota)
            if fecha:
                hasta = fecha - timedelta(days=1)
            estado = _estado_fuera_co(m.group(1))
            break

    # solo queda la nota: el artículo fue reemplazado o salió, y la fuente no muestra ningún texto
    if estado == "VIGENTE" and not re.search(r"\w", texto):
        for nota in notas:
            if m := _SIN_TEXTO_CO.match(nota):
                estado = "SUSTITUIDO" if m[1] else "INCONSTITUCIONAL"
                break

    cambios = [n for n in notas if _NOTA_CAMBIA_TEXTO_CO.match(n) and not _NOTA_ART_FUERA_CO.match(n)
               and not _NOTA_UNIDAD_FUERA_CO.match(n)]
    modificado = bool(cambios) or any(
        re.search(r"modificad|adicionad|sustituid|subrogad", n, re.IGNORECASE) and not _NOTA_UNIDAD_FUERA_CO.match(n)
        and not _NOTA_ART_FUERA_CO.match(n) and not _CAIDA_CO.search(n) for n in notas
    )
    # lo que la fuente muestra tachado salió del texto: se deja dicho qué y por qué
    dicho: list[str] = []
    causa: list[str] = []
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

    todas = list(dict.fromkeys(vigencia + notas))
    cambio = _fechar_co(todas, tabla)
    if retirados and estado == "VIGENTE":
        # la sentencia que quitó una parte del texto da origen a la versión que queda
        caidas = [x for n in fallos + todas if re.search(r"(?i)tachad|aparte|expresi|parcial|inciso|numeral|literal|par[áa]grafo", n)
                  and (x := _sentencia_co(n))]
        if caidas:
            dia, sentencia = max(caidas)
            if not cambio or dia >= cambio["fecha"]:
                hay_otro = any(_CAMBIO_CO.match(n) and "INEXEQUIBLE" not in n for n in todas)
                cambio = {"fecha": dia + timedelta(days=1), "origen": sentencia, "confirmada": bool(cambio) or not hay_otro,
                          "nota": f"{sentencia}, del {dia.day} de {_MESES_CO[dia.month - 1]} de {dia.year}: el texto rige sin lo que "
                                  "ella declaró inexequible desde el día siguiente (artículo 45 de la Ley 270 de 1996)."}
    futura = cambio if cambio and cambio["fecha"] > date.today() else None
    if futura:
        cambio = {}
    if estado != "VIGENTE" and hasta is None:
        salidas = [n for n in fallos + todas if _NOTA_ART_FUERA_CO.match(n) or _NOTA_UNIDAD_FUERA_CO.match(n)]
        if estado == "INCONSTITUCIONAL":
            caidas = [x for n in salidas if (x := _sentencia_co(n))]
            hasta = min(caidas)[0] if caidas else None
        else:
            fin = _fechar_co(salidas, tabla, fuera=True)
            if fin and fin["confirmada"]:
                hasta = fin["fecha"] - timedelta(days=1)
                if hasta >= date.today():
                    estado = "VIGENTE" if re.search(r"\w", texto) else estado
    if cambio and hasta and cambio["fecha"] > hasta:
        cambio = {}  # «numeral derogado por…» de la misma ley que derogó el artículo: no introdujo ningún texto
    modificado = modificado or any(
        _CAMBIO_CO.match(n) and not _NOTA_ART_FUERA_CO.match(n) and not _NOTA_UNIDAD_FUERA_CO.match(n)
        and not _CAIDA_CO.search(n) and not (_rige_co(n, tabla) or {}).get("sin_efecto") for n in vigencia
    )
    return {
        "retirados": retirados,
        "fecha_confirmada": bool(cambio and cambio["confirmada"]),
        "nota_fecha": cambio.get("nota") if cambio else None,
        "reforma_futura": futura,
        "texto": texto,
        "notas": dicho + list(dict.fromkeys(_hecho_co(n, tabla) for n in todas if (n in notas or _CAMBIO_CO.match(n))
                                             and not re.fullmatch(r"\W*(?:sic|\d+[A-Z]?|\d+(?:\s*,\s*\d+)+)?\W*", n))),
        "sin_causa": bool(retirados) and not causa,
        "estado": estado,
        "modificado": modificado,
        "vigente_desde": cambio["fecha"] if cambio else None,
        "vigente_hasta": hasta,
        "introducida_por": cambio["origen"] if cambio else None,
    }


# una frase en mayúsculas con verbo («SE ESTABLECERÁN…») es texto del artículo, no epígrafe
_ORACION_CO = re.compile(r"\b(?:SE [A-ZÁÉÍÓÚÑ]+(?:ÁN|Á)|SERÁN?|DEBERÁN?|PODRÁN?|TENDRÁN?)(?![A-ZÁÉÍÓÚÑ])")


def _titulo_senado(resto: str) -> tuple[str, str]:
    """Epígrafe entre «<…>» (Código de Comercio) o en mayúsculas al inicio del encabezado."""
    m = re.match(r"^<?([^<>a-záéíóúñü]{3,300})>\s*\.?\s*(.*)$", resto)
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


def _rangos_de_estructura(lineas: list[str], cabecera: re.Pattern[str]) -> dict[str, int]:
    """Qué nivel contiene a cuál en este documento.

    No hay un orden único: el Código de Comercio divide el Libro en Partes y el Decreto 2555 la Parte en Libros.
    Lo dicen los rótulos seguidos, sin artículos entre ellos («LIBRO QUINTO» / «PRIMERA PARTE»).
    """
    orden = sorted(_ESTR_SENADO_RANK, key=_ESTR_SENADO_RANK.__getitem__)
    encima: dict[tuple[str, str], int] = {}
    vistos: list[str] = []
    previo = None
    for ln in lineas:
        ln = ln.lstrip(_CENTRADO).replace(_ANCLADO, "").strip()
        if not ln or ln.startswith(_VIGENCIA):
            continue
        if cabecera.match(ln):
            previo = None
        elif len(ln) <= 180 and (m := _ESTR_SENADO_RE.match(ln)):
            nivel = _sin_tildes(m.group("nivel")).lower()
            if previo and previo != nivel:
                encima[previo, nivel] = encima.get((previo, nivel), 0) + 1
            previo = nivel
            vistos.append(nivel)
    # sin rótulos seguidos, entre Libro y Parte manda el que aparece primero
    if "libro" in vistos and "parte" in vistos and ("parte", "libro") not in encima and vistos.index("libro") < vistos.index("parte"):
        encima["libro", "parte"] = 1
    for _ in orden:
        for a in list(orden):
            for b in list(orden):
                if orden.index(a) < orden.index(b) and encima.get((b, a), 0) > encima.get((a, b), 0):
                    orden.remove(b)
                    orden.insert(orden.index(a), b)
    return {n: i for i, n in enumerate(orden)}


def segmentar_senado_co(
    raw_html: str | list[str],
    art_desde: int | None = None,
    art_hasta: int | None = None,
    pestanas: list[dict[int, list[str]]] | None = None,
    tabla: dict | None = None,
) -> list[dict[str, Any]]:
    """Ley/decreto colombiano desde secretariasenado.gov.co (texto vigente con anotaciones del editor).

    Las normas largas vienen paginadas (``…_pr001.html``): pasar la lista de páginas en orden.
    Extrae además ``ruta_estructural`` (PARTE/LIBRO/SECCIÓN/TÍTULO/CAPÍTULO) y ``orden_documento``.
    Si ``art_desde`` o ``art_hasta`` se especifican, filtra por número entero inicial del artículo.
    """
    paginas = [raw_html] if isinstance(raw_html, str) else raw_html
    # «ARTÍCULO NUEVO <209-BIS>.»: el número que le puso el editor a un artículo que la ley dejó sin él
    paginas = [re.sub(r"(ART(?:&Iacute;|[ÍI])CULO)\s+NUEVO\s+(?:&lt;|<)(\d[\w-]*)(?:&gt;|>)", r"\1 \2", pg) for pg in paginas]
    paginas = [re.sub(r'(name="(\d+)-SIC">ART(?:&Iacute;|[ÍI])CULO\s+\2\.?)((?:</?\w[^>]*>|\s)*)(?:&lt;|<)SIC(?:&gt;|>)', r"\1\3", pg) for pg in paginas]
    # ``pestanas``: ``notas_vigencia_senado`` del js de cada página, en el mismo orden
    lineas = [ln for i, pg in enumerate(paginas) for ln in _lineas_senado(pg, pestanas[i] if pestanas else None)]
    arts: list[dict[str, Any]] = []
    actual: dict[str, Any] | None = None
    stack: list[dict[str, str]] = []
    rangos = _rangos_de_estructura(lineas, _HEAD_SENADO)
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
        if m_estr and actual and not anclado and not centrado and not _HEAD_SENADO.match(ln):
            # «quedará así:» y lo que sigue sin centrar («Parte Séptima», «Capítulo I.») es texto citado
            antes = next((x for x in reversed(actual["lineas"]) if x), actual["epigrafe"])
            if actual.get("cita") or _CITA_CO.search(antes):
                actual["cita"] = True
                actual["lineas"].append(ln)
                continue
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
            rank = rangos.get(nivel, 99)
            stack = [x for x in stack if rangos.get(x["nivel"], 99) < rank]
            stack.append({"nivel": nivel, "id": eid, "rotulo": rotulo or f"{nivel.capitalize()} {eid.upper()}"})
            tras_rotulo = True
            continue
        m = _HEAD_SENADO.match(ln)
        # tras «quedará así:», un encabezado sin ancla es el artículo citado: es texto del que lo modifica
        if m and actual and not anclado:
            antes = next((x for x in reversed(actual["lineas"]) if x), actual["epigrafe"])
            if actual.get("cita") or _CITA_CO.search(antes):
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
            elif re.search(r"\w[^=]*=[^=]*\w", ln.strip(_CENTRADO)) and not re.match(r"\W*<", ln):
                actual["lineas"].append(ln.strip(_CENTRADO).strip())  # una fórmula va centrada y es texto del artículo
            elif not tras_rotulo and _sigue_el_articulo(lineas, i + 1) and not re.match(r"\W*<", ln):
                actual["lineas"].append(ln.strip(_CENTRADO).strip())  # el título de una tabla o de un aparte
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
    veces = Counter(slug_numero(a["numero"]) for a in arts if a["anclado"])
    for a in arts:
        if not a["anclado"] and slug_numero(a["numero"]) in anclados:
            continue
        # «ARTÍCULO 192. ARTÍCULO INEXEQUIBLE.» y después «ARTÍCULO 192 <SIC>», que es el que rige
        if veces[slug_numero(a["numero"])] > 1 and re.fullmatch(r"(?i)\W*art[íi]culo\s+inexequible\W*", " ".join([a["titulo"], *a["lineas"]])):
            veces[slug_numero(a["numero"])] -= 1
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
        extra = (a["vigencia"], tabla)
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
        if "Ñ" in a["numero"] and slug in vistos:  # «38-N» y «38-Ñ»
            slug = f"{slug}-p2"
        if slug in vistos or (not p["texto"] and p["estado"] == "VIGENTE"):
            continue
        vistos.add(slug)
        orden += 1
        out.append(
            {
                "numero": a["numero"],
                "slug": slug,
                "titulo": re.sub(r" {2,}", " ", re.sub(r"(?<=\w)\*{1,2}(?=\s|$)", "", _retirar_tachado_co(a["titulo"])[0])).strip().lstrip("(").strip(),
                **p,
                "ruta_estructural": a.get("ruta_estructural") or [],
                "orden_documento": orden,
            }
        )
    if m := _CODIGO_FUERA_CO.search(paginas[0]):
        salida = date(int(m[3]), _MESES_CO.index(m[2].lower()) + 1, int(m[1]))
        if salida <= date.today():
            for a in out:
                if a["estado"] == "VIGENTE":
                    a["estado"], a["vigente_hasta"] = "DEROGADO", salida - timedelta(days=1)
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
    rangos = _rangos_de_estructura(lineas, _HEAD_COMPILACION_CO)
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
            rank = rangos.get(nivel, 99)
            stack = [x for x in stack if rangos.get(x["nivel"], 99) < rank]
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
