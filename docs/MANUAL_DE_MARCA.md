# Manual de Marca y Sistema de Diseño — IusGraph

> **Concepto rector:** *Concreto visto y precisión editorial.*  
> Superficies sobrias de hormigón, losas oscuras que sostienen la estructura y **color reservado exclusivamente para codificar datos jurídicos**.

Este manual define los estándares visuales, tipográficos, de interacción (UX) y de criterio editorial que rigen **todas** las superficies de IusGraph: el **visor web** (`iusgraph.dariomorales.com`), **IusGraph Desktop** (app Tauri), la **Wiki jurídica viva** y las respuestas del **servidor MCP**.

---

## 1. Personalidad de marca

IusGraph es una infraestructura jurídica abierta y bitemporal. Su diseño debe comunicar:

1. **Rigor estructural:** El ordenamiento jurídico tiene niveles, fundamentos y linajes. La interfaz refleja esa arquitectura mediante retículas nítidas, bordes firmes y jerarquía sin ambigüedad.
2. **Sobriedad editorial:** Leer un artículo de ley o una página wiki debe sentirse como consultar una obra jurídica de referencia impresa en buen papel y tinta limpia, no un dashboard de marketing.
3. **Sencillez operativa:** El Derecho ya es complejo; la herramienta nunca debe añadir fricción. Cada pantalla tiene un propósito inmediato y el usuario siempre sabe dónde está y cómo volver.
4. **Honestidad de fuentes:** Lo oficial (texto normativo literal) se distingue visualmente de lo interpretativo (síntesis wiki, observaciones humanas, aristas inferidas).

---

## 2. Emblema y logotipo

### 2.1 Emblema (Losas jerárquicas)
El isotipo representa cuatro losas horizontales escalonadas que aluden a la producción normativa (supranacional/constitucional → legal → reglamentaria → administrativa):

```svg
<svg width="24" height="24" viewBox="0 0 16 16" aria-hidden="true">
  <rect x="0" y="1" width="16" height="3"/>
  <rect x="2" y="5" width="12" height="3"/>
  <rect x="4.5" y="9" width="7" height="2.5"/>
  <rect x="7" y="12" width="2" height="4"/>
</svg>
```

- **Uso cromático:** siempre monocromo (`currentColor`: `--onslab` sobre losas oscuras, `--ink` sobre concreto claro). Nunca aplicar degradados ni sombras.
- **Nombre de marca:** `IusGraph` (CamelCase exacto: `I` y `G` mayúsculas). En Desktop: `IusGraph Desktop`.

---

## 3. Sistema cromático

**Regla de oro:** *Ningún color cromático (rojo, amarillo, azul, turquesa, verde) se usa como adorno.* Todo acento cromático identifica una **jurisdicción**, un **conflicto normativo (antinomia)** o un **estado operativo** en Desktop.

### 3.1 Superficies y tintas

| Token CSS | Concreto (Claro) | Noche (Oscuro) | Rol arquitectónico |
| :--- | :--- | :--- | :--- |
| `--bg` | `#C3C0B9` | `#1B1B1A` | Lienzo base / fondo del grafo |
| `--panel` | `#DDDBD5` | `#232321` | Paneles de lectura, catálogo, tarjetas y controles |
| `--act` | `#CDCAC3` | `#2F2F2C` | Hover, bloques de cita, badges neutros, botones secundarios |
| `--ink` | `#121211` | `#EAE8E3` | Tinta principal, bordes estructurales (`3px`), estado activo |
| `--sec` | `#4F4D48` | `#A29F98` | Metadatos, etiquetas secundarias, notas auxiliares |
| `--line` | `rgba(18,18,17,.20)` | `rgba(234,232,227,.18)` | Divisores internos finos (`1px`) |
| `--slab` | `#262624` | `#121211` | Barra superior (losa estructural) y pisos del grafo |
| `--onslab` | `#DDDBD5` | `#EAE8E3` | Texto sobre `--slab` |

*(Nota: en modo Noche del visor del grafo, las losas horizontales de niveles pueden usar `#8D8A83` / `#151514` para mantener el contraste con aristas claras).*

### 3.2 Colores semánticos de datos

| Significado | Token | Concreto | Noche | Uso exclusivo |
| :--- | :--- | :--- | :--- | :--- |
| **Perú (`pe`)** | `--pe` | `#C0182B` | `#F0445A` | Badges, nodos y encabezados de normas peruanas |
| **Colombia (`co`)** | `--co` | `#E0B000` | `#F2C232` | Badges, nodos y encabezados de normas colombianas |
| **Chile (`cl`)** | `--cl` | `#1D4FA3` | `#6E98E6` | Badges, nodos y encabezados de normas chilenas |
| **MILA (`mila`)** | `--mila` | `#00747C` | `#2FB3B9` | Instrumentos de integración MILA / nuam |
| **CAN (`can`)** | `--can` | `#1F7A45` | `#4FB879` | Decisiones supranacionales andinas |
| **Antinomia / Alerta** | `--anti` | `#E2231A` | `#FF4A3D` | Antinomias, excepciones fuertes, alertas de vigencia |

