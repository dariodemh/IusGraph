"""El robot que publica desde GitHub: compara la base por publicar con la publicada y dice si puede salir sola.

Los agentes nunca publican: solo hacen entrar propuestas en `main` (ver `decidir`). Este programa mira el resultado
completo, no quién lo propuso. Lo chico y que solo suma sale solo; lo demás espera el visto bueno de una persona:
textos de leyes, vigencias, retiros, relaciones que desaparecen y cualquier cambio más grande que los topes.

En modo automático (`PUBLICAR_HF=automatico`) también salen solos los textos y las normas ya aceptados en `main`. Se
detiene lo que parece un error: algo que se retira o un cambio más grande que `FRENOS`.

    python -m iusgraph.robot --antes publicada.db --despues dist_full/iusgraph.db
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

# Lo que puede cambiar una publicación sin que nadie la mire
TOPES = {"relaciones nuevas": 200, "páginas wiki": 10}
# Lo que puede cambiar en modo automático. Lo que no figura aquí (retirar normas, artículos o wikis, tablas que aparecen o desaparecen) lo detiene siempre
FRENOS = {"relaciones nuevas": 5000, "relaciones retiradas": 50, "relaciones cambiadas": 500, "páginas wiki": 50, "normas nuevas": 20, "normas cambiadas": 50,
          "artículos nuevos": 5000, "artículos con otro texto": 100, "artículos con otra vigencia o estado": 100, "artículos con otros datos": 1000}
FRENO_TABLAS = 100  # jurisprudencia, antinomias, materias, observaciones…
MUESTRA = 15
VACIAS = "normas nuevas sin ningún artículo"  # en `main` está su ficha, pero su texto todavía no se trajo de la fuente
# Tablas que cambian solo porque cambió otra, o que no son datos (índices de búsqueda, alertas calculadas)
_DERIVADAS = re.compile(r"sqlite_|.*_fts|wiki_|jur_citas|jur_continuidad|definiciones|referencias_no_resueltas|estructura|meta$")


@dataclass
class Cambios:
    """Identificadores por clase de cambio; las listas vacías no se guardan."""

    clases: dict[str, list[str]] = field(default_factory=dict)
    recien_vuelto: bool = False  # alguien volvió a una versión anterior: publicar solo traería de nuevo lo que quitó

    def motivos(self) -> list[str]:
        """Por qué tiene que mirarla una persona. Vacío si puede salir sola."""
        return ["alguien volvió a una versión anterior"] * self.recien_vuelto + [f"{len(ids)} {clase}" + (f" (el tope es {TOPES[clase]})" if clase in TOPES else "")
                for clase, ids in self.clases.items() if len(ids) > TOPES.get(clase, 0)]

    def frenos(self) -> list[str]:
        """Lo que detiene la publicación también en modo automático."""
        return ["alguien volvió a una versión anterior"] * self.recien_vuelto + [
            f"{len(ids)} {clase}" for clase, ids in self.clases.items() if len(ids) > (FRENO_TABLAS if clase.startswith("cambios en ") else FRENOS.get(clase, 0))]

    def destino(self) -> str:
        """Lo que lee el flujo de GitHub: no hacer nada, no publicar, publicar (`solo`), publicar si está en modo automático (`automatico`) o esperar a una persona."""
        return "nada" if not self.clases else "incompleta" if VACIAS in self.clases else "solo" if not self.motivos() else "persona" if self.frenos() else "automatico"

    def markdown(self) -> str:
        if not self.clases:
            return "Nada cambió respecto de lo publicado.\n"
        motivos = self.motivos()
        lineas = [f"**No se puede publicar:** {len(self.clases[VACIAS])} normas nuevas saldrían sin su texto. Falta traerlo de la fuente.", ""] if VACIAS in self.clases else ["**Necesita el visto bueno de una persona:** " + "; ".join(motivos) + "." + ("" if self.frenos() else " En modo automático sale sola.") if motivos else "**Puede salir sola:** solo suma y no pasa los topes.", ""]
        for clase, ids in self.clases.items():
            lineas += [f"- {len(ids)} {clase}"] + [f"  - `{i}`" for i in ids[:MUESTRA]] + ([f"  - y {len(ids) - MUESTRA} más"] if len(ids) > MUESTRA else [])
        return "\n".join(lineas) + "\n"


def _limpio(payload: str | None) -> str:
    """El registro sin los datos que cambian al compilar aunque la ley sea la misma."""
    d = json.loads(payload or "{}")
    return json.dumps({k: v for k, v in d.items() if k not in ("_source_file", "fecha_auditoria_fuente")}, sort_keys=True, ensure_ascii=False)


def comparar(antes: Path, despues: Path) -> Cambios:
    with contextlib.closing(sqlite3.connect(f"file:{Path(despues).resolve().as_posix()}?mode=ro", uri=True)) as c:
        c.create_function("limpio", 1, _limpio, deterministic=True)
        c.execute("ATTACH DATABASE ? AS a", (f"file:{Path(antes).resolve().as_posix()}?mode=ro",))
        tablas = {r[0] for r in c.execute("SELECT name FROM main.sqlite_master WHERE type = 'table'")}
        viejas = {r[0] for r in c.execute("SELECT name FROM a.sqlite_master WHERE type = 'table'")}

        def ids(sql: str) -> list[str]:
            return [str(r[0]) for r in c.execute(sql + " ORDER BY 1")]

        def nuevas(t: str) -> list[str]:
            return ids(f"SELECT id FROM main.{t} WHERE id NOT IN (SELECT id FROM a.{t})")

        def retiradas(t: str) -> list[str]:
            return ids(f"SELECT id FROM a.{t} WHERE id NOT IN (SELECT id FROM main.{t})")

        def distintas(t: str, condicion: str) -> list[str]:
            return ids(f"SELECT n.id FROM main.{t} n JOIN a.{t} v ON v.id = n.id WHERE {condicion}")

        otro = "n.payload_json IS NOT v.payload_json AND limpio(n.payload_json) != limpio(v.payload_json)"
        texto = "n.hash_contenido IS NOT v.hash_contenido"
        vigencia = "(n.vigente_desde IS NOT v.vigente_desde OR n.vigente_hasta IS NOT v.vigente_hasta OR n.estado IS NOT v.estado)"
        clases = {
            "relaciones nuevas": nuevas("aristas"),
            "relaciones retiradas": retiradas("aristas"),
            "relaciones cambiadas": distintas("aristas", otro),
            "páginas wiki": sorted(nuevas("wiki") + distintas("wiki", "n.contenido_md IS NOT v.contenido_md OR " + otro)),
            "páginas wiki retiradas": retiradas("wiki"),
            VACIAS: ids("SELECT id FROM main.normas WHERE id NOT IN (SELECT id FROM a.normas) AND id NOT IN (SELECT norma_id FROM main.articulos WHERE norma_id IS NOT NULL)"),
            "normas nuevas": nuevas("normas"),
            "normas retiradas": retiradas("normas"),
            "normas cambiadas": distintas("normas", otro),
            "artículos nuevos": nuevas("articulos"),
            "artículos retirados": retiradas("articulos"),
            "artículos con otro texto": distintas("articulos", texto),
            "artículos con otra vigencia o estado": distintas("articulos", vigencia),
            "artículos con otros datos": distintas("articulos", f"NOT ({texto}) AND NOT {vigencia} AND {otro}"),
        }
        # El resto (jurisprudencia, antinomias, materias, observaciones…) siempre lo mira una persona
        for t in sorted((tablas | viejas) - {"aristas", "wiki", "normas", "articulos"}):
            if _DERIVADAS.match(t):
                continue
            if t not in tablas or t not in viejas:
                clases[f"tablas que aparecen o desaparecen: {t}"] = [t]
                continue
            clases[f"cambios en {t}"] = sorted(nuevas(t) + retiradas(t) + distintas(t, otro))
    return Cambios({k: v for k, v in clases.items() if v})


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--antes", type=Path, required=True, help="base publicada")
    p.add_argument("--despues", type=Path, required=True, help="base por publicar")
    p.add_argument("--recien-vuelto", action="store_true", help="lo publicado es una vuelta atrás (ver `iusgraph.volver`)")
    a = p.parse_args()
    cambios = comparar(a.antes, a.despues)
    cambios.recien_vuelto = a.recien_vuelto
    print(cambios.markdown())
    destino = cambios.destino()
    if salida := os.environ.get("GITHUB_OUTPUT"):
        with open(salida, "a", encoding="utf-8") as f:
            f.write(f"destino={destino}\n")
    print(f"destino={destino}")


if __name__ == "__main__":
    main()
