"""``iusgraph init``: deja listo un proyecto nuevo, con su país, su primera materia y Docker."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

from . import jurisdicciones
from .spij_ingest import slugify

IMAGEN = "ghcr.io/dariodemh/iusgraph:1"
CARPETAS = ("normas", "materias", "aristas", "antinomias", "jurisprudencia", "wiki")

_COMPOSE = f"""# Visor y conexión para tu IA en un solo servicio.
#   docker compose up -d      -> visor en http://localhost:8000 y dirección MCP en http://localhost:8000/mcp
services:
  iusgraph:
    image: {IMAGEN}
    command: servir --proyecto /proyecto --host 0.0.0.0 --port 8000
    ports:
      # Solo esta computadora. Para abrirlo a tu red o a internet, ponlo detrás de un proxy con HTTPS.
      - "127.0.0.1:8000:8000"
    volumes:
      - .:/proyecto
    restart: unless-stopped
"""

_GITIGNORE = "dist/\ndist_web/\n.iusgraph/\n.env\n"

_FICHA = """# Ficha del país. Todos los campos se explican en https://github.com/dariodemh/IusGraph/blob/main/docs/PAISES.md
codigo: {codigo}
nombre: {nombre}
idioma: {idioma}
color: {{claro: "#8A4B08", oscuro: "#E0A458"}}
# constitucion: {codigo}/const/1990

# De mayor a menor jerarquía. `id` es lo que aparece en los identificadores: {codigo}/ley/123-2020
# Cambia, agrega o quita según tu ordenamiento.
tipos_dispositivo:
  CONSTITUCION: {{rango: 1, id: const, nombre: Constitución}}
  TRATADO: {{rango: 2, id: tratado, nombre: Tratado}}
  LEY: {{rango: 2, id: ley, nombre: Ley}}
  DECRETO: {{rango: 3, id: decreto, nombre: Decreto}}
  RESOLUCION: {{rango: 5, id: res, nombre: Resolución}}

# Cómo se citan las normas en los textos, para conectar los artículos entre sí ("la Ley 123 de 2020").
citas:
  - patron: '^(?:la\\s+|el\\s+)?(?P<tipo>Ley|Decreto|Resoluci[óo]n)\\s+(?:N[°º.]*\\s*)?(?P<num>\\d+)(?:(?:\\s+de\\s+|[/-])(?P<anio>\\d{{4}}))?\\b'
    completar_anio: true
    tipos: {{Ley: ley, Decreto: decreto, Resolución: res}}
"""


def _leeme(nombre: str, j: jurisdicciones.Jurisdiccion) -> str:
    from .conectores import conector_oficial

    oficial = conector_oficial(j.codigo)
    ejemplo = {"es": "iusgraph importar boe_es -o numero=39/2015 -o tipo=Ley --materias materia/administrativo",
               "co": "iusgraph importar senado_co -o tipo=ley -o numero=1480 -o anio=2011 --materias materia/consumidor",
               "cl": "iusgraph importar bcn_cl -o tipo=ley -o numero=20009 --materias materia/consumidor/financiero"}.get(j.codigo)
    if not ejemplo:
        ejemplo = "iusgraph importar tabla -o mapeo=mapeo.yaml" if oficial is None else f"iusgraph importar {oficial.nombre} -o …"
    return f"""# {nombre}

Grafo jurídico hecho con [IusGraph](https://github.com/dariodemh/IusGraph).

## Traer normas

```bash
{ejemplo}
```

`iusgraph conectores` muestra todas las fuentes disponibles: archivos Akoma Ntoso, CSV, bases SQL, Hugging Face y diarios oficiales.

## Verlo

```bash
iusgraph servir          # o: docker compose up -d
```

- Visor: http://localhost:8000
- Para tu IA (MCP): http://localhost:8000/mcp

## Qué hay en cada carpeta

- `iusgraph.yaml`: nombre y enlaces de este proyecto.
- `paises/`: jerarquía y forma de citar de cada país.
- `vault/`: normas, jurisprudencia y páginas wiki, en Markdown. Se puede abrir con Obsidian.
"""


def crear_proyecto(carpeta: Path, pais: str, nombre_pais: str | None = None, nombre: str | None = None, idioma: str = "es") -> dict[str, Any]:
    """Crea lo que falte en la carpeta; nunca pisa un archivo que ya existe."""
    codigo = pais.strip().lower()
    if not jurisdicciones.CODIGO_RE.match(codigo) or codigo in jurisdicciones.PREFIJOS_RESERVADOS:
        raise ValueError(f"Código de país inválido: '{pais}'. Usa el de dos letras (mx, ar, br) o uno regional (es-ct).")
    if not re.fullmatch(r"[a-z]{2,3}", idioma):
        raise ValueError(f"Idioma inválido: '{idioma}'. Usa un código como es, pt o en.")
    carpeta.mkdir(parents=True, exist_ok=True)
    jurisdicciones.cargar_carpeta(carpeta / "paises")
    conocido = jurisdicciones.obtener(codigo)
    if conocido is None and not nombre_pais:
        raise ValueError(f"'{codigo}' no viene incluido: indica también su nombre, p. ej. --nombre-pais \"México\".")
    creados: list[str] = []

    def escribir(rel: str, texto: str) -> None:
        f = carpeta / rel
        if f.exists():
            return
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(texto, encoding="utf-8", newline="\n")
        creados.append(rel)

    if conocido is None:
        escribir(f"paises/{codigo}.yaml", _FICHA.format(codigo=codigo, nombre=yaml.safe_dump(nombre_pais, allow_unicode=True).splitlines()[0], idioma=idioma))
        conocido = jurisdicciones.registrar(jurisdicciones.leer_ficha(carpeta / "paises" / f"{codigo}.yaml"))
    nombre = nombre or f"Normas de {conocido.nombre}"
    datos = {"nombre": nombre, "descripcion": f"Las normas de {conocido.nombre}, explicadas y conectadas.", "pais_principal": codigo}
    escribir("iusgraph.yaml", "# Identidad de este proyecto. También admite: web_url, mcp_url, repositorio, dataset, aviso.\n"
             + yaml.safe_dump(datos, allow_unicode=True, sort_keys=False))
    for c in CARPETAS:
        (carpeta / "vault" / c).mkdir(parents=True, exist_ok=True)
    escribir("vault/materias/general.md", "---\nentity_type: materia\nid: materia/general\nnombre: General\npadre_id: null\n---\n\n# General\n")
    escribir("docker-compose.yml", _COMPOSE)
    escribir(".gitignore", _GITIGNORE)
    escribir("README.md", _leeme(nombre, conocido))
    return {"carpeta": str(carpeta.resolve()), "nombre": nombre, "pais": codigo, "creados": creados, "slug": slugify(nombre)}
