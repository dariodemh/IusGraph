# IusGraph Dataset

[Español](README.md) | **English**

Bitemporal **multi-jurisdiction** legal relational dataset and knowledge graph covering **Peru (SPIJ)**, **Colombia (SUIN-Juriscol / Secretaría del Senado)**, **Chile (CMF / BCN LeyChile)**, **Spain (BOE)**, the **European Union (EUR-Lex)**, the **Andean Community (`can`, Official Gazette)**, and the **MILA** regional framework.

This Hugging Face Hub repository serves as scalable storage for the full legal corpus (**Apache Parquet** tables + precompiled **`iusgraph.db`** SQLite FTS5 database + full Markdown vault in **`vault/`**), keeping the GitHub repository ([`dariodemh/IusGraph`](https://github.com/dariodemh/IusGraph)) lightweight for the engine, schemas, desktop app, MCP server, and curated core.

- **Web viewer (zero install):** [iusgraph.dariomorales.com](https://iusgraph.dariomorales.com)
- **Desktop app (Tauri v2 — Windows/macOS):** [GitHub Releases](https://github.com/dariodemh/IusGraph/releases/latest)
- **Source code & docs:** [github.com/dariodemh/IusGraph](https://github.com/dariodemh/IusGraph)

## Current Corpus Statistics

| Metric | Count |
|---|---:|
| Statutes (`normas`) | 296 |
| Article & complementary provision versions (`articulos`) | 70,050 |
| Traceable legal edges (`aristas`) | 50,404 |
| Legal domains (`materias`) | 41 |
| Jurisdictions | 7 (`pe`: 146, `co`: 50, `es`: 38, `ue`: 37, `cl`: 21, `can`: 2, `mila`: 2) |

## Full Markdown Vault (`vault/`)

Alongside the Parquet tables and `iusgraph.db`, this repository publishes the **full-corpus Markdown vault** under `vault/`: one file per article or complementary provision version, with bitemporal YAML frontmatter (`vigente_desde`, `vigente_hasta`, `estado`, `version_introducida_por`, `requiere_cotejo`, `notas_fuente`).

- Peruvian texts are version-consolidated from SPIJ, with complementary provisions (final, transitional, amending, and repealing) segmented independently.
- Texts from Colombia (SUIN-Juriscol / Secretaría del Senado), Chile (CMF / BCN LeyChile), Spain (BOE), the European Union (EUR-Lex), and the Andean Community (Official Gazette) are sourced from their official repositories.
- `auditoria_vigencia.json` records the audit diff between the curated core and the consolidated in-force texts.

## Configurations / Tables

- `materias`: hierarchical taxonomy of legal branches and institutions.
- `normas`: multi-jurisdiction metadata (`jurisdiccion`: `pe`, `co`, `cl`, `es`, `ue`, `can`, `mila`), hierarchical rank under each country's normative pyramid, validity dates, and official identifiers (`id_spij`, `id_suin`). `payload_json` includes `encabezado_oficial` (literal preamble/recitals), `fundamentos_externos`, and `tuo_de` (a consolidated TUO preserves the rank of the statute it systematizes). `SE_FUNDAMENTA_EN` edges link each statute to the higher provision it explicitly invokes as its legal basis.
- `articulos`: atomic nodes (articles and complementary provisions) versioned bitemporally (`vigente_desde`, `vigente_hasta`, `linaje_id`).
- `aristas`: domestic edges (`SE_FUNDAMENTA_EN`, `MODIFICA`, `DEROGA_EXPRESAMENTE`, `REGLAMENTA`, `SISTEMATIZA_TUO`, `CONTINUA_EN`, `REMITE_A`, `EXCEPCIONA`, etc.) and comparative/regional edges (`EQUIVALENTE_FUNCIONAL`, `ARMONIZA_CON`, `IMPLEMENTA_ACUERDO`) with `ancla_texto` and `nivel_confianza`.
- `antinomias`: registry of normative conflicts and defeasible resolution criteria.
- `jurisprudencia`: binding precedents and *ratio decidendi* linked to specific articles.
- `proyectos_ley`: structured legislative bills for regulatory impact analysis.

## Quick Access (Public, No Token Required)

### With Hugging Face `datasets` (Parquet)
```python
from datasets import load_dataset

normas = load_dataset("dariodemh/iusgraph", "normas", split="train")
articulos = load_dataset("dariodemh/iusgraph", "articulos", split="train")
aristas = load_dataset("dariodemh/iusgraph", "aristas", split="train")
```

### Direct SQLite FTS5 download (`iusgraph.db`)
```bash
curl -L "https://huggingface.co/datasets/dariodemh/iusgraph/resolve/main/iusgraph.db" -o dist/iusgraph.db
```

### Local use with the MCP server (or HTTPS Relay)
```bash
python scripts/pull_from_hf.py --repo-id dariodemh/iusgraph --out-dir dist

# stdio mode (Claude Desktop, Cursor, Antigravity, OpenCode)
iusgraph mcp --db dist/iusgraph.db

# Streamable HTTP mode with permanent HTTPS Relay (fixed URL)
iusgraph mcp --db dist/iusgraph.db --relay
```

## Licenses & Legal Notice

- **Official statutory texts and judicial rulings:** Public domain under applicable national copyright laws (e.g., Legislative Decree No. 822 in Peru and Law 23 of 1982 in Colombia).
- **Community annotations, taxonomies, edges, and comparative mappings:** [CC-BY-SA-4.0](https://creativecommons.org/licenses/by-sa/4.0/).
- **IusGraph engine source code:** [MIT License](https://github.com/dariodemh/IusGraph/blob/main/LICENSE).
