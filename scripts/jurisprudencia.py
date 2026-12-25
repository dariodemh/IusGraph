"""Leer sentencias y resoluciones con los lectores de ``src/iusgraph/conectores/jurisprudencia/``.

    python scripts/jurisprudencia.py lista
    python scripts/jurisprudencia.py leer co_corte_constitucional C-030-24
    python scripts/jurisprudencia.py leer co_corte_constitucional C-030-24 --escribir --materias materia/administrativo
    python scripts/jurisprudencia.py muestra co_corte_constitucional C-030-24

``leer`` baja la resolución, enseña lo leído y comprueba que esté en la fuente. Con ``--pagina archivo.html`` no baja nada
y lee una página ya guardada, con las mismas comprobaciones. ``muestra`` guarda la página y crea un
``esperado.yaml`` vacío, que se completa a mano con la página oficial abierta. La guía es docs/SUMAR_JURISPRUDENCIA.md.
"""

from __future__ import annotations

import argparse
import gzip
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / "src"))

from iusgraph.conectores.jurisprudencia import Base, FuenteNoDisponible, bajar, citas, comprobar, ficha, lector, lectores, normas_nombradas  # noqa: E402

MUESTRAS = RAIZ / "tests" / "muestras" / "jurisprudencia"
ESPERADO = """# Se completa a mano, mirando {url}
# No copies aquí lo que dice el lector: esta es la respuesta con la que se le comprueba.
numero: {numero}
fecha:                # AAAA-MM-DD, la que lleva la resolución
expediente:
decision_empieza:     # las primeras palabras de la parte que decide, unas ocho
decision_termina:     # las últimas palabras de la parte que decide, unas ocho
"""


