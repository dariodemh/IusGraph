# Sumar una ley o un país

Esta receta se escribió al sumar España y se prueba con agentes que solo reciben esta página. Si te pierdes en un paso, el error es de la receta: abre un [issue](https://github.com/dariodemh/IusGraph/issues/new/choose).

## Preparar la computadora

Necesitas Git y Python 3.11 o posterior.

```bash
git clone https://github.com/dariodemh/IusGraph && cd IusGraph
python -m venv .venv
source .venv/bin/activate      # Windows, PowerShell: .\.venv\Scripts\Activate.ps1 · Git Bash: source .venv/Scripts/activate
pip install -e ".[dev]"
```

## Sumar una ley española

1. Busca la ley en [boe.es](https://www.boe.es/buscar/legislacion.php) y abre el texto consolidado. Su dirección termina en un identificador: `…/act.php?id=BOE-A-2003-20977`.
2. Elige sus materias. La lista está en [`vault/materias/`](../vault/materias/); cada archivo dice su `id`. Si falta una, copia un archivo de ahí y cambia `id` y `nombre`; va también en el Pull Request.
3. Corre un comando:

   ```bash
   python scripts/agregar_norma.py BOE-A-2003-20977 --materias materia/administrativo
   ```

   Baja la ley, separa cada artículo con todas sus redacciones y fechas, y comprueba el resultado. Si algo no cuadra, se detiene y dice qué.
4. Abre tres artículos de `corpus_full/vault/normas/<la-ley>/` y compáralos con la página del BOE: uno sin reformas, uno reformado y uno derogado. Mira el texto completo, `vigente_desde` y `estado`.
5. Envía el Pull Request con dos cosas: `fuentes/espana.yaml` y `vault/normas/<la-ley>/norma.md`. Los artículos no van en el Pull Request: se vuelven a generar desde la fuente al publicar. Cuenta en la descripción qué tres artículos comparaste.

`--nombre "Ley General Tributaria (España)"` cambia el nombre que se muestra. `--id es/ley/58-2003` hace falta solo si el programa lo pide.

Colombia y Chile usan `fuentes/colombia.yaml` y `fuentes/chile.yaml`. Los comentarios de cada archivo explican sus campos, y `python scripts/regenerar_externas.py --pais chile --descargar cl-ley-19799` baja y escribe una norma. En el Perú el texto sale del SPIJ.

## Sumar un país

### 1. Elige la fuente

Sirve una fuente oficial que cumpla todo esto:

- Publica el texto consolidado y permite reutilizarlo. Guarda el enlace a sus condiciones.
- Dice cuándo empezó a regir cada redacción, o qué ley la cambió y en qué fecha.
- Se puede leer con un programa: una API, XML o páginas ordenadas. Revisa su `robots.txt` y sus términos de uso.
- Responde sin clave personal. Si la pide, los demás no podrán repetir tu trabajo.

Prueba con tres leyes antes de escribir código: una corta, un código largo y una con muchas reformas.

### 2. Escribe la ficha del país

Copia [`es.yaml`](../src/iusgraph/paises/es.yaml) y sigue la [guía de la ficha](PAISES.md). Lo más importante es `tipos_dispositivo` (qué normas existen y su rango) y `citas` (cómo se citan entre sí).

### 3. Lee la fuente

- El lector va en `src/iusgraph/conectores/`. El de España es [`boe.py`](../src/iusgraph/conectores/boe.py).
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
