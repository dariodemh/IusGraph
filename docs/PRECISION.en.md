# How we measure mistakes

[Español](PRECISION.md)

From time to time we draw articles at random from the published database and compare them with the official source. The comparison is made by an agent that did not use our reader and does not know what was corrected. The rules are here so that anyone can repeat the measurement and get the same result.

## Results

| Date | Sample | Articles with a mistake | Percentage | 95% interval |
|---|---|---:|---:|---|
| 2026-12-24 | First, before any correction | 51 of 295 | 17.3% | 13.4 to 22.0% |
| 2026-12-24 | Second | 7 of 299 | 2.3% | 1.1 to 4.8% |
| 2026-12-24 | Third | 7 of 300 | 2.3% | 1.1 to 4.7% |
| 2026-12-24 | Fourth | 10 of 300 | 3.3% | 1.8 to 6.0% |
| 2026-12-24 | Fifth | 6 of 300 | 2.0% | 0.9 to 4.3% |
| 2026-12-24 | Sixth | 5 of 300 | 1.7% | 0.7 to 3.8% |
| 2026-12-24 | Spain, first | 2 of 133 | 1.5% | 0.4 to 5.3% |
| 2026-12-24 | European Union, first | 2 of 97 | 2.1% | 0.6 to 7.2% |
| 2026-12-24 | Seventh (Peru, Colombia and Chile) | 2 of 291 | 0.7% | 0.2 to 2.5% |
| 2026-12-25 | 49 new acts from Peru, Colombia and Spain, before fixes | 14 of 279 | 5.0% | 3.0 to 8.2% |
| 2026-12-25 | Peru, with 33 new acts and newly corrected dates, before fixes | 19 of 300 | 6.3% | 4.1 to 9.7% |

Each sample is different and is drawn at random from Peru, Colombia and Chile. Spain and the European Union were measured separately when they were added. After each measurement we correct the mistakes found, and every other article with the same problem.

In the fifth sample we planted 15 mistakes to see whether the agents would find them, and they found all 15. In the seventh we planted 9 and they found 8: they missed one changed date. The goal is to stay below 1%.

The seventh is the first one below the goal. With two mistakes in 291 articles, the real figure could be as high as 2.5%, so we keep measuring. The two mistakes were a Colombian paragraph that the Constitutional Court had struck down with a deadline that had already passed, and an editor's note left at the end of a Peruvian article. We looked for both across the whole database: the first problem appeared in 4 articles and the second in 26.

In Spain, the two mistakes were repealed articles shown as being in force. There were 70 like that. All were corrected, and a test now prevents it in every country. The sample of 25 December was drawn only from the 49 acts that had just been added. The most frequent errors were editor's notes mixed with the text (7) and dates of entry into force (4). We fixed the cases found and those with the same cause, but no new sample has been measured since. The agents found all 12 errors planted on purpose. Another 9 articles could not be checked and are not counted.

The latest sample was drawn only from Peru, from the database as prepared and before publishing it. It has three groups and does not represent the whole database evenly:

| Group | Articles with a mistake | Percentage | 95% interval |
|---|---:|---:|---|
| All Peruvian articles (17,545) | 7 of 177 | 4.0% | 1.9 to 7.9% |
| 33 new acts | 8 of 91 | 8.8% | 4.5 to 16.4% |
| Articles whose date had been corrected | 4 of 32 | 12.5% | 5.0 to 28.1% |

The most frequent mistakes were editor's notes mixed with the text (9), missing or extra text (7), wrong headings (6) and dates (6). One article can have several. The agents found 11 of the 12 planted mistakes. A second agent reviewed the flagged articles blind, and a third decided the two cases where they disagreed. The 19 mistakes, and the articles with the same cause, were corrected before publishing. No new sample has been measured since that correction.

In the European Union, both mistakes were a line, «—————», that the source uses to mark deleted text and that appeared as part of the article. It was removed from all its laws.

## Repeat the measurement

```bash
python scripts/medir_precision.py muestra --semilla 20261224 --por-pais 100 --salida medicion
python scripts/fuente_a_texto.py official-page.html -o fuente.txt
python scripts/medir_precision.py cotejar medicion 17 fuente.txt 120 164
python scripts/medir_precision.py resultado medicion
```

The seed (`--semilla`) fixes the sample: the same database and the same seed give the same articles. `fuente_a_texto.py` only removes the tags of the page. It does not separate articles or notes.

## What each agent checks

For each article in the sample, the agent checks the version in force today, which is the one people find.

1. Find the article in the text of the source and write down the lines it takes up, with its notes.
2. Run `cotejar` with those lines. It shows between `[- -]` what is in the source and not in the database, and between `[+ +]` the opposite.
3. Decide whether the difference is a mistake, using the table.

| It is a mistake (`tipos`) | Example |
|---|---|
| `texto` | A word of the article in force today is missing, extra or changed. |
| `nota_mezclada` | An editor's note, a cross-reference, the title of the next section or a signature appears as text of the law. |
| `estado` | It is shown as in force and it is repealed or struck down, or the other way round. |
| `fecha` | The date from which this version applies is not the one the source gives. |
| `version` | It shows an earlier text, or one that does not apply yet. |
| `numero` | The number or the title does not belong to that article. |

It is not a mistake:

- A difference in capitals, accents, quotation marks, punctuation, line breaks or the way a number is written.
- Leaving out the editor's note, as long as the text and the status are the ones that result from it.
- A typo that is already in the source.
- A date that the source does not allow anyone to know.

When a record carries `requiere_cotejo: true`, the database already warns that something has not been checked. If the only doubt is the date in that warning, the verdict is `correcto` with `declarado: true`. If the text or the status is wrong, it is an `error` even with the warning.

## How it is recorded

A JSON list in `veredictos/`, with one object per article. The [Spanish page](PRECISION.md#cómo-se-anota) has an example. `veredicto` is `correcto`, `error` or `sin_fuente` (the source was not available). Every mistake carries a literal phrase from the source, and the program checks that the phrase is in the file.

A second agent, who does not see the first opinion, reviews the mistakes reported. If they disagree, a third one decides.

## What the result means

With 300 articles, a result of 1% means that the real figure is almost certainly between 0.3% and 2.9%. That is why we always publish the percentage with its interval.
