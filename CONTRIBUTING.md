# Guía de Contribución — IusGraph (Humanos y Agentes MCP)

IusGraph recibe aportes de abogados y desarrolladores (vía Pull Request sobre `vault/`) y de agentes de IA (vía herramientas MCP que dejan propuestas en `proposals/`). En ambos casos **el texto oficial no se inventa ni se parafrasea** y **nada se publica sin revisión humana**. Diseño completo: [docs/ARQUITECTURA_V0.3.md](docs/ARQUITECTURA_V0.3.md).

## 1. Convención de IDs canónicos

Prefijos de jurisdicción (`<jur>`): `pe`, `co`, `cl`, `mx`, `mila`, `can`, `int`.

- **Materia:** `materia/<rama>/<subrama>` (ej. `materia/mercado-valores/integracion-mila`)
- **Norma:** `<jur>/<tipo>/<numero>` (ej. `pe/ley/27444`, `co/ley/964-2005`, `mila/mou/2010-supervisores`)
- **Artículo versionado:** `<jur>/<tipo>/<numero>/art/<articulo>@<YYYY-MM-DD>` (ej. `pe/const/1993/art/87@2026-07-27`, `co/decreto/2555-2010/art/5-2-4-1-5@2010-07-15`)
- **Linaje (disposición estable):** `<norma>/prov/<n>` (ej. `pe/ley/27444/prov/230`). Identifica la *misma disposición* a través de modificaciones y renumeraciones de TUO. Si no lo declaras, se asume `<norma>/prov/<numero del artículo>`; decláralo solo cuando la numeración cambió.
- **Jurisprudencia:** `<jur>/jur/<organo>/<expediente>` (ej. `pe/jur/tc/02050-2002-aa-tc`)
- **Antinomia:** `antinomia/<slug>`
- **Proyecto de Ley:** `<jur>/pl/<anio>-<numero>`
- **Arista manual:** `arista/<slug>`
- **Wiki:** `wiki/<slug>` (el `slug` del frontmatter debe coincidir con el id)
- **Observación:** `obs/<ULID>`
- **Aristas derivadas (las genera el compilador, no se escriben a mano):** `arista/intra/<hash>` (dentro de una norma) y `arista/ref/<hash>` (referencias entre normas)

## 2. Regla de oro de vigencia

**Cita siempre la versión vigente.** El validador y el MCP lo hacen cumplir:

1. **Cierra la versión anterior.** Si una norma o artículo es sustituido, la versión vieja lleva `vigente_hasta` (día anterior a la nueva) y `estado: SUSTITUIDO` (o `MODIFICADO`). `iusgraph validate` falla si dos versiones del mismo linaje se solapan ("sigue abierta").
2. **Declara el `linaje_id` cuando un TUO renumera.** Ejemplo real: el art. 248 del TUO DS 004-2019-JUS pasó a ser el art. 230 del TUO DS 006-2026-JUS.

   ```yaml
   # art-248.md                                  # art-230-2026.md
   id: pe/ley/27444/art/248@2019-01-25           id: pe/ley/27444/art/230@2026-05-01
   linaje_id: pe/ley/27444/prov/230              linaje_id: pe/ley/27444/prov/230
   vigente_hasta: "2026-04-30"                   vigente_hasta: null
   estado: SUSTITUIDO                            estado: VIGENTE
   ```
