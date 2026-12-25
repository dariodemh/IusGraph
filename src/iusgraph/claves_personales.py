"""Claves personales de fuentes oficiales para el servidor MCP global: la URL personal del MCP.

El servidor global es uno para todos, y los clientes web (Claude web, ChatGPT, Gemini) no le dicen quién llama. Para
que cada usuario use su propia API-KEY de BCN LeyChile, la escribe en el chat (`params.bcn_api_key`, no se guarda) o,
si prefiere guardarla, la registra una vez en la web o en la app (`registrar`) y recibe un código aleatorio; el usuario agrega el conector con su URL personal
`.../mcp?u=<código>` y el servidor resuelve la clave en cada consulta (`clave_de`).

La clave queda solo en el volumen del servidor (`$IUSGRAPH_HOME/claves_personales.json`); la URL lleva el código,
no la clave. Registrar la misma clave otra vez devuelve el mismo código.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import threading
from datetime import datetime, timezone
from pathlib import Path

from .observaciones import iusgraph_home

_CANDADO = threading.Lock()
_LARGO_MIN, _LARGO_MAX = 8, 256


def _archivo() -> Path:
    return iusgraph_home() / "claves_personales.json"


def _leer() -> dict[str, dict[str, str]]:
    try:
        return json.loads(_archivo().read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return {}


def _huella(clave: str) -> str:
    return hashlib.sha256(clave.encode("utf-8")).hexdigest()


def registrar(bcn_api_key: str) -> str:
    """Guarda la clave y devuelve el código de la URL personal (el mismo si la clave ya estaba registrada)."""
    clave = (bcn_api_key or "").strip()
    if not (_LARGO_MIN <= len(clave) <= _LARGO_MAX) or any(c.isspace() for c in clave):
        raise ValueError("La API-KEY de BCN no parece válida.")
    huella = _huella(clave)
    with _CANDADO:
        datos = _leer()
        for codigo, reg in datos.items():
            if reg.get("huella") == huella:
                return codigo
        codigo = secrets.token_urlsafe(18)
        datos[codigo] = {"bcn": clave, "huella": huella, "creado": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        f = _archivo()
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps(datos, ensure_ascii=False, indent=2), encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        tmp.replace(f)
        return codigo


def clave_de(codigo: str | None) -> str | None:
    """API-KEY de BCN registrada para ese código, o None."""
    if not codigo:
        return None
    reg = _leer().get(codigo.strip())
    return reg.get("bcn") if reg else None


def codigo_de_contexto(ctx: object) -> str | None:
    """El `?u=<código>` de la URL con que el cliente llamó al MCP (None fuera de HTTP o sin código)."""
    try:
        request = ctx.request_context.request  # type: ignore[attr-defined]
        return request.query_params.get("u") if request is not None else None
    except Exception:
        return None
