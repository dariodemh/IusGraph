"""De una pregunta en lenguaje común a los artículos que la responden.

Quien pregunta no usa las palabras de la ley: dice «banco», «avisar», «crowdfunding»; la norma dice «empresa del sistema
financiero», «informar», «financiamiento participativo». Aquí cada palabra de la pregunta es un concepto con sus
equivalentes, y gana el artículo que cubre más conceptos, no el que repite mucho uno solo.
"""

from __future__ import annotations

import json
import math
import re
import sqlite3
from typing import Any

from . import jurisdicciones, proyecto
from .jurisdicciones import sin_tildes
from .models import is_active_at_date

_VACIAS = set("""a acaso actual actualmente ahi al algo alguien algun alguna algunas algunos alla ante antes aqui asi aun aunque bajo bien cada caso casi como con
contra cosa cosas cual cuales cualquier cuando cuanta cuantas cuanto cuantos cuya cuyo dan dar de debe deben deberia debo decir del demas desde dice dicen donde dos
durante e el ella ellas ellos en entonces entre era eran eres es esa esas ese eso esos esta estan estar estas este esto estos etc existe existen explica explicame fue
fueron gracias ha haber habia hace hacen hacer hacia hacerme han hasta hay hola la las le les ley leyes lo los mas me mediante mi mientras mis misma mismo mucho muy nada
necesita necesitan necesito ni no norma normas nos nosotros o otra otras otro otros para parte pero poco poder podria por porque posible pueda puede pueden puedo pues que
quien quienes quiere quiero regula regulan respecto sabe saber se sea sean segun ser si sido siempre sin sino sobre solo son soy su sucede sus tal tambien tan tanto te
tenemos tener tengo tenga tiene tienen toda todas todo todos tras tu tus un una unas uno unos usted va valido vez vigente vigentes voy y ya yo pasa articulo articulos
derecho legal legales juridico juridica obligatorio""".split())

# Palabra común -> cómo lo escriben las normas. Las frases van entre comillas en la consulta.
_EQUIVALENTES: dict[str, tuple[str, ...]] = {
    "banco": ("bancos", "bancario", "bancaria", "empresa del sistema financiero", "empresas del sistema financiero", "entidad financiera", "entidades financieras",
              "establecimiento de credito", "entidades de credito"),
    "financiera": ("empresa financiera", "empresas del sistema financiero", "entidad financiera"),
    "crowdfunding": ("financiamiento participativo", "financiacion participativa", "financiacion colaborativa", "financiamiento colectivo", "crowdlending"),
    "avisar": ("aviso", "informar", "comunicar", "comunicacion previa", "notificar"),
    "cambiar": ("cambio", "modificar", "modificacion", "modificacion unilateral", "variacion"),
    "abrir": ("constituir", "constitucion", "autorizacion", "organizacion", "funcionamiento"),
    "poner": ("establecer", "incluir", "constituir"),
    "prestamo": ("credito", "mutuo"),
    "deuda": ("obligacion", "deudor", "credito"),
    "tarjeta": ("tarjetas de credito", "tarjeta de credito"),
    "devolver": ("devolucion", "reembolso", "restitucion"),
    "reclamar": ("reclamo", "reclamacion", "queja", "libro de reclamaciones"),
    "queja": ("reclamo", "reclamacion"),
    "demandar": ("demanda", "accion judicial"),
    "multa": ("multas", "sancion", "sanciones"),
    "castigo": ("sancion", "pena"),
    "sueldo": ("remuneracion", "salario"),
    "despedir": ("despido", "extincion del contrato de trabajo"),
    "despido": ("despedir", "extincion del contrato de trabajo"),
    "jefe": ("empleador",),
    "alquiler": ("arrendamiento", "renta"),
    "inquilino": ("arrendatario",),
    "casero": ("arrendador",),
    "herencia": ("sucesion", "heredero", "herederos"),
    "divorcio": ("divorciar", "disolucion del vinculo matrimonial"),
    "empresa": ("sociedad", "sociedades", "persona juridica"),
    "acciones": ("accionista", "accionistas"),
    "bolsa": ("mercado de valores", "bolsa de valores"),
    "invertir": ("inversion", "inversionista", "inversor"),
    "criptomonedas": ("activos virtuales", "activo virtual", "criptoactivos", "criptomoneda"),
    "bitcoin": ("activos virtuales", "activo virtual", "criptoactivos"),
    "ia": ("inteligencia artificial",),
    "privacidad": ("datos personales", "intimidad"),
    "datos": ("datos personales",),
    "marca": ("marcas", "signo distintivo", "signos distintivos"),
    "copiar": ("reproduccion", "imitacion"),
    "engano": ("engañoso", "publicidad engañosa", "induccion a error"),
    "estafa": ("fraude", "engaño"),
    "lavado": ("lavado de activos", "blanqueo de capitales"),
    "tiempo": ("plazo", "plazos", "plazo maximo"),
    "demorar": ("plazo", "demora"),
    "responder": ("resolver", "respuesta", "pronunciarse", "resolucion"),
    "secreto": ("reserva",),
    "quebrar": ("insolvencia", "concursal", "quiebra", "liquidacion"),
    "silencio": ("silencio administrativo",),
    "apelar": ("apelacion", "recurso administrativo", "recursos administrativos"),
    "tramite": ("procedimiento administrativo", "tramites"),
    "abusivas": ("clausulas abusivas", "abusivo", "vejatorias"),
}