3. **Aristas, antinomias y wikis vigentes no apuntan a versiones sustituidas.** Si una arista describe el pasado, declara `vigencia_historica: true` (el validador exige que realmente apunte a una versión sustituida). Quedan exentas las aristas de evento (`MODIFICA`, `DEROGA_*`, `SISTEMATIZA_TUO`, `RENUMERADO_COMO`, `DECLARA_INCONSTITUCIONAL`, `INCORPORA`, `FIJA_PRECEDENTE`), que describen el cambio mismo. Las antinomias no resueltas deben citar versiones vigentes.
4. **Jurisprudencia: ancla por linaje.** `citas_articulos` lleva `linaje_id` (y `articulo_version_id` si esa versión está ingestada). Una sentencia no puede interpretar una versión posterior a su fecha de resolución (error de anacronismo). Ver `vault/jurisprudencia/tc-02050-2002-aa-tc.md`.
5. **Verifica contra la fuente oficial.** Perú: SPIJ, buscando por número de norma (no por nombre). Si el texto dice DEROGADO, abre la norma derogante (aparece como `[H…]`); para un TUO o reglamento, busca además si hay uno más reciente. Colombia: SUIN-Juriscol. Registra `id_spij`/`id_suin` y la fecha de verificación.
6. **Relaciones trazables: artículo + cita literal.** Una arista que afirma que el texto establece la relación (`REMITE_A`, `EXCEPCIONA`, `APLICA_SUPLETORIAMENTE`, `DEFINE_TERMINO`, `MODULA_APLICACION`, `DELIMITA_AMBITO`, `ENCARGA_REGLAMENTACION`) debe partir del **artículo** que la contiene (no de la norma entera) y llevar `ancla_texto` con el fragmento **literal** (el validador lo comprueba). Ejemplo: `pe/ley/26887/art/252@2000-07-11` → `pe/dl/861/art/13@2023-02-11`, `ancla_texto: "La sociedad anónima abierta debe inscribir todas sus acciones en el Registro Público del Mercado de Valores"`. Si la relación es real pero implícita, decláralo (`ancla_en: ninguna`) y justifícala.
7. **Cuando una norma reemplaza íntegramente a otra** (un TUO nuevo que deroga el anterior, una ley que sustituye por completo a otra), registra la derogación (`DEROGA_EXPRESAMENTE`) y enlaza cada disposición con su sucesora mediante `CONTINUA_EN`: así el linaje continúa en la norma nueva aunque cambie el número.
8. **De dónde nace la norma (`SE_FUNDAMENTA_EN`).** Copia literal el encabezado oficial (vistos y considerandos hasta «DECRETA», «Ha dado el Decreto Legislativo siguiente» o «SE RESUELVE») en `encabezado_oficial` de la norma y enlázala con cada disposición superior que invoca, con `via` (`competencia_constitucional`, `delegacion_facultades`, `potestad_reglamentaria`, `atribucion_legal`, `autorizacion_tuo`, `complementa_norma_comunitaria`, `desarrolla_mandato`) y `ancla_texto` literal. Apunta a la **versión que regía al dictarse** (el DL 1034 de 2008 nace del art. 104 de la Constitución en su texto de 1993). Si el fundamento no está en el corpus, regístralo en `fundamentos_externos` (`norma` + `cita` literal). Un TUO lleva `tuo_de` y el rango de la norma que ordena.
9. **Nombra las normas por su nombre real** ("TUO de la LPAG, DS 006-2026-JUS"; "Ley General del Sistema Financiero, Ley 26702"). Nunca "Norma A / Norma B".

## 3. Niveles de confianza (`nivel_confianza`)

- `parser`: extraída por reglas deterministas del texto oficial (reproducible).
- `llm`: análisis de un agente o script. Es bienvenido, pero queda pendiente de verificación y, si cita texto (`ancla_texto`), debe ser **literal** (el validador lo comprueba).
- `verificado_humano`: revisada por una persona (PR o `iusgraph apply-proposal --verify`).
- `observacion_humana`: exclusivo de las entidades `observacion`; son palabras del usuario, no hechos del grafo. No se usa en aristas, antinomias ni wikis.

## 4. Aristas intra-norma

El parser detecta remisiones, excepciones, definiciones y modulaciones dentro de cada norma **al compilar** (`iusgraph compile`). Esas aristas son derivadas: **no se escriben en `vault/`** (el validador rechaza `derivada: true`). En `vault/aristas/intra/<norma>.md` solo van las aristas `llm`/verificadas que aportas tú y las supresiones.

