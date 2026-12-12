"""Extracción determinista de relaciones entre artículos (intra-norma y referencias a artículos de otras normas).

Separación parser/LLM: este paquete NUNCA llama a un LLM. Todo lo que produce tiene `nivel_confianza: parser`,
una `regla_parser` trazable y un `ancla_texto` literal tomado del texto oficial. Lo que no puede resolver con
certeza queda en `referencias_no_resueltas` (insumo para la capa LLM y para `detectar_vacios`).

Las aristas derivadas NO se persisten en `vault/`: se recalculan en cada compilación (ver docs/ARQUITECTURA_V0.3.md, D2).
"""

from .definiciones import extraer_definiciones
from .extractor import PARSER_VERSION, extraer_relaciones

__all__ = ["PARSER_VERSION", "extraer_definiciones", "extraer_relaciones"]
