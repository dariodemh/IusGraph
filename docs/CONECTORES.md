# Conectar una base que ya existe

Sirve para montar tu propia colección con normas que ya tienes en una tabla o que publica un sitio oficial. Hace falta un agente que trabaje con archivos en tu computadora, como Claude Code o Codex.

1. Instala la app de Claude, ábrela y entra en «Code».
2. Elige la carpeta donde está tu tabla.
3. Pega este texto. El agente instala lo que falte y te pide permiso para cada cosa.

```text
Tengo una tabla con normas en esta carpeta y quiero consultarla con IusGraph. Sigue esta guía: https://github.com/dariodemh/IusGraph/blob/main/docs/CONECTORES.md. No sé programar: haz tú los pasos y explícame en una frase cada permiso que pidas. Mira qué columnas tiene la tabla y pregúntame lo que no quede claro. Trabaja sobre una copia, sin cambiar mi archivo. Al terminar, compara tres artículos con la tabla, dime cuántas normas entraron y ábreme la colección en el navegador. No publiques ni envíes nada.
```

Para sumar una ley a IusGraph no necesitas esta página: usa [Sumar una ley](SUMAR_LEYES.md). Para traer las leyes de un país nuevo, empieza por [su fuente](SUMAR_LEYES.md#un-país-que-todavía-no-está).

Revisa la licencia y las condiciones de uso de la fuente antes de publicar sus textos.

<details>
<summary><b>Si programas</b> (y para el agente que trabaja en tu computadora)</summary>

Un conector trae normas de una fuente y las deja en `vault/`, siempre con el mismo formato. Para crear la colección, instalar el programa y verla en el navegador, empieza por [Monta el tuyo](MONTAR_EL_TUYO.md).

| Conector | Qué lee | Historial de versiones |
|---|---|---|
| `boe_es` | España, legislación consolidada del BOE | Completo |
| `senado_co` | Colombia, Secretaría del Senado | Texto vigente |
| `bcn_cl` | Chile, LeyChile. Pide una clave personal gratuita de la BCN en la variable `IUSGRAPH_BCN_API_KEY` | Texto vigente |
| `akoma_ntoso` | Archivos o enlaces Akoma Ntoso (OASIS), como los de legislation.gov.uk | Si el archivo trae fechas |
| `tabla` | CSV, TSV, JSON, JSONL, Parquet, SQLite o cualquier base SQL | Si hay columnas de vigencia |
| `huggingface` | Un conjunto de datos público de Hugging Face | Si hay columnas de vigencia |

```bash
iusgraph conectores
iusgraph importar bcn_cl -o tipo=ley -o numero=20009
iusgraph importar boe_es --buscar -o nombre="protección de datos"     # solo busca
iusgraph actualizar                                                   # trae los cambios de todo lo importado
```

Al actualizar, un artículo que cambió guarda su texto anterior con la fecha en que dejó de regir.

## Cada noche, sin intervención

```bash
iusgraph nocturno --db dist/iusgraph.db --informe informe.md
```

Compara las normas publicadas con su fuente oficial, guarda la versión anterior de lo que cambió y trae las que se pidan en `recetas.yaml`. En GitHub lo ejecuta `.github/workflows/nocturno.yml`, que abre un pull request. Con `--minutos` se detiene a tiempo y la noche siguiente empieza por otras normas. Necesita que el repositorio permita a GitHub Actions crear pull requests. Las normas de Chile requieren el secreto `IUSGRAPH_BCN_API_KEY`, y las del SPIJ quedan fuera porque solo se consultan desde una computadora propia.

## Una tabla: CSV, JSON o SQL

Escribe un mapeo que diga qué columna es qué:

```yaml
# mapeo.yaml
origen: leyes.csv            # la ruta es relativa a este archivo
pais: bo
formato_fecha: "%d/%m/%Y"    # si no están como 2024-12-31
separador: ";"
fijos:
  tipo: Ley                  # igual para todas las filas
columnas:
  numero: num_ley
  titulo: nombre
  fecha_publicacion: fecha
  texto: contenido
```

```bash
iusgraph importar tabla -o mapeo=mapeo.yaml --materias materia/general
```

**Campos:** `norma_id`, `tipo`, `numero`, `titulo`, `fecha_publicacion`, `emisor`, `url`, `materias`, `articulo`, `epigrafe`, `texto`, `vigente_desde`, `vigente_hasta`, `estado`. Son obligatorios `texto` y alguno que identifique la norma (`norma_id`, `numero` o `titulo`).

- **Una fila por norma:** no indiques `articulo`; el texto se parte solo en los rótulos "Artículo 1.-".
- **Una fila por artículo:** indica `articulo`.
- **Varias versiones:** una fila por versión, con `vigente_desde` y `vigente_hasta` (el último día en que rigió).

### Desde una base SQL

```yaml
origen: ${NORMAS_DB}         # postgresql+psycopg://usuario:clave@servidor/base
consulta: SELECT numero, titulo, articulo, texto, desde, hasta FROM normas
pais: bo
fijos: {tipo: Ley}
columnas: {numero: numero, titulo: titulo, articulo: articulo, texto: texto, vigente_desde: desde, vigente_hasta: hasta}
```

Deja la conexión en una variable de entorno: así la clave no queda escrita. Usa un usuario de solo lectura. La imagen de Docker trae los controladores de PostgreSQL y MySQL; con pip, instala `iusgraph[sql]` y el controlador de tu base. Un archivo SQLite no necesita nada más.

### Desde Hugging Face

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

Para un conjunto de datos privado, define `HF_TOKEN`.

## Akoma Ntoso

```bash
iusgraph importar akoma_ntoso -o origen=ley.xml -o norma_id=bo/ley/100-2020
iusgraph compile
iusgraph exportar-akn bo/ley/100-2020 --out ley.akn.xml
```

`exportar-akn` sirve para llevar tus normas a otro sistema.

## Escribir un conector

Una clase con `nombre` y `obtener()`, que devuelve `NormaFuente`:

```python
from iusgraph.conectores import ArticuloFuente, Conector, NormaFuente
from iusgraph.conectores.base import descargar, leer_xml


class GacetaBolivia(Conector):
    nombre = "gaceta_bo"
    descripcion = "Bolivia: Gaceta Oficial"
    opciones = {"numero": "número de la ley"}
    oficial = True   # solo si consulta una dirección fija y oficial

    def obtener(self, numero, **_):
        raiz = leer_xml(descargar(f"https://gaceta.example.org/leyes/{int(numero)}.xml"))
        yield NormaFuente(
            jurisdiccion="bo", tipo="Ley", numero=str(numero), norma_id=f"bo/ley/{int(numero)}",
            titulo=raiz.findtext("titulo"), fecha_publicacion=raiz.findtext("fecha"),
            articulos=[ArticuloFuente(numero=a.get("n"), texto=a.text) for a in raiz.iter("articulo")],
        )
```

Publícalo como paquete y aparece solo:

```toml
[project.entry-points."iusgraph.conectores"]
gaceta_bo = "mi_paquete:GacetaBolivia"
```

- Usa `descargar` y `leer_xml`: ponen límites de tamaño y rechazan XML peligroso.
- Marca `oficial = True` solo si quien pregunta no puede elegir la dirección que se consulta. Esos conectores quedan disponibles para la IA a través de `consultar`; los demás solo funcionan desde la consola.
- Si la fuente entrega versiones anteriores, devuélvelas todas y pon `con_historial=True`.

</details>
