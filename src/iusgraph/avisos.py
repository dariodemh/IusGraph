"""Avisos de error: quien lee un artículo en el sitio dice qué está mal, sin cuenta, sin IA y sin instalar nada.

Al recibirlo se coteja con la base y la respuesta sale en el momento: qué está bien, qué falta y cómo arreglarlo.
Si el aviso se sostiene, viaja como pull request (`proposals/aviso-*.json`) y queda como una pieza del tablero.
Un aviso no cambia el texto publicado: señala dónde mirar y con qué frase de la fuente oficial.
"""

from __future__ import annotations

import contextlib
import json
import re
import secrets
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

QUE = {
    "texto": ("El texto no coincide con la fuente", "The text does not match the source"),
    "vigencia": ("El artículo ya no rige o cambió", "The article is no longer in force, or it changed"),
    "fecha": ("La fecha está mal", "The date is wrong"),
    "falta": ("Falta un artículo o una parte", "An article or part of one is missing"),
    "otro": ("Otra cosa", "Something else"),
}
# Dominios de fuentes oficiales. Un dominio vale también para sus subdominios.
OFICIALES = {
    "pe": ("gob.pe", "elperuano.pe", "congreso.gob.pe"),
    "co": ("gov.co",),
    "cl": ("bcn.cl", "leychile.cl", "diariooficial.interior.gob.cl", "gob.cl", "cmfchile.cl", "camara.cl", "senado.cl", "sii.cl"),
    "ca": ("comunidadandina.org",),
    "mi": ("cmfchile.cl", "gob.pe", "gov.co", "gob.cl", "gob.mx"),
    "es": ("boe.es", "gob.es"),
    "eu": ("europa.eu",),
    "us": ("gov",),
    "mx": ("gob.mx",),
    "it": ("normattiva.it", "gazzettaufficiale.it", "gov.it"),
}
_ID = re.compile(r"[a-z]{2}(/[a-z0-9.\-]+){2,6}(@\d{4}-\d{2}-\d{2})?")


def plano(s: str) -> str:
    """Solo letras y números: un salto de línea o unas comillas no cuentan como diferencia."""
    return re.sub(r"[\W_]+", " ", s or "").strip().lower()


def es_oficial(url: str, pais: str) -> bool:
    try:
        u = urlparse(url)
    except ValueError:
        return False
    host = (u.hostname or "").lower()
    return u.scheme in ("http", "https") and any(host == d or host.endswith("." + d) for d in OFICIALES.get(pais, ("gob." + pais, "gov." + pais)))


def _punto(estado: str, es: str, en: str) -> dict[str, str]:
    return {"estado": estado, "es": es, "en": en}


def _limpio(v: Any, maximo: int) -> str:
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069]", "", str(v or "")).strip()[:maximo]


def _buscar(db: Path, ident: str) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """La norma y las redacciones del artículo, de la más nueva a la más antigua."""
    norma_id, _, _ = ident.split("@")[0].partition("/art/")
    with contextlib.closing(sqlite3.connect(f"file:{Path(db).as_posix()}?mode=ro", uri=True)) as c:
        c.row_factory = sqlite3.Row
        n = c.execute("SELECT id, titulo, payload_json FROM normas WHERE id = ?", (norma_id,)).fetchone()
        if not n:
            return None, []
        filas: list[sqlite3.Row] = []
        if "/art/" in ident:
            lin = c.execute("SELECT linaje_id FROM articulos WHERE id = ?", (ident,)).fetchone()
            filas = c.execute("SELECT id, numero_articulo, contenido_md, vigente_desde, vigente_hasta, estado FROM articulos WHERE linaje_id = ? ORDER BY vigente_desde DESC",
                              (lin[0] if lin and lin[0] else ident.split("@")[0].replace("/art/", "/prov/"),)).fetchall()
    d = json.loads(n["payload_json"] or "{}")
    return {"id": n["id"], "nombre": d.get("nombre_corto") or n["titulo"], "url": d.get("url_oficial")}, [dict(f) for f in filas]


def leer(datos: dict[str, Any]) -> dict[str, Any]:
    """Solo los campos conocidos, limpios y con tope de tamaño."""
    if not isinstance(datos, dict):
        raise ValueError("Envía un objeto con los datos del aviso.")
    return {"objeto_id": _limpio(datos.get("objeto_id"), 200).lower(), "que": _limpio(datos.get("que"), 20),
            "dice_aqui": _limpio(datos.get("dice_aqui"), 3000), "dice_fuente": _limpio(datos.get("dice_fuente"), 6000),
            "enlace": _limpio(datos.get("enlace"), 500), "explicacion": _limpio(datos.get("explicacion"), 2000), "nombre": _limpio(datos.get("nombre"), 80)}


