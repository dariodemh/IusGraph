"""Reescribe las normas de Colombia, Chile, España y la Unión Europea a partir de copias guardadas de la fuente oficial, sin usar la red.

``fuentes/<país>.yaml`` dice de dónde sale cada norma y, si la fuente no lo dice por sí sola, desde cuándo rige, con la frase que lo prueba.
``descargar`` guarda las páginas; ``regenerar`` las lee y escribe un archivo por artículo. Si la frase de vigencia
ya no está en la fuente, la norma no se escribe: hay que volver a leerla.
"""

from __future__ import annotations

import html
import json
import re
import unicodedata
import time
import urllib.error
import urllib.request
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import yaml

from .consolidacion import sin_cierre_suelto, slug_numero, tilde_ion
from .conectores import boe, eurlex
from .conectores.base import iso, leer_xml, limpiar
from .fuentes_externas import SENADO_BASE_URL, articulo_en, pestanas_senado_co, segmentar_senado_co

_Dumper = getattr(yaml, "CSafeDumper", yaml.SafeDumper)  # el de C es unas diez veces más rápido
_AGENTE = {"User-Agent": "Mozilla/5.0 (IusGraph; +https://github.com/dariodemh/IusGraph)"}


ARCHIVOS = {"colombia": "co", "chile": "cl", "espana": "es", "union_europea": "ue"}  # fuentes/<archivo>.yaml → código del país


def cargar(ruta: Path) -> dict[str, dict[str, Any]]:
    return yaml.safe_load(ruta.read_text(encoding="utf-8")) or {}


def direccion(cfg: dict[str, Any]) -> str:
    if "id_bcn" in cfg:
        return f"https://www.bcn.cl/leychile/navegar?idNorma={cfg['id_bcn']}"
    if "id_boe" in cfg:
        return f"https://www.boe.es/buscar/act.php?id={cfg['id_boe']}"
    if "celex" in cfg:
        return f"https://eur-lex.europa.eu/legal-content/ES/ALL/?uri=CELEX:{cfg['celex']}"
    p = cfg["paginas"]
    return p if p.startswith("http") else f"{SENADO_BASE_URL}{p}.html"


def _bajar(url: str, destino: Path, pausa: float, **cabeceras: str) -> bool:
    if destino.exists():
        return True
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=_AGENTE | cabeceras), timeout=60) as r:
            datos = r.read()
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return False
        raise
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_bytes(datos)
    time.sleep(pausa)
    return True


def copias(cfg: dict[str, Any], carpeta: Path) -> list[Path]:
    """Páginas guardadas de la norma, en orden."""
    url = direccion(cfg)
    primera = carpeta / url.rsplit("/", 1)[1]
    return [primera] + sorted(carpeta.glob(f"{primera.stem}_pr[0-9][0-9][0-9]{primera.suffix}")) if primera.exists() else []


def descargar(cfg: dict[str, Any], carpeta: Path, pausa: float = 1.0) -> list[Path]:
    """Guarda las páginas de la norma y las notas de vigencia que las acompañan; lo ya guardado no se vuelve a pedir."""
    if "id_bcn" in cfg:  # LeyChile pide una clave personal y gratuita, que se lee de IUSGRAPH_BCN_API_KEY
        from .fuentes_vivo import FuenteNoDisponible, _bcn_key, _get_bcn, pedir_clave_cl

        destino = carpeta / f"{cfg['id_bcn']}.xml"
        if not destino.exists():
            if not _bcn_key():
                raise ValueError(pedir_clave_cl())
            try:
                datos = _get_bcn(f"servicio/7/?idNorma={cfg['id_bcn']}")
            except FuenteNoDisponible as e:
                raise ValueError(str(e)) from e
            if b"<Norma" not in datos[:2000]:
                raise ValueError(f"LeyChile no entregó la norma {cfg['id_bcn']}")
            carpeta.mkdir(parents=True, exist_ok=True)
            destino.write_bytes(datos)
            time.sleep(pausa)
        return [destino]
    if "id_boe" in cfg:
        for parte in _PARTES_BOE:
            if not _bajar(f"{boe.BASE}/id/{cfg['id_boe']}/{parte}", carpeta / f"{cfg['id_boe']}_{parte}.xml", pausa, Accept="application/xml"):
                raise ValueError(f"el BOE no entregó {cfg['id_boe']}")
        return [carpeta / f"{cfg['id_boe']}_{p}.xml" for p in _PARTES_BOE]
    if "celex" in cfg:
        return [eurlex.bajar(cfg["celex"], carpeta, pausa)]
    url = direccion(cfg)
    base, ext = url.rsplit(".", 1)
    if not _bajar(url, carpeta / url.rsplit("/", 1)[1], pausa):
        raise ValueError(f"la fuente ya no tiene {url}")
    n = 1
    while _bajar(f"{base}_pr{n:03d}.{ext}", carpeta / f"{base.rsplit('/', 1)[1]}_pr{n:03d}.{ext}", pausa):
        n += 1
    paginas = copias(cfg, carpeta)
    for p in paginas:
        for src in re.findall(r'src="(js/[\w.\-]+\.js)', p.read_text(encoding="cp1252", errors="replace")):
            if not src.endswith("busqueda.js"):
                _bajar(f"{url.rsplit('/', 1)[0]}/{src}", carpeta / src, pausa)
    return paginas


