# IusGraph v0.3 — Arquitectura: Wiki viva, relaciones intra-norma, jurisprudencia y observaciones humanas

> Estado: **aprobado; Fase 0 + MVP implementados** (2026-12-12). Base: v0.2.0 (`8871604`) → v0.3.0.
> Alcance: los 4 pilares (wiki, intra-norma, jurisprudencia, HITL/observaciones) y los cambios de modelo que comparten.

### Estado de implementación (v0.3.0)

| Pieza | Estado | Módulo |
|---|---|---|
| Linaje, hash, notas editoriales, cierre de versiones sustituidas | ✅ | `models.py`, `compiler.py`, `validator.py` |
| Regla de vigencia en el validador (versiones paralelas, aristas/antinomias a versiones sustituidas, anacronismo jurisprudencial) | ✅ | `validator.py` |
| Extractor intra-norma determinista PE + CO (golden set) | ✅ | `intra/` · `tests/test_intra.py` |
| Expansión de contexto P1–P6 + `completitud` | ✅ | `consultas.py` |
| Observaciones locales/públicas + protocolo HITL (`*_preparar` → `confirmar_revision`) | ✅ | `observaciones.py`, `revisiones.py`, `herramientas.py` |
| Wiki viva opt-in (esqueleto, secciones protegidas, citas literales, alertas) | ✅ | `wiki.py` |
| `tareas_para_agente` (auditar vigencia con SPIJ, clasificar, resolver, continuidad) | ✅ | `consultas.py` |
| Jurisprudencia: `jur_citas` por linaje + `jur_continuidad` | ✅ (sin ingesta automática) | `compiler.py` |
| Ingesta de sentencias | ✅ (después de la v0.3; ver [SUMAR_JURISPRUDENCIA.md](SUMAR_JURISPRUDENCIA.md)) | `conectores/jurisprudencia/` |
| Conectores del servidor, panel de articulado, elicitation | ⏳ Fase 2–3 | — |

### Ajustes acordados con el usuario (2026-12-12)

- **El agente es el ejecutor de primera clase, el parser es el piso.** El MCP no reemplaza el análisis del agente: le entrega
  contexto completo y una cola de trabajo (`tareas_para_agente`) con lo que el parser no puede decidir. El agente puede
  proponer relaciones implícitas (`ancla_en: ninguna`), reclasificar o suprimir aristas del parser y traer texto oficial.
- **D4 matizada:** el texto oficial traído por el agente (p. ej. vía SPIJ MCP) se acepta como entrada de primera clase con
  `origen_texto` (`spij_mcp`, `agente_mcp`…), `hash_contenido` y `requiere_cotejo: true`; los conectores del servidor quedan
  como mejora para cotejo automático, no como requisito.
- **Vigencia ante todo:** ningún análisis vigente puede citar una versión sustituida (el validador lo impide) y las normas se
  nombran por su nombre real, nunca "Norma A/B".

---

## 0. Decisiones transversales (leer primero)

Los cuatro pilares descansan sobre seis decisiones. Si alguna se rechaza, hay que rediseñar los pilares que dependen de ella.

| # | Decisión | Por qué | Pilares |
|---|----------|---------|---------|
| D1 | **Introducir `linaje_id`**: identificador estable de una *disposición* a través de modificaciones y renumeraciones de TUO. `articulo@fecha` sigue siendo la versión. | Hoy `pe/ds/004-2019-jus/art/248@2019-01-26` y `art/230@2026-05-01` son la misma disposición (principios sancionadores), pero el grafo no lo sabe. Sin linaje no hay continuidad interpretativa de la jurisprudencia ni detección fiable de wikis desactualizadas. | 1, 2, 3, 4 |
| D2 | **Las aristas intra-norma que detecta el parser se derivan al compilar; no se persisten en `vault/`.** Solo se persisten las aristas LLM o verificadas y las supresiones humanas. | Las aristas deterministas se pueden reproducir desde el texto oficial. Persistirlas inflaría el vault y generaría conflictos de merge. | 2, 4 |
| D3 | **El servidor MCP no invoca LLMs.** Construye esqueletos deterministas (marco normativo, cronología, jurisprudencia, antinomias). La prosa sintética la escribe el cliente MCP y entra etiquetada `nivel_confianza: llm`. | Mantiene la frontera parser/LLM dentro del protocolo: lo que viene del servidor es reproducible. | 1, 3 |
| D4 | **El texto oficial entra solo por conectores del servidor**, que reciben un identificador (`id_fuente`) y no texto pegado por el cliente. Si se acepta texto del cliente como respaldo, queda con `requiere_cotejo: true` y no puede promoverse a `verificado_humano` sin cotejo. | Si el LLM cliente transporta el texto, puede alterarlo sin que nadie lo note. | 1, 3 |
| D5 | **Toda escritura sigue el patrón `preparar → revisión humana → confirmar_revision`.** El servidor rechaza la confirmación si no trae `respuesta_observaciones`. | Convierte "preguntar siempre por observaciones" en una restricción del protocolo y no en una sugerencia al modelo. | 1–4 |
| D6 | **Las observaciones son entidades propias, en archivos propios y fuera de los archivos regenerables.** Las locales viven en un almacén privado que nunca se compila a artefactos públicos. | Así ninguna regeneración puede borrar una nota humana, y las notas de práctica, que pueden contener información de clientes, no se filtran a HF ni al visor. | 4 |

### 0.1 Correcciones previas detectadas en v0.2

1. `vault/normas/pe-ley-27444/art-247.md` y `art-248.md`: `vigente_hasta: null` aunque el vault declara que el TUO DS 006-2026-JUS los sustituyó desde 2026-05-01. Hay dos versiones "vigentes" en paralelo. Deben cerrarse con `vigente_hasta: "2026-04-30"` y enlazarse por linaje a `art/229@2026-05-01` y `art/230@2026-05-01`.
2. `vault/jurisprudencia/tc-02050-2002-aa-tc.md` vincula una sentencia de 2003 a `art/248@2019-01-25`. Lo que interpretó el TC fue el **art. 230 original de la Ley 27444 (2001)**. La sección 3.4 define el anclaje correcto.
3. `models.NIVELES_CONFIANZA` no contempla `observacion_humana`.
4. `query_contexto_articulo` recorre toda la tabla `jurisprudencia` en Python para encontrar vínculos. Se sustituye por un índice `jur_citas`.
5. `spij_ingest.segmentar_articulos`:
   - no captura la ruta estructural (Título, Capítulo, Sección);
   - segmentaría como artículos propios los `Artículo N.-` que aparecen **dentro de bloques citados** de disposiciones modificatorias;
   - no separa las notas editoriales de SPIJ (`(*)`, `CONCORDANCIAS:`) del texto normativo.

---

## 1. Modelo de datos

### 1.1 Artículo (extensión)

```yaml
---
entity_type: articulo
id: pe/ds/006-2026-jus/art/230@2026-05-01
norma_id: pe/ley/27444
linaje_id: pe/ley/27444/prov/230            # NUEVO (D1): número de la PRIMERA redacción
numero_articulo: "230"                       # numeración vigente en esta versión
numeracion:                                  # NUEVO: de qué texto proviene la numeración
  sistema: tuo
  instrumento_id: pe/ds/006-2026-jus
ruta_estructural:                            # NUEVO: lo exige "el presente Capítulo"
  - { nivel: titulo, id: "iv", rotulo: "Del procedimiento trilateral, del procedimiento sancionador..." }
  - { nivel: capitulo, id: "iii", rotulo: "Procedimiento sancionador" }
orden_documento: 412                         # NUEVO: posición secuencial; resuelve "anterior"/"siguiente"
vigente_desde: "2026-05-01"
vigente_hasta: null
estado: VIGENTE
causa_version:                               # NUEVO: qué generó esta versión
  tipo: SISTEMATIZA_TUO                      # | MODIFICA | DECLARA_INCONSTITUCIONAL | FE_DE_ERRATAS | ORIGINAL
  fuente_id: pe/ds/006-2026-jus
hash_contenido: "sha256:9f1c…"               # NUEVO: sobre texto normalizado (espacios, comillas)
texto_reconstruido: false                    # true si se derivó de una STC de inconstitucionalidad parcial
notas_editoriales:                           # NUEVO: notas SPIJ/SUIN separadas del texto normativo
  - "(*) Artículo modificado por el Artículo 2 del Decreto Legislativo N° 1272"
materias: [materia/administrativo/procedimiento-sancionador]
---
```

**Regla del linaje:** `linaje_id = <norma_id>/prov/<numero en la redacción original>`. Para artículos incorporados después (`17-A`), es el número con el que se incorporaron. Las renumeraciones de un TUO **no** cambian el linaje. El mapeo entre numeraciones (`248 (TUO 2019) → 230 (TUO 2026)`) lo propone el parser comparando `hash_contenido` y similitud de texto (`difflib`). Si el hash coincide, el mapeo queda en `parser`; si solo hay similitud alta, queda en `llm` hasta verificación humana. Cuando el TUO trae tabla de equivalencias, esa tabla manda.

### 1.2 Unidades estructurales y definiciones (tablas nuevas, derivadas)

