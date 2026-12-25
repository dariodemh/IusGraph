# Add a law or a country

You do not need to know how to code. Paste one of these texts into your agent and replace the law in the example with yours.

## From a chat

This works for laws of Peru, Colombia, Chile and Spain. First [connect IusGraph to your agent](https://iusgraph.dariomorales.com/en/contribute/#conectar). You only do this once. For Peru, also connect [SPIJ](https://iusgraph.dariomorales.com/en/contribute/#spij). For Chile, use your [LeyChile key](https://iusgraph.dariomorales.com/en/contribute/#leychile).

```text
I want to add to IusGraph Spanish Law 50/1980 on insurance contracts. First check whether it is already there. If it is missing, find it at the BOE and check that it is still in force. Prepare the proposal to bring it in full from that source, without copying the articles. Tell me the day it took effect and the sentence that says so. Keep it as a draft, show me a summary and wait for me to say yes before you send it.
```

The [Sources](https://iusgraph.dariomorales.com/en/sources/) page has the text for each country. It also has the ones for Mexico and the Andean Community, where the agent copies the articles.

## With an agent on your computer

You need this for the European Union, which cannot be added from a chat yet. Any agent that works with files will do, such as Claude Code or Codex.

1. Install the Claude app on your computer, open it and go to “Code”.
2. Choose an empty folder.
3. Paste the text. The agent installs whatever is missing and asks your permission each time.
4. To send the contribution you need a free [GitHub](https://github.com/signup) account.

```text
I want to add to IusGraph Regulation (EC) No 864/2007, Rome II. Follow this guide: https://github.com/dariodemh/IusGraph/blob/main/docs/SUMAR_LEYES.en.md. I cannot code: do the steps yourself and explain in one sentence each permission you ask for. Compare three articles with EUR-Lex and tell me what you saw. Leave the contribution ready and wait for me to say yes before you send it.
```

## A country that is not there yet

Your agent finds out whether the official source will do and writes a report. Paste it into [this form](https://github.com/dariodemh/IusGraph/issues/new?template=fuente_de_un_pais.yml).

```text
I want IusGraph to have the laws of Bolivia. Find out which official site publishes them and try it with three: a short one, a code and one with many amendments. Write a one-page report that answers, with links and literal sentences: who runs the site; whether the text includes the amendments; whether it says when each change took effect; what format it is in; whether its terms and its robots.txt allow a program to read it; and whether it asks for a key or a captcha. If you cannot check something, say so. Do not send anything: give me the report ready to copy.
```

If you get lost at some step, the mistake is in this page: open an [issue](https://github.com/dariodemh/IusGraph/issues/new/choose).

<details>
<summary><b>If you code</b> (and for the agent working on your computer)</summary>

## Set up your computer

You need Git and Python 3.11 or later.

```bash
git clone https://github.com/dariodemh/IusGraph && cd IusGraph      # if you fork, clone your own copy
git switch -c mi-ley                                                 # one branch per law
python -m venv .venv
source .venv/bin/activate      # Windows, PowerShell: .\.venv\Scripts\Activate.ps1 · Git Bash: source .venv/Scripts/activate
pip install -e ".[dev,mcp,hf]"
```

On Windows, if accented letters look wrong in the terminal, first type `export PYTHONUTF8=1` in Git Bash or `$env:PYTHONUTF8 = 1` in PowerShell.

To send your change you need a GitHub account. The **Fork** button on the project page creates your copy. Push your branch there and open the Pull Request against `main`. With [GitHub CLI](https://cli.github.com), `gh pr create` does all three steps.

## Add a law of Spain or the European Union

1. Find the identifier of the law.
   - **Spain:** open the consolidated text at [boe.es](https://www.boe.es/buscar/legislacion.php). The address ends with the identifier: `…/act.php?id=BOE-A-2003-20977`.
   - **European Union:** open the act on [EUR-Lex](https://eur-lex.europa.eu/homepage.html?locale=en). The identifier is the CELEX number of the original act, which starts with 3: `32016R0679`.
2. Choose its subjects (“materias”). The list is in [`vault/materias/`](../vault/materias/). Each file shows its `id`. If one is missing:
   - copy a file from that folder and change all of its content: `id`, `nombre`, `padre_id`, keywords, the title and the description;
   - add its English name in [`traducciones/en/textos.yaml`](../traducciones/en/textos.yaml), next to the other subjects.
3. Run one command:

   ```bash
   python scripts/agregar_norma.py BOE-A-2003-20977 --materias materia/administrativo
   python scripts/agregar_norma.py 32016R0679 --materias materia/datos-personales
   ```

   It downloads the law, splits out each article with all its wordings and dates, and checks the result. If something does not add up, it stops and says what. If it cannot tell from when the law applies, find the sentence in the text itself and run the command again with `--rige 2009-01-11 --cita "the literal sentence"`.
4. Open three articles in `corpus_full/vault/normas/<la-ley>/` and compare them with the official page: one never amended, one amended and one repealed. The program suggests which. Look at the full text, `vigente_desde` and `estado`. If the law has no fully repealed articles, pick one with a repealed paragraph. If it was never amended, compare any three articles.
5. The program may say some articles are **por cotejar** (to be checked). This means the source does not show for certain since when they apply. They are published with that notice. Look at them on the official page and say in the Pull Request what you saw. If you find the sentence that gives the date, copy it.
6. Run the tests with `pytest -q`.
7. Send the Pull Request with these files:
   - `fuentes/espana.yaml` or `fuentes/union_europea.yaml`;
   - `vault/normas/<la-ley>/norma.md`;
   - if you created a subject, its file in `vault/materias/` and `traducciones/en/textos.yaml`.

   Do not include the articles. They are generated again from the source when publishing. Say in the description which three articles you compared.

`--nombre "Ley General Tributaria (España)"` changes the name that is shown. `--id es/ley/58-2003` is only needed if the program asks for it.

Colombia and Chile use `fuentes/colombia.yaml` and `fuentes/chile.yaml`. The comments in each file explain its fields, and `python scripts/regenerar_externas.py --pais chile --descargar cl-ley-19799` downloads and writes one law. For Peru the text comes from SPIJ.

## Add a country

### 1. Choose the source

You need an official source that meets all of this:

- It publishes the consolidated text and allows reuse. Keep the link to its terms.
- It says when each wording took effect, or which law changed it and on what date.
- A program can read it: an API, XML or well-ordered pages. Check its `robots.txt` and its terms of use.
- It answers without a personal key. If it asks for one, others cannot repeat your work. Do not replace it with an internal service of the page. If the site requires a key, respect that and look for another official source.

Try three laws before writing code: a short one, a long code and one with many amendments.

### 2. Write the country file

Copy [`es.yaml`](../src/iusgraph/paises/es.yaml), or [`ue.yaml`](../src/iusgraph/paises/ue.yaml) for a community of countries, and follow the [country file guide](PAISES.md) (in Spanish). The most important parts are `tipos_dispositivo` (which kinds of law exist and their rank) and `citas` (how they cite each other).

### 3. Read the source

- The reader goes in `src/iusgraph/conectores/`. There are two examples: [`boe.py`](../src/iusgraph/conectores/boe.py), for a source that already gives the date of each wording, and [`eurlex.py`](../src/iusgraph/conectores/eurlex.py), for one that publishes whole versions that have to be compared.
- In [`regenerar.py`](../src/iusgraph/regenerar.py), add the country to `ARCHIVOS` and write its `leer_…` function. It returns a list with one item per wording: `slug`, `numero`, `titulo`, `texto`, `desde`, `vigente_hasta`, `estado`, `requiere_cotejo` and `nota_vigencia`.
- Create `fuentes/<pais>.yaml` with the official identifier of each law.

Rules that do not change:

- The text goes in complete and literal. Notes by the official editor are not part of the law.
- The download date is not the date a text took effect. If the source does not say since when an article applies, set `requiere_cotejo: true` and explain why in `nota_vigencia`.
- If the reader finds something it does not understand, it stops. It does not guess.

### 4. Check it without your reader

- Count: are all the articles there, from first to last, including the `bis` ones?
- Look for notes mixed into the text, headings stuck to the text and one-line articles.
- Write tests with a small piece of the source, like [`test_fuentes_espana.py`](../tests/test_fuentes_espana.py).
- `iusgraph validate` must give no errors.
- Measure accuracy with a random sample: [how we measure mistakes](PRECISION.en.md).

### 5. Where to start

The Constitution and the Civil Code. After that, the most cited laws: `iusgraph tareas` lists them.

</details>