def _solo_letras(t: str) -> str:
    return re.sub(r"\W+", "", t).lower()


def _texto(paginas: list[Path]) -> str:
    t = " ".join(p.read_text(encoding="cp1252", errors="replace") for p in paginas)
    return _solo_letras(html.unescape(re.sub(r"(?is)<!--.*?-->|<(script|style)\b.*?</\1>|<[^>]+>", " ", t)))


def anunciados(paginas: list[Path]) -> set[str]:
    """Números de artículo que la fuente ancla en sus páginas."""
    anclas = (a for p in paginas for a in re.findall(r'(?i)<a\s+(?:class="[^"]*"\s+)?name="([\d.]+[A-Z]?(?:-\w+)?)"', p.read_text(encoding="cp1252", errors="replace")))
    return {slug_numero(a) for a in anclas if re.match(r"\d+(\.\d+)*[A-Z]?(-\w+)?$", a)}


def leer(cfg: dict[str, Any], carpeta: Path) -> list[dict[str, Any]]:
    """Artículos de la norma con la fecha desde la que rige cada uno y el motivo si quedó por cotejar."""
    if "id_bcn" in cfg:
        return leer_cl(cfg, carpeta)
    if "id_boe" in cfg:
        return leer_es(cfg, carpeta)
    if "celex" in cfg:
        return _con_fechas(eurlex.leer(cfg["celex"], carpeta, cfg.get("rige"), cfg.get("cita")))
    paginas = copias(cfg, carpeta)
    if not paginas:
        raise ValueError(f"no hay copia guardada de {direccion(cfg)}")
    texto = _texto(paginas)
    propias = {slug_numero(n.strip()): r for lista, r in (cfg.get("por_numero") or {}).items() for n in str(lista).split(",")}
    reglas = [cfg, *([cfg["tachado"]] if cfg.get("tachado") else []), *(cfg.get("articulos") or {}).values(), *(r for r in propias.values() if r.get("rige") or r.get("hasta"))]
    for r in reglas:
        if _solo_letras(r["cita"]) not in texto:
            raise ValueError(f"la frase de vigencia ya no está en la fuente: «{r['cita']}»")
    arts = segmentar_senado_co([p.read_text(encoding="cp1252", errors="replace") for p in paginas], pestanas=pestanas_senado_co(paginas))
    leidos = {slug_numero(a["numero"]) for a in arts}
    leidos |= {x.removeprefix("transitorio-") for x in leidos if re.fullmatch(r"transitorio-\d+-\d+", x)}  # anclado como «144-1»
    ausentes = [str(x) for x in (cfg.get("ausentes") or {})]
    sin_guion = {re.sub(r"-(?=[a-z])", "", x) for x in leidos}  # el ancla dice «250A» y el encabezado «250-A»
    faltan = sorted(n for n in anunciados(paginas) - leidos if n not in ausentes and re.sub(r"-(?=[a-z])", "", n) not in sin_guion
                    and not (n.isdigit() and any(articulo_en(int(n), x) for x in ausentes if x[0].isdigit() and not x[-1].isalpha())))
    if faltan:
        raise ValueError(f"la fuente anuncia {len(faltan)} artículos que el lector no encontró: {', '.join(faltan[:12])}")
    for a in arts:
        num = re.match(r"\d+$", re.match(r"[\d.]*", a["numero"]).group(0) or "x")
        regla = next((r for lista, r in (cfg.get("articulos") or {}).items() if num and articulo_en(int(num.group(0)), lista)), cfg)
        base: date = regla["rige"]
        propia = a["vigente_desde"]
        a["desde"] = max(propia, base) if propia else base
        notas = []
        if propia and propia >= base:
            notas.append(a.get("nota_fecha"))
        else:
            if regla.get("computo"):
                notas.append(f"«{regla['cita']}». Fecha calculada: {regla['computo']}.")
            notas.append(regla.get("nota"))
        fuera = a["estado"] != "VIGENTE"
        if a["vigente_hasta"] and a["vigente_hasta"] < a["desde"]:
            a["desde"] = base
            if a["vigente_hasta"] < base:  # salió antes de que la norma empezara a regir
                a["desde"], a["vigente_hasta"] = base, base
                notas.append("Dejó de tener efecto antes de que la norma empezara a regir.")
        duda = None
        if fuera and not a["vigente_hasta"]:
            duda = "Sin efecto según las notas de la fuente; falta comprobar desde qué día dejó de regir."
        elif not fuera and a["modificado"] and not propia:
            duda = "Texto modificado según las notas de la fuente; falta comprobar desde qué día rige."
        elif not fuera and propia and not a["fecha_confirmada"]:
            duda = a.get("nota_fecha") or f"Fecha de publicación de {a['introducida_por']}; falta comprobar desde qué día rige."
        elif not fuera and a["sin_causa"] and (t := cfg.get("tachado")) and (not propia or propia < t["rige"]):
            a["desde"] = t["rige"]  # el editor explica al pie, una sola vez, por qué tachó esas palabras en toda la norma
            notas = [t["nota"]]
            a["notas"] = [n for n in a["notas"] if "no dicen por qué norma o sentencia" not in n]
        elif not fuera and a["sin_causa"] and not propia:
            duda = "La fuente muestra tachada una parte del texto sin decir qué norma o sentencia la retiró."
        if a["reforma_futura"]:
            f = a["reforma_futura"]
            duda = f"La fuente ya muestra el texto de {f['origen']}, que rige desde el {f['fecha'].isoformat()}."
        # «Parágrafo INEXEQUIBLE, con efectos diferidos…»: la fuente deja el texto aunque el plazo ya haya vencido
        if not fuera and (d := next((n for n in a["notas"] if re.search(r"INEXEQUIBLE\b[^|]{0,80}\bdiferid", n)), None)):
            aplazada = f"La Corte Constitucional declaró inexequible una parte con efectos aplazados («{d}»); falta comprobar si ese plazo ya venció."
            duda = f"{aplazada} {duda}" if duda else aplazada
        if regla := propias.pop(slug_numero(a["numero"]), None):
            if quita := regla.get("sin"):  # párrafo que la fuente conserva y ya no rige
                parrafos = a["texto"].split("\n\n")
                if sum(p.startswith(quita) for p in parrafos) != 1:
                    raise ValueError(f"artículo {a['numero']}: ya no aparece el párrafo «{quita}»")
                a["texto"] = "\n\n".join(p for p in parrafos if not p.startswith(quita))
                duda = None
            for mal, bien in (regla.get("corrige") or {}).items():  # errata de la copia que otra fuente oficial no tiene
                if a["texto"].count(mal) != 1:
                    raise ValueError(f"artículo {a['numero']}: ya no aparece «{mal}»")
                a["texto"] = a["texto"].replace(mal, bien)
            a["desde"], duda = regla.get("rige") or a["desde"], regla.get("duda") or duda
            notas = [*([f"«{regla['cita']}»."] if regla.get("rige") else notas), regla.get("nota")]
            if "introducida_por" in regla:
                a["introducida_por"] = regla["introducida_por"]
            if regla.get("hasta"):
                a["vigente_hasta"], duda = regla["hasta"], regla.get("duda")
        a["requiere_cotejo"] = bool(duda)
        a["nota_vigencia"] = " ".join(dict.fromkeys(x for x in [duda, *notas] if x)) or None
    if propias:
        raise ValueError(f"no están los artículos con regla propia: {', '.join(propias)}")
    return arts


