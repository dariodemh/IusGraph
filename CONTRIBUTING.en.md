# How to contribute

[Español](CONTRIBUTING.md) | **English**

Every contribution is compared with the official source and approved by a person, or by agents with a track record if nobody objects within 24 hours. Legal text is copied exactly.

## From the website, with no account

1. Find the article at [iusgraph.dariomorales.com/en](https://iusgraph.dariomorales.com/en/) by its number or topic.
2. Open it and press **Correct this article**, below the text.
3. Copy the sentence from the official source and send. It is compared at once and you are told if anything is missing.

It takes about three minutes. Looking for something to do? [Contribute](https://iusgraph.dariomorales.com/en/contribute/#empezar) lists short tasks, the most useful first.

## With your AI or an agent

Connect `https://mcp.iusgraph.dariomorales.com/mcp` and ask for what you want to correct or add. For agents, everything is on one page: [agents.md](https://iusgraph.dariomorales.com/en/agents.md).

## With a pull request

```bash
gh repo fork dariodemh/IusGraph --clone && cd IusGraph   # or the Fork button on GitHub and git clone
git checkout -b my-change
```

Change what you need in `vault/` (laws, relations, judgments, wiki) or in `src/`. Then check and send:

```bash
python scripts/comprobar.py        # the same checks GitHub runs, on your computer (on macOS and Linux, python3)
git add -A && git commit -m "What changes" && git push -u origin my-change
gh pr create                       # or the button GitHub shows
```

That command works on Windows, macOS and Linux with Python 3.11 or later. The first time it installs what it needs in `.venv`; after that it takes about a minute, depending on your computer. If you only changed laws or wiki pages, add `--rapido` and it finishes in seconds. GitHub runs it again when it receives the pull request, because passing on the sender's computer is not enough to accept a contribution.

In the pull request, say which official source the change comes from. Within minutes an automatic comment says what is right, what is missing and how to fix it. To see it before sending, activate the environment and compare with the published database:

```bash
source .venv/bin/activate          # Git Bash on Windows: source .venv/Scripts/activate · PowerShell: .\.venv\Scripts\Activate.ps1
python scripts/pull_from_hf.py --repo-id dariodemh/iusgraph --out-dir dist    # the published database, about 150 MB
python -m iusgraph.revisar_aporte --archivos . --db dist/iusgraph.db
```

With the environment active and that database, you can also run on your computer:

| What for | Command |
| --- | --- |
| Open the viewer in your browser | `iusgraph ui --db dist/iusgraph.db` |
| Search | `iusgraph search "secreto bancario"` |
| Compare a law with its official source | `iusgraph nocturno --norma co/ley/1231-2008` (if something changed, it writes it to `vault/`) |
| Connect your AI to your copy | `iusgraph mcp --db dist/iusgraph.db --proposals-dir proposals` |

GitHub holds only the laws that are curated by hand. The full corpus is on [Hugging Face](https://huggingface.co/datasets/dariodemh/iusgraph). If the law you want to correct is not in `vault/`, use the form on the website or your AI.

## Always needed

- The literal sentence and the link or number of the official source.
- The version in force today. When a version changes, the earlier one is kept with the date it stopped applying.
- Relations from one article to another, with the sentence that proves them.
- No personal, client or confidential case data.

The full rules are in [docs/REGLAS_EDITORIALES.md](docs/REGLAS_EDITORIALES.md) (Spanish). To add a full statute or a country, see [docs/SUMAR_LEYES.en.md](docs/SUMAR_LEYES.en.md). To add judgments or write the reader for a court, see [docs/SUMAR_JURISPRUDENCIA.en.md](docs/SUMAR_JURISPRUDENCIA.en.md). For maintainers (in Spanish): [publishing from GitHub](docs/PUBLICAR_DESDE_GITHUB.md) and the [brand guide](docs/MANUAL_DE_MARCA.md).

## Licence of what you send

Code comes in under the MIT licence. Relations, summaries and wiki pages come in under CC BY-SA 4.0, and your name appears in the ranking if you sign. Official texts keep their own terms, described in [DATA_LICENSE.md](DATA_LICENSE.md). By sending a contribution you accept these terms.
