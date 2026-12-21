"""Conectores: cómo traer normas de una base que ya existe.

Un conector es una clase con ``nombre``, ``obtener(**opciones)`` y, si la fuente lo permite, ``buscar(**opciones)``.
Todos devuelven ``NormaFuente``; escribirla en el vault es un solo camino para todos (``ingesta_externa``).

Uno propio se publica como paquete con el entry point ``iusgraph.conectores`` y aparece junto a los incluidos.
La guía está en ``docs/CONECTORES.md``.
"""

from __future__ import annotations

from importlib.metadata import entry_points
from typing import Any

from .base import ArticuloFuente, Conector, FuenteNoDisponible, NormaFuente

__all__ = ["ArticuloFuente", "Conector", "FuenteNoDisponible", "NormaFuente", "conector", "conector_oficial", "disponibles",
           "registrar"]

_REGISTRO: dict[str, Conector] = {}
_FALLIDOS: dict[str, str] = {}
_cargado = False


def registrar(c: Conector) -> Conector:
    if not getattr(c, "nombre", ""):
        raise ValueError("El conector necesita un `nombre`.")
    _REGISTRO[c.nombre] = c
    return c


def _cargar() -> None:
    global _cargado
    if _cargado:
        return
    _cargado = True
    from .akoma import AkomaNtoso
    from .boe import BoeEspana
    from .oficiales import BcnChile, SenadoColombia
    from .tablas import HuggingFace, Tabla

    for clase in (BoeEspana, BcnChile, SenadoColombia, AkomaNtoso, Tabla, HuggingFace):
        registrar(clase())
    for ep in entry_points(group="iusgraph.conectores"):
        try:
            registrar(ep.load()())
        except Exception as e:  # un paquete de terceros roto no debe tumbar el programa
            _FALLIDOS[ep.name] = f"{type(e).__name__}: {e}"


def conector(nombre: str) -> Conector:
    _cargar()
    if nombre not in _REGISTRO:
        falla = f" No se pudo cargar: {_FALLIDOS[nombre]}." if nombre in _FALLIDOS else ""
        raise ValueError(f"No existe el conector '{nombre}'.{falla} Disponibles: {', '.join(sorted(_REGISTRO))}.")
    return _REGISTRO[nombre]


def conector_oficial(pais: str) -> Conector | None:
    """Fuente oficial en línea del país según su ficha. Es lo único que se expone por MCP: no recibe direcciones."""
    from ..jurisdicciones import obtener

    _cargar()
    j = obtener(pais)
    for f in j.fuentes if j else ():
        c = _REGISTRO.get(str(f.get("conector")))
        if c is not None and c.oficial:
            return c
    return None


def disponibles() -> list[dict[str, Any]]:
    _cargar()
    out = [{"nombre": c.nombre, "descripcion": c.descripcion, "opciones": c.opciones, "busca": c.puede_buscar}
           for c in _REGISTRO.values()]
    return out + [{"nombre": n, "error": e} for n, e in _FALLIDOS.items()]