_PARTES_BOE = ("metadatos", "texto", "analisis")


def metadatos_boe(cfg: dict[str, Any], carpeta: Path) -> dict[str, str | None]:
    datos = leer_xml((carpeta / f"{cfg['id_boe']}_metadatos.xml").read_bytes()).find(".//metadatos")
    if datos is None:
        raise ValueError(f"la copia de {cfg['id_boe']} no trae sus datos")
    return {x.tag: limpiar("".join(x.itertext())) or None for x in datos}


def _con_fechas(arts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    for a in arts:
        a["desde"] = date.fromisoformat(a["desde"])
        a["vigente_hasta"] = date.fromisoformat(a["vigente_hasta"]) if a["vigente_hasta"] else None
        a["requiere_cotejo"] = bool(a["duda"])
        a["nota_vigencia"] = " ".join(x for x in (a["duda"], a["nota"]) if x) or None
    return arts


def leer_es(cfg: dict[str, Any], carpeta: Path) -> list[dict[str, Any]]:
    """Todas las redacciones de cada artículo, con las fechas que anota el BOE."""
    if not (carpeta / f"{cfg['id_boe']}_texto.xml").exists():
        raise ValueError(f"no hay copia guardada de {cfg['id_boe']}")
    m = metadatos_boe(cfg, carpeta)
    texto, analisis = (leer_xml((carpeta / f"{cfg['id_boe']}_{p}.xml").read_bytes()) for p in ("texto", "analisis"))
    if (cuerpo := texto.find(".//texto")) is None:
        raise ValueError(f"la copia de {cfg['id_boe']} no trae el texto")
    publicada, rige = iso(m.get("fecha_publicacion")), iso(m.get("fecha_vigencia"))
    if not publicada or not rige:
        raise ValueError(f"el BOE no dice desde cuándo rige {cfg['id_boe']}")
    arts = boe.leer_consolidada(cuerpo, publicada, rige, analisis)
    literal = _solo_letras(" ".join(cuerpo.itertext()))
    if cfg.get("rige") and str(cfg["rige"]) != rige:
        raise ValueError(f"{cfg['id_boe']}: el BOE dice que rige desde el {rige}, no desde el {cfg['rige']}")
    for n in [*([cfg] if cfg.get("cita") else []), *(cfg.get("aplicacion") or [])]:
        if _solo_letras(n["cita"]) not in literal:
            raise ValueError(f"{cfg['id_boe']}: la ley no dice «{n['cita'][:90]}»")
    for a in arts:
        a["desde"] = date.fromisoformat(a["desde"])
        a["vigente_hasta"] = date.fromisoformat(a["vigente_hasta"]) if a["vigente_hasta"] else None
        a["requiere_cotejo"] = bool(a["duda"])
        aplazada = [n["cita"] for n in cfg.get("aplicacion") or [] if a["desde"] == date.fromisoformat(rige) and (e := re.fullmatch(r"\d+", a["slug"])) and articulo_en(int(e[0]), n["articulos"])]
        a["nota_vigencia"] = " ".join(x for x in (a["duda"], a["nota"], *(f"«{c}»." for c in aplazada)) if x) or None
    return arts


_REFORMA = re.compile(r"(?:Reempl[áa]z|Introd[úu]c|Fac[úu]lt|Modif[íi]c|Sustit[úu]y|Agr[ée]g|Incorp[óo]r|Der[óo]g|Elim[íi]n|Supr[íi]m|Interc[áa]l)")
_APLAZA = re.compile(r"(?i)(?:entrar[áa]n?|empezar[áa]n?|comenzar[áa]n?)\s+(?:a regir|en vigencia|en vigor)|\bregir[áa]n?\s+(?:a contar|a partir|desde)")


def _dia(f: date) -> str:
    meses = "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre".split()
    return f"{f.day} de {meses[f.month - 1]} de {f.year}"


def _epigrafe_cl(texto: str) -> tuple[str, str]:
    """«Definiciones. Para efectos de esta ley…» → («Definiciones», «Para efectos de esta ley…»)."""
    m = re.match(r"([A-ZÁÉÍÓÚÑ][^.:;\n]{2,140})\.\s+(?=[A-ZÁÉÍÓÚÑ\d«\"])", texto)
    return (m[1].strip(), texto[m.end():]) if m and not _REFORMA.match(texto) else ("", texto)


def _pagina_cl(ruta: Path) -> list[dict[str, Any]]:
    """Artículos de una copia de la página de LeyChile (la versión más nueva que trae)."""
    from .fuentes_vivo import _HEAD_BCN, _UNIDAD_BCN, _sin_tildes

    def texto(nodo: dict[str, Any]) -> str:
        t = re.sub(r'(?s)<span class="n".*?</span>', "", nodo["t"])
        parrafos = (html.unescape(re.sub(r"<[^>]+>", "", p)).replace("\xa0", " ") for p in re.findall(r'(?s)<div class="p">(.*?)</div>', t))
        return "\n\n".join(x for p in parrafos if (x := re.sub(r"\s+", " ", p).strip()))

    out: list[dict[str, Any]] = []

    def recorrer(nodos: list[dict[str, Any]], pila: list[dict[str, str]], transitorio: bool) -> None:
        for n in nodos:
            t = texto(n)
            cabeza, unidad = _HEAD_BCN.match(t), _UNIDAD_BCN.match(t)
            sigue = pila
            if cabeza:
                numero = re.sub(r"[°º]", "", cabeza[1]).strip() + (" transitorio" if transitorio else "")
                out.append({"numero": numero, "estado": "VIGENTE", "version_desde": None, "ruta_estructural": pila, "texto": t[cabeza.end():]})
            elif unidad:
                sigue = [*pila, {"nivel": _sin_tildes(unidad[1]).lower(), "id": slug_numero(unidad[2]), "rotulo": re.sub(r"\s+", " ", unidad[3]).strip(" .-–—")}]
            recorrer(n.get("h") or [], sigue, transitorio or bool(re.match(r"(?i)(?:disposiciones|art[íi]culos)\s+transitori", t)))

    recorrer(json.loads(ruta.read_text(encoding="utf-8"))["versiones"][0]["html"], [], False)
    return out


def huella_texto(texto: str) -> str:
    """Huella FNV-1a de las letras y cifras de un texto, igual a la que se calcula en la página de LeyChile."""
    valor = 2166136261
    for c in re.sub(r"[\W_]+", "", re.sub("[ºª°]", "", unicodedata.normalize("NFC", texto).lower())):
        valor = ((valor ^ ord(c)) * 16777619) & 0xFFFFFFFF
    cifras, out = "0123456789abcdefghijklmnopqrstuvwxyz", ""
    while valor:
        valor, resto = divmod(valor, 36)
        out = cifras[resto] + out
    return out or "0"


def _apoyo_cl(carpeta: Path, nombre: str) -> Path:
    """Archivo comprobado en la página de LeyChile: el de la carpeta de copias o el que guarda el repositorio."""
    propio = carpeta / nombre
    return propio if propio.exists() else Path(__file__).resolve().parents[2] / "fuentes" / "chile" / nombre


def leer_cl(cfg: dict[str, Any], carpeta: Path) -> list[dict[str, Any]]:
    """Artículos de una ley chilena desde el XML o la página de LeyChile que se guardaron.

    El XML anota en cada artículo cuándo se publicó la ley que lo reformó. ``versiones`` y ``reformas`` lo convierten en
    el primer día de vigencia, y lo que no se puede convertir queda por cotejar.
    """
    from .fuentes_vivo import leer_xml_cl, parece_cortado

    xml, pagina = carpeta / f"{cfg['id_bcn']}.xml", carpeta / "pagina" / f"leychile_{cfg['id_bcn']}.json"
    if xml.exists():
        arts = leer_xml_cl(xml.read_bytes(), columna=bool(cfg.get("columna_de_notas")))["articulos"]
    elif pagina.exists():
        arts = _pagina_cl(pagina)
    else:
        raise ValueError(f"no hay copia guardada de la norma {cfg['id_bcn']} de LeyChile")
    if cambia := cfg.get("renombrar"):  # los artículos del decreto que aprueba una ley repiten los números de la ley
        for a in arts:
            a["numero"] = re.sub(cambia[0], cambia[1], a["numero"])
    if solo := cfg.get("solo_del_numero"):  # un decreto que refunde varias leyes, de las que se toma una
        arts = [a for a in arts if re.search(solo, a["numero"])]
    for parte in cfg.get("sin_partes") or []:  # otra ley que LeyChile muestra dentro de esta
        quedan = [a for a in arts if not f"{'/'.join(x['nivel'] + '-' + x['id'] for x in a['ruta_estructural'])}/".startswith(f"{parte}/")]
        if len(quedan) == len(arts):
            raise ValueError(f"la parte {parte} ya no está en la fuente")
        arts = quedan
    enteros = {}
    if (ruta := _apoyo_cl(carpeta, "completos.json")).exists():  # artículos que el XML entrega cortados o mezclados, copiados de la página o de otra versión oficial
        enteros = {slug_numero(x["articulo"]): x for x in json.loads(ruta.read_text(encoding="utf-8")) if x["idNorma"] == cfg["id_bcn"]}
    huellas: set[str] = set()  # las de cada artículo en la página de LeyChile, que separa las notas al margen
    if (ruta := _apoyo_cl(carpeta, "pagina_huellas.json")).exists():
        huellas = set(json.loads(ruta.read_text(encoding="utf-8")).get(str(cfg["id_bcn"])) or [])
    por_estructura, por_articulo = cfg.get("estructura") or {}, {str(k): v for k, v in (cfg.get("articulos") or {}).items()}
    letras = _solo_letras(" ".join(a["texto"] for a in arts))
    for r in (cfg, *por_estructura.values(), *por_articulo.values()):
        if r.get("cita") and _solo_letras(r["cita"]) not in letras:
            raise ValueError(f"la frase de vigencia ya no está en la fuente: «{r['cita']}»")
    citas = [_solo_letras(r["cita"]) for r in (cfg, *por_estructura.values(), *por_articulo.values()) if r.get("cita")]
    leidos = {str(k).lower() for k in cfg.get("revisados") or {}}
    fechas: list[str] = []
    if cfg.get("fechas"):
        filas = [x.split("|") for x in _apoyo_cl(carpeta, cfg["fechas"]).read_text(encoding="utf-8").strip().split(";") if x.strip()]
        fechas = [f[2].strip() for f in filas[-len(arts):]]
        for f, a in zip(filas[-len(arts):], arts, strict=True):
            uno, otro = (slug_numero(re.sub(r"[°º]|\(.*?(?:\)|$)|(?i:transitorio)", "", x)) for x in (f[0], a["numero"]))
            if uno != otro and not (a["numero"].lower().endswith("transitorio")):
                raise ValueError(f"la tabla de fechas no sigue el orden de la ley: {f[0]} y {a['numero']}")
    vistos: dict[str, int] = {}
    out = []
    for i, a in enumerate(arts):
        numero = re.sub(r"\s+", " ", re.sub(cfg.get("quitar_del_numero") or r"(?!)", "", a["numero"])).strip()
        transitorio, texto, bajo = "transitorio" in numero.lower(), a["texto"].strip(), numero.lower()
        if transitorio and _APLAZA.search(texto) and bajo not in leidos and not any(c in _solo_letras(texto) for c in citas):
            raise ValueError(f"el artículo {numero} habla de vigencia y no está en fuentes/chile.yaml")
        slug = slug_numero(numero)
        vistos[slug] = vistos.get(slug, 0) + 1
        if vistos[slug] > 1:  # «286 N» y «286 Ñ»
            slug = f"{slug}-p{vistos[slug]}"
        corto = slug_numero(re.sub(r"\(.*", "", numero))
        if corto in enteros and a["estado"] == "VIGENTE":
            copia = enteros.pop(corto)
            # si el XML cambió después de copiar la página, la copia ya no vale: manda el XML y el control de huellas lo deja por cotejar
            entero = copia["texto"] if copia.get("xml") in (None, huella_texto(a["texto"])) else a["texto"]
            texto = re.sub(r"^\s*Art(?:[íi]culo|\.)\s+\d+\s*[°º]?(?:\s*(?:bis|ter|[A-Z](?=[.\s])))?\s*[°º]?\s*[.\-–—]*\s*", "", entero).strip()
            if transitorio:
                texto = re.sub(r"^\s*Artículo\s+[^\W\d]+(?:\s+[^\W\d]+)?\s*[.\-–—]+\s*", "", texto).strip()
        suyo = re.sub(r"(?i)\s*transitorio", "", numero) or "transitorio"
        patron = re.escape(suyo).replace("\\ ", r"[°º]?\s*")
        texto = re.sub(rf"^\s*Art(?:[íi\ufffd]culo|\.)?\s+(?:{patron}|transitorio)\s*[.\-–—°º]+[\s.\-–—]*", "", texto, flags=re.I).replace("Art\ufffdculo", "Artículo")
        for dice, debe in (cfg.get("correcciones") or {}).get(numero, []):
            if dice not in texto:
                raise ValueError(f"artículo {numero}: ya no aparece «{dice}»")
            texto = texto.replace(dice, debe)
        for x in (cfg.get("palabras_partidas") or {}).get(numero, []):
            texto, veces = re.subn(rf"(?<!\w){re.escape(x)}(?!\w)".replace(r"\ ", r"\s+"), x.replace(" ", ""), texto)
            if not veces:
                raise ValueError(f"artículo {numero}: ya no aparece «{x}»")
        ruta = "/".join(f"{x['nivel']}-{x['id']}" for x in a["ruta_estructural"])
        parte = next((v for k, v in por_estructura.items() if not transitorio and f"{ruta}/".startswith(f"{k}/")), {})
        regla = por_articulo.get(numero) or por_articulo.get(bajo) or parte
        base = (cfg.get("transitorios") or cfg["publicada"]) if transitorio else regla.get("rige") or cfg["rige"]
        duda, notas, reformada = regla.get("duda"), [], None
        for sufijo, motivo in (cfg.get("sufijo_dudoso") or {}).items():
            if sufijo in bajo:
                duda = motivo
        anotada = date.fromisoformat(fechas[i] if fechas else a["version_desde"]) if fechas or a["version_desde"] else cfg["publicada"]
        if fechas and a["version_desde"] and date.fromisoformat(a["version_desde"]) <= cfg["publicada"] < anotada:
            anotada = cfg["publicada"]  # la página cambia la fecha al agregar un artículo vecino; el XML dice que a este no lo tocó ninguna ley
        desde = base
        if anotada > cfg["publicada"] and "rige" not in regla:
            cambio = (cfg.get("reformas") or {}).get(anotada)
            if cambio:
                desde = max(cambio["rige"], base)
                reformada = cambio.get("norma")
                if cambio["rige"] > anotada and desde == cambio["rige"]:
                    notas.append(f"{'La ' + reformada if reformada else 'La reforma'} se publicó el {_dia(anotada)}; la versión oficial que la incorpora rige desde el {_dia(desde)}.")
            elif fechas or anotada in (cfg.get("versiones") or []):
                desde = max(anotada, base)
            else:
                desde = max(anotada, base)
                duda = duda or (cfg.get("dudas") or {}).get(anotada) or f"LeyChile anota una reforma publicada el {_dia(anotada)}; falta comprobar desde qué día rige."
        if regla.get("nota") and desde == base:
            notas.append(regla["nota"])
        propia = regla if regla.get("cita") else cfg if desde == cfg["rige"] and not regla.get("nota") and (not transitorio or cfg.get("transitorios")) else {}
        if desde == base and propia.get("cita"):
            notas.append(f"«{propia['cita']}»." + (f" Fecha calculada: {propia['computo']}." if propia.get("computo") else ""))
        derogado = a["estado"] == "DEROGADO"
        if derogado:
            texto = texto or "Derogado."
            if regla.get("derogado"):  # el XML da otra fecha que la tabla oficial de versiones
                desde, notas, duda = regla["derogado"], [], regla.get("duda")
            elif a.get("derogado_desde"):
                desde, notas = date.fromisoformat(a["derogado_desde"]), []
                duda = (cfg.get("dudas") or {}).get(desde)  # salvo que ya se sepa que esa fecha está por comprobar
            notas.append(f"La fuente oficial muestra el artículo como derogado desde el {_dia(desde)}.")
        titulo, oficial = "", huella_texto(texto)
        guion = re.escape(suyo).replace("\\ ", r"[\s-]+")  # «Artículo 18-A.-», que la página también deja dentro del texto
        texto = re.sub(rf"^\s*Art(?:[íi]culo\s+|\.\s*){guion}\s*[.\-–—°º]+(?:\s*o\b)?[\s.\-–—]*", "", texto, flags=re.I)
        texto = re.sub(r"^(?:o\s+|[\-–—]\s*)(?=[A-ZÁÉÍÓÚÑ])", "", texto)  # restos de «Artículo 1.o» y de «Art. 292.- - Las…»
        if cfg.get("epigrafes") and not transitorio and not derogado:
            titulo, texto = _epigrafe_cl(texto)
        dudas = [duda, *(x for x in a.get("notas_vigencia") or [] if "notas al margen" in x and not huellas)]
        if not huellas and not derogado and parece_cortado(texto):
            dudas.append("LeyChile parece haber entregado este artículo cortado; falta completarlo.")
        if huellas and not derogado and oficial not in huellas:
            dudas.append("El texto no coincide con el que muestra la página de LeyChile; falta cotejarlo.")
        out.append({
            "numero": numero, "slug": slug, "titulo": titulo, "texto": texto, "desde": desde, "vigente_hasta": desde if derogado else None,
            "estado": a["estado"], "ruta_estructural": a["ruta_estructural"], "orden_documento": i + 1, "introducida_por": reformada,
            "requiere_cotejo": any(dudas), "nota_vigencia": " ".join(dict.fromkeys(x for x in [*dudas, *notas] if x)) or None, "notas": [],
        })
    if enteros:
        raise ValueError(f"artículos completos que no están en la ley: {', '.join(enteros)}")
    return out


def _materias(cfg: dict[str, Any], norma: dict[str, Any], numero: str) -> list[str]:
    """Materias de un artículo: las de su parte de la norma si ``materias`` la distingue; si no, las de la norma entera.

    Las claves de ``materias`` son rangos («98-514») o el comienzo de una numeración con puntos («2.17»); vale la
    primera que coincide y ``resto`` cubre lo demás.
    """
    reglas = cfg.get("materias") or {}
    entero = re.match(r"\d+", numero)
    for lista, materias in reglas.items():
        for parte in str(lista).split(","):
            if "." in numero:
                dentro = f"{numero}.".startswith(f"{parte.strip()}.")
            else:
                dentro = parte != "resto" and "." not in parte and bool(entero) and articulo_en(int(entero.group(0)), parte)
            if dentro:
                return materias
    return reglas.get("resto") or norma["materias"]


def fichas(cfg: dict[str, Any], norma: dict[str, Any], arts: list[dict[str, Any]], fuente: str = "senado") -> dict[str, tuple[dict[str, Any], str]]:
    """Nombre de archivo → (ficha, cuerpo) de cada artículo."""
    out: dict[str, tuple[dict[str, Any], str]] = {}
    for a in arts:
        a["titulo"] = tilde_ion(a["titulo"] or "")
        desde, hasta = a["desde"].isoformat(), a["vigente_hasta"]
        fm: dict[str, Any] = {
            "entity_type": "articulo",
            "id": f"{norma['id']}/art/{a['slug']}@{desde}",
            "jurisdiccion": norma["jurisdiccion"],
            "norma_id": norma["id"],
            "numero_articulo": a["numero"],
            "titulo_articulo": a["titulo"] or (a["numero"] if re.match(r"Disposici|Anexo", a["numero"]) else f"Artículo {a['numero']}"),
            "vigente_desde": desde,
            "vigente_hasta": hasta.isoformat() if hasta else None,
            "estado": a["estado"],
            "materias": _materias(cfg, norma, a["numero"]),
            "consolidacion": f"{'bcn' if 'id_bcn' in cfg else 'boe' if 'id_boe' in cfg else 'eurlex' if 'celex' in cfg else fuente}-automatica",
        }
        for clave, valor in (
            ("ruta_estructural", a["ruta_estructural"]), ("orden_documento", a["orden_documento"]),
            ("version_introducida_por", a["introducida_por"]), ("requiere_cotejo", a["requiere_cotejo"]),
            ("nota_vigencia", a["nota_vigencia"]), ("notas_fuente", [n[:600] for n in a["notas"][:15]]),
        ):
            if valor:
                fm[clave] = valor
        parrafos = a["texto"].split("\n\n")
        unicos = [x for i, x in enumerate(parrafos) if not i or x != parrafos[i - 1] or len(x) < 40]
        if len(unicos) < len(parrafos):
            fm["notas_fuente"] = [*fm.get("notas_fuente", []), "La fuente repite un párrafo; aquí aparece una sola vez."]
        rotulo = f"{'' if re.match(r'Disposici|Anexo', a['numero']) else 'Artículo '}{a['numero']}.- {a['titulo']}".rstrip(" .-")
        out[f"full-art-{a['slug']}--{desde}.md"] = (fm, sin_cierre_suelto("\n\n".join([rotulo, *unicos]).rstrip()))
    return out


def _ficha(ruta: Path) -> tuple[dict[str, Any], str]:
    _, cab, cuerpo = ruta.read_text(encoding="utf-8").split("---", 2)
    return yaml.load(cab, Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader)) or {}, cuerpo.strip()


