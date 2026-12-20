"""Sincronización en lote de Pull Requests de propuestas (`propuesta/*`) hacia `vault/`.

Evita fusionar manualmente decenas de PRs pequeños: agrupa los PRs abiertos,
extrae sus archivos vía `gh`, aplica cada propuesta en `vault/` y opcionalmente
cierra los PRs procesados con trazabilidad.
"""

from __future__ import annotations

import base64
import json
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from .proposals import aplicar_propuesta


def _run_gh(args: list[str]) -> str:
    proc = subprocess.run(["gh", *args], capture_output=True, text=True, encoding="utf-8", check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"gh {' '.join(args[:4])} falló ({proc.returncode}): {(proc.stderr or proc.stdout).strip()}")
    return proc.stdout


def listar_prs_propuestas(limit: int = 200) -> list[dict[str, Any]]:
    raw = _run_gh([
        "pr", "list", "--state", "open", "--limit", str(limit),
        "--json", "number,title,headRefName,createdAt,url,files",
    ])
    prs = json.loads(raw or "[]")
    out: list[dict[str, Any]] = []
    for pr in sorted(prs, key=lambda x: x["number"]):
        files = [f.get("path", "") for f in pr.get("files") or []]
        if pr.get("headRefName", "").startswith("propuesta/") or any(
            p.startswith(("proposals/", "vault/")) for p in files
        ):
            out.append({
                "number": pr["number"],
                "title": pr["title"],
                "headRefName": pr["headRefName"],
                "createdAt": pr.get("createdAt"),
                "url": pr.get("url"),
                "files": files,
            })
    return out


def _repo_slug() -> str:
    raw = _run_gh(["repo", "view", "--json", "nameWithOwner"])
    return str(json.loads(raw)["nameWithOwner"])


def _leer_archivo_rama(repo: str, ruta: str, rama: str) -> str:
    raw = _run_gh(["api", f"repos/{repo}/contents/{ruta}?ref={rama}"])
    data = json.loads(raw)
    if data.get("encoding") == "base64":
        return base64.b64decode(data["content"]).decode("utf-8")
    return str(data.get("content") or "")


def aplicar_prs(
    pr_numbers: list[int] | None,
    *,
    vault_dir: Path = Path("vault"),
    promover_verificado: bool = False,
    cerrar_prs: bool = False,
    comentario_cierre: str | None = None,
) -> dict[str, Any]:
    """Descarga y aplica en bloque los archivos de los PRs seleccionados a `vault/`."""
    abiertos = listar_prs_propuestas()
    seleccion = [p for p in abiertos if pr_numbers is None or p["number"] in set(pr_numbers)]
    if not seleccion:
        return {"ok": True, "procesados": 0, "aplicados": [], "solicitudes_norma": [], "solicitudes_norma_externa": [], "errores": []}

    repo = _repo_slug()
    aplicados: list[dict[str, Any]] = []
    solicitudes: list[dict[str, Any]] = []
    solicitudes_externas: list[dict[str, Any]] = []
    errores: list[dict[str, Any]] = []

    with tempfile.TemporaryDirectory(prefix="iusgraph-sync-prs-") as tmp_str:
        tmp_props = Path(tmp_str)
        for pr in seleccion:
            num = pr["number"]
            rama = pr["headRefName"]
            pr_ok = True
            pr_archivos: list[str] = []
            for ruta in pr["files"]:
                if not ruta.startswith(("proposals/", "vault/")):
                    continue
                try:
                    contenido = _leer_archivo_rama(repo, ruta, rama)
                    if ruta.startswith("vault/"):
                        dest = vault_dir / ruta.removeprefix("vault/")
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        dest.write_text(contenido, encoding="utf-8")
                        pr_archivos.append(str(dest))
                    elif ruta.startswith("proposals/") and ruta.endswith(".json"):
                        rec = json.loads(contenido)
                        if rec.get("tipo_propuesta") == "solicitud_norma":
                            solicitudes.append({"pr": num, **rec.get("entidad", {})})
                            pr_archivos.append(f"solicitud:{rec.get('entidad', {}).get('norma_id')}")
                            continue
                        if rec.get("tipo_propuesta") == "solicitud_norma_externa":
                            ent_ext = rec.get("entidad", {})
                            solicitudes_externas.append({"pr": num, **ent_ext})
                            pr_archivos.append(f"solicitud_externa:{ent_ext.get('norma_id')}")
                            continue
                        pid = rec.get("proposal_id") or Path(ruta).stem
                        (tmp_props / f"{pid}.json").write_text(contenido, encoding="utf-8")
                        res = aplicar_propuesta(
                            pid,
                            vault_dir=vault_dir,
                            proposals_dir=tmp_props,
                            promover_verificado=promover_verificado,
                        )
                        if not res.get("ok"):
                            pr_ok = False
                            errores.append({"pr": num, "ruta": ruta, "error": res.get("error")})
                        else:
                            pr_archivos.append(str(res.get("archivo_vault")))
                except Exception as exc:
                    pr_ok = False
                    errores.append({"pr": num, "ruta": ruta, "error": str(exc)})

            if pr_ok:
                cerrado = False
                if cerrar_prs:
                    msg = comentario_cierre or "Incorporado en bloque vía `iusgraph sync-prs`."
                    try:
                        _run_gh(["pr", "close", str(num), "--delete-branch", "--comment", msg])
                        cerrado = True
                    except Exception as exc:
                        errores.append({"pr": num, "error": f"No se pudo cerrar PR: {exc}"})
                aplicados.append({"pr": num, "archivos": pr_archivos, "cerrado": cerrado})

    return {
        "ok": len(errores) == 0,
        "procesados": len(aplicados),
        "aplicados": aplicados,
        "solicitudes_norma": solicitudes,
        "solicitudes_norma_externa": solicitudes_externas,
        "errores": errores,
    }
