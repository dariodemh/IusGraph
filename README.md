# IusGraph

**Español** | [English](README.en.md)

Grafo de conocimiento jurídico bitemporal **multijurisdicción** (Perú, Colombia, Chile, Comunidad Andina y marco regional MILA) con tres interfaces sobre una sola fuente de verdad:

1. **Bóveda Markdown (`vault/`):** archivos con YAML frontmatter auditables por humanos (normas, artículos versionados, disposiciones complementarias, materias, aristas domésticas y comparadas, antinomias, jurisprudencia y proyectos de ley).
2. **Dataset público en Hugging Face Hub ([`dariodemh/iusgraph`](https://huggingface.co/datasets/dariodemh/iusgraph)):** corpus completo en Apache Parquet, bóveda Markdown versionada y base SQLite FTS5 precompilada (`iusgraph.db`: **47 normas**, **6,878 versiones de artículos**, **3,195 aristas** y **22 materias**), accesible **sin necesidad de cuenta ni token**.
3. **Visor Web + App de Escritorio (Tauri v2) + Servidor MCP (local, relay HTTPS y Docker):** explora el grafo en [iusgraph.dariomorales.com](https://iusgraph.dariomorales.com), usa la app de escritorio (Windows/macOS) o conecta tu agente AI vía MCP para consultar el ordenamiento y proponer cambios en `proposals/`.

## Licencias

- **Código fuente:** [MIT License](LICENSE).
- **Textos normativos oficiales:** Dominio público (ver [DATA_LICENSE.md](DATA_LICENSE.md)).
- **Anotaciones, taxonomía, aristas y análisis comunitarios:** [CC-BY-SA-4.0](https://creativecommons.org/licenses/by-sa/4.0/).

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

articulos = load_dataset("dariodemh/iusgraph", "articulos", split="train")
normas = load_dataset("dariodemh/iusgraph", "normas", split="train")
aristas = load_dataset("dariodemh/iusgraph", "aristas", split="train")
```

### Opción 4 — Visor web o app de escritorio (sin consola)
- **Web (cero instalación):** [iusgraph.dariomorales.com](https://iusgraph.dariomorales.com)
- **Escritorio — Tauri v2 (Windows `.exe`/`.msi` y macOS `.dmg`):** descarga el último instalador desde [GitHub Releases](https://github.com/dariodemh/IusGraph/releases/latest). Incluye bandeja del sistema, panel de servicios locales (**Visor & DB**, **IusGraph MCP** con Relay HTTPS y **SPIJ MCP** opcional), logs en vivo y sincronización en un clic de `iusgraph.db` desde Hugging Face.

## Corpus incluido

Actualmente el corpus consolidado reúne **47 normas**, **6,878 versiones de artículos** (incluyendo disposiciones complementarias segmentadas), **3,195 aristas trazables** y **22 materias** en 5 jurisdicciones:

- **Perú — 33 normas (auditado contra SPIJ):**
  - *Constitucional y Administrativo:* Constitución Política de 1993 (`H682678`), LPAG Ley 27444 (`H805476`) + TUO DS 006-2026-JUS (`H1437910`) + TUO histórico DS 004-2019-JUS (`H1226958`).
  - *Civil, Societario y Protección de Datos:* Código Civil DL 295 (`H682684`), Ley General de Sociedades Ley 26887 (`H777285`), Ley de Protección de Datos Personales Ley 29733 (`H1034642`) + Reglamento DS 016-2024-JUS (`H1390746`).
  - *Mercado de Valores, Banca y Consumidor:* LMV DL 861 (`H772545`) + TUO DS 020-2023-EF (`H1340226`), Ley de Bancos Ley 26702 (`H773064`), Reglamento MILA Res. CONASEV 107-2010 (`H1018854`), Código de Protección al Consumidor Ley 29571 (`H682697`), Ley Complementaria del Consumidor Financiero Ley 28587 (`H896572`), Reglamento del Libro de Reclamaciones DS 011-2011-PCM y Reglamento de Gestión de Conducta de Mercado Res. SBS 3274-2017.
  - *Libre Competencia y Propiedad Intelectual:* Ley de Organización y Funciones del INDECOPI DL 1033, Ley de Represión de Conductas Anticompetitivas DL 1034 (`H967427`) con sus dos TUO (DS 030-2019-PCM derogado y DS 111-2024-PCM vigente), Control Previo de Concentraciones Ley 31112 + Reglamento DS 039-2021-PCM, Ley de Represión de la Competencia Desleal DL 1044 (`H967537`), Propiedad Industrial DL 1075 (`H967717`), Ley autoritativa Ley 29157 (`H955917`) y Ley sobre el Derecho de Autor DL 822.
  - *PLAFT y Compliance Corporativo:* UIF-Perú Ley 27693, Norma UIF Res. SBS 789-2018 (`H1201862`), Lavado de Activos DL 1106, y Responsabilidad Administrativa de Personas Jurídicas Ley 30424 + Reglamento DS 002-2019-JUS.
- **Colombia — 8 normas (SUIN-Juriscol / Secretaría del Senado):** Constitución 1991, Ley 964 de 2005 (LMV), Decreto 2555 de 2010 (DUF), Decreto Ley 663 de 1993 (EOSF), Ley 1328 de 2009 (Consumidor Financiero), Decreto 4087 de 2010 (MILA), Ley 1340 de 2009 y Decreto 2153 de 1992 (Libre Competencia).
- **Chile — 2 normas (CMF / BCN LeyChile):** NCG Nº 352 de 2013 (Oferta Pública de Valores Extranjeros / MILA) y DL 211 (Libre Competencia, versión 17-08-2023).
- **Comunidad Andina (`can`) — 2 normas (Gaceta Oficial):** Decisión 608 (Libre Competencia) y Decisión 486 (Régimen Común sobre Propiedad Industrial).
- **MILA — 2 instrumentos:** Memorando de Entendimiento de Supervisores SMV–SFC–CMF (2010) y Acuerdo de Bolsas MILA (2010).

**Dónde vive cada cosa.** GitHub guarda el motor, la app de escritorio, el despliegue MCP y el **núcleo curado** (`vault/`). El **corpus completo** —texto consolidado artículo por artículo, con todas sus versiones— vive en Hugging Face (`datasets/dariodemh/iusgraph`: Parquet, `iusgraph.db` y el Markdown en `vault/`), y se regenera con `scripts/build_full_hf_corpus.py`.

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

## Servidor MCP (local, relay HTTPS y Docker público)

```bash
# Modo stdio (Claude Desktop, Cursor, Antigravity, OpenCode)
iusgraph mcp --db dist/iusgraph.db --proposals-dir proposals

# Modo HTTP local (streamable-http)
iusgraph mcp --db dist/iusgraph.db --proposals-dir proposals --transport streamable-http --host 127.0.0.1 --port 8765

# Modo HTTP local con Relay HTTPS permanente (URL fija para Claude, ChatGPT y Gemini)
iusgraph mcp --db dist/iusgraph.db --proposals-dir proposals --relay
```

Con `--relay`, IusGraph conecta tu servidor local por WebSocket al relay HTTPS (por defecto `https://mcp.iusgraph.dariomorales.com`) y guarda tu identidad en `~/.iusgraph/relay.json` para que la URL pública `/u/<id>/mcp` no cambie entre reinicios.

### Despliegue público de solo lectura (Docker / VPS / Easypanel)
En `deploy/mcp/` se incluye un `Dockerfile` y `entrypoint.py` listos para producción: descarga `iusgraph.db` desde Hugging Face al arrancar, verifica periódicamente el `ETag` para actualizarla sin reiniciar el contenedor y expone Streamable HTTP en `/mcp`.

```bash
docker build -f deploy/mcp/Dockerfile -t iusgraph-mcp .
docker run -p 8080:80 -e PORT=80 iusgraph-mcp
```

### Herramientas MCP disponibles
- **Consulta (solo lectura):** `buscar_por_materia`, `buscar_texto`, `obtener_contexto_articulo`, `trazar_jerarquia`, `fundamento_normativo`, `listar_antinomias`, `analizar_antinomia`, `evaluar_proyecto_ley`, `comparar_jurisdicciones`.
- **Escritura (v0.3+, con revisión humana obligatoria):** `articulo_preparar`, `arista_preparar`, `antinomia_preparar`, `relaciones_preparar`, `wiki_preparar`, `observacion_preparar` → `confirmar_revision`. Los antiguos `proponer_*` siguen disponibles como alias deprecados y también exigen confirmación. Ningún agente modifica `vault/` sin revisión humana.

## App de Escritorio (Tauri v2)

El directorio `desktop/` contiene la aplicación nativa de escritorio en Rust + Tauri v2 (disponible precompilada en [GitHub Releases](https://github.com/dariodemh/IusGraph/releases/latest)):
- **Bandeja del sistema** y ventana de control para iniciar, detener y reiniciar servicios en segundo plano.
- **Gestor unificado de servicios:**
  - `IusGraph Visor & DB`: visor local de grafos y articulado bitemporal.
  - `IusGraph MCP`: servidor MCP Streamable HTTP con soporte integrado de Relay HTTPS y detección automática de URL pública.
  - `SPIJ MCP` (opcional): conector local del SPIJ usando tu propia IP y carpeta de descargas.
- **Sincronización con Hugging Face:** botón dedicado para descargar la última `iusgraph.db` y recargar el visor automáticamente.

```bash
cd desktop
npm install
npm run tauri dev    # desarrollo
npm run tauri build  # instaladores nativos
```

## Historial de novedades

### v0.4.0 — App de escritorio Tauri v2, Relay MCP y Docker público
- **App de escritorio nativa (`desktop/`):** supervisor Tauri v2 (reemplaza el antiguo empaquetado PyInstaller) para Visor, IusGraph MCP y SPIJ MCP, con bandeja del sistema, logs en tiempo real, configuración persistente y sincronización con Hugging Face.
- **Cliente Relay MCP (`--relay`):** URL HTTPS permanente (`/u/<id>/mcp`) sobre WebSocket con identidad estable en `~/.iusgraph/relay.json`.
- **Contenedor MCP público (`deploy/mcp/`):** Dockerfile y `entrypoint.py` con auto-actualización por `ETag` desde Hugging Face Hub.

### v0.3.3 — Diez normas más, disposiciones complementarias y visor en concreto visto
- **Normas nuevas (10):** DS 011-2011-PCM (Libro de Reclamaciones), Res. SBS 3274-2017 (Conducta de Mercado), DL 1033 (INDECOPI), Ley 31112 + DS 039-2021-PCM (Control de Concentraciones), Ley 27693 (UIF-Perú), DL 1106 (Lavado de Activos), Ley 30424 + DS 002-2019-JUS (Responsabilidad Administrativa de Personas Jurídicas) y DL 822 (Derecho de Autor).
- **Verificación de fundamentos:** propuestos por agentes sobre el SPIJ, cotejados por verificador contra texto oficial y revisados manualmente (descartando fórmulas de promulgación por insistencia y simples menciones de materia regulada).
- **Disposiciones complementarias:** segmentación independiente de disposiciones finales, transitorias, modificatorias y derogatorias («Primera Disposición Complementaria Final»), evitando absorber firmas o artículos transcritos de otras leyes.
- **Aristas al corpus completo (`corpus_extra/`):** se combinan al compilar el corpus completo sin romper la validación aislada del núcleo curado.
- **Visor en concreto visto:** vista por defecto **Niveles** (losas por nivel normativo y vigas negras para relaciones de origen), color reservado a jurisdicción y antinomias. Enlaces directos: `#red` y `#n=<id>`.

### v0.3.2 — De dónde nace cada norma
- **Fundamento normativo (`SE_FUNDAMENTA_EN`):** enlaza cada norma con la disposición superior que invoca literalmente en su `encabezado_oficial` (validando rango y vigencia a la fecha de emisión); los fundamentos fuera del corpus se registran en `fundamentos_externos`.
- **Niveles normativos:** supranacional (derecho comunitario andino por primacía de aplicación), constitucional, rango de ley, reglamentario, administrativo e integración. Los **TUO conservan el rango de la norma que ordenan** (`tuo_de`).
- **MCP y Visor:** nueva herramienta `fundamento_normativo`, vista **Niveles** y sección «De dónde nace» en cada norma.
- **Normas nuevas:** Decisión 486 (CAN), DL 1075 y Ley 29157.

### v0.3.1 — Consolidación por versiones, libre competencia y relaciones trazables
- **Consolidación por versiones desde el SPIJ (`iusgraph.consolidacion`):** cada artículo se guarda como cadena de versiones con fechas de vigencia, derogaciones, incorporaciones y `notas_fuente`; casos ambiguos marcados con `requiere_cotejo`.
- **Auditoría del núcleo curado (`auditoria_vigencia.json`):** cotejo sistemático contra texto vigente consolidado.
- **Relaciones trazables:** toda arista que afirma lo que dice el texto (`REMITE_A`, `EXCEPCIONA`, `APLICA_SUPLETORIAMENTE`, …) requiere artículo de origen y cita literal (`ancla_texto`).
- **Linajes que cruzan normas (`CONTINUA_EN`):** enlaza disposiciones entre normas sucesoras (p. ej. un TUO nuevo).

### v0.3 — Linaje, vigencia estricta, flujo HITL y wiki opt-in
Diseño completo en [docs/ARQUITECTURA_V0.3.md](docs/ARQUITECTURA_V0.3.md); guía de contribución en [CONTRIBUTING.md](CONTRIBUTING.md).
- **Linaje (`linaje_id`), vigencia estricta y relaciones intra-norma** derivadas al compilar.
- **Flujo HITL en MCP:** `*_preparar` → revisión humana → `confirmar_revision`.
- **Observaciones humanas locales** (`~/.iusgraph`) con chequeo de confidencialidad y **wiki jurídica opt-in** (`iusgraph wiki check`).
- **Comandos CLI:** `wiki check`, `obs add|list|reindex|huerfanas`, `tareas`, `revisiones`.

## Contribuir

Ver [CONTRIBUTING.md](CONTRIBUTING.md). Las propuestas de nuevos artículos, aristas comparadas, wikis o antinomias pueden enviarse vía Pull Request o mediante el flujo HITL (`*_preparar` → `confirmar_revisiones`) del servidor MCP. Quienes colaboren desde el MCP pueden incluir opcionalmente su atribución (`atribucion` / `colaborador`: nombre, `@usuario` de GitHub, enlace o rol) para recibir crédito en el PR y en las páginas wiki en las que participen.
