# LexGraph

Grafo de conocimiento jurídico bitemporal **multijurisdicción** (Perú, Colombia, Chile y marco regional MILA) con tres interfaces sobre una sola fuente de verdad:

1. **Bóveda Markdown (`vault/`):** archivos con YAML frontmatter auditables por humanos (normas, artículos versionados, materias, aristas domésticas y comparadas, antinomias, jurisprudencia y proyectos de ley).
2. **Dataset público en Hugging Face Hub ([`dariodemh/lexgraph`](https://huggingface.co/datasets/dariodemh/lexgraph)):** corpus completo en Parquet + base SQLite FTS5 precompilada (`lexgraph.db`, 2,129+ artículos oficiales), accesible **sin necesidad de cuenta ni token**.
3. **Visor Web + App de Escritorio + Servidor MCP local:** explora el grafo en [lexgraph.dariomorales.com](https://lexgraph.dariomorales.com), instala la app de escritorio (Windows/macOS) o conecta tu agente AI vía MCP local para consultar y proponer cambios en `proposals/`.

## Licencias

- **Código fuente:** [MIT License](LICENSE).
- **Textos normativos oficiales:** Dominio público (ver [DATA_LICENSE.md](DATA_LICENSE.md)).
- **Anotaciones, taxonomía, aristas y análisis comunitarios:** CC-BY-4.0.

## Cómo acceder al dataset en Hugging Face (público, sin token)

El corpus completo vive en **[huggingface.co/datasets/dariodemh/lexgraph](https://huggingface.co/datasets/dariodemh/lexgraph)**. Cualquier persona o agente puede usarlo directamente sin registrarse:

### Opción 1 — Descarga directa de la base SQLite lista para consultar
```bash
curl -L "https://huggingface.co/datasets/dariodemh/lexgraph/resolve/main/lexgraph.db" -o dist/lexgraph.db
```

### Opción 2 — Con el script de sincronización incluido
```bash
python scripts/pull_from_hf.py --repo-id dariodemh/lexgraph --out-dir dist
```

### Opción 3 — En Python con `datasets` (Parquet)
```python
from datasets import load_dataset

articulos = load_dataset("dariodemh/lexgraph", data_files="data/articulos.parquet", split="train")
normas = load_dataset("dariodemh/lexgraph", data_files="data/normas.parquet", split="train")
aristas = load_dataset("dariodemh/lexgraph", data_files="data/aristas.parquet", split="train")
```

### Opción 4 — Visor web o instalador de escritorio (sin consola)
- **Web (cero instalación):** [lexgraph.dariomorales.com](https://lexgraph.dariomorales.com)
- **Escritorio (Windows `.exe` / macOS `.dmg`):** descarga el último instalador desde [GitHub Releases](https://github.com/dariodemh/LexGraph/releases/latest). Al abrirse descarga y actualiza automáticamente `lexgraph.db` desde Hugging Face.

## Corpus incluido

- **Perú (auditado contra SPIJ):** Constitución 1993 (`H682678`), LPAG Ley 27444 (`H805476`) + TUO DS 006-2026-JUS (`H1437910`) + TUO histórico DS 004-2019-JUS (`H1226958`), LMV DL 861 (`H772545`) + TUO DS 020-2023-EF (`H1340226`), Ley de Bancos 26702 (`H773064`), Código de Protección al Consumidor Ley 29571 (`H682697`), Ley Complementaria del Consumidor Financiero Ley 28587 (`H896572`), Ley General de Sociedades Ley 26887 (`H777285`), Ley de Protección de Datos Personales Ley 29733 (`H1034642`) + Reglamento DS 016-2024-JUS (`H1390746`), Norma UIF Res. SBS 789-2018 (`H1201862`) y Reglamento MILA Res. CONASEV 107-2010 (`H1018854`).
- **Colombia (SUIN-Juriscol):** Constitución 1991, Ley 964 de 2005 (LMV), Decreto 2555 de 2010 (DUF), Decreto Ley 663 de 1993 (EOSF), Ley 1328 de 2009 (Consumidor Financiero) y Decreto 4087 de 2010 (MILA).
- **Chile (CMF) & MILA:** NCG Nº 352 de 2013 (Oferta Pública de Valores Extranjeros / MILA), Memorando de Entendimiento de Supervisores SMV–SFC–CMF (2010) y Acuerdo de Bolsas MILA (2010).

## Inicio rápido (desarrolladores)

```bash
python -m venv .venv
source .venv/bin/activate   # Windows PowerShell: .\.venv\Scripts\Activate.ps1
pip install -e ".[dev,mcp,hf]"

# Validar bóveda y compilar base local
lexgraph validate
lexgraph compile

# Buscar texto completo (FTS5)
lexgraph search "secreto bancario"
lexgraph search "informacion relevante" --jurisdiccion co

# Abrir visor local interactivo
lexgraph ui --db dist/lexgraph.db

# Ejecutar pruebas
pytest
```

## Servidor MCP local (para agentes AI)

```bash
# Modo stdio (Claude Desktop, Cursor, Antigravity, OpenCode)
lexgraph mcp --db dist/lexgraph.db --proposals-dir proposals

# Modo HTTP local (streamable-http)
lexgraph mcp --db dist/lexgraph.db --proposals-dir proposals --transport streamable-http --host 127.0.0.1 --port 8765
```

**Herramientas de consulta (solo lectura):** `buscar_por_materia`, `buscar_texto`, `obtener_contexto_articulo`, `trazar_jerarquia`, `listar_antinomias`, `analizar_antinomia`, `evaluar_proyecto_ley`, `comparar_jurisdicciones`.

**Herramientas de escritura (v0.3, con revisión humana obligatoria):** `articulo_preparar`, `arista_preparar`, `antinomia_preparar`, `relaciones_preparar`, `wiki_preparar`, `observacion_preparar` → `confirmar_revision`. Los antiguos `proponer_*` siguen disponibles como alias deprecados y también exigen confirmación. Ningún agente modifica `vault/` sin revisión humana.

## Novedades v0.3

Diseño completo en [docs/ARQUITECTURA_V0.3.md](docs/ARQUITECTURA_V0.3.md); cómo aportar, en [CONTRIBUTING.md](CONTRIBUTING.md).

- **Linaje (`linaje_id`):** una misma disposición se sigue a través de modificaciones y renumeraciones de TUO (ej. art. 248 del TUO 2019 = art. 230 del TUO 2026).
- **Vigencia estricta:** el validador detecta versiones solapadas, referencias a versiones sustituidas y sentencias ancladas a textos posteriores a su fecha.
- **Relaciones intra-norma:** el parser deriva al compilar remisiones, excepciones, definiciones y modulaciones (`EXCEPCIONA`, `MODULA_APLICACION`, …); no se persisten en `vault/` y se corrigen con supresiones.
- **Flujo HITL en el MCP:** toda escritura es `*_preparar` → revisión humana → `confirmar_revision`, con `respuesta_observaciones` obligatoria. `tareas_para_agente` indica qué analizar con juicio.
- **Observaciones humanas:** locales en `~/.lexgraph` por defecto; solo se publican vía propuesta y PR, con chequeo de confidencialidad.
- **Wiki jurídica (opt-in):** páginas con secciones protegidas, citas literales validadas y `lexgraph wiki check`.
- **Nuevos comandos CLI:** `wiki check`, `obs add|list|reindex|huerfanas`, `tareas`, `revisiones`.

## Contribuir

Ver [CONTRIBUTING.md](CONTRIBUTING.md). Las propuestas de nuevos artículos, aristas comparadas o antinomias pueden enviarse vía Pull Request o mediante las herramientas `proponer_*` del servidor MCP.
