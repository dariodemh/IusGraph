# IusGraph

Grafo de conocimiento jurídico bitemporal **multijurisdicción** (Perú, Colombia, Chile y marco regional MILA) con tres interfaces sobre una sola fuente de verdad:

1. **Bóveda Markdown (`vault/`):** archivos con YAML frontmatter auditables por humanos (normas, artículos versionados, materias, aristas domésticas y comparadas, antinomias, jurisprudencia y proyectos de ley).
2. **Dataset público en Hugging Face Hub ([`dariodemh/iusgraph`](https://huggingface.co/datasets/dariodemh/iusgraph)):** corpus completo en Parquet + base SQLite FTS5 precompilada (`iusgraph.db`, 2,129+ artículos oficiales), accesible **sin necesidad de cuenta ni token**.
3. **Visor Web + App de Escritorio + Servidor MCP local:** explora el grafo en [iusgraph.dariomorales.com](https://iusgraph.dariomorales.com), instala la app de escritorio (Windows/macOS) o conecta tu agente AI vía MCP local para consultar y proponer cambios en `proposals/`.

## Licencias

- **Código fuente:** [MIT License](LICENSE).
- **Textos normativos oficiales:** Dominio público (ver [DATA_LICENSE.md](DATA_LICENSE.md)).
- **Anotaciones, taxonomía, aristas y análisis comunitarios:** CC-BY-4.0.

## Cómo acceder al dataset en Hugging Face (público, sin token)

El corpus completo vive en **[huggingface.co/datasets/dariodemh/iusgraph](https://huggingface.co/datasets/dariodemh/iusgraph)**. Cualquier persona o agente puede usarlo directamente sin registrarse:

### Opción 1 — Descarga directa de la base SQLite lista para consultar
```bash
curl -L "https://huggingface.co/datasets/dariodemh/iusgraph/resolve/main/iusgraph.db" -o dist/iusgraph.db
```

### Opción 2 — Con el script de sincronización incluido
```bash
python scripts/pull_from_hf.py --repo-id dariodemh/iusgraph --out-dir dist
```

### Opción 3 — En Python con `datasets` (Parquet)
```python
from datasets import load_dataset

articulos = load_dataset("dariodemh/iusgraph", data_files="data/articulos.parquet", split="train")
normas = load_dataset("dariodemh/iusgraph", data_files="data/normas.parquet", split="train")
aristas = load_dataset("dariodemh/iusgraph", data_files="data/aristas.parquet", split="train")
```

### Opción 4 — Visor web o instalador de escritorio (sin consola)
- **Web (cero instalación):** [iusgraph.dariomorales.com](https://iusgraph.dariomorales.com)
- **Escritorio (Windows `.exe` / macOS `.dmg`):** descarga el último instalador desde [GitHub Releases](https://github.com/dariodemh/IusGraph/releases/latest). Al abrirse descarga y actualiza automáticamente `iusgraph.db` desde Hugging Face.

## Corpus incluido

- **Perú (auditado contra SPIJ):** Constitución 1993 (`H682678`), LPAG Ley 27444 (`H805476`) + TUO DS 006-2026-JUS (`H1437910`) + TUO histórico DS 004-2019-JUS (`H1226958`), LMV DL 861 (`H772545`) + TUO DS 020-2023-EF (`H1340226`), Ley de Bancos 26702 (`H773064`), Código de Protección al Consumidor Ley 29571 (`H682697`), Ley Complementaria del Consumidor Financiero Ley 28587 (`H896572`), Ley General de Sociedades Ley 26887 (`H777285`), Ley de Protección de Datos Personales Ley 29733 (`H1034642`) + Reglamento DS 016-2024-JUS (`H1390746`), Norma UIF Res. SBS 789-2018 (`H1201862`) y Reglamento MILA Res. CONASEV 107-2010 (`H1018854`).
- **Colombia (SUIN-Juriscol):** Constitución 1991, Ley 964 de 2005 (LMV), Decreto 2555 de 2010 (DUF), Decreto Ley 663 de 1993 (EOSF), Ley 1328 de 2009 (Consumidor Financiero) y Decreto 4087 de 2010 (MILA).
- **Chile (CMF) & MILA:** NCG Nº 352 de 2013 (Oferta Pública de Valores Extranjeros / MILA), Memorando de Entendimiento de Supervisores SMV–SFC–CMF (2010) y Acuerdo de Bolsas MILA (2010).
- **Libre competencia y derecho civil (v0.3.1):** Código Civil (DL 295, `H682684`), Ley de Represión de Conductas Anticompetitivas (DL 1034, `H967427`) con sus dos TUO (DS 030-2019-PCM, derogado, y DS 111-2024-PCM, vigente), Ley de Represión de la Competencia Desleal (DL 1044, `H967537`), Decisión 608 de la Comunidad Andina, Ley 1340 de 2009 y Decreto 2153 de 1992 (Colombia, Secretaría del Senado) y DL 211 (Chile, BCN LeyChile, versión del 17-08-2023).
- **Propiedad industrial (v0.3.2):** Decisión 486 de la Comunidad Andina (PDF oficial) y DL 1075 (`H967717`), con la Ley autoritativa 29157 (`H955917`, sin texto en el acceso libre del SPIJ).

**Dónde vive cada cosa.** GitHub guarda el motor y el **núcleo curado** (`vault/`). El **corpus completo** —texto consolidado artículo por artículo, con todas sus versiones— vive en Hugging Face (`datasets/dariodemh/iusgraph`: Parquet, `iusgraph.db` y el Markdown en `vault/`), y se regenera con `scripts/build_full_hf_corpus.py`.

## Inicio rápido (desarrolladores)

```bash
python -m venv .venv
source .venv/bin/activate   # Windows PowerShell: .\.venv\Scripts\Activate.ps1
pip install -e ".[dev,mcp,hf]"

# Validar bóveda y compilar base local
iusgraph validate
iusgraph compile

# Buscar texto completo (FTS5)
iusgraph search "secreto bancario"
iusgraph search "informacion relevante" --jurisdiccion co

# Abrir visor local interactivo
iusgraph ui --db dist/iusgraph.db

# Ejecutar pruebas
pytest
```

## Servidor MCP local (para agentes AI)

```bash
# Modo stdio (Claude Desktop, Cursor, Antigravity, OpenCode)
iusgraph mcp --db dist/iusgraph.db --proposals-dir proposals

# Modo HTTP local (streamable-http)
iusgraph mcp --db dist/iusgraph.db --proposals-dir proposals --transport streamable-http --host 127.0.0.1 --port 8765
```

**Herramientas de consulta (solo lectura):** `buscar_por_materia`, `buscar_texto`, `obtener_contexto_articulo`, `trazar_jerarquia`, `fundamento_normativo`, `listar_antinomias`, `analizar_antinomia`, `evaluar_proyecto_ley`, `comparar_jurisdicciones`.

**Herramientas de escritura (v0.3, con revisión humana obligatoria):** `articulo_preparar`, `arista_preparar`, `antinomia_preparar`, `relaciones_preparar`, `wiki_preparar`, `observacion_preparar` → `confirmar_revision`. Los antiguos `proponer_*` siguen disponibles como alias deprecados y también exigen confirmación. Ningún agente modifica `vault/` sin revisión humana.

## Novedades v0.3

Diseño completo en [docs/ARQUITECTURA_V0.3.md](docs/ARQUITECTURA_V0.3.md); cómo aportar, en [CONTRIBUTING.md](CONTRIBUTING.md).

- **Linaje (`linaje_id`):** una misma disposición se sigue a través de modificaciones y renumeraciones de TUO (ej. art. 248 del TUO 2019 = art. 230 del TUO 2026).
- **Vigencia estricta:** el validador detecta versiones solapadas, referencias a versiones sustituidas y sentencias ancladas a textos posteriores a su fecha.
- **Relaciones intra-norma:** el parser deriva al compilar remisiones, excepciones, definiciones y modulaciones (`EXCEPCIONA`, `MODULA_APLICACION`, …); no se persisten en `vault/` y se corrigen con supresiones.
- **Flujo HITL en el MCP:** toda escritura es `*_preparar` → revisión humana → `confirmar_revision`, con `respuesta_observaciones` obligatoria. `tareas_para_agente` indica qué analizar con juicio.
- **Observaciones humanas:** locales en `~/.iusgraph` por defecto; solo se publican vía propuesta y PR, con chequeo de confidencialidad.
- **Wiki jurídica (opt-in):** páginas con secciones protegidas, citas literales validadas y `iusgraph wiki check`.
- **Nuevos comandos CLI:** `wiki check`, `obs add|list|reindex|huerfanas`, `tareas`, `revisiones`.

## Novedades v0.3.1

- **Consolidación por versiones desde el SPIJ** (`iusgraph.consolidacion`): el SPIJ publica cada artículo con su historia («(*) Artículo modificado por … cuyo texto es el siguiente»). Ahora cada artículo se guarda como una cadena de versiones con sus fechas (día siguiente a la publicación, salvo vigencia diferida), derogaciones e incorporaciones; las notas que no cambian el texto (p. ej., interpretaciones del TC) van aparte en `notas_fuente`. Lo que no se puede consolidar con certeza queda marcado `requiere_cotejo`.
- **Auditoría del núcleo curado:** cada artículo curado se compara con su texto vigente consolidado (`auditoria_vigencia.json`). Se corrigieron versiones desactualizadas (Ley 26702 arts. 11 y 140, Código del Consumidor art. 1, Ley 28587 art. 2, Res. SBS 789-2018 art. 2).
- **Relaciones trazables:** una relación que afirma «el texto lo dice» (`REMITE_A`, `EXCEPCIONA`, `APLICA_SUPLETORIAMENTE`, …) debe partir del artículo que la contiene y citar literalmente el fragmento (`ancla_texto`); se rechazan las remisiones genéricas entre normas enteras.
- **Linajes que cruzan normas:** cuando una norma reemplaza íntegramente a otra (p. ej. un TUO nuevo), `CONTINUA_EN` enlaza cada disposición con su sucesora y las consultas del MCP la siguen para responder qué rige hoy.
- **Visor más claro:** cada relación se lee como una oración (artículo de origen → «remite a» → artículo de destino), con su significado, la cita literal y la explicación; las normas se muestran por su nombre.

## Novedades v0.3.2 — de dónde nace cada norma

- **Fundamento normativo (`SE_FUNDAMENTA_EN`):** cada norma se enlaza con la disposición superior que **ella misma invoca** en su encabezado («de conformidad con el artículo 104 de la Constitución», «mediante Ley Nº 29157 … ha delegado», «en uso de las atribuciones conferidas por la Ley Nº 26702», «resulta una norma complementaria» a la Decisión 486). El encabezado oficial se guarda literal en `encabezado_oficial` y el validador exige que la cita (`ancla_texto`) aparezca en él, que la norma superior tenga rango igual o mayor y que la versión citada sea la que regía cuando se dictó la norma. Los fundamentos que no están en el corpus (otras leyes autoritativas, la LOPE, el Acuerdo de Cartagena) se registran en `fundamentos_externos`. Las leyes del Congreso no se enlazan genéricamente a la Constitución: solo si su texto invoca un artículo concreto.
- **Niveles normativos:** supranacional (derecho comunitario andino, que prevalece por primacía de aplicación, no por rango constitucional), constitucional, rango de ley, reglamentario, administrativo e integración. Los **TUO conservan el rango de la norma que ordenan** (`tuo_de`): el decreto supremo solo aprueba el articulado.
- **MCP:** nueva herramienta `fundamento_normativo` (cadena ascendente con citas, fundamentos fuera del corpus y normas que nacen de la consultada); `trazar_jerarquia` la incluye.
- **Visor:** vista **Niveles** (de arriba hacia abajo) y sección «De dónde nace» en la ficha de cada norma. Enlace directo: `#n=<id>` (p. ej. `#n=pe/dl/1075`).
- **Normas nuevas:** Decisión 486 (régimen común andino de propiedad industrial), DL 1075 (disposiciones complementarias) y Ley 29157 (ley autoritativa de los DL 1034, 1044 y 1075).
- **Consolidador:** ya no corta la versión original cuando la reforma de un párrafo transcribe el encabezado del artículo (Constitución, reforma bicameral); reconoce notas cuyo «(*)» está en una línea aparte; extiende la versión anterior hasta que entra en vigor una reforma diferida (sin brechas sin texto vigente).

## Novedades v0.3.3 — diez normas más, disposiciones complementarias y visor nuevo

- **Normas nuevas (10):**
  - Reglamento del Libro de Reclamaciones (DS 011-2011-PCM).
  - Reglamento de Gestión de Conducta de Mercado (Res. SBS 3274-2017).
  - Ley de Organización y Funciones del INDECOPI (DL 1033).
  - Control previo de concentraciones: Ley 31112 y su reglamento (DS 039-2021-PCM).
  - UIF-Perú (Ley 27693).
  - Lavado de activos (DL 1106).
  - Responsabilidad administrativa de las personas jurídicas: Ley 30424 y su reglamento (DS 002-2019-JUS).
  - Ley sobre el Derecho de Autor (DL 822).
- **Cómo se identificaron:** los fundamentos los propuso un lote de agentes que solo consultaba el SPIJ. Un verificador los cotejó luego contra el texto oficial y todos se revisaron a mano antes de incorporarse.
  - El encabezado oficial se extrae del SPIJ y no lo copia el modelo.
  - Se descartaron dos clases de cita: las que no son fundamento, como la fórmula de promulgación por insistencia (art. 108), y las normas que el considerando solo menciona como materia regulada.
- **Disposiciones complementarias:** el consolidador ahora segmenta las disposiciones finales, transitorias, modificatorias y derogatorias como unidades propias («Primera Disposición Complementaria Final»). Antes, el último artículo de cada ley se quedaba con todas ellas y con las firmas. Además, los artículos de otras leyes que una disposición modificatoria transcribe aparecían como artículos de la ley que los modifica.
- **Aristas a artículos del corpus completo:** se guardan en `corpus_extra/`, que la compilación copia sobre el corpus completo. Así el núcleo curado sigue validando por sí solo.
- **Visor:** diseño nuevo en concreto visto.
  - La vista por defecto es **Niveles**: cada nivel normativo es una losa y sus normas se apoyan encima.
  - Las relaciones de origen (fundamento, reglamento, TUO) se dibujan como vigas negras.
  - El color se usa solo para la jurisdicción y para las antinomias.
  - Enlaces directos: `#red` (vista de red) y `#n=<id>`.

## Contribuir

Ver [CONTRIBUTING.md](CONTRIBUTING.md). Las propuestas de nuevos artículos, aristas comparadas o antinomias pueden enviarse vía Pull Request o mediante las herramientas `proponer_*` del servidor MCP.
