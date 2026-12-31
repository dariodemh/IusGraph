"""Extractor nocturno: compara lo publicado con su fuente oficial y trae las normas pendientes de `recetas.yaml`.

Lo ejecuta GitHub cada noche (`.github/workflows/nocturno.yml`). No publica nada por sí solo: deja los archivos en
`vault/` y un informe, y con eso se abre un pull request que revisan los agentes.

Las normas de `fuentes/<país>.yaml` se leen con el mismo lector que escribe la base (`regenerar`), así que cualquier
diferencia es un cambio de la fuente. Las demás se comparan con el conector de su página oficial.

Solo entran fuentes que se pueden consultar desde un servidor. El SPIJ del Perú tiene que correr en una computadora con
su propia conexión, así que sus normas las repasan los agentes de cada persona.
"""

from __future__ import annotations

import json
import re
import sqlite3
import tempfile
import time
import urllib.error
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import yaml

from .conectores import conector
from .conectores.base import NormaFuente
from .consolidacion import slug_numero
from .fuentes_vivo import BCN_ENV, _bcn_key, _sin_rotulo_final, buscar_norma_cl
from .ingesta_externa import _dump_md, asegurar_materias, importar, ingestar_norma_externa
from .models import enlace_oficial
from .regenerar import ARCHIVOS, _lecturas, cargar, descargar, direccion, fichas, leer

MAX_CAMBIOS = .4  # si difiere más que esto, lo que cambió es la página y no la ley: se avisa y no se escribe nada
MAX_NUEVAS = 3  # normas nuevas por noche
CHILENAS = 2  # normas de Chile por noche, entre las que más citan las que ya están
FALLOS_SEGUIDOS = 2  # si una página deja de responder tantas veces seguidas, esa noche no se le pregunta más
_MESES = {m: i for i, m in enumerate("enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre".split(), 1)}
_DERIVADOS = ("_source_file", "linaje_id", "hash_contenido", "contenido_md", "notas_fuente", "jurisprudencia")


@dataclass
class Informe:
    revisadas: list[str] = field(default_factory=list)
    cambios: list[dict[str, str]] = field(default_factory=list)
    nuevas: list[dict[str, Any]] = field(default_factory=list)
    avisos: list[str] = field(default_factory=list)

    @property
    def hay_que_enviar(self) -> bool:
        return bool(self.cambios or self.nuevas)

    def markdown(self) -> str:
        lineas = [f"Se compararon {len(self.revisadas)} normas con su fuente oficial."]
        if self.cambios:
            lineas += ["", "## Artículos que cambiaron", ""] + [f"- `{c['articulo_id']}`: {c['que']}. [Fuente]({c['fuente']})" for c in self.cambios]
        if self.nuevas:
            lineas += ["", "## Normas nuevas", ""] + [f"- `{n['norma_id']}`: {n['titulo']} ({n['articulos']} artículos). [Fuente]({n['fuente']})" for n in self.nuevas]
        if self.avisos:
            lineas += ["", "## Avisos", ""] + [f"- {a}" for a in self.avisos]
        if self.cambios:
            lineas += ["", "La fecha desde la que rige cada cambio sale de las notas de la fuente. Compruébela antes de aceptar."]
        return "\n".join(lineas) + "\n"


def _palabras(t: str) -> list[str]:
    return re.findall(r"\w+", t.lower())


def _solo_rotulo(resto: str) -> bool:
    """Lo que sobra al final es un título de sección o una firma, no una frase de la ley."""
    p = re.findall(r"[^\W\d_]+", resto)
    return len(p) <= 15 and all(x[0].isupper() or x.lower() in ("de", "del", "la", "las", "los", "el", "y", "e", "en") for x in p)


def mismo_texto(guardado: str, fuente: str) -> bool:
    """`guardado` lleva su encabezado («Artículo 5.- Definiciones») y a veces el rótulo de la sección que sigue."""
    todo, b = _palabras(guardado), _palabras(_sin_rotulo_final(fuente))
    if not b:
        return False
    cabeza = guardado.split("\n\n", 1)[0] if "\n\n" in guardado else " ".join(re.findall(r"\S+", guardado)[:2])
    # Lo que hay antes del texto de la fuente solo puede ser el encabezado, y lo que sobra, un rótulo
    for i in range(min(len(_palabras(cabeza)), len(todo) - len(b)) + 1):
        if todo[i:i + len(b)] == b:
            sobra = len(todo) - i - len(b)
            return not sobra or _solo_rotulo(_cola(guardado, sobra))
    return False


