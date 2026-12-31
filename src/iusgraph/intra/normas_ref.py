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
from typing import Any, Iterable

from ..jurisdicciones import ReglaCita, normalizar_tipo, obtener, todas
from ..jurisdicciones import sin_tildes as _sin_tildes
from ..models import is_active_at_date, infer_jurisdiccion


def _usa_tuo(norma_id: str) -> bool:
    pais = obtener(norma_id.split("/", 1)[0])
    return bool(pais and pais.tuo_y_reglamentos)



def _comunidades(jurisdiccion: str) -> list[str]:
    """Las comunidades de las que el país es miembro: sus normas también rigen allí y sus leyes las citan."""
    return [j.codigo for j in todas() if jurisdiccion in (j.ficha.get("miembros") or []) and j.codigo != jurisdiccion]


def _norm(s: str) -> str:
    t = _sin_tildes(s.lower())
    t = re.sub(r"[“”\"«»'()]", " ", t)
    t = re.sub(r"^(?:la|el|los|las)\s+", "", t.strip())
    return re.sub(r"\s+", " ", t).strip()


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
        self._por_nombre_jur: dict[str, dict[str, list[str]]] = {}
        self._tuo_de: dict[str, list[str]] = {}
        self._reglamento_de: dict[str, list[str]] = {}
        tuos: dict[str, str] = {}
        for nid, n in self.normas.items():
            mt = re.match(r"(?i)^\s*(?:Texto\s+[ÚU]nico\s+Ordenado|TUO)\s+(?:del?|de\s+la)\s+(.+)$", str(n.get("titulo") or ""))
            if mt and _usa_tuo(nid):
                tuos[nid] = mt.group(1)
        # Un TUO comparte nombre con su base ("Ley del Mercado de Valores"): el nombre identifica a la base.
        for nid, n in self.normas.items():
            if nid in tuos:
                continue
            jur = str(n.get("jurisdiccion") or (nid.split("/", 1)[0] if "/" in nid else "pe"))
            bucket = self._por_nombre_jur.setdefault(jur, {})
            for nombre in self._nombres(n):
                bucket.setdefault(nombre, [])
                if nid not in bucket[nombre]:
                    bucket[nombre].append(nid)
        for nid, base_txt in tuos.items():
            base = self._base(base_txt, infer_jurisdiccion(nid))
            if base:
                self._tuo_de.setdefault(base, []).append(nid)
        for nid, n in self.normas.items():
            if nid in tuos or not _usa_tuo(nid):
                continue
            titulo = str(n.get("titulo") or "")
            mr = re.match(r"(?i)^\s*Reglamento\s+(?:General\s+)?(?:del?|de\s+la)\s+(.+)$", titulo)
            if mr:
                base = self._base(mr.group(1), infer_jurisdiccion(nid))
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

    def _base(self, texto: str, jurisdiccion: str = "pe") -> str | None:
        """Identifica la norma base de "TUO de <base>" o "Reglamento de <base>" (ID del corpus o canónico)."""
        return self.por_cita(texto, jurisdiccion) or self.por_nombre(texto, jurisdiccion)

    def por_cita(self, texto: str, jurisdiccion: str = "pe") -> str | None:
        """Norma que cita el comienzo del texto, según las reglas `citas:` de la ficha del país."""
        pais = obtener(jurisdiccion)
        t = texto.strip()
        for regla in pais.citas if pais else ():
            m = regla.patron.match(t)
            if m:
                return self.id_para(m.group("tipo"), m.group("num"), jurisdiccion, m.groupdict().get("anio"), regla)
        return next((x for j in _comunidades(jurisdiccion) if (x := self.por_cita(texto, j))), None)

    def id_para(self, tipo: str, num: str, jurisdiccion: str = "pe", anio: str | None = None,
                regla: ReglaCita | None = None) -> str:
        """ID del corpus para (tipo, número[, año]); si la norma no está, el ID canónico preferido."""
        pais = obtener(jurisdiccion)
        t = normalizar_tipo(tipo)
        # "D. F. L." / "D.F.L" / "DFL": se prueban también sin espacios
        claves = (t, re.sub(r"\.\s*", ".", t).rstrip("."))
        reglas = [regla] if regla else list(pais.citas) if pais else []
        prefijos, usada = None, regla
        for r in reglas:
            prefijos = next((r.tipos[k] for k in claves if k in r.tipos), None) or ([r.tipo_por_defecto] if r.tipo_por_defecto else None)
            if prefijos:
                usada = r
                break
        if prefijos is None:
            from ..spij_ingest import build_canonical_norm_id

            cid = build_canonical_norm_id(tipo, num)
            return f"{jurisdiccion}/{cid[3:]}" if jurisdiccion != "pe" and cid.startswith("pe/") else cid
        n = num.strip()
        if usada and usada.quitar_miles:
            n = re.sub(r"\.(?=\d{3}\b)", "", n)
        if usada and usada.sin_ceros:
            n = re.sub(r"^0+(?=\d)", "", n)
        variantes = _variantes_numero(f"{n}-{anio}" if anio else n)
        if anio and usada and usada.completar_anio:  # hay normas que no llevan el año en su id: «ley Nº 18.045, de 1981»
            variantes += _variantes_numero(n)
        for p in prefijos:
            for v in variantes:
                cand = f"{jurisdiccion}/{p}/{v}"
                if cand in self.ids:
                    return cand
                if usada and usada.completar_anio:  # "D.F.L. Nº 3" -> cl/dfl/3-1997, si es el único
                    con_anio = sorted(i for i in self.ids if i.startswith(f"{cand}-"))
                    if len(con_anio) == 1 and not anio:
                        return con_anio[0]
        return f"{jurisdiccion}/{prefijos[0]}/{variantes[0]}"

    def refundida(self, norma_id: str | None, fecha: str | None) -> str | None:
        """La norma del corpus que fija el texto refundido de la ley citada («ley N° 18.290» -> DFL 1 de 2009).

        El refundido puede cambiar los números de los artículos, así que un texto anterior a él sigue citando a la ley antigua.
        """
        if not norma_id or norma_id in self.ids:
            return norma_id
        pais = obtener(norma_id.split("/", 1)[0])
        nueva = pais.refundidas.get(norma_id) if pais else None
        if nueva not in self.normas or not fecha or str(fecha) < str(self.normas[nueva].get("vigente_desde") or "9999"):
            return norma_id
        return nueva

    def por_alias(self, texto: str, jurisdiccion: str) -> str | None:
        """Nombre de uso corriente declarado en `alias:` de la ficha ("Estatuto del Consumidor")."""
        pais = obtener(jurisdiccion)
        if not pais:
            return None
        t = _norm(texto)
        propio = next((nid for nombre, nid in pais.alias.items() if t.startswith(nombre)), None)
        return propio or next((x for j in _comunidades(jurisdiccion) if (x := self.por_alias(texto, j))), None)

    def por_nombre(self, texto: str, jurisdiccion: str = "pe") -> str | None:
        """Nombre más largo del corpus (de la misma jurisdicción) con el que EMPIEZA el texto."""
        t = _norm(texto)
        indice = self._por_nombre_jur.get(jurisdiccion, {})
        mejor: tuple[int, str] | None = None
        for nombre, ids in indice.items():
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

    def tuo_de(self, base_texto: str, fecha: str | None, jurisdiccion: str = "pe") -> tuple[str | None, str | None]:
        """(tuo_id, base_id). tuo_id None si el corpus no tiene el TUO de esa base."""
        base = self._base(base_texto, jurisdiccion)
        if not base:
            return None, None
        return self._vigente(self._tuo_de.get(base, []), fecha), base

    def reglamento_de(self, base_texto: str, fecha: str | None, jurisdiccion: str = "pe") -> tuple[str | None, str | None]:
        base = self._base(base_texto, jurisdiccion)
        if not base:
            return None, None
        return self._vigente(self._reglamento_de.get(base, []), fecha), base
