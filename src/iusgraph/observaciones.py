"""Observaciones humanas (pilar 4): entidades propias, append-only, ancladas por linaje.

- Locales (privadas): `$IUSGRAPH_HOME/observaciones/` (por defecto `~/.iusgraph/`), indexadas en `iusgraph.local.db`.
  Nunca se compilan a `dist/`, Parquet ni al visor.
- Públicas: `vault/observaciones/`, solo vía `proposals/` + PR (las carga el parser del vault como `entity_type: observacion`).

Invariantes: nadie sobrescribe una observación; editar = crear otra con `sustituye_a`; borrar = `vigente: false`.
El cuerpo es el texto literal del humano (`texto_literal_usuario: true`); si un LLM lo estructuró, va en `resumen_llm`.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import yaml

from .models import (
    CANONICAL_ID_PATTERNS,
    ORIGENES_OBSERVACION,
    TIPOS_OBSERVACION,
    VISIBILIDADES_OBSERVACION,
)
from .parser import parse_markdown_frontmatter

_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


def nuevo_ulid() -> str:
    ms = int(time.time() * 1000)
    valor = (ms << 80) | secrets.randbits(80)
    out = []
    for _ in range(26):
        out.append(_CROCKFORD[valor & 31])
        valor >>= 5
    return "".join(reversed(out))


def iusgraph_home() -> Path:
    return Path(os.environ.get("IUSGRAPH_HOME") or (Path.home() / ".iusgraph"))


def autor_por_defecto() -> str:
    return os.environ.get("IUSGRAPH_AUTOR") or "usuario-local"


def target_slug(target_id: str) -> str:
    return re.sub(r"[^a-zA-Z0-9\-]+", "-", target_id.replace("@", "_at_")).strip("-").lower()[:120]


def inferir_target_tipo(target_id: str) -> str:
    if target_id.startswith("arista/"):
        return "arista"
    if target_id.startswith("antinomia/"):
        return "antinomia"
    if target_id.startswith("wiki/"):
        return "wiki"
    if "/jur/" in target_id:
        return "jurisprudencia"
    if "/art/" in target_id:
        return "articulo"
    if "/estr/" in target_id:
        return "estructura"
    if "/prov/" in target_id:
        return "linaje"
    if target_id.startswith("materia/"):
        return "materia"
    return "norma"


def validar_observacion(rec: dict[str, Any]) -> list[str]:
    errores: list[str] = []
    oid = rec.get("id")
    if not isinstance(oid, str) or not CANONICAL_ID_PATTERNS["observacion"].match(oid):
        errores.append(f"Observación '{oid}': id inválido (esperado obs/<ULID>).")
    if not rec.get("target_id"):
        errores.append(f"Observación {oid}: falta target_id.")
    if rec.get("tipo") not in TIPOS_OBSERVACION:
        errores.append(f"Observación {oid}: tipo inválido '{rec.get('tipo')}' (válidos: {sorted(TIPOS_OBSERVACION)}).")
    if rec.get("nivel_confianza") != "observacion_humana":
        errores.append(f"Observación {oid}: nivel_confianza debe ser 'observacion_humana'.")
    if rec.get("visibilidad") not in VISIBILIDADES_OBSERVACION:
        errores.append(f"Observación {oid}: visibilidad inválida '{rec.get('visibilidad')}'.")
    if rec.get("origen") not in ORIGENES_OBSERVACION:
        errores.append(f"Observación {oid}: origen inválido '{rec.get('origen')}'.")
    if not str(rec.get("contenido_md") or "").strip():
        errores.append(f"Observación {oid}: el texto de la observación está vacío.")
    if not rec.get("autor") or "@" in str(rec.get("autor")):
        errores.append(f"Observación {oid}: 'autor' debe ser un alias/handle (nunca un email).")
    if rec.get("tipo") == "correccion_grafo" and rec.get("accion_solicitada"):
        op = (rec.get("accion_solicitada") or {}).get("op")
        if op not in {"suprimir_arista", "cambiar_tipo", "corregir_vigencia", "relinkear", "otra"}:
            errores.append(f"Observación {oid}: accion_solicitada.op inválida '{op}'.")
    return errores


def construir_observacion(
    *,
    target_id: str,
    tipo: str,
    texto_usuario: str,
    autor: str | None = None,
    visibilidad: str = "local",
    origen: str | None = None,
    linaje_id: str | None = None,
    target_hash: str | None = None,
    target_fragmento: str | None = None,
    ambito_desde: str | None = None,
    ambito_hasta: str | None = None,
    fuentes: list[str] | None = None,
    etiquetas: list[str] | None = None,
    accion_solicitada: dict[str, Any] | None = None,
    proceso_id: str | None = None,
    sustituye_a: str | None = None,
    resumen_llm: str | None = None,
) -> dict[str, Any]:
    return {
        "entity_type": "observacion",
        "id": f"obs/{nuevo_ulid()}",
        "target_id": target_id,
        "target_tipo": inferir_target_tipo(target_id),
        "linaje_id": linaje_id,
        "target_fragmento": target_fragmento,
        "target_hash": target_hash,
        "tipo": tipo,
        "autor": autor or autor_por_defecto(),
        "fecha": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "nivel_confianza": "observacion_humana",
        "vigente": True,
        "visibilidad": visibilidad,
        "origen": origen or ("usuario_local" if visibilidad == "local" else "propuesta_comunitaria"),
        "proposal_id": None,
        "sustituye_a": sustituye_a,
        "ambito_temporal": {"desde": ambito_desde, "hasta": ambito_hasta},
        "proceso_id": proceso_id,
        "fuentes": fuentes or [],
        "accion_solicitada": accion_solicitada,
        "etiquetas": etiquetas or [],
        "texto_literal_usuario": True,
        "resumen_llm": resumen_llm,
        "contenido_md": texto_usuario.strip(),
    }


def _a_markdown(rec: dict[str, Any]) -> str:
    meta = {k: v for k, v in rec.items() if k not in {"contenido_md", "_source_file", "estado_anclaje"}}
    fm = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True).strip()
    return f"---\n{fm}\n---\n\n{rec['contenido_md'].strip()}\n"


def ruta_observacion(base_dir: Path, rec: dict[str, Any]) -> Path:
    return base_dir / target_slug(rec["target_id"]) / f"{rec['id'].split('/', 1)[1]}.md"


def escribir_observacion(base_dir: Path, rec: dict[str, Any]) -> Path:
    """Escribe una observación NUEVA. Se niega a sobrescribir (append-only)."""
    errores = validar_observacion(rec)
    if errores:
        raise ValueError("; ".join(errores))
    path = ruta_observacion(base_dir, rec)
    if path.exists():
        raise FileExistsError(f"La observación {rec['id']} ya existe; las observaciones no se sobrescriben.")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_a_markdown(rec), encoding="utf-8")
    return path


def marcar_no_vigente(base_dir: Path, obs_id: str) -> Path | None:
    """Única mutación permitida sobre una observación existente: `vigente: false` (el texto no se toca)."""
    for path in base_dir.rglob(f"{obs_id.split('/', 1)[-1]}.md"):
        raw = path.read_text(encoding="utf-8")
        nuevo = re.sub(r"(?m)^vigente:\s*true\s*$", "vigente: false", raw, count=1)
        path.write_text(nuevo, encoding="utf-8")
        return path
    return None


def cargar_observaciones(base_dir: Path) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if not base_dir.exists():
        return out
    for path in sorted(base_dir.rglob("*.md")):
        meta, body = parse_markdown_frontmatter(path)
        if meta.get("entity_type") != "observacion":
            continue
        meta["contenido_md"] = body
        meta["_source_file"] = str(path)
        out.append(meta)
    return out


# ------------------------------------------------------------------------------------------------------------
# Anclaje
# ------------------------------------------------------------------------------------------------------------
ResolverTarget = Callable[[str], dict[str, Any] | None]


def calcular_estado_anclaje(obs: dict[str, Any], info_target: dict[str, Any] | None) -> str:
    """'vigente' | 'target_actualizado' | 'target_eliminado'.

    `info_target` = {'existe': bool, 'hash': str|None, 'version_vigente_id': str|None} (del linaje si aplica).
    """
    if not info_target or not info_target.get("existe"):
        return "target_eliminado"
    if obs.get("target_hash") and info_target.get("hash") and obs["target_hash"] != info_target["hash"]:
        return "target_actualizado"
    vv = info_target.get("version_vigente_id")
    if vv and vv != obs.get("target_id") and obs.get("target_tipo") == "articulo":
        return "target_actualizado"
    return "vigente"


SQL_OBSERVACIONES = """
CREATE TABLE IF NOT EXISTS observaciones (
  id TEXT PRIMARY KEY, target_id TEXT, target_tipo TEXT, linaje_id TEXT, target_fragmento TEXT, target_hash TEXT,
  tipo TEXT, autor TEXT, fecha TEXT, vigente INTEGER, visibilidad TEXT, origen TEXT, proposal_id TEXT,
  sustituye_a TEXT, ambito_desde TEXT, ambito_hasta TEXT, proceso_id TEXT, estado_anclaje TEXT,
  contenido_md TEXT, payload_json TEXT
);
CREATE INDEX IF NOT EXISTS idx_obs_target ON observaciones(target_id);
CREATE INDEX IF NOT EXISTS idx_obs_linaje ON observaciones(linaje_id);
"""

SQL_REVISIONES = """
CREATE TABLE IF NOT EXISTS revisiones (
  id TEXT PRIMARY KEY, proceso TEXT, objetos_json TEXT, preparado_en TEXT, confirmado_en TEXT, revisor TEXT,
  decision TEXT, respuesta_observaciones TEXT, observaciones_json TEXT, canal TEXT, resultado_json TEXT
);
"""


def fila_observacion(rec: dict[str, Any], estado_anclaje: str | None = None) -> tuple:
    amb = rec.get("ambito_temporal") or {}
    payload = {k: v for k, v in rec.items() if k != "_source_file"}
    return (
        rec["id"], rec.get("target_id"), rec.get("target_tipo") or inferir_target_tipo(str(rec.get("target_id", ""))),
        rec.get("linaje_id"), rec.get("target_fragmento"), rec.get("target_hash"), rec.get("tipo"), rec.get("autor"),
        str(rec.get("fecha") or ""), 1 if rec.get("vigente", True) else 0, rec.get("visibilidad"), rec.get("origen"),
        rec.get("proposal_id"), rec.get("sustituye_a"), amb.get("desde"), amb.get("hasta"), rec.get("proceso_id"),
        estado_anclaje, rec.get("contenido_md"), json.dumps(payload, ensure_ascii=False, default=str),
    )


INSERT_OBS = "INSERT OR REPLACE INTO observaciones VALUES (" + ",".join("?" * 20) + ")"


class LocalStore:
    """Almacén privado del usuario: observaciones locales, revisiones (auditoría HITL) y revisiones pendientes."""

    def __init__(self, home: Path | None = None):
        self.home = Path(home) if home else iusgraph_home()
        self.obs_dir = self.home / "observaciones"
        self.pendientes_dir = self.home / "revisiones_pendientes"
        self.db_path = self.home / "iusgraph.local.db"

    def _conn(self) -> sqlite3.Connection:
        self.home.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path)
        conn.executescript(SQL_OBSERVACIONES + SQL_REVISIONES)
        return conn

    def reindexar(self) -> int:
        obs = cargar_observaciones(self.obs_dir)
        conn = self._conn()
        conn.execute("DELETE FROM observaciones")
        conn.executemany(INSERT_OBS, [fila_observacion(o) for o in obs])
        conn.commit()
        conn.close()
        return len(obs)

    def agregar(self, rec: dict[str, Any]) -> Path:
        path = escribir_observacion(self.obs_dir, rec)
        conn = self._conn()
        conn.execute(INSERT_OBS, fila_observacion(rec))
        conn.commit()
        conn.close()
        return path

    def dar_de_baja(self, obs_id: str) -> bool:
        path = marcar_no_vigente(self.obs_dir, obs_id)
        if path:
            conn = self._conn()
            conn.execute("UPDATE observaciones SET vigente = 0 WHERE id = ?", (obs_id,))
            conn.commit()
            conn.close()
        return path is not None

    def listar(self, target_ids: list[str] | None = None, linajes: list[str] | None = None, solo_vigentes: bool = True) -> list[dict[str, Any]]:
        conn = self._conn()
        conds, params = [], []
        if target_ids or linajes:
            sub = []
            if target_ids:
                sub.append(f"target_id IN ({','.join('?' * len(target_ids))})")
                params += list(target_ids)
            if linajes:
                sub.append(f"linaje_id IN ({','.join('?' * len(linajes))})")
                params += list(linajes)
            conds.append("(" + " OR ".join(sub) + ")")
        if solo_vigentes:
            conds.append("vigente = 1")
        sql = "SELECT payload_json FROM observaciones" + (" WHERE " + " AND ".join(conds) if conds else "") + " ORDER BY fecha"
        rows = [json.loads(r[0]) for r in conn.execute(sql, params).fetchall()]
        conn.close()
        return rows

    def registrar_revision(self, rev: dict[str, Any]) -> None:
        conn = self._conn()
        conn.execute(
            "INSERT OR REPLACE INTO revisiones VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (
                rev["id"], rev.get("proceso"), json.dumps(rev.get("objetos", []), ensure_ascii=False),
                rev.get("preparado_en"), rev.get("confirmado_en"), rev.get("revisor"), rev.get("decision"),
                rev.get("respuesta_observaciones"), json.dumps(rev.get("observaciones", []), ensure_ascii=False),
                rev.get("canal"), json.dumps(rev.get("resultado", {}), ensure_ascii=False, default=str),
            ),
        )
        conn.commit()
        conn.close()

    def listar_revisiones(self, respuesta: str | None = None) -> list[dict[str, Any]]:
        conn = self._conn()
        conn.row_factory = sqlite3.Row
        sql = "SELECT * FROM revisiones" + (" WHERE respuesta_observaciones = ?" if respuesta else "") + " ORDER BY preparado_en"
        rows = [dict(r) for r in conn.execute(sql, (respuesta,) if respuesta else ()).fetchall()]
        conn.close()
        return rows


# ------------------------------------------------------------------------------------------------------------
# Confidencialidad (al publicar una observación local)
# ------------------------------------------------------------------------------------------------------------
_PATRONES_SENSIBLES = [
    ("email", re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")),
    ("ruc_pe", re.compile(r"\b(?:10|15|17|20)\d{9}\b")),
    ("dni_pe", re.compile(r"\bDNI\s*(?:N[°º.]?\s*)?\d{8}\b", re.I)),
    ("nit_co", re.compile(r"\bNIT\s*(?:N[°º.]?\s*)?\d{6,10}(?:-\d)?\b", re.I)),
    ("telefono", re.compile(r"\b9\d{8}\b")),
]


def chequear_confidencialidad(texto: str, home: Path | None = None) -> list[dict[str, str]]:
    hallazgos = [{"tipo": t, "fragmento": m.group(0)} for t, rx in _PATRONES_SENSIBLES for m in rx.finditer(texto)]
    lista = (Path(home) if home else iusgraph_home()) / "confidencial.txt"
    if lista.exists():
        for nombre in (l.strip() for l in lista.read_text(encoding="utf-8").splitlines()):
            if nombre and not nombre.startswith("#") and nombre.lower() in texto.lower():
                hallazgos.append({"tipo": "lista_confidencial", "fragmento": nombre})
    return hallazgos
