# Cómo medimos los errores

Cada cierto tiempo se sacan artículos al azar de la base publicada y se comparan con la fuente oficial. Compara un agente que no usó nuestro lector y que no sabe qué se corrigió. Aquí están las reglas, para que cualquiera pueda repetir la medición y obtener lo mismo.

## Repetir la medición

```bash
python scripts/medir_precision.py muestra --semilla 20261224 --por-pais 100 --salida medicion
python scripts/fuente_a_texto.py pagina-oficial.html -o fuente.txt
python scripts/medir_precision.py cotejar medicion 17 fuente.txt 120 164
python scripts/medir_precision.py resultado medicion
```

La semilla fija la muestra: con la misma base y la misma semilla salen los mismos artículos. `fuente_a_texto.py` solo quita las etiquetas de la página. No separa artículos ni notas.

## Qué revisa cada agente

De cada artículo de la muestra se revisa la versión que rige hoy, que es la que encuentra quien consulta.

1. Buscar el artículo en el texto de la fuente y anotar los renglones que ocupa, con sus notas.
2. Correr `cotejar` con esos renglones. Muestra entre `[- -]` lo que está en la fuente y no en la base, y entre `[+ +]` lo contrario.
3. Decidir si la diferencia es un error, según la tabla.

| Es error (`tipos`) | Ejemplo |
|---|---|
| `texto` | Falta, sobra o cambia una palabra del artículo que rige hoy. |
| `nota_mezclada` | Una nota del editor, una concordancia, el título de la sección siguiente o una firma aparecen como texto de la ley. |
| `estado` | Figura en vigor y está derogado o anulado, o al revés. |
| `fecha` | La fecha desde la que rige esta versión no es la que dice la fuente. |
| `version` | Se muestra un texto anterior al vigente, o uno que todavía no rige. |
| `numero` | El número o el título no son los de ese artículo. |

No es error:

- Una diferencia de mayúsculas, tildes, comillas, puntuación, cortes de renglón o forma de escribir el número («1o», «1°»).
- Que la base no copie la nota del editor, siempre que el texto y el estado sean los que resultan de esa nota.
- Una errata que ya está en la fuente.
- Una fecha que la fuente no permite conocer.

Cuando la ficha lleva `requiere_cotejo: true`, la base ya avisa que algo no está comprobado. Si lo único dudoso es la fecha de la que avisa, el veredicto es `correcto` y se anota `declarado: true`. Si el texto o el estado están mal, es `error` aunque lleve el aviso.

## Cómo se anota

Una lista JSON en `veredictos/`, con un objeto por artículo:

```json
{"n": 17, "veredicto": "error", "tipos": ["texto"], "detalle": "Falta el segundo párrafo.",
 "fuente": "pe-H967427.txt", "renglones": "120-164", "cita_fuente": "frase copiada tal cual de la fuente", "cita_nuestra": "", "declarado": false}
```

`veredicto` es `correcto`, `error` o `sin_fuente` (la fuente no estaba disponible). Todo error lleva una frase literal de la fuente. El programa comprueba que esa frase exista en el archivo.

Los errores señalados los revisa un segundo agente, que no ve la opinión del primero. Si no coinciden, un tercero decide.

## Qué significa el resultado

Con 300 artículos, un resultado de 1 % quiere decir que el error real está casi seguro entre 0.3 % y 2.9 %. Por eso siempre publicamos el porcentaje junto con su intervalo.
