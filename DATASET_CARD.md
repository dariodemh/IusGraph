---
language:
- es
license: cc-by-sa-4.0
pretty_name: IusGraph (Grafo Jurídico Bitemporal Multijurisdicción)
tags:
- legal
- peru
- colombia
- chile
- spain
- andean-community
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

**Español** | [English](README.en.md)

Dataset relacional y grafo de conocimiento jurídico bitemporal **multijurisdicción** que cubre **Perú (SPIJ)**, **Colombia (SUIN-Juriscol / Secretaría del Senado)**, **Chile (CMF / BCN LeyChile)**, **España (BOE)**, **Unión Europea (EUR-Lex)**, **Comunidad Andina (`can`, Gaceta Oficial)** y el marco regional **MILA**.

Este repositorio en Hugging Face Hub actúa como almacenamiento escalable del ordenamiento completo (**Apache Parquet** + base precompilada **`iusgraph.db`** con SQLite FTS5 + bóveda Markdown completa en **`vault/`**), manteniendo el repositorio de GitHub ([`dariodemh/IusGraph`](https://github.com/dariodemh/IusGraph)) ligero para el motor, esquemas, app de escritorio, servidor MCP y núcleo curado.

- **Visor web (cero instalación):** [iusgraph.dariomorales.com](https://iusgraph.dariomorales.com)
- **App de escritorio (Tauri v2 — Windows, macOS y Linux):** [GitHub Releases](https://github.com/dariodemh/IusGraph/releases/latest)
- **Código fuente y documentación:** [github.com/dariodemh/IusGraph](https://github.com/dariodemh/IusGraph)

## Estadísticas actuales del corpus

| Métrica | Cantidad |
|---|---:|
| Normas (`normas`) | 296 |
| Versiones de artículos y disposiciones complementarias (`articulos`) | 70.067 |
| Relaciones jurídicas trazables (`aristas`) | 50.344 |
| Materias (`materias`) | 41 |
| Jurisdicciones | 7 (`pe`: 146, `co`: 50, `es`: 38, `ue`: 37, `cl`: 21, `can`: 2, `mila`: 2) |

## Corpus completo en Markdown (`vault/`)

Además de las tablas Parquet y `iusgraph.db`, este repositorio publica el **vault Markdown del corpus completo** en `vault/`: un archivo por versión de artículo o disposición complementaria, con frontmatter bitemporal (`vigente_desde`, `vigente_hasta`, `estado`, `version_introducida_por`, `requiere_cotejo`, `notas_fuente`).

- Los textos peruanos se consolidan por versiones a partir del SPIJ, segmentando independientemente las disposiciones complementarias (finales, transitorias, modificatorias y derogatorias).
- Los textos de Colombia (SUIN-Juriscol / Secretaría del Senado), Chile (CMF / BCN LeyChile), España (BOE), la Unión Europea (EUR-Lex) y la Comunidad Andina (Gaceta Oficial) se toman de sus fuentes oficiales.
- `auditoria_vigencia.json` registra el cotejo entre el núcleo curado y el texto vigente consolidado.

## Configuraciones / Tablas

- `materias`: taxonomía jerárquica de ramas e instituciones jurídicas.
- `normas`: metadatos multijurisdicción (`jurisdiccion`: `pe`, `co`, `cl`, `es`, `ue`, `can`, `mila`), rango jerárquico según la pirámide de cada país, vigencia e identificadores oficiales (`id_spij`, `id_suin`). En `payload_json`: `encabezado_oficial` (vistos y considerandos literales), `fundamentos_externos` y `tuo_de` (un TUO conserva el rango de la norma que ordena). Las aristas `SE_FUNDAMENTA_EN` unen cada norma con la disposición superior que invoca literalmente como fundamento.
- `articulos`: nodos atómicos (artículos y disposiciones complementarias) versionados bitemporalmente (`vigente_desde`, `vigente_hasta`, `linaje_id`).
- `aristas`: relaciones domésticas (`SE_FUNDAMENTA_EN`, `MODIFICA`, `DEROGA_EXPRESAMENTE`, `REGLAMENTA`, `SISTEMATIZA_TUO`, `CONTINUA_EN`, `REMITE_A`, `EXCEPCIONA`, etc.) y comparadas/regionales (`EQUIVALENTE_FUNCIONAL`, `ARMONIZA_CON`, `IMPLEMENTA_ACUERDO`) con `ancla_texto` y `nivel_confianza`.
- `antinomias`: registro de conflictos normativos y criterios derrotables de resolución.
- `jurisprudencia`: precedentes vinculantes y *ratio decidendi* enlazados a artículos específicos.
- `proyectos_ley`: proyectos legislativos estructurados para análisis de impacto normativo.

## Acceso rápido (público, sin token)

### Con Hugging Face `datasets` (Parquet)
```python
from datasets import load_dataset

normas = load_dataset("dariodemh/iusgraph", "normas", split="train")
articulos = load_dataset("dariodemh/iusgraph", "articulos", split="train")
aristas = load_dataset("dariodemh/iusgraph", "aristas", split="train")
```

### Descarga directa de SQLite FTS5 (`iusgraph.db`)
```bash
curl -L "https://huggingface.co/datasets/dariodemh/iusgraph/resolve/main/iusgraph.db" -o dist/iusgraph.db
```

### Uso local con el servidor MCP (o con Relay HTTPS)
```bash
python scripts/pull_from_hf.py --repo-id dariodemh/iusgraph --out-dir dist

# Modo stdio (Claude Desktop, Cursor, Antigravity, OpenCode)
iusgraph mcp --db dist/iusgraph.db

# Modo Streamable HTTP con Relay HTTPS permanente (URL fija)
iusgraph mcp --db dist/iusgraph.db --relay
```

## Licencias y aviso legal

- **Textos normativos y resoluciones judiciales oficiales:** Dominio público conforme a las legislaciones nacionales aplicables (p. ej. DL Nº 822 en Perú y Ley 23 de 1982 en Colombia).
- **Anotaciones, taxonomías, aristas y equivalencias comparadas:** [CC-BY-SA-4.0](https://creativecommons.org/licenses/by-sa/4.0/).
- **Código del motor IusGraph:** [MIT License](https://github.com/dariodemh/IusGraph/blob/main/LICENSE).