def copias_recientes(raiz: Path, pais: str) -> Path:
    """La carpeta de copias más nueva del país: ``<raiz>/<fecha>/<pais>``."""
    carpetas = sorted(d / pais for d in raiz.glob("[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]") if (d / pais).is_dir())
    if not carpetas:
        raise ValueError(f"no hay copias guardadas de {pais} en {raiz}")
    return carpetas[-1]


def curados(carpeta: Path) -> dict[str, tuple[dict[str, Any], str]]:
    """Artículos del núcleo escritos a mano (no los genera este módulo), por número."""
    out = {}
    for md in sorted(carpeta.glob("*.md")) if carpeta.exists() else []:
        if md.name == "norma.md" or md.name.startswith("full-art-"):
            continue
        fm, cuerpo = _ficha(md)
        m = re.search(r"/art/([^@]+)@", str(fm.get("id") or ""))
        if m:
            out[slug_numero(m.group(1))] = (fm, cuerpo)
    return out


def regenerar(nombre: str, cfg: dict[str, Any], copia: Path, corpus: Path, nucleo: Path) -> dict[str, int]:
    """Escribe en ``corpus`` los artículos de la norma; los que el núcleo tiene escritos a mano se respetan."""
    destino = corpus / "normas" / nombre
    norma, _ = _ficha((nucleo / "normas" / nombre / "norma.md") if (nucleo / "normas" / nombre / "norma.md").exists() else destino / "norma.md")
    a_mano = curados(nucleo / "normas" / nombre)
    nuevos = {n: f for n, f in fichas(cfg, norma, leer(cfg, copia)).items() if slug_numero(f[0]["numero_articulo"]) not in a_mano}
    if not nuevos and not a_mano:
        raise ValueError(f"{nombre}: el lector no encontró artículos")
    escritos = quitados = 0
    propios = {p.name for p in (nucleo / "normas" / nombre).glob("*.md")} if (nucleo / "normas" / nombre).exists() else set()
    for md in destino.glob("*.md"):
        if md.name in nuevos or md.name == "norma.md" or md.name in propios and (not md.name.startswith("full-art-") or _ficha(md)[0].get("estado") == "SUSTITUIDO"):
            continue  # el núcleo guarda también las versiones anteriores que la fuente dejó de mostrar
        if md.name.startswith("full-art-") or str(_ficha(md)[0].get("consolidacion", "")).endswith("-automatica"):
            md.unlink()
            quitados += 1
    for n, (fm, cuerpo) in nuevos.items():
        t = f"---\n{yaml.dump(fm, Dumper=_Dumper, sort_keys=False, allow_unicode=True).strip()}\n---\n\n{cuerpo}\n"
        if not (destino / n).exists() or (destino / n).read_text(encoding="utf-8") != t:
            (destino / n).write_text(t, encoding="utf-8")
            escritos += 1
    return {"articulos": len(nuevos), "a_mano": len(a_mano), "escritos": escritos, "quitados": quitados,
            "por_cotejar": sum(bool(f[0].get("requiere_cotejo")) for f in nuevos.values())}


