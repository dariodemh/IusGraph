# Sumar jurisprudencia

No hace falta saber programar. [Conecta IusGraph a tu agente](https://iusgraph.dariomorales.com/es/participa/#conectar), pega este texto y cambia la sentencia del ejemplo por la tuya.

```text
Quiero sumar a IusGraph la sentencia C-836 de 2001 de la Corte Constitucional de Colombia. Mira primero si ya está. Lee la sentencia completa en www.corteconstitucional.gov.co. Prepara su ficha con la fecha, el expediente, lo que decidió con sus palabras literales y los artículos que interpreta, cada uno con la frase que lo nombra. Resume el criterio y no pongas nombres de particulares. Déjala en borrador, muéstrame un resumen y espera a que te diga que sí para enviarla.
```

Sirve para cualquier tribunal que publique el texto completo. Si solo tienes el PDF, adjúntalo y di de qué página oficial salió. La página [Fuentes](https://iusgraph.dariomorales.com/es/fuentes/#tribunales) tiene el texto de cada tribunal.

Una sentencia ayuda más cuando resuelve sobre un artículo que ya está en IusGraph. No traigas las reservadas ni las que cuentan la salud, la familia o los datos de una persona, aunque estén publicadas.

Si te pierdes en un paso, el error es de esta página: abre un [issue](https://github.com/dariodemh/IusGraph/issues/new/choose).

<details>
<summary><b>Si programas</b>: traer sentencias con un lector, escribir uno nuevo o arreglarlo</summary>

Para preparar la computadora y saber cómo se envía un Pull Request, lee la [primera parte de la receta de leyes](SUMAR_LEYES.md#preparar-la-computadora).

Los lectores que hay:

```bash
python scripts/jurisprudencia.py lista
```

## Traer sentencias

1. Consigue la base publicada. Sirve para enlazar cada sentencia con los artículos que nombra. Pesa unos 360 MB y se guarda en `dist/`.

   ```bash
   python scripts/pull_from_hf.py --repo-id dariodemh/iusgraph --out-dir dist
   ```

2. Lee la sentencia. El programa la baja, muestra lo que entendió y comprueba que cada frase esté en la fuente.

   ```bash
   python scripts/jurisprudencia.py leer co_corte_constitucional C-583-15
   ```

3. Abre la página oficial y compara la fecha, el expediente y la decisión.
4. Si está bien, crea la ficha. Se guarda en `vault/jurisprudencia/`.

   ```bash
   python scripts/jurisprudencia.py leer co_corte_constitucional C-583-15 --escribir
   ```

   Las materias se toman de las leyes citadas. Si la sentencia no nombra ninguna norma de la base, indícalas con `--materias materia/administrativo`. La lista está en [`vault/materias/`](../vault/materias/).
5. Corre `iusgraph validate` y envía el Pull Request.

Si ya tienes la página guardada, no hace falta volver a pedirla. Con `--pagina` se lee el archivo, con las mismas comprobaciones. Van un archivo por número y en el mismo orden:

```bash
python scripts/jurisprudencia.py leer pe_tribunal_constitucional 2008/00005-2007-AI.html --pagina guardada.html
```

El archivo tiene que ser la página oficial tal como la entrega el sitio: la ficha lleva su dirección.

La ficha dice qué artículo nombra la decisión y con qué frase. No dice qué redacción del artículo se interpretó: eso lo agrega después una persona que haya leído la sentencia.

## Escribir el lector de un tribunal

Un lector es un archivo de `src/iusgraph/conectores/jurisprudencia/`. Dice qué páginas bajar y saca de ellas cuatro datos: fecha, expediente, temas y decisión. IusGraph se encarga de lo demás: bajar con pausas, guardar copias, comprobar, enlazar artículos y escribir la ficha.

### 1. Elige la fuente

Sirve el sitio oficial del tribunal si cumple todo esto:

- Muestra el texto completo de cada sentencia en una dirección fija.
- Permite que un programa lea esas páginas. Mira su `robots.txt` y sus términos de uso, y guarda el enlace. Si el `robots.txt` pide `Crawl-delay: 30`, escribe `pausa = 30.0` en tu lector. Sin ese dato la pausa es de un segundo.
- Responde sin usuario, sin clave y sin captcha. Si bloquea los programas, se respeta y se busca otra fuente oficial. No uses un servicio interno de la página para evitarlo.

Muchos tribunales publican solo PDF escaneados. Con esos todavía no se puede.

### 2. Escribe el archivo

El nombre es el país y el tribunal: `pe_tribunal_constitucional.py`. Lo más rápido es copiar [`co_corte_constitucional.py`](../src/iusgraph/conectores/jurisprudencia/co_corte_constitucional.py), que lee páginas web, o [`ue_tribunal_justicia.py`](../src/iusgraph/conectores/jurisprudencia/ue_tribunal_justicia.py), que lee XML. Esta es la forma mínima:

```python
from . import LectorJurisprudencia, Pagina, Resolucion, fecha_en, parrafos_html


class TribunalEjemplo(LectorJurisprudencia):
    nombre = "xx_tribunal_ejemplo"          # igual que el archivo
    pais = "xx"
    organo = "Tribunal de Ejemplo"
    codigo = "tribunal-ejemplo"             # va en el identificador de la ficha
    dominios = ("www.tribunal.gob.xx",)     # únicos sitios de donde se baja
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

Reglas:

- El lector recibe páginas ya bajadas. No abre archivos ni se conecta a internet, y solo puede importar módulos de lectura de texto.
- `decision` son los párrafos literales de la parte que decide. No resumas ni corrijas.
- `temas` lleva los descriptores que pone el tribunal. Si no los pone, déjalo vacío.
- Si algo no se encuentra, lanza un error que diga qué faltó. No devuelvas un dato aproximado. Haz lo mismo si la página se contradice, por ejemplo si trae dos fechas distintas.
- Si la dirección lleva algo que no se deduce del número, como el año de publicación, inclúyelo en el número y escribe `identificador()` para que la ficha tenga un nombre limpio. [`pe_tribunal_constitucional.py`](../src/iusgraph/conectores/jurisprudencia/pe_tribunal_constitucional.py) es un ejemplo.
- La página puede traer lo que resolvieron otras sentencias y lo que proponen los votos. La decisión es solo la de esta. En el Tribunal Constitucional del Perú, además, la votación puede dar un resultado distinto del «Ha resuelto» de la ponencia, y manda la votación.
- El programa comprueba que lo leído esté en la página. No sabe si es lo correcto: que la fecha sea la de la decisión y el expediente sea el suyo lo comparas tú.
- Si el sitio muestra una página normal cuando la sentencia no existe, detéctalo y lanza `FuenteNoDisponible`.

Mientras escribes, prueba con `python scripts/jurisprudencia.py leer <lector> <número>`.

### 3. Guarda tres sentencias de muestra

Elige una reciente, una antigua y una con varios puntos en la decisión.

```bash
python scripts/jurisprudencia.py muestra <lector> <número> <número> <número>
```

Se crea una carpeta por sentencia en `tests/muestras/jurisprudencia/`, con la página y un `esperado.yaml` vacío. Complétalo a mano con la página oficial abierta. Si usas un agente, pídeselo a otro que no haya visto el lector.

### 4. Comprueba y envía

```bash
pytest -q tests/test_lectores_jurisprudencia.py
```

Después lee veinte sentencias de años distintos con `--breve`, que muestra un renglón por cada una. Puedes escribir varios números seguidos: `python scripts/jurisprudencia.py leer <lector> <número> <número> … --breve`. Con una pausa de 30 segundos tardan diez minutos. Corrige las que fallen y cuenta en el Pull Request cuántas se leyeron bien y cuáles no.

Para ver antes de enviar lo que dirá la revisión automática, copia tus archivos nuevos a una carpeta con las mismas rutas y corre `python -m iusgraph.revisar_aporte --db dist/iusgraph.db --archivos <carpeta>`.

El Pull Request lleva el lector, las muestras y, si quieres, las primeras fichas. En unos minutos llega un comentario automático con lo que falta. Una persona lee el código antes de aceptarlo.

## Arreglar un lector

1. Reproduce el error con `python scripts/jurisprudencia.py leer <lector> <número>`.
2. Guarda esa sentencia como muestra y completa su `esperado.yaml`. La prueba tiene que fallar.
3. Corrige el lector hasta que pasen todas las muestras, también las anteriores.

</details>