Tipos nuevos (`TIPOS_ARISTA_VALIDOS`): `EXCEPCIONA` (regla especial o salvedad frente a otra disposición), `DEFINE_TERMINO`, `MODULA_APLICACION` (suspende, difiere o fija régimen transitorio), `DELIMITA_AMBITO` ("las disposiciones del presente Capítulo…"), `ENCARGA_REGLAMENTACION`, `RENUMERADO_COMO`, `CONDICIONA_INTERPRETACION`, y entre sentencias `APARTA_PRECEDENTE`, `REITERA`, `CITA`. La dirección expresa la semántica; `ancla_en` (`origen` | `destino` | `ninguna`) dice dónde está el texto que la funda. "Sin perjuicio de lo dispuesto en…" es compatibilidad (`REMITE_A` referencial), no excepción.

**Cómo corregir al parser:**

- **Falso positivo → supresión.** En `vault/aristas/intra/<norma>.md` agrega una entrada con el id de la arista derivada, `estado: suprimida` y `motivo_supresion` obligatorio. Solo se suprimen ids `arista/intra/…` o `arista/ref/…`.
- **Tipo mal clasificado →** reclasificación vía MCP `relaciones_preparar(reclasificaciones=[…])`.
- **Relación que el parser no ve →** `relaciones_preparar(candidatas=[…])`, incluso implícita (`ancla_en: ninguna`).

## 5. Flujo para agentes MCP

`iusgraph mcp --db dist/iusgraph.db` expone el servidor. Las instrucciones que recibe el agente están en `INSTRUCCIONES_SERVIDOR` (`src/iusgraph/mcp_server.py`).

1. **Lee:** `consultar_concepto`, `obtener_contexto_articulo`, `buscar_texto`, `buscar_por_materia`, `obtener_subgrafo_norma`, `obtener_jurisprudencia`, `detectar_vacios`, `listar_observaciones`, `wiki_obtener`.
2. **Pide trabajo:** `tareas_para_agente` (equivale a `iusgraph tareas`) lista lo que requiere juicio: `auditar_vigencia`, `clasificar_relacion`, `resolver_referencia`, `confirmar_continuidad`, `actualizar_wiki`, `completar_vacios`.
3. **Haz el trabajo con fuente oficial** (p. ej. el SPIJ MCP para auditar vigencia o traer el texto con su `id_fuente` `H…`). Copia el texto sin modificarlo.
4. **Entrega con `*_preparar`:** `articulo_preparar`, `arista_preparar`, `antinomia_preparar`, `relaciones_preparar`, `observacion_preparar`, `observacion_publicar_preparar`, `wiki_preparar`. Ninguna escribe: devuelven `revision_id` y `puntos_de_revision`.
5. **Muestra al usuario el resumen y los `puntos_de_revision`, y pregúntale si tiene observaciones.**
6. **`confirmar_revision(revision_id, decision, respuesta_observaciones, observaciones)`**. `respuesta_observaciones` (`con_observaciones` | `sin_observaciones` | `diferido`) es **obligatoria**; sin ella el servidor no confirma. Las observaciones van con las palabras literales del usuario.

Los `proponer_articulo/arista/antinomia` son alias deprecados y ahora también exigen `confirmar_revision`.

**El parser es el piso, no el techo.** Lo que el parser no resuelve (excepciones tácitas, subtipo de modulaciones, remisiones ambiguas, continuidad de jurisprudencia) es trabajo del agente. Tu análisis entra como `nivel_confianza: llm`, con anclas literales verificadas; el mantenedor lo promueve a `verificado_humano`. `listar_revisiones_pendientes` (o `iusgraph revisiones`) muestra lo diferido.

## 6. Observaciones humanas

Notas de práctica regulatoria, crítica doctrinal, alertas de vigencia, correcciones al grafo, notas personales o advertencias de aplicación (`TIPOS_OBSERVACION`).