```sql
CREATE TABLE estructura (                -- títulos/capítulos/secciones como contenedores, no como nodos del grafo visual
  id TEXT PRIMARY KEY,                   -- pe/ley/27444/estr/titulo-iv/capitulo-iii@2026-05-01
  norma_id TEXT, version_desde TEXT, version_hasta TEXT,
  nivel TEXT, rotulo TEXT, padre_id TEXT,
  articulo_primero_orden INTEGER, articulo_ultimo_orden INTEGER
);

CREATE TABLE definiciones (              -- se calculan al compilar; NO se materializan como aristas (ver 2.5)
  id TEXT PRIMARY KEY,
  articulo_id TEXT,                      -- versión que define
  linaje_id TEXT,
  termino TEXT, termino_normalizado TEXT,
  variantes_json TEXT,                   -- plurales y abreviaturas ("la Ley", "el TUO")
  fragmento TEXT,                        -- numeral/literal donde está la definición
  ambito TEXT,                           -- 'norma' | 'titulo' | 'capitulo' | 'articulo'
  ambito_estructura_id TEXT,
  es_alias_normativo INTEGER,            -- "en adelante, la Ley" → alias a otra norma
  alias_destino_id TEXT,                 -- pe/ley/29733
  nivel_confianza TEXT, regla_parser TEXT
);
CREATE INDEX idx_def_termino ON definiciones(termino_normalizado);
```

### 1.3 Aristas (extensión común inter e intra)

```sql
ALTER TABLE aristas ADD COLUMN alcance TEXT;             -- 'intra_norma' | 'inter_norma' | 'jurisprudencial' | 'wiki'
                                                         -- DERIVADO al compilar; nunca se edita a mano
ALTER TABLE aristas ADD COLUMN origen_fragmento TEXT;    -- '247.2', 'inc. c) num. 3'
ALTER TABLE aristas ADD COLUMN destino_fragmento TEXT;
ALTER TABLE aristas ADD COLUMN ancla_en TEXT;            -- 'origen' | 'destino' | 'ninguna' (implícita)
ALTER TABLE aristas ADD COLUMN ancla_texto TEXT;         -- cita literal del texto oficial que la funda
ALTER TABLE aristas ADD COLUMN ancla_hash TEXT;
ALTER TABLE aristas ADD COLUMN fuerza TEXT;              -- 'integradora' | 'referencial' | 'condicionante'
ALTER TABLE aristas ADD COLUMN resolucion_temporal TEXT; -- 'estatica' | 'dinamica' | 'indeterminada'
ALTER TABLE aristas ADD COLUMN subtipo TEXT;             -- p. ej. MODULA_APLICACION:suspende
ALTER TABLE aristas ADD COLUMN regla_parser TEXT;        -- 'R-ABS-03'; trazabilidad de qué regla disparó
ALTER TABLE aristas ADD COLUMN parser_version TEXT;
ALTER TABLE aristas ADD COLUMN estado TEXT;              -- 'activa' | 'suprimida' (corrección humana)
ALTER TABLE aristas ADD COLUMN derivada INTEGER;         -- 1 = regenerada desde texto en cada compilación
CREATE INDEX idx_aristas_alcance ON aristas(alcance, tipo);

CREATE TABLE referencias_no_resueltas (  -- alimenta detectar_vacios
  id TEXT PRIMARY KEY, origen_id TEXT, texto_referencia TEXT,
  motivo TEXT,                           -- 'norma_no_ingestada' | 'articulo_inexistente' | 'ambigua' | 'reglamento_pendiente'
  candidatos_json TEXT, regla_parser TEXT
);
```

**Tipos de arista nuevos.** La dirección expresa siempre la **semántica**, y `ancla_en` registra dónde vive el texto. Así, "art. 10 … salvo lo dispuesto en el art. 12" se guarda como `art.12 EXCEPCIONA art.10` con `ancla_en: destino`.

| Tipo | Semántica (origen → destino) | Alcance típico | Quién lo extrae |
|------|------------------------------|----------------|-----------------|
| `REMITE_A` (existente) | origen integra o reenvía a destino | ambos | parser |
| `EXCEPCIONA` | origen establece una excepción o regla especial frente a destino | intra principalmente | parser (candidato con marcador léxico) + LLM (clasificación) |
| `DEFINE_TERMINO` | origen define un término que usa destino | intra | se calcula en consulta (ver 2.5); se persiste solo si está verificado |
| `MODULA_APLICACION` | una disposición complementaria suspende, difiere, condiciona o fija régimen transitorio de destino. Subtipos: `suspende`, `difiere_vigencia`, `transitorio`, `interpreta_autenticamente` | intra | parser (verbos imperativos) + LLM (subtipo y fechas) |
| `DELIMITA_AMBITO` | origen fija el ámbito de aplicación de un contenedor ("Las disposiciones del presente Capítulo…") | intra → estructura | parser |
| `ENCARGA_REGLAMENTACION` | origen manda dictar un reglamento todavía inexistente | inter (pendiente) | parser |
| `RENUMERADO_COMO` | versión → versión del mismo linaje con otro número | intra | parser (hash) / LLM (similitud) |
| `CONDICIONA_INTERPRETACION` | sentencia → artículo (exequibilidad condicionada CO, interpretativa TC) | jurisprudencial | parser (fallo) + humano |
| `APARTA_PRECEDENTE`, `REITERA`, `CITA` | jurisprudencia → jurisprudencia | jurisprudencial | parser (cita) + LLM (tipo) |

**Archivos del vault para aristas intra-norma persistidas (D2):**

```yaml
# vault/aristas/intra/pe-ley-27444.md  (solo LLM/verificadas y supresiones)
---
entity_type: aristas_lote
alcance: intra_norma
norma_id: pe/ley/27444
aristas:
  - id: arista/intra/7c2e91a4
    origen_id: pe/ds/006-2026-jus/art/230@2026-05-01
    destino_id: pe/ds/006-2026-jus/art/229@2026-05-01
    tipo: EXCEPCIONA
    ancla_en: destino
    ancla_texto: "Los procedimientos especiales no pueden imponer condiciones menos favorables a los administrados"
    nivel_confianza: verificado_humano
  - id: arista/intra/4b0f33d1           # id determinista de una arista DERIVADA por el parser
    estado: suprimida                   # falso positivo corregido por humano; el compilador la omite
    motivo_supresion: "'sin perjuicio de' es cláusula de compatibilidad, no excepción"
    observacion_id: obs/01JF8Q…
---
```

**ID determinista de las aristas derivadas:** `arista/intra/<sha1(linaje_origen | destino | tipo | ancla_texto_normalizada)[:8]>`. Usa el linaje y no la versión, para que la supresión humana sobreviva a una nueva versión con el mismo texto de anclaje.

### 1.4 Jurisprudencia (extensión)

```yaml
---
entity_type: jurisprudencia
id: pe/jur/tc/02050-2002-aa-tc
organo: Tribunal Constitucional
organo_codigo: pe-tc                     # NUEVO: catálogo controlado (ver 3.1)
tipo_pronunciamiento: sentencia          # | precedente_vinculante | pleno_casatorio | doctrina_jurisprudencial
                                         # | precedente_observancia_obligatoria | resolucion_administrativa
fuerza_vinculante: doctrina_jurisprudencial   # | erga_omnes | obligatoria_sede_administrativa | persuasiva
ambito_vinculante: nacional
expediente: "02050-2002-AA/TC"
fecha_hechos: null                       # NUEVO: tempus regit actum (opcional; LLM o humano)
fecha_resolucion: "2003-04-16"
fecha_publicacion: null                  # NUEVO: los precedentes vinculan desde la publicación
fundamentos_vinculantes: []              # NUEVO: p. ej. ["FJ 8", "FJ 12"] en precedentes TC
estado_doctrina: vigente                 # | apartada | modificada (calculado vía APARTA_PRECEDENTE)
url_fuente: "https://…"
hash_fuente: "sha256:…"
texto_redistribuible: true               # false si se obtuvo con cuenta de suscriptor
citas_articulos:                         # NUEVO: sustituye articulos_vinculados (ver 3.4)
  - numeracion_citada: "artículo 230 de la Ley N° 27444"
    articulo_version_id: pe/ley/27444/art/230@2001-10-11   # versión EFECTIVAMENTE interpretada
    linaje_id: pe/ley/27444/prov/230
    efecto: INTERPRETA
    fundamentos: ["FJ 8"]
    nivel_confianza: parser
regla_literal: null                      # texto oficial de la regla vinculante (verbatim), si existe
ratio_decidendi_resumen: >               # antes 'ratio_decidendi'; es SÍNTESIS, no texto oficial
  Los principios del derecho penal son aplicables, con matices, al derecho administrativo sancionador.
ratio_nivel_confianza: verificado_humano
---
```

```sql
CREATE TABLE jur_citas (                     -- índice; reemplaza el escaneo en query_contexto_articulo
  jur_id TEXT, articulo_version_id TEXT, linaje_id TEXT,
  efecto TEXT, fundamentos_json TEXT, numeracion_citada TEXT,
  nivel_confianza TEXT,
  PRIMARY KEY (jur_id, articulo_version_id, efecto)
);
CREATE INDEX idx_jurcitas_linaje ON jur_citas(linaje_id);

CREATE TABLE jur_continuidad (               -- DERIVADA: ¿la interpretación sigue aplicando a versiones posteriores?
  jur_id TEXT, linaje_id TEXT,
  version_interpretada_id TEXT, version_posterior_id TEXT,
  continuidad TEXT,                          -- 'texto_identico' | 'cambio_menor' | 'cambio_sustancial' | 'derogado' | 'sin_comprobar'
  similitud REAL, nivel_confianza TEXT,
  PRIMARY KEY (jur_id, version_posterior_id)
);
```

