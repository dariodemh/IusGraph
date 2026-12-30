# Sumar una ley o un país

No hace falta saber programar. Pega uno de estos textos en tu agente y cambia la ley del ejemplo por la tuya.

## Desde un chat

Sirve para leyes de Perú, Colombia, Chile y España. Antes [conecta IusGraph a tu agente](https://iusgraph.dariomorales.com/es/participa/#conectar), una sola vez. Para el Perú conecta también el [SPIJ](https://iusgraph.dariomorales.com/es/participa/#spij), y para Chile usa tu [clave de LeyChile](https://iusgraph.dariomorales.com/es/participa/#leychile).

```text
Quiero sumar a IusGraph la Ley 50/1980 de España, de Contrato de Seguro. Mira primero si ya está. Si falta, búscala en su fuente oficial y comprueba que siga vigente. Prepara la propuesta para traerla completa desde esa fuente, sin copiar los artículos. Dime desde qué día rige y con qué frase lo sabes. Déjala en borrador, muéstrame un resumen y espera a que te diga que sí para enviarla.
```

La página [Fuentes](https://iusgraph.dariomorales.com/es/fuentes/) tiene el texto de cada país. También el de México y el de la Comunidad Andina, donde el agente copia los artículos.

## Con un agente en tu computadora

Hace falta para la Unión Europea, que todavía no se puede sumar desde un chat. Sirve un agente que trabaje con archivos, como Claude Code o Codex.

1. Instala la app de Claude en tu computadora, ábrela y entra en «Code».
2. Elige una carpeta vacía.
3. Pega el texto. El agente instala lo que falte y te pide permiso para cada cosa.
4. Para enviar el aporte hace falta una cuenta gratuita de [GitHub](https://github.com/signup).

```text
Quiero sumar a IusGraph el Reglamento (CE) 864/2007, Roma II. Sigue esta guía: https://github.com/dariodemh/IusGraph/blob/main/docs/SUMAR_LEYES.md. No sé programar: haz tú los pasos y explícame en una frase cada permiso que pidas. Compara tres artículos con EUR-Lex y cuéntame qué viste. Deja listo el aporte y espera a que te diga que sí para enviarlo.
```

## Un país que todavía no está

Tu agente averigua si la fuente oficial sirve y escribe un informe. Pégalo en [este formulario](https://github.com/dariodemh/IusGraph/issues/new?template=fuente_de_un_pais.yml).

```text
Quiero que IusGraph tenga las leyes de Bolivia. Averigua en qué sitio oficial se publican y pruébalo con tres: una corta, un código y una con muchas reformas. Escribe un informe de una página que responda, con enlaces y frases literales: quién publica el sitio; si el texto trae incorporadas las reformas; si dice desde cuándo rige cada cambio; en qué formato está; si sus condiciones y su robots.txt permiten que lo lea un programa; y si pide clave o captcha. Lo que no puedas comprobar, dilo. No envíes nada: entrégame el informe listo para copiar.
```

Si te pierdes en un paso, el error es de esta página: abre un [issue](https://github.com/dariodemh/IusGraph/issues/new/choose).

<details>
<summary><b>Si programas</b> (y para el agente que trabaja en tu computadora)</summary>

## Preparar la computadora

Necesitas Git y Python 3.11 o posterior.

```bash
git clone https://github.com/dariodemh/IusGraph && cd IusGraph      # si haces un fork, clona el tuyo
git switch -c mi-ley                                                 # una rama por ley
python -m venv .venv
source .venv/bin/activate      # Windows, PowerShell: .\.venv\Scripts\Activate.ps1 · Git Bash: source .venv/Scripts/activate
pip install -e ".[dev,mcp,hf]"
```

En Windows, si los acentos salen mal en la terminal, escribe antes `export PYTHONUTF8=1` en Git Bash o `$env:PYTHONUTF8 = 1` en PowerShell.

Para enviar el cambio necesitas una cuenta de GitHub. Con el botón **Fork** de la página del proyecto creas tu copia, subes ahí tu rama y abres el Pull Request contra `main`. Con [GitHub CLI](https://cli.github.com), `gh pr create` hace los tres pasos.

## Sumar una ley de España o de la Unión Europea

1. Busca el identificador de la norma.
   - **España:** abre el texto consolidado en [boe.es](https://www.boe.es/buscar/legislacion.php). La dirección termina en el identificador: `…/act.php?id=BOE-A-2003-20977`.
   - **Unión Europea:** abre la norma en [EUR-Lex](https://eur-lex.europa.eu/homepage.html?locale=es). El identificador es el número CELEX del acto original, que empieza por 3: `32016R0679`.
2. Elige sus materias. La lista está en [`vault/materias/`](../vault/materias/); cada archivo dice su `id`. Si falta una:
   - copia un archivo de esa carpeta y cambia todo su contenido: `id`, `nombre`, `padre_id`, palabras clave, el título y la descripción;
   - agrega su nombre en inglés en [`traducciones/en/textos.yaml`](../traducciones/en/textos.yaml), junto a las demás materias.
3. Corre un comando:

   ```bash
   python scripts/agregar_norma.py BOE-A-2003-20977 --materias materia/administrativo
   python scripts/agregar_norma.py 32016R0679 --materias materia/datos-personales
   ```

   Baja la norma, separa cada artículo con todas sus redacciones y fechas, y comprueba el resultado. Si algo no cuadra, se detiene y dice qué. Si no reconoce desde cuándo rige la norma, busca la frase en el propio texto y repite el comando con `--rige 2009-01-11 --cita "la frase literal"`.
4. Abre tres artículos de `corpus_full/vault/normas/<la-ley>/` y compáralos con la página oficial: uno sin reformas, uno reformado y uno derogado. El programa sugiere cuáles. Mira el texto completo, `vigente_desde` y `estado`. Si la ley no tiene artículos derogados enteros, elige uno con un párrafo derogado. Si nunca se reformó, compara tres artículos cualesquiera.
5. Si el programa dice que hay artículos **por cotejar**, la fuente no permite saber con certeza desde cuándo rigen. Se publican con ese aviso. Míralos en la página oficial y cuenta en el Pull Request lo que viste; si encuentras la frase que da la fecha, cópiala.
6. Corre las pruebas con `pytest -q`.
7. Envía el Pull Request con estos archivos:
   - `fuentes/espana.yaml` o `fuentes/union_europea.yaml`;
   - `vault/normas/<la-ley>/norma.md`;
   - si creaste una materia, su archivo de `vault/materias/` y `traducciones/en/textos.yaml`.

   Los artículos no van: se vuelven a generar desde la fuente al publicar. Cuenta en la descripción qué tres artículos comparaste.

`--nombre "Ley General Tributaria (España)"` cambia el nombre que se muestra. `--id es/ley/58-2003` hace falta solo si el programa lo pide.

Colombia y Chile usan `fuentes/colombia.yaml` y `fuentes/chile.yaml`. Los comentarios de cada archivo explican sus campos, y `python scripts/regenerar_externas.py --pais chile --descargar cl-ley-19799` baja y escribe una norma. En el Perú el texto sale del SPIJ.

## Sumar un país

### 1. Elige la fuente

Sirve una fuente oficial que cumpla todo esto:

- Publica el texto consolidado y permite reutilizarlo. Guarda el enlace a sus condiciones.
- Dice cuándo empezó a regir cada redacción, o qué ley la cambió y en qué fecha.
- Se puede leer con un programa: una API, XML o páginas ordenadas. Revisa su `robots.txt` y sus términos de uso.
- Responde sin clave personal. Si la pide, los demás no podrán repetir tu trabajo. No la reemplaces por un servicio interno de la página: si el sitio exige clave, se respeta y se busca otra fuente oficial.

Prueba con tres leyes antes de escribir código: una corta, un código largo y una con muchas reformas.

### 2. Escribe la ficha del país

Copia [`es.yaml`](../src/iusgraph/paises/es.yaml), o [`ue.yaml`](../src/iusgraph/paises/ue.yaml) si es una comunidad de países, y sigue la [guía de la ficha](PAISES.md). Lo más importante es `tipos_dispositivo` (qué normas existen y su rango) y `citas` (cómo se citan entre sí).

### 3. Lee la fuente

- El lector va en `src/iusgraph/conectores/`. Hay dos de ejemplo: [`boe.py`](../src/iusgraph/conectores/boe.py), para una fuente que ya da la fecha de cada redacción, y [`eurlex.py`](../src/iusgraph/conectores/eurlex.py), para una que publica versiones enteras y hay que compararlas.
- En [`regenerar.py`](../src/iusgraph/regenerar.py), agrega el país a `ARCHIVOS` y escribe su función `leer_…`. Devuelve una lista con un elemento por redacción: `slug`, `numero`, `titulo`, `texto`, `desde`, `vigente_hasta`, `estado`, `requiere_cotejo` y `nota_vigencia`.
- Crea `fuentes/<pais>.yaml` con el identificador oficial de cada norma.

Reglas que no cambian:

- El texto va completo y literal. Las notas del editor oficial no son texto de la ley.
- La fecha de descarga no es fecha de vigencia. Si la fuente no dice desde cuándo rige un artículo, ponle `requiere_cotejo: true` y explica por qué en `nota_vigencia`.
- Si el lector encuentra algo que no entiende, se detiene. No adivina.

### 4. Compruébalo sin tu lector

- Cuenta: ¿están todos los artículos, del primero al último, y los `bis`?
- Busca notas mezcladas, títulos pegados al texto y artículos de una sola línea.
- Escribe pruebas con un trozo pequeño de la fuente, como [`test_fuentes_espana.py`](../tests/test_fuentes_espana.py).
- `iusgraph validate` no debe dar errores.
- Mide la precisión con una muestra al azar: [cómo medimos](PRECISION.md).

### 5. Por dónde empezar

La Constitución y el Código Civil. Después, las normas que más se citan: `iusgraph tareas` las lista.

</details>