def _cola(texto: str, n: int) -> str:
    fines = list(re.finditer(r"\w+", texto))
    return texto[fines[-n].start():]


def _rige_desde(notas: Iterable[str], anterior: str) -> str | None:
    """La última fecha que dan las notas de la fuente, si es posterior a la versión anterior. La fecha de la página no dice desde cuándo rige."""
    fechas = []
    for d, m, a in re.findall(r"(\d{1,2})\s+de\s+([a-z]+)\s+de\s+(\d{4})", " ".join(notas).lower()):
        try:
            fechas.append(date(int(a), _MESES[m], int(d)).isoformat())
        except (KeyError, ValueError):
            continue
    minimo = (date.fromisoformat(anterior) + timedelta(days=1)).isoformat()
    posibles = [f for f in fechas if minimo <= f <= date.today().isoformat()]
    return max(posibles) if posibles else None


def origen_de(norma: dict[str, Any]) -> tuple[str, dict[str, Any]] | None:
    """Conector y opciones con que se consulta una norma ya guardada, o None si su fuente no se puede leer desde un servidor."""
    o = norma.get("origen_datos")
    if isinstance(o, dict) and o.get("conector"):
        return (str(o["conector"]), dict(o.get("opciones") or {})) if conector(str(o["conector"])).oficial else None
    url = enlace_oficial(norma) or str(norma.get("fuente_oficial") or "")
    m = re.match(r"https?://(?:www\.)?secretariasenado\.gov\.co/senado/basedoc/([a-z0-9_]+)\.html", url)
    if m:
        return "senado_co", {"nombre": m.group(1)}
    m = re.match(r"https?://(?:www\.)?(?:leychile\.cl|bcn\.cl/leychile)/[Nn]avegar\?idNorma=(\d+)", url)
    return ("bcn_cl", {"id_norma": m.group(1)}) if m else None