- **Locales por defecto**, en `~/.iusgraph/` (cambia con `IUSGRAPH_HOME`). Nunca se compilan a `dist/` ni al visor.
- **Se publican solo** con `observacion_publicar_preparar` (o `iusgraph obs add … --publica`) → `proposals/` → PR → `vault/observaciones/`. En `vault/` solo se admite `visibilidad: publica`.
- **Antes de publicar** corre un chequeo de confidencialidad: no incluyas nombres de clientes, expedientes reservados ni datos personales.
- **Append-only:** editar crea una observación nueva que sustituye a la anterior; nada se borra.
- CLI: `iusgraph obs add <target_id> --tipo … --texto "…"`, `obs list`, `obs reindex`, `obs huerfanas` (targets que ya no existen o cambiaron).

## 7. Wiki jurídica

Es **opt-in**: solo se crea o actualiza si el usuario lo pide o acepta la oferta de `consultar_concepto` (que nunca escribe). `wiki_preparar` arma el esqueleto determinista (marco normativo, evolución, jurisprudencia, antinomias) y el agente aporta la `sintesis` (nivel `llm`). Vive en `vault/wiki/<slug>.md`.

- Las secciones gestionadas (`<!-- iusgraph:section … -->`) se regeneran; si un humano las editó, la versión nueva se deja como propuesta en lugar de sobrescribir.
- **`notas-libres` no se sobrescribe nunca**; escribe ahí tu criterio.
- Las citas literales usan `> [!cita] <id_articulo>` y deben ser subcadena exacta del texto oficial; una paráfrasis como cita hace fallar `iusgraph validate`.
- Cada artículo citado en lo redactado lleva en `citas` del frontmatter una frase suya, copiada tal cual (`- articulo_id: …` / `frase: …`), que diga lo que la página afirma. Sin ella, `iusgraph validate` falla. El programa comprueba que la frase esté en la ley; que la explicación la entienda bien lo comprueba quien revisa.
- Las tablas de marco normativo y evolución salen de la base: `iusgraph wiki tablas --aplicar` las pone al día, y `publish-hf` no publica si están atrasadas.
- Las fichas peruanas del núcleo se comparan con el texto oficial guardado del SPIJ: `python scripts/comprobar_nucleo.py` lista las que difieren en palabras, fechas, estado o lugar en la norma (`--ordenar` corrige el lugar), y `publish-hf` no publica si queda alguna.
- `iusgraph wiki check` lista las páginas cuyas normas citadas cambiaron; `--marcar` escribe `estado: requiere_revision`.

## 8. Flujo humano por Pull Request

1. `git checkout -b feat/mi-aporte`.
2. Edita o agrega Markdown en `vault/` (normas, artículos, aristas, jurisprudencia, antinomias, observaciones públicas, wiki). Ingesta de texto: `iusgraph ingest-text --meta … --text …`.
3. Verifica vigencia en la fuente oficial (sección 2) y cierra versiones anteriores.
4. Ejecuta:
   ```bash
   iusgraph validate
   pytest
   iusgraph compile
   ```
5. Abre el PR y completa el checklist de [.github/PULL_REQUEST_TEMPLATE.md](.github/PULL_REQUEST_TEMPLATE.md), indicando fuente oficial, id SPIJ/SUIN y fecha de verificación.

Para propuestas de agentes, el mantenedor usa `iusgraph list-proposals` y `iusgraph apply-proposal <id> --verify`. En CI, `apply-proposal` e `ingest-text` exigen `--respuesta-observaciones sin_observaciones|diferido` (sin terminal interactiva se niegan a escribir).

## 9. Publicación a Hugging Face y limpieza de GitHub

GitHub conserva únicamente el código fuente y el núcleo curado (`vault/`); el corpus completo compilado vive en Hugging Face (`dariodemh/iusgraph`).

Una vez revisadas y promovidas las propuestas pendientes:

1. Ejecuta `iusgraph publish-hf --dry-run` y luego `iusgraph publish-hf`.
2. Al confirmarse la publicación en Hugging Face, `publish-hf` elimina automáticamente de `proposals/` todas las propuestas cerradas (`aplicada`, `superada` o `rechazada`) para que no queden archivos de staging acumulados en GitHub.
3. Haz commit y push en `main` con los cambios de `vault/` y la limpieza de `proposals/`.
