"""El registro del servidor no guarda direcciones personales.

La URL personal del MCP (`…/mcp?u=<código>`) permite consultar con la clave de esa persona. uvicorn escribe la ruta
completa de cada petición en su registro de accesos; aquí se tapa el valor de cada parámetro antes de escribirla.
"""

from __future__ import annotations

import logging
import re

_VALOR = re.compile(r"([?&;][^=&;\s]+=)[^&;\s\"']+")


def tapar(texto: str) -> str:
    return _VALOR.sub(r"\1•••", texto)


class SinDatosPersonales(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(tapar(a) if isinstance(a, str) else a for a in record.args)
        if isinstance(record.msg, str):
            record.msg = tapar(record.msg)
        return True


def proteger() -> None:
    """Se puede llamar varias veces. uvicorn cambia los manejadores de su registro al arrancar, pero no los filtros."""
    for nombre in ("uvicorn.access", "uvicorn.error"):
        registro = logging.getLogger(nombre)
        if not any(isinstance(f, SinDatosPersonales) for f in registro.filters):
            registro.addFilter(SinDatosPersonales())
