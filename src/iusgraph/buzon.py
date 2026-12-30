"""Buzón de propuestas: lo que un usuario aprueba fuera del repo llega al repo como pull request.

Fuera del repositorio (app de escritorio, servidor global) aprobar una revisión NO escribe en disco: los archivos
que se habrían escrito (`vault/...` y `proposals/...`) se envían como un pull request a GitHub. El mantenedor lo
revisa y, al fusionarlo, la CI compila y publica la base para todos.

Modos (los elige `desde_entorno`):
- `IUSGRAPH_GITHUB_TOKEN` definido  -> crea el PR directamente (servidor global).
- `IUSGRAPH_BUZON_URL` definido     -> envía el paquete por HTTP a ese buzón (app de escritorio -> servidor global).
- `IUSGRAPH_ESCRITURA=propuestas`   -> modo propuestas sin buzón configurado: el paquete queda en la bandeja local.
- nada                              -> modo repositorio: se escribe en `vault/` y `proposals/` como siempre.

Si el envío falla, el paquete queda en `~/.iusgraph/buzon_salida/` y se reintenta en el siguiente envío.
"""

from __future__ import annotations

import base64
import json
import os
import re
import secrets
import threading
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from . import proyecto
from .observaciones import iusgraph_home
from .proyecto import OFICIAL

Enviar = Callable[[dict[str, str], str, str], dict[str, Any]]

REPO_POR_DEFECTO = OFICIAL.repositorio
RAMA_BASE = os.environ.get("IUSGRAPH_GITHUB_BASE", "main")
MAX_ARCHIVOS = 60
MAX_BYTES = 1_500_000
_RUTA_OK = re.compile(r"^(vault|proposals)/[A-Za-z0-9_.\-/]+$")
_UA = "IusGraph-Buzon/1.0"


class EnvioFallido(RuntimeError):
    pass


def validar_paquete(archivos: dict[str, str]) -> list[str]:
    errores = []
    if not archivos:
        errores.append("El paquete no trae archivos.")
    if len(archivos) > MAX_ARCHIVOS:
        errores.append(f"Demasiados archivos ({len(archivos)} > {MAX_ARCHIVOS}).")
    total = 0
    for ruta, contenido in archivos.items():
        if not isinstance(ruta, str) or not isinstance(contenido, str):
            errores.append("Rutas y contenidos deben ser texto.")
            continue
        if not _RUTA_OK.match(ruta) or ".." in ruta.split("/") or "//" in ruta:
            errores.append(f"Ruta no permitida: {ruta!r} (solo vault/... o proposals/...).")
        total += len(contenido.encode("utf-8"))
    if total > MAX_BYTES:
        errores.append(f"Paquete demasiado grande ({total} bytes).")
    return errores


