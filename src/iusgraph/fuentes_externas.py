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
from pathlib import Path
from typing import Any

from .consolidacion import _sin_tildes, slug_numero

_ETIQUETAS_SENADO = re.compile(
    r"^(?:Jurisprudencia Vigencia|Notas de Vigencia|Legislaci[óo]n Anterior|Concordancias|Notas del Editor|"
    r"Doctrina Concordante|Jurisprudencia Concordante|Notas de Vigencia Legislaci[óo]n Anterior)\s*$",
    re.IGNORECASE,
)
_HEAD_SENADO = re.compile(r"^ART[IÍ]CULO\s+(\d+(?:-[A-Z0-9]+|[A-Z])?)\s*[oº°]?\s*\.\s*(.*)$")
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


def _html_a_lineas(raw: str) -> list[str]:
    t = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", raw)
    t = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</h\d>|</li>|</tr>", "\n", t)
    t = re.sub(r"<[^>]+>", " ", t)
    t = _html.unescape(t).replace(" ", " ")
    return [re.sub(r"[ \t]+", " ", ln).strip() for ln in t.splitlines()]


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
) -> list[dict[str, Any]]:
    """Ley/decreto colombiano desde secretariasenado.gov.co (texto vigente con anotaciones del editor).

    Las normas largas vienen paginadas (``…_pr001.html``): pasar la lista de páginas en orden.
    Extrae además ``ruta_estructural`` (PARTE/LIBRO/SECCIÓN/TÍTULO/CAPÍTULO) y ``orden_documento``.
    Si ``art_desde`` o ``art_hasta`` se especifican, filtra por número entero inicial del artículo.
    """
    paginas = [raw_html] if isinstance(raw_html, str) else raw_html
    lineas = [ln for pg in paginas for ln in _html_a_lineas(pg)]
    arts: list[dict[str, Any]] = []
    actual: dict[str, Any] | None = None
    stack: list[dict[str, str]] = []
    skip_next_idx: set[int] = set()
    for i, ln in enumerate(lineas):
        if i in skip_next_idx:
            continue
        if not ln:
            if actual and actual["lineas"] and actual["lineas"][-1] != "":
                actual["lineas"].append("")
            continue
        m_estr = _ESTR_SENADO_RE.match(ln) if len(ln) <= 180 else None
        if m_estr and not _HEAD_SENADO.match(ln):
            nivel = _sin_tildes(m_estr.group("nivel")).lower()
            eid = slug_numero(m_estr.group("id"))
            rotulo = (m_estr.group("rotulo") or "").strip().strip(".-–— ")
            if not rotulo:
                for k in range(i + 1, min(i + 4, len(lineas))):
                    nxt = lineas[k].strip()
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
                    break
            rank = _ESTR_SENADO_RANK.get(nivel, 99)
            stack = [x for x in stack if _ESTR_SENADO_RANK.get(x["nivel"], 99) < rank]
            stack.append({"nivel": nivel, "id": eid, "rotulo": rotulo or f"{nivel.capitalize()} {eid.upper()}"})
            continue
        m = _HEAD_SENADO.match(ln)
        if m:
            if actual:
                arts.append(actual)
            titulo, resto = _titulo_mayusculas(m.group(2))
            actual = {
                "numero": m.group(1),
                "titulo": titulo,
                "lineas": [resto] if resto else [],
                "ruta_estructural": [dict(x) for x in stack],
            }
            continue
        if actual is None:
            continue
        if _ETIQUETAS_SENADO.match(ln):
            continue
        if re.search(r"Avance Jur[íi]dico|Casa Editorial|ISSN\b|617-0729|normas de uso de la informaci", ln):
            if actual:
                arts.append(actual)
            actual = None
            continue
        if re.match(r"^(?:EL PRESIDENTE|Dada en|Publ[íi]quese|El Presidente del)", ln):
            arts.append(actual)
            actual = None
            continue
        actual["lineas"].append(ln)
    if actual:
        arts.append(actual)

    out: list[dict[str, Any]] = []
    vistos: set[str] = set()
    orden = 0
    for a in arts:
        num_int = _numero_entero_inicial(a["numero"])
        if art_desde is not None and (num_int is None or num_int < art_desde):
            continue
        if art_hasta is not None and (num_int is None or num_int > art_hasta):
            continue
        texto = "\n".join(a["lineas"]).strip()
        notas = [n.strip() for n in re.findall(r"<([^<>]{3,600})>", texto)]
        derogado = any(re.match(r"^(?:Art[íi]culo|Inciso)?\s*derogad", n, re.IGNORECASE) and "rt" in n[:3] for n in notas) or any(
            re.match(r"^Art[íi]culo derogado", n, re.IGNORECASE) for n in notas
        )
        modificado = any(re.search(r"modificad|adicionad|sustituid", n, re.IGNORECASE) for n in notas)
        texto = re.sub(r"<[^<>]{3,600}>", " ", texto)
        texto = re.sub(r"\[\s*([^\[\]]+?)\s*\]\s*(?:\d+(?:\s*(?:y|,)\s*\d+)*\b)?", r"\1 ", texto)
        texto = re.sub(r" +([,.;:])", r"\1", texto)
        texto = re.sub(r"[ \t]+", " ", texto)
        texto = re.sub(r"\n\s*\n+", "\n\n", texto).strip()
        slug = slug_numero(a["numero"])
        if slug in vistos or not texto:
            continue
        vistos.add(slug)
        orden += 1
        out.append(
            {
                "numero": a["numero"],
                "slug": slug,
                "titulo": a["titulo"],
                "texto": texto,
                "estado": "DEROGADO" if derogado else "VIGENTE",
                "modificado": modificado,
                "notas": notas,
                "ruta_estructural": a.get("ruta_estructural") or [],
                "orden_documento": orden,
            }
        )
    return out


