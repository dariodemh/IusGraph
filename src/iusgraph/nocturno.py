"""Extractor nocturno: compara lo publicado con su fuente oficial y trae las normas pendientes de `recetas.yaml`.

Lo ejecuta GitHub cada noche (`.github/workflows/nocturno.yml`). No publica nada por sí solo: deja los archivos en
`vault/` y un informe, y con eso se abre un pull request que revisan los agentes.

Solo entran fuentes que se pueden consultar desde un servidor. El SPIJ del Perú tiene que correr en una computadora con
su propia conexión, así que sus normas las repasan los agentes de cada persona.
"""

from __future__ import annotations

import json
import re
import sqlite3
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import yaml

from .conectores import conector
from .conectores.base import NormaFuente
from .consolidacion import slug_numero
from .fuentes_vivo import BCN_ENV, _bcn_key, _sin_rotulo_final
from .ingesta_externa import _dump_md, importar

MAX_CAMBIOS = .4  # si difiere más que esto, lo que cambió es la página y no la ley: se avisa y no se escribe nada
MAX_NUEVAS = 3  # normas nuevas por noche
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
            lineas += ["", "La fecha desde la que rige cada cambio sale de las notas de la fuente cuando la dicen; si no, es la de actualización de la página. Compruébala antes de aceptar."]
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


def _rige_desde(notas: Iterable[str], anterior: str, version: str | None) -> str:
    """La última fecha que dan las notas de la fuente; si no hay, la de la página. Siempre después de la versión anterior."""
    fechas = []
    for d, m, a in re.findall(r"(\d{1,2})\s+de\s+([a-z]+)\s+de\s+(\d{4})", " ".join(notas).lower()):
        try:
            fechas.append(date(int(a), _MESES[m], int(d)).isoformat())
        except (KeyError, ValueError):
            continue
    minimo = (date.fromisoformat(anterior) + timedelta(days=1)).isoformat()
    posibles = [f for f in fechas if minimo <= f <= date.today().isoformat()]
    return max(posibles) if posibles else max(minimo, version or date.today().isoformat())


def origen_de(norma: dict[str, Any]) -> tuple[str, dict[str, Any]] | None:
    """Conector y opciones con que se consulta una norma ya guardada, o None si su fuente no se puede leer desde un servidor."""
    o = norma.get("origen_datos")
    if isinstance(o, dict) and o.get("conector"):
        return (str(o["conector"]), dict(o.get("opciones") or {})) if conector(str(o["conector"])).oficial else None
    url = str(norma.get("fuente_oficial") or "")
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
        desde = _rige_desde(a.notas, str(g["vigente_desde"]), fuente.version_a)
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


def ejecutar(db: Path, vault: Path, recetas: Path | None = None, pausa: float = 1.5, solo: str | None = None, aviso: Callable[[str], None] = lambda s: None) -> Informe:
    inf = Informe()
    conn = sqlite3.connect(db)
    try:
        normas = [json.loads(p) for (p,) in conn.execute("SELECT payload_json FROM normas ORDER BY id")]
        sin_clave = 0
        for n in normas:
            o = origen_de(n) if not solo or n["id"] == solo else None
            if not o:
                continue
            if o[0] == "bcn_cl" and not _bcn_key():
                sin_clave += 1
                continue
            aviso(n["id"])
            try:
                for fuente in conector(o[0]).obtener(**o[1]):
                    _comparar(conn, vault, n, fuente, inf)
                    inf.revisadas.append(n["id"])
            except (RuntimeError, ValueError, OSError) as e:
                inf.avisos.append(f"`{n['id']}`: no se pudo consultar ({str(e)[:160]}).")
            time.sleep(pausa)  # las fuentes son de todos
        if sin_clave:
            inf.avisos.append(f"{sin_clave} normas de Chile no se compararon: falta la clave gratuita de LeyChile (secreto `{BCN_ENV}` del repositorio).")
    finally:
        conn.close()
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