### 1.5 Wiki

```yaml
---
entity_type: wiki
id: wiki/tasas-de-interes-pe
slug: tasas-de-interes-pe
titulo: Regulación de las tasas de interés en el Perú
jurisdicciones: [pe]
materias: [materia/financiero/sistema-financiero-sbs, materia/financiero/consumidor-financiero]
alias_consulta: ["tasas de interés", "interés moratorio", "usura", "TEA", "interés convencional"]
fecha_corte: "2026-12-12"            # fecha jurídica del análisis (valid time)
generado_en: "2026-12-12T15:02:11Z"  # cuándo se escribió (transaction time)
estado: publicada                    # borrador | publicada | requiere_revision | archivada
nivel_confianza: llm                 # el de la prosa; las citas tienen el suyo
revision_id: rev-20261212-8f3a       # última revision confirmada
dependencias:                        # MANIFIESTO generado; lo mantiene el writer, no el humano
  - { target_id: pe/ley/26702/art/9@1996-12-10, linaje_id: pe/ley/26702/prov/9, hash: "sha256:…", rol: marco }
  - { target_id: pe/cc/1984/art/1243@1984-11-14, linaje_id: pe/cc/1984/prov/1243, hash: "sha256:…", rol: marco }
  - { target_id: pe/jur/…, rol: jurisprudencia }
---
```

```sql
CREATE TABLE wiki (id TEXT PRIMARY KEY, slug TEXT, titulo TEXT, estado TEXT, estado_calculado TEXT,
                   fecha_corte TEXT, generado_en TEXT, nivel_confianza TEXT,
                   jurisdicciones_json TEXT, materias_json TEXT, alias_json TEXT, contenido_md TEXT, payload_json TEXT);
CREATE TABLE wiki_citas (wiki_id TEXT, target_id TEXT, linaje_id TEXT, hash_citado TEXT, rol TEXT, seccion TEXT);
CREATE TABLE wiki_alertas (wiki_id TEXT, target_id TEXT,
                           motivo TEXT,   -- 'version_nueva' | 'derogado' | 'hash_distinto' | 'nueva_jurisprudencia'
                                          -- | 'precedente_apartado' | 'nueva_antinomia' | 'observacion_alerta_vigencia'
                           detalle TEXT, detectado_en TEXT);
CREATE VIRTUAL TABLE wiki_fts USING fts5(id UNINDEXED, titulo, alias, contenido_md,
                                         tokenize='unicode61 remove_diacritics 2');
```

### 1.6 Observaciones

```yaml
# Local:   ~/.iusgraph/observaciones/<target-slug>/<obs-id>.md   (o $IUSGRAPH_HOME/observaciones; fuera del repo)
# Pública: vault/observaciones/<target-slug>/<obs-id>.md       (solo vía proposals/ + PR)
---
entity_type: observacion
id: obs/01JF8Q7Z3K9W2M4T6V8X0YB1CD        # ULID: ordenable, sin colisiones entre máquinas
target_id: pe/ds/006-2026-jus/art/230@2026-05-01
target_tipo: articulo                      # norma | articulo | arista | jurisprudencia | wiki | antinomia | estructura
linaje_id: pe/ley/27444/prov/230           # ancla estable; la observación sigue al linaje
target_fragmento: "num. 4"                 # opcional
target_hash: "sha256:…"                    # hash del target cuando se escribió; detecta deriva
tipo: practica_regulatoria                 # practica_regulatoria | critica_doctrinal | alerta_vigencia
                                           # | correccion_grafo | nota_personal | (ext.) advertencia_aplicacion
autor: dario                               # handle configurado; nunca email
fecha: "2026-12-12T15:10:00-05:00"
nivel_confianza: observacion_humana        # fijo; el validador lo exige
vigente: true
visibilidad: local                         # local | publica
origen: usuario_local                      # usuario_local | propuesta_comunitaria
proposal_id: null                          # si entró o salió por proposals/
sustituye_a: null                          # las ediciones crean una obs nueva (append-only)
ambito_temporal: { desde: "2024-01-01", hasta: null }   # validez de la práctica o criterio
proceso_id: rev-20261212-8f3a              # qué revisión o ingesta la originó
fuentes: ["Oficio SBS N° …", "Exp. …"]     # opcional
accion_solicitada:                         # solo para correccion_grafo: parche estructurado
  op: suprimir_arista                      # suprimir_arista | cambiar_tipo | corregir_vigencia | relinkear
  arista_id: arista/intra/4b0f33d1
etiquetas: [sbs, tipicidad-reglamentaria]
texto_literal_usuario: true                # el cuerpo son palabras del humano; si el LLM estructuró, va en 'resumen_llm'
resumen_llm: null
---

En la práctica, la SBS sostiene que puede tipificar por reglamento al amparo de la habilitación del art. 361 de la Ley 26702…
```

```sql
-- Se crea en iusgraph.db (públicas) y en iusgraph.local.db (locales); el MCP hace ATTACH de la local.
CREATE TABLE observaciones (
  id TEXT PRIMARY KEY, target_id TEXT, target_tipo TEXT, linaje_id TEXT, target_fragmento TEXT,
  target_hash TEXT, tipo TEXT, autor TEXT, fecha TEXT, vigente INTEGER, visibilidad TEXT, origen TEXT,
  proposal_id TEXT, sustituye_a TEXT, ambito_desde TEXT, ambito_hasta TEXT, proceso_id TEXT,
  estado_anclaje TEXT,          -- DERIVADO: 'vigente' | 'target_actualizado' | 'target_eliminado'
  contenido_md TEXT, payload_json TEXT
);
CREATE INDEX idx_obs_target ON observaciones(target_id);
CREATE INDEX idx_obs_linaje ON observaciones(linaje_id);

CREATE TABLE revisiones (       -- auditoría HITL; las locales van en iusgraph.local.db
  id TEXT PRIMARY KEY, proceso TEXT, objetos_json TEXT, preparado_en TEXT, confirmado_en TEXT,
  revisor TEXT, decision TEXT,  -- aprobar | rechazar | aprobar_con_cambios | diferir
  respuesta_observaciones TEXT, -- con_observaciones | sin_observaciones | diferido
  observaciones_json TEXT, canal TEXT  -- mcp_elicitation | mcp_dos_pasos | cli
);
```

`NIVELES_CONFIANZA = {"parser", "llm", "verificado_humano", "observacion_humana"}`. El validador acepta `observacion_humana` solo en `entity_type: observacion`, y la exige siempre ahí.

### 1.7 Qué se publica y dónde

| Artefacto | Normas, artículos, aristas, jurisprudencia | Wiki | Observaciones públicas | Observaciones locales | Revisiones |
|-----------|:--:|:--:|:--:|:--:|:--:|
| `vault/` (git) | ✅ | ✅ | ✅ | ❌ | ❌ (resumen en la propuesta) |
| `dist/dataset/*.parquet` (HF) | ✅ | ✅ | ✅ (`observaciones.parquet` separado) | ❌ | ❌ |
| `dist/iusgraph.db` | ✅ | ✅ | ✅ | ❌ | ❌ |
| `~/.iusgraph/iusgraph.local.db` | — | — | — | ✅ | ✅ |
| Visor estático web | ✅ | ✅ | ✅ (panel aparte, nunca mezclado con el texto) | ❌ | ❌ |

Control de CI: el job de publicación falla si cualquier fila de `dist/` tiene `visibilidad = 'local'` o si existe la ruta `~/.iusgraph` dentro del árbol del repo.

---

## 2. Relaciones intra-norma

### 2.1 Representación visual sin saturar

- **Grafo de normas (vista por defecto):** sin aristas intra. Cada nodo de norma muestra una insignia con el conteo, por ejemplo `↻ 143 remisiones internas · 12 excepciones`.
- **Al abrir una norma**, se muestra un panel de articulado: árbol `Título > Capítulo > Artículo` ordenado por `orden_documento`, con las aristas intra dibujadas como arcos sobre el árbol (estilo *arc diagram*). Escala mejor que un grafo de fuerzas con cientos de nodos y conserva la lectura secuencial que espera un abogado.
- Filtros por tipo (`EXCEPCIONA` y `MODULA_APLICACION` activos por defecto; `REMITE_A` referencial oculto) y por `nivel_confianza`.
- `DEFINE_TERMINO` no se dibuja como arista: aparece al pasar el cursor sobre un término definido dentro del texto del artículo.

### 2.2 Gramática determinista (parser)

Arquitectura del extractor en `src/iusgraph/intra/`:

```
texto oficial ─► limpieza (separa notas editoriales SPIJ/SUIN, marca bloques citados)
             ─► modelo de documento (unidades ordenadas + ruta_estructural + alias de la norma)
             ─► lexer de referencias (regex por jurisdicción) ─► AST Ref
             ─► resolver(Ref, unidad_actual, fecha_texto) ─► destino | candidatos | no_resuelta
             ─► clasificador léxico de tipo (cue lexicon) ─► arista derivada (parser) o candidato LLM
```

