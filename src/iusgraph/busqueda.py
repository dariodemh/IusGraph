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
tenemos tener tengo tenga tiene tienen toda todas todo todos tras tu tus un una unas uno unos usted va valido vez vigente vigentes voy y ya yo pasa toca tocan hago hice salio articulo articulos
derecho legal legales juridico juridica obligatorio""".split())

# Palabras comunes (separadas por |) -> cómo lo escriben las normas. Las frases se buscan juntas.
_GRUPOS: dict[str, tuple[str, ...]] = {
    "banco": ("bancos", "bancario", "bancaria", "empresa del sistema financiero", "empresas del sistema financiero", "entidad financiera", "entidades financieras",
              "establecimiento de credito", "entidades de credito"),
    "financiera": ("empresa financiera", "empresas del sistema financiero", "entidad financiera"),
    "crowdfunding": ("financiamiento participativo", "financiacion participativa", "financiacion colaborativa", "financiamiento colectivo", "crowdlending"),
    "avisar|avisarme|informar": ("aviso", "informar", "comunicar", "comunicacion previa", "notificar", "notificacion"),
    "notificar|notifican|notificarme": ("notificacion", "notificaciones"),
    "cambiar": ("cambio", "modificar", "modificacion", "modificacion unilateral", "variacion"),
    "abrir|montar|operar": ("constituir", "constitucion", "autorizacion", "organizacion", "funcionamiento"),
    "constituir": ("constitucion",),
    "poner": ("establecer", "incluir", "constituir"),
    "prestamo|prestamos": ("credito", "mutuo"),
    "prestar": ("prestamo", "mutuo"),
    "deuda|deudas|debo": ("obligacion", "deudor", "credito", "deuda"),
    "antes de tiempo|pagar antes|pagar por adelantado|prepagar|cancelar antes": ("pago anticipado", "pagos anticipados", "adelanto de cuotas", "prepago"),
    "cobrar|cobran|cobrarme|cobranza": ("cobro", "cobranza", "cobros"),
    "intereses|interes": ("tasa de interes", "interes convencional", "interes compensatorio", "interes moratorio"),
    "maximo|tope|limite": ("maxima", "limite", "limites"),
    "tarjeta": ("tarjetas de credito", "tarjeta de credito"),
    "devolver|devolucion|reembolso": ("devolucion", "reembolso", "restitucion", "retracto", "desistimiento"),
    "reclamar|reclamo|reclamos": ("reclamo", "reclamacion", "queja", "libro de reclamaciones"),
    "queja|quejo|quejarme|quejar": ("queja", "reclamo", "reclamacion"),
    "malogrado|fallado|defectuoso|defecto|roto": ("defecto", "defectos", "defectuoso", "idoneidad", "vicios ocultos", "vicio oculto", "reparacion o reposicion", "reparacion", "reposicion"),
    "vendieron|compre|comprar|compra": ("consumidor", "compraventa", "adquisicion"),
    "producto|productos": ("productos o servicios",),
    "cliente|clientes": ("consumidor", "consumidores", "usuario"),
    "garantia": ("garantias",),
    "demandar": ("demanda", "accion judicial"),
    "multa|multas": ("multas", "sancion", "sanciones"),
    "castigo|castigan": ("sancion", "pena"),
    "pena|carcel|prision": ("pena privativa de la libertad", "reprimido"),
    "prescribe|prescribir|prescrita|prescrito|prescriben": ("prescripcion", "prescribir", "prescribe"),
    "pagare|pagares|letra de cambio|letras de cambio|cheque|cheques": ("accion cambiaria", "titulo valor", "titulos valores"),
    "sas|s a s|sociedad por acciones simplificada": ("sociedad por acciones simplificada", "sociedades por acciones simplificadas"),
    "plazo|plazos": ("termino", "oportunidad", "dentro de los"),
    "vence|vencer|vencio": ("vencimiento", "caducidad"),
    "caduca|caducar": ("caducidad",),
    "sueldo|salario": ("remuneracion", "salario"),
    "no me pagan el sueldo|no me pagan mi sueldo|no me pagaron el sueldo|no me paga el sueldo": ("falta de pago de la remuneracion", "pago de la remuneracion"),
    "despedir|despido|despidieron|despiden|despidio|despidan|despide|despedido|despedida|botar|botaron": ("despido", "extincion del contrato de trabajo"),
    "sin motivo|sin causa|sin razon|sin justificacion": ("despido arbitrario", "causa justa", "sin justa causa", "injustificado"),
    "horas extras|hora extra|horas extra": ("sobretiempo", "horas extraordinarias", "trabajo suplementario"),
    "maternidad|embarazo|embarazada": ("maternidad", "prenatal", "pre natal", "postnatal", "post natal", "gestante", "embarazo"),
    "jefe": ("empleador",),
    "alquiler|alquilar|alquilo": ("arrendamiento", "arrendatario", "renta del arrendamiento", "canon de arrendamiento", "pago de la renta"),
    "subir|suben|subirme|aumentar|aumento": ("incremento", "aumento", "reajuste"),
    "por internet|internet|online|en linea": ("a distancia", "comercio electronico", "fuera del establecimiento", "medios electronicos"),
    "dura|duran|durar": ("duracion",),
    "no pagar|no pago|no pague|no paga|sin pagar": ("falta de pago", "incumplimiento de pago", "no pagar"),
    "inquilino": ("arrendatario", "arrendamiento"),
    "casero": ("arrendador", "arrendamiento"),
    "sacarme|desalojar|desalojo": ("desocupar", "desalojo", "restitucion del bien", "fin de arrendamiento", "resolucion del arrendamiento", "resolucion por falta de pago"),
    "herencia|heredar|heredero|herederos": ("sucesion", "heredero", "herederos"),
    "desheredar": ("desheredacion", "desheredar"),
    "hijo|hijos": ("descendientes", "descendiente"),
    "testamento|testar": ("testamentaria", "testador"),
    "pension de alimentos|pension alimenticia": ("alimentos",),
    "mayor de edad|mayores de edad": ("mayores de edad", "mayores de dieciocho"),
    "divorcio|divorciar|divorciarme": ("divorciar", "disolucion del vinculo matrimonial", "separacion de cuerpos"),
    "causales|causal|motivos": ("causales", "causas", "causal"),
    "donar|donacion|regalar": ("donacion", "donante"),
    "todos mis bienes|todo mi patrimonio|todos sus bienes": ("limites de la donacion", "disponer por testamento", "tercio de libre disposicion", "legitima"),
    "perro|gato|mascota": ("animal", "animales"),
    "muerde|mordio|muerda": ("danos", "dano causado"),
    "indemnizacion|indemnizar|indemnicen": ("indemnizacion", "resarcimiento"),
    "empresa|empresas": ("sociedad", "sociedades", "persona juridica"),
    "sac|sociedad anonima cerrada": ("sociedad anonima cerrada", "sociedad anonima"),
    "accionistas|acciones|socio|socios": ("accionista", "accionistas", "acciones"),
    "sociedad anonima|sociedades anonimas": ("sociedad", "sociedades"),
    "debe decir|debe contener|debe tener|tiene que decir|tiene que tener": ("contenido", "contener", "contendra", "requisitos"),
    "resolucion|resoluciones": ("acto administrativo", "actos administrativos"),
    "disolver|disuelve|disolverse|cerrar mi empresa": ("disolucion", "disuelve"),
    "fusion|fusiones|fusionarse|comprar una empresa": ("fusion", "concentracion empresarial", "operacion de concentracion", "operaciones de concentracion"),
    "repartir|reparten|reparto": ("distribucion", "distribuir", "reparto"),
    "dividendos|utilidades": ("dividendo", "dividendos", "utilidades"),
    "bolsa": ("mercado de valores", "bolsa de valores"),
    "invertir": ("inversion", "inversionista", "inversor"),
    "criptomonedas|criptomoneda|bitcoin|cripto": ("activos virtuales", "activo virtual", "criptoactivos", "criptomoneda"),
    "emitir|emite|emitirlo|emitirla": ("emision", "emisor", "emisores", "emisoras", "emitir"),
    "ia": ("inteligencia artificial",),
    "privacidad": ("datos personales", "intimidad"),
    "datos": ("datos personales",),
    "arco|derechos arco": ("derecho de acceso", "derecho de rectificacion", "derecho de oposicion", "derecho de cancelacion", "rectificacion", "oposicion", "supresion"),
    "extranjero|otro pais|fuera del pais|exterior": ("flujo transfronterizo", "transfronterizo", "exterior", "extranjero"),
    "marca|marcas": ("marcas", "signo distintivo", "signos distintivos"),
    "copiar|copian|copia": ("reproduccion", "imitacion"),
    "oponer|opongo|oponerme": ("oposicion", "oposiciones"),
    "enganosa|enganoso|engano|enganar": ("actos de engaño", "engañoso", "publicidad engañosa", "induccion a error"),
    "competidor|competidores|competencia": ("competencia desleal", "competidores", "libre competencia"),
    "ponerse de acuerdo|concertar|coludirse|cartel": ("colusorias", "acuerdos", "concertacion"),
    "precio|precios": ("precios",),
    "estafa": ("fraude", "engaño"),
    "lavado|lavado de activos|lavado de dinero": ("lavado de activos", "blanqueo de capitales"),
    "tiempo|dias|demora|demorar|demoran": ("plazo", "plazos", "plazo maximo", "dias habiles", "demora"),
    "responder|responde|contestar|contesta|contestan|responden": ("resolver", "respuesta", "pronunciarse", "resolucion", "silencio administrativo"),
    "secreto": ("reserva",),
    "secreto bancario": ("secreto bancario", "reserva bancaria"),
    "levantar|levanta": ("levantamiento",),
    "quebrar|quiebra|insolvencia": ("insolvencia", "concursal", "quiebra", "liquidacion"),
    "silencio": ("silencio administrativo",),
    "apelar|apelo|impugnar": ("apelacion", "recurso administrativo", "recursos administrativos", "impugnacion"),
    "tramite|tramites": ("procedimiento administrativo", "tramites", "tramitacion"),
    "entidad publica|entidades publicas|municipalidad|municipio|ministerio|funcionario|funcionarios|resolucion administrativa|acto administrativo":
        ("procedimiento administrativo", "acto administrativo", "administrados", "autoridad administrativa", "entidades de la administracion publica"),
    "acto juridico|actos juridicos|negocio juridico": ("acto juridico", "actos juridicos", "negocio juridico"),
    "usucapion": ("prescripcion adquisitiva", "usucapion"),
    "comparativa|comparar|compararse": ("comparacion", "comparativa"),
    "dos veces|doble sancion": ("non bis in idem", "simultaneamente"),
    "via judicial|juicio": ("accion", "acciones", "judicial"),
    "nulo|nula|anular|invalido": ("nulidad", "nulo", "invalidez"),
    "responsabilidad|responsable": ("responsabilidades", "responde", "responsable"),
    "abusivas|abusiva|abusivo|abusivos": ("clausulas abusivas", "abusivo", "abusivos", "abusivas", "vejatorias", "contratos de adhesion"),
}
_EQUIVALENTES: dict[str, tuple[str, ...]] = {k: v for grupo, v in _GRUPOS.items() for k in grupo.split("|")}
_COMPUESTAS = sorted((k for k in _EQUIVALENTES if " " in k), key=len, reverse=True)


def _raiz(t: str) -> str:
    """Quita el plural y el pronombre pegado al verbo: 'comisiones' -> 'comision', 'cambiarme' -> 'cambiar'."""
    t = re.sub(r"(?<=[aei]r)(?:me|te|se|nos|les?|l[ao]s?)$", "", t)
    if len(t) <= 4:
        return t
    return re.sub(r"(?:(?<=[bcdfghjklmnpqrstvxyz])es|s)$", "", t)


def _comienzo(t: str) -> str:
    """Con qué empieza la familia de la palabra: 'notificar' y 'notificación' -> 'notifica'."""
    r = _raiz(t)
    familia = re.match(r"(.{4,}a)(?:r|cion)$", r)
    return familia.group(1) if familia else r


def _termino(t: str) -> str:
    t = sin_tildes(t)
    if " " in t:
        return f'"{t}"'
    r = _comienzo(t)
    return f'"{r}"*' if len(r) >= 5 else f'"{r}"'


def formas_pais(j: jurisdicciones.Jurisdiccion) -> set[str]:
    """Cómo se nombra a un país en una pregunta: «España», «española», «español», «españoles»."""
    nombre, g = sin_tildes(j.nombre).lower(), sin_tildes(j.gentilicio).lower()
    raiz = g[:-1] if g.endswith(("a", "o")) else g
    return {x for x in (nombre, g, *((raiz, *(raiz + t for t in ("a", "o", "as", "os", "es", "s"))) if raiz else ())) if x}


def _palabras(pregunta: str) -> list[str]:
    """Palabras de la pregunta que dicen algo, sin tildes y sin nombres de países."""
    paises = {p for j in jurisdicciones.todas() for p in formas_pais(j)}
    return [t for t in (sin_tildes(x) for x in re.findall(r"[^\W_]+", pregunta.lower()))
            if t not in _VACIAS and t not in paises and (len(t) >= 3 or t in _EQUIVALENTES)]


def conceptos(pregunta: str) -> list[str]:
    """Una consulta FTS5 por concepto de la pregunta, con sus equivalentes."""
    out: dict[str, str] = {}
    resto = " " + " ".join(re.findall(r"[^\W_]+", sin_tildes(pregunta).lower())) + " "
    for frase in _COMPUESTAS:  # «entidad pública» es un solo concepto, no dos
        if f" {frase} " in resto:
            resto = resto.replace(f" {frase} ", " ")
            out[frase] = " OR ".join(dict.fromkeys(_termino(x) for x in (frase, *_EQUIVALENTES[frase])))
    for t in _palabras(resto):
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


def _precision(titulo: str, comienzos: tuple[str, ...]) -> float:
    """Qué parte del epígrafe habla de lo que se pregunta: «Causales de nulidad» dice más que un título largo que la menciona."""
    ts = [t for t in re.findall(r"[^\W\d_]+", sin_tildes(titulo).lower()) if t not in _VACIAS and len(t) > 2]
    return sum(t.startswith(comienzos) for t in ts) / len(ts) if ts and comienzos else 0.0


def epigrafe(titulo: str | None, texto: str | None) -> str:
    """El epígrafe del artículo. Si la ley no le puso uno («Artículo 135»), vale su primera frase."""
    if titulo and not re.match(r"(?i)\W*art[íi]culo\s+\S+(?:\s+(?:bis|ter|qu[áa]ter|transitorio|[a-z]))?\W*$", titulo):
        return titulo
    for parrafo in re.split(r"\n\s*\n", re.sub(r"(?im)^\W*art[íi]culo\s+\S+\W*$", "", texto or "")):
        if len(p := re.sub(r"\s+", " ", parrafo).strip(" #*")) > 15:
            return p[:140]
    return titulo or ""


def paises_nombrados(pregunta: str) -> list[str]:
    s = f" {re.sub(r'[^a-z0-9 ]+', ' ', sin_tildes(pregunta).lower())} "
    return [j.codigo for j in jurisdicciones.todas()
            if any(f" {n} " in s for n in formas_pais(j))]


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
    hallados = [_aciertos(conn, "articulos_fts", c, "0, 0, 0.5, 5.0, 1.0, 1.5", 3000) for c in cs]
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
    capitulos = _cobertura(conn, "articulos_fts", cs, pesos, "rotulos")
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

    propias = {proyecto.actual().pais_principal}
    # La norma de una comunidad de países rige también en cada uno: la Decisión 486 responde una pregunta sobre marcas en Perú
    propias |= {j.codigo for j in jurisdicciones.todas() if propias & set(j.ficha.get("miembros") or [])}
    admitidas = set(paises or []) | {j.codigo for j in jurisdicciones.todas() if set(paises or []) & set(j.ficha.get("miembros") or [])}
    # Con un texto único ordenado vigente, se cita ese y no la norma que ordena
    ordenadas = set()
    for tuo, pj, desde, hasta in conn.execute("SELECT id, payload_json, vigente_desde, vigente_hasta FROM normas WHERE payload_json LIKE '%\"tuo_de\"%'"):
        d = json.loads(pj)
        if is_active_at_date(desde, hasta, fecha) and (hasta or str(d.get("estado", "VIGENTE")).upper() == "VIGENTE"):
            for base in d["tuo_de"] if isinstance(d.get("tuo_de"), list) else [d.get("tuo_de")]:
                # Si del texto ordenado solo hay unos cuantos artículos, no reemplaza a la norma: se perdería la respuesta
                n_tuo, n_base = (conn.execute("SELECT count(DISTINCT linaje_id) FROM articulos WHERE norma_id = ?", (x,)).fetchone()[0] for x in (tuo, base))
                if n_tuo * 2 >= n_base:
                    ordenadas.add(base)
    comienzos = tuple({x for c in cs for f in re.findall(r'"([^"]+)"', c) for x in f.split() if len(x) >= 4 and x not in _VACIAS})
    generales = {i for i, r, pj in conn.execute("SELECT id, rango_jerarquico, payload_json FROM normas") if (r or 9) <= 2 or '"tuo_de"' in pj}
    # Si el capítulo se llama como la pregunta («Secreto bancario»), su primer artículo suele traer la regla
    abren: dict[tuple[str, str], tuple[int, str]] = {}
    for i in [i for i, c in capitulos.items() if c >= 0.8 * suma][:400]:
        a = json.loads(conn.execute("SELECT payload_json FROM articulos WHERE id = ?", (i,)).fetchone()[0])
        for n in a.get("ruta_estructural") or []:
            rotulo = str(n.get("rotulo") or "")
            if _precision(rotulo, comienzos) >= 0.6 and a.get("orden_documento") is not None and is_active_at_date(a.get("vigente_desde"), a.get("vigente_hasta"), fecha):
                k = (a["norma_id"], rotulo)
                abren[k] = min(abren.get(k, (10**9, "")), (int(a["orden_documento"]), i))
    primeros = {i for _, i in abren.values()}
    filas = []
    # Los que tocan lo esencial de la pregunta; lo demás solo haría lenta la respuesta
    ids = list({i for i, c in cubre.items() if c >= 0.3 * suma} | set(en_wiki))
    for k in range(0, len(ids), 500):
        lote = ids[k:k + 500]
        filas += conn.execute("SELECT id, norma_id, jurisdiccion, vigente_desde, vigente_hasta, estado, linaje_id, titulo_articulo, substr(contenido_md, 1, 600) FROM articulos "
                              f"WHERE id IN ({','.join('?' * len(lote))})", lote).fetchall()
    orden = []
    for i, nid, jur, desde, hasta, estado, linaje, titulo, inicio in filas:
        if nid in ordenadas or (paises and jur not in admitidas):
            continue
        # Con fecha de cierre manda la fecha: una versión hoy sustituida sí regía en el pasado que se consulta
        if not hasta and str(estado or "").upper() in {"SUSTITUIDO", "DEROGADO", "INCONSTITUCIONAL"}:
            continue
        if not is_active_at_date(desde, hasta, fecha):
            continue
        de_norma = min(1.0, normas.get(nid, 0.0) / suma)
        c = min(1.0, cubre.get(i, 0.0) / suma + 0.7 * de_norma)
        s = (puntaje.get(i, 0.0) / suma) * (0.25 + c) + 0.5 * de_norma * cubre.get(i, 0.0) / suma + 0.45 * en_wiki.get(i, 0.0) + 0.35 * juntas.get(i, 0.0)
        s += 0.8 * rotulos.get(i, 0.0) / suma * (0.25 + 0.75 * _precision(epigrafe(titulo, inicio), comienzos))
        s += 0.35 * capitulos.get(i, 0.0) / suma + (0.6 if i in primeros else 0.0)
        if define and c > 0.7 and re.match(r"(definici|concepto|glosario)", sin_tildes(titulo or "").lower()):
            s += 0.6
        if nid in generales:  # la ley general antes que el reglamento de un sector, si la pregunta no nombra el sector
            s *= 1.15
        if re.match(r"(d[cdft]|anexo|aprob)", i.split("/art/", 1)[-1]):
            s *= 0.8
        orden.append((s * (1.6 if jur in propias and not paises else 1.0), i, linaje or i))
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
