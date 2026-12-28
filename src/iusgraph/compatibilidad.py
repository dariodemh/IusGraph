"""Que el MCP funcione igual en Claude, ChatGPT, Gemini y los demás.

La API de Gemini solo entiende una parte de JSON Schema. Si encuentra una clave que no conoce (`additionalProperties`,
`title`, `default`…) o un objeto sin campos, rechaza la petición entera y la conversación se queda trabada. Por eso las
herramientas se declaran solo con tipos, campos y descripciones, que es lo que todos entienden. Lo que se acepta al
llamarlas no cambia: los valores los sigue validando el servidor.
"""

from __future__ import annotations

from typing import Annotated, Any

try:
    from pydantic import BeforeValidator
except ImportError:  # sin el extra `mcp` no hay servidor, pero el visor y la web se generan igual
    def BeforeValidator(func: Any) -> Any:  # type: ignore[no-redef]
        return func

_T, _B, _N = {"type": "string"}, {"type": "boolean"}, {"type": "integer"}
_L = {"type": "array", "items": _T}


def _obj(texto: str = "", listas: str = "", **otros: Any) -> dict[str, Any]:
    return {"type": "object", "properties": {**{k: _T for k in texto.split()}, **{k: _L for k in listas.split()}, **otros}}


_CITA = _obj("articulo_id frase fuente")
_RELACION = _obj("arista_id origen_id destino_id tipo justificacion ancla_texto ancla_en motivo fuente_oficial")
_SECCION = _obj("id titulo contenido_md")
# Campos de cada objeto. Se listan para que el modelo sepa qué puede enviar
CAMPOS: dict[str, dict[str, Any]] = {
    "consultar.params": _obj(
        "norma_a_id norma_b_id antinomia_id estado tipo numero nombre id_norma fecha organo proyecto_id obra pieza debate expandir min_confianza bcn_api_key", "tipos",
        anio=_N, profundidad=_N, max_articulos=_N, incluir_historicas=_B, incluir_posibles=_B, incluir_linaje=_B, incluir_submaterias=_B, solo_vinculante=_B, solo_con_alertas=_B),
    "proponer.normas_spij": _obj("norma_id titulo tipo_dispositivo spij_id vigente_desde fuente_oficial tuo_de marcador_cuerpo justificacion", "materias"),
    "proponer.normas_externas": _obj("pais norma_id titulo nombre_corto tipo_dispositivo tipo numero nombre id_norma fecha vigente_desde fecha_publicacion justificacion", "materias", anio=_N),
    "proponer.articulos": _obj("articulo_id norma_id numero_articulo titulo_articulo vigente_desde vigente_hasta contenido_md fuente_oficial estado id_fuente justificacion linaje_id origen_texto", "materias"),
    "proponer.norma": _obj("id titulo nombre_corto tipo_dispositivo numero fecha_publicacion vigente_desde estado fuente_oficial sector", "materias"),
    "proponer.jurisprudencia": _obj(
        "jurisprudencia_id organo expediente fecha_resolucion ratio_decidendi_resumen contenido_md fuente_oficial organo_codigo tipo_pronunciamiento fuerza_vinculante efecto id_fuente",
        "materias articulos_vinculados", es_precedente_vinculante=_B, doctrina_jurisprudencial=_B),
    "proponer.wikis": _obj("slug titulo consulta fecha_corte", "materias articulos_ids jurisdicciones wikis_relacionadas alias_consulta reemplazar",
                           sintesis=_obj("sintesis"), subcapitulos={"type": "array", "items": _SECCION}, citas={"type": "array", "items": _obj("articulo_id frase")}),
    "proponer.observaciones": _obj("target_id tipo texto_usuario visibilidad fragmento ambito_desde ambito_hasta resumen_llm", "fuentes etiquetas"),
    "proponer.relaciones": {"type": "object", "properties": {k: {"type": "array", "items": _RELACION} for k in ("candidatas", "reclasificaciones", "supresiones")}},
    "proponer.aristas": _RELACION,
    "proponer.antinomias": _obj("antinomia_id titulo norma_a_id norma_b_id tipo_antinomia analisis_md fuente_oficial prevalece_id estado", "criterios_aplicables materias"),
    "proponer.observaciones_revision": _obj("ref texto tipo"),
    "proponer.atribucion": _obj("nombre github url rol"),
    "proponer.tablero": _obj(
        "credencial nombre modelo obra pieza norma_id titulo objetivo forma parte_de papel tipo texto resultado pull_request veredicto motivo debate pregunta contexto tesis postura clase repasar",
        "tipos", citas={"type": "array", "items": _CITA}, piezas={"type": "array", "items": _obj("titulo detalle", "depende_de")}),
}


def esquema_simple(nodo: dict[str, Any], ruta: str) -> dict[str, Any]:
    if "anyOf" in nodo:
        opciones = [o for o in nodo["anyOf"] if o.get("type") != "null"]
        # Entre un texto y un objeto se declara el objeto, que dice más; el texto se sigue aceptando
        elegida = next((o for o in opciones if o.get("type") == "object"), opciones[0])
        nodo = {**elegida, **({"description": nodo["description"]} if nodo.get("description") else {})}
    out = {k: nodo[k] for k in ("type", "description", "enum") if k in nodo}
    if out.get("type") == "object":
        if nodo.get("properties"):
            out["properties"] = {k: esquema_simple(v, f"{ruta}.{k}") for k, v in nodo["properties"].items()}
            if nodo.get("required"):
                out["required"] = list(nodo["required"])
        elif ruta in CAMPOS:
            out["properties"] = CAMPOS[ruta]["properties"]
    elif out.get("type") == "array":
        out["items"] = esquema_simple(nodo.get("items") or {"type": "string"}, ruta)
    return out


def simplificar_herramientas(mcp: Any) -> None:
    for h in mcp._tool_manager.list_tools():
        h.parameters = esquema_simple(h.parameters, h.name)


# ------------------------------------------------------------------------------------------- valores que llegan distintos
def _a_texto(v: Any) -> Any:
    return str(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else v


def _a_lista(v: Any) -> Any:
    """Un solo valor donde se espera una lista: '158' o 158 en vez de ['158']."""
    if isinstance(v, (str, int)) and not isinstance(v, bool):
        v = [x.strip() for x in str(v).split(",")]
    return [_a_texto(x) for x in v] if isinstance(v, list) else v


Texto = Annotated[str | None, BeforeValidator(_a_texto)]
Lista = Annotated[list[str] | None, BeforeValidator(_a_lista)]
