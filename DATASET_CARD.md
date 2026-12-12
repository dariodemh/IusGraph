---
language:
- es
license: cc-by-4.0
pretty_name: IusGraph (Grafo Jurídico Bitemporal Multijurisdicción)
tags:
- legal
- peru
- colombia
- mila
- knowledge-graph
- law
- mcp
configs:
- config_name: materias
  data_files:
  - split: train
    path: data/materias.parquet
- config_name: normas
  data_files:
  - split: train
    path: data/normas.parquet
- config_name: articulos
  data_files:
  - split: train
    path: data/articulos.parquet
- config_name: aristas
  data_files:
  - split: train
    path: data/aristas.parquet
- config_name: antinomias
  data_files:
  - split: train
    path: data/antinomias.parquet
- config_name: jurisprudencia
  data_files:
  - split: train
    path: data/jurisprudencia.parquet
- config_name: proyectos_ley
  data_files:
  - split: train
    path: data/proyectos_ley.parquet
---

# IusGraph Dataset

Dataset relacional y grafo de conocimiento jurídico bitemporal **multijurisdicción** (iniciando con **Perú [SPIJ]**, **Colombia [SUIN-Juriscol]** y normativa regional **MILA**).

Este repositorio en Hugging Face Hub actúa como almacenamiento escalable del ordenamiento completo (tablas Apache Parquet + snapshot opcional `iusgraph.db` con SQLite FTS5), manteniendo el repositorio de GitHub ligero para el motor, esquemas, núcleo piloto y flujo de revisión/propuestas.

## Corpus completo en Markdown (`vault/`)

Además de las tablas, este repositorio publica el **vault Markdown del corpus completo** en `vault/`: un archivo por versión de artículo, con frontmatter bitemporal (`vigente_desde`, `vigente_hasta`, `estado`, `version_introducida_por`, `requiere_cotejo`, `notas_fuente`). Los textos peruanos se consolidan por versiones a partir del SPIJ; los de Colombia (Secretaría del Senado), Chile (BCN LeyChile) y la Comunidad Andina (Gaceta Oficial) se toman de su fuente oficial. `auditoria_vigencia.json` registra las diferencias entre el núcleo curado y el texto vigente consolidado.

Jurisdicciones: Perú, Colombia, Chile, MILA y Comunidad Andina (`can`).

## Configuraciones / Tablas

- `materias`: taxonomía jerárquica de ramas e instituciones jurídicas.
- `normas`: metadatos multijurisdicción (`jurisdiccion`: `pe`, `co`, `mila`, etc.), rango jerárquico según la pirámide de cada país, vigencia e identificadores oficiales (`id_spij`, `id_suin`). En `payload_json`: `encabezado_oficial` (vistos y considerandos literales), `fundamentos_externos` y `tuo_de` (un TUO conserva el rango de la norma que ordena). Las aristas `SE_FUNDAMENTA_EN` unen cada norma con la disposición superior que invoca como fundamento, con su `via` y la cita literal.
- `articulos`: nodos atómicos versionados bitemporalmente (`vigente_desde`, `vigente_hasta`).
- `aristas`: relaciones domésticas (`MODIFICA`, `DEROGA_EXPRESAMENTE`, `REGLAMENTA`, `SISTEMATIZA_TUO`, etc.) y comparadas/regionales (`EQUIVALENTE_FUNCIONAL`, `ARMONIZA_CON`, `IMPLEMENTA_ACUERDO`) con `nivel_confianza`.
- `antinomias`: registro de conflictos normativos y criterios derrotables de resolución.
- `jurisprudencia`: precedentes vinculantes y *ratio decidendi* enlazados a artículos específicos.
- `proyectos_ley`: proyectos legislativos estructurados para análisis de impacto normativo.

## Carga rápida con Hugging Face `datasets`

```python
from datasets import load_dataset

normas = load_dataset("tu-usuario/iusgraph", "normas", split="train")
articulos = load_dataset("tu-usuario/iusgraph", "articulos", split="train")
```

## Uso local con el servidor MCP

```bash
python scripts/pull_from_hf.py --repo-id tu-usuario/iusgraph --out-dir dist
iusgraph mcp --db dist/iusgraph.db
```

## Aviso legal

Los textos oficiales de normas y resoluciones judiciales pertenecen al dominio público conforme a las legislaciones nacionales aplicables (p. ej. DL Nº 822 en Perú y Ley 23 de 1982 en Colombia). Las anotaciones, equivalencias comparadas y taxonomías comunitarias se distribuyen bajo CC-BY-4.0.