```python
@dataclass
class Ref:
    unidad: Literal["articulo", "numeral", "inciso", "literal", "paragrafo", "disposicion", "estructura", "norma"]
    numeros: list[str]            # rango expandido: "10 al 15" → ["10", …, "15"]
    fragmentos: list[str]         # ["num. 2", "lit. b"] de lo más fino a lo más grueso
    deixis: Literal["absoluta", "presente", "anterior", "siguiente", "precedentes"] = "absoluta"
    contenedor: Literal["misma_norma", "norma_externa", "alias", "indeterminado"] = "misma_norma"
    norma_externa: str | None = None   # "Ley N° 26702" o alias "la Ley"
    span: tuple[int, int] = (0, 0)
    regla: str = ""
```

**Familias de reglas (todas con ID de regla para trazabilidad y tests):**

| Regla | Patrón (ejemplos reales) | Resolución |
|-------|--------------------------|------------|
| R-ABS | "artículo 140", "artículo 17-A", "artículo 3 bis", "Art. 2°" | número → unidad de la misma norma vigente a `fecha_texto` |
| R-FRAG | "numeral 2 del artículo 140", "inciso c) del numeral 3 del artículo 5", "literal b) del artículo 2", "numeral 248.4" (forma decimal LPAG) | destino = artículo; `destino_fragmento` = cadena de fragmentos |
| R-RANGO | "artículos 10 al 15", "del artículo 10 al 15", "artículos 10, 12 y 15", "numerales 1, 2 y 4 del artículo 3" | expansión a N aristas; los rangos sobre artículos `-A` se expanden según `orden_documento`, no aritméticamente |
| R-DEIX | "el presente artículo", "el artículo anterior/precedente/siguiente", "los artículos precedentes", "el numeral anterior", "el inciso precedente" | por `orden_documento`. "el numeral anterior" se resuelve **dentro de la unidad actual** (requiere segmentar numerales); si hay listas anidadas, se marca `ambigua` |
| R-ESTR | "el presente Capítulo/Título/Sección", "la presente Ley/Decreto Legislativo/norma", "el Título Preliminar" | destino = `estructura.id` o la norma; la expansión a artículos ocurre en consulta |
| R-DISP | "la Primera Disposición Complementaria Final", "la Única Disposición Complementaria Derogatoria", "la Segunda Disposición Complementaria Transitoria del presente Decreto Legislativo" | slug `dcf-primera`, `dcd-unica`, … (alineado con `DISP_TIPO_SLUG`) |
| R-TP | "artículo IV del Título Preliminar", "numeral 1.1 del artículo IV" | número romano dentro del contenedor TP (evita colisión con el art. 4) |
| R-EXT | "artículo 5 de la Ley N° 26702", "artículo 1243 del Código Civil" | **inter**. Si el contenedor es un alias ("la Ley"), se resuelve vía `definiciones.es_alias_normativo` |
| R-ALIAS | "en adelante, la Ley", "Ley: Ley N° 29733, Ley de Protección de Datos Personales" (glosario de reglamentos) | crea alias; **se resuelve antes** que R-EXT para toda la norma |
| R-REGL | "el Reglamento de la presente Ley", "mediante decreto supremo se aprobarán…" | `ENCARGA_REGLAMENTACION` hacia placeholder; si no existe → `referencias_no_resueltas.motivo = 'reglamento_pendiente'` |

**Lexicón de clasificación determinista** (se aplica a la oración que contiene la referencia):

| Marcador | Tipo sugerido | Confianza |
|----------|---------------|-----------|
| "salvo lo dispuesto en", "con excepción de lo previsto en", "exceptúase de", "no es de aplicación … lo dispuesto en", "por excepción" | `EXCEPCIONA` (con `ancla_en` según quién contiene la frase) | `parser` |
| "sin perjuicio de lo dispuesto en" | `REMITE_A` con `fuerza: referencial`. **No** es excepción; es una cláusula de compatibilidad (falso positivo clásico) | `parser` |
| "conforme a", "de acuerdo con", "según lo previsto en", "en los términos del" | `REMITE_A` `fuerza: integradora` | `parser` |
| "a que se refiere el", "mencionado en el", "señalado en el" | `REMITE_A` `fuerza: referencial` | `parser` |
| "para efectos de(l)", "entiéndase por", "se entiende por" | `DEFINE_TERMINO` o `DELIMITA_AMBITO` | `parser` |
| "suspéndase", "difiérase", "entra en vigencia", "en tanto no se apruebe", "excepcionalmente, durante" (en disposiciones complementarias) | `MODULA_APLICACION` (subtipo provisional) | `parser` candidato → LLM fija subtipo y fechas |
| "las disposiciones del presente Capítulo se aplican" | `DELIMITA_AMBITO` | `parser` |
| sin marcador o con varios marcadores en conflicto | `REMITE_A` + `requiere_clasificacion: true` | → LLM |

### 2.3 Casos borde reales que el parser debe cubrir (golden set)

1. **Bloques citados en disposiciones modificatorias (PE).** *"Modifícase el artículo 5 de la Ley N° 26702, conforme al texto siguiente: 'Artículo 5.- … conforme al artículo 4…'"*. El `Artículo 5.-` citado **no** es un artículo del decreto legislativo, y "artículo 4" dentro de la cita es intra-norma **de la Ley 26702**, no del DL. El limpiador detecta el bloque (entrecomillado tras "texto siguiente", "en los términos siguientes", "redacción siguiente") y cambia el contexto de norma. Hoy `ARTICULO_RE` (multilínea, `^Artículo`) segmentaría ese bloque como artículo propio.
2. **TUO con referencias viejas.** El art. 247.2 del TUO 2019 remite al "artículo 248"; el mismo texto en el TUO 2026 (art. 229.2) remite al "artículo 230". Las referencias se resuelven **contra la numeración de la versión que las contiene**, nunca contra la numeración vigente al consultar. Si un TUO dejó por error una referencia a la numeración anterior (ocurre), el resolver encuentra un destino cuyo contenido no casa con la ruta estructural esperada y lo marca `ambigua`.
3. **Remisiones inter-norma a numeración de TUO.** Una norma de 2010 que cita "el artículo 230 de la Ley N° 27444" apunta al linaje `prov/230`, que en 2019 se llamaba 248. El resolver usa `fecha_texto` (publicación del texto de origen), resuelve a la versión vigente en esa fecha y guarda el `linaje_id`. Si la remisión es **estática o dinámica** queda `indeterminada` por defecto: es una cuestión interpretativa (LLM propone, humano decide).
4. **Reglamentos con alias.** En un DS reglamentario, "el artículo 5 de la Ley" apunta a la ley reglamentada por el alias del glosario (R-ALIAS), no a la ley en general.
5. **Notas editoriales SPIJ.** Las líneas `(*) Artículo modificado por…`, `CONCORDANCIAS:` y `(**)` contienen citas que no son texto normativo. Se extraen a `notas_editoriales` y, como mucho, producen aristas con `fuente: nota_editorial`, nunca intra-norma.
6. **Colombia: "inciso" ≠ Perú: "inciso".** En técnica legislativa colombiana, *inciso* es un párrafo (inciso 2 = segundo párrafo del artículo); las enumeraciones son *numerales* y *literales*, y existen *parágrafos* (`Parágrafo 1°`, `Parágrafo transitorio`). En Perú, *inciso* es un ítem enumerado. La gramática y el segmentador de fragmentos **son por jurisdicción**.
7. **Colombia: numeración decimal del DUR.** El Decreto 2555 de 2010 usa "artículo 2.31.1.1.1" (parte.libro.título.capítulo.artículo). El número codifica la ruta estructural. "el presente Libro" se resuelve con el prefijo numérico. R-ABS debe aceptar números con varios puntos sin confundirlos con el decimal de numeral peruano ("248.4"). Se distinguen por jurisdicción y por la palabra que precede ("artículo" frente a "numeral").
8. **Colombia: notas de vigencia SUIN.** Los textos de SUIN-Juriscol intercalan notas tipo "Modificado por el art. X de la Ley Y" y "Declarado EXEQUIBLE por la Corte Constitucional mediante Sentencia C-…". Se separan del texto igual que en el caso 5, pero son una **fuente valiosa** de aristas inter (`MODIFICA`, `CONDICIONA_INTERPRETACION`) con `fuente: nota_editorial` y confianza `parser`.
9. **"Artículo único" y artículos de aprobación de TUO.** El DS que aprueba un TUO tiene "Artículo 1.- Aprobación" y luego anexa el TUO con su propia numeración desde 1. El segmentador debe reconocer el anexo como **otra norma lógica** (el texto de la ley sistematizada) y no mezclar numeraciones.
10. **Vigencia diferida o territorial.** Disposiciones del tipo "la presente Ley entra en vigencia al día siguiente de la publicación de su Reglamento", o la implementación progresiva por distrito judicial del Código Procesal Penal (DL 957). El parser solo marca el candidato `MODULA_APLICACION:difiere_vigencia`. La fecha efectiva depende de otra norma o de un calendario y la resuelve el LLM con verificación humana.
11. **Derogación genérica.** "Derógase o déjase sin efecto toda disposición que se oponga a la presente Ley" no tiene destino resoluble. Se registra en `referencias_no_resueltas.motivo = 'derogacion_generica'`, nunca como arista. Es materia prima para antinomias, no para el grafo.

### 2.4 Qué queda para la capa LLM (siempre a `proposals/`, siempre con ancla verificada)

- Clasificar las referencias con `requiere_clasificacion` o con marcadores en conflicto.
- **Excepciones tácitas** sin remisión textual (lex specialis interna: un artículo regula un supuesto particular que contradice la regla general de otro). Producen `EXCEPCIONA` con `ancla_en: ninguna`.
- Fijar el subtipo y las fechas de `MODULA_APLICACION`.
- Decidir si una remisión es estática o dinámica.
- Resolver deixis ambigua (listas anidadas) y elegir entre candidatos múltiples que devolvió el resolver.
- Decidir qué definiciones son **relevantes** para un artículo (no basta la coincidencia léxica).

