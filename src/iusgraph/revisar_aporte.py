"""Revisión automática de un aporte: qué está bien, qué falta y cómo arreglarlo, escrito para quien lo envió.

Lee los archivos del aporte como datos, los coteja con la base publicada y, cuando se puede, con la fuente oficial.
Recomienda; no aprueba ni cierra nada. La usa `.github/workflows/revisar-aportes.yml` en cada pull request:

    python -m iusgraph.revisar_aporte --pr 123 --db iusgraph.db --comentar
    python -m iusgraph.revisar_aporte --archivos carpeta --db iusgraph.db
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import sqlite3
import subprocess
import sys
import urllib.request
from datetime import date
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Callable

import yaml

from .avisos import es_oficial, plano, revisar

MARCA = "<!-- revision-automatica -->"
MAX_ARCHIVOS = 120
_ART = re.compile(r"[a-z]{2}(?:/[a-z0-9.\-]+){2,4}/art/[a-z0-9.\-]+@\d{4}-\d{2}-\d{2}")
_RESUMEN = re.compile(r"(?i)\b(?:este art[íi]culo (?:establece|regula|dispone|se[ñn]ala)|en resumen|en s[íi]ntesis|resumen del art[íi]culo|\[\.\.\.\]|\(contin[úu]a\)|texto (?:abreviado|resumido))")
_NOTA_EDITOR = re.compile(r"(?i)\(\*+\)\s*(?:art[íi]culo|numeral|p[áa]rrafo|literal|inciso)|CONCORDANCIAS?:|cuyo texto es el siguiente|<(?:Art[íi]culo|Inciso) (?:modificado|adicionado)|^\W*nota (?:aclaratoria|del editor)")


class Base:
    """Lo que hace falta de la base publicada."""

    def __init__(self, ruta: Path):
        self.ruta = Path(ruta)
        self.c = sqlite3.connect(f"file:{self.ruta.as_posix()}?mode=ro", uri=True)
        self.c.row_factory = sqlite3.Row
        self.materias = {r[0] for r in self.c.execute("SELECT id FROM materias")}

    def norma(self, nid: str) -> bool:
        return bool(self.c.execute("SELECT 1 FROM normas WHERE id = ?", (nid,)).fetchone())

    def linaje(self, lid: str) -> bool:
        return bool(self.c.execute("SELECT 1 FROM articulos WHERE linaje_id = ? LIMIT 1", (lid,)).fetchone())

    def articulo(self, aid: str) -> dict[str, Any] | None:
        r = self.c.execute("SELECT id, contenido_md, vigente_desde, vigente_hasta, estado, linaje_id FROM articulos WHERE id = ?", (aid,)).fetchone()
        return dict(r) if r else None

    def relacion(self, rid: str, o: str, d: str, tipo: str) -> dict[str, Any] | None:
        r = (self.c.execute("SELECT * FROM aristas WHERE origen_id = ? AND destino_id = ? AND tipo = ? AND coalesce(estado, '') <> 'suprimida' ORDER BY id = ? DESC", (o, d, tipo, rid)).fetchone()
             or self.c.execute("SELECT * FROM aristas WHERE id = ?", (rid,)).fetchone())
        return dict(r) if r else None

    def conflicto(self, a: str, b: str) -> dict[str, Any] | None:
        r = self.c.execute("SELECT * FROM antinomias WHERE (norma_a_id = ? AND norma_b_id = ?) OR (norma_a_id = ? AND norma_b_id = ?)", (a, b, b, a)).fetchone()
        return dict(r) if r else None

    def versiones(self, aid: str) -> list[dict[str, Any]]:
        return [dict(r) for r in self.c.execute("SELECT id, contenido_md, vigente_desde, vigente_hasta, estado, linaje_id FROM articulos WHERE linaje_id = ? ORDER BY vigente_desde DESC",
                                                 (aid.split("@")[0].replace("/art/", "/prov/"),))]


class Informe:
    def __init__(self) -> None:
        self.puntos: list[dict[str, str]] = []

    def __call__(self, estado: str, que: str, como: str = "") -> None:
        p = {"estado": estado, "que": que, "como": como}
        if p not in self.puntos:
            self.puntos.append(p)

    def cuenta(self, estado: str) -> int:
        return sum(p["estado"] == estado for p in self.puntos)

    @property
    def recomendacion(self) -> str:
        return ("corregir" if self.cuenta("falta") else "mirar" if self.cuenta("duda") else "aceptar" if self.cuenta("bien") else "repetido" if self.puntos else "aparte")


def _cuerpo(texto: str) -> str:
    """El texto sin el encabezado «Artículo 5.- Título», que cada fuente escribe a su modo."""
    return re.sub(r"^\W*(?:Art(?:[íi]culo|\.)\s+[^\n]{0,200}\n+)", "", texto.strip())


def _diferencia(nuestro: str, suyo: str) -> tuple[float, str, str]:
    # «7o», «7 o» y «7º» son la misma escritura
    a, b = (re.sub(r"(\d) ?[oº°]\b", r"\1o", plano(_cuerpo(t))).split() for t in (nuestro, suyo))
    s = SequenceMatcher(None, a, b, autojunk=False)
    for op, i, j, k, m in s.get_opcodes():
        if op != "equal":
            return s.ratio(), " ".join(a[max(0, i - 4): j + 4][:40]), " ".join(b[max(0, k - 4): m + 4][:40])
    return 1.0, "", ""


def _signos(nuestro: str, suyo: str) -> tuple[str, str] | None:
    """Dónde se separan dos textos con las mismas palabras: puntuación, tildes o mayúsculas."""
    a, b = (re.sub(r"[*_#>|\\\s]+", " ", _cuerpo(t)).strip().split(" ") for t in (nuestro, suyo))
    if "".join(a) == "".join(b):
        return None  # solo cambian los espacios
    for op, i, j, k, m in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op != "equal":
            return " ".join(a[max(0, i - 4): j + 4][:30]), " ".join(b[max(0, k - 4): m + 4][:30])
    return None


def _articulo(a: dict[str, Any], base: Base, di: Informe, fuente: str, hoy: date) -> None:
    aid, texto = str(a.get("id") or ""), str(a.get("contenido_md") or "")
    if not _ART.fullmatch(aid):
        return di("falta", f"El identificador `{aid[:120]}` no tiene la forma esperada.", "Escríbalo como `pe/ley/27287/art/10@2009-04-23`: norma, artículo y el día desde el que rige ese texto.")
    if len(plano(texto).split()) < 4 and a.get("estado") != "DEROGADO":
        return di("falta", f"`{aid}` llega sin texto.", "Agregue el texto completo del artículo, copiado de la fuente oficial.")
    if a.get("linaje_id") and "/prov/" not in str(a["linaje_id"]):
        di("falta", f"El `linaje_id` de `{aid}` debe usar `/prov/`.", f"Cámbielo por `{aid.split('@')[0].replace('/art/', '/prov/')}`.")
    if malas := [m for m in a.get("materias") or [] if m not in base.materias]:
        di("falta", f"`{aid}` usa materias que no existen: {', '.join(map(str, malas[:5]))}.", "Use los identificadores que ya existen, como `materia/societario`, o quite ese campo: se completa al aceptar.")
    if not (fuente or a.get("fuente_oficial") or a.get("url_oficial")):
        di("falta", f"`{aid}` no dice de qué fuente oficial sale.", "Agregue `fuente_oficial` con el nombre de la fuente y el número o enlace de la norma.")
    if _RESUMEN.search(texto):
        di("falta", f"El texto de `{aid}` parece un resumen o está cortado: «{_RESUMEN.search(texto).group(0)}».", "Copie el texto oficial completo, sin resumir ni saltar partes.")
    if m := _NOTA_EDITOR.search(texto):
        di("duda", f"En el texto de `{aid}` hay algo que parece una nota del editor: «{texto[max(0, m.start() - 20): m.end() + 60].strip()}».", "Si es una nota de la fuente y no parte de la ley, quítela del texto.")
    if a.get("vigente_desde") == hoy.isoformat():
        di("duda", f"`{aid}` dice que rige desde hoy.", "Compruebe que sea la fecha de vigencia y no la del día en que se copió.")
    if not base.norma(aid.split("/art/")[0]):
        return di("duda", f"La norma de `{aid}` todavía no está en IusGraph.", "Conviene traerla completa desde su fuente oficial, en vez de artículo por artículo.")
    versiones = base.versiones(aid)
    igual = next((v for v in versiones if v["id"] == aid), None)
    if igual:
        r, nuestro, suyo = _diferencia(igual["contenido_md"], texto)
        if r == 1.0:
            if signos := _signos(igual["contenido_md"], texto):
                return di("duda", f"`{aid}` ya está publicado con las mismas palabras. Cambian los signos, las tildes o las mayúsculas. Publicado: «…{signos[0]}…». Llega: «…{signos[1]}…».",
                          "Quien revise mirará cuál coincide con la fuente oficial.")
            return di("nota", f"`{aid}` ya está publicado con el mismo texto.", "No hace falta enviarlo.")
        return di("falta" if r < 0.97 else "duda", f"`{aid}` ya está publicado y el texto que llega es distinto. Publicado: «…{nuestro}…». Llega: «…{suyo}…».",
                  "Vuelva a compararlo con la fuente oficial. Si el equivocado es el nuestro, indique la frase exacta y el enlace donde se ve.")
    if versiones:
        if mismo := next((v for v in versiones if _diferencia(v["contenido_md"], texto)[0] == 1.0), None):
            return di("falta", f"Ese texto ya está publicado como `{mismo['id']}`, con otra fecha.", "Compruebe desde qué día rige: la fecha de vigencia no siempre es la de publicación.")
        return di("duda", f"`{aid}` sería una redacción nueva: la más reciente publicada es la del {versiones[0]['vigente_desde']}.", "Indique qué norma hizo el cambio y desde qué día rige, con la frase que lo dice.")
    di("duda", f"`{aid}` no estaba en una norma que ya tenemos.", "Compruebe el número del artículo en la fuente oficial.")


def _arista(a: dict[str, Any], base: Base, di: Informe, nuevos: dict[str, str]) -> None:
    o, d, tipo = str(a.get("origen_id") or ""), str(a.get("destino_id") or ""), a.get("tipo")
    nombre, ancla = f"{tipo}: `{o}` → `{d}`", str(a.get("ancla_texto") or "")
    if ya := base.relacion(str(a.get("id") or ""), o, d, str(tipo)):
        if (ya["origen_id"], ya["destino_id"], ya["tipo"]) != (o, d, tipo):
            di("falta", f"El identificador `{a.get('id')}` ya lo usa otra relación publicada: {ya['tipo']}: `{ya['origen_id']}` → `{ya['destino_id']}`.", "Cambie el identificador; si no, la reemplazaría.")
        elif not ancla or plano(ancla) == plano(ya["ancla_texto"] or ""):
            return di("nota", f"{nombre} ya está publicada.", "No hace falta enviarla.")
        else:
            di("duda", f"{nombre} ya está publicada con otra frase: «{(ya['ancla_texto'] or 'sin frase')[:140]}».", "Quien revise verá cuál la demuestra mejor.")
    if "/art/" not in o or "/art/" not in d:
        di("falta", f"{nombre} une normas enteras.", "Señale el artículo de cada una: la relación se muestra entre artículos.")
    for x in (o, d):
        if "/art/" in x and x not in nuevos and not base.articulo(x):
            v = base.versiones(x)
            di("falta", f"No existe `{x}`.", f"La versión publicada es `{v[0]['id']}`." if v else "Busque el artículo en el sitio y copie su identificador, o envíe también la norma que falta.")
    if not ancla:
        return di("falta", f"{nombre} no trae la frase que la demuestra.", "Agregue en `ancla_texto` la frase del artículo que nombra al otro, copiada tal cual.")
    lado = d if a.get("ancla_en") == "destino" else o
    propio = nuevos.get(lado) or (base.articulo(lado) or {}).get("contenido_md")
    if propio is None:
        return
    if plano(ancla) in plano(propio):
        di("bien", f"La frase de {nombre} está en el artículo.")
    else:
        otro = nuevos.get(o if lado == d else d) or (base.articulo(o if lado == d else d) or {}).get("contenido_md") or ""
        di("falta", f"La frase «{ancla[:140]}» no está en `{lado}`.", "Está en el otro artículo: cambie `ancla_en`." if plano(ancla) in plano(otro) else "Cópiela tal cual, sin resumir ni unir partes separadas.")


def _wiki(ruta: str, texto: str, base: Base, di: Informe) -> None:
    from .wiki import revisar_citas

    try:
        _, cabeza, cuerpo = texto.split("---", 2)
        fm = yaml.safe_load(cabeza)
    except (ValueError, yaml.YAMLError) as e:
        return di("falta", f"No se puede leer el encabezado de `{ruta}`: {str(e)[:150]}", "Revise que empiece y termine con `---` y que las comillas estén cerradas.")
    # las citas de una página van sin fecha: valen contra la redacción vigente
    def texto_de(i: str) -> str | None:
        x = base.articulo(i) if "@" in i else next(iter(base.versiones(i)), None)
        return x["contenido_md"] if x else None

    errores = revisar_citas(cuerpo, fm.get("citas"), texto_de)
    for x in errores[:12]:
        di("falta", x, "Copie la frase tal cual del artículo publicado, o quite la afirmación que la necesita.")
    if not errores:
        di("bien", f"Las citas de `{ruta}` coinciden con los artículos." if fm.get("citas") else f"`{ruta}` se puede leer.")
    if not fm.get("citas"):
        di("falta", f"`{ruta}` no trae citas.", "Agregue en `citas` cada artículo que menciona, con una frase suya copiada tal cual.")


_LECTOR = re.compile(r"src/iusgraph/conectores/jurisprudencia/([a-z]{2}_[a-z0-9_]+)\.py$")
_MUESTRA = re.compile(r"tests/muestras/jurisprudencia/([a-z0-9_]+)/([^/]+)/esperado\.yaml$")


def _lectores_de_jurisprudencia(archivos: dict[str, str], di: Informe) -> None:
    """Un lector de tercero se mira como texto. Nunca se ejecuta aquí."""
    import ast

    from .conectores.jurisprudencia import revisar_codigo

    muestras: dict[str, int] = {}
    for ruta, texto in archivos.items():
        if m := _MUESTRA.match(ruta):
            try:
                e = yaml.safe_load(texto) or {}
            except yaml.YAMLError:
                e = {}
            if vacios := [k for k in ("numero", "fecha", "expediente", "decision_empieza", "decision_termina") if not e.get(k)]:
                di("falta", f"A `{ruta}` le falta: {', '.join(vacios)}.", "Cópielo de la página oficial, no de lo que dice el lector.")
            else:
                muestras[m[1]] = muestras.get(m[1], 0) + 1
    for ruta, texto in archivos.items():
        if not (m := _LECTOR.match(ruta)):
            continue
        fallas = revisar_codigo(texto)
        for f in fallas[:10]:
            di("falta", f"`{m[1]}.py`. {f}", "La guía está en docs/SUMAR_JURISPRUDENCIA.md.")
        dominios: list[str] = []
        try:
            for n in ast.walk(ast.parse(texto)):
                if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "dominios" for t in n.targets):
                    dominios = [str(x) for x in ast.literal_eval(n.value)]
        except (SyntaxError, ValueError, TypeError):
            dominios = []
        ajenos = [d for d in dominios if not es_oficial(f"https://{d}/", m[1][:2])]
        if not dominios:
            di("falta", f"`{m[1]}.py` no dice de qué sitios baja.", "Escriba `dominios` con los nombres, sin variables.")
        elif ajenos:
            di("duda", f"`{m[1]}.py` baja de {', '.join(ajenos)}, que no figura entre los sitios oficiales de ese país.", "Explique en el pull request por qué es la fuente oficial.")
        if not fallas and dominios and not ajenos:
            di("bien", f"`{m[1]}.py` solo lee texto y baja de {', '.join(dominios)}.")
        if muestras.get(m[1], 0) < 3:
            di("nota", f"`{m[1]}` trae {muestras.get(m[1], 0)} sentencias de muestra en este aporte.", "Hacen falta tres en total. Se crean con `python scripts/jurisprudencia.py muestra`.")
        di("duda", f"Alguien tiene que leer `{m[1]}.py` completo y mirar si el sitio permite bajar sus páginas con un programa.")


def revisar_archivos(archivos: dict[str, str], base: Base, *, leer_fuente: Callable[[str], str] | None = None, hoy: date | None = None) -> Informe:
    di, hoy = Informe(), hoy or date.today()
    datos: list[tuple[str, dict[str, Any]]] = []
    for ruta, texto in archivos.items():
        if not ruta.startswith("proposals/"):
            continue
        try:
            d = json.loads(texto)
            if not isinstance(d, dict):
                raise ValueError("no es un objeto")
            datos.append((ruta, d))
        except ValueError as e:
            di("falta", f"No se puede leer `{ruta}`: {str(e)[:120]}", "Compruebe que sea un JSON válido.")
    arts: list[tuple[dict[str, Any], str]] = []
    aristas: list[dict[str, Any]] = []
    for ruta, d in datos:
        tipo, ent, fuente = d.get("tipo_propuesta"), d.get("entidad") or {}, str(d.get("fuente_oficial") or "")
        if tipo == "aviso":
            for p in revisar(base.ruta, d.get("aviso") or {}, leer_fuente)["puntos"]:
                di({"nota": "duda"}.get(p["estado"], p["estado"]), p["es"])
        elif tipo == "articulo":
            arts.append((ent, fuente))
        elif tipo == "lote_articulos":
            arts += [(a, fuente) for a in d.get("articulos") or []]
        elif tipo == "arista":
            aristas.append(ent)
        elif tipo == "lote_aristas":
            aristas += [e for x in d.get("acciones") or [] for e in x.get("entradas") or []] + list(d.get("aristas") or [])
        elif tipo == "antinomia" and (ya := base.conflicto(str(ent.get("norma_a_id")), str(ent.get("norma_b_id")))):
            di("nota", f"Ese conflicto ya está publicado: «{ya['titulo']}».", "Si quiere corregirlo, envíe un aviso que diga qué parte está mal.")
        elif tipo == "antinomia":
            for lado in ("norma_a_id", "norma_b_id"):
                x = str(ent.get(lado) or "")
                if "/art/" not in x:
                    di("falta", f"El conflicto señala una norma entera: `{x}`.", "Indique el artículo exacto de cada lado.")
                elif not base.articulo(x):
                    v = base.versiones(x)
                    di("falta", f"No existe `{x}`.", f"La versión publicada es `{v[0]['id']}`." if v else "Envíe también la norma que falta.")
            di("duda", "Un conflicto entre normas lo tiene que valorar alguien que conozca la materia.")
        elif tipo == "jurisprudencia":
            if not fuente and not ent.get("url_oficial"):
                di("falta", f"`{ent.get('id')}` no dice de dónde sale.", "Agregue el enlace o el número de la resolución en su fuente oficial.")
            for x in ent.get("articulos_vinculados") or []:
                if not base.articulo(str(x)):
                    di("falta", f"No existe `{x}`, citado por `{ent.get('id')}`.", (f"La versión publicada es `{v[0]['id']}`." if (v := base.versiones(str(x))) else "Quítelo o envíe también esa norma."))
            for c in ent.get("citas_articulos") or []:
                lin = str(c.get("linaje_id") or "") if isinstance(c, dict) else ""
                if lin and not base.linaje(lin):
                    di("falta", f"`{ent.get('id')}` cita `{lin}`, que no existe.", "Compruebe el número del artículo o quite esa cita.")
            di("duda", f"Falta comparar el resumen de `{ent.get('id')}` con la resolución original.")
        elif str(tipo).startswith("solicitud_norma"):
            nid = str(ent.get("norma_id") or ent.get("id") or "")
            if base.norma(nid):
                di("nota", f"`{nid}` ya está publicada.", "Si le falta algo, diga qué artículo.")
            else:
                di("duda", f"Se pide traer completa `{nid}`: {str(ent.get('titulo') or '')[:160]}.")
            if not (ent.get("spij_id") or ent.get("url") or ent.get("id_norma") or fuente):
                di("falta", f"La solicitud de `{nid}` no dice dónde está la norma.", "Agregue su número en la fuente oficial o el enlace.")
        elif tipo == "observacion":
            x = str(ent.get("target_id") or "")
            if not (base.articulo(x) or base.norma(x) or base.versiones(x)):
                di("falta", f"La observación apunta a `{x}`, que no existe.", "Copie el identificador del artículo o de la norma desde el sitio.")
            else:
                di("duda", f"Observación sobre `{x}`: la tiene que leer una persona.")
        else:
            di("falta", f"`{ruta}` no dice qué propone.", "Complete `tipo_propuesta`: articulo, lote_aristas, aviso…")
    _lectores_de_jurisprudencia(archivos, di)
    nuevos = {str(a.get("id")): str(a.get("contenido_md") or "") for a, _ in arts}
    for a, fuente in arts:
        _articulo(a, base, di, fuente, hoy)
    quitadas = [a for a in aristas if a.get("estado") == "suprimida"]
    reemplazos = [a for a in quitadas if str(a.get("motivo_supresion") or "").startswith("Reclasificada por el agente")]
    if reemplazos:
        n = len(reemplazos)
        di("nota", f"{n} {'relación detectada por el programa queda reemplazada' if n == 1 else 'relaciones detectadas por el programa quedan reemplazadas'} por las que envía.", "No tiene que hacer nada.")
    for a in quitadas:
        if a not in reemplazos:
            di("duda", f"Se pide quitar la relación `{a.get('id')}`: {str(a.get('motivo_supresion') or 'sin motivo')[:200]}")
    for a in aristas:
        if a in quitadas:
            continue
        _arista(a, base, di, nuevos)
    for ruta, texto in archivos.items():
        if ruta.startswith("vault/wiki/") and ruta.endswith(".md"):
            _wiki(ruta, texto, base, di)
        elif re.match(r"vault/normas/[^/]+/(?!norma\.md)[^/]+\.md$", ruta):
            try:
                _, cabeza, cuerpo = texto.split("---", 2)
                fm = yaml.safe_load(cabeza)
            except (ValueError, yaml.YAMLError) as e:
                di("falta", f"No se puede leer `{ruta}`: {str(e)[:120]}", "Revise el encabezado entre `---`.")
                continue
            _articulo({**fm, "contenido_md": cuerpo.strip(), "materias": fm.get("materias"), "url_oficial": "ficha"}, base, di, "ficha", hoy)
    return di


_TITULOS = (("falta", "Falta corregir"), ("duda", "Lo tiene que mirar alguien"), ("bien", "Comprobado"), ("nota", "Para tener en cuenta"))
_INICIO = {"corregir": "Gracias por el aporte. Antes de aceptarlo hay que corregir lo que sigue.",
           "mirar": "Gracias por el aporte. No encontré errores; quedan puntos que un programa no puede decidir.",
           "repetido": "Gracias por el aporte. Lo que trae ya está publicado, así que no hay nada que agregar.",
           "aparte": "Gracias por el aporte. Trae cambios que esta revisión no lee, como fichas de normas o código, así que los tiene que mirar una persona.",
           "aceptar": "Gracias por el aporte. Todo lo que se puede comprobar de forma automática está bien."}


def _seguro(s: str) -> str:
    """Los mensajes repiten texto del aporte: sin menciones, sin HTML y sin enlaces."""
    return re.sub(r"\s+", " ", s).replace("@", "@\u200b" if not re.search(r"@\d{4}-", s) else "@").replace("<", "&lt;").replace("](", "] (").strip()


def comentario(di: Informe) -> str:
    lineas = [MARCA, f"**Revisión automática.** {_INICIO[di.recomendacion]}", ""]
    for estado, titulo in _TITULOS:
        puntos = [p for p in di.puntos if p["estado"] == estado]
        if not puntos:
            continue
        lineas += [f"**{titulo}** ({len(puntos)})", ""]
        for p in puntos[:15]:
            lineas.append(f"- {_seguro(p['que'])}" + (f" {_seguro(p['como'])}" if p["como"] else ""))
        if len(puntos) > 15:
            lineas.append(f"- Y {len(puntos) - 15} más del mismo tipo.")
        lineas.append("")
    lineas.append("Esta revisión recomienda y no decide. Se repite cada vez que el aporte cambia.")
    return "\n".join(lineas)


# ---------------------------------------------------------------------------------------------- GitHub y fuentes
def leer_pagina(url: str) -> str:
    """Texto de una página oficial. Solo sigue redirecciones hacia otra fuente oficial del mismo país."""
    import html

    pais = next((p for p in ("pe", "co", "cl", "ca", "es", "ue", "mx", "it", "us") if es_oficial(url, p)), "")
    if not pais:
        raise ValueError("no es una fuente oficial")

    class Mismo(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
            if not es_oficial(newurl, pais):
                raise ValueError("la página lleva a otro sitio")
            return super().redirect_request(req, fp, code, msg, headers, newurl)

    with urllib.request.build_opener(Mismo).open(urllib.request.Request(url, headers={"User-Agent": "IusGraph/1.5 (revision de aportes)"}), timeout=25) as r:
        crudo = r.read(6_000_000)
        juego = r.headers.get_content_charset() or ("utf-8" if b"utf-8" in crudo[:3000].lower() else "cp1252")
    t = re.sub(r"(?is)<(script|style).*?</\1>", " ", crudo.decode(juego, "replace"))
    return html.unescape(re.sub(r"<[^>]+>", " ", t))


def _gh(ruta: str, metodo: str = "GET", cuerpo: dict[str, Any] | None = None, crudo: bool = False) -> Any:
    req = urllib.request.Request(f"https://api.github.com{ruta}", method=metodo, data=json.dumps(cuerpo).encode() if cuerpo else None, headers={
        "Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}", "User-Agent": "IusGraph", "Accept": "application/vnd.github.raw" if crudo else "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        t = r.read(3_000_000)
    return t.decode("utf-8", "replace") if crudo else json.loads(t or b"null")


def del_pr(repo: str, n: int) -> dict[str, str]:
    pr, archivos = _gh(f"/repos/{repo}/pulls/{n}"), []
    for pagina in (1, 2):
        archivos += _gh(f"/repos/{repo}/pulls/{n}/files?per_page=100&page={pagina}")
    utiles = [f["filename"] for f in archivos if f["status"] != "removed" and re.match(r"(?:proposals/[\w.\-]+\.json|vault/[\w./\-]+\.md|src/iusgraph/conectores/jurisprudencia/\w+\.py|tests/muestras/jurisprudencia/[\w./\-]+\.yaml)$", f["filename"])][:MAX_ARCHIVOS]
    origen = pr["head"]["repo"]["full_name"] if pr["head"].get("repo") else repo
    return {f: _gh(f"/repos/{origen}/contents/{f}?ref={pr['head']['sha']}", crudo=True) for f in utiles}


def comentar(repo: str, n: int, texto: str) -> None:
    """Un solo comentario por aporte: si ya hay uno de esta revisión, se actualiza."""
    previo = next((c for c in _gh(f"/repos/{repo}/issues/{n}/comments?per_page=100") if str(c["body"]).startswith(MARCA) and c["user"]["type"] == "Bot"), None)
    _gh(f"/repos/{repo}/issues/comments/{previo['id']}" if previo else f"/repos/{repo}/issues/{n}/comments", "PATCH" if previo else "POST", {"body": texto[:60000]})


def _cambiados(carpeta: Path) -> set[str] | None:
    """En una copia de git, solo lo que cambia respecto de la rama principal. Fuera de git, todo."""
    def git(*args: str) -> str | None:
        r = subprocess.run(["git", "-C", str(carpeta), "-c", "core.quotepath=off", *args], capture_output=True, text=True, encoding="utf-8")
        return r.stdout.strip() if r.returncode == 0 else None

    base = next((b for r in ("upstream/main", "origin/main", "main") if (b := git("merge-base", "HEAD", r))), None)
    if not base:
        return None
    return set((git("diff", "--name-only", "--relative", "--diff-filter=d", base) or "").splitlines()) | set((git("ls-files", "--others", "--exclude-standard") or "").splitlines())


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--db", type=Path, required=True)
    p.add_argument("--pr", type=int)
    p.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""))
    p.add_argument("--archivos", type=Path, help="carpeta con proposals/ y vault/, para revisar antes de enviar")
    p.add_argument("--comentar", action="store_true")
    a = p.parse_args(argv)
    if a.archivos:
        cambiados = _cambiados(a.archivos)
        archivos = {f.relative_to(a.archivos).as_posix(): f.read_text(encoding="utf-8") for r in ("proposals", "vault", "src/iusgraph/conectores/jurisprudencia", "tests/muestras/jurisprudencia")
                    for f in sorted((a.archivos / r).rglob("*")) if f.suffix in (".json", ".md", ".py", ".yaml")
                    and (cambiados is None or f.relative_to(a.archivos).as_posix() in cambiados)}
    else:
        archivos = del_pr(a.repo, a.pr)
    if not archivos:
        print("Este aporte no trae normas ni propuestas: no hay nada que comparar.")
        return 0
    base = Base(a.db)
    with contextlib.closing(base.c):
        texto = comentario(revisar_archivos(archivos, base, leer_fuente=leer_pagina))
    print(texto)
    if a.comentar and a.pr:
        comentar(a.repo, a.pr, texto)
    return 0


if __name__ == "__main__":
    sys.exit(main())
