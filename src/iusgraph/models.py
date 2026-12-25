"""Modelos de dominio, pirámides normativas multijurisdicción y heurística de resolución de antinomias."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from . import jurisdicciones
from .jurisdicciones import PatronConPais

# Los países y sus tipos de norma vienen de las fichas de `paises/` (ver jurisdicciones.py). Son los mismos objetos
# del registro: al agregar un país, quien haya importado estos nombres también lo ve.
JURISDICCIONES_VALIDAS = jurisdicciones.CODIGOS
PIRAMIDES_POR_JURISDICCION = jurisdicciones.PIRAMIDES
PIRAMIDE_PERU: dict[str, int] = jurisdicciones.PIRAMIDES["pe"]
PIRAMIDE_COLOMBIA: dict[str, int] = jurisdicciones.PIRAMIDES["co"]
PIRAMIDE_CHILE: dict[str, int] = jurisdicciones.PIRAMIDES["cl"]
PIRAMIDE_MILA: dict[str, int] = jurisdicciones.PIRAMIDES["mila"]


def infer_jurisdiccion(node_id: str | None) -> str:
    """Infiere el código de jurisdicción desde el prefijo del ID canónico (ej. 'co/ley/964' -> 'co')."""
    return jurisdicciones.codigo_de(node_id) or "pe"


def get_piramide_for_jurisdiccion(jurisdiccion: str) -> dict[str, int]:
    """Devuelve la pirámide normativa correspondiente a la jurisdicción."""
    return PIRAMIDES_POR_JURISDICCION.get(jurisdiccion, PIRAMIDE_PERU)


TIPOS_ARISTA_VALIDOS = {
    "MODIFICA",
    "DEROGA_EXPRESAMENTE",
    "DEROGA_TACITAMENTE",
    "INCORPORA",
    "REGLAMENTA",
    "DESARROLLA",
    "REMITE_A",
    "APLICA_SUPLETORIAMENTE",  # la norma de origen se aplica en lo no previsto por la de destino
    "SISTEMATIZA_TUO",
    "DECLARA_INCONSTITUCIONAL",
    "INTERPRETA",
    "INAPLICA_CONTROL_DIFUSO",
    "FIJA_PRECEDENTE",
    "EQUIVALENTE_FUNCIONAL",
    "ARMONIZA_CON",
    "IMPLEMENTA_ACUERDO",
    # v0.3: relaciones intra-norma y jurisprudenciales
    "EXCEPCIONA",
    "DEFINE_TERMINO",
    "MODULA_APLICACION",
    "DELIMITA_AMBITO",
    "ENCARGA_REGLAMENTACION",
    "RENUMERADO_COMO",
    "CONTINUA_EN",  # la disposición continúa en otra norma que reemplazó íntegramente a la suya (p.ej. TUO nuevo)
    "CONDICIONA_INTERPRETACION",
    "APARTA_PRECEDENTE",
    "REITERA",
    "CITA",
    # v0.3.2: de dónde nace una norma (su fundamento expreso en el encabezado o en un artículo)
    "SE_FUNDAMENTA_EN",
}

# Cómo una norma se apoya en la superior que invoca (atributo `via` de SE_FUNDAMENTA_EN)
VIAS_FUNDAMENTO = {
    "competencia_constitucional",   # la Constitución atribuye la potestad (p.ej. art. 104 o 118.8)
    "delegacion_facultades",        # ley autoritativa que delega en el Ejecutivo la facultad de legislar
    "potestad_reglamentaria",       # reglamenta una ley
    "atribucion_legal",             # una ley atribuye al regulador la facultad de normar
    "autorizacion_tuo",             # norma que ordena o autoriza aprobar el Texto Único Ordenado
    "complementa_norma_comunitaria",  # norma interna dictada para complementar una Decisión andina
    "desarrolla_mandato",           # desarrolla un mandato o derecho expreso de una norma superior
}

# Franjas del orden normativo (sin la etiqueta "pirámide"): de dónde a dónde baja la producción normativa.
NIVELES_NORMATIVOS = ["SUPRANACIONAL", "CONSTITUCIONAL", "LEGAL", "REGLAMENTARIO", "ADMINISTRATIVO", "INTEGRACION"]


def nivel_normativo(norma: dict[str, Any]) -> str:
    """Franja del orden normativo de una norma. El derecho comunitario andino no tiene rango constitucional:
    prevalece por primacía de aplicación, por eso va en su propia franja aunque su `rango_jerarquico` sea 1."""
    jur = str(norma.get("jurisdiccion") or infer_jurisdiccion(str(norma.get("id") or "")))
    tipo = str(norma.get("tipo_dispositivo") or "")
    pais = jurisdicciones.obtener(jur)
    franja = pais and (pais.franjas_tipo.get(tipo) or pais.franja)
    if franja:
        return franja
    try:
        rango = int(norma.get("rango_jerarquico"))
    except (TypeError, ValueError):
        return "ADMINISTRATIVO"
    return {1: "CONSTITUCIONAL", 2: "LEGAL", 3: "REGLAMENTARIO"}.get(rango, "ADMINISTRATIVO")


_LEY_EXTERNA_RE = re.compile(r"pe/(?:ley|dl|dley)/\d+")


def rango_esperado(norma: dict[str, Any], normas_por_id: dict[str, dict[str, Any]] | None = None) -> int | None:
    """Rango que corresponde a la norma. Un TUO (`tuo_de`) tiene el rango de la norma que ordena: el decreto
    supremo solo aprueba el articulado; la fuerza normativa es la de la ley sistematizada. Si esa ley todavía no
    está en la base, `tuo_de_externa` lleva su identificador («pe/dl/728») y el rango sale de su tipo."""
    if norma.get("tuo_de") and normas_por_id and norma["tuo_de"] in normas_por_id:
        base = normas_por_id[norma["tuo_de"]].get("rango_jerarquico")
        return int(base) if base is not None else None
    if externa := norma.get("tuo_de_externa"):
        return 2 if _LEY_EXTERNA_RE.fullmatch(str(externa)) else None
    jur = str(norma.get("jurisdiccion") or infer_jurisdiccion(str(norma.get("id") or "")))
    return get_piramide_for_jurisdiccion(jur).get(str(norma.get("tipo_dispositivo") or ""))

NIVELES_CONFIANZA = {"parser", "llm", "verificado_humano", "observacion_humana"}
# `observacion_humana` solo es válido en entidades `observacion` (y siempre obligatorio ahí).
NIVELES_CONFIANZA_GRAFO = NIVELES_CONFIANZA - {"observacion_humana"}

ALCANCES_ARISTA = {"intra_norma", "inter_norma", "jurisprudencial", "wiki"}
FUERZAS_REMISION = {"integradora", "referencial", "condicionante"}
ANCLA_EN = {"origen", "destino", "ninguna"}

TIPOS_OBSERVACION = {
    "practica_regulatoria",
    "critica_doctrinal",
    "alerta_vigencia",
    "correccion_grafo",
    "nota_personal",
    "advertencia_aplicacion",
}
VISIBILIDADES_OBSERVACION = {"local", "publica"}
ORIGENES_OBSERVACION = {"usuario_local", "propuesta_comunitaria"}

ESTADOS_WIKI = {"borrador", "publicada", "requiere_revision", "archivada"}

ESTADOS_ARTICULO_NO_VIGENTE = {"SUSTITUIDO", "DEROGADO", "INCONSTITUCIONAL"}

CRITERIOS_ANTINOMIA = {
    "lex_superior",
    "lex_posterior",
    "lex_specialis",
    "competencia",
    "ponderacion_principios",
}

TIPOS_ANTINOMIA = {"total-total", "total-parcial", "parcial-parcial"}

ESTADOS_ANTINOMIA = {"resuelta", "en_debate", "requiere_derogacion_expresa"}

CANONICAL_ID_PATTERNS: dict[str, Any] = {
    "materia": re.compile(r"^materia/[a-z0-9\-]+(?:/[a-z0-9\-]+)*$"),
    "norma": PatronConPais(r"^{jur}/[a-z0-9\-]+/[a-z0-9\-]+$"),
    "articulo": PatronConPais(r"^{jur}/[a-z0-9\-]+/[a-z0-9\-]+/art/[a-z0-9\-]+@\d{4}-\d{2}-\d{2}$"),
    "jurisprudencia": PatronConPais(r"^{jur}/jur/[a-z0-9\-]+/[a-z0-9\-]+$"),
    "antinomia": re.compile(r"^antinomia/[a-z0-9\-]+$"),
    "proyecto_ley": PatronConPais(r"^{jur}/pl/\d{4}-[a-z0-9\-]+$"),
    "arista": re.compile(r"^arista/[a-z0-9\-]+(?:/[a-z0-9\-]+)?$"),
    "linaje": PatronConPais(r"^{jur}/[a-z0-9\-]+/[a-z0-9\-]+/prov/[a-z0-9\-]+$"),
    "observacion": re.compile(r"^obs/[0-9A-HJKMNP-TV-Z]{26}$"),
    "wiki": re.compile(r"^wiki/[a-z0-9\-]+$"),
}


def parse_iso_date(value: str | date | None) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value))


def is_active_at_date(
    vigente_desde: str | date | None,
    vigente_hasta: str | date | None,
    fecha: str | date | None,
) -> bool:
    """Evalúa si un nodo bitemporal estaba vigente en la fecha consultada."""
    target = parse_iso_date(fecha)
    if target is None:
        return True
    desde = parse_iso_date(vigente_desde)
    hasta = parse_iso_date(vigente_hasta)
    if desde is not None and target < desde:
        return False
    if hasta is not None and target > hasta:
        return False
    return True


def articulo_slug_from_id(articulo_id: str) -> str:
    """'pe/ds/006-2026-jus/art/230@2026-05-01' -> '230'."""
    return articulo_id.split("/art/", 1)[-1].split("@", 1)[0]


def linaje_de(articulo: dict[str, Any]) -> str | None:
    """Linaje explícito (`linaje_id`) o, por defecto, `<norma_id>/prov/<slug del artículo>`.

    El linaje identifica una disposición a través de modificaciones y renumeraciones de TUO.
    Solo debe declararse explícitamente cuando la numeración cambió (p. ej. 248 (TUO 2019) -> 230 (TUO 2026)).
    """
    explicit = articulo.get("linaje_id")
    if explicit:
        return str(explicit)
    aid, norma_id = articulo.get("id"), articulo.get("norma_id")
    if not isinstance(aid, str) or not norma_id or "/art/" not in aid:
        return None
    return f"{norma_id}/prov/{articulo_slug_from_id(aid)}"


_EDITORIAL_LINE_RE = re.compile(
    r"^\s*(?:\(\*+\)|CONCORDANCIAS?\s*(?::|$)|\*\(.*\)\*\s*$|\(Incluye además:|"
    r"\(\d+\)\s+(?:De\s+conformidad|Art[íi]culo|Modificad|Sustituid|Derogad|Incorporad|Texto|Numeral|Inciso|P[áa]rrafo|Literal|Fe\s+de\s+Erratas))",
    re.IGNORECASE,
)
_EDITORIAL_INLINE_RE = re.compile(
    r"\((?:Texto\s+seg[úu]n|Actualmente,|\*+\)|Art[íi]culo\s+(?:modificado|sustituido|incorporado|derogado)|"
    r"(?:Modificado|Sustituido|Incorporado|Derogado|Adicionado)\s+(?:por|seg[úu]n))[^()]*(?:\([^()]*\)[^()]*)*\)"
    r"|\s*CONCORDANCIAS?\s*:.*$|\(\*+\)",
    re.IGNORECASE | re.MULTILINE,
)


def separar_notas_editoriales(texto: str) -> tuple[str, list[str]]:
    """Separa notas editoriales de compiladores (SPIJ `(*)`, `CONCORDANCIAS`, `(Texto según …)`, notas `*( … )*`
    del vault) del texto normativo. No altera el texto almacenado: devuelve (texto_normativo, notas)."""
    normativo: list[str] = []
    notas: list[str] = []
    for line in (texto or "").splitlines():
        if _EDITORIAL_LINE_RE.match(line):
            notas.append(line.strip())
            continue
        for m in _EDITORIAL_INLINE_RE.finditer(line):
            notas.append(m.group(0).strip())
        normativo.append(_EDITORIAL_INLINE_RE.sub("", line))
    return "\n".join(normativo).strip(), notas


def normalizar_texto(texto: str) -> str:
    """Normaliza espacios y comillas para comparar/anclar texto oficial sin alterarlo."""
    t = (texto or "").replace("\u201c", '"').replace("\u201d", '"').replace("\u2018", "'").replace("\u2019", "'")
    t = t.replace("\u00a0", " ")
    return re.sub(r"\s+", " ", t).strip()


def hash_contenido(texto: str) -> str:
    """SHA-256 del texto normativo normalizado (sin notas editoriales)."""
    import hashlib

    normativo, _ = separar_notas_editoriales(texto)
    return "sha256:" + hashlib.sha256(normalizar_texto(normativo).encode("utf-8")).hexdigest()


def version_es_vigente(rec: dict[str, Any], fecha: str | date | None = None) -> bool:
    """Una versión está vigente si no está en un estado terminal y su rango temporal cubre `fecha` (hoy por defecto)."""
    if str(rec.get("estado") or "").upper() in ESTADOS_ARTICULO_NO_VIGENTE and fecha is None:
        return False
    return is_active_at_date(rec.get("vigente_desde"), rec.get("vigente_hasta"), fecha or date.today())


@dataclass
class VaultData:
    materias: list[dict[str, Any]] = field(default_factory=list)
    normas: list[dict[str, Any]] = field(default_factory=list)
    articulos: list[dict[str, Any]] = field(default_factory=list)
    aristas: list[dict[str, Any]] = field(default_factory=list)
    antinomias: list[dict[str, Any]] = field(default_factory=list)
    jurisprudencia: list[dict[str, Any]] = field(default_factory=list)
    proyectos_ley: list[dict[str, Any]] = field(default_factory=list)
    wiki: list[dict[str, Any]] = field(default_factory=list)
    observaciones: list[dict[str, Any]] = field(default_factory=list)
    supresiones: list[dict[str, Any]] = field(default_factory=list)
    unknown_entities: list[dict[str, Any]] = field(default_factory=list)


def resolver_antinomia_heuristica(
    norma_a: dict[str, Any],
    norma_b: dict[str, Any],
    es_a_mas_especial: bool | None = None,
) -> dict[str, Any]:
    """Aplica metacriterios clásicos (derrotables) para sugerir qué norma prevalece.

    Orden base:
    1. Competencia (si pertenecen a ámbitos distintos no subordinados, marcar revisión competencial).
    2. Lex superior (menor `rango_jerarquico` gana).
    3. Lex specialis (si se indicó especialidad explícita).
    4. Lex posterior (fecha de vigencia/publicación más reciente gana).
    """
    jur_a = norma_a.get("jurisdiccion") or infer_jurisdiccion(norma_a.get("id"))
    jur_b = norma_b.get("jurisdiccion") or infer_jurisdiccion(norma_b.get("id"))
    if jur_a != jur_b:
        return {
            "prevalece_id": None,
            "criterio": "competencia",
            "explicacion": (
                f"Las normas pertenecen a jurisdicciones distintas ({jur_a} vs {jur_b}); "
                "no aplica jerarquía doméstica directa y requiere análisis de derecho comparado o reglas de armonización MILA/supranacional."
            ),
        }

    ambito_a = norma_a.get("ambito_competencial", "NACIONAL")
    ambito_b = norma_b.get("ambito_competencial", "NACIONAL")
    rango_a = int(norma_a.get("rango_jerarquico", 99))
    rango_b = int(norma_b.get("rango_jerarquico", 99))

    if ambito_a != ambito_b and rango_a == rango_b:
        return {
            "prevalece_id": None,
            "criterio": "competencia",
            "explicacion": (
                f"Ambas normas tienen rango {rango_a} pero ámbitos competenciales distintos "
                f"({ambito_a} vs {ambito_b}); requiere análisis de bloque de constitucionalidad y competencias."
            ),
        }

    if rango_a != rango_b:
        ganadora = norma_a if rango_a < rango_b else norma_b
        perdedora = norma_b if rango_a < rango_b else norma_a
        return {
            "prevalece_id": ganadora["id"],
            "criterio": "lex_superior",
            "explicacion": (
                f"Prevalece {ganadora['id']} (rango {ganadora.get('rango_jerarquico')}) sobre "
                f"{perdedora['id']} (rango {perdedora.get('rango_jerarquico')}) por jerarquía normativa."
            ),
        }

    if es_a_mas_especial is True:
        return {
            "prevalece_id": norma_a["id"],
            "criterio": "lex_specialis",
            "explicacion": f"Prevalece {norma_a['id']} por especialidad material frente a {norma_b['id']}.",
        }
    if es_a_mas_especial is False:
        return {
            "prevalece_id": norma_b["id"],
            "criterio": "lex_specialis",
            "explicacion": f"Prevalece {norma_b['id']} por especialidad material frente a {norma_a['id']}.",
        }

    fecha_a = parse_iso_date(norma_a.get("vigente_desde") or norma_a.get("fecha_publicacion"))
    fecha_b = parse_iso_date(norma_b.get("vigente_desde") or norma_b.get("fecha_publicacion"))
    if fecha_a and fecha_b and fecha_a != fecha_b:
        ganadora = norma_a if fecha_a > fecha_b else norma_b
        return {
            "prevalece_id": ganadora["id"],
            "criterio": "lex_posterior",
            "explicacion": (
                f"A igual jerarquía (rango {rango_a}), prevalece {ganadora['id']} "
                f"por ser norma posterior ({fecha_a} vs {fecha_b})."
            ),
        }

    return {
        "prevalece_id": None,
        "criterio": "ponderacion_principios",
        "explicacion": "Mismo rango y sin desempate temporal o de especialidad claro; requiere interpretación sistemática o ponderación.",
    }


SPIJ_WEB = "https://spij.minjus.gob.pe/spij-ext-web/#/detallenorma/"


def enlace_oficial(norma: dict[str, Any]) -> str | None:
    """Página de la fuente oficial donde está el texto de la norma."""
    for campo in ("url_oficial", "url_fuente", "fuente_oficial"):
        if str(norma.get(campo) or "").startswith(("http://", "https://")):
            return str(norma[campo])
    return f"{SPIJ_WEB}{norma['id_spij']}" if norma.get("id_spij") else None