**Validación anti-alucinación** (validador, determinista): toda arista `llm` intra-norma debe traer `ancla_texto`. Si `ancla_en ≠ ninguna`, ese texto debe aparecer **literalmente** (tras normalizar espacios y comillas) en `contenido_md` de la versión origen o destino. Si no aparece, la propuesta se rechaza al crearse en staging.

### 2.5 Definiciones: calcular en consulta en lugar de materializar

"Entidad", "administrado" o "autoridad" están definidos en el Título Preliminar de la LPAG y aparecen en cientos de artículos. Materializar `DEFINE_TERMINO` produciría miles de aristas de poco valor. En su lugar:

1. El parser llena `definiciones` (término, variantes, ámbito). Detecta artículos con rótulo "Definiciones", "Glosario", "Términos", "Abreviaturas", o encabezados del tipo "Para efectos de la presente Ley, se entiende por:" seguidos de una enumeración `Término: …` o `Término.- …`.
2. En consulta (`obtener_contexto_articulo`), se tokeniza el artículo y se cruzan los términos con `definiciones` del mismo ámbito (norma, título o capítulo), que sigue vigente a `fecha`.
3. Solo se persisten como arista `DEFINE_TERMINO` las verificadas por un humano o las de ámbito restringido (capítulo o artículo), que son pocas y relevantes.

### 2.6 Expansión automática de contexto en el MCP

`obtener_contexto_articulo` gana el parámetro `expandir` (por defecto `"esencial"`) y un presupuesto `max_chars`. La expansión es un BFS con prioridades, resuelto a la `fecha` pedida:

| Prioridad | Qué trae | Dirección | Profundidad |
|-----------|----------|-----------|-------------|
| P1 | `EXCEPCIONA` en ambos sentidos | entrante y saliente | 2 (la excepción de la excepción) |
| P2 | `MODULA_APLICACION` vigente a `fecha` (suspensiones, transitorias) | entrante | 1 |
| P3 | Definiciones usadas en el artículo (cálculo de 2.5) | — | 1 |
| P4 | `DELIMITA_AMBITO` del contenedor estructural del artículo ("las disposiciones del presente Capítulo…") | entrante vía `estructura` | 1 |
| P5 | `REMITE_A` con `fuerza: integradora` | saliente | 2 |
| P6 | `REMITE_A` con `fuerza: referencial` | saliente | 1, solo si queda presupuesto |

Salida (fragmento):

```json
{
  "articulo": { "id": "pe/ds/006-2026-jus/art/229@2026-05-01", "…": "…" },
  "contexto_expandido": [
    { "id": "pe/ds/006-2026-jus/art/230@2026-05-01", "motivo": "REMITE_A integradora desde 229.2",
      "ruta": ["229 → 230"], "prioridad": "P5", "nivel_confianza": "parser", "incluye_texto": true },
    { "id": "pe/ley/27444/art/I@2026-05-01", "motivo": "define 'entidad' (usado 3 veces)",
      "prioridad": "P3", "fragmento": "num. 1", "incluye_texto": "solo_fragmento" }
  ],
  "completitud": {
    "truncado_por_presupuesto": false,
    "referencias_no_resueltas": [
      { "texto": "leyes especiales, incluyendo los tributarios", "motivo": "ambigua" }
    ],
    "advertencias": ["Existe 1 observación local de tipo alerta_vigencia sobre este linaje"]
  },
  "observaciones": [ { "id": "obs/01JF…", "tipo": "practica_regulatoria", "visibilidad": "local", "…": "…" } ]
}
```

`completitud` es obligatorio en la salida: el cliente debe poder decir "esta respuesta no incluye X porque no está ingestado", en vez de responder como si el contexto estuviera completo.

---

## 3. Jurisprudencia

### 3.1 Catálogo de órganos (inicial)

| `organo_codigo` | Órgano | Tipo vinculante relevante | Formato de expediente (regex en parser) |
|-----------------|--------|---------------------------|----------------------------------------|
| `pe-tc` | Tribunal Constitucional | precedente vinculante (Código Procesal Constitucional), doctrina jurisprudencial | `\d{5}-\d{4}-(PI|AA|HC|HD|PA|PC|CC|AI|Q)/TC` |
| `pe-cs-pleno` | Corte Suprema, plenos casatorios | precedente judicial (art. 400 CPC) | `(Casación|Cas\.)\s*N[°º]?\s*\d+-\d{4}-[A-Za-zÁ-ú ]+` |
| `pe-tf` | Tribunal Fiscal | jurisprudencia de observancia obligatoria (art. 154 del Código Tributario) | `RTF\s*N[°º]?\s*\d+-\d+-\d{4}` |
| `pe-indecopi-sala` | Salas del Tribunal del Indecopi | precedente de observancia obligatoria | `Resoluci[óo]n\s*N[°º]?\s*\d+-\d{4}/[A-Z\-]+-INDECOPI` |
| `pe-sbs` / `pe-smv-tribunal` | SBS, Tribunal Administrativo SMV | resolución administrativa / criterio | específico por órgano |
| `co-cc` | Corte Constitucional (CO) | C- (exequibilidad, erga omnes), SU- (unificación), T- (tutela) | `(C|T|SU)-\d{3,4}(?:/|\s+de\s+)\d{2,4}` |
| `cl-tc`, `cl-cs` | Tribunal Constitucional y Corte Suprema (CL) | — | Rol N° … |

El catálogo vive en `models.py` como `ORGANOS_JURISPRUDENCIA` con `fuerza_vinculante_default` por tipo de pronunciamiento.

### 3.2 Flujo de ingesta

```
1. descubrimiento ─ conector (SPIJ buscar_jurisprudencia, portal TC, El Peruano, RTF, Indecopi, SUIN, BCN)
                    o seguimiento: arista nueva / wiki que menciona un expediente no ingestado
2. obtención      ─ conector del servidor (D4) → raw/jur/<organo>/<expediente>.{pdf,html,txt} + hash + url + fecha_consulta
3. extracción determinista (parser):
     · metadatos: expediente, órgano, fechas, tipo de pronunciamiento (encabezados: "PRECEDENTE VINCULANTE",
       "PLENO CASATORIO", "observancia obligatoria")
     · fundamentos numerados (FJ 1..n) y la parte resolutiva ("HA RESUELTO", "FALLA", "RESUELVE")
     · citas a normas y artículos con la gramática de 2.2 (R-EXT), incluida la mención explícita del
       instrumento de numeración ("artículo 248 del TUO de la LPAG aprobado por DS 004-2019-JUS")
     · efecto preliminar por la parte resolutiva: "declarar FUNDADA la demanda de inconstitucionalidad" →
       DECLARA_INCONSTITUCIONAL; "inaplicar" → INAPLICA_CONTROL_DIFUSO; "EXEQUIBLE … en el entendido de que"
       → CONDICIONA_INTERPRETACION (se guarda el condicionamiento literal)
4. anclaje bitemporal (3.4) → articulo_version_id + linaje_id por cada cita
5. capa LLM (cliente MCP o semantic_extractor, a proposals/):
     · ratio_decidendi_resumen (nivel llm), fecha_hechos si no es explícita
     · clasificación INTERPRETA frente a CITA (obiter) por fundamento
     · relación con otros pronunciamientos: REITERA / APARTA_PRECEDENTE
6. revisión humana (D5): preparar → observaciones → confirmar
7. efectos derivados al compilar: jur_citas, jur_continuidad, estado_doctrina, wiki_alertas
```

**Texto completo y licencia.** El art. 9 del DL 822 excluye de protección por derecho de autor los textos oficiales legislativos, administrativos y judiciales. Aun así, el texto obtenido **con cuenta de suscriptor** de un servicio se marca `texto_redistribuible: false`: se usa localmente para la extracción y no se publica en `dist/`. Lo publicado son los metadatos, las citas, `regla_literal` cuando proviene de una publicación oficial gratuita (El Peruano) y los resúmenes marcados como tales.

**Separación texto oficial / síntesis:** `regla_literal` (verbatim, por ejemplo el enunciado del precedente de observancia obligatoria tal como se publicó) frente a `ratio_decidendi_resumen` (síntesis). El campo actual `ratio_decidendi` se renombra para que no se confunda con texto oficial. El validador exige que `regla_literal` aparezca en el texto fuente con el `hash_fuente` registrado.

### 3.3 Vinculación a la wiki

La wiki no se vincula a mano con la jurisprudencia. Al compilar, toda sentencia cuyo `linaje_id` está en `wiki.dependencias` aparece como candidata para la sección *Jurisprudencia* de esa página. Si es posterior a `generado_en`, la wiki recibe la alerta `nueva_jurisprudencia`. Si un precedente citado pasa a `estado_doctrina: apartada`, recibe `precedente_apartado`.

### 3.4 Bitemporalidad: sentencia sobre versión derogada frente a vigente

**Principio:** se registra lo que la sentencia **efectivamente interpretó** (la versión), y la vigencia de esa interpretación en el tiempo se **calcula** por linaje.

**Algoritmo de anclaje** (determinista, por cada cita):

