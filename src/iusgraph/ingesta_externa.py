"""Escribe en el vault las normas que entregan los conectores, sin pasar el articulado por un LLM ni recortar textos.

Produce ``norma.md`` y ``art-<slug>-<fecha>.md`` en ``vault/normas/<carpeta>/``. Si la fuente solo publica el texto de hoy,
las versiones que ya estaban en el vault se conservan y se cierran cuando el artículo cambió.
"""

from __future__ import annotations

import json
import os
import re
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import yaml

from . import fuentes_vivo
from .conectores import NormaFuente, conector_oficial
from .consolidacion import slug_numero
from .jurisdicciones import cargar_proyecto, obtener
from .models import CANONICAL_ID_PATTERNS, parse_iso_date
from .parser import parse_markdown_frontmatter
from .spij_ingest import slugify


def _resolver_bcn_api_key(explicit: str | None = None) -> str | None:
    if explicit and explicit.strip():
        return explicit.strip()
    env_k = os.environ.get(fuentes_vivo.BCN_ENV, "").strip()
    if env_k:
        return env_k
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    candidatos = []
    if local_app:
        candidatos.extend([
            Path(local_app) / "IusGraph" / "desktop_config.json",
            Path(local_app) / "com.dariomorales.iusgraph" / "desktop_config.json",
        ])
    candidatos.append(Path.home() / ".iusgraph" / "desktop_config.json")
    for cfg in candidatos:
        if cfg.exists():
            try:
                data = json.loads(cfg.read_text(encoding="utf-8"))
                k = str(data.get("bcn_api_key") or "").strip()
                if k:
                    return k
            except Exception:
                pass
    return None


def _iso_o_none(val: Any) -> str | None:
    if not val:
        return None
    s = str(val).strip()[:10]
    try:
        return parse_iso_date(s).isoformat()
    except ValueError:
        return None


def _leer(archivo: Path) -> dict[str, Any]:
    meta, cuerpo = parse_markdown_frontmatter(archivo)
    return {**meta, "contenido_md": cuerpo}


def _dump_md(meta: dict[str, Any], body: str) -> str:
    fm = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True).strip()
    return f"---\n{fm}\n---\n\n{body.strip()}\n"


def _slug_articulo_seguro(numero: str, orden: int, usados: set[str]) -> str:
    base = slug_numero(numero or f"art-{orden}")
    base = re.sub(r"[^a-z0-9\-]+", "-", base.lower()).strip("-")
    if not base:
        base = f"item-{orden}"
    cand = base
    n = 2
    while cand in usados:
        cand = f"{base}-p{n}"
        n += 1
    usados.add(cand)
    return cand


def asegurar_materias(vault_dir: Path, materias: list[str]) -> list[str]:
    """Crea la ficha de las materias (y de sus superiores) que aún no existen en el vault."""
    carpeta = vault_dir / "materias"
    existentes = set()
    for f in carpeta.glob("*.md") if carpeta.exists() else ():
        existentes.add(str(_leer(f).get("id")))
    creadas = []
    for m in materias:
        if not CANONICAL_ID_PATTERNS["materia"].match(m):
            raise ValueError(f"Materia inválida '{m}'. Usa minúsculas y guiones: materia/tributario/igv.")
        partes = m.split("/")
        for i in range(2, len(partes) + 1):
            mid = "/".join(partes[:i])
            if mid in existentes:
                continue
            nombre = partes[i - 1].replace("-", " ").capitalize()
            meta = {"entity_type": "materia", "id": mid, "nombre": nombre, "padre_id": "/".join(partes[: i - 1]) if i > 2 else None}
            carpeta.mkdir(parents=True, exist_ok=True)
            ficha = carpeta / f"{'-'.join(partes[1:i])}.md"
            if ficha.exists():  # el archivo ya es de otra materia: no se pisa
                raise ValueError(f"No existe la materia '{mid}'. {ficha.name} ya guarda '{_leer(ficha).get('id')}': usa esa.")
            ficha.write_text(_dump_md(meta, f"# {nombre}"), encoding="utf-8")
            existentes.add(mid)
            creadas.append(mid)
    return creadas


