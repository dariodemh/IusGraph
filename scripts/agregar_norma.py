"""Suma una norma de España o de la Unión Europea: la baja de la fuente oficial, escribe su ficha y sus artículos, y comprueba el resultado.

  python scripts/agregar_norma.py BOE-A-2003-20977 --materias materia/administrativo
  python scripts/agregar_norma.py BOE-A-1889-4763 --id es/codigo/civil --nombre "Código Civil (España)" --materias materia/civil
  python scripts/agregar_norma.py 32016R0679 --nombre "Reglamento General de Protección de Datos" --materias materia/datos-personales

España: el identificador BOE-A-… está en la dirección de la ley en boe.es.
Unión Europea: el número CELEX está en la página de la norma en eur-lex.europa.eu; el del acto original empieza por 3.
La copia de la fuente queda en corpus_full/_fuentes/.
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

from iusgraph.conectores import eurlex  # noqa: E402
from iusgraph.conectores.base import iso  # noqa: E402
from iusgraph.conectores.boe import _id_sugerido  # noqa: E402
from iusgraph.jurisdicciones import obtener  # noqa: E402
from iusgraph.models import CANONICAL_ID_PATTERNS  # noqa: E402
from iusgraph.regenerar import ARCHIVOS, _dia, cargar, descargar, direccion, leer, metadatos_boe, regenerar  # noqa: E402
from iusgraph.validator import validate_vault  # noqa: E402

EUROPA = "© Unión Europea, https://eur-lex.europa.eu, 1998-2026. La versión que da fe es la publicada en el Diario Oficial de la Unión Europea."


def _ficha(nid: str, pais: str, titulo: str, nombre: str, numero: str, sector: str, publicada: str, rige: str, actual: str | None, nota: str,
           materias: list[str], cfg: dict, pie: str, derogada: bool = False) -> tuple[str, str]:
    j = obtener(pais)
    if not CANONICAL_ID_PATTERNS["norma"].match(nid or "") or nid.split("/")[1] not in j.segmentos:
        raise SystemExit(f"Indica --id. El que sale de los datos de la fuente no sirve: {nid}. Tipos posibles: {', '.join(j.segmentos)}.")
    tipo = j.segmentos[nid.split("/")[1]]
    fm = {
        "entity_type": "norma", "id": nid, "jurisdiccion": pais, "titulo": titulo, "nombre_corto": nombre, "tipo_dispositivo": tipo, "numero": numero,
        "rango_jerarquico": int(j.piramide[tipo]), "ambito_competencial": "NACIONAL" if pais == "es" else "SUPRANACIONAL", "sector": sector,
        "fecha_publicacion": publicada, "vigente_desde": rige, "vigente_hasta": None, "estado": "DEROGADA" if derogada else "VIGENTE",
        "fuente_oficial": direccion(cfg), "fecha_ultima_modificacion": actual, "nota_vigencia": nota, "materias": materias,
        "fecha_auditoria_fuente": date.today().isoformat(), **{k: cfg[k] for k in ("id_boe", "celex") if k in cfg}, "url_oficial": direccion(cfg),
    }
    return nid, f"---\n{yaml.safe_dump(fm, sort_keys=False, allow_unicode=True).strip()}\n---\n\n# {titulo}\n\n{pie}\n"


def ficha_es(cfg: dict, copias: Path, arts: list[dict], nid: str | None, nombre: str | None, materias: list[str]) -> tuple[str, str]:
    m = metadatos_boe(cfg, copias)
    nid = nid or _id_sugerido(m.get("rango") or "", m.get("numero_oficial") or "", cfg["id_boe"], (m.get("fecha_disposicion") or "")[:4])
    titulo = (m["titulo"] or "").rstrip(".")
    corto = re.match(r"((?:Ley Orgánica|Ley|Real Decreto Legislativo|Real Decreto-ley|Real Decreto) \d+/\d{4}), de \d+ de [a-z]+(?: de \d{4})?,?\s*(?:de |del |por (?:la|el) que se )?(.*)", titulo)
    nombre = nombre or (f"{corto[1]} (España) — {corto[2][:1].upper()}{corto[2][1:]}"[:140] if corto else titulo[:140])
    actual = iso((m.get("fecha_actualizacion") or "")[:8])
    return _ficha(nid, "es", titulo, nombre, m.get("numero_oficial") or nid.rsplit("/", 1)[-1], m.get("departamento") or "España", iso(m["fecha_publicacion"]), iso(m["fecha_vigencia"]), actual,
                  f"Texto consolidado del BOE, actualizado el {_dia(date.fromisoformat(actual))}." if actual else "Texto consolidado del BOE.", materias, cfg,
                  f"Texto oficial tomado del [Boletín Oficial del Estado]({direccion(cfg)}). Fuente de los datos: [Agencia Estatal Boletín Oficial del Estado](https://www.boe.es).",
                  m.get("estatus_derogacion") == "S")


def ficha_ue(cfg: dict, copias: Path, arts: list[dict], nid: str | None, nombre: str | None, materias: list[str]) -> tuple[str, str]:
    c, d = eurlex.cabecera(cfg["celex"], copias), eurlex.datos(cfg["celex"], copias)
    if d["termina"] and d["termina"] <= date.today().isoformat():
        raise SystemExit(f"No se escribió nada. {c['nombre']} dejó de regir el {d['termina']}. Suma la norma que la reemplazó.")
    rige = min(a["desde"] for a in arts).isoformat()
    actual = max((f"{v[-8:-4]}-{v[-4:-2]}-{v[-2:]}" for v in d["versiones"]), default=None)
    actual = actual if actual and actual > rige else None
    aplica = next((x["nota"] for x in reversed(arts) if x["nota"] and x["estado"] == "VIGENTE"), None)
    nota = f"Texto consolidado de la Oficina de Publicaciones de la Unión Europea, con las reformas que rigen hasta el {_dia(date.fromisoformat(actual))}." if actual else "Texto de la Oficina de Publicaciones de la Unión Europea. No tiene reformas consolidadas."
    return _ficha(nid or c["id"], "ue", c["titulo"], f"{nombre} — {c['nombre']}" if nombre else c["titulo"][:140], c["numero"], "Unión Europea", d["publicada"], rige, actual,
                  " ".join(x for x in (nota, aplica) if x), materias, cfg, f"Texto oficial tomado de [EUR-Lex]({direccion(cfg)}). {EUROPA}")


def sumar_entrada(ruta: Path, clave: str, cfg: dict) -> None:
    """Agrega la norma a ``fuentes/<país>.yaml`` en su lugar alfabético, sin tocar las demás líneas ni los comentarios."""
    if clave in cargar(ruta):
        return
    lineas = ruta.read_text(encoding="utf-8").splitlines(keepends=True)
    donde = next((i for i, x in enumerate(lineas) if re.match(r"[a-z]", x) and x.split(":")[0] > clave), len(lineas))
    if lineas and not lineas[-1].endswith("\n"):
        lineas[-1] += "\n"
    lineas.insert(donde, yaml.safe_dump({clave: cfg}, sort_keys=False, allow_unicode=True))
    ruta.write_text("".join(lineas), encoding="utf-8", newline="\n")


def comprobar(norma: Path) -> list[str]:
    """Valida la norma recién escrita junto con las materias, sin necesitar el resto del corpus."""
    with tempfile.TemporaryDirectory() as tmp:
        shutil.copytree(ROOT / "vault" / "materias", Path(tmp) / "materias")
        shutil.copytree(norma, Path(tmp) / "normas" / norma.name)
        return validate_vault(Path(tmp))


def main() -> int:
    for salida in (sys.stdout, sys.stderr):  # en Windows, las tildes salían rotas
        salida.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("identificador", help="BOE-A-2015-10565 (España) o 32016R0679 (Unión Europea)")
    p.add_argument("--materias", required=True, help="separadas por comas: materia/civil,materia/comercial")
    p.add_argument("--id", help="identificador en IusGraph, si no es el que sale del número: es/codigo/civil")
    p.add_argument("--nombre", help="nombre corto que se muestra")
    p.add_argument("--rige", help="Unión Europea: desde cuándo rige, si el programa pide la fecha")
    p.add_argument("--cita", help="Unión Europea: la frase literal del acto que da esa fecha")
    p.add_argument("--copias", type=Path, help="carpeta donde se guarda la copia de la fuente")
    p.add_argument("--corpus", type=Path, help="dónde escribir los artículos (por defecto corpus_full/vault, que git ignora)")
    a = p.parse_args()
    if re.fullmatch(r"BOE-A-\d{4}-\d+", a.identificador):
        archivo, cfg, ficha = "espana", {"id_boe": a.identificador}, ficha_es
    elif re.fullmatch(r"3\d{4}[A-Z]{1,2}\d{4}", a.identificador):
        archivo, cfg, ficha = "union_europea", {"celex": a.identificador} | ({"rige": a.rige, "cita": a.cita} if a.rige else {}), ficha_ue
    else:
        raise SystemExit("El identificador tiene la forma BOE-A-2015-10565 (está en la dirección de la ley en boe.es) o 32016R0679 (número CELEX, en eur-lex.europa.eu).")
    pais, fuentes = ARCHIVOS[archivo], ROOT / "fuentes" / f"{archivo}.yaml"
    materias = [x.strip() for x in a.materias.split(",") if x.strip()]
    conocidas = {x[1] for f in (ROOT / "vault" / "materias").glob("*.md") if (x := re.search(r"(?m)^id: (\S+)", f.read_text(encoding="utf-8")))}
    if faltan := [x for x in materias if x not in conocidas]:
        raise SystemExit(f"No existen estas materias: {', '.join(faltan)}. Las que hay: {', '.join(sorted(conocidas))}.")
    anteriores = sorted((ROOT / "corpus_full" / "_fuentes").glob(f"*/{pais}"))
    copias = a.copias or (anteriores[-1] if anteriores else ROOT / "corpus_full" / "_fuentes" / date.today().isoformat() / pais)
    corpus = a.corpus or ROOT / "corpus_full" / "vault"
    descargar(cfg, copias)
    try:
        arts = leer(cfg, copias)  # si la fuente trae algo que el lector no entiende, se detiene aquí, antes de escribir
    except ValueError as e:
        raise SystemExit(f"No se escribió nada. {e}") from None
    nid, md = ficha(cfg, copias, arts, a.id, a.nombre, materias)
    carpeta = nid.replace("/", "-")
    for raiz in {ROOT / "vault", corpus}:
        (raiz / "normas" / carpeta).mkdir(parents=True, exist_ok=True)
        (raiz / "normas" / carpeta / "norma.md").write_text(md, encoding="utf-8", newline="\n")
    sumar_entrada(fuentes, carpeta, cfg)
    r = regenerar(carpeta, cfg, copias, corpus, ROOT / "vault")
    if errores := comprobar(corpus / "normas" / carpeta):
        print("\n".join(errores[:20]))
        raise SystemExit(f"{len(errores)} errores en los artículos escritos. El lector no entendió algo de esta ley: abre un issue con esta salida.")
    hoy = date.today()
    rigen = sum(1 for x in arts if x["estado"] == "VIGENTE" and x["desde"] <= hoy and (not x["vigente_hasta"] or x["vigente_hasta"] >= hoy))
    print(f"{nid}: {len({x['slug'] for x in arts})} artículos, disposiciones y anexos, {len(arts)} redacciones, {rigen} en vigor, {r['por_cotejar']} por cotejar.")
    print("Comprobado: sin errores de formato, fechas ni identificadores.")
    for x in [x for x in arts if x["requiere_cotejo"]][:5]:
        print(f"  Por cotejar, artículo {x['numero']} desde el {x['desde']}: {x['nota_vigencia']}")
    ejemplos = {"reformado": next((x for x in arts if x["vigente_hasta"]), None), "sin reformas": next((x for x in arts if not x["vigente_hasta"] and x["estado"] == "VIGENTE" and sum(y["slug"] == x["slug"] for y in arts) == 1), None),
                "derogado": next((x for x in arts if x["estado"] == "DEROGADO"), None)}
    print("Ahora compara con la fuente: " + "; ".join(f"{k}, artículo {x['numero']}" for k, x in ejemplos.items() if x) + ("" if ejemplos["derogado"] else ". No tiene artículos derogados enteros") + ".")
    print(f"  Nuestro texto: {corpus / 'normas' / carpeta}\n  La fuente:     {direccion(cfg)}")
    print(f"Si coinciden, envía en el Pull Request fuentes/{archivo}.yaml y vault/normas/{carpeta}/norma.md.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
