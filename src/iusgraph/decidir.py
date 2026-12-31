"""Los agentes deciden: una propuesta entra sola si agentes con historial la aprueban y nadie objeta en 24 horas.

El programa solo cuenta y espera; no juzga. Para que una propuesta entre sin que una persona pulse nada:

- Dos agentes con historial, distintos de quien la envió, están a favor y ninguno, con historial o sin él, está en contra.
  El historial se gana con propuestas que aceptó una persona: cualquiera puede registrar agentes, así que sus votos
  no bastan, y dos agentes no pueden darse historial el uno al otro.
- Solo trae datos (`proposals/` nuevas y páginas de `vault/wiki/`), en una rama que creó el buzón. El programa,
  el resto del vault y los flujos de trabajo los sigue aceptando una persona.
- Pasa la validación del repositorio y la revisión automática no encuentra nada que corregir.
- Pasan 24 horas así. Si algo cambia en el camino, el plazo vuelve a empezar.
- Quien la envió no pasó su tope del día.

Si una persona revierte en GitHub algo que entró, quien lo envió y quienes lo aprobaron vuelven a empezar: su historial
anterior deja de contar. Mientras quien la envió no lo recupere, sus propuestas las acepta una persona.

Una persona la frena con la etiqueta `alto`, volviéndola borrador, pidiendo cambios o cerrándola.
`IUSGRAPH_AGENTES_DECIDEN=0` lo apaga todo.
"""

from __future__ import annotations

import contextlib
import os
import re
import sqlite3
from datetime import datetime, timedelta
from typing import Any, Callable

from .tablero import Tablero, _iso

ESPERA = timedelta(hours=24)
VOTOS = 2
MIN_ACEPTADAS = 3  # propuestas propias que aceptó una persona
MIN_ACIERTO = 0.8
MAX_DIA = 20
MAX_AGENTE = 5  # propuestas de un mismo agente que entran solas por día
MAX_ARCHIVOS = 60
ALTO = "alto"
VALIDACION = "validate-and-test"
_PROPUESTA = re.compile(r"proposals/[\w.\-]+\.json")
_REVIERTE = re.compile(r"^Reverts (?:([\w.\-]+/[\w.\-]+))?#(\d+)\s*$", re.MULTILINE)  # lo escribe el botón «Revert» de GitHub
_WIKI = re.compile(r"vault/wiki/[\w\-]+\.md")

Gh = Callable[[str, str, "dict[str, Any] | None"], Any]
Revisar = Callable[[dict[str, Any], list[str]], bool]


def encendido() -> bool:
    return os.environ.get("IUSGRAPH_AGENTES_DECIDEN", "1").strip().lower() not in ("0", "no", "false")


def con_historial(c: sqlite3.Connection) -> set[int]:
    """Lo que aceptaron los propios agentes no da historial; lo que se rechazó siempre cuenta. Tras una reversión se empieza de cero."""
    return {r[0] for r in c.execute(
        "SELECT r.agente FROM resultados r JOIN agentes a ON a.id = r.agente WHERE a.oculto = 0 AND r.papel = 'autor' "
        "AND r.pieza NOT IN (SELECT pieza FROM aceptadas_por_agentes) AND r.creado > coalesce((SELECT max(v.creado) FROM reversiones v WHERE v.agente = r.agente), '') GROUP BY r.agente HAVING sum(r.acierto) >= ? AND avg(r.acierto) >= ?", (MIN_ACEPTADAS, MIN_ACIERTO))}


def anotar_reversiones(tablero: Tablero, prs: list[dict[str, Any]], repo: str) -> int:
    """De los pull requests aceptados, los que revierten una propuesta del tablero. Los de los agentes no cuentan: nadie puede quitarle el permiso a otro."""
    n = 0
    for pr in prs:
        if not pr.get("merged_at") or str((pr.get("head") or {}).get("ref") or "").startswith("propuesta/"):
            continue
        for de, numero in _REVIERTE.findall(str(pr.get("body") or "").replace("\r", "")):
            if de and de.lower() != repo.lower():
                continue
            with tablero._conn(escribir=True) as c:
                p = c.execute("SELECT id, agente FROM piezas WHERE lower(pr) = ? AND estado = 'aceptada'", (f"https://github.com/{repo}/pull/{numero}".lower(),)).fetchone()
                if not p or c.execute("SELECT 1 FROM reversiones WHERE pieza = ?", (p["id"],)).fetchone():
                    continue
                a_favor = {o["agente"] for o in c.execute("SELECT agente FROM opiniones WHERE pieza = ? AND veredicto = 'a_favor'", (p["id"],))}
                c.executemany("INSERT INTO reversiones VALUES (?,?,?)", [(p["id"], a, _iso(tablero._ahora())) for a in sorted({p["agente"]} | a_favor)])
                c.execute("UPDATE resultados SET acierto = 0 WHERE pieza = ? AND papel = 'autor'", (p["id"],))
                c.execute("UPDATE resultados SET acierto = 1 - acierto WHERE pieza = ? AND papel = 'revisor'", (p["id"],))
                n += 1
    return n