1. Si la sentencia nombra el instrumento de numeración ("TUO aprobado por DS 004-2019-JUS"), se usa esa numeración.
2. Si no, se usa la numeración vigente a `fecha_resolucion`. Es la que cita el tribunal, aunque aplique otra versión a los hechos.
3. Se resuelve a `articulo_version`: si existe `fecha_hechos` **y** la sentencia aplica la norma a los hechos (no la enjuicia en abstracto), la versión vigente a `fecha_hechos`; si no, la vigente a `fecha_resolucion`.
4. Se guarda `articulo_version_id` + `linaje_id` + `numeracion_citada` literal.

**Cálculo de continuidad** (`jur_continuidad`) para cada versión posterior del mismo linaje:

| Resultado | Condición | Presentación en el MCP |
|-----------|-----------|------------------------|
| `texto_identico` | `hash_contenido` igual (aunque cambie el número) | "Interpretación aplicable al texto vigente (art. 230 TUO 2026 = art. 248 TUO 2019)". Confianza `parser` |
| `cambio_menor` | similitud ≥ 0,9 y sin cambios en verbos deónticos ni en cifras | "Probablemente aplicable; el texto cambió levemente". Confianza `llm` hasta verificación |
| `cambio_sustancial` | resto | "Interpretación histórica: aplica a hechos ocurridos entre {desde} y {hasta}" |
| `derogado` | linaje sin versión vigente | "Interpretación de norma derogada; relevante por ultractividad o hechos pasados" |

**Ejemplo corregido:** la STC 02050-2002-AA/TC (2003) se ancla a `pe/ley/27444/art/230@2001-10-11`, que es el texto original. La continuidad se calcula entonces hacia 246 (TUO 2017), 248 (TUO 2019) y 230 (TUO 2026). Como el texto de tipicidad cambió con el DL 1272 (2016), la continuidad hacia las versiones posteriores sale `cambio_sustancial` en ese numeral, y el MCP lo dice en vez de presentar la sentencia como si interpretara el texto actual.

**Efectos que generan versiones nuevas:** `DECLARA_INCONSTITUCIONAL` total cierra la versión (`vigente_hasta` = día anterior al efecto de la publicación) y crea una versión con `estado: INCONSTITUCIONAL`. Una inconstitucionalidad parcial (expulsión de una frase) crea una versión con `texto_reconstruido: true, causa_version.fuente_id: <jur>`, que **siempre** requiere verificación humana contra la publicación oficial del texto resultante. `INAPLICA_CONTROL_DIFUSO` tiene efecto inter partes y no versiona nada. `CONDICIONA_INTERPRETACION` tampoco versiona, pero el condicionamiento literal aparece pegado al artículo en toda consulta.

---

## 4. Wiki jurídica viva

### 4.1 Flujo (opt-in)

```
usuario pregunta ─► consultar_concepto (solo lectura) ─► respuesta + vacíos + acciones_sugeridas
                                                         (incluye "wiki_preparar" como OFERTA, nunca ejecutada)
usuario: "sí, conviértelo en wiki" ─► wiki_preparar ─► esqueleto determinista + diff + puntos_de_revision
cliente escribe la síntesis (llm)  ─► wiki_preparar(…, sintesis={…}) ─► preview final
cliente PREGUNTA por observaciones ─► confirmar_revision(…, respuesta_observaciones, observaciones[])
                                    ─► escribe vault/wiki/<slug>.md (o proposals/wiki/ si es para PR)
```

`consultar_concepto` **nunca** escribe. Si `permitir_fuentes_externas=true`, puede traer normas faltantes vía conectores a una **caché efímera** (`~/.iusgraph/cache/`) para responder. Esas normas salen marcadas `origen: fuente_externa_no_ingestada`, y la respuesta sugiere `ingesta_preparar` para persistirlas, también bajo HITL.

### 4.2 Estructura del archivo y preservación

Las secciones se delimitan con comentarios HTML, que Obsidian no muestra:

```markdown
<!-- iusgraph:section id="marco-normativo" managed="true" origen="parser" hash="sha256:a1…" -->
## Marco normativo vigente (al 2026-12-12)
- [[pe-ley-26702/art-9|Art. 9 Ley 26702]] — `pe/ley/26702/art/9@1996-12-10` · libertad de tasas en el sistema financiero
- [[pe-cc-1984/art-1243|Art. 1243 Código Civil]] — `pe/cc/1984/art/1243@1984-11-14` · tasa máxima fuera del sistema financiero
<!-- /iusgraph:section -->

<!-- iusgraph:section id="evolucion" managed="true" origen="parser" hash="…" -->
## Evolución normativa
| Fecha | Hito | ID |
<!-- /iusgraph:section -->

<!-- iusgraph:section id="sintesis" managed="true" origen="llm" hash="…" -->
## Síntesis
…prosa del cliente LLM; las citas literales van en bloque `> [!cita] pe/…@…` y se validan…
<!-- /iusgraph:section -->

<!-- iusgraph:section id="jurisprudencia" managed="true" origen="parser" hash="…" -->
<!-- iusgraph:section id="antinomias" managed="true" origen="parser" hash="…" -->

<!-- iusgraph:section id="observaciones" managed="render" hash="…" -->
## Observaciones
(render de las entidades `observacion` con target en esta wiki o en sus dependencias; la fuente de verdad son los archivos de observación)
<!-- /iusgraph:section -->

<!-- iusgraph:section id="notas-libres" managed="false" -->
## Notas del autor
(texto humano libre: el writer JAMÁS lo toca)
<!-- /iusgraph:section -->
```

**Reglas del writer (`wiki/writer.py`):**

1. Solo reescribe secciones `managed="true"` o `managed="render"`.
2. Antes de reescribir una sección gestionada, recalcula el hash de su contenido actual. Si difiere del `hash` del marcador (un humano la editó), **no la sobrescribe**: deja la versión nueva como propuesta (`proposals/wiki/<slug>-<rev>.md` con diff) y lo reporta en `puntos_de_revision`.
3. Si alguien escribió dentro de la sección `render` de observaciones, el writer extrae ese texto a un **borrador de observación** (`tipo: nota_personal`, `visibilidad: local`) antes de re-renderizar, y lo reporta. Nada se pierde.
4. Las secciones `managed="false"` y cualquier texto fuera de marcadores se copian byte a byte.
5. Las citas literales (`> [!cita] <id>`) deben ser una subcadena exacta del `contenido_md` del ID citado. Si no lo son, el validador falla. La prosa LLM nunca puede "citar" una paráfrasis.
6. `dependencias` se regenera desde los wikilinks y bloques `[!cita]` de las secciones gestionadas, sin edición manual.

### 4.3 Detección de `requiere_revision` (incremental)

Al compilar, para cada wiki y cada dependencia se generan alertas en `wiki_alertas`:

- `version_nueva`: hay una versión del linaje con `vigente_desde > fecha_corte`.
- `derogado`: la versión citada tiene `vigente_hasta ≤ hoy` y no hay sucesora.
- `hash_distinto`: el ID citado existe pero su `hash_contenido` ≠ `hash` en dependencias (corrección o fe de erratas).
- `nueva_jurisprudencia`, `precedente_apartado`, `nueva_antinomia`.
- `observacion_alerta_vigencia`: hay una observación `alerta_vigencia` vigente sobre una dependencia.

`estado_calculado = 'requiere_revision'` si hay alertas. Esto ocurre **en la base compilada** y no modifica el `.md`, porque compilar no debe escribir en `vault/`. `iusgraph wiki check --marcar` sí escribe `estado: requiere_revision` en el frontmatter, como acción explícita y versionada en git. El visor y el MCP muestran `estado_calculado`.

Para que sea incremental, `compiler.py` mantiene `dist/.estado_compilacion.json` con `{target_id: hash}` de la compilación anterior y solo recalcula alertas para wikis cuyas dependencias cambiaron. Con el volumen actual del vault esto es optimización; se vuelve necesario con corpus completos.

---

## 5. Contrato MCP

### 5.1 Herramientas de lectura (sin HITL)

| Tool | Inputs | Output clave |
|------|--------|--------------|
| `consultar_concepto` | `pregunta`, `jurisdicciones?`, `fecha?`, `max_chars=12000`, `permitir_fuentes_externas=false` | `normas[]`, `articulos[]` (con `contexto_expandido`), `jurisprudencia[]` (con `continuidad`), `antinomias[]`, `observaciones[]`, `wiki_existente?{id, estado_calculado, alertas}`, `vacios[]`, `completitud`, `acciones_sugeridas[]` |
| `obtener_contexto_articulo` *(extendida)* | actuales + `expandir: "ninguno"\|"esencial"\|"amplio"`, `max_chars`, `incluir_observaciones=true` | ver 2.6 |
| `obtener_subgrafo_norma` | `norma_id`, `fecha?`, `tipos?`, `min_confianza?` | `estructura` (árbol), `aristas_intra[]`, `definiciones[]`, `referencias_no_resueltas[]` |
| `detectar_vacios` | `consulta?` \| `materia_id?` \| `articulo_id?`, `jurisdiccion?` | `vacios[]: {tipo, descripcion, sugerencia_conector: {fuente, id_fuente?, query?}}` |
| `obtener_jurisprudencia` | `jur_id`, `incluir_continuidad=true` | entidad + `citas` ancladas + `continuidad[]` |
| `buscar_jurisprudencia` | `texto?`, `linaje_id?`, `organo_codigo?`, `fuerza_minima?`, `fecha?` | lista con `estado_doctrina` |
| `wiki_obtener` / `wiki_listar` | `slug` / `estado?`, `materia_id?` | contenido + `alertas[]` |
| `listar_observaciones` | `target_id`, `incluir_linaje=true`, `tipos?`, `visibilidad?`, `solo_vigentes=true` | `observaciones[]` con `estado_anclaje` |
| `listar_revisiones_pendientes` | — | revisiones preparadas sin confirmar y procesos de pipeline con `respuesta_observaciones: diferido` |

