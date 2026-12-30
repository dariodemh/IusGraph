# Connect a database you already have

Use this to build your own collection from laws you already have in a table, or that an official site publishes. You need an agent that works with files on your computer, such as Claude Code or Codex.

1. Install the Claude app, open it and go to “Code”.
2. Choose the folder where your table is.
3. Paste this text. The agent installs whatever is missing and asks your permission each time.

```text
I have a table with laws in this folder and I want to search it with IusGraph. Follow this guide: https://github.com/dariodemh/IusGraph/blob/main/docs/CONECTORES.en.md. I cannot code: do the steps yourself and explain in one sentence each permission you ask for. Look at the columns in the table and ask me about anything that is not clear. Work on a copy, without changing my file. When you finish, compare three articles with the table, tell me how many laws went in and open the collection in my browser. Do not publish or send anything.
```

You do not need this page to add a law to IusGraph: use [Add a law](SUMAR_LEYES.en.md). To bring in the laws of a new country, start with [its source](SUMAR_LEYES.en.md#a-country-that-is-not-there-yet).

Check the licence and terms of use of the source before publishing its texts.

<details>
<summary><b>If you code</b> (and for the agent working on your computer)</summary>

A connector brings laws from a source and puts them in `vault/`, always in the same format. To create the collection, install the program and see it in the browser, start with [Set up your own](MONTAR_EL_TUYO.md) (in Spanish).

| Connector | What it reads | Version history |
|---|---|---|
| `boe_es` | Spain, consolidated legislation from the BOE | Complete |
| `senado_co` | Colombia, Senate Secretariat | Current text |
| `bcn_cl` | Chile, LeyChile. Asks for a free personal key from the BCN in the variable `IUSGRAPH_BCN_API_KEY` | Current text |
| `akoma_ntoso` | Akoma Ntoso (OASIS) files or links, such as those from legislation.gov.uk | If the file has dates |
| `tabla` | CSV, TSV, JSON, JSONL, Parquet, SQLite or any SQL database | If there are validity date columns |
| `huggingface` | A public Hugging Face dataset | If there are validity date columns |

```bash
iusgraph conectores
iusgraph importar bcn_cl -o tipo=ley -o numero=20009
iusgraph importar boe_es --buscar -o nombre="protección de datos"     # search only
iusgraph actualizar                                                   # fetches changes to everything imported
```

On update, an article that changed keeps its earlier text with the date it stopped applying.

## Every night, unattended

```bash
iusgraph nocturno --db dist/iusgraph.db --informe informe.md
```

It compares the published laws with their official source, keeps the earlier version of whatever changed and brings in the ones requested in `recetas.yaml`. On GitHub it is run by `.github/workflows/nocturno.yml`, which opens a pull request. With `--minutos` it stops in time and starts with other laws the next night. The repository must allow GitHub Actions to create pull requests. Laws of Chile need the `IUSGRAPH_BCN_API_KEY` secret. SPIJ laws are left out because they can only be queried from your own computer.

## A table: CSV, JSON or SQL

Write a mapping that says which column is which:

```yaml
# mapeo.yaml
origen: leyes.csv            # the path is relative to this file
pais: bo
formato_fecha: "%d/%m/%Y"    # if dates are not like 2024-12-31
separador: ";"
fijos:
  tipo: Ley                  # same for every row
columnas:
  numero: num_ley
  titulo: nombre
  fecha_publicacion: fecha
  texto: contenido
```

```bash
iusgraph importar tabla -o mapeo=mapeo.yaml --materias materia/general
```

**Fields:** `norma_id`, `tipo`, `numero`, `titulo`, `fecha_publicacion`, `emisor`, `url`, `materias`, `articulo`, `epigrafe`, `texto`, `vigente_desde`, `vigente_hasta`, `estado`. Required: `texto` and at least one that identifies the law (`norma_id`, `numero` or `titulo`).

- **One row per law:** do not give `articulo`. The text is split automatically at the "Artículo 1.-" labels.
- **One row per article:** give `articulo`.
- **Several versions:** one row per version, with `vigente_desde` and `vigente_hasta` (the last day it applied).

### From a SQL database

```yaml
origen: ${NORMAS_DB}         # postgresql+psycopg://user:password@server/database
consulta: SELECT numero, titulo, articulo, texto, desde, hasta FROM normas
pais: bo
fijos: {tipo: Ley}
columnas: {numero: numero, titulo: titulo, articulo: articulo, texto: texto, vigente_desde: desde, vigente_hasta: hasta}
```

Keep the connection in an environment variable, so the password is not written down. Use a read-only user. The Docker image includes the PostgreSQL and MySQL drivers. With pip, install `iusgraph[sql]` and the driver for your database. A SQLite file needs nothing else.

### From Hugging Face

```yaml
dataset: usuario/leyes
config: default
split: train
pais: bo
columnas: {norma_id: id_norma, articulo: numero, texto: contenido}
```

```bash
iusgraph importar huggingface -o mapeo=mapeo.yaml -o limite=500
```

For a private dataset, set `HF_TOKEN`.

## Akoma Ntoso

```bash
iusgraph importar akoma_ntoso -o origen=ley.xml -o norma_id=bo/ley/100-2020
iusgraph compile
iusgraph exportar-akn bo/ley/100-2020 --out ley.akn.xml
```

Use `exportar-akn` to take your laws to another system.

## Write a connector

A class with `nombre` and `obtener()`, which returns `NormaFuente`:

```python
from iusgraph.conectores import ArticuloFuente, Conector, NormaFuente
from iusgraph.conectores.base import descargar, leer_xml


class GacetaBolivia(Conector):
    nombre = "gaceta_bo"
    descripcion = "Bolivia: Gaceta Oficial"
    opciones = {"numero": "número de la ley"}
    oficial = True   # only if it queries a fixed, official address

    def obtener(self, numero, **_):
        raiz = leer_xml(descargar(f"https://gaceta.example.org/leyes/{int(numero)}.xml"))
        yield NormaFuente(
            jurisdiccion="bo", tipo="Ley", numero=str(numero), norma_id=f"bo/ley/{int(numero)}",
            titulo=raiz.findtext("titulo"), fecha_publicacion=raiz.findtext("fecha"),
            articulos=[ArticuloFuente(numero=a.get("n"), texto=a.text) for a in raiz.iter("articulo")],
        )
```

Publish it as a package and it shows up on its own:

```toml
[project.entry-points."iusgraph.conectores"]
gaceta_bo = "mi_paquete:GacetaBolivia"
```

- Use `descargar` and `leer_xml`: they set size limits and reject dangerous XML.
- Set `oficial = True` only if the person asking cannot choose the address being queried. Those connectors are available to the AI through `consultar`. The others only work from the command line.
- If the source provides earlier versions, return all of them and set `con_historial=True`.

</details>