def _raiz(t: str) -> str:
    """Quita el plural y el pronombre pegado al verbo: 'comisiones' -> 'comision', 'cambiarme' -> 'cambiar'."""
    t = re.sub(r"(?<=[aei]r)(?:me|te|se|nos|les?|l[ao]s?)$", "", t)
    if len(t) <= 4:
        return t
    return re.sub(r"(?:(?<=[bcdfghjklmnpqrstvxyz])es|s)$", "", t)


def _termino(t: str) -> str:
    t = sin_tildes(t)
    if " " in t:
        return f'"{t}"'
    r = _raiz(t)
    return f'"{r}"*' if len(r) >= 5 else f'"{r}"'


def _palabras(pregunta: str) -> list[str]:
    """Palabras de la pregunta que dicen algo, sin tildes y sin nombres de países."""
    paises = {p for j in jurisdicciones.todas() for p in (sin_tildes(j.nombre).lower(), sin_tildes(j.gentilicio).lower())}
    return [t for t in (sin_tildes(x) for x in re.findall(r"[^\W_]+", pregunta.lower()))
            if t not in _VACIAS and t not in paises and (len(t) >= 3 or t in _EQUIVALENTES)]


def conceptos(pregunta: str) -> list[str]:
    """Una consulta FTS5 por concepto de la pregunta, con sus equivalentes."""
    out: dict[str, str] = {}
    for t in _palabras(pregunta):
        r = _raiz(t)
        iguales = _EQUIVALENTES.get(t) or _EQUIVALENTES.get(r) or ()
        out.setdefault(r, " OR ".join(dict.fromkeys(_termino(x) for x in (t, *iguales))))
    return list(out.values())[:10]


def _frases(pregunta: str) -> list[str]:
    """Pares de palabras seguidas: 'secreto bancario' vale más junto que separado."""
    toks = [sin_tildes(x) for x in re.findall(r"[^\W_]+", pregunta.lower())]
    utiles = set(_palabras(pregunta))
    out = []
    for i, t in enumerate(toks):
        if t not in utiles:
            continue
        sig = next(((k, x) for k, x in enumerate(toks[i + 1:i + 4]) if x in utiles), None)
        if sig and all(x in {"de", "del", "la", "el", "y", "en", "los", "las"} for x in toks[i + 1:i + 1 + sig[0]]):
            out.append(f'"{" ".join(toks[i:i + 2 + sig[0]])}"')
    return out


def paises_nombrados(pregunta: str) -> list[str]:
    s = f" {re.sub(r'[^a-z0-9 ]+', ' ', sin_tildes(pregunta).lower())} "
    return [j.codigo for j in jurisdicciones.todas()
            if any(n and re.search(rf" {re.escape(n)}s? ", s) for n in (sin_tildes(j.nombre).lower(), sin_tildes(j.gentilicio).lower()))]


def _aciertos(conn: sqlite3.Connection, tabla: str, consulta: str, pesos: str, limite: int) -> dict[str, float]:
    try:
        return {i: -float(p) for i, p in conn.execute(
            f"SELECT id, bm25({tabla}, {pesos}) AS p FROM {tabla} WHERE {tabla} MATCH ? ORDER BY p LIMIT ?", (consulta, limite))}
    except sqlite3.OperationalError:
        return {}


def _cobertura(conn: sqlite3.Connection, tabla: str, cs: list[str], w: list[float], columnas: str) -> dict[str, float]:
    """Qué parte de la pregunta (por peso) aparece en esas columnas."""
    out: dict[str, float] = {}
    for c, peso in zip(cs, w):
        for i in _aciertos(conn, tabla, f"{{{columnas}}} : ({c})", "0", 2000):
            out[i] = out.get(i, 0.0) + peso
    return out