### 3.3 Estados operativos (solo IusGraph Desktop)

| Estado | Token | Color | Uso |
| :--- | :--- | :--- | :--- |
| Activo / Disponible | `--ok` | `#1F7A45` | Servicio corriendo, actualización lista |
| Iniciando / Atención | `--warn` | `#B87D00` | Servicio arrancando, descarga en curso |
| Error / Detenido | `--err` | `#C0182B` | Fallo de servicio, acción destructiva |
| Inactivo | `--off` | `#6B6860` | Servicio apagado |

---

## 4. Tipografía y escala

- **Familia principal (`--sans`):** `'Archivo', -apple-system, BlinkMacSystemFont, 'Segoe UI', Arial, sans-serif`  
  - Siempre activar `font-variant-numeric: tabular-nums` en contadores, fechas y tablas.
- **Familia técnica (`--code`):** `ui-monospace, Consolas, 'Cascadia Mono', monospace`  
  - Reservada para IDs canónicos (`pe/ley/27287/art/10@2009-04-23`, `wiki/pagare-pe`), códigos SPIJ/SUIN y URLs locales en Desktop.

| Nivel | Estilo | Uso |
| :--- | :--- | :--- |
| Marca | `800 22px` (`letter-spacing: -.02em`) | Cabecera principal |
| Título de ficha / Wiki (`H2` inspector) | `800 24px / 1.14` (`font-stretch: 96%`) | Título de norma, artículo o wiki |
| Sección de inspector (`H3`) | `800 16px` con `border-top: 3px solid var(--ink)` | Bloques de ficha (`De dónde nace`, `En las wikis`) |
| Subcapítulo Wiki (`H2` en `.prose`) | `800 19px / 1.25` con `border-top: 2px solid var(--ink)` | Capítulos temáticos de la enciclopedia |
| Prosa de lectura | `400 15.5px / 1.68` (`max-width: 74ch`) | Artículos y contenido wiki |
| Etiqueta / Kicker | `600 12.5–13px` (`color: var(--sec)`) | Nivel normativo, estado de wiki, fechas |
| Metadatos / Tablas | `400 12.5–13px / 1.45` | Fichas clave-valor y tablas comparativas |

---

## 5. Geometría, bordes y retícula

1. **Ángulos rectos:** `border-radius: 0` en el visor web y sus paneles/botones; en Desktop usar `0` en contenedores y botones principales (solo `999px` en indicadores circulares de estado `.dot`).
2. **Sin sombras difusas ni efectos *glass*:** La profundidad se construye con contraste tonal (`--bg` → `--panel` → `--act` → `--ink`) y jerarquía de trazo:
   - `3px solid var(--ink)` para límites estructurales (paneles, cabeceras, barras flotantes del grafo, tarjetas clave).
   - `2px solid var(--ink)` para subcapítulos, alertas y bordes de tabla.
   - `1px solid var(--line)` para filas de lista, celdas y divisores internos.
3. **Retícula del visor:**
   - **Normal:** `330px` (catálogo) | `1fr` (grafo) | `450px` (inspector).
   - **Lectura amplia (Wiki):** `280px` | `30%` | `1fr` (prioriza la lectura editorial sin perder el grafo a la vista).
4. **Foco accesible:** `:focus-visible { outline: 3px solid var(--ink); outline-offset: -3px; }`.

---

## 6. Principios de UX (Web y Desktop)

### 6.1 Empezar por una pregunta
- **Tres pestañas: `Buscar | Wiki | Mapa`.** La portada es la pregunta «¿Qué dice la ley sobre…?» escrita en grande; el campo es parte de la frase. Debajo, preguntas reales ligadas a una wiki y los temas como losas cuyo largo es su número de normas.
- **Palabras de la gente:** «Conflictos» o «Normas que se contradicen» antes que «antinomia», «Perú» antes que «PE», «Vigente desde el 2 oct 2010» antes que una tabla de campos. El término técnico, el identificador y la constancia de auditoría van en **Datos técnicos**.
- **El buscador responde junto:** wikis, conflictos, normas y títulos de artículos vigentes (`buscar.json`, que se descarga al escribir).
- **El mapa nunca abre lleno.** Primero se elige un tema, una wiki o una norma; una norma muestra solo sus vecinas. Las simples citas están ocultas hasta pulsar *Ver citas*. Las 135 normas a la vez son una opción de *Más*, no el inicio.
- **Un mapa que no se lee no sirve:** hay un zoom mínimo; si no cabe, se recorre arrastrando. Las barras viven en un mismo contenedor y no se encima ninguna.
- **Lo posible no es lo confirmado:** los posibles conflictos van aparte y rotulados «sin revisar».
- **Sin callejones sin salida:** historial (`← Atrás`), un paso atrás en el mapa y enlaces directos (`#w=`, `#n=`, `#a=`, `#x=`, `#t=`, `#mapa`).