def revisar(db: Path, aviso: dict[str, Any], fuente: Callable[[str], str] | None = None) -> dict[str, Any]:
    """Coteja el aviso con la base. `fuente(url)` devuelve el texto de la página oficial, si se puede leer desde aquí.

    Devuelve `puntos` (cada uno `bien`, `falta` o `nota`) y `valido`: no falta nada para que alguien lo resuelva."""
    from .observaciones import chequear_confidencialidad

    a, p = leer(aviso), []
    norma, versiones = _buscar(db, a["objeto_id"]) if _ID.fullmatch(a["objeto_id"]) else (None, [])
    pais = a["objeto_id"][:2]
    if not norma:
        return {"valido": False, "puntos": [_punto("falta", "No encontramos esa norma. Abre el artículo en el sitio y usa el botón «Corregir este artículo».",
                                                   "We could not find that law. Open the article on the site and use the “Correct this article” button.")]}
    if "/art/" in a["objeto_id"] and not versiones:
        p.append(_punto("falta", "No encontramos ese artículo dentro de la norma. Si es un artículo que falta, avísalo desde la página de la norma.",
                        "We could not find that article in this law. If the article is missing, report it from the page of the law."))
    if a["que"] not in QUE:
        p.append(_punto("falta", "Elige qué está mal.", "Choose what is wrong."))
    privados = [x for x in (a["dice_aqui"], a["explicacion"], a["nombre"]) if x and chequear_confidencialidad(x)]
    if privados:
        p.append(_punto("falta", "Tu aviso parece traer un correo, un teléfono o un documento de identidad. Será público: quítalo.",
                        "Your report seems to include an email, a phone number or an ID number. It will be public: remove it."))
    actual = next((v for v in versiones if v["id"] == a["objeto_id"]), versiones[0] if versiones else None)
    nueva, vieja = plano(a["dice_fuente"]), plano(a["dice_aqui"])

    if not a["dice_fuente"]:
        if a["que"] in ("texto", "falta", "vigencia", "fecha"):
            p.append(_punto("falta", "Falta la frase de la fuente oficial que lo demuestra. Cópiala tal cual.", "The sentence from the official source that proves it is missing. Copy it exactly."))
        elif len(a["explicacion"]) < 15:
            p.append(_punto("falta", "Cuéntanos en una frase qué está mal.", "Tell us in one sentence what is wrong."))
    elif len(nueva.split()) < 4:
        p.append(_punto("falta", "La frase de la fuente es muy corta para ubicarla. Copia la oración completa.", "The sentence from the source is too short to locate. Copy the whole sentence."))
    elif actual and a["que"] in ("texto", "falta"):
        otra = next((v for v in versiones if v is not actual and nueva in plano(v["contenido_md"])), None)
        if nueva in plano(actual["contenido_md"]):
            p.append(_punto("falta", "Esa frase ya está en este artículo, igual que en la fuente. Copia la parte que no coincide.",
                            "That sentence is already in this article, exactly as in the source. Copy the part that differs."))
        elif otra:
            hasta = otra["vigente_hasta"]
            p.append(_punto("nota" if not hasta or hasta > (actual["vigente_desde"] or "") else "falta",
                            f"Esa frase está en otra redacción del artículo, la que rige desde el {otra['vigente_desde']}{f' y rigió hasta el {hasta}' if hasta else ''}. Comprueba que la fuente muestre la que rige hoy.",
                            f"That sentence is in another version of the article, the one in force from {otra['vigente_desde']}{f' until {hasta}' if hasta else ''}. Check that the source is showing the version in force today."))
        else:
            p.append(_punto("bien", "La frase de la fuente no está en nuestro texto: hay una diferencia que corregir.", "The sentence from the source is not in our text: there is a difference to correct."))
    if vieja and actual:
        if vieja in plano(actual["contenido_md"]):
            p.append(_punto("bien", "Ubicamos en el artículo la frase que está mal.", "We found the wrong sentence in the article."))
        else:
            p.append(_punto("falta", "La frase que marcaste como equivocada no está en este artículo. Cópiala tal cual aparece en el sitio, o deja ese campo vacío.",
                            "The sentence you marked as wrong is not in this article. Copy it exactly as it appears on the site, or leave that field empty."))

    if not a["enlace"]:
        p.append(_punto("falta", "Falta el enlace a la fuente oficial donde lo viste.", "The link to the official source where you saw it is missing."))
    elif not es_oficial(a["enlace"], pais):
        p.append(_punto("falta", "Ese enlace no es de una fuente oficial que reconozcamos. Sirven el diario oficial, el Congreso, un ministerio o el organismo que dictó la norma.",
                        "That link is not from an official source we recognise. The official gazette, Congress, a ministry or the body that issued the law all work."))
    else:
        p.append(_punto("bien", "El enlace es de una fuente oficial.", "The link is from an official source."))
        if fuente and nueva and len(nueva.split()) >= 4:
            try:
                pagina = plano(fuente(a["enlace"]))
            except Exception:
                pagina = ""
            if pagina and nueva in pagina:
                p.append(_punto("bien", "La frase aparece tal cual en la página oficial.", "The sentence appears exactly like that on the official page."))
            elif len(pagina) > 2000:
                p.append(_punto("nota", "No encontramos la frase en la página de ese enlace. Puede estar en otra página de la misma norma; quien revise lo comprobará.",
                                "We did not find the sentence on that page. It may be on another page of the same law; whoever reviews it will check."))
            else:
                p.append(_punto("nota", "La página oficial no se puede leer de forma automática. Quien revise abrirá el enlace.", "The official page cannot be read automatically. Whoever reviews it will open the link."))
    return {"valido": not any(x["estado"] == "falta" for x in p), "puntos": p, "norma": norma["nombre"], "articulo": actual["numero_articulo"] if actual else None, "version": actual["id"] if actual else None}


