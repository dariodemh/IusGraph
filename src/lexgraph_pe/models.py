"""Modelos de dominio, pirámides normativas multijurisdicción y heurística de resolución de antinomias."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any

JURISDICCIONES_VALIDAS = {"pe", "co", "cl", "mx", "mila", "can", "int"}

# Pirámide normativa peruana (menor número = mayor jerarquía)
PIRAMIDE_PERU: dict[str, int] = {
    "CONSTITUCION": 1,
    "TRATADO_DDHH": 1,
    "LEY": 2,
    "LEY_ORGANICA": 2,
    "LEY_REFORMA_CONSTITUCIONAL": 1,
    "DECRETO_LEGISLATIVO": 2,
    "DECRETO_URGENCIA": 2,
    "ORDENANZA_REGIONAL": 2,
    "ORDENANZA_MUNICIPAL": 2,
    "TRATADO": 2,
    "DECRETO_SUPREMO": 3,
    "RESOLUCION_SUPREMA": 4,
    "RESOLUCION_MINISTERIAL": 5,
    "RESOLUCION_DIRECTORAL": 6,
    "RESOLUCION_SBS": 5,
    "RESOLUCION_SMV": 5,
    "DIRECTIVA": 6,
}

# Pirámide normativa colombiana (SUIN-Juriscol)
PIRAMIDE_COLOMBIA: dict[str, int] = {
    "CONSTITUCION": 1,
    "BLOQUE_CONSTITUCIONALIDAD": 1,
    "ACTO_LEGISLATIVO": 1,
    "LEY_ESTATUTARIA": 2,
    "LEY_ORGANICA": 2,
    "LEY_MARCO": 2,
    "LEY": 2,
    "DECRETO_LEY": 2,
    "DECRETO_LEGISLATIVO": 2,
    "TRATADO": 2,
    "DECRETO_UNICO": 3,
    "DECRETO_REGLAMENTARIO": 3,
    "DECRETO": 3,
    "RESOLUCION": 4,
    "CIRCULAR_EXTERNA": 5,
    "CIRCULAR_BASICA": 5,
    "ACUERDO": 5,
    "DIRECTIVA": 6,
}

# Pirámide normativa chilena (BCN / CMF)
PIRAMIDE_CHILE: dict[str, int] = {
    "CONSTITUCION": 1,
    "LEY_ORGANICA_CONSTITUCIONAL": 2,
    "LEY": 2,
    "DECRETO_LEY": 2,
    "DECRETO_CON_FUERZA_DE_LEY": 2,
    "DECRETO_SUPREMO": 3,
    "RESOLUCION_EXENTA": 5,
    "NORMA_CARACTER_GENERAL": 5,
    "CIRCULAR": 5,
}

# Instrumentos de integración regional MILA / nuam y derecho comunitario
PIRAMIDE_MILA: dict[str, int] = {
    "TRATADO": 1,
    "DECISION_CAN": 1,
    "ACUERDO_MARCO": 2,
    "MEMORANDO_ENTENDIMIENTO": 3,
    "CONVENIO_INTEGRACION": 3,
    "REGLAMENTO_MILA": 4,
    "NORMA_OPERATIVA": 5,
}

PIRAMIDES_POR_JURISDICCION: dict[str, dict[str, int]] = {
    "pe": PIRAMIDE_PERU,
    "co": PIRAMIDE_COLOMBIA,
    "cl": PIRAMIDE_CHILE,
    "mila": PIRAMIDE_MILA,
    "can": PIRAMIDE_MILA,
    "int": PIRAMIDE_MILA,
}


def infer_jurisdiccion(node_id: str | None) -> str:
    """Infiere el código de jurisdicción desde el prefijo del ID canónico (ej. 'co/ley/964' -> 'co')."""
    if isinstance(node_id, str) and "/" in node_id:
        prefix = node_id.split("/", 1)[0]
        if prefix in JURISDICCIONES_VALIDAS:
            return prefix
    return "pe"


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
    "SISTEMATIZA_TUO",
    "DECLARA_INCONSTITUCIONAL",
    "INTERPRETA",
    "INAPLICA_CONTROL_DIFUSO",
    "FIJA_PRECEDENTE",
    "EQUIVALENTE_FUNCIONAL",
    "ARMONIZA_CON",
    "IMPLEMENTA_ACUERDO",
}

NIVELES_CONFIANZA = {"parser", "llm", "verificado_humano"}

CRITERIOS_ANTINOMIA = {
    "lex_superior",
    "lex_posterior",
    "lex_specialis",
    "competencia",
    "ponderacion_principios",
}

TIPOS_ANTINOMIA = {"total-total", "total-parcial", "parcial-parcial"}

ESTADOS_ANTINOMIA = {"resuelta", "en_debate", "requiere_derogacion_expresa"}

_JUR_PREFIX = r"(?:pe|co|cl|mx|mila|can|int)"

CANONICAL_ID_PATTERNS: dict[str, re.Pattern[str]] = {
    "materia": re.compile(r"^materia/[a-z0-9\-]+(?:/[a-z0-9\-]+)*$"),
    "norma": re.compile(rf"^{_JUR_PREFIX}/[a-z0-9\-]+/[a-z0-9\-]+$"),
    "articulo": re.compile(rf"^{_JUR_PREFIX}/[a-z0-9\-]+/[a-z0-9\-]+/art/[a-z0-9\-]+@\d{{4}}-\d{{2}}-\d{{2}}$"),
    "jurisprudencia": re.compile(rf"^{_JUR_PREFIX}/jur/[a-z0-9\-]+/[a-z0-9\-]+$"),
    "antinomia": re.compile(r"^antinomia/[a-z0-9\-]+$"),
    "proyecto_ley": re.compile(rf"^{_JUR_PREFIX}/pl/\d{{4}}-[a-z0-9\-]+$"),
    "arista": re.compile(r"^arista/[a-z0-9\-]+$"),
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


@dataclass
class VaultData:
    materias: list[dict[str, Any]] = field(default_factory=list)
    normas: list[dict[str, Any]] = field(default_factory=list)
    articulos: list[dict[str, Any]] = field(default_factory=list)
    aristas: list[dict[str, Any]] = field(default_factory=list)
    antinomias: list[dict[str, Any]] = field(default_factory=list)
    jurisprudencia: list[dict[str, Any]] = field(default_factory=list)
    proyectos_ley: list[dict[str, Any]] = field(default_factory=list)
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