def _mismo_texto(a: str, b: str) -> bool:
    # Sin el encabezado, que lo escribe IusGraph y no la ley
    plano = lambda t: re.sub(r"\s+", " ", t.split("\n\n", 1)[-1]).strip()  # noqa: E731
    return plano(a) == plano(b)


def _nombre_corto(titulo: str) -> str:
    """«Ley 1266 de 2008, por la cual se dictan…» se conoce por lo que va antes de la coma."""
    m = re.match(r"(.{6,80}?\d{4}), por (?:medio|la|el|lo)\b", titulo, re.IGNORECASE)
    return m.group(1) if m else titulo[:110]


def escribir_norma(
    vault_dir: Path,
    n: NormaFuente,
    *,
    materias: list[str],
    nombre_corto: str | None = None,
    tipo_dispositivo: str | None = None,
    resumen_md: str | None = None,
    consolidacion: str = "conector",
    origen_datos: dict[str, Any] | None = None,
    incluir_derogados: bool = False,
    limpiar_carpeta: bool = True,
) -> dict[str, Any]:
    """Escribe una norma y sus artículos. ``limpiar_carpeta=False`` conserva y cierra las versiones anteriores."""
    j = obtener(n.jurisdiccion)
    if j is None:
        raise ValueError(f"El país '{n.jurisdiccion}' no está registrado. Crea paises/{n.jurisdiccion}.yaml (ver docs/PAISES.md).")
    nid = (n.norma_id or "").strip().lower()
    if not CANONICAL_ID_PATTERNS["norma"].match(nid) or nid.split("/", 1)[0] != j.codigo:
        raise ValueError(f"Falta un norma_id válido para '{n.titulo[:80]}' (recibido: '{nid}'). Formato: {j.codigo}/<tipo>/<número>.")
    if not n.articulos:
        raise RuntimeError(f"La fuente no devolvió artículos para {nid}.")
    # Antes de tocar la carpeta: una ley derogada por completo dejaría una norma vacía, y eso frena la publicación
    if not any(a.texto.strip() and (a.estado.upper() != "DEROGADO" or incluir_derogados or n.con_historial) for a in n.articulos):
        raise RuntimeError(f"{nid} {'está derogada y ' if n.derogada else ''}no tiene ningún artículo vigente con texto en la fuente")
    # El segmento del ID manda sobre lo que escribe la fuente: el BOE llama "Real Decreto" al Código Civil
    seg = nid.split("/")[1]
    tipo_disp = tipo_dispositivo or j.segmentos.get(seg) or j.tipo_desde(n.tipo, nid)
    if n.tipo and seg in {j.segmento_de(t) for t in j.piramide}:
        escrito = j.tipo_desde(n.tipo)
        # Una ley estatutaria no tiene segmento propio: su ID empieza como el de cualquier ley
        es_clase_de = bool(escrito and tipo_disp and escrito.startswith(f"{tipo_disp}_") and escrito not in j.segmentos.values())
        if escrito and not tipo_dispositivo and (j.segmento_de(escrito) == seg or es_clase_de):
            tipo_disp = escrito
    if tipo_disp not in j.piramide:
        raise ValueError(f"tipo_dispositivo '{tipo_disp}' inválido para {j.nombre}. Válidos: {sorted(j.piramide)}.")

    hoy = date.today().isoformat()
    version_a = _iso_o_none(n.version_a)
    # Chile: la publicación no puede ser posterior a la versión más antigua (en un TUO de otro país sí)
    antigua = min((d for d in (_iso_o_none(a.vigente_desde) for a in n.articulos) if d), default=None)
    f_pub = _iso_o_none(n.fecha_publicacion)
    if j.codigo == "cl" and antigua and (not f_pub or f_pub > antigua):
        f_pub = antigua
    v_norma = _iso_o_none(n.vigente_desde) or f_pub or version_a or hoy
    f_pub = f_pub or v_norma
    titulo = (n.titulo or nid).strip()

    folder = vault_dir / "normas" / slugify(nid)
    folder.mkdir(parents=True, exist_ok=True)
    abiertas: dict[str, tuple[Path, dict[str, Any]]] = {}
    if limpiar_carpeta or n.con_historial:
        for viejo in folder.glob("art-*.md"):
            viejo.unlink(missing_ok=True)
    else:
        for f in folder.glob("art-*.md"):
            d = _leer(f)
            if not d.get("vigente_hasta"):
                abiertas[str(d["id"]).split("/art/", 1)[1].split("@", 1)[0]] = (f, d)

    norma_meta: dict[str, Any] = {
        "entity_type": "norma",
        "id": nid,
        "jurisdiccion": j.codigo,
        "titulo": titulo,
        "nombre_corto": (nombre_corto or _nombre_corto(titulo)).strip(),
        "tipo_dispositivo": tipo_disp,
        "numero": str(n.numero or nid.rsplit("/", 1)[-1]).strip(),
        "rango_jerarquico": int(j.piramide[tipo_disp]),
        "ambito_competencial": "NACIONAL",
        "sector": (n.emisor or j.nombre).strip(),
        "fecha_publicacion": f_pub,
        "vigente_desde": v_norma,
        "vigente_hasta": None,
        "estado": "DEROGADA" if n.derogada else "VIGENTE",
        "fuente_oficial": n.fuente_oficial or "",
        "fecha_ultima_modificacion": version_a or v_norma,
        "nota_vigencia": f"Texto obtenido de {n.fuente or 'la fuente indicada'} al {version_a or hoy}, sin edición.",
        "materias": list(materias),
        "fecha_auditoria_fuente": hoy,
        **n.extra,
    }
    if origen_datos:
        norma_meta["origen_datos"] = origen_datos
    cuerpo = resumen_md.strip() if resumen_md else f"# {titulo}\n\nTexto obtenido de {n.fuente or 'la fuente indicada'}" + (f" ({n.fuente_oficial})." if n.fuente_oficial else ".")
    (folder / "norma.md").write_text(_dump_md(norma_meta, cuerpo), encoding="utf-8")

    usados: set[str] = set()
    slug_de: dict[str, str] = {}  # las versiones de un artículo comparten slug
    ordenes: dict[str, int] = {}
    cuenta = {"escritos": 0, "sin_cambios": 0, "modificados": 0, "derogados": 0, "vacios": 0}
    vistos: set[str] = set()
    for i, a in enumerate(n.articulos, 1):
        estado = a.estado.upper()
        historico = bool(a.vigente_hasta)
        # Con historial, el artículo derogado cierra la cadena de versiones y se conserva
        if estado == "DEROGADO" and not incluir_derogados and not n.con_historial:
            cuenta["derogados"] += 1
            continue
        texto = a.texto.strip()
        if not texto:
            cuenta["vacios"] += 1
            continue
        num = str(a.numero or i).strip()
        clave = a.clave or num
        if n.con_historial and clave in slug_de:
            slug = slug_de[clave]
        else:
            slug = slug_de[clave] = _slug_articulo_seguro(num, i, usados)
            ordenes[slug] = i
        v_art = _iso_o_none(a.vigente_desde) or version_a or v_norma
        aid = f"{nid}/art/{slug}@{v_art}"
        encabezado = num if not re.match(r"\d|[IVXLCDM]+\b|[úu]nico", num, re.IGNORECASE) else f"Artículo {num}" if j.idioma == "es" else f"{num}"
        contenido = encabezado + (f".- {a.titulo}" if a.titulo and not a.titulo.lower().startswith("art") else "") + f"\n\n{texto}"
        if historico and estado == "VIGENTE":
            estado = "SUSTITUIDO"
        meta: dict[str, Any] = {
            "entity_type": "articulo",
            "id": aid,
            "jurisdiccion": j.codigo,
            "norma_id": nid,
            "numero_articulo": num,
            "titulo_articulo": a.titulo or encabezado,
            "vigente_desde": v_art,
            "vigente_hasta": _iso_o_none(a.vigente_hasta),
            "estado": estado,
            "materias": list(materias),
            "consolidacion": consolidacion,
            "orden_documento": ordenes[slug],
            **{k: v for k, v in a.extra.items() if v},
        }
        if a.notas:
            meta["notas_fuente"] = list(a.notas)
            if any(str(x).startswith("Cotejar:") for x in a.notas):
                meta["requiere_cotejo"] = True
        vistos.add(slug)
        previa = abiertas.get(slug)
        if previa:
            f_prev, d_prev = previa
            if _mismo_texto(str(d_prev.get("contenido_md") or ""), contenido):
                cuenta["sin_cambios"] += 1
                continue
            cuenta["modificados"] += 1
            if v_art <= str(d_prev["vigente_desde"]):  # la fuente no dice cuándo cambió: rige desde que se detectó
                v_art = max(hoy, (date.fromisoformat(str(d_prev["vigente_desde"])) + timedelta(days=1)).isoformat())
                meta["id"], meta["vigente_desde"] = f"{nid}/art/{slug}@{v_art}", v_art
                meta["requiere_cotejo"] = True
            _cerrar(f_prev, v_art, "SUSTITUIDO")
        (folder / f"art-{slug}-{v_art}.md").write_text(_dump_md(meta, contenido), encoding="utf-8")
        cuenta["escritos"] += 1
    for slug, (f, _) in abiertas.items():  # ya no está en el texto de hoy
        if slug not in vistos:
            _cerrar(f, hoy, "DEROGADO")
            cuenta["derogados"] += 1

    return {
        "ok": True,
        "norma_id": nid,
        "pais": j.codigo,
        "carpeta": str(folder),
        "titulo": titulo,
        "fuente_oficial": n.fuente_oficial,
        "version_a": version_a,
        "articulos_escritos": cuenta["escritos"],
        "sin_cambios": cuenta["sin_cambios"],
        "modificados": cuenta["modificados"],
        "omitidos_derogados": cuenta["derogados"],
        "omitidos_vacios": cuenta["vacios"],
    }


