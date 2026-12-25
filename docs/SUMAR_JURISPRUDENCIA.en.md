# Add case law

You do not need to know how to code. [Connect IusGraph to your agent](https://iusgraph.dariomorales.com/en/contribute/#conectar), paste this text and replace the judgment in the example with yours.

```text
I want to add to IusGraph judgment C-836 of 2001 of the Constitutional Court of Colombia. First check whether it is already there. Read the whole judgment at www.corteconstitucional.gov.co. Prepare its record with the date, the case number, what it decided in its literal words and the articles it interprets, each with the sentence that names it. Summarise the reasoning in Spanish and leave out the names of private individuals. Keep it as a draft, show me a summary and wait for me to say yes before you send it.
```

This works for any court that publishes the full text. If all you have is the PDF, attach it and say which official page it came from. The [Sources](https://iusgraph.dariomorales.com/en/sources/#tribunales) page has the text for each court.

A judgment helps most when it rules on an article already in IusGraph. Do not bring in confidential ones, or ones that reveal a person's health, family or personal data, even if they are published.

If you get lost at some step, the mistake is in this page: open an [issue](https://github.com/dariodemh/IusGraph/issues/new/choose).

<details>
<summary><b>If you code</b>: bring in judgments with a reader, write a new one or fix it</summary>

To set up your computer and learn how to send a Pull Request, read the [first part of the guide to adding laws](SUMAR_LEYES.en.md#set-up-your-computer).

The readers available:

```bash
python scripts/jurisprudencia.py lista
```

## Bring in judgments

1. Get the published database. It is used to link each judgment to the articles it names. It is about 360 MB and is saved in `dist/`.

   ```bash
   python scripts/pull_from_hf.py --repo-id dariodemh/iusgraph --out-dir dist
   ```

2. Read the judgment. The program downloads it, shows what it understood and checks that every sentence is in the source.

   ```bash
   python scripts/jurisprudencia.py leer co_corte_constitucional C-583-15
   ```

3. Open the official page and compare the date, the case number and the decision.
4. If it is right, create the record. It is saved in `vault/jurisprudencia/`.

   ```bash
   python scripts/jurisprudencia.py leer co_corte_constitucional C-583-15 --escribir
   ```

   The subjects are taken from the laws cited. If the judgment names no law in the database, give them with `--materias materia/administrativo`. The list is in [`vault/materias/`](../vault/materias/).
5. Run `iusgraph validate` and send the Pull Request.

If you already saved the page, there is no need to request it again. With `--pagina` the program reads the file, with the same checks. Give one file per number, in the same order:

```bash
python scripts/jurisprudencia.py leer pe_tribunal_constitucional 2008/00005-2007-AI.html --pagina guardada.html
```

The file must be the official page exactly as the site delivers it, because the record carries its address.

The record says which article the decision names and with what sentence. It does not say which wording of the article was interpreted. A person who has read the judgment adds that later.

## Write the reader for a court

A reader is a file in `src/iusgraph/conectores/jurisprudencia/`. It says which pages to download and takes four pieces of data from them: date, case number, topics and decision. IusGraph does the rest: download with pauses, keep copies, check, link articles and write the record.

### 1. Choose the source

The court's official site will do if it meets all of this:

- It shows the full text of each judgment at a fixed address.
- It allows a program to read those pages. Check its `robots.txt` and its terms of use, and keep the link. If `robots.txt` asks for `Crawl-delay: 30`, write `pausa = 30.0` in your reader. Without that value the pause is one second.
- It answers without a user name, a key or a captcha. If it blocks programs, respect that and look for another official source. Do not use an internal service of the page to get around it.

Many courts publish only scanned PDFs. Those cannot be read yet.

### 2. Write the file

The name is the country and the court: `pe_tribunal_constitucional.py`. The quickest way is to copy [`co_corte_constitucional.py`](../src/iusgraph/conectores/jurisprudencia/co_corte_constitucional.py), which reads web pages, or [`ue_tribunal_justicia.py`](../src/iusgraph/conectores/jurisprudencia/ue_tribunal_justicia.py), which reads XML. This is the minimum:

```python
from . import LectorJurisprudencia, Pagina, Resolucion, fecha_en, parrafos_html


class TribunalEjemplo(LectorJurisprudencia):
    nombre = "xx_tribunal_ejemplo"          # same as the file name
    pais = "xx"
    organo = "Tribunal de Ejemplo"
    codigo = "tribunal-ejemplo"             # goes into the record identifier
    dominios = ("www.tribunal.gob.xx",)     # the only sites it downloads from
    condiciones = "https://www.tribunal.gob.xx/robots.txt"
    ejemplo = "123-2024"

    def direcciones(self, numero):
        return {"sentencia.htm": Pagina(f"https://www.tribunal.gob.xx/sentencias/{numero}.html")}

    def leer(self, numero, copias):
        lineas = parrafos_html(copias["sentencia.htm"])
        inicio = lineas.index("HA RESUELTO") + 1
        fin = lineas.index("Publíquese y notifíquese.")
        return Resolucion(titulo=f"Sentencia {numero}, Tribunal de Ejemplo", expediente=numero,
                          fecha=next(f for x in lineas if (f := fecha_en(x))), decision=lineas[inicio:fin])
```

Rules:

- The reader receives pages already downloaded. It does not open files or connect to the internet, and it may only import text-reading modules.
- `decision` is the literal paragraphs of the part that decides. Do not summarise or correct.
- `temas` holds the descriptors the court assigns. If there are none, leave it empty.
- If something is not found, raise an error that says what was missing. Do not return an approximate value. Do the same if the page contradicts itself, for example if it shows two different dates.
- If the address includes something that cannot be worked out from the number, such as the year of publication, include it in the number and write `identificador()` so the record has a clean name. [`pe_tribunal_constitucional.py`](../src/iusgraph/conectores/jurisprudencia/pe_tribunal_constitucional.py) is an example.
- The page may include what other judgments decided and what separate opinions propose. The decision is only that of this judgment. Also, in the Constitutional Court of Peru the votes may give a result different from the “Ha resuelto” of the lead opinion. The votes prevail.
- The program checks that what was read is on the page. It does not know whether it is correct. You have to check that the date is that of the decision and that the case number is its own.
- If the site shows a normal page when the judgment does not exist, detect it and raise `FuenteNoDisponible`.

While you write, test with `python scripts/jurisprudencia.py leer <lector> <número>`.

### 3. Save three sample judgments

Pick a recent one, an old one and one with several points in the decision.

```bash
python scripts/jurisprudencia.py muestra <lector> <número> <número> <número>
```

This creates one folder per judgment in `tests/muestras/jurisprudencia/`, with the page and an empty `esperado.yaml`. Fill it in by hand with the official page open. If you use an agent, ask one that has not seen the reader.

### 4. Check and send

```bash
pytest -q tests/test_lectores_jurisprudencia.py
```

Then read twenty judgments from different years with `--breve`, which shows one line for each. You can write several numbers in a row: `python scripts/jurisprudencia.py leer <lector> <número> <número> … --breve`. With a 30-second pause they take ten minutes. Fix the ones that fail and say in the Pull Request how many were read correctly and which were not.

To see before sending what the automatic review will say, copy your new files to a folder with the same paths and run `python -m iusgraph.revisar_aporte --db dist/iusgraph.db --archivos <carpeta>`.

The Pull Request carries the reader, the samples and, if you like, the first records. In a few minutes an automatic comment arrives with what is missing. A person reads the code before accepting it.

## Fix a reader

1. Reproduce the error with `python scripts/jurisprudencia.py leer <lector> <número>`.
2. Save that judgment as a sample and fill in its `esperado.yaml`. The test must fail.
3. Fix the reader until all the samples pass, including the earlier ones.

</details>
