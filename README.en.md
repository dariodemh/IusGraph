# IusGraph

[Español](README.md) | **English**

Bitemporal **multi-jurisdiction** legal knowledge graph (Peru, Colombia, Chile, Andean Community, and the MILA regional framework) with three interfaces backed by a single source of truth:

1. **Markdown Vault (`vault/`):** human-auditable files with YAML frontmatter (statutes, versioned articles, complementary provisions, legal domains, domestic and comparative edges, antinomies, case law, and bills).
2. **Public Dataset on Hugging Face Hub ([`dariodemh/iusgraph`](https://huggingface.co/datasets/dariodemh/iusgraph)):** full corpus in Apache Parquet, versioned Markdown vault, and a precompiled SQLite FTS5 database (`iusgraph.db`: **47 statutes**, **6,878 article versions**, **3,195 edges**, and **22 legal domains**), accessible **with no account or token required**.
3. **Web Viewer + Desktop App (Tauri v2) + MCP Server (local, HTTPS relay, and Docker):** explore the graph at [iusgraph.dariomorales.com](https://iusgraph.dariomorales.com), run the desktop app (Windows/macOS), or connect your AI agent via MCP to query the legal system and submit proposals in `proposals/`.

## Licenses

- **Source code:** [MIT License](LICENSE).
- **Official statutory texts:** Public domain (see [DATA_LICENSE.md](DATA_LICENSE.md)).
- **Community annotations, taxonomy, edges, and analysis:** CC-BY-4.0.

## Accessing the Dataset on Hugging Face (Public, No Token Needed)

The full corpus lives at **[huggingface.co/datasets/dariodemh/iusgraph](https://huggingface.co/datasets/dariodemh/iusgraph)**. Any person or agent can access it directly without signing up:

### Option 1 — Direct download of the ready-to-query SQLite database
```bash
curl -L "https://huggingface.co/datasets/dariodemh/iusgraph/resolve/main/iusgraph.db" -o dist/iusgraph.db
```

### Option 2 — Using the included sync script
```bash
python scripts/pull_from_hf.py --repo-id dariodemh/iusgraph --out-dir dist
```

### Option 3 — In Python with `datasets` (Parquet)
```python
from datasets import load_dataset

articulos = load_dataset("dariodemh/iusgraph", "articulos", split="train")
normas = load_dataset("dariodemh/iusgraph", "normas", split="train")
aristas = load_dataset("dariodemh/iusgraph", "aristas", split="train")
```

### Option 4 — Web viewer or desktop app (no terminal required)
- **Web (zero install):** [iusgraph.dariomorales.com](https://iusgraph.dariomorales.com)
- **Desktop (Windows `.exe` / macOS `.dmg`):** download the current installer (v0.3.3) from [GitHub Releases](https://github.com/dariodemh/IusGraph/releases/latest); on launch it automatically downloads and updates `iusgraph.db` from Hugging Face. The new native **Tauri v2** desktop app (with system tray and local service manager for Viewer, IusGraph MCP, and optional SPIJ MCP) is already available in `desktop/` to build from source and will be published in upcoming GitHub Releases.

## Included Corpus

The consolidated corpus currently covers **47 statutes**, **6,878 article versions** (including independently segmented complementary provisions), **3,195 traceable edges**, and **22 legal domains** across 5 jurisdictions:

- **Peru — 33 statutes (audited against SPIJ):**
  - *Constitutional & Administrative:* 1993 Political Constitution (`H682678`), General Administrative Procedure Act Law 27444 (`H805476`) + TUO DS 006-2026-JUS (`H1437910`) + historical TUO DS 004-2019-JUS (`H1226958`).
  - *Civil, Corporate & Data Protection:* Civil Code DL 295 (`H682684`), General Corporations Act Law 26887 (`H777285`), Personal Data Protection Act Law 29733 (`H1034642`) + Regulation DS 016-2024-JUS (`H1390746`).
  - *Capital Markets, Banking & Consumer Protection:* Securities Market Act DL 861 (`H772545`) + TUO DS 020-2023-EF (`H1340226`), Banking Act Law 26702 (`H773064`), MILA Regulation Res. CONASEV 107-2010 (`H1018854`), Consumer Protection Code Law 29571 (`H682697`), Financial Consumer Act Law 28587 (`H896572`), Complaints Book Regulation DS 011-2011-PCM, and Market Conduct Management Regulation Res. SBS 3274-2017.
  - *Competition & Intellectual Property:* INDECOPI Organization & Functions Act DL 1033, Anticompetitive Conduct Act DL 1034 (`H967427`) with both TUOs (DS 030-2019-PCM repealed and DS 111-2024-PCM in force), Merger Control Act Law 31112 + Regulation DS 039-2021-PCM, Unfair Competition Act DL 1044 (`H967537`), Industrial Property DL 1075 (`H967717`), Delegating Act Law 29157 (`H955917`), and Copyright Act DL 822.
  - *AML/CFT & Corporate Compliance:* UIF-Peru Act Law 27693, UIF Regulation Res. SBS 789-2018 (`H1201862`), Money Laundering Act DL 1106, and Corporate Administrative Liability Act Law 30424 + Regulation DS 002-2019-JUS.
- **Colombia — 8 statutes (SUIN-Juriscol / Secretaría del Senado):** 1991 Constitution, Law 964 of 2005 (Securities Market), Decree 2555 of 2010 (Financial Sector), Decree-Law 663 of 1993 (EOSF), Law 1328 of 2009 (Financial Consumer), Decree 4087 of 2010 (MILA), Law 1340 of 2009, and Decree 2153 of 1992 (Competition).
- **Chile — 2 statutes (CMF / BCN LeyChile):** NCG No. 352 of 2013 (Public Offering of Foreign Securities / MILA) and DL 211 (Competition, 2023-08-17 consolidated version).
- **Andean Community (`can`) — 2 instruments (Official Gazette):** Decision 608 (Competition) and Decision 486 (Common Industrial Property Regime).
- **MILA — 2 regional instruments:** SMV–SFC–CMF Supervisors Memorandum of Understanding (2010) and MILA Stock Exchanges Agreement (2010).

**Where everything lives.** GitHub hosts the engine, desktop app, MCP deployment setup, and the **curated core** (`vault/`). The **full corpus** —consolidated text article by article, across all versions— lives on Hugging Face (`datasets/dariodemh/iusgraph`: Parquet, `iusgraph.db`, and Markdown in `vault/`), regenerated via `scripts/build_full_hf_corpus.py`.

## Quickstart (Developers)

```bash
python -m venv .venv
source .venv/bin/activate   # Windows PowerShell: .\.venv\Scripts\Activate.ps1
pip install -e ".[dev,mcp,hf]"

# Validate vault and compile local database
iusgraph validate
iusgraph compile

# Full-text search (FTS5)
iusgraph search "secreto bancario"
iusgraph search "informacion relevante" --jurisdiccion co

# Launch local interactive viewer
iusgraph ui --db dist/iusgraph.db

# Run tests
pytest
```

## MCP Server (Local, HTTPS Relay, and Public Docker)

```bash
# stdio mode (Claude Desktop, Cursor, Antigravity, OpenCode)
iusgraph mcp --db dist/iusgraph.db --proposals-dir proposals

# Local HTTP mode (streamable-http)
iusgraph mcp --db dist/iusgraph.db --proposals-dir proposals --transport streamable-http --host 127.0.0.1 --port 8765

# Local HTTP mode with permanent HTTPS Relay (fixed URL for Claude, ChatGPT, and Gemini)
iusgraph mcp --db dist/iusgraph.db --proposals-dir proposals --relay
```

With `--relay`, IusGraph connects your local server over WebSocket to the HTTPS relay (default `https://mcp.iusgraph.dariomorales.com`) and stores your identity in `~/.iusgraph/relay.json` so your public `/u/<id>/mcp` URL stays constant across restarts.

### Read-Only Public Deployment (Docker / VPS / Easypanel)
`deploy/mcp/` provides a production-ready `Dockerfile` and `entrypoint.py`: it downloads `iusgraph.db` from Hugging Face on startup, periodically checks the `ETag` to refresh the database without restarting the container, and serves Streamable HTTP at `/mcp`.

```bash
docker build -f deploy/mcp/Dockerfile -t iusgraph-mcp .
docker run -p 8080:80 -e PORT=80 iusgraph-mcp
```

### Available MCP Tools
- **Read-only query tools:** `buscar_por_materia`, `buscar_texto`, `obtener_contexto_articulo`, `trazar_jerarquia`, `fundamento_normativo`, `listar_antinomias`, `analizar_antinomia`, `evaluar_proyecto_ley`, `comparar_jurisdicciones`.
- **Write tools (v0.3+, mandatory human-in-the-loop review):** `articulo_preparar`, `arista_preparar`, `antinomia_preparar`, `relaciones_preparar`, `wiki_preparar`, `observacion_preparar` → `confirmar_revision`. Legacy `proponer_*` tools remain available as deprecated aliases and also require confirmation. No agent modifies `vault/` without human review.

## Desktop App (Tauri v2)

The `desktop/` directory contains the native Rust + Tauri v2 desktop application (currently available to build from source; prebuilt installers coming in upcoming GitHub Releases):
- **System tray** and control panel to start, stop, and restart background services.
- **Unified service manager:**
  - `IusGraph Visor & DB`: local graph and bitemporal statute viewer.
  - `IusGraph MCP`: local Streamable HTTP MCP server with built-in HTTPS Relay support and automatic public URL detection.
  - `SPIJ MCP` (optional): local SPIJ connector using your own IP and Downloads folder.
- **One-click Hugging Face sync:** downloads the latest `iusgraph.db` and reloads the viewer automatically.

```bash
cd desktop
npm install
npm run tauri dev    # development
npm run tauri build  # native installers
```

## Changelog Highlights

### v0.4 (in progress) — Tauri v2 Desktop App, MCP Relay, and Public Docker
- **Native desktop app (`desktop/`):** Tauri v2 supervisor for Viewer, IusGraph MCP, and SPIJ MCP, with live logs, persistent config, and Hugging Face sync.
- **MCP Relay client (`--relay`):** permanent HTTPS URL (`/u/<id>/mcp`) over WebSocket with stable identity in `~/.iusgraph/relay.json`.
- **Public MCP container (`deploy/mcp/`):** Dockerfile and `entrypoint.py` with automatic `ETag`-based updates from Hugging Face Hub.

### v0.3.3 — Ten New Statutes, Complementary Provisions, and Exposed-Concrete Viewer
- **10 new statutes:** DS 011-2011-PCM (Complaints Book), Res. SBS 3274-2017 (Market Conduct), DL 1033 (INDECOPI), Law 31112 + DS 039-2021-PCM (Merger Control), Law 27693 (UIF-Peru), DL 1106 (Money Laundering), Law 30424 + DS 002-2019-JUS (Corporate Administrative Liability), and DL 822 (Copyright).
- **Verified statutory foundations:** proposed by SPIJ-only agents, cross-checked against official texts by a verifier, and manually reviewed (filtering out promulgation-by-insistence clauses and mere subject-matter mentions).
- **Complementary provisions:** independent segmentation of final, transitional, amending, and repealing provisions (*"Primera Disposición Complementaria Final"*), preventing signatures or quoted articles from other laws from bleeding into the last article.
- **Full-corpus edges (`corpus_extra/`):** merged during full-corpus compilation while keeping the curated core self-validating.
- **Exposed-concrete viewer:** defaults to the **Levels** view (normative tiers as concrete slabs, black beams for origin edges), reserving color for jurisdictions and antinomies. Direct links: `#red` and `#n=<id>`.

### v0.3.2 — Statutory Foundations (Where Each Norm Originates)
- **Statutory foundation (`SE_FUNDAMENTA_EN`):** links each statute to the higher provision it explicitly invokes in its literal `encabezado_oficial` (validating rank and validity at enactment date); out-of-corpus foundations are stored in `fundamentos_externos`.
- **Normative tiers:** supranational (Andean Community law by primacy of application), constitutional, statutory, regulatory, administrative, and integration. **TUOs preserve the rank of the statute they consolidate** (`tuo_de`).
- **MCP & Viewer:** new `fundamento_normativo` tool, **Levels** view, and *"De dónde nace"* section per statute.
- **New statutes:** Andean Decision 486, DL 1075, and Law 29157.

### v0.3.1 — Version Consolidation, Competition Law, and Traceable Edges
- **SPIJ version consolidation (`iusgraph.consolidacion`):** stores each article as a chain of versions with effective dates, repeals, insertions, and `notas_fuente`; ambiguous cases are flagged with `requiere_cotejo`.
- **Curated-core audit (`auditoria_vigencia.json`):** systematic diff against consolidated in-force texts.
- **Traceable edges:** any textual-claim edge (`REMITE_A`, `EXCEPCIONA`, `APLICA_SUPLETORIAMENTE`, …) requires a source article and a literal quote (`ancla_texto`).
- **Cross-statute lineages (`CONTINUA_EN`):** links provisions across successor statutes (e.g., a new TUO).

### v0.3 — Lineage, Strict Validity, HITL Workflow, and Opt-in Wiki
Full architecture in [docs/ARQUITECTURA_V0.3.md](docs/ARQUITECTURA_V0.3.md); contribution guide in [CONTRIBUTING.md](CONTRIBUTING.md).
- **Lineage (`linaje_id`), strict validity checks, and intra-statute edges** derived at compile time.
- **HITL workflow in MCP:** `*_preparar` → human review → `confirmar_revision`.
- **Local human observations** (`~/.iusgraph`) with confidentiality checks and **opt-in legal wiki** (`iusgraph wiki check`).
- **CLI commands:** `wiki check`, `obs add|list|reindex|huerfanas`, `tareas`, `revisiones`.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Proposals for new articles, comparative edges, or antinomies can be submitted via Pull Request or through the MCP server's HITL workflow (`*_preparar` → `confirmar_revision`).
