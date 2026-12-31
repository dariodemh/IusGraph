# La ficha de un país

Un país es un archivo YAML, no código. Los incluidos están en [`src/iusgraph/paises/`](../src/iusgraph/paises/); el tuyo va en `paises/<codigo>.yaml`, junto a `vault/`. Si usas el código de uno incluido, tu ficha lo reemplaza.

`iusgraph init --pais bo --nombre-pais "Bolivia"` crea una ficha de partida. `iusgraph validate` dice qué campo corregir.

## Lo mínimo

```yaml
codigo: bo
nombre: Bolivia
tipos_dispositivo:
  CONSTITUCION: {rango: 1, id: const, nombre: Constitución}
  LEY: {rango: 2, id: ley, nombre: Ley}
  DECRETO_SUPREMO: {rango: 3, id: ds, nombre: Decreto supremo, sinonimos: [D.S.]}
```

Con eso, el Decreto Supremo 4000 de 2019 se identifica como `bo/ds/4000-2019`.

## Todos los campos

| Campo | Para qué sirve |
|---|---|
| `codigo` | Dos letras (`mx`) o una región (`es-ct`). Es el inicio de todos los identificadores |
| `nombre`, `gentilicio` | Cómo se muestra |
| `idioma` | `es` por defecto. Con `es`, `pt` o `en` se conectan solos los artículos que se citan entre sí |
| `orden` | Posición en los filtros; menor va primero |
| `color` | `{claro: "#8A4B08", oscuro: "#E0A458"}` para el modo día y noche |
| `constitucion` | ID de su constitución, p. ej. `bo/const/2009` |
| `tipos_dispositivo` | Qué normas existen y su rango. Obligatorio |
| `citas` | Cómo se citan las normas en los textos |
| `alias` | Nombres propios: `codigo civil: bo/dl/12760` |
| `siglas` | Cómo la llama la gente: `lpag: pe/ley/27444`. Solo sirve para buscar |
| `refundidas` | Leyes que se citan por su número aunque su texto lo fija otra norma: `cl/ley/18290: cl/dfl/1-2009` |
| `miembros` | En un sistema supranacional, los países donde sus normas también rigen: `[bo, co, ec, pe]` |
| `gramatica` | Cómo se numeran los artículos, si difiere de lo habitual |
| `fuentes` | De dónde salen los textos |
| `franja` | Solo para sistemas supranacionales |

### `tipos_dispositivo`

- `rango`: de 1 (constitucional) a 9. Entre dos normas que chocan, manda el menor.
- `id`: el tramo del identificador. Admite una lista si hay varios.
- `sinonimos`: otras formas en que las fuentes escriben ese tipo.
- `franja`: solo si el rango no basta para ubicarla en el mapa por niveles.

### `citas`

Cada regla es una expresión regular que reconoce una cita, con los grupos `tipo` y `num`, y `anio` si aparece:

```yaml
citas:
  - patron: '^(?:la\s+|el\s+)?(?P<tipo>Ley|Decreto\s+Supremo)\s+(?:N[°º.]*\s*)?(?P<num>\d+)(?:\s+de\s+(?P<anio>\d{4}))?\b'
    completar_anio: true
    tipos: {Ley: ley, Decreto supremo: ds}
```

| Opción | Efecto |
|---|---|
| `completar_anio` | Si la cita no trae año y solo hay una norma con ese número, es esa |
| `quitar_miles` | "Ley 18.045" es la 18045 |
| `sin_ceros` | "Decreto 0019" es el 19 |
| `tipo_por_defecto` | Tipo cuando la cita no lo dice |

Una cita que no se reconoce no rompe nada: queda en la lista de pendientes (`iusgraph tareas`).

### `gramatica`

```yaml
gramatica:
  palabra_articulo: 'art[íi]culo|art\.'
  numero_articulo: '\d+(?:\s+(?:bis|ter))?'
  subdivisiones: 'apartados?|letras?|incisos?'
  numeral_decimal_es_fragmento: true   # "artículo 21.3" es el apartado 3 del 21
```

El modelo más completo para copiar es [`es.yaml`](../src/iusgraph/paises/es.yaml).

## Sumarlo a IusGraph para todos

Abre un Pull Request con tu ficha en `src/iusgraph/paises/`. No hace falta que traiga normas.