def _base(db: Path | None) -> Base | None:
    db = db or next((p for p in (RAIZ / "dist_full" / "iusgraph.db", RAIZ / "dist" / "iusgraph.db") if p.exists()), None)
    if db is None:
        print("Sin base compilada no se enlazan los artículos citados. Consíguela con scripts/pull_from_hf.py o iusgraph compile.")
    return Base(db) if db else None


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = p.add_subparsers(dest="orden", required=True)
    sub.add_parser("lista", help="los lectores que hay")
    for orden, ayuda in (("leer", "baja, lee y comprueba"), ("muestra", "guarda la página para las pruebas")):
        s = sub.add_parser(orden, help=ayuda)
        s.add_argument("lector")
        s.add_argument("numeros", nargs="+")
        s.add_argument("--copias", type=Path, default=RAIZ / "corpus_full" / "_fuentes" / "jurisprudencia", help="dónde se guardan las páginas bajadas")
        if orden == "leer":
            s.add_argument("--db", type=Path, help="base compilada, para enlazar los artículos citados")
            s.add_argument("--escribir", action="store_true", help="crea la ficha")
            s.add_argument("--materias", default="", help="separadas por comas, de vault/materias/. Sin esto se usan las de las normas citadas")
            s.add_argument("--destino", type=Path, default=RAIZ / "vault" / "jurisprudencia")
            s.add_argument("--solo-con-citas", action="store_true", help="con --escribir: omite las que no nombran ninguna norma de la base")
            s.add_argument("--breve", action="store_true", help="un renglón por resolución")
            s.add_argument("--pagina", type=Path, nargs="+", help="páginas ya guardadas, una por número y en el mismo orden: no se baja nada")
    a = p.parse_args(argv)
    if a.orden == "lista":
        for n, l in lectores().items():
            print(f"{n}: {l.organo}. Ejemplo: {l.ejemplo}")
        return 0

    l = lector(a.lector)
    if a.orden == "muestra":
        for numero in a.numeros:
            carpeta = MUESTRAS / l.nombre / l.identificador(numero)
            carpeta.mkdir(parents=True, exist_ok=True)
            for nombre, datos in bajar(l, numero, a.copias).items():
                (carpeta / f"{nombre}.gz").write_bytes(gzip.compress(datos, mtime=0))
            esperado = carpeta / "esperado.yaml"
            if not esperado.exists():
                esperado.write_text(ESPERADO.format(url=l.enlace(numero), numero=numero), encoding="utf-8", newline="\n")
            print(f"Guardada en {carpeta.relative_to(RAIZ).as_posix()}. Completa esperado.yaml con {l.enlace(numero)}")
        return 0

    paginas = {}
    if a.pagina:
        if len(a.pagina) != len(a.numeros) or len(set(a.numeros)) != len(a.numeros):
            p.error("con --pagina va un archivo por número, en el mismo orden y sin números repetidos")
        paginas = dict(zip(a.numeros, a.pagina))

    def traer(numero: str) -> dict[str, bytes]:
        if numero not in paginas:
            return bajar(l, numero, a.copias)
        nombres = list(l.direcciones(numero))
        if len(nombres) != 1:
            raise ValueError(f"El lector {l.nombre} necesita {len(nombres)} páginas por resolución: --pagina no sirve para él.")
        if not paginas[numero].is_file():
            raise ValueError(f"No existe el archivo {paginas[numero]}.")
        return {nombres[0]: paginas[numero].read_bytes()}

    materias = [m.strip() for m in a.materias.split(",") if m.strip()]
    base, mal, escritas = _base(a.db), 0, 0
    with ThreadPoolExecutor(1) as cola:  # mientras se lee una se baja la siguiente; nunca dos a la vez
        pedidos = [(n, cola.submit(traer, n)) for n in dict.fromkeys(a.numeros)]
        for numero, pedido in pedidos:
            try:
                copias = pedido.result()
                r = l.leer(numero, copias)
                fallas = comprobar(r, copias)
            except (FuenteNoDisponible, ValueError, KeyError, IndexError, SyntaxError) as e:  # ParseError de XML es un SyntaxError
                fallas = [str(e) or type(e).__name__]
                r = None
            if fallas:
                mal += 1
                print(f"{numero}: NO SE GUARDA\n" + "\n".join(f"  - {f}" for f in fallas))
                continue
            citados = citas(l.pais, r.fecha, r.decision, base) if base else []
            normas = normas_nombradas(l.pais, r.decision, base) if base else []
            normas = list(dict.fromkeys(normas + [c["linaje_id"].split("/prov/")[0] for c in citados]))
            if a.breve:
                print(f"{numero}: {r.fecha}, {r.expediente}, {len(r.decision)} párrafos, {len(citados)} artículos y {len(normas)} normas enlazadas")
            else:
                print(f"{r.titulo}\n  Fecha: {r.fecha}\n  Expediente: {r.expediente}\n  Temas: {len(r.temas)}\n  Decisión, {len(r.decision)} párrafos:")
                print("\n".join(f"    {x}" for x in r.decision))
                print("  Artículos enlazados:" + ("".join(f"\n    {c['linaje_id']} ← «{c['numeracion_citada']}»" for c in citados) or " ninguno"))
                print(f"  Normas que nombra: {', '.join(normas) or 'ninguna que esté en la base'}")
                print("  Todo lo leído está en la fuente.")
            suyas = materias or sorted({m for n in normas for m in base.materias.get(n, [])})
            if a.escribir and not suyas and not a.solo_con_citas:
                mal += 1
                print(f"{numero}: NO SE GUARDA\n  - No nombra ninguna norma de la base. Di de qué trata con --materias.")
            elif a.escribir and (normas or not a.solo_con_citas):
                nombre, texto = ficha(l, numero, r, suyas, citados, normas)
                a.destino.mkdir(parents=True, exist_ok=True)
                (a.destino / nombre).write_text(texto, encoding="utf-8", newline="\n")
                escritas += 1
    if a.escribir:
        print(f"Fichas escritas: {escritas}, en {a.destino}")
    if len(a.numeros) > 1:
        print(f"{len(pedidos) - mal} de {len(pedidos)} leídas sin errores.")
    return 1 if mal else 0


if __name__ == "__main__":
    sys.exit(main())