def _cerrar(archivo: Path, desde_nueva: str, estado: str) -> None:
    """Cierra una versión el día anterior a la que la reemplaza."""
    t = archivo.read_text(encoding="utf-8")
    m = re.match(r"^---\n(.*?)\n---\n", t, re.DOTALL)
    assert m, archivo
    meta = yaml.safe_load(m.group(1))
    meta["vigente_hasta"] = (date.fromisoformat(desde_nueva) - timedelta(days=1)).isoformat()
    if meta["vigente_hasta"] < str(meta["vigente_desde"]):
        meta["vigente_hasta"] = str(meta["vigente_desde"])
    meta["estado"] = estado
    archivo.write_text(_dump_md(meta, t[m.end():]), encoding="utf-8")


def importar(
    vault_dir: Path,
    nombre_conector: str,
    opciones: dict[str, Any],
    *,
    materias: list[str] | None = None,
    tipo_dispositivo: str | None = None,
    incluir_derogados: bool = False,
) -> dict[str, Any]:
    """Trae una o varias normas con un conector y las deja en el vault. Volver a importar actualiza sin perder el historial."""
    from .conectores import conector

    cargar_proyecto(vault_dir)
    c = conector(nombre_conector)
    hechas, errores = [], []
    for n in c.obtener(**opciones):
        mats = list(materias or n.materias or ["materia/general"])
        try:
            asegurar_materias(vault_dir, mats)
            hechas.append(escribir_norma(vault_dir, n, materias=mats, tipo_dispositivo=tipo_dispositivo, consolidacion=c.nombre,
                                         origen_datos={"conector": c.nombre, "opciones": _opciones_guardables(opciones)},
                                         incluir_derogados=incluir_derogados, limpiar_carpeta=False))
        except (ValueError, RuntimeError) as e:
            errores.append({"norma": n.norma_id or n.titulo[:100], "error": str(e)})
    if not hechas and not errores:
        errores.append({"norma": None, "error": "La fuente no devolvió normas."})
    return {"ok": not errores, "normas": len(hechas), "articulos_escritos": sum(h["articulos_escritos"] for h in hechas),
            "detalle": hechas, "errores": errores}