def buscar_articulos(conn: sqlite3.Connection, pregunta: str, paises: list[str] | None, fecha: str, maximo: int) -> tuple[list[dict[str, Any]], list[str]]:
    """Artículos vigentes en `fecha`, del más pertinente al menos, y las wikis que tratan la pregunta."""
    cs = conceptos(pregunta)
    if not cs:
        return [], []
    paises = paises or paises_nombrados(pregunta) or None
    total = max(1, int(conn.execute("SELECT count(*) FROM articulos").fetchone()[0]))
    hallados = [_aciertos(conn, "articulos_fts", c, "0, 0, 0.5, 5.0, 1.0", 3000) for c in cs]
    pesos = [math.log(1 + total / (1 + len(h))) for h in hallados]
    # Una palabra que ninguna norma usa no debe restar a las demás
    suma = sum(p for p, h in zip(pesos, hallados) if h) or 1.0
    puntaje: dict[str, float] = {}
    cubre: dict[str, float] = {}
    for h, p in zip(hallados, pesos):
        tope = max(h.values(), default=1.0) or 1.0
        for i, v in h.items():
            puntaje[i] = puntaje.get(i, 0.0) + p * (0.4 + 0.6 * v / tope)
            cubre[i] = cubre.get(i, 0.0) + p

    rotulos = _cobertura(conn, "articulos_fts", cs, pesos, "titulo_articulo")
    normas = _cobertura(conn, "normas_fts", cs, pesos, "titulo")
    wikis = {i: c / suma for i, c in _cobertura(conn, "wiki_fts", cs, pesos, "titulo alias").items() if c / suma >= 0.4}
    if paises:
        donde = dict(conn.execute("SELECT id, jurisdicciones_json FROM wiki"))
        wikis = {i: c for i, c in wikis.items() if set(json.loads(donde.get(i) or "[]") or paises) & set(paises)}
    frases = _frases(pregunta)
    juntas: dict[str, float] = {}
    for f in frases:
        for i in _aciertos(conn, "articulos_fts", f, "0", 500):
            juntas[i] = juntas.get(i, 0.0) + 1 / len(frases)
    define = re.search(r"\b(que (es|son|significa|se entiende)|definicion|concepto de)\b", sin_tildes(pregunta).lower())
    en_wiki: dict[str, float] = {}
    for w, c in wikis.items():
        for (t,) in conn.execute("SELECT target_id FROM wiki_citas WHERE wiki_id = ?", (w,)):
            en_wiki[t] = max(en_wiki.get(t, 0.0), c)

    principal = proyecto.actual().pais_principal
    # Con un texto único ordenado vigente, se cita ese y no la norma que ordena
    ordenadas = {b for (pj, desde) in conn.execute("SELECT payload_json, vigente_desde FROM normas WHERE payload_json LIKE '%\"tuo_de\"%'")
                 for d in [json.loads(pj)] if str(d.get("estado", "VIGENTE")).upper() == "VIGENTE" and (not desde or desde <= fecha)
                 for b in (d["tuo_de"] if isinstance(d.get("tuo_de"), list) else [d.get("tuo_de")]) if b}
    filas = []
    # Los que tocan lo esencial de la pregunta; lo demás solo haría lenta la respuesta
    ids = list({i for i, c in cubre.items() if c >= 0.3 * suma} | set(en_wiki))
    for k in range(0, len(ids), 500):
        lote = ids[k:k + 500]
        filas += conn.execute("SELECT id, norma_id, jurisdiccion, vigente_desde, vigente_hasta, estado, linaje_id, titulo_articulo FROM articulos "
                              f"WHERE id IN ({','.join('?' * len(lote))})", lote).fetchall()
    orden = []
    for i, nid, jur, desde, hasta, estado, linaje, titulo in filas:
        if nid in ordenadas or (paises and jur not in paises) or str(estado or "").upper() in {"SUSTITUIDO", "DEROGADO", "INCONSTITUCIONAL"}:
            continue
        if not is_active_at_date(desde, hasta, fecha):
            continue
        de_norma = min(1.0, normas.get(nid, 0.0) / suma)
        c = min(1.0, cubre.get(i, 0.0) / suma + 0.5 * de_norma)
        s = (puntaje.get(i, 0.0) / suma) * (0.25 + c) + 0.4 * de_norma * cubre.get(i, 0.0) / suma + 0.45 * en_wiki.get(i, 0.0) + 0.35 * juntas.get(i, 0.0) + 0.2 * rotulos.get(i, 0.0) / suma
        if define and c > 0.7 and re.match(r"(definici|concepto|glosario)", sin_tildes(titulo or "").lower()):
            s += 0.6
        orden.append((s * (1.25 if jur == principal and not paises else 1.0), i, linaje or i))
    orden.sort(key=lambda x: (-x[0], x[1]))
    out, vistos = [], set()
    for _, i, linaje in orden:
        if linaje in vistos:
            continue
        vistos.add(linaje)
        out.append(json.loads(conn.execute("SELECT payload_json FROM articulos WHERE id = ?", (i,)).fetchone()[0]))
        if len(out) >= maximo:
            break
    return out, sorted(wikis, key=lambda w: -wikis[w])[:3]