def _comparar(conn: sqlite3.Connection, vault: Path, norma: dict[str, Any], fuente: NormaFuente, inf: Informe) -> None:
    nid = norma["id"]
    guardados = {}
    for (p,) in conn.execute("SELECT payload_json FROM articulos WHERE norma_id = ? AND vigente_hasta IS NULL", (nid,)):
        d = json.loads(p)
        guardados[slug_numero(str(d["numero_articulo"]))] = d
    leidos = {slug_numero(a.numero): a for a in fuente.articulos}
    comunes = [s for s in guardados if s in leidos]
    if len(leidos) < len(guardados) * (1 - MAX_CAMBIOS) or not comunes:
        inf.avisos.append(f"`{nid}`: la fuente devolvió {len(leidos)} artículos y aquí hay {len(guardados)}. Hay que revisar la receta.")
        return
    distintos = []
    for s in comunes:
        g, a = guardados[s], leidos[s]
        derogado = a.estado.upper() == "DEROGADO"
        if derogado and str(g.get("estado")) != "DEROGADO":
            distintos.append((s, "la fuente lo da por derogado"))
        elif not derogado and a.texto.strip() and not mismo_texto(str(g.get("contenido_md") or ""), a.texto):
            distintos.append((s, "tiene un texto distinto"))
    if len(distintos) > max(3, len(comunes) * MAX_CAMBIOS):
        inf.avisos.append(f"`{nid}`: difieren {len(distintos)} de {len(comunes)} artículos. Parece un cambio de la página y no de la ley, así que no se tocó nada.")
        return
    carpeta = vault / "normas" / nid.replace("/", "-")
    for s, que in distintos:
        g, a = guardados[s], leidos[s]
        desde = _rige_desde(a.notas, str(g["vigente_desde"]))
        if not desde:
            inf.avisos.append(f"`{g['id']}`: {que}, y las notas de la fuente no dicen desde cuándo. Hay que buscar la fecha.")
            continue
        meta = {k: v for k, v in g.items() if k not in _DERIVADOS}
        carpeta.mkdir(parents=True, exist_ok=True)
        # La versión que deja de regir conserva su nombre de archivo, para que al publicar reemplace a la guardada
        nombre = re.split(r"[\\/]", str(g.get("_source_file") or ""))[-1] or f"art-{s}-{g['vigente_desde']}.md"
        slug, base = str(g["id"]).split("/art/", 1)[1].split("@")[0], str(g["id"]).split("@")[0]
        nuevo = carpeta / f"art-{slug}-{desde}.md"
        if nuevo.exists():
            continue  # ya está en el repositorio, a la espera de publicarse
        cierre = {**meta, "vigente_hasta": (date.fromisoformat(desde) - timedelta(days=1)).isoformat(), "estado": "DEROGADO" if que.startswith("la fuente") else "SUSTITUIDO"}
        (carpeta / nombre).write_text(_dump_md(cierre, str(g["contenido_md"])), encoding="utf-8")
        if cierre["estado"] == "SUSTITUIDO":
            encabezado = str(g["contenido_md"]).split("\n\n", 1)[0]
            otra = {**meta, "id": f"{base}@{desde}", "vigente_desde": desde, "vigente_hasta": None, "consolidacion": conector_de(norma), "requiere_cotejo": True}
            if a.notas:
                otra["notas_fuente"] = list(a.notas)
            nuevo.write_text(_dump_md(otra, f"{encabezado}\n\n{_sin_rotulo_final(a.texto.strip())}"), encoding="utf-8")
        inf.cambios.append({"articulo_id": base, "que": que, "fuente": fuente.fuente_oficial})
    faltan = [leidos[s].numero for s in leidos if s not in guardados and leidos[s].estado.upper() != "DEROGADO"]
    if faltan:
        inf.avisos.append(f"`{nid}`: aquí faltan {len(faltan)} artículos que la fuente sí trae ({', '.join(faltan[:12])}{'…' if len(faltan) > 12 else ''}).")


