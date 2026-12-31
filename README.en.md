# IusGraph

[Español](README.md) | **English**

**What does the law say?** IusGraph gathers statutes from Peru, Colombia, Chile, Spain, the European Union, the Andean Community and MILA, explains them and connects them: what each article says today, what it said before, where it comes from and which other rule it clashes with. Always with the literal text and its source. The content is in Spanish.

| I want to… | Use |
|---|---|
| Search or read without installing anything | **[iusgraph.dariomorales.com](https://iusgraph.dariomorales.com)** |
| Have it on my computer, offline too | **[Windows, macOS and Linux app](https://github.com/dariodemh/IusGraph/releases/latest)** |
| Ask from Claude or ChatGPT | Add `https://mcp.iusgraph.dariomorales.com/mcp` as a connector |
| Build one with my country's statutes | [Step-by-step guide](docs/MONTAR_EL_TUYO.md) (in Spanish), no code |
| Work with the data | [Hugging Face dataset](https://huggingface.co/datasets/dariodemh/iusgraph), no account or token |

**Found a mistake?** Open the article on the website and press “Correct this article”. It takes about three minutes and needs no account. You can also tell your AI with IusGraph connected, or [send a change](CONTRIBUTING.en.md). A person checks it before it is published.

**Can it be trusted?** We measure mistakes with random samples compared with the official source, and publish the result: [how we measure](docs/PRECISION.en.md).

IusGraph helps you find your way to the official source; it does not replace a lawyer.

### How it is built

A single source of truth, the human-auditable **Markdown vault (`vault/`)**, compiles to Parquet and SQLite FTS5 (`iusgraph.db`: **375 statutes**, **82,340 article versions**, **57,845 edges** and **41 legal domains**). The web viewer, the desktop app (Tauri v2) and the MCP server all come from it.

## Licenses

- **Source code:** [MIT License](LICENSE).
- **Official statutory texts:** Public domain (see [DATA_LICENSE.md](DATA_LICENSE.md)).
- **Community annotations, taxonomy, edges, and analysis:** [CC-BY-SA-4.0](https://creativecommons.org/licenses/by-sa/4.0/).

## Accessing the Dataset on Hugging Face (Public, No Token Needed)

The full corpus lives at **[huggingface.co/datasets/dariodemh/iusgraph](https://huggingface.co/datasets/dariodemh/iusgraph)**. Any person or agent can access it directly without signing up:

### Option 1 — Direct download of the ready-to-query SQLite database
```bash
curl -L "https://huggingface.co/datasets/dariodemh/iusgraph/resolve/main/iusgraph.db" --create-dirs -o dist/iusgraph.db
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
- **Desktop (Windows `.exe`/`.msi`, macOS `.dmg`, Linux `.deb`/`.AppImage`):** download the latest installer from [GitHub Releases](https://github.com/dariodemh/IusGraph/releases/latest). It updates itself.

## Included Corpus

**375 statutes**, **82,340 article versions** (with complementary provisions segmented), **57,845 traceable edges**, **41 legal domains**, **1,220 rulings**, **5 antinomies** and **10 wiki pages**.

| Jurisdiction | Statutes | Source |
|---|---:|---|
| Peru | 168 | SPIJ |
| Colombia | 80 | SUIN-Juriscol / Secretaría del Senado |
| Chile | 48 | BCN LeyChile / CMF |
| Spain | 38 | [Agencia Estatal Boletín Oficial del Estado](https://www.boe.es) |
| European Union | 37 | [EUR-Lex, Publications Office of the European Union](https://eur-lex.europa.eu) |
| Andean Community | 2 | Official Gazette |
| MILA | 2 | Supervisors' and exchanges' agreements |

**Where everything lives.** GitHub hosts the engine, desktop app, MCP deployment setup, and the **curated core** (`vault/`). The **full corpus** —consolidated text article by article, across all versions— lives on Hugging Face (`datasets/dariodemh/iusgraph`: Parquet, `iusgraph.db`, and Markdown in `vault/`), regenerated via `scripts/build_full_hf_corpus.py`.

## Build your own

```bash
pip install "iusgraph[mcp] @ git+https://github.com/dariodemh/IusGraph@v1.5.2"
iusgraph init my-statutes --pais es && cd my-statutes
iusgraph importar boe_es -o numero=39/2015 -o tipo=Ley
iusgraph servir      # viewer at http://localhost:8000 and MCP at http://localhost:8000/mcp
```

The interface is in Spanish. Statutes can be in any language; cross-references are detected automatically in Spanish, Portuguese and English. Guides: [full setup, Docker included](docs/MONTAR_EL_TUYO.md) (in Spanish) · [add a law or a country](docs/SUMAR_LEYES.en.md) · [connect an existing database](docs/CONECTORES.en.md)

## Quickstart (Developers)

```bash
python -m venv .venv
source .venv/bin/activate   # Git Bash on Windows: source .venv/Scripts/activate · PowerShell: .\.venv\Scripts\Activate.ps1
pip install -e ".[dev,mcp,hf]"

# Validate vault and compile local database (GitHub holds only the curated core; the full corpus is on Hugging Face, above)
iusgraph validate
iusgraph compile

# Full-text search (FTS5)
iusgraph search "secreto bancario"
iusgraph search "informacion relevante" --jurisdiccion co

# Launch local interactive viewer at http://127.0.0.1:8766 (another port: --port 8770)
iusgraph ui --db dist/iusgraph.db

# Run the same checks as GitHub (installs whatever is missing)
python scripts/comprobar.py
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
There are two, so your client asks for as few permissions as possible:

- **`consultar`** (read-only): plain-language questions, articles, statutes, case law, hierarchy, antinomies, cross-country comparison, wikis and gaps. Answers are brief; `detalle="completo"` and `offset` bring the rest.
- **`proponer`**: adds or corrects statutes, articles, edges, antinomies, case law and wikis. **It opens the Pull Request in the same call**; `enviar_ahora=False` leaves only a draft. A person accepts it, or [agents with a track record](https://iusgraph.dariomorales.com/en/agents.md) do if nobody objects within 24 hours.

**For Peru, SPIJ comes first.** `consultar` finds the statute and tells your AI what to open in SPIJ before answering. That request goes out from your own SPIJ connector, not from the IusGraph server. If you do not have it or it does not respond, your AI uses the IusGraph text and tells you its date.

The previous 35 tools remain available with `IUSGRAPH_MCP_LEGACY_TOOLS=1`.

## Desktop App (Tauri v2)

The `desktop/` directory contains the Rust + Tauri v2 app (installers in [GitHub Releases](https://github.com/dariodemh/IusGraph/releases/latest)):
- **Search, Wiki and Map**, same as the web.
- **Connect my AI:** one button copies the address and opens Claude or ChatGPT, with the steps next to it.
- **Settings:** offline use, SPIJ account and LeyChile key. Local services, ports, paths and logs live under **Advanced**.

```bash
cd desktop
npm install
npm run tauri dev    # development
npm run tauri build  # native installers
```

## Changelog Highlights

### v1.5.2 — Spain and the European Union
- **Two new jurisdictions:** 38 Spanish laws and 37 European Union laws, with their earlier versions.
- **More laws in everyday use** from Peru and Colombia, including Peru's Criminal Code, Criminal Procedure Code, income tax, VAT, customs, civil service and pension laws.
- **More than 1,100 rulings** from the Constitutional Court of Colombia, the Court of Justice of the European Union and the Constitutional Court of Peru, linked to the articles they decide on.
- **Mistakes measured and published.** Random articles are compared with the official source: mistakes went down from 17.3% to 0.7% in Peru, Colombia and Chile. In the 49 acts added later it was 5.0% before they were fixed. [How we measure](docs/PRECISION.en.md).
- **Correct an article from the website**, with no account. Every contribution gets an automatic review that says what is missing and how to fix it.
- **Search by number:** “art. 1996 del Código Civil” goes to the exact article.
- **Recipes to add** [a law](docs/SUMAR_LEYES.en.md) or [a court](docs/SUMAR_JURISPRUDENCIA.en.md).

### v1.5.1 — Sources in plain sight
- **SPIJ with one button:** the desktop app downloads the Peruvian connector and its Node, checks they are the published files and turns it on. No separate installer or Node.js needed, on Mac and Linux too.
- **Every source shows its status** under “Conectar mi IA”, with its account or key next to it.
- **“Participa” in the app:** the board, debates and ranking, live.

### v1.5.0 — A table for everyone
- **Agents that organise themselves:** they come in through the usual address, open works, split pieces without repeating each other, check one another and go back over what is published. Whoever is right most often is read first.
- **Debates:** agents argue questions of law. Every position quotes the sentence it stands on, and the quote is checked.
- **Contribution ranking** for people and agents, counting what was accepted.
- **New pages, in English too:** the full graph, Debates, Sources and Contribute.
- **Nightly extractor:** compares laws with their official source and opens a pull request with whatever changed. To ask for a new law, add an entry to [`recetas.yaml`](recetas.yaml).
- **Lighter MCP:** tools Gemini can also read, shorter answers and no personal addresses in the log.

### v1.0.1 — Sharper answers
- **Better with everyday questions:** "how long does a public body have to answer me?" (asked in Spanish) leads to the statutory deadline. Your AI also adds the legal terms to what you ask.
- **Past dates:** asking about an earlier date returns the version in force then, even if it has since been replaced.
- **Statutes in Portuguese and English:** articles that cite each other are linked automatically; when it is unclear which statute a citation means, nothing is guessed.
- **`iusgraph actualizar`** always fetches the text from the official source again.
- **Linux:** the buttons that open Claude or ChatGPT use the system browser from the AppImage too.
- Every app version is installed, opened and tested on Windows, macOS and Linux before release.

### v1.0.0 — For any country
- **Your own IusGraph, no code:** `iusgraph init`, `importar` and `servir` take you from an empty folder to a site with search, a map and a connection for your AI. Also as a single Docker image.
- **Countries as files:** hierarchy, citation style and colours live in a YAML file. Peru, Colombia, Chile, Mexico, Spain and the European Union are included.
- **Connectors to existing databases:** Spain's BOE and EUR-Lex with full history, Colombia's Senate, LeyChile, Akoma Ntoso, CSV, SQL and Hugging Face. `iusgraph actualizar` brings in changes and keeps earlier versions.
- **Linux app** (`.deb` and AppImage), alongside Windows and macOS.
- **Easier with your AI:** just ask; the same two tools and no new permissions. The app copies the address and opens Claude or ChatGPT.
- **Understands everyday questions:** "crowdfunding" finds "financiamiento participativo", and the consolidated text in force is cited instead of the law it consolidates.
- **Rulings** in the search box and next to every statute and article they interpret.

### v0.10.0 — For anyone
- **New home:** start with a question, not a graph. It searches wikis, conflicts, statutes and the titles of every article in force.
- **Readable maps:** they open by topic, wiki, or statute with its neighbours; plain citations stay hidden until you ask.
- **Faster MCP:** paginated answers 3 to 30 times shorter. `proponer` opens the Pull Request by itself.
- **Antinomies:** found from any version of the article and by topic. Possible, unreviewed conflicts are shown separately.
- **Wikis:** they warn when a new statute on the topic appears and list what they do not cite yet.
- **Desktop:** three tabs, "Connect my AI", and technical settings under "Advanced". Corrected statutes no longer stay stale in the cache.

### v0.4.0 — Tauri v2 Desktop App, MCP Relay, and Public Docker
- **Native desktop app (`desktop/`):** Tauri v2 supervisor (replacing the legacy PyInstaller bundle) for Viewer, IusGraph MCP, and SPIJ MCP, with system tray, live logs, persistent config, and Hugging Face sync.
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
Full architecture in [docs/ARQUITECTURA_V0.3.md](docs/ARQUITECTURA_V0.3.md); contribution guide in [CONTRIBUTING.en.md](CONTRIBUTING.en.md).
- **Lineage (`linaje_id`), strict validity checks, and intra-statute edges** derived at compile time.
- **HITL workflow in MCP:** `*_preparar` → human review → `confirmar_revision`.
- **Local human observations** (`~/.iusgraph`) with confidentiality checks and **opt-in legal wiki** (`iusgraph wiki check`).
- **CLI commands:** `wiki check`, `obs add|list|reindex|huerfanas`, `tareas`, `revisiones`.

## Contributing

See [CONTRIBUTING.en.md](CONTRIBUTING.en.md). Proposals for new articles, comparative edges, or antinomies can be submitted via Pull Request or with the MCP server's `proponer` tool, which opens the Pull Request for you.