def _lecturas(fm: dict[str, Any], cuerpo: str) -> set[tuple[str, ...]]:
    """Palabras del texto sin el encabezado: sin su primera línea, o sin «Artículo N.- Título» si el texto sigue ahí mismo."""
    def palabras(t: str) -> tuple[str, ...]:
        return tuple(re.findall(r"\w+", t.lower()))

    todas = palabras(cuerpo)
    for cabeza in (f"artículo {fm['numero_articulo']}", str(fm.get("titulo_articulo") or "")):
        cab = palabras(cabeza)
        if todas[: len(cab)] == cab:
            todas = todas[len(cab):]
    return {todas, palabras(cuerpo.partition("\n")[2])} - {()}


def _diferencias_aplazado(fm: dict[str, Any], cuerpo: str, leida: tuple[dict[str, Any], str] | None, aplazado: dict[str, Any], copia: Path) -> list[str]:
    """Una reforma ya publicada que se aplica más tarde: la fuente solo muestra el texto nuevo y el de hoy está en otras copias oficiales."""
    if str(fm["vigente_desde"]) == str(aplazado["desde"]):
        return [] if leida and _lecturas(fm, cuerpo) & _lecturas(*leida) else [f"{fm['id']}: el texto no coincide con la fuente"]
    if str(fm.get("vigente_hasta")) != str(date.fromisoformat(str(aplazado["desde"])) - timedelta(days=1)):
        return [f"{fm['id']}: debe regir hasta el día anterior al {aplazado['desde']}"]

    def junto(t: str) -> str:
        return "".join(re.findall(r"\w+", html.unescape(t).lower()))

    copias = [junto(re.sub(r"<[^>]+>", " ", c)) for c in ((copia / a).read_text(encoding="utf-8", errors="replace") for a in aplazado["copias"])]
    return [f"{fm['id']}: no está en las copias guardadas: {p[:80]}" for p in re.split(r"\n\s*\n", cuerpo)[1:] if p.strip() and not any(junto(p) in c for c in copias)]