def _opciones_guardables(o: dict[str, Any]) -> dict[str, Any]:
    """Lo necesario para repetir la importación, sin claves ni direcciones con usuario y contraseña."""
    return {k: v for k, v in o.items() if v not in (None, "") and not re.search(r"key|clave|token|password", k, re.IGNORECASE)
            and not re.search(r"://[^/@\s]+:[^/@\s]+@", str(v))}


def actualizar(vault_dir: Path, norma_id: str | None = None) -> dict[str, Any]:
    """Vuelve a consultar la fuente de cada norma importada y registra lo que cambió."""
    pedidos: dict[str, dict[str, Any]] = {}
    for f in sorted((vault_dir / "normas").glob("*/norma.md")):
        d = _leer(f)
        o = d.get("origen_datos")
        if o and (not norma_id or d.get("id") == norma_id):
            clave = json.dumps(o, sort_keys=True, default=str)
            pedidos.setdefault(clave, {**o, "materias": list(d.get("materias") or []), "normas": []})["normas"].append(d["id"])
    detalle, errores = [], []
    for p in pedidos.values():
        try:
            r = importar(vault_dir, p["conector"], dict(p.get("opciones") or {}), materias=p["materias"])
            detalle += [{k: h[k] for k in ("norma_id", "articulos_escritos", "sin_cambios", "modificados")} for h in r["detalle"]]
            errores += r["errores"]
        except (ValueError, RuntimeError, OSError) as e:
            errores.append({"norma": ", ".join(p["normas"][:5]), "error": str(e)})
    return {"ok": not errores, "normas": len(detalle), "con_cambios": [d for d in detalle if d["modificados"]], "detalle": detalle, "errores": errores}