# ---------------------------------------------------------------------------------------------- GitHub (directo)
def _gh(token: str, metodo: str, ruta: str, cuerpo: dict[str, Any] | None = None) -> dict[str, Any]:
    req = urllib.request.Request(
        f"https://api.github.com{ruta}", method=metodo,
        data=json.dumps(cuerpo).encode("utf-8") if cuerpo is not None else None,
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                 "X-GitHub-Api-Version": "2022-11-28", "User-Agent": _UA, "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        detalle = e.read().decode("utf-8", "replace")[:300]
        raise EnvioFallido(f"GitHub respondió {e.code} en {metodo} {ruta}: {detalle}") from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise EnvioFallido(f"No se pudo conectar con GitHub: {e}") from e


def leer_archivo(token: str, repo: str, ruta: str, sha: str) -> str:
    return base64.b64decode(_gh(token, "GET", f"/repos/{repo}/contents/{ruta}?ref={sha}")["content"]).decode("utf-8")


def crear_pull_request(archivos: dict[str, str], titulo: str, cuerpo: str, *, token: str,
                       repo: str = REPO_POR_DEFECTO, base: str = RAMA_BASE) -> dict[str, Any]:
    """Un commit con todos los archivos en una rama nueva `propuesta/...` y un PR contra `base`."""
    errores = validar_paquete(archivos)
    if errores:
        raise ValueError("; ".join(errores))
    ref = _gh(token, "GET", f"/repos/{repo}/git/ref/heads/{base}")
    sha_base = ref["object"]["sha"]
    tree_base = _gh(token, "GET", f"/repos/{repo}/git/commits/{sha_base}")["tree"]["sha"]
    tree = _gh(token, "POST", f"/repos/{repo}/git/trees", {
        "base_tree": tree_base,
        "tree": [{"path": p, "mode": "100644", "type": "blob", "content": c} for p, c in sorted(archivos.items())],
    })
    commit = _gh(token, "POST", f"/repos/{repo}/git/commits",
                 {"message": titulo[:200], "tree": tree["sha"], "parents": [sha_base]})
    rama = f"propuesta/{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}"
    _gh(token, "POST", f"/repos/{repo}/git/refs", {"ref": f"refs/heads/{rama}", "sha": commit["sha"]})
    pr = _gh(token, "POST", f"/repos/{repo}/pulls", {"title": titulo[:200], "head": rama, "base": base, "body": cuerpo[:60000]})
    return {"enviada": True, "pull_request": pr.get("html_url"), "numero": pr.get("number"), "rama": rama}


# ---------------------------------------------------------------------------------------------- HTTP (buzón remoto)
def enviar_http(url: str) -> Enviar:
    def _enviar(archivos: dict[str, str], titulo: str, cuerpo: str) -> dict[str, Any]:
        errores = validar_paquete(archivos)
        if errores:
            raise ValueError("; ".join(errores))
        datos = json.dumps({"archivos": archivos, "titulo": titulo, "cuerpo": cuerpo}).encode("utf-8")
        req = urllib.request.Request(url, data=datos, method="POST",
                                     headers={"Content-Type": "application/json", "User-Agent": _UA})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            try:
                msg = json.loads(e.read() or b"{}").get("error")
            except ValueError:
                msg = None
            raise EnvioFallido(f"El buzón respondió {e.code}: {msg or e.reason}") from e
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise EnvioFallido(f"No se pudo conectar con el buzón {url}: {e}") from e
    return _enviar


def _sin_buzon(archivos: dict[str, str], titulo: str, cuerpo: str) -> dict[str, Any]:
    raise EnvioFallido("No hay buzón configurado (IUSGRAPH_GITHUB_TOKEN o IUSGRAPH_BUZON_URL).")


def desde_entorno() -> Enviar | None:
    token = os.environ.get("IUSGRAPH_GITHUB_TOKEN", "").strip()
    if token:
        def al_repositorio(a: dict[str, str], t: str, c: str) -> dict[str, Any]:
            repo = proyecto.actual().repositorio
            if not repo:
                raise EnvioFallido("Falta `repositorio` en iusgraph.yaml: no hay a dónde enviar las propuestas.")
            return crear_pull_request(a, t, c, token=token, repo=repo)

        return al_repositorio
    url = os.environ.get("IUSGRAPH_BUZON_URL", "").strip()
    if url:
        return enviar_http(url)
    if os.environ.get("IUSGRAPH_ESCRITURA", "").strip().lower() == "propuestas":
        return _sin_buzon
    return None


# ---------------------------------------------------------------------------------------------- bandeja de salida
def _bandeja() -> Path:
    return iusgraph_home() / "buzon_salida"


def guardar_en_bandeja(paquete: dict[str, Any]) -> Path:
    d = _bandeja()
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{paquete.get('id') or secrets.token_hex(6)}.json"
    p.write_text(json.dumps(paquete, ensure_ascii=False, indent=2), encoding="utf-8")
    return p


_CANDADO_BANDEJA = threading.Lock()


def reintentar_bandeja(enviar: Enviar, max_reintentos: int | None = None) -> list[dict[str, Any]]:
    """Reenvía paquetes que quedaron sin enviar. Se detiene al primer fallo (el buzón sigue caído)."""
    enviados = []
    with _CANDADO_BANDEJA:  # evita que dos hilos envíen el mismo paquete (PR duplicado)
        d = _bandeja()
        if not d.exists():
            return enviados
        for p in sorted(d.glob("*.json")):
            if max_reintentos is not None and len(enviados) >= max_reintentos:
                break
            if not p.exists():
                continue
            paquete = json.loads(p.read_text(encoding="utf-8"))
            try:
                res = enviar(paquete["archivos"], paquete["titulo"], paquete["cuerpo"])
            except ValueError:
                p.rename(p.with_suffix(".invalido"))
                continue
            except EnvioFallido:
                break
            p.unlink()
            enviados.append({"id": paquete.get("id"), **res})
    return enviados
