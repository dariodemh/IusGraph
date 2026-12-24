"""Suma una norma española: la baja del BOE, escribe su ficha y sus artículos, y comprueba el resultado.

  python scripts/agregar_norma.py BOE-A-2003-20977 --materias materia/tributario
  python scripts/agregar_norma.py BOE-A-1889-4763 --id es/codigo/civil --nombre "Código Civil (España)" --materias materia/civil

El identificador BOE-A-… está en la dirección de la ley en boe.es. La copia de la fuente queda en corpus_full/_fuentes/.
"""

from __future__ import annotations

import argparse
import re
import shutil
import sys
import tempfile
from datetime import date
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from iusgraph.conectores.base import iso  # noqa: E402
from iusgraph.conectores.boe import _id_sugerido  # noqa: E402
from iusgraph.jurisdicciones import obtener  # noqa: E402
from iusgraph.models import CANONICAL_ID_PATTERNS  # noqa: E402
from iusgraph.regenerar import _dia, cargar, descargar, direccion, leer, metadatos_boe, regenerar  # noqa: E402
from iusgraph.validator import validate_vault  # noqa: E402

FUENTES = ROOT / "fuentes" / "espana.yaml"
CABECERA = """# De dónde sale el texto de cada norma española.
# id_boe: identificador en el Boletín Oficial del Estado. Las fechas de cada redacción las anota el propio BOE.
# Fuente de los datos: Agencia Estatal Boletín Oficial del Estado (https://www.boe.es).
"""


def ficha_norma(cfg: dict, copias: Path, nid: str | None, nombre: str | None, materias: list[str]) -> tuple[str, dict, str]:
    m = metadatos_boe(cfg, copias)
    j = obtener("es")
    nid = nid or _id_sugerido(m.get("rango") or "", m.get("numero_oficial") or "", cfg["id_boe"], (m.get("fecha_disposicion") or "")[:4])
    if not CANONICAL_ID_PATTERNS["norma"].match(nid or "") or nid.split("/")[1] not in j.segmentos:
        raise SystemExit(f"Indique --id. El que sale de los datos del BOE no sirve: {nid}. Tipos posibles: {', '.join(j.segmentos)}.")
    tipo, hoy = j.segmentos[nid.split("/")[1]], date.today().isoformat()
    titulo = (m["titulo"] or "").rstrip(".")
    corto = re.match(r"((?:Ley Orgánica|Ley|Real Decreto Legislativo|Real Decreto-ley|Real Decreto) \d+/\d{4}), de \d+ de [a-z]+(?: de \d{4})?,?\s*(?:de |del |por (?:la|el) que se )?(.*)", titulo)
    nombre = nombre or (f"{corto[1]} (España) — {corto[2][:1].upper()}{corto[2][1:]}"[:140] if corto else titulo[:140])
    actual = iso((m.get("fecha_actualizacion") or "")[:8])
    fm = {
        "entity_type": "norma", "id": nid, "jurisdiccion": "es", "titulo": titulo, "nombre_corto": nombre, "tipo_dispositivo": tipo,
        "numero": m.get("numero_oficial") or nid.rsplit("/", 1)[-1], "rango_jerarquico": int(j.piramide[tipo]), "ambito_competencial": "NACIONAL",
        "sector": m.get("departamento") or "España", "fecha_publicacion": iso(m["fecha_publicacion"]), "vigente_desde": iso(m["fecha_vigencia"]), "vigente_hasta": None,
        "estado": "DEROGADA" if m.get("estatus_derogacion") == "S" else "VIGENTE", "fuente_oficial": direccion(cfg), "fecha_ultima_modificacion": actual,
        "nota_vigencia": f"Texto consolidado del BOE, actualizado el {_dia(date.fromisoformat(actual))}." if actual else "Texto consolidado del BOE.",
        "materias": materias, "fecha_auditoria_fuente": hoy, "id_boe": cfg["id_boe"], "url_oficial": direccion(cfg),
    }
    cuerpo = (f"# {titulo}\n\nTexto oficial tomado del [Boletín Oficial del Estado]({direccion(cfg)}). "
              "Fuente de los datos: [Agencia Estatal Boletín Oficial del Estado](https://www.boe.es).")
    return nid, fm, f"---\n{yaml.safe_dump(fm, sort_keys=False, allow_unicode=True).strip()}\n---\n\n{cuerpo}\n"