_HEAD_COMPILACION_CO = re.compile(
    r"^ART[IÍ]CULO\s+(\d+(?:\.\d+)+(?:-[A-Z0-9]+)?|\d+(?:-[A-Z0-9]+|[A-Z])?)\s*[oº°]?\s*(?:\.\s*|\s+)(.*)$",
    re.IGNORECASE,
)
_NOTA_PAREN_CO = re.compile(
    r"^\(\s*(?:Art[íi]culo|Inciso|Par[áa]grafo|Numeral|Literal|Libro|T[íi]tulo|Cap[íi]tulo|Secci[óo]n|Decreto|Ley|Sustituye)?[^()]{0,60}"
    r"(?:adicionad|modificad|sustituid|sustituye|derogad|subrogad|corregid|compilad|reglamentad|declarad|Decreto\s+\d+|Ley\s+\d+)[^()]{0,350}\)?\s*$",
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
            if re.match(r"^(?:de\s+la\s+|del\s+|y\s+el\s+|al\s+|a\s+que\s+se\s+refiere)", resto_cand, re.I):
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
        texto = "\n".join(a["lineas"]).strip()
        notas = list(a.get("notas_extra") or [])
        notas.extend(n.strip() for n in re.findall(r"<([^<>]{3,600})>", texto))
        derogado = any(
            re.match(r"^(?:Art[íi]culo)?\s*derogad", n, re.IGNORECASE) and not re.search(r"inciso|par[áa]grafo|numeral|literal", n[:25], re.I)
            for n in notas
        )
        modificado = any(re.search(r"modificad|adicionad|sustituid|subrogad", n, re.IGNORECASE) for n in notas)
        texto = re.sub(r"<[^<>]{3,600}>", " ", texto)
        texto = re.sub(r"\[\s*([^\[\]]+?)\s*\]\s*(?:\d+(?:\s*(?:y|,)\s*\d+)*\b)?", r"\1 ", texto)
        texto = re.sub(r" +([,.;:])", r"\1", texto)
        texto = re.sub(r"[ \t]+", " ", texto)
        texto = re.sub(r"\n\s*\n+", "\n\n", texto).strip()
        slug = slug_numero(a["numero"])
        if slug in vistos or not texto:
            continue
        vistos.add(slug)
        orden += 1
        out.append(
            {
                "numero": a["numero"],
                "slug": slug,
                "titulo": a["titulo"],
                "texto": texto,
                "estado": "DEROGADO" if derogado else "VIGENTE",
                "modificado": modificado,
                "notas": notas,
                "ruta_estructural": a.get("ruta_estructural") or [],
                "orden_documento": orden,
            }
        )
    return out


_HEAD_ORDINAL = re.compile(
    r"^(PRIMERA|SEGUNDA|TERCERA|CUARTA|QUINTA|SEXTA|S[EÉ]PTIMA|SETIMA|OCTAVA|NOVENA|D[EÉ]CIMA)\s*\.?\s*[-–—]\s*(.*)$"
)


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
    for ln in lineas:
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
        derogado = bool(re.match(r"^Derogad[oa]\.?$", texto_a, re.IGNORECASE))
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
