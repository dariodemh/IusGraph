"""Wiki jurídica viva (pilar 1): esqueleto determinista, escritura con secciones protegidas y detección de vigencia.

Reglas (docs/ARQUITECTURA_V0.3.md §4):
- El servidor arma las secciones factuales desde la base (marco normativo, evolución, jurisprudencia, antinomias).
  La síntesis la escribe el agente MCP y queda marcada `origen="llm"`.
- Secciones delimitadas por `<!-- iusgraph:section … -->`. El writer solo reescribe secciones gestionadas cuyo hash
  coincide con el registrado; si un humano las editó, NO las pisa: devuelve la versión nueva como conflicto.
- `managed="false"` (notas libres) y todo texto fuera de marcadores se preserva byte a byte.
- Citas literales `> [!cita] <id>` deben ser subcadena exacta del texto oficial citado (lo verifica el validador).
- Generar o actualizar una wiki es SIEMPRE opt-in: solo vía `wiki_preparar` + `confirmar_revision`.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections.abc import Callable
from datetime import date, datetime, timezone
from itertools import zip_longest
from pathlib import Path
from typing import Any

import yaml

from .jurisdicciones import PatronConPais, codigo_de, nombres
from .models import hash_contenido, is_active_at_date, normalizar_texto, separar_notas_editoriales

SECCION_RE = re.compile(
    r"<!--\s*iusgraph:section\s+(?P<attrs>[^>]*?)-->\n?(?P<body>.*?)<!--\s*/iusgraph:section\s*-->",
    re.DOTALL,
)
ATTR_RE = re.compile(r'(\w+)="([^"]*)"')
ID_CANONICO_RE = PatronConPais(
    r"`({jur}/[a-z0-9\-]+/[a-z0-9\-]+(?:/(?:art|jur|prov)/[a-z0-9\-]+)?(?:/[a-z0-9\-]+)?(?:@\d{4}-\d{2}-\d{2})?|antinomia/[a-z0-9\-]+)`"
)
CITA_LITERAL_RE = re.compile(r"^>\s*\[!cita\]\s*(?P<id>\S+)\s*\n(?P<cuerpo>(?:>.*(?:\n|$))+)", re.MULTILINE)
WIKI_LINK_RE = re.compile(r"\[\[wiki/([a-z0-9\-]+)(?:\|([^\]]+))?\]\]|`wiki/([a-z0-9\-]+)`")

RELACIONES_WIKI = {"relacionada", "subtema", "marco_general", "contrasta_con", "complementa"}
_AUTORES_GENERICOS = {"", "agente-mcp", "agente", "mcp", "bot", "sin indicar", "anonimo", "anónimo", "usuario", "sistema"}
_GITHUB_HANDLE_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?$")


def parsear_atribucion(raw: Any) -> dict[str, str] | None:
    """Normaliza una atribución de colaborador desde string ('Ana Pérez (@anaperez)') o dict ({nombre, github, url, rol})."""
    if not raw:
        return None
    if isinstance(raw, str):
        txt = raw.strip()
        if not txt or txt.lower() in _AUTORES_GENERICOS:
            return None
        gh = ""
        m_gh = re.search(r"\(\s*@([A-Za-z0-9-]+)\s*\)", txt)
        if m_gh:
            gh = m_gh.group(1)
            txt = (txt[: m_gh.start()] + txt[m_gh.end() :]).strip(" -·,")
        elif txt.startswith("@") and _GITHUB_HANDLE_RE.match(txt[1:]):
            gh = txt[1:]
            txt = f"@{gh}"
        url = ""
        m_url = re.search(r"(https?://\S+)", txt)
        if m_url:
            url = m_url.group(1).rstrip(").,;")
            txt = (txt[: m_url.start()] + txt[m_url.end() :]).strip(" -·,")
        nombre = txt.strip() or (f"@{gh}" if gh else "")
        if not nombre or nombre.lower() in _AUTORES_GENERICOS:
            return None
        out: dict[str, str] = {"nombre": nombre[:120]}
        if gh and _GITHUB_HANDLE_RE.match(gh):
            out["github"] = gh
        if url.startswith(("http://", "https://")):
            out["url"] = url[:300]
        return out
    if isinstance(raw, dict):
        nombre = str(raw.get("nombre") or raw.get("name") or raw.get("autor") or "").strip()
        gh = str(raw.get("github") or raw.get("handle") or "").strip().lstrip("@")
        url = str(raw.get("url") or raw.get("web") or raw.get("linkedin") or "").strip()
        rol = str(raw.get("rol") or raw.get("afiliacion") or raw.get("role") or "").strip()
        if not nombre and gh:
            nombre = f"@{gh}"
        if not nombre or nombre.lower() in _AUTORES_GENERICOS:
            return None
        out = {"nombre": nombre[:120]}
        if gh and _GITHUB_HANDLE_RE.match(gh):
            out["github"] = gh
        if url.startswith(("http://", "https://")):
            out["url"] = url[:300]
        if rol:
            out["rol"] = rol[:120]
        return out
    return None


def normalizar_colaboradores(items: Any) -> list[dict[str, str]]:
    """Deduplica y fusiona entradas de colaboradores preservando orden."""
    if not items:
        return []
    lista = items if isinstance(items, list) else [items]
    por_clave: dict[str, dict[str, str]] = {}
    orden: list[str] = []
    for raw in lista:
        c = parsear_atribucion(raw)
        if not c:
            continue
        clave = (c.get("github") or c["nombre"]).lower()
        if clave in por_clave:
            for k in ("github", "url", "rol"):
                if c.get(k) and not por_clave[clave].get(k):
                    por_clave[clave][k] = c[k]
            if c["nombre"] and not c["nombre"].startswith("@") and por_clave[clave]["nombre"].startswith("@"):
                por_clave[clave]["nombre"] = c["nombre"]
        else:
            por_clave[clave] = dict(c)
            orden.append(clave)
    return [por_clave[k] for k in orden]


def formatear_atribucion_md(col: dict[str, str]) -> str:
    """Representación Markdown limpia de un colaborador para PRs y reportes."""
    partes = [f"**{col['nombre']}**"]
    if col.get("github"):
        partes.append(f"([@{col['github']}](https://github.com/{col['github']}))")
    if col.get("rol"):
        partes.append(f"— {col['rol']}")
    if col.get("url"):
        partes.append(f"· {col['url']}")
    return " ".join(partes)


def inyectar_colaborador_en_wiki_md(contenido_md: str, atribucion: Any) -> str:
    """Agrega un colaborador al frontmatter YAML de una página wiki sin alterar su cuerpo."""
    col = parsear_atribucion(atribucion)
    if not col or not contenido_md.startswith("---\n"):
        return contenido_md
    partes = contenido_md.split("\n---\n", 1)
    if len(partes) != 2:
        return contenido_md
    meta = yaml.safe_load(partes[0][4:]) or {}
    if not isinstance(meta, dict) or meta.get("entity_type") != "wiki":
        return contenido_md
    prev = meta.get("colaboradores") or []
    combinados = normalizar_colaboradores(list(prev) + [col])
    if combinados == prev:
        return contenido_md
    meta["colaboradores"] = combinados
    fm = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True).strip()
    return f"---\n{fm}\n---\n{partes[1]}"
SECCIONES_HISTORICAS = {"evolucion"}
SECCIONES_FIJAS = {"sintesis", "marco-normativo", "evolucion", "jurisprudencia", "antinomias", "observaciones", "notas-libres"}
ORDEN_SECCIONES = ["sintesis", "marco-normativo", "evolucion", "jurisprudencia", "antinomias", "observaciones", "notas-libres"]
ORDEN_POST_SUBCAPITULOS = ["marco-normativo", "evolucion", "jurisprudencia", "antinomias", "observaciones", "notas-libres"]
TITULOS = {
    "sintesis": "Síntesis",
    "marco-normativo": "Marco normativo vigente",
    "evolucion": "Evolución normativa",
    "jurisprudencia": "Jurisprudencia y criterios",
    "antinomias": "Antinomias y tensiones interpretativas",
    "observaciones": "Observaciones (humanas)",
    "notas-libres": "Notas del autor",
}
PLACEHOLDER_SINTESIS = "_Pendiente: la síntesis la redacta el agente (nivel_confianza: llm) y la revisa un humano._"


def _hash(texto: str) -> str:
    return "sha256:" + hashlib.sha256(normalizar_texto(texto).encode("utf-8")).hexdigest()[:24]


# --------------------------------------------------------------------------------------------------------------
# Parseo / render de secciones
# --------------------------------------------------------------------------------------------------------------
def parsear_secciones(body: str) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for m in SECCION_RE.finditer(body):
        attrs = dict(ATTR_RE.findall(m.group("attrs")))
        out[attrs.get("id", f"_{len(out)}")] = {"attrs": attrs, "body": m.group("body"), "span": m.span()}
    return out


def _attrs_str(attrs: dict[str, str]) -> str:
    return " ".join(f'{k}="{v}"' for k, v in attrs.items())


def _reconstruir(attrs: dict[str, str], body: str) -> str:
    return f"<!-- iusgraph:section {_attrs_str(attrs)} -->\n{body}<!-- /iusgraph:section -->"


def _slug_seccion(valor: str) -> str:
    s = re.sub(r"[^a-z0-9\-]+", "-", (valor or "").lower().replace("_", "-")).strip("-")
    return s or "subcapitulo"


def _titulo_seccion(sid: str, titulo: str | None = None) -> str:
    if titulo and titulo.strip():
        return titulo.strip()
    if sid in TITULOS:
        return TITULOS[sid]
    limpio = re.sub(r"[_-]+", " ", sid).strip()
    return limpio[:1].upper() + limpio[1:] if limpio else "Subcapítulo"


def _strip_heading_duplicado(contenido: str, titulo: str) -> str:
    lines = contenido.strip().splitlines()
    if not lines:
        return ""
    m = re.match(r"^#{2,3}\s+(.+)$", lines[0].strip())
    if m and normalizar_texto(m.group(1)).lower() == normalizar_texto(titulo).lower():
        return "\n".join(lines[1:]).lstrip("\n")
    return contenido.strip()


def render_seccion(sid: str, contenido: str, managed: str, origen: str, titulo: str | None = None) -> str:
    contenido = contenido.strip("\n") + "\n"
    attrs = f'id="{sid}"'
    if titulo and sid not in SECCIONES_FIJAS:
        safe_titulo = titulo.replace('"', "'").strip()
        attrs += f' titulo="{safe_titulo}"'
    attrs += f' managed="{managed}" origen="{origen}"'
    if managed != "false":
        attrs += f' hash="{_hash(contenido)}"'
    return f"<!-- iusgraph:section {attrs} -->\n{contenido}<!-- /iusgraph:section -->"


def normalizar_wikis_relacionadas(
    items: list[Any] | None,
    propia_id: str | None = None,
) -> list[dict[str, str]]:
    """Normaliza una lista de referencias a otras wikis (`str` o `{id, relacion, nota}`)."""
    out: list[dict[str, str]] = []
    vistos: set[str] = set()
    for it in items or []:
        if isinstance(it, str):
            raw_id, rel, nota = it.strip(), "relacionada", ""
        elif isinstance(it, dict):
            raw_id = str(it.get("id") or it.get("slug") or "").strip()
            rel = str(it.get("relacion") or "relacionada").strip().lower()
            nota = str(it.get("nota") or "").strip()
        else:
            continue
        if not raw_id:
            continue
        wid = raw_id if raw_id.startswith("wiki/") else f"wiki/{raw_id}"
        if not re.match(r"^wiki/[a-z0-9\-]+$", wid) or wid == propia_id or wid in vistos:
            continue
        if rel not in RELACIONES_WIKI:
            rel = "relacionada"
        entry: dict[str, str] = {"id": wid, "relacion": rel}
        if nota:
            entry["nota"] = nota
        out.append(entry)
        vistos.add(wid)
    return out


def extraer_enlaces_wiki(
    body: str,
    wikis_relacionadas: list[Any] | None = None,
    propia_id: str | None = None,
) -> list[dict[str, str]]:
    """Combina `wikis_relacionadas` declaradas y enlaces `[[wiki/<slug>]]` / `` `wiki/<slug>` `` en el cuerpo."""
    out = normalizar_wikis_relacionadas(wikis_relacionadas, propia_id=propia_id)
    vistos = {x["id"] for x in out}
    for m in WIKI_LINK_RE.finditer(body or ""):
        slug = m.group(1) or m.group(3)
        if not slug:
            continue
        wid = f"wiki/{slug}"
        if wid == propia_id or wid in vistos:
            continue
        out.append({"id": wid, "relacion": "relacionada"})
        vistos.add(wid)
    return out


def extraer_subcapitulos(body: str) -> list[dict[str, str]]:
    """Devuelve los subcapítulos temáticos (id y título) de una página wiki."""
    out: list[dict[str, str]] = []
    for sid, sec in parsear_secciones(body or "").items():
        if sid in SECCIONES_FIJAS:
            continue
        titulo = sec["attrs"].get("titulo")
        if not titulo:
            for ln in sec["body"].splitlines():
                hm = re.match(r"^##\s+(.+)$", ln.strip())
                if hm:
                    titulo = hm.group(1).strip()
                    break
        out.append({"id": sid, "titulo": _titulo_seccion(sid, titulo)})
    return out


def extraer_dependencias(body: str) -> list[str]:
    ids: list[str] = []
    for sid, sec in parsear_secciones(body).items():
        if sec["attrs"].get("managed") == "false" or sid in SECCIONES_HISTORICAS:
            continue  # la evolución cita versiones pasadas a propósito: no son dependencias vigentes
        for m in ID_CANONICO_RE.finditer(sec["body"]):
            ids.append(m.group(1))
        for m in CITA_LITERAL_RE.finditer(sec["body"]):
            ids.append(m.group("id"))
    return list(dict.fromkeys(ids))


def extraer_citas_literales(body: str) -> list[tuple[str, str]]:
    out = []
    for m in CITA_LITERAL_RE.finditer(body):
        cuerpo = "\n".join(l.lstrip(">").strip() for l in m.group("cuerpo").splitlines())
        out.append((m.group("id"), cuerpo.strip()))
    return out


def verificar_cita_literal(cita: str, texto_oficial: str) -> bool:
    normativo, _ = separar_notas_editoriales(texto_oficial)
    cita_n = normalizar_texto(cita.strip().strip("“”\"…").rstrip("."))
    return bool(cita_n) and cita_n in normalizar_texto(normativo)


# Una frase más corta («el pagaré») aparece en cualquier artículo y no respalda nada
FRASE_MINIMA = 25


def normalizar_citas(citas: Any) -> list[dict[str, str]]:
    """`[{articulo_id, frase}]` sin repetir; si un artículo trae varias frases, todas se conservan."""
    out: dict[tuple[str, str], dict[str, str]] = {}
    for c in citas or []:
        if isinstance(c, dict) and c.get("articulo_id") and str(c.get("frase") or "").strip():
            c = {"articulo_id": str(c["articulo_id"]).strip(), "frase": " ".join(str(c["frase"]).split())}
            out.setdefault((c["articulo_id"], c["frase"]), c)
    return list(out.values())


def articulos_afirmados(body: str) -> list[str]:
    """Artículos que cita el texto redactado (no las tablas, que salen de la base, ni lo que escribe una persona)."""
    ids: list[str] = []
    for sec in parsear_secciones(body).values():
        if sec["attrs"].get("origen") == "llm" and sec["attrs"].get("managed") != "false":
            ids += [i for i in ID_CANONICO_RE.findall(sec["body"]) if "/art/" in i]
    return list(dict.fromkeys(ids))


def revisar_citas(body: str, citas: Any, texto_de: Callable[[str], str | None], *, completo: bool = False) -> list[str]:
    """Cada artículo citado en lo redactado necesita una frase suya, literal. Devuelve lo que falla.

    `texto_de` da el texto oficial de un artículo, o None si no está; el núcleo de `vault/` no los trae todos,
    por eso solo el corpus `completo` puede decir que un artículo citado no existe.
    """
    frases: dict[str, list[str]] = {}
    for c in normalizar_citas(citas):
        frases.setdefault(c["articulo_id"], []).append(c["frase"])
    for i, frase in extraer_citas_literales(body):
        frases.setdefault(i, []).append(frase)
    errores = []
    for i in articulos_afirmados(body):
        if completo and texto_de(i) is None:
            errores.append(f"cita un artículo inexistente '{i}'.")
        elif i not in frases:
            errores.append(f"cita {i} sin una frase literal de ese artículo que respalde lo que dice (`citas`: [{{articulo_id, frase}}]).")
    for i, lista in frases.items():
        texto = texto_de(i)
        for frase in lista:
            if len(frase) < FRASE_MINIMA:
                errores.append(f"la frase de {i} es demasiado corta para respaldar algo: «{frase}».")
            elif texto is not None and not verificar_cita_literal(frase, texto):
                errores.append(f"la frase atribuida a {i} no aparece en su texto oficial: «{frase[:80]}».")
    return errores


# --------------------------------------------------------------------------------------------------------------
# Esqueleto determinista desde la base compilada
# --------------------------------------------------------------------------------------------------------------
def _rows(cur: sqlite3.Cursor, sql: str, params: tuple = ()) -> list[dict[str, Any]]:
    return [json.loads(r[0]) for r in cur.execute(sql, params).fetchall()]


def _tabla_existe(cur: sqlite3.Cursor, nombre: str) -> bool:
    return cur.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (nombre,)).fetchone() is not None


def _wikilink(rec: dict[str, Any], etiqueta: str) -> str:
    src = rec.get("_source_file")
    return f"[[{src[:-3]}|{etiqueta}]]" if isinstance(src, str) and src.endswith(".md") else etiqueta


def _fts_query(texto: str) -> str:
    toks = [t for t in re.findall(r"[\wáéíóúñü]+", texto.lower()) if len(t) > 3]
    return " OR ".join(f'"{t}"' for t in toks[:12])


def _repartir_por_pais(articulos: list[dict[str, Any]], pedidos: set[str]) -> list[dict[str, Any]]:
    """Lo pedido por su id va primero; el resto se turna entre países, para que el primero no llene la página."""
    colas: dict[str, list[dict[str, Any]]] = {}
    for a in articulos:
        if a["id"] not in pedidos:
            colas.setdefault(codigo_de(a["norma_id"]) or "", []).append(a)
    turnos = [a for ronda in zip_longest(*colas.values()) for a in ronda if a is not None]
    return [a for a in articulos if a["id"] in pedidos] + turnos


def construir_esqueleto(
    db_path: Path,
    *,
    materias: list[str] | None = None,
    consulta: str | None = None,
    jurisdicciones: list[str] | None = None,
    fecha_corte: str | None = None,
    articulos_ids: list[str] | None = None,
    max_articulos: int = 25,
) -> dict[str, Any]:
    """Selecciona normas/artículos vigentes a `fecha_corte` y arma las secciones factuales (sin LLM)."""
    fecha_corte = fecha_corte or date.today().isoformat()
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    candidatos: dict[str, dict[str, Any]] = {}

    def _ok(a: dict[str, Any]) -> bool:
        if jurisdicciones and a.get("jurisdiccion") not in jurisdicciones:
            return False
        return is_active_at_date(a.get("vigente_desde"), a.get("vigente_hasta"), fecha_corte) and str(a.get("estado", "")).upper() not in {"SUSTITUIDO", "DEROGADO", "INCONSTITUCIONAL"}

    for aid in articulos_ids or []:
        for a in _rows(cur, "SELECT payload_json FROM articulos WHERE id = ?", (aid,)):
            candidatos[a["id"]] = a
    for mid in materias or []:
        for a in _rows(cur, "SELECT payload_json FROM articulos WHERE materias_json LIKE ?", (f'%"{mid}%',)):
            if _ok(a):
                candidatos.setdefault(a["id"], a)
    if consulta and len(candidatos) < max_articulos:
        q = _fts_query(consulta)
        if q:
            for (aid,) in cur.execute("SELECT id FROM articulos_fts WHERE articulos_fts MATCH ? ORDER BY rank LIMIT ?", (q, max_articulos * 3)).fetchall():
                for a in _rows(cur, "SELECT payload_json FROM articulos WHERE id = ?", (aid,)):
                    if _ok(a):
                        candidatos.setdefault(a["id"], a)
    articulos = _repartir_por_pais(list(candidatos.values()), set(articulos_ids or []))[:max_articulos]
    norma_ids = sorted({a["norma_id"] for a in articulos})
    normas = {n["id"]: n for nid in norma_ids for n in _rows(cur, "SELECT payload_json FROM normas WHERE id = ?", (nid,))}
    linajes = {a.get("linaje_id") or f"{a['norma_id']}/prov/{a['id'].split('/art/')[1].split('@')[0]}" for a in articulos}

    # Marco normativo: una página de un país lista sus normas; una de varios las agrupa por país
    marco: list[str] = []
    paises = sorted({(codigo_de(nid) or "") for nid in norma_ids}, key=lambda c: nombres([c]))
    for pais in paises:
        if len(paises) > 1:
            marco += [f"### {nombres([pais])[0]}", ""]
        for nid in (n for n in norma_ids if (codigo_de(n) or "") == pais):
            marco.append(f"{'####' if len(paises) > 1 else '###'} {normas.get(nid, {}).get('titulo', nid)} (`{nid}`)")
            for a in sorted((x for x in articulos if x["norma_id"] == nid), key=lambda x: x["id"]):
                etiqueta = f"Art. {a.get('numero_articulo')} — {a.get('titulo_articulo') or ''}".strip(" —")
                marco.append(f"- {_wikilink(a, etiqueta)} · `{a['id']}` · vigente desde {a.get('vigente_desde')}")
            marco.append("")

    # Evolución: versiones por linaje + aristas que modifican/derogan/sistematizan
    eventos: list[tuple[str, str, str]] = []
    if _tabla_existe(cur, "articulos") and linajes:
        ph = ",".join("?" * len(linajes))
        try:
            for a in _rows(cur, f"SELECT payload_json FROM articulos WHERE linaje_id IN ({ph})", tuple(linajes)):
                futura = str(a.get("vigente_desde") or "") > fecha_corte
                hito = f"Versión del art. {a.get('numero_articulo')} ({'entra en vigor en esta fecha' if futura else a.get('estado')})"
                if a.get("vigente_hasta"):
                    hito += f", vigente hasta {a['vigente_hasta']}"
                eventos.append((str(a.get("vigente_desde")), hito, a["id"]))
        except sqlite3.OperationalError:
            pass
    objetivos = set(norma_ids) | {a["id"] for a in articulos}
    for ar in _rows(cur, "SELECT payload_json FROM aristas WHERE tipo IN ('MODIFICA','DEROGA_EXPRESAMENTE','DEROGA_TACITAMENTE','SISTEMATIZA_TUO','INCORPORA','DECLARA_INCONSTITUCIONAL')"):
        if ar.get("destino_id") in objetivos:
            org = _rows(cur, "SELECT payload_json FROM normas WHERE id = ?", (ar["origen_id"],))
            f = (org[0].get("fecha_publicacion") or org[0].get("vigente_desde")) if org else ""
            eventos.append((str(f or "s/f"), f"{ar['tipo']}: {ar.get('justificacion', '')}".strip(), ar["origen_id"]))
    evol = ["| Fecha | Hito | ID |", "|---|---|---|"] + [f"| {f} | {h} | `{i}` |" for f, h, i in sorted(set(eventos))]

    # Jurisprudencia
    jur: dict[str, dict[str, Any]] = {}
    if _tabla_existe(cur, "jur_citas") and linajes:
        ph = ",".join("?" * len(linajes))
        for (jid,) in cur.execute(f"SELECT DISTINCT jur_id FROM jur_citas WHERE linaje_id IN ({ph})", tuple(linajes)).fetchall():
            for j in _rows(cur, "SELECT payload_json FROM jurisprudencia WHERE id = ?", (jid,)):
                jur[j["id"]] = j
    for mid in materias or []:
        for j in _rows(cur, "SELECT payload_json FROM jurisprudencia WHERE materias_json LIKE ?", (f'%"{mid}%',)):
            jur.setdefault(j["id"], j)
    jur_lines = []
    for j in sorted(jur.values(), key=lambda x: str(x.get("fecha_resolucion"))):
        ratio = j.get("ratio_decidendi_resumen") or j.get("ratio_decidendi") or ""
        jur_lines.append(
            f"- **{j.get('organo')} — Exp. {j.get('expediente')}** ({j.get('fecha_resolucion')}) · `{j['id']}` · "
            f"fuerza: {j.get('fuerza_vinculante') or ('precedente vinculante' if j.get('es_precedente_vinculante') else 's/d')}\n"
            f"  - Resumen (no es texto oficial): {ratio}"
        )

    # Antinomias
    ant_lines = []
    for ant in _rows(cur, "SELECT payload_json FROM antinomias"):
        if {ant.get("norma_a_id"), ant.get("norma_b_id")} & (objetivos | set(norma_ids)) or any(
            str(ant.get(k, "")).startswith(tuple(f"{n}/" for n in norma_ids)) for k in ("norma_a_id", "norma_b_id")
        ):
            ant_lines.append(f"- **{ant.get('titulo')}** · `{ant['id']}` · estado: {ant.get('estado')} · criterios: {', '.join(ant.get('criterios_aplicables', []))}")

    # Observaciones públicas sobre las dependencias
    obs_lines = []
    if _tabla_existe(cur, "observaciones"):
        ids = list(objetivos | linajes)
        ph = ",".join("?" * len(ids))
        for o in _rows(cur, f"SELECT payload_json FROM observaciones WHERE vigente = 1 AND (target_id IN ({ph}) OR linaje_id IN ({ph}))", tuple(ids) * 2):
            obs_lines.append(f"- [{o.get('tipo')}] {o.get('contenido_md', '').strip()[:400]} — *{o.get('autor')}*, {str(o.get('fecha'))[:10]} · `{o['target_id']}`")
    conn.close()

    return {
        "fecha_corte": fecha_corte,
        "articulos": [a["id"] for a in articulos],
        "normas": norma_ids,
        "jurisprudencia": list(jur),
        "secciones": {
            "marco-normativo": "\n".join(marco).strip() or "_Sin artículos vigentes seleccionados._",
            "evolucion": "\n".join(evol) if eventos else "_Sin hitos registrados en el grafo._",
            "jurisprudencia": "\n".join(jur_lines) or "_Sin jurisprudencia vinculada en el grafo._",
            "antinomias": "\n".join(ant_lines) or "_Sin antinomias registradas._",
            "observaciones": "\n".join(obs_lines) or "_Sin observaciones públicas. Las observaciones locales se consultan vía MCP._",
        },
    }


_TABLA = r'(<!-- iusgraph:section id="{sid}"[^\n]*-->\n)(.*?)(<!-- /iusgraph:section -->)'
TABLAS = {"marco-normativo": "Marco normativo vigente", "evolucion": "Evolución normativa"}


def rehacer_tablas(raw: str, db_path: Path, fecha_corte: str | None = None) -> str:
    """Rehace el marco normativo y la evolución de una página con las fechas de la base; no toca lo redactado."""
    marco = re.search(_TABLA.format(sid="marco-normativo"), raw, re.S)
    ids = re.findall(r"^- .*?`([^`]+/art/[^`]+@[^`]+)`", marco.group(2), re.M) if marco else []
    if not ids:
        return raw
    ids = list(dict.fromkeys(ids + articulos_afirmados(raw)))
    hecho = construir_esqueleto(db_path, articulos_ids=ids, max_articulos=len(ids), fecha_corte=fecha_corte)
    if set(hecho["articulos"]) != set(ids):
        raise ValueError(f"La base no tiene: {', '.join(sorted(set(ids) - set(hecho['articulos'])))}")
    for sid, titulo in TABLAS.items():
        nueva = render_seccion(sid, f"## {titulo}\n\n{hecho['secciones'][sid]}", "true", "parser")
        raw = re.sub(_TABLA.format(sid=sid), lambda _: nueva, raw, flags=re.S)
    return raw


# --------------------------------------------------------------------------------------------------------------
# Writer con preservación
# --------------------------------------------------------------------------------------------------------------
def _split_frontmatter(raw: str) -> tuple[dict[str, Any], str]:
    if raw.startswith("---"):
        parts = raw.split("---", 2)
        if len(parts) >= 3:
            return yaml.safe_load(parts[1]) or {}, parts[2].lstrip("\n")
    return {}, raw


def componer_pagina(
    *,
    slug: str,
    titulo: str,
    secciones: dict[str, str],
    sintesis: dict[str, str] | None = None,
    subcapitulos: list[dict[str, Any]] | None = None,
    wikis_relacionadas: list[Any] | None = None,
    meta_extra: dict[str, Any] | None = None,
    existente: str | None = None,
    revision_id: str | None = None,
    hashes_dependencias: dict[str, str] | None = None,
    colaboradores: Any = None,
    citas: Any = None,
    reemplazar: list[str] | None = None,
) -> dict[str, Any]:
    """Devuelve {'contenido', 'conflictos', 'capturas_observaciones', 'dependencias', 'wikis_relacionadas'} sin escribir nada."""
    sintesis = sintesis or {}
    meta_prev, body_prev = _split_frontmatter(existente) if existente else ({}, "")
    previas = parsear_secciones(body_prev)

    # 1. Subcapítulos temáticos nuevos (desde `subcapitulos` explícito y/o claves extra en `sintesis`)
    sub_nuevos: list[tuple[str, str, str]] = []  # (sid, titulo_cap, contenido_md)
    sub_ids_nuevos: set[str] = set()
    for item in subcapitulos or []:
        if not isinstance(item, dict):
            continue
        raw_titulo = str(item.get("titulo") or "").strip()
        raw_id = str(item.get("id") or "").strip() or _slug_seccion(raw_titulo)
        sid = _slug_seccion(raw_id)
        if sid in SECCIONES_FIJAS or sid in sub_ids_nuevos:
            continue
        cap_titulo = _titulo_seccion(sid, raw_titulo)
        cap_md = str(item.get("contenido_md") or item.get("contenido") or "").strip()
        if cap_md:
            sub_nuevos.append((sid, cap_titulo, cap_md))
            sub_ids_nuevos.add(sid)
    for extra, contenido in sintesis.items():
        if extra == "sintesis" or extra in SECCIONES_FIJAS:
            continue
        sid = _slug_seccion(extra)
        if sid in sub_ids_nuevos:
            continue
        # Si el contenido comienza con `### Título`, promoverlo como título del subcapítulo
        cap_md = str(contenido or "").strip()
        cap_titulo = _titulo_seccion(sid)
        lines = cap_md.splitlines()
        if lines:
            hm = re.match(r"^#{2,3}\s+(.+)$", lines[0].strip())
            if hm:
                cap_titulo = hm.group(1).strip()
                cap_md = "\n".join(lines[1:]).lstrip("\n")
        if cap_md:
            sub_nuevos.append((sid, cap_titulo, cap_md))
            sub_ids_nuevos.add(sid)

    # 2. Ensamblar en orden enciclopédico: Síntesis -> Subcapítulos -> Secciones factuales -> Observaciones -> Notas
    conflictos: list[dict[str, Any]] = []
    capturas: list[str] = []
    bloques: list[str] = []
    procesadas: set[str] = set()

    def _emitir(sid: str, contenido: str, managed: str, origen: str, sec_titulo: str | None = None) -> None:
        procesadas.add(sid)
        prev = previas.get(sid)
        tit = _titulo_seccion(sid, sec_titulo)
        cuerpo_limpio = _strip_heading_duplicado(contenido, tit) if managed != "false" else ""
        cuerpo = f"## {tit}\n\n{cuerpo_limpio}\n" if managed != "false" else ""
        if prev is not None:
            pa = prev["attrs"]
            editada = pa.get("managed") != "false" and pa.get("hash") and pa["hash"] != _hash(prev["body"])
            if pa.get("managed") == "false":
                bloques.append(_reconstruir(pa, prev["body"]))
                return
            if editada and pa.get("managed") == "render":
                capturas.append(prev["body"])  # texto humano escrito dentro del render: se convierte en observación
            elif editada and sid not in (reemplazar or []):
                conflictos.append({"seccion": sid, "actual": prev["body"], "propuesta": cuerpo})
                bloques.append(_reconstruir(pa, prev["body"]))
                return
            if sid == "sintesis" and not sintesis.get("sintesis") and pa.get("origen") == "llm":
                bloques.append(_reconstruir(pa, prev["body"]))
                return  # no se borra una síntesis existente si el agente no envió una nueva
        if managed == "false":
            cuerpo = f"## {TITULOS['notas-libres']}\n\n"
        bloques.append(render_seccion(sid, cuerpo, managed, origen, titulo=tit if sid not in SECCIONES_FIJAS else None))

    # Síntesis
    _emitir("sintesis", sintesis.get("sintesis") or PLACEHOLDER_SINTESIS, "true", "llm")

    # Subcapítulos nuevos (o actualizados)
    for sid, cap_titulo, cap_md in sub_nuevos:
        _emitir(sid, cap_md, "true", "llm", sec_titulo=cap_titulo)

    # Subcapítulos previos conservados (al actualizar una wiki no se pierden otros capítulos temáticos)
    for sid, prev in previas.items():
        if sid not in SECCIONES_FIJAS and sid not in procesadas:
            procesadas.add(sid)
            bloques.append(_reconstruir(prev["attrs"], prev["body"]))

    # Secciones factuales, observaciones y notas libres
    for sid in ORDEN_POST_SUBCAPITULOS:
        if sid == "notas-libres":
            _emitir(sid, "", "false", "humano")
        elif sid == "observaciones":
            _emitir(sid, secciones.get(sid, ""), "render", "parser")
        else:
            _emitir(sid, secciones.get(sid, ""), "true", "parser")

    # Texto libre fuera de marcadores (antes de la primera sección) se preserva
    preambulo = body_prev[: min((s["span"][0] for s in previas.values()), default=len(body_prev))].strip() if existente else f"# {titulo}"
    cuerpo_final = (preambulo + "\n\n" if preambulo else "") + "\n\n".join(bloques) + "\n"
    deps = extraer_dependencias(cuerpo_final)
    wiki_id = f"wiki/{slug}"
    enlaces_combinados = list(meta_prev.get("wikis_relacionadas") or []) + list(wikis_relacionadas or [])
    enlaces_wiki = extraer_enlaces_wiki(cuerpo_final, enlaces_combinados, propia_id=wiki_id)

    meta = dict(meta_prev)
    meta.update(
        {
            "entity_type": "wiki",
            "id": wiki_id,
            "slug": slug,
            "titulo": meta_prev.get("titulo") or titulo,
            "estado": "publicada" if meta_prev.get("estado") in (None, "requiere_revision") else meta_prev["estado"],
            "nivel_confianza": "llm" if (sintesis or sub_nuevos or any(p["attrs"].get("origen") == "llm" for p in previas.values())) else "parser",
            "generado_en": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "revision_id": revision_id,
        }
    )
    for k, v in (meta_extra or {}).items():
        if isinstance(v, list) and not v and meta.get(k):
            continue
        meta[k] = v
    cols_combinados = normalizar_colaboradores(
        list(meta_prev.get("colaboradores") or [])
        + (list(colaboradores) if isinstance(colaboradores, list) else ([colaboradores] if colaboradores else []))
    )
    if cols_combinados:
        meta["colaboradores"] = cols_combinados
    if enlaces_wiki:
        meta["wikis_relacionadas"] = enlaces_wiki
    meta["dependencias"] = deps
    hashes_dependencias = hashes_dependencias or {}
    meta["dependencias_hash"] = [{"target_id": d, "hash": hashes_dependencias[d]} for d in deps if d in hashes_dependencias]
    # Las frases nuevas de un artículo reemplazan a las anteriores; las de artículos que ya no se citan se van
    nuevas = normalizar_citas(citas)
    con_nueva = {c["articulo_id"] for c in nuevas}
    afirmados = articulos_afirmados(cuerpo_final)
    respaldo = [c for c in normalizar_citas(meta_prev.get("citas")) if c["articulo_id"] not in con_nueva] + nuevas
    meta["citas"] = sorted((c for c in respaldo if c["articulo_id"] in afirmados), key=lambda c: afirmados.index(c["articulo_id"]))
    fm = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True).strip()
    return {
        "contenido": f"---\n{fm}\n---\n\n{cuerpo_final}",
        "conflictos": conflictos,
        "capturas_observaciones": capturas,
        "dependencias": deps,
        "wikis_relacionadas": enlaces_wiki,
    }


# --------------------------------------------------------------------------------------------------------------
# Vigencia: alertas `requiere_revision` (se calculan al compilar; no escriben en vault/)
# --------------------------------------------------------------------------------------------------------------
# Sugerencias de mejora: la página sigue siendo correcta, solo podría estar más completa
MOTIVOS_SUGERENCIA = {"norma_sin_citar", "jurisprudencia_sin_citar"}


def calcular_alertas(
    wiki: dict[str, Any],
    articulos_por_id: dict[str, dict[str, Any]],
    articulos_por_linaje: dict[str, list[dict[str, Any]]],
    ids_existentes: set[str],
    jur_por_linaje: dict[str, list[dict[str, Any]]],
    antinomias: list[dict[str, Any]],
    observaciones_publicas: list[dict[str, Any]],
    hashes_registrados: dict[str, str] | None = None,
    hoy: str | None = None,
    normas: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    hoy = hoy or date.today().isoformat()
    fecha_corte = str(wiki.get("fecha_corte") or str(wiki.get("generado_en", ""))[:10] or hoy)
    generado = str(wiki.get("generado_en") or fecha_corte)[:10]
    deps = list(wiki.get("dependencias") or [])
    hashes_registrados = hashes_registrados or {d.get("target_id"): d.get("hash") for d in wiki.get("dependencias_hash", []) if isinstance(d, dict)}
    alertas: list[dict[str, Any]] = []
    jur_avisada: set[str] = set()

    def add(target: str, motivo: str, detalle: str) -> None:
        alertas.append({"wiki_id": wiki["id"], "target_id": target, "motivo": motivo, "detalle": detalle})

    for dep in deps:
        if dep not in ids_existentes:
            add(dep, "target_inexistente", "El ID citado ya no existe en el grafo.")
            continue
        art = articulos_por_id.get(dep)
        if not art:
            continue
        linaje = art.get("linaje_id") or f"{art['norma_id']}/prov/{dep.split('/art/')[1].split('@')[0]}"
        posteriores = [
            v for v in articulos_por_linaje.get(linaje, [])
            if str(v.get("vigente_desde")) > str(art.get("vigente_desde"))
            and str(v.get("vigente_desde")) <= hoy
            and v["id"] != dep
        ]
        if posteriores:
            add(dep, "version_nueva", f"Existe una versión posterior del mismo linaje: {posteriores[-1]['id']}.")
        elif art.get("vigente_hasta") and str(art["vigente_hasta"]) <= hoy:
            add(dep, "derogado", f"La versión citada dejó de estar vigente el {art['vigente_hasta']} y no tiene sucesora.")
        registrado = hashes_registrados.get(dep)
        if registrado and registrado != hash_contenido(art.get("contenido_md") or ""):
            add(dep, "hash_distinto", "El texto del artículo cambió desde que se escribió la página (corrección o fe de erratas).")
        for j in jur_por_linaje.get(linaje, []):
            if j["id"] not in deps and j["id"] not in jur_avisada:
                jur_avisada.add(j["id"])
                if str(j.get("fecha_resolucion") or "") > generado:
                    add(dep, "nueva_jurisprudencia", f"{j['id']} ({j.get('fecha_resolucion')}) se vincula a este artículo.")
                else:
                    add(j["id"], "jurisprudencia_sin_citar", f"{j.get('organo') or 'Sentencia'} ({j.get('fecha_resolucion') or 's/f'}) interpreta un artículo citado y la página no la menciona.")
            if j.get("estado_doctrina") == "apartada" and j["id"] in deps:
                add(j["id"], "precedente_apartado", "El precedente citado fue apartado.")
    dep_set = set(deps)
    linaje_de_dep = {(articulos_por_id.get(d) or {}).get("linaje_id") for d in deps} - {None}
    for ant in antinomias:
        extremos = {ant.get("norma_a_id"), ant.get("norma_b_id")}
        linajes_ant = {(articulos_por_id.get(e) or {}).get("linaje_id") for e in extremos} - {None}
        if (extremos & dep_set or linajes_ant & linaje_de_dep) and ant["id"] not in dep_set:
            add(ant["id"], "nueva_antinomia", f"Antinomia no citada en la página: {ant.get('titulo')}.")
    for o in observaciones_publicas:
        if o.get("tipo") == "alerta_vigencia" and o.get("vigente", True) and (o.get("target_id") in dep_set or o.get("target_id") == wiki["id"]):
            add(o["target_id"], "observacion_alerta_vigencia", o.get("contenido_md", "")[:200])
    # Normas del mismo tema y país que la página no cita: es la única forma de notar lo que FALTA, no solo lo que cambió
    citadas = {str(d).split("/art/", 1)[0] for d in deps}
    temas, paises = set(wiki.get("materias") or []), set(wiki.get("jurisdicciones") or [])
    for n in normas or []:
        if n["id"] in citadas or not temas & set(n.get("materias") or []) or (paises and str(n["id"]).split("/", 1)[0] not in paises):
            continue
        if str(n.get("estado") or "").upper() == "DEROGADO" or n.get("tuo_de") in citadas:
            continue
        nombre = n.get("nombre_corto") or n.get("titulo") or n["id"]
        desde = str(n.get("fecha_publicacion") or n.get("vigente_desde") or "")
        if desde > generado:
            add(n["id"], "norma_nueva_en_tema", f"{nombre} se publicó después de escribir la página ({desde}).")
        else:
            add(n["id"], "norma_sin_citar", f"{nombre} trata este tema y la página no la menciona.")
    return alertas