def ingestar_norma_externa(
    vault_dir: Path,
    *,
    pais: str,
    materias: list[str],
    norma_id: str | None = None,
    titulo: str | None = None,
    nombre_corto: str | None = None,
    tipo_dispositivo: str | None = None,
    vigente_desde: str | None = None,
    fecha_publicacion: str | None = None,
    sector: str | None = None,
    resumen_md: str | None = None,
    id_norma: str | int | None = None,
    tipo: str | None = None,
    numero: str | int | None = None,
    anio: int | None = None,
    nombre: str | None = None,
    fecha: str | None = None,
    bcn_api_key: str | None = None,
    incluir_derogados: bool = False,
    limpiar_carpeta: bool = True,
) -> dict[str, Any]:
    """Descarga una norma completa de la fuente oficial del país (la que declara su ficha) y la escribe en `vault_dir`."""
    cargar_proyecto(vault_dir)
    p = fuentes_vivo._sin_tildes(pais).strip()
    c = conector_oficial(p)
    if c is None:
        raise ValueError(f"No hay una fuente oficial en línea para {pais!r}. Usa `iusgraph importar` con otro conector (ver docs/CONECTORES.md).")
    opciones: dict[str, Any] = {"tipo": tipo, "numero": numero, "anio": anio, "nombre": nombre, "id_norma": id_norma, "fecha": fecha}
    if p == "cl":
        opciones["bcn_api_key"] = _resolver_bcn_api_key(bcn_api_key)
    n = next(iter(c.obtener(**opciones)), None)
    if n is None or not n.articulos:
        raise RuntimeError(f"La fuente oficial no devolvió artículos para {norma_id or id_norma or nombre or numero}.")
    n.norma_id = norma_id or n.norma_id
    n.titulo = titulo or n.titulo
    n.emisor = sector or n.emisor
    n.numero = str(numero or n.numero or (n.norma_id or "").rsplit("/", 1)[-1]).strip()
    if p == "co" and anio and f"-{anio}" not in n.numero:
        n.numero = f"{n.numero}-{anio}"
    n.vigente_desde = _iso_o_none(vigente_desde) or _iso_o_none(fecha_publicacion) or n.vigente_desde or (f"{int(anio)}-01-01" if anio else None)
    n.fecha_publicacion = _iso_o_none(fecha_publicacion) or n.fecha_publicacion
    return escribir_norma(
        vault_dir, n, materias=materias, nombre_corto=nombre_corto, tipo_dispositivo=tipo_dispositivo, resumen_md=resumen_md,
        consolidacion={"cl": "bcn-automatica", "co": "senado-automatica"}.get(p, c.nombre),
        incluir_derogados=incluir_derogados, limpiar_carpeta=limpiar_carpeta,
    )