def _comparar_receta(conn: sqlite3.Connection, vault: Path, nombre: str, cfg: dict[str, Any], norma: dict[str, Any], copia: Path, inf: Informe) -> None:
    """Lee la norma con el lector que escribe la base y deja en `vault` los artículos que ya no coinciden."""
    nid = norma["id"]
    guardados: dict[str, dict[str, Any]] = {}
    for (p,) in conn.execute("SELECT payload_json FROM articulos WHERE norma_id = ? ORDER BY vigente_desde", (nid,)):
        g = json.loads(p)
        guardados[slug_numero(str(g["numero_articulo"]))] = g
    norma = {k: v for k, v in norma.items() if k not in _DERIVADOS}
    leidos = {slug_numero(fm["numero_articulo"]): (n, fm, cuerpo) for n, (fm, cuerpo) in fichas(cfg, norma, leer(cfg, copia)).items()}
    # Artículos cuyo cambio está aplazado: la página ya muestra el texto futuro, y hasta ese día aquí rige el anterior
    aplazado = cfg.get("aplazado") or {}
    if aplazado and date.today() < date.fromisoformat(str(aplazado["desde"])):
        for x in aplazado["articulos"]:
            leidos.pop(slug_numero(str(x)), None)
            guardados.pop(slug_numero(str(x)), None)
    distintos = []
    for s, (n, fm, cuerpo) in leidos.items():
        if not (g := guardados.get(s)):
            distintos.append((s, "es nuevo en la fuente"))
        elif fm["estado"] != g.get("estado"):
            distintos.append((s, f"la fuente lo da por {fm['estado'].lower()}"))
        elif (nueva := _lecturas(fm, cuerpo)) != (vieja := _lecturas(g, str(g.get("contenido_md") or ""))) and not nueva & vieja:
            distintos.append((s, "tiene un texto distinto"))
        elif str(fm["vigente_desde"]) != str(g["vigente_desde"]):
            distintos.append((s, f"la fuente dice que rige desde el {fm['vigente_desde']} y aquí figura el {g['vigente_desde']}"))
    if perdidos := [guardados[s]["numero_articulo"] for s in guardados if s not in leidos and str(guardados[s].get("consolidacion", "")).endswith("-automatica")]:
        inf.avisos.append(f"`{nid}`: la fuente ya no muestra {len(perdidos)} artículos que aquí están ({', '.join(map(str, perdidos[:12]))}).")
    if len(distintos) > max(10, len(guardados) * MAX_CAMBIOS):
        inf.avisos.append(f"`{nid}`: difieren {len(distintos)} de {len(leidos)} artículos. Parece un cambio de la página y no de la ley, así que no se tocó nada.")
        return
    carpeta = vault / "normas" / nombre
    for s, que in distintos:
        n, fm, cuerpo = leidos[s]
        texto = _dump_md(fm, cuerpo)
        if (carpeta / n).exists() and (carpeta / n).read_text(encoding="utf-8") == texto:
            continue  # ya está en el repositorio, a la espera de publicarse
        g = guardados.get(s)
        if g and str(fm["vigente_desde"]) < str(g["vigente_desde"]):
            inf.avisos.append(f"`{g['id']}`: {que}. La fecha de la fuente es anterior a la nuestra; hay que revisarlo a mano.")
            continue
        carpeta.mkdir(parents=True, exist_ok=True)
        archivo = re.split(r"[\\/]", str((g or {}).get("_source_file") or ""))[-1]
        if g and str(fm["vigente_desde"]) > str(g["vigente_desde"]) and str(g.get("estado")) == "VIGENTE":
            meta = {k: v for k, v in g.items() if k not in _DERIVADOS or k == "notas_fuente"}
            hasta = (date.fromisoformat(str(fm["vigente_desde"])) - timedelta(days=1)).isoformat()
            (carpeta / (archivo or f"art-{s}-{g['vigente_desde']}.md")).write_text(_dump_md({**meta, "vigente_hasta": hasta, "estado": "SUSTITUIDO"}, str(g["contenido_md"])), encoding="utf-8")
        elif archivo and g and g["id"] == fm["id"]:
            n = archivo  # corrige la misma versión en su propio archivo
        (carpeta / n).write_text(texto, encoding="utf-8")
        inf.cambios.append({"articulo_id": fm["id"].split("@")[0], "que": que, "fuente": direccion(cfg)})


def _no_responde(e: BaseException | None) -> bool:
    """La página no contestó (tiempo agotado o conexión rechazada). Un 404 o un 401 sí es una respuesta."""
    while e is not None:
        if isinstance(e, urllib.error.HTTPError):
            return False
        if isinstance(e, (urllib.error.URLError, TimeoutError, ConnectionError)):
            return True
        e = e.__cause__ or e.__context__
    return False