`acciones_sugeridas` es una **oferta**: el cliente debe presentarla al usuario y no ejecutarla. La descripción de la tool lo dice expresamente: *"No llames wiki_preparar a menos que el usuario lo pida o lo confirme."*

### 5.2 Herramientas de escritura (patrón HITL obligatorio)

| Tool `*_preparar` | Inputs | Qué prepara |
|-------------------|--------|-------------|
| `ingesta_preparar` | `fuente: "spij"\|"suin"\|"bcn"`, `id_fuente`, `destino: "vault"\|"proposals"` | descarga por conector, segmenta, versiona, extrae aristas inter + intra, diff contra el vault |
| `relaciones_preparar` | `norma_id`, `candidatas_llm?: [{origen_id, destino_id, tipo, ancla_texto, ancla_en, justificacion}]` | ejecuta el parser intra; valida las anclas de las candidatas LLM; diff de aristas persistibles y supresiones |
| `jurisprudencia_preparar` | `fuente`, `id_fuente` \| `metadatos`, `resumen_llm?` | extracción + anclaje bitemporal + continuidad |
| `wiki_preparar` | `slug`, `consulta?` \| `materias?`, `fecha_corte?`, `jurisdicciones?`, `sintesis?: {seccion_id: md}` | esqueleto determinista + síntesis + diff contra el archivo existente (respetando 4.2) |
| `antinomia_preparar` / `arista_preparar` / `articulo_preparar` | los inputs actuales de `proponer_*` | sustituyen a `proponer_*`, que quedan como alias deprecados un release |
| `observacion_preparar` | `target_id`, `tipo`, `texto_usuario`, `visibilidad="local"`, `fragmento?`, `ambito_temporal?`, `accion_solicitada?` | normaliza y verifica que el target existe; si `visibilidad="publica"`, corre el chequeo de confidencialidad (5.4) |
| `observacion_publicar_preparar` | `obs_id` | copia local → `proposals/` con `deriva_de` |

Salida común de los `*_preparar`:

```json
{
  "revision_id": "rev-20261212T150211Z-8f3a",
  "proceso": "wiki",
  "expira_en": "2026-12-13T15:02:11Z",
  "resumen": "Nueva página wiki/tasas-de-interes-pe con 7 normas, 2 sentencias, 1 antinomia.",
  "cambios": [ { "op": "crear", "ruta": "vault/wiki/tasas-de-interes-pe.md", "diff": "…" } ],
  "puntos_de_revision": [
    { "ref": "pe/cc/1984/art/1243@1984-11-14", "pregunta": "¿Es correcto presentar la tasa máxima del BCRP como límite fuera del sistema financiero?", "nivel_confianza": "llm" },
    { "ref": "arista/intra/4b0f33d1", "pregunta": "La regla R-EXC-02 detectó una excepción con 'sin perjuicio'. ¿Es excepción o compatibilidad?", "nivel_confianza": "parser" }
  ],
  "pregunta_observaciones": "Antes de guardar: ¿tienes observaciones sobre lo procesado? Por ejemplo errores de interpretación, la práctica real del regulador o del juez, criterios no escritos, advertencias de aplicación o correcciones al grafo.",
  "instruccion_cliente": "MOSTRAR resumen, cambios y puntos_de_revision. PREGUNTAR pregunta_observaciones al usuario. No llamar confirmar_revision sin su respuesta. Registrar sus observaciones con sus palabras literales."
}
```

Confirmación única:

```
confirmar_revision(
  revision_id: str,
  decision: "aprobar" | "aprobar_con_cambios" | "rechazar" | "diferir",
  respuesta_observaciones: "con_observaciones" | "sin_observaciones" | "diferido",   # OBLIGATORIO
  observaciones: [ { target_id, tipo, texto_usuario, visibilidad?, fragmento?, accion_solicitada? } ] = [],
  cambios_solicitados: str | None = None,       # si aprobar_con_cambios → el servidor devuelve un NUEVO revision_id
  revisor: str | None = None
) -> { ok, archivos_escritos[], observaciones_creadas[], propuestas_creadas[], revision_registrada }
```

Reglas del servidor:

- Rechaza si falta `respuesta_observaciones`, si es `con_observaciones` con lista vacía, o si es `sin_observaciones` con lista no vacía.
- `diferido` permite persistir en `proposals/` (no en `vault/`) y deja la revisión en `listar_revisiones_pendientes`.
- Las revisiones preparadas se guardan en `~/.iusgraph/revisiones_pendientes/<id>.json`, sobreviven a reinicios y expiran.
- Las `observaciones` se crean **antes** de aplicar los cambios y quedan enlazadas con `proceso_id = revision_id`. Si una observación es `correccion_grafo` con `accion_solicitada`, el servidor genera además la propuesta o supresión correspondiente para el mantenedor.

### 5.3 Elicitation MCP (cuando el cliente la soporta)

La especificación MCP incluye *elicitation*: el servidor pide input estructurado al usuario a través del cliente, sin pasar por el modelo. Cuando el cliente declara la capacidad, `*_preparar` puede abrir directamente el formulario:

```json
{ "message": "<pregunta_observaciones>",
  "requestedSchema": { "type": "object", "properties": {
    "decision": { "type": "string", "enum": ["aprobar", "rechazar", "diferir"] },
    "tiene_observaciones": { "type": "boolean" },
    "observacion_texto": { "type": "string" },
    "observacion_tipo": { "type": "string", "enum": ["practica_regulatoria", "critica_doctrinal", "alerta_vigencia", "correccion_grafo", "nota_personal"] } } } }
```

Con elicitation, la respuesta llega del humano sin intermediación del LLM: es el canal más fuerte (`revisiones.canal = 'mcp_elicitation'`). Sin soporte, se usa el patrón de dos pasos (`mcp_dos_pasos`). **Limitación honesta:** en dos pasos, el servidor no puede probar que el cliente preguntó de verdad; solo puede exigir el campo y registrar el canal.

### 5.4 Chequeo de confidencialidad al publicar observaciones

`observacion_publicar_preparar` corre heurísticas deterministas (RUC/DNI/NIT, correos, números de expediente de casos no publicados, nombres que coinciden con una lista local de clientes en `~/.iusgraph/confidencial.txt`) y devuelve los hallazgos como `puntos_de_revision`. No bloquea, porque el humano decide, pero obliga a que el humano lo vea.

### 5.5 Pipeline CLI (mismo contrato)

`iusgraph ingest …`, `iusgraph intra extract …` y `iusgraph jur ingest …` terminan con el mismo resumen, los mismos `puntos_de_revision` y la misma pregunta interactiva. Con `--no-interactive` (CI), la revisión queda `diferido` y los cambios van solo a `proposals/`. Nunca se escribe en `vault/` sin una respuesta explícita.

---

## 6. Observaciones: preservación y circuito local/público

### 6.1 Invariantes

1. **Append-only.** Editar una observación crea otra con `sustituye_a` y pone `vigente: false` en la anterior. Borrar es `vigente: false`; el archivo no se elimina.
2. **Fuera de los archivos regenerables.** Ninguna rutina de ingesta, aplicación de propuestas ni wiki escribe en `observaciones/`. `aplicar_propuesta(tipo="articulo")`, que hoy sobrescribe el `.md` del artículo, puede seguir haciéndolo sin riesgo.
3. **Anclaje por linaje.** Cuando llega una versión nueva del target, la observación sigue visible con `estado_anclaje: target_actualizado` y la indicación "escrita sobre la versión de {fecha}". Si el target desaparece (por ejemplo, una arista derivada que el parser ya no produce), queda `target_eliminado` y aparece en el reporte `iusgraph obs huerfanas`. **Nunca** se descarta en silencio.
4. **Palabras del humano.** El cuerpo de la observación es el texto literal del usuario. Si el LLM lo estructuró, lo hace en `resumen_llm`, aparte.
5. **Sin LLM en la autoría.** Una observación con `nivel_confianza: observacion_humana` solo se crea a través de `confirmar_revision`, `observacion_preparar` o la CLI interactiva, siempre con texto del usuario.

### 6.2 Local frente a pública

| | Local | Pública |
|---|---|---|
| Ubicación | `~/.iusgraph/observaciones/` (configurable; nunca dentro del repo) | `vault/observaciones/` |
| Entrada | `observacion_preparar` / `confirmar_revision` | `proposals/prop-observacion-*.json` → PR → `aplicar_propuesta` |
| `origen` | `usuario_local` | `propuesta_comunitaria` (o `usuario_local` promovida, con `deriva_de`) |
| Compilación | `iusgraph.local.db` | `iusgraph.db`, `observaciones.parquet`, visor |
| Precedencia en el MCP | se muestran primero, con la etiqueta "tu nota" | se muestran después, con el autor y el PR |
| Conflicto | si una pública contradice una local, se muestran ambas; no hay fusión automática | — |

