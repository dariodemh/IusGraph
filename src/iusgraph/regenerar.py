"""Reescribe las normas colombianas de la base a partir de copias guardadas de la fuente oficial, sin usar la red.

``fuentes/colombia.yaml`` dice de qué página sale cada norma y desde cuándo rige, con la frase que lo prueba.
``descargar`` guarda las páginas; ``regenerar`` las lee y escribe un archivo por artículo. Si la frase de vigencia
ya no está en la fuente, la norma no se escribe: hay que volver a leerla.
"""

from __future__ import annotations

import html
import re
import time
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path
from typing import Any

import yaml

from .consolidacion import slug_numero, tilde_ion
from .fuentes_externas import SENADO_BASE_URL, articulo_en, pestanas_senado_co, segmentar_senado_co

_Dumper = getattr(yaml, "CSafeDumper", yaml.SafeDumper)  # el de C es unas diez veces más rápido
_AGENTE = {"User-Agent": "Mozilla/5.0 (IusGraph; +https://github.com/dariodemh/IusGraph)"}


def cargar(ruta: Path) -> dict[str, dict[str, Any]]:
    return yaml.safe_load(ruta.read_text(encoding="utf-8")) or {}


def direccion(cfg: dict[str, Any]) -> str:
    p = cfg["paginas"]
    return p if p.startswith("http") else f"{SENADO_BASE_URL}{p}.html"


def _bajar(url: str, destino: Path, pausa: float) -> bool:
    if destino.exists():
        return True
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=_AGENTE), timeout=60) as r:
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
    paginas = copias(cfg, carpeta)
    if not paginas:
        raise ValueError(f"no hay copia guardada de {direccion(cfg)}")
    texto = _texto(paginas)
    reglas = [cfg, *(cfg.get("articulos") or {}).values()]
    for r in reglas:
        if _solo_letras(r["cita"]) not in texto:
            raise ValueError(f"la frase de vigencia ya no está en la fuente: «{r['cita']}»")
    arts = segmentar_senado_co([p.read_text(encoding="cp1252", errors="replace") for p in paginas], pestanas=pestanas_senado_co(paginas))
    leidos = {slug_numero(a["numero"]) for a in arts}
    ausentes = [str(x) for x in (cfg.get("ausentes") or {})]
    faltan = sorted(n for n in anunciados(paginas) - leidos if n not in ausentes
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
        elif not fuera and a["sin_causa"] and not propia:
            duda = "La fuente muestra tachada una parte del texto sin decir qué norma o sentencia la retiró."
        if a["reforma_futura"]:
            f = a["reforma_futura"]
            duda = f"La fuente ya muestra el texto de {f['origen']}, que rige desde el {f['fecha'].isoformat()}."
        a["requiere_cotejo"] = bool(duda)
        a["nota_vigencia"] = " ".join(dict.fromkeys(x for x in [duda, *notas] if x)) or None
    return arts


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
            "titulo_articulo": a["titulo"] or f"Artículo {a['numero']}",
            "vigente_desde": desde,
            "vigente_hasta": hasta.isoformat() if hasta else None,
            "estado": a["estado"],
            "materias": _materias(cfg, norma, a["numero"]),
            "consolidacion": f"{fuente}-automatica",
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
        rotulo = f"Artículo {a['numero']}.- {a['titulo']}".rstrip(" .-")
        out[f"full-art-{a['slug']}--{desde}.md"] = (fm, "\n\n".join([rotulo, *unicos]).rstrip())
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
    for md in destino.glob("full-art-*.md"):
        if md.name not in nuevos:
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


def diferencias_nucleo(nombre: str, cfg: dict[str, Any], copia: Path, nucleo: Path) -> list[str]:
    """En qué difieren de la fuente las fichas del núcleo, que tienen preferencia sobre las generadas."""
    carpeta = nucleo / "normas" / nombre
    if not (carpeta / "norma.md").exists():
        return []
    norma, _ = _ficha(carpeta / "norma.md")
    avisos = [
        f"{norma['id']}: {campo} {norma.get(campo)}; en fuentes/ {cfg[clave]}"
        for campo, clave in (("fecha_publicacion", "publicada"), ("vigente_desde", "rige"))
        if str(norma.get(campo)) != str(cfg[clave])
    ]
    propios = [p for p in carpeta.glob("*.md") if p.name != "norma.md"]
    if not propios:
        return avisos
    leidas = {f[0]["id"].partition("@")[0]: f for f in fichas(cfg, norma, leer(cfg, copia)).values()}
    for p in propios:
        fm, cuerpo = _ficha(p)
        articulo, _, desde = str(fm["id"]).partition("@")
        if articulo not in leidas or fm.get("vigente_hasta") and fm["estado"] != leidas[articulo][0]["estado"]:
            continue  # versión anterior que la fuente ya no muestra
        g, texto = leidas[articulo]
        for campo in ("vigente_desde", "vigente_hasta", "estado"):
            if str(fm.get(campo)) != str(g[campo]):
                avisos.append(f"{fm['id']}: {campo} {fm.get(campo)}; en la fuente {g[campo]}")
        if not _lecturas(fm, cuerpo) & _lecturas(g, texto):
            avisos.append(f"{fm['id']}: el texto no coincide con la fuente")
    return avisos