def _en_turno(normas: list[dict[str, Any]], dia: int) -> list[dict[str, Any]]:
    """Cada noche se empieza un tercio más adelante, para que lo que no alcance hoy se compare en las siguientes."""
    inicio = dia * (len(normas) // 3 + 1) % len(normas) if normas else 0
    return normas[inicio:] + normas[:inicio]


def conector_de(norma: dict[str, Any]) -> str:
    o = origen_de(norma)
    return o[0] if o else "conector"


def _pendientes(recetas: Path | None) -> list[dict[str, Any]]:
    if not recetas or not recetas.is_file():
        return []
    datos = yaml.safe_load(recetas.read_text(encoding="utf-8")) or []
    if not isinstance(datos, list) or not all(isinstance(r, dict) and r.get("norma") and r.get("conector") for r in datos):
        raise ValueError(f"{recetas}: cada receta lleva `norma`, `conector` y `opciones`.")
    return datos


def _citadas_cl(conn: sqlite3.Connection, vault: Path, propuestas: set[str], tope: int = 12) -> list[tuple[str, list[str]]]:
    """Las leyes y decretos leyes chilenos que más artículos citan y todavía no están, cada uno con la materia de quienes lo citan.

    Otros decretos quedan fuera: repiten número cada año y se podría traer el equivocado."""
    veces: Counter[str] = Counter()
    materias: dict[str, Counter[str]] = {}
    for nid, ficha in conn.execute(
            "SELECT r.norma_destino_id, n.payload_json FROM (SELECT DISTINCT norma_destino_id, origen_id FROM referencias_no_resueltas WHERE motivo = 'norma_no_ingestada') r "
            "JOIN normas n ON n.id = substr(r.origen_id, 1, instr(r.origen_id, '/art/') - 1) WHERE n.id LIKE 'cl/%'"):
        if re.fullmatch(r"cl/(?:ley|dl)/\d+(?:-\d{4})?", nid or ""):
            veces[nid] += 1
            materias.setdefault(nid, Counter()).update((json.loads(ficha).get("materias") or [])[:1])
    hay = {i for (i,) in conn.execute("SELECT id FROM normas")} | propuestas
    faltan = [n for n, _ in sorted(veces.items(), key=lambda x: (-x[1], x[0])) if n not in hay and not (vault / "normas" / n.replace("/", "-") / "norma.md").exists()]
    return [(n, [m for m, _ in materias[n].most_common(1)]) for n in faltan[:tope]]


def _traer_chilenas(faltan: list[tuple[str, list[str]]], vault: Path, dia: int, pausa: float, inf: Informe, aviso: Callable[[str], None]) -> None:
    """Trae `CHILENAS` de la lista. Cada noche empieza por otra, para que una que falla no tape a las demás. Son pocas consultas: la clave tiene un límite diario."""
    traidas = 0
    for nid, materias in _en_turno(faltan, dia)[:CHILENAS * 2]:
        if traidas >= CHILENAS:
            break
        _, tipo, numero = nid.split("/")
        numero, _, anio = numero.partition("-")
        aviso(nid)
        try:
            r = buscar_norma_cl({"ley": "ley", "dl": "decreto ley"}[tipo], numero, anio or None)
            # Solo la norma exacta: el buscador también devuelve las que la mencionan
            x = next((x for x in r.get("resultados") or [] if x["norma_id_sugerido"] == f"cl/{tipo}/{numero}" and (not anio or str(x["fecha_publicacion"] or "").startswith(anio))), None)
            if not x:
                inf.avisos.append(f"`{nid}`: LeyChile no la encontró por su número.")
                continue
            materias = materias or ["materia/general"]
            asegurar_materias(vault, materias)
            d = ingestar_norma_externa(vault, pais="cl", id_norma=x["id_norma"], norma_id=nid, materias=materias, bcn_api_key=_bcn_key())
            traidas += 1
            inf.nuevas.append({"norma_id": d["norma_id"], "titulo": d["titulo"], "articulos": d["articulos_escritos"], "fuente": d["fuente_oficial"]})
        except (RuntimeError, ValueError, OSError) as e:
            inf.avisos.append(f"`{nid}`: no se pudo traer ({str(e)[:160]}).")
            if _no_responde(e):
                break
        time.sleep(pausa)


def ejecutar(db: Path, vault: Path, recetas: Path | None = None, pausa: float = 1.5, solo: str | None = None, aviso: Callable[[str], None] = lambda s: None,
             fuentes: Path | None = None, copias: Path | None = None, minutos: float | None = None, dia: int | None = None,
             propuestas: set[str] | None = None) -> Informe:
    """`fuentes` es la carpeta con un archivo por país (`colombia.yaml`); `copias`, dónde guardar las páginas que se bajan (una carpeta temporal si no se dice).

    Con `minutos`, pasado ese tiempo no empieza otra norma y el informe dice cuántas faltaron; `dia` decide por cuál se empieza.
    Con `propuestas` (las normas que ya se propusieron, para no repetirlas) y la clave de LeyChile, suma normas chilenas citadas que faltan."""
    inf = Informe()
    limite = time.monotonic() + minutos * 60 if minutos is not None else None
    fallos: Counter[str] = Counter()
    saltadas: Counter[str] = Counter()
    sin_tiempo = 0

    def anotar(sitio: str, e: BaseException | None = None) -> None:
        fallos[sitio] = fallos[sitio] + 1 if _no_responde(e) else 0

    con_receta: dict[str, dict[str, Any]] = {}
    for pais in ARCHIVOS if fuentes else ():
        if (fuentes / f"{pais}.yaml").exists():
            con_receta |= cargar(fuentes / f"{pais}.yaml")
    conn = sqlite3.connect(db)
    try:
        normas = [json.loads(p) for (p,) in conn.execute("SELECT payload_json FROM normas ORDER BY id")]
        sin_clave = 0
        for n in _en_turno(normas, date.today().toordinal() if dia is None else dia) if minutos is not None and not solo else normas:
            nombre = n["id"].replace("/", "-")
            receta = con_receta.get(nombre) if not solo or n["id"] == solo else None
            o = origen_de(n) if not receta and (not solo or n["id"] == solo) else None
            if not receta and not o:
                continue
            if (receta and "id_bcn" in receta or o and o[0] == "bcn_cl") and not _bcn_key():
                sin_clave += 1
                continue
            sitio = urlsplit(direccion(receta)).netloc if receta else o[0]
            if fallos[sitio] >= FALLOS_SEGUIDOS:
                saltadas[sitio] += 1
                continue
            if limite is not None and time.monotonic() >= limite:
                sin_tiempo += 1
                continue
            if receta:
                aviso(n["id"])
                with tempfile.TemporaryDirectory() as tmp:
                    carpeta = copias / nombre if copias else Path(tmp)
                    try:
                        descargar(con_receta[nombre], carpeta, pausa)
                        _comparar_receta(conn, vault, nombre, con_receta[nombre], n, carpeta, inf)
                        inf.revisadas.append(n["id"])
                        anotar(sitio)
                    except (RuntimeError, ValueError, OSError) as e:
                        anotar(sitio, e)
                        inf.avisos.append(f"`{n['id']}`: no se pudo comparar ({str(e)[:300]}).")
                continue
            aviso(n["id"])
            try:
                for fuente in conector(o[0]).obtener(**o[1]):
                    _comparar(conn, vault, n, fuente, inf)
                    inf.revisadas.append(n["id"])
                anotar(sitio)
            except (RuntimeError, ValueError, OSError) as e:
                anotar(sitio, e)
                inf.avisos.append(f"`{n['id']}`: no se pudo consultar ({str(e)[:160]}).")
            time.sleep(pausa)  # las fuentes son de todos
        if sin_clave:
            inf.avisos.append(f"{sin_clave} normas de Chile no se compararon: falta la clave gratuita de LeyChile (secreto `{BCN_ENV}` del repositorio).")
        inf.avisos += [f"{sitio} no responde desde este servidor: {k} normas más quedaron sin comparar." for sitio, k in saltadas.items()]
        if sin_tiempo:
            inf.avisos.append(f"No alcanzó el tiempo para {sin_tiempo} normas. Las próximas noches empiezan por otras, así que les llegará su turno.")
        chilenas = _citadas_cl(conn, vault, propuestas) if propuestas is not None and not solo and _bcn_key() else []
    finally:
        conn.close()
    _traer_chilenas(chilenas, vault, date.today().toordinal() if dia is None else dia, pausa, inf, aviso)
    hay = {n["id"] for n in normas}
    traidas = 0
    for r in [] if solo else _pendientes(recetas):
        nid = str(r["norma"])
        if nid in hay or (vault / "normas" / nid.replace("/", "-") / "norma.md").exists() or traidas >= MAX_NUEVAS:
            continue
        if not conector(str(r["conector"])).oficial:
            inf.avisos.append(f"`{nid}`: `{r['conector']}` no es una fuente oficial. Se importa a mano.")
            continue
        aviso(nid)
        try:
            res = importar(vault, str(r["conector"]), dict(r.get("opciones") or {}), materias=r.get("materias"))
            traidas += len(res["detalle"])
            inf.nuevas += [{"norma_id": d["norma_id"], "titulo": d["titulo"], "articulos": d["articulos_escritos"], "fuente": d["fuente_oficial"]} for d in res["detalle"]]
            inf.avisos += [f"`{nid}`: {x['error'][:200]}" for x in res["errores"]]
        except (RuntimeError, ValueError, OSError) as e:
            inf.avisos.append(f"`{nid}`: no se pudo traer ({str(e)[:160]}).")
        time.sleep(pausa)
    return inf