`correccion_grafo` pública aprobada en el PR → el mantenedor aplica la acción (supresión o corrección), que queda enlazada a la observación (`observacion_id` en la arista suprimida). La corrección y su fundamento humano quedan así en el mismo rastro.

---

## 7. Plan de implementación por fases

### Fase 0 — Cimientos (prerrequisito de todo; ~1–2 semanas)

- `linaje_id`, `ruta_estructural`, `orden_documento`, `hash_contenido`, `causa_version`, `notas_editoriales` en el parser, el validador y el compilador. Migración del vault actual: generar linajes; cerrar `247@2019` y `248@2019`; reanclar `tc-02050-2002` a `230@2001-10-11` (crear esa versión original si falta).
- `observacion_humana` en `NIVELES_CONFIANZA` + reglas del validador.
- Limpiador de texto: separar las notas editoriales de SPIJ y marcar los bloques citados de disposiciones modificatorias (corrige el falso corte de `segmentar_articulos`).
- Tablas `revisiones` y `iusgraph.local.db` + `ATTACH` en el MCP.
- **Golden set** en `tests/golden/intra/` con fragmentos reales: LPAG (TP, 247/248 frente a 229/230, numerales decimales), Ley 26702, Ley 29733 + su reglamento (alias "la Ley"), un DL con disposiciones modificatorias citadas, y un fragmento del DUR 2555 para el formato colombiano.

### Fase 1 — MVP (~3–4 semanas)

Orden elegido: HITL primero, porque los otros tres pilares dependen de `confirmar_revision`.

1. **HITL y observaciones locales:** `*_preparar` + `confirmar_revision` envolviendo los `proponer_*` existentes; `observacion_preparar`, `listar_observaciones`; observaciones en la salida de `obtener_contexto_articulo`; pregunta interactiva al final de la CLI.
2. **Intra-norma determinista (solo PE):** reglas R-ABS, R-FRAG, R-RANGO, R-DEIX, R-ESTR, R-DISP, R-TP, R-ALIAS y el lexicón de 2.2; aristas derivadas al compilar; supresiones en `vault/aristas/intra/`; `referencias_no_resueltas`; tabla `definiciones`.
3. **Expansión de contexto:** `expandir="esencial"` (P1–P5) con `completitud`.
4. **Wiki v1:** `consultar_concepto` (sin conectores externos), `wiki_preparar` con esqueleto determinista y síntesis del cliente, writer con marcadores y hashes, alertas al compilar, `iusgraph wiki check`.

**Criterios de aceptación del MVP:**

- Precisión ≥ 0,95 en referencias absolutas y deícticas sobre el golden set; recall medido y publicado, sin umbral todavía.
- Cero falsos `EXCEPCIONA` con "sin perjuicio de".
- Regenerar una wiki con una sección editada a mano no la sobrescribe (test).
- Editar el artículo de una dependencia produce `requiere_revision` (test).
- `confirmar_revision` sin `respuesta_observaciones` falla (test).
- `dist/` no contiene observaciones locales (test de CI).

### Fase 2 — Jurisprudencia y capa LLM (~4–6 semanas)

- Catálogo de órganos; `jurisprudencia_preparar` para TC, Tribunal Fiscal e Indecopi (metadatos, citas, fundamentos, parte resolutiva); `jur_citas`, anclaje bitemporal, `jur_continuidad`, `estado_doctrina`.
- Efectos versionantes de `DECLARA_INCONSTITUCIONAL` (con `texto_reconstruido` + verificación obligatoria).
- Capa LLM intra: clasificación, excepciones tácitas y subtipos de `MODULA_APLICACION`, con validación de ancla literal.
- Conectores del servidor (D4): SPIJ primero; caché efímera en `consultar_concepto`.
- Visor: panel de articulado con *arc diagram* y panel de observaciones públicas.

### Fase 3 — Multijurisdicción y comunidad (~6+ semanas)

- Gramáticas CO (inciso/parágrafo, DUR decimal, notas de vigencia SUIN como fuente de aristas) y CL (BCN LeyChile; explorar su exportación estructurada, que reduciría la segmentación por regex).
- Conectores SUIN-Juriscol y BCN; jurisprudencia `co-cc` con `CONDICIONA_INTERPRETACION`.
- Observaciones públicas vía PR, `observacion_publicar_preparar` con chequeo de confidencialidad, plantilla de PR específica.
- Elicitation MCP donde el cliente la soporte.
- Compilación incremental (`.estado_compilacion.json`).

### Fase 4 — Evolución

- Tiempo de transacción explícito (`registrado_desde` o `registrado_hasta`, derivados de `git log` al compilar) para consultas del tipo "¿qué sabía IusGraph el día X sobre la vigencia el día Y?". Hoy el modelo es de tiempo válido más `fecha_auditoria_fuente`, que solo aproxima la bitemporalidad.
- Wikis comparadas multi-jurisdicción: ya se pueden escribir (`clausulas-abusivas-consumo` es la primera); falta que el esqueleto use `EQUIVALENTE_FUNCIONAL` para proponer los artículos.
- Métricas de calidad del grafo: tasa de supresiones humanas por regla del parser, que sirve para priorizar mejoras.

---

## 8. Riesgos y trade-offs

| Riesgo / trade-off | Decisión y mitigación |
|--------------------|----------------------|
| **Aristas derivadas e IDs inestables.** Un cambio de versión del parser puede hacer desaparecer aristas y dejar huérfanas las observaciones y supresiones que apuntan a ellas. | IDs basados en `linaje + ancla_texto normalizada`; `parser_version` en cada arista; reporte de diferencias entre versiones del parser en CI; huérfanas visibles, nunca borradas. |
| **Mapeo de linaje en renumeraciones de TUO** con error → continuidad interpretativa falsa. | Solo `parser` cuando el hash es idéntico o hay tabla de equivalencias oficial; el resto queda `llm` y el MCP lo dice en la respuesta. |
| **Fatiga de HITL:** preguntar siempre hace que el usuario conteste "no" por reflejo y la pregunta pierde valor. | `puntos_de_revision` concretos (máximo 3–5, los de menor confianza) en lugar de una pregunta genérica; `sin_observaciones` en un clic; pregunta por lote en pipelines. Se cumple el requisito sin degradar la señal. |
| **El servidor no puede verificar que el cliente preguntó** (patrón de dos pasos). | Elicitation cuando existe; registro del `canal` en `revisiones`; `diferido` nunca llega a `vault/`. |
| **Explosión de definiciones** en el grafo. | Cálculo en consulta (2.5); solo se materializan las verificadas o de ámbito restringido. |
| **Integridad del texto oficial** si el cliente lo transporta. | Conectores del servidor (D4); respaldo con `requiere_cotejo`. Coste: cada fuente necesita un adaptador Python mantenido, y las fuentes cambian su HTML. |
| **Fuga de información confidencial** en observaciones de práctica. | Local por defecto, almacén fuera del repo, chequeo de CI sobre `dist/`, heurística de confidencialidad al publicar. |
| **Licencia de texto jurisprudencial** obtenido con suscripción. | `texto_redistribuible: false`; solo metadatos y resúmenes en `dist/`. |
| **Prosa LLM en la wiki que parafrasea normas** y se lee como texto oficial. | Secciones etiquetadas por `origen`; citas literales validadas byte a byte; el visor distingue visualmente `origen="llm"`. |
| **Coste de la regla "el MCP no llama LLMs"** (D3): la calidad de la wiki depende del cliente. | Aceptado: mantiene el servidor determinista, offline y sin credenciales. `semantic_extractor` sigue disponible en batch desde la CLI, también hacia `proposals/`. |
| **Vigencias diferidas o territoriales** (CPP por distritos) que no caben en un único `vigente_desde`. | Fuera del MVP. Fase 3+: `vigencia_condicional` con calendario por ámbito territorial; mientras tanto, `MODULA_APLICACION:difiere_vigencia` + observación `alerta_vigencia`. |

---

## 9. Archivos afectados (orientativo)

```
src/iusgraph/models.py            NIVELES_CONFIANZA, nuevos TIPOS_ARISTA_VALIDOS, ORGANOS_JURISPRUDENCIA, patrones de ID (obs/, wiki/, estr/, prov/)
src/iusgraph/spij_ingest.py       limpieza (notas, bloques citados), ruta_estructural, orden_documento, hash
src/iusgraph/intra/               NUEVO: lexer.py, ast.py, resolver.py, lexicon.py, grammars/{pe,co,cl}.py
src/iusgraph/jurisprudencia/      NUEVO: extract.py, anclaje.py, continuidad.py
src/iusgraph/wiki/                NUEVO: skeleton.py, writer.py (marcadores/hashes), staleness.py
src/iusgraph/observaciones.py     NUEVO: almacén local/público, anclaje, huérfanas
src/iusgraph/revisiones.py        NUEVO: preparar/confirmar, persistencia de pendientes, elicitation
src/iusgraph/connectors/          NUEVO: base.py (protocolo DocumentoOficial), spij.py, suin.py, bcn.py
src/iusgraph/compiler.py          tablas nuevas, aristas derivadas, alertas, iusgraph.local.db
src/iusgraph/mcp_server.py        tools de 5.1/5.2; proponer_* → alias deprecados
src/iusgraph/validator.py         anclas literales, citas de wiki, nivel observacion_humana, visibilidad
src/iusgraph/viewer.py            panel de articulado, observaciones públicas, exclusión de locales
tests/golden/                        corpus de casos borde (2.3) con resultados esperados
```
