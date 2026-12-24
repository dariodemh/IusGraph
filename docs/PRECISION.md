# Cómo medimos los errores

Cada cierto tiempo se sacan artículos al azar de la base publicada y se comparan con la fuente oficial. Compara un agente que no usó nuestro lector y que no sabe qué se corrigió. Aquí están las reglas, para que cualquiera pueda repetir la medición y obtener lo mismo.

## Resultados

| Fecha | Muestra | Artículos con error | Porcentaje | Intervalo de 95 % |
|---|---|---:|---:|---|
| 2026-12-24 | Primera, antes de corregir | 51 de 295 | 17.3 % | 13.4 a 22.0 % |
| 2026-12-24 | Segunda | 7 de 299 | 2.3 % | 1.1 a 4.8 % |
| 2026-12-24 | Tercera | 7 de 300 | 2.3 % | 1.1 a 4.7 % |
| 2026-12-24 | Cuarta | 10 de 300 | 3.3 % | 1.8 a 6.0 % |
| 2026-12-24 | Quinta | 6 de 300 | 2.0 % | 0.9 a 4.3 % |
| 2026-12-24 | Sexta | 5 de 300 | 1.7 % | 0.7 a 3.8 % |
| 2026-12-24 | España, primera | 2 de 133 | 1.5 % | 0.4 a 5.3 % |

Cada muestra es distinta y se toma al azar entre Perú, Colombia y Chile. España se midió aparte al sumarla: los dos errores eran artículos derogados que figuraban en vigor. Había 70 con el mismo problema, se corrigieron todos y ahora una prueba lo impide en cualquier país. Después de cada una se corrigen los errores hallados y también los artículos con el mismo problema. En la quinta mezclamos 15 errores puestos a propósito para saber si los agentes los encontraban, y encontraron los 15. La meta es bajar de 1 %.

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
