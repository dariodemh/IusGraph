"""Resolución de citas a normas contra el inventario REAL del corpus.

El lexer reconoce "de la Ley Nº 27444", "del TUO de la Ley 27806", "del Código Civil" o "del Reglamento de la Ley
29733"; este módulo decide a qué `norma_id` del grafo corresponde cada cita:

* cita con tipo + número  -> prueba los prefijos de ID que usa el corpus (`res-sbs`, `ley` para leyes orgánicas…),
  con y sin ceros a la izquierda; si no existe, devuelve el ID canónico para que `detectar_vacios` sugiera traerla.
* cita por nombre ("Ley General de Sociedades", "Código Civil") -> índice de nombres cortos y títulos del corpus.
* "TUO de …" / "Reglamento de …" -> la norma del corpus cuyo título dice ser el TUO / reglamento de esa base,
  eligiendo la versión vigente en la fecha del artículo que cita (resolución temporal, como el resto del parser).
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any, Iterable

from ..models import is_active_at_date

# Tipo normalizado (sin tildes, mayúsculas) -> prefijos de ID posibles, en orden de preferencia.
_PREFIJOS_PE: dict[str, list[str]] = {
    "LEY": ["ley"],
    "LEY ORGANICA": ["ley", "lo"],
    "DECRETO LEGISLATIVO": ["dl"],
    "D. LEG": ["dl"],
    "D. LEGISLATIVO": ["dl"],
    "DECRETO LEY": ["dley"],
    "D. LEY": ["dley"],
    "DECRETO DE URGENCIA": ["du"],
    "D. U.": ["du"],
    "DECRETO SUPREMO": ["ds"],
    "D. S.": ["ds"],
    "RESOLUCION SUPREMA": ["rs"],
    "RESOLUCION MINISTERIAL": ["rm"],
    "RESOLUCION SBS": ["res-sbs", "rsbs"],
    "RESOLUCION SMV": ["res-smv", "rsmv"],
    "RESOLUCION LEGISLATIVA": ["rleg"],
    "RESOLUCION DE SUPERINTENDENCIA": ["rsup"],
}


def _sin_tildes(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


def _norm(s: str) -> str:
    t = _sin_tildes(s.lower())
    t = re.sub(r"[“”\"«»'()]", " ", t)
    t = re.sub(r"^(?:la|el|los|las)\s+", "", t.strip())
    return re.sub(r"\s+", " ", t).strip()


def normalizar_tipo(tipo: str) -> str:
    t = re.sub(r"\s+", " ", _sin_tildes(tipo).upper().strip()).rstrip(".")
    t = re.sub(r"^D\.\s*", "D. ", t)
    return t


def _variantes_numero(num: str) -> list[str]:
    n = re.sub(r"[^0-9a-z\-]+", "-", num.strip().lower()).strip("-")
    out = [n]
    m = re.match(r"^(\d+)(-.*)?$", n)
    if m:
        cuerpo, resto = m.group(1), m.group(2) or ""
        sin_ceros = cuerpo.lstrip("0") or "0"
        for ancho in (len(sin_ceros), 3, 4, 5):
            out.append(sin_ceros.zfill(ancho) + resto)
    return list(dict.fromkeys(out))


class ResolutorNormas:
    def __init__(self, normas: Iterable[dict[str, Any]] = (), normas_ids: Iterable[str] = ()):
        self.normas: dict[str, dict[str, Any]] = {}
        for n in normas:
            if isinstance(n, dict) and n.get("id"):
                self.normas[str(n["id"])] = n
        self.ids: set[str] = set(self.normas) | {str(i) for i in normas_ids}
        self._por_nombre: dict[str, list[str]] = {}
        self._tuo_de: dict[str, list[str]] = {}
        self._reglamento_de: dict[str, list[str]] = {}
        tuos: dict[str, str] = {}
        for nid, n in self.normas.items():
            mt = re.match(r"(?i)^\s*(?:Texto\s+[ÚU]nico\s+Ordenado|TUO)\s+(?:del?|de\s+la)\s+(.+)$", str(n.get("titulo") or ""))
            if nid.startswith("pe/") and mt:
                tuos[nid] = mt.group(1)
        # Un TUO comparte nombre con su base ("Ley del Mercado de Valores"): el nombre identifica a la base.
        for nid, n in self.normas.items():
            if not nid.startswith("pe/") or nid in tuos:
                continue
            for nombre in self._nombres(n):
                self._por_nombre.setdefault(nombre, [])
                if nid not in self._por_nombre[nombre]:
                    self._por_nombre[nombre].append(nid)
        for nid, base_txt in tuos.items():
            base = self._base(base_txt)
            if base:
                self._tuo_de.setdefault(base, []).append(nid)
        for nid, n in self.normas.items():
            if not nid.startswith("pe/") or nid in tuos:
                continue
            titulo = str(n.get("titulo") or "")
            mr = re.match(r"(?i)^\s*Reglamento\s+(?:General\s+)?(?:del?|de\s+la)\s+(.+)$", titulo)
            if mr:
                base = self._base(mr.group(1))
                if base:
                    self._reglamento_de.setdefault(base, []).append(nid)

    # -------------------------------------------------------------------------------------------------------
    @staticmethod
    def _nombres(n: dict[str, Any]) -> list[str]:
        out = []
        for campo in ("nombre_corto", "titulo"):
            v = str(n.get(campo) or "").strip()
            if not v:
                continue
            v = re.split(r"\s+\(|\s+[—–]\s+", v, maxsplit=1)[0]  # "Código Civil (Decreto Legislativo Nº 295)" -> "Código Civil"
            nv = _norm(v)
            # Solo nombres propios y suficientemente distintivos ("ley" sola no sirve)
            if len(nv) >= 10 and not re.match(r"^(?:texto unico ordenado|tuo)\b|^[a-z]+(?: [a-z]+){0,3} (?:n|no|nro)\s*\d|^(?:ley|decreto(?: [a-z]+)*) que\b", nv):
                out.append(nv)
        return out

    def _base(self, texto: str) -> str | None:
        """Identifica la norma base de "TUO de <base>" o "Reglamento de <base>" (ID del corpus o canónico)."""
        nid = self.por_cita(texto)
        if nid:
            return nid
        return self.por_nombre(texto)

    def por_cita(self, texto: str) -> str | None:
        from .gramatica import CITA_NORMA_LAXA_RE

        m = CITA_NORMA_LAXA_RE.match(texto.strip())
        if not m:
            return None
        return self.id_para(m.group("tipo"), m.group("num"))

    def id_para(self, tipo: str, num: str) -> str:
        """ID del corpus para (tipo, número); si la norma no está, el ID canónico preferido (para sugerir traerla)."""
        t = normalizar_tipo(tipo)
        prefijos = _PREFIJOS_PE.get(t)
        if prefijos is None:
            from ..spij_ingest import build_canonical_norm_id

            return build_canonical_norm_id(tipo, num)
        variantes = _variantes_numero(num)
        for p in prefijos:
            for v in variantes:
                cand = f"pe/{p}/{v}"
                if cand in self.ids:
                    return cand
        return f"pe/{prefijos[0]}/{variantes[0]}"

    def por_nombre(self, texto: str) -> str | None:
        """Nombre más largo del corpus con el que EMPIEZA el texto ("Ley General de Sociedades, …")."""
        t = _norm(texto)
        mejor: tuple[int, str] | None = None
        for nombre, ids in self._por_nombre.items():
            if len(ids) != 1:
                continue
            if t.startswith(nombre) and (len(t) == len(nombre) or not t[len(nombre)].isalnum()):
                if mejor is None or len(nombre) > mejor[0]:
                    mejor = (len(nombre), ids[0])
        return mejor[1] if mejor else None

    def _vigente(self, ids: list[str], fecha: str | None) -> str | None:
        if not ids:
            return None
        if len(ids) == 1:
            return ids[0]
        vivos = [i for i in ids if is_active_at_date(self.normas[i].get("vigente_desde"), self.normas[i].get("vigente_hasta"), fecha)]
        pool = vivos or ids
        return sorted(pool, key=lambda i: str(self.normas[i].get("vigente_desde") or ""))[-1]

    def tuo_de(self, base_texto: str, fecha: str | None) -> tuple[str | None, str | None]:
        """(tuo_id, base_id). tuo_id None si el corpus no tiene el TUO de esa base."""
        base = self._base(base_texto)
        if not base:
            return None, None
        return self._vigente(self._tuo_de.get(base, []), fecha), base

    def reglamento_de(self, base_texto: str, fecha: str | None) -> tuple[str | None, str | None]:
        base = self._base(base_texto)
        if not base:
            return None, None
        return self._vigente(self._reglamento_de.get(base, []), fecha), base