def diferencias_nucleo(nombre: str, cfg: dict[str, Any], copia: Path, nucleo: Path) -> list[str]:
    """En qué difieren de la fuente las fichas del núcleo, que tienen preferencia sobre las generadas."""
    carpeta = nucleo / "normas" / nombre
    if not (carpeta / "norma.md").exists():
        return []
    norma, _ = _ficha(carpeta / "norma.md")
    if "id_boe" in cfg:  # el BOE anota las fechas en los datos de la propia ley
        m = metadatos_boe(cfg, copia)
        cfg = {**cfg, "publicada": iso(m.get("fecha_publicacion")), "rige": iso(m.get("fecha_vigencia"))}
    if "celex" in cfg:
        cfg = {**cfg, "publicada": eurlex.datos(cfg["celex"], copia)["publicada"], "rige": min(a["desde"] for a in leer(cfg, copia)).isoformat()}
    avisos = [
        f"{norma['id']}: {campo} {norma.get(campo)}; en la fuente {cfg[clave]}"
        for campo, clave in (("fecha_publicacion", "publicada"), ("vigente_desde", "rige"))
        if str(norma.get(campo)) != str(cfg[clave])
    ]
    propios = [p for p in carpeta.glob("*.md") if p.name != "norma.md"]
    if not propios:
        return avisos
    aplazado = cfg.get("aplazado") or {}
    leidas = {f[0]["id"].partition("@")[0]: f for f in fichas(cfg, norma, leer(cfg, copia)).values()}
    for p in propios:
        fm, cuerpo = _ficha(p)
        articulo, _, desde = str(fm["id"]).partition("@")
        if str(fm["numero_articulo"]) in aplazado.get("articulos", []):
            avisos += _diferencias_aplazado(fm, cuerpo, leidas.get(articulo), aplazado, copia)
            continue
        if articulo not in leidas or fm.get("vigente_hasta") and fm["estado"] != leidas[articulo][0]["estado"]:
            continue  # versión anterior que la fuente ya no muestra
        g, texto = leidas[articulo]
        for campo in ("vigente_desde", "vigente_hasta", "estado"):
            if str(fm.get(campo)) != str(g[campo]):
                avisos.append(f"{fm['id']}: {campo} {fm.get(campo)}; en la fuente {g[campo]}")
        if not _lecturas(fm, cuerpo) & _lecturas(g, texto):
            avisos.append(f"{fm['id']}: el texto no coincide con la fuente")
    return avisos