def _citado(s: str) -> str:
    """Lo escribe cualquiera: va como bloque de texto, sin enlaces, menciones ni formato."""
    return "~~~text\n" + s.replace("~~~", "~ ~ ~") + "\n~~~"


def paquete(aviso: dict[str, Any], revision: dict[str, Any], ahora: datetime | None = None) -> tuple[dict[str, str], str, str]:
    """Archivos, título y cuerpo del pull request."""
    a, t = leer(aviso), ahora or datetime.now(timezone.utc)
    ident = f"aviso-{t.strftime('%Y%m%dT%H%M%SZ')}-{secrets.token_hex(4)}"
    nombre = re.sub(r"[^\w .,'\-]", "", a["nombre"]).strip()
    contenido = {"proposal_id": ident, "tipo_propuesta": "aviso", "estado": "pendiente", "timestamp_utc": t.isoformat(timespec="seconds"), "propuesto_por": nombre or "sin firmar",
                 "fuente_oficial": a["enlace"], "aviso": {**a, "nombre": nombre}, "revision": revision}
    donde = f"{revision.get('norma') or a['objeto_id']}" + (f", {revision['articulo']}" if revision.get("articulo") else "")
    donde = re.sub(r"[@#`<>\[\]]", "", donde)
    cuerpo = [f"**{QUE[a['que']][0]}** · `{revision.get('version') or a['objeto_id']}`", ""]
    for titulo, campo in (("Dice aquí", "dice_aqui"), ("Dice la fuente oficial", "dice_fuente"), ("Explicación", "explicacion"), ("Enlace", "enlace")):
        if a[campo]:
            cuerpo += [f"**{titulo}:**", _citado(a[campo]), ""]
    cuerpo += ["**Colaborador:** " + nombre if nombre else "Enviado sin firma.", "", "Llegó desde el formulario del sitio. Un aviso no cambia el texto: hay que comprobarlo y corregir la norma."]
    return {f"proposals/{ident}.json": json.dumps(contenido, ensure_ascii=False, indent=2) + "\n"}, f"Aviso: {donde}"[:180], "\n".join(cuerpo)


def recibir(db: Path, datos: dict[str, Any], enviar: Callable[[dict[str, str], str, str], dict[str, Any]] | None) -> dict[str, Any]:
    """Revisa y, si se sostiene, lo envía. Sin `enviar`, o con `solo_revisar`, solo devuelve la revisión."""
    r = revisar(db, datos)
    if not r["valido"] or datos.get("solo_revisar") or enviar is None:
        return {**r, "enviado": False}
    res = enviar(*paquete(datos, r))
    return {**r, "enviado": True, "pull_request": res.get("pull_request")}


def registrar_ruta(servidor: object, db: Path, enviar: Callable[..., dict[str, Any]] | None, permitido: Callable[[str], bool] | None = None) -> None:
    """`POST /avisos` desde el formulario del sitio."""
    import anyio
    from starlette.requests import Request
    from starlette.responses import JSONResponse, Response

    from .buzon import EnvioFallido

    cors = {"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Methods": "POST, OPTIONS", "Access-Control-Allow-Headers": "Content-Type", "X-Content-Type-Options": "nosniff"}

    async def ruta(request: Request) -> Response:
        if request.method == "OPTIONS":
            return Response(status_code=204, headers=cors)
        crudo = await request.body()
        try:
            datos = json.loads(crudo) if len(crudo) <= 60_000 else None
            leer(datos)
        except (ValueError, TypeError):
            return JSONResponse({"error": "invalido"}, status_code=400, headers=cors)
        if datos.get("web"):  # campo que una persona no ve: lo rellenan los programas de spam
            return JSONResponse({"valido": True, "enviado": True, "puntos": []}, headers=cors)
        ip = (request.headers.get("x-forwarded-for") or (request.client.host if request.client else "?")).split(",")[0].strip()
        if permitido and not permitido(ip):
            return JSONResponse({"error": "limite"}, status_code=429, headers=cors)
        try:
            return JSONResponse(await anyio.to_thread.run_sync(lambda: recibir(db, datos, enviar)), headers=cors)
        except (EnvioFallido, sqlite3.Error, OSError):
            return JSONResponse({"error": "envio"}, status_code=502, headers=cors)

    servidor.custom_route("/avisos", methods=["POST", "OPTIONS"])(ruta)  # type: ignore[attr-defined]