def comprobar(norma: Path) -> list[str]:
    """Valida la norma recién escrita junto con las materias, sin necesitar el resto del corpus."""
    with tempfile.TemporaryDirectory() as tmp:
        shutil.copytree(ROOT / "vault" / "materias", Path(tmp) / "materias")
        shutil.copytree(norma, Path(tmp) / "normas" / norma.name)
        return validate_vault(Path(tmp))


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("id_boe")
    p.add_argument("--materias", required=True, help="separadas por comas: materia/civil,materia/comercial")
    p.add_argument("--id", help="identificador en IusGraph, si no es el que sale del número: es/codigo/civil")
    p.add_argument("--nombre", help="nombre corto que se muestra")
    p.add_argument("--copias", type=Path, help="carpeta donde se guarda la copia de la fuente")
    p.add_argument("--corpus", type=Path, help="dónde escribir los artículos (por defecto corpus_full/vault, que git ignora)")
    a = p.parse_args()
    if not re.fullmatch(r"BOE-A-\d{4}-\d+", a.id_boe):
        raise SystemExit("El identificador tiene la forma BOE-A-2015-10565. Está en la dirección de la ley en boe.es.")
    materias = [x.strip() for x in a.materias.split(",") if x.strip()]
    conocidas = {x[1] for f in (ROOT / "vault" / "materias").glob("*.md") if (x := re.search(r"(?m)^id: (\S+)", f.read_text(encoding="utf-8")))}
    if faltan := [x for x in materias if x not in conocidas]:
        raise SystemExit(f"No existen estas materias: {', '.join(faltan)}. Las que hay: {', '.join(sorted(conocidas))}.")
    cfg = {"id_boe": a.id_boe}
    anteriores = sorted((ROOT / "corpus_full" / "_fuentes").glob("*/es"))
    copias = a.copias or (anteriores[-1] if anteriores else ROOT / "corpus_full" / "_fuentes" / date.today().isoformat() / "es")
    corpus = a.corpus or ROOT / "corpus_full" / "vault"
    descargar(cfg, copias)
    arts = leer(cfg, copias)  # si el BOE trae algo que el lector no entiende, se detiene aquí, antes de escribir
    nid, _, md = ficha_norma(cfg, copias, a.id, a.nombre, materias)
    carpeta = nid.replace("/", "-")
    for raiz in {ROOT / "vault", corpus}:
        (raiz / "normas" / carpeta).mkdir(parents=True, exist_ok=True)
        (raiz / "normas" / carpeta / "norma.md").write_text(md, encoding="utf-8", newline="\n")
    fuentes = (cargar(FUENTES) if FUENTES.exists() else {}) | {carpeta: cfg}
    FUENTES.write_text(CABECERA + yaml.safe_dump(dict(sorted(fuentes.items())), sort_keys=False, allow_unicode=True), encoding="utf-8", newline="\n")
    r = regenerar(carpeta, cfg, copias, corpus, ROOT / "vault")
    if errores := comprobar(corpus / "normas" / carpeta):
        print("\n".join(errores[:20]))
        raise SystemExit(f"{len(errores)} errores en los artículos escritos. El lector no entendió algo de esta ley: abre un issue con esta salida.")
    hoy = date.today()
    rigen = sum(1 for x in arts if x["desde"] <= hoy and (not x["vigente_hasta"] or x["vigente_hasta"] >= hoy))
    print(f"{nid}: {len({x['slug'] for x in arts})} artículos y disposiciones, {len(arts)} redacciones, {rigen} en vigor, {r['por_cotejar']} por cotejar.")
    print("Comprobado: sin errores de formato, fechas ni identificadores.")
    ejemplos = {"reformado": next((x for x in arts if x["vigente_hasta"]), None), "sin reformas": next((x for x in arts if not x["vigente_hasta"] and x["estado"] == "VIGENTE" and sum(y["slug"] == x["slug"] for y in arts) == 1), None),
                "derogado": next((x for x in arts if x["estado"] == "DEROGADO"), None)}
    print("Ahora compara con la página del BOE: " + "; ".join(f"{k}, artículo {x['numero']}" for k, x in ejemplos.items() if x) + ".")
    print(f"  Nuestro texto: {corpus / 'normas' / carpeta}\n  El del BOE:    {direccion(cfg)}")
    print(f"Si coinciden, envía en el Pull Request fuentes/espana.yaml y vault/normas/{carpeta}/norma.md.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