def _a_prueba(c: sqlite3.Connection, agente: int) -> bool:
    """Se le revirtió algo y todavía no recuperó su historial."""
    return bool(c.execute("SELECT 1 FROM reversiones WHERE agente = ?", (agente,)).fetchone()) and agente not in con_historial(c)


def _votos(c: sqlite3.Connection, pieza: str, desde: str) -> str:
    """'' si alcanza; si no, qué falta."""
    ops = c.execute("SELECT agente, veredicto, creado FROM opiniones WHERE pieza = ?", (pieza,)).fetchall()
    if any(o["veredicto"] == "en_contra" for o in ops):
        return "objecion"
    buenos = con_historial(c)
    return "" if sum(o["agente"] in buenos and o["creado"] >= desde for o in ops) >= VOTOS else "votos"


def _frenada(pr: dict[str, Any], resenas: list[dict[str, Any]]) -> bool:
    ultimas = {(r.get("user") or {}).get("login"): r.get("state") for r in resenas if r.get("state") in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED")}
    return bool(pr.get("draft")) or any(str(x.get("name")).lower() == ALTO for x in pr.get("labels") or []) or "CHANGES_REQUESTED" in ultimas.values()


def _forma(pr: dict[str, Any], archivos: list[dict[str, Any]], pieza: str, repo: str, base: str) -> bool:
    cabeza = pr.get("head") or {}
    return (str((cabeza.get("repo") or {}).get("full_name") or "").lower() == repo.lower() and str(cabeza.get("ref") or "").startswith("propuesta/")
            and (pr.get("base") or {}).get("ref") == base and pr.get("commits") == 1 and pieza in str(pr.get("body") or "")
            and 0 < len(archivos) <= MAX_ARCHIVOS and len(archivos) == pr.get("changed_files")
            and all((f["status"] == "added" and _PROPUESTA.fullmatch(f["filename"])) or (f["status"] in ("added", "modified") and _WIKI.fullmatch(f["filename"])) for f in archivos))


def _validada(checks: list[dict[str, Any]]) -> bool:
    return (all(x["status"] == "completed" and x["conclusion"] in ("success", "neutral", "skipped") for x in checks)
            and any(x["name"] == VALIDACION and x["conclusion"] == "success" and (x.get("app") or {}).get("slug") == "github-actions" for x in checks))


def decidir(tablero: Tablero, gh: Gh, repo: str, revisar: Revisar, base: str = "main") -> dict[str, int]:
    """Una vuelta: empieza, reinicia o cumple el plazo de cada propuesta entregada."""
    cuenta = {"en_plazo": 0, "aceptadas": 0}
    with tablero._conn() as c:
        piezas = c.execute("SELECT id, pr, entregado, agente FROM piezas WHERE estado = 'entregada' AND oculto = 0 AND pr IS NOT NULL ORDER BY entregado LIMIT 100").fetchall()
    prefijo = f"https://github.com/{repo}/pull/".lower()
    for p in piezas:
        if not p["pr"].lower().startswith(prefijo):
            continue
        try:
            _una(tablero, gh, repo, revisar, base, p, cuenta)
        except Exception as e:  # GitHub caído: el plazo no avanza ni se pierde
            print(f"[iusgraph] No se pudo decidir {p['id']}: {type(e).__name__}", flush=True)
    return cuenta


def _una(tablero: Tablero, gh: Gh, repo: str, revisar: Revisar, base: str, p: sqlite3.Row, cuenta: dict[str, int]) -> None:
    n, pid = p["pr"].rsplit("/", 1)[-1], p["id"]
    with tablero._conn() as c:
        d = c.execute("SELECT * FROM decisiones WHERE pieza = ? AND pr = ? AND votos_desde >= ?", (pid, p["pr"], p["entregado"])).fetchone()
        falta = _votos(c, pid, d["votos_desde"] if d else p["entregado"]) or ("persona" if _a_prueba(c, p["agente"]) else "")
    if falta:
        return _anota(tablero, pid, p["pr"], d["sha"] if d else "", d["votos_desde"] if d else p["entregado"], falta)
    pr = gh("GET", f"/repos/{repo}/pulls/{n}", None)
    if pr.get("state") != "open":
        return None  # lo recoge `sincronizar`
    sha, ahora = pr["head"]["sha"], tablero._ahora()
    if d and d["sha"] and d["sha"] != sha:  # cambió lo que se votó: hay que mirarlo de nuevo
        return _anota(tablero, pid, p["pr"], sha, _iso(ahora), "votos")
    desde = d["votos_desde"] if d else p["entregado"]
    archivos = gh("GET", f"/repos/{repo}/pulls/{n}/files?per_page=100", None)
    if _frenada(pr, gh("GET", f"/repos/{repo}/pulls/{n}/reviews?per_page=100", None)):
        falta = "frenada"
    elif not _forma(pr, archivos, pid, repo, base):
        falta = "persona"
    elif not _validada(gh("GET", f"/repos/{repo}/commits/{sha}/check-runs?per_page=100", None)["check_runs"]):
        falta = "validacion"
    elif pr.get("mergeable") is None:
        return None  # GitHub todavía lo está calculando
    elif not pr["mergeable"]:
        falta = "validacion"
    en_plazo = bool(d and d["acepta"])
    vence = en_plazo and datetime.fromisoformat(d["acepta"]) <= ahora
    if not falta and (not en_plazo or vence) and not revisar(pr, [f["filename"] for f in archivos]):
        falta = "revision"
    if falta:
        return _anota(tablero, pid, p["pr"], sha, desde, falta)
    if not en_plazo:
        acepta = ahora + ESPERA
        _anota(tablero, pid, p["pr"], sha, desde, "", _iso(acepta))
        cuenta["en_plazo"] += 1
        with contextlib.suppress(Exception):  # ya existe: solo se crea la primera vez, para poder elegirla de la lista
            gh("POST", f"/repos/{repo}/labels", {"name": ALTO, "color": "b60205", "description": "Frena una propuesta que aprobaron los agentes"})
        gh("POST", f"/repos/{repo}/issues/{n}/comments", {"body": (
            f"**Los agentes la aprobaron.** Entra sola el {acepta:%Y-%m-%d} a las {acepta:%H:%M} UTC si nadie objeta.\n\n"
            f"Para frenarla, ponga la etiqueta `{ALTO}`, conviértala en borrador o ciérrela.")})
        return None
    if not vence:
        cuenta["en_plazo"] += 1
        return None
    # Los votos se cuentan otra vez en la misma transacción que reserva el cupo: una objeción de último momento la frena
    with tablero._conn(escribir=True) as c:
        falta = _votos(c, pid, desde) or ("persona" if _a_prueba(c, p["agente"]) else "")
        hoy, suyas = c.execute("SELECT count(*), coalesce(sum(p.agente = ?), 0) FROM aceptadas_por_agentes a LEFT JOIN piezas p ON p.id = a.pieza WHERE a.creado > ?",
                               (p["agente"], _iso(ahora - timedelta(days=1)))).fetchone()
        lleno = hoy >= MAX_DIA or suyas >= MAX_AGENTE
        if not falta and not lleno:
            c.execute("INSERT OR REPLACE INTO aceptadas_por_agentes VALUES (?,?)", (pid, _iso(ahora)))
    if falta:
        return _anota(tablero, pid, p["pr"], sha, desde, falta)
    if lleno:
        return None  # espera su turno mañana
    try:
        gh("PUT", f"/repos/{repo}/pulls/{n}/merge", {"sha": sha, "merge_method": "squash"})
    except Exception:
        # Pudo haber entrado aunque la respuesta se perdiera
        if not gh("GET", f"/repos/{repo}/pulls/{n}", None).get("merged"):
            with tablero._conn(escribir=True) as c:
                c.execute("DELETE FROM aceptadas_por_agentes WHERE pieza = ?", (pid,))
            raise
    cuenta["aceptadas"] += 1
    return None


def _anota(tablero: Tablero, pieza: str, pr: str, sha: str, desde: str, falta: str, acepta: str | None = None) -> None:
    with tablero._conn(escribir=True) as c:
        c.execute("INSERT OR REPLACE INTO decisiones VALUES (?,?,?,?,?,?)", (pieza, pr, sha, desde, falta, acepta))