### 6.2 Wiki jurídica
- **Se lee sin el mapa:** portada filtrable, índice lateral y lectura a pantalla completa. Desde cualquier página o norma se salta a su mapa con un clic.
- **Avisos honestos:** «Algo cambió desde que se escribió esta página» solo aparece si cambió lo citado o salió una norma nueva del tema. Lo que falta citar va en un bloque plegado, sin tono de alarma.
- **Maquetación editorial centrada (sin columnas perdidas a la izquierda):**
  - En lectura amplia (`Ampliar`) la hoja editorial se centra en un eje único (`max-width: 860px`) alineando cabecera, metadatos, índice y prosa.
  - En **Solo Wiki** la hoja se centra hasta `1140px` y en pantallas anchas despliega **2 columnas**: cuerpo editorial fluido a la izquierda y **riel derecho fijo (`sticky`)** con la tabla de contenidos (`CONTENIDO`), *Wikis relacionadas* y *Enlazada desde*.
- **Lectura primero, aparato técnico después:**
  1. Cabecera con estado de vigencia (`Sin cambios en lo que cita` o `Requiere revisión`), fecha de corte, acciones (`Ver mapa en el grafo`, `Solo Wiki` / `Ampliar`, `Copiar enlace`).
  2. **Tabla de contenidos (TOC)** clicable de subcapítulos (en riel lateral en Solo Wiki o bloque superior alineado).
  3. **Síntesis** y **Subcapítulos temáticos** con enlaces clicables a normas, artículos, antinomias y otras páginas wiki (`[[wiki/<slug>|Título]]`).
  4. **Red de wikis:** bloque de *Wikis relacionadas* (con tipo de relación) y *Enlazada desde* (backlinks automáticos).
  5. **Marco normativo**, **Evolución normativa** (plegable cuando supera 8 hitos para no interrumpir la lectura), **Jurisprudencia**, **Antinomias** y **Observaciones**.
- **Puente bidireccional:** Desde cualquier **Norma** o **Antinomia** se muestra el bloque *"En las wikis"* para saltar a las páginas enciclopédicas que la analizan; abrir una norma o artículo citado desde **Solo Wiki** mantiene al lector en modo lectura centrada con botón `← Volver`.

### 6.3 Coherencia en IusGraph Desktop
- Desktop adopta los **mismos tokens de Concreto visto** (`--slab`, `--bg`, `--panel`, `--ink`, `Archivo`, bordes rectos), eliminando la sensación de dos aplicaciones distintas entre el marco Desktop y el visor embebido.
- La barra tiene **Buscar, Wiki, Mapa**, y a la derecha **Participa**, **Conectar mi IA** y **Ajustes**. Las cuentas y claves de cada fuente van junto a esa fuente, no en Ajustes. El visor embebido (`?app=1`) oculta su propia cabecera para no repetirla.
- Servicios, puertos, rutas y registros viven en **Ajustes → Avanzado**. Un servicio solo aparece en la barra cuando falla.

---

## 7. Voz, tono y criterio editorial (Wiki + MCP)

1. **Una institución o régimen = una página wiki:**
   - Slugs cortos y canónicos: `crowdfunding-pe`, `pagare-pe`, `entidades-financieras-pe`, `coopac-pe`, `proteccion-consumidor-financiero-pe`, `fondos-de-inversion-pe`.
   - **Prohibido** crear páginas tipo memo comparativo de una consulta puntual (`x-frente-a-y-y-z`). Los enfoques específicos y comparativas viven como **subcapítulos** dentro de la wiki madre y se conectan entre sí con `wikis_relacionadas`.
2. **Tono jurídico preciso y atemporal:**
   - Nombra siempre las normas por su nombre oficial real (jamás `Norma A` / `Norma B`).
   - Jamás incluir metadatos internos de Git/PR (`PR #16`, «en el chat anterior»).
   - Citar siempre IDs bitemporales vigentes (`pe/ley/27287/art/10@2009-04-23`) y distinguir claramente citas literales (`> [!cita]`) de síntesis doctrinales.
