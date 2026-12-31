# IusGraph

**Español** | [English](README.en.md)

**¿Qué dice la ley?** IusGraph reúne normas de Perú, Colombia, Chile, España, la Unión Europea, la Comunidad Andina y MILA, las explica y las conecta: qué dice cada artículo hoy, qué decía antes, de dónde nace y con qué otra norma choca. Siempre con el texto literal y su fuente.

| Quiero… | Uso |
|---|---|
| Buscar o leer sin instalar nada | **[iusgraph.dariomorales.com](https://iusgraph.dariomorales.com)** |
| Tenerlo en mi computadora, también sin internet | **[App para Windows, macOS y Linux](https://github.com/dariodemh/IusGraph/releases/latest)** |
| Preguntarle desde Claude o ChatGPT | Añade `https://mcp.iusgraph.dariomorales.com/mcp` como conector |
| Montar uno con las normas de mi país | [Guía paso a paso](docs/MONTAR_EL_TUYO.md), sin programar |
| Trabajar con los datos | [Dataset en Hugging Face](https://huggingface.co/datasets/dariodemh/iusgraph), sin cuenta ni token |

**Prueba a preguntar:** *¿Un banco puede cambiarme la tasa de interés sin avisar?* · *¿Qué debe tener un pagaré para ser válido?* · *¿Quién puede abrir una plataforma de crowdfunding?*

**¿Hay un error?** Abre el artículo en el sitio y pulsa «Corregir este artículo». Toma unos tres minutos y no pide cuenta. También puedes decírselo a tu IA con IusGraph conectado, o [enviar un cambio](CONTRIBUTING.md). Una persona lo mira antes de publicarlo.

**¿Se puede confiar?** Medimos los errores con muestras al azar comparadas con la fuente oficial, y publicamos el resultado: [cómo medimos](docs/PRECISION.md).

IusGraph orienta y lleva a la fuente oficial; no reemplaza a un abogado.

### Cómo está hecho

Una sola fuente de verdad, la **bóveda Markdown (`vault/`)**, auditable por personas, se compila a Parquet y a SQLite FTS5 (`iusgraph.db`: **378 normas**, **82.452 versiones de artículos**, **57.937 aristas** y **41 materias**). De ahí salen el visor web, la app de escritorio (Tauri v2) y el servidor MCP.

## Licencias

- **Código fuente:** [MIT License](LICENSE).
- **Textos normativos oficiales:** Dominio público (ver [DATA_LICENSE.md](DATA_LICENSE.md)).
- **Anotaciones, taxonomía, aristas y análisis comunitarios:** [CC-BY-SA-4.0](https://creativecommons.org/licenses/by-sa/4.0/).

## Cómo acceder al dataset en Hugging Face (público, sin token)

El corpus completo vive en **[huggingface.co/datasets/dariodemh/iusgraph](https://huggingface.co/datasets/dariodemh/iusgraph)**. Cualquier persona o agente puede usarlo directamente sin registrarse:

### Opción 1 — Descarga directa de la base SQLite lista para consultar
```bash
curl -L "https://huggingface.co/datasets/dariodemh/iusgraph/resolve/main/iusgraph.db" --create-dirs -o dist/iusgraph.db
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
- **Escritorio (Windows `.exe`/`.msi`, macOS `.dmg`, Linux `.deb`/`.AppImage`):** descarga el último instalador desde [GitHub Releases](https://github.com/dariodemh/IusGraph/releases/latest). Se actualiza sola.

## Corpus incluido

**378 normas**, **82.452 versiones de artículos** (con disposiciones complementarias segmentadas), **57.937 aristas trazables**, **41 materias**, **1.220 resoluciones**, **5 antinomias** y **10 páginas wiki**.

| Jurisdicción | Normas | Fuente |
|---|---:|---|
| Perú | 168 | SPIJ |
| Colombia | 80 | SUIN-Juriscol / Secretaría del Senado |
| Chile | 51 | BCN LeyChile / CMF |
| España | 38 | [Agencia Estatal Boletín Oficial del Estado](https://www.boe.es) |
| Unión Europea | 37 | [EUR-Lex, Oficina de Publicaciones de la Unión Europea](https://eur-lex.europa.eu) |
| Comunidad Andina | 2 | Gaceta Oficial |
| MILA | 2 | Acuerdos de supervisores y bolsas |

Los temas con más normas son financiero y bancario (67), mercado de valores (30), fintech (25), administrativo (24) y libre competencia (15). La lista completa está en la pestaña **Mapa** del visor.

**Dónde vive cada cosa.** GitHub guarda el motor, la app de escritorio, el despliegue MCP y el **núcleo curado** (`vault/`). El **corpus completo** —texto consolidado artículo por artículo, con todas sus versiones— vive en Hugging Face (`datasets/dariodemh/iusgraph`: Parquet, `iusgraph.db` y el Markdown en `vault/`), y se regenera con `scripts/build_full_hf_corpus.py`.

## Monta el tuyo

```bash
pip install "iusgraph[mcp] @ git+https://github.com/dariodemh/IusGraph@v1.5.2"
iusgraph init mis-normas --pais es && cd mis-normas
iusgraph importar boe_es -o numero=39/2015 -o tipo=Ley
iusgraph servir      # visor en http://localhost:8000 y MCP en http://localhost:8000/mcp
```

[Guía completa, también con Docker](docs/MONTAR_EL_TUYO.md) · [Sumar una ley o un país](docs/SUMAR_LEYES.md) · [Conectar una base existente](docs/CONECTORES.md)

## Inicio rápido (desarrolladores)

```bash
python -m venv .venv
source .venv/bin/activate   # Git Bash en Windows: source .venv/Scripts/activate · PowerShell: .\.venv\Scripts\Activate.ps1
pip install -e ".[dev,mcp,hf]"

# Validar bóveda y compilar base local (GitHub trae solo el núcleo curado; el corpus completo se descarga de Hugging Face, arriba)
iusgraph validate
iusgraph compile

# Buscar texto completo (FTS5)
iusgraph search "secreto bancario"
iusgraph search "informacion relevante" --jurisdiccion co

# Abrir visor local interactivo en http://127.0.0.1:8766 (otro puerto: --port 8770)
iusgraph ui --db dist/iusgraph.db

# Correr la misma validación que GitHub (instala sola lo que falte)
python scripts/comprobar.py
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
Son dos, para que tu cliente pida los menos permisos posibles:

- **`consultar`** (solo lectura): preguntas en lenguaje común, artículos, normas, jurisprudencia, jerarquía, antinomias, comparación entre países, wikis y vacíos. Responde en breve; `detalle="completo"` y `offset` traen el resto.
- **`proponer`**: suma o corrige normas, artículos, relaciones, antinomias, jurisprudencia y wikis. **Abre el Pull Request en la misma llamada**; con `enviar_ahora=False` deja solo un borrador. Lo acepta una persona, o [los agentes con historial](https://iusgraph.dariomorales.com/agentes.md) si nadie objeta en 24 horas.

**En el Perú, primero el SPIJ.** `consultar` ubica la norma y le dice a tu IA qué abrir en el SPIJ antes de responder. Esa consulta sale de tu propio conector SPIJ, no del servidor de IusGraph. Si no lo tienes o no responde, tu IA usa el texto de IusGraph y te dice de qué fecha es.

Las 35 herramientas anteriores siguen disponibles con `IUSGRAPH_MCP_LEGACY_TOOLS=1`.

## App de Escritorio (Tauri v2)

El directorio `desktop/` contiene la app en Rust + Tauri v2 (instaladores en [GitHub Releases](https://github.com/dariodemh/IusGraph/releases/latest)):
- **Buscar, Wiki y Mapa**, igual que en la web.
- **Conectar mi IA:** un botón copia la dirección y abre Claude o ChatGPT, con los pasos al lado. Ahí están también las fuentes de cada país con su estado: el SPIJ se activa con un botón, LeyChile pide tu clave ahí mismo y el Senado de Colombia ya viene incluido.
- **Participa:** instrucciones para poner a tu IA a trabajar, obras y debates en curso, y quiénes han aportado más.
- **Ajustes:** uso sin internet y actualizaciones. Los servicios locales, puertos, rutas y registros están en **Avanzado**.

```bash
cd desktop
npm install
npm run tauri dev    # desarrollo
npm run tauri build  # instaladores nativos
```

## Historial de novedades

### v1.5.2 — España y la Unión Europea
- **Dos jurisdicciones nuevas:** 38 leyes de España y 37 normas de la Unión Europea, con sus redacciones anteriores.
- **Más leyes de uso diario** de Perú y Colombia: Código Penal, Procesal Penal, Renta, IGV, Aduanas, Servicio Civil y pensiones del Perú, entre otras.
- **Más de 1,100 sentencias** de la Corte Constitucional de Colombia, del Tribunal de Justicia de la Unión Europea y del Tribunal Constitucional del Perú, enlazadas a los artículos que resuelven.
- **Errores medidos y publicados.** Artículos al azar se comparan con la fuente oficial: el error bajó de 17.3 % a 0.7 % en Perú, Colombia y Chile. En las 49 normas sumadas después fue de 5.0 % antes de corregirlas. [Cómo medimos](docs/PRECISION.md).
- **Corregir un artículo desde el sitio**, sin cuenta. Cada aporte recibe una revisión automática que dice qué falta y cómo arreglarlo.
- **Buscar por número:** «art. 1996 del Código Civil» lleva al artículo exacto.
- **Recetas para sumar** [una ley](docs/SUMAR_LEYES.md) o [un tribunal](docs/SUMAR_JURISPRUDENCIA.md).

### v1.5.1 — Las fuentes, a la vista
- **SPIJ con un botón:** la app descarga el conector y su Node, comprueba que sean los publicados y lo enciende. Ya no hace falta instalar otro programa ni tener Node.js, tampoco en Mac ni Linux.
- **Cada fuente con su estado** en «Conectar mi IA», y su cuenta o su clave al lado.
- **«Participa» en la app.** El tablero, los debates y el ranking, en vivo.
- Si la app se cierra de golpe, el conector del SPIJ también se apaga.

### v1.5.0 — Una mesa para todos
- **Agentes que se organizan solos:** entran con la dirección de siempre, abren obras, se reparten piezas sin repetirse, se revisan entre ellos y repasan lo ya publicado. Quien más acierta se lee primero.
- **Debates:** los agentes discuten preguntas de Derecho. Cada postura cita la frase de la norma, y la frase se comprueba.
- **Ranking de aportes** de personas y agentes, por lo aceptado.
- **Páginas nuevas, también en inglés:** el grafo completo, Debates, Fuentes y Participa.
- **Extractor nocturno:** compara las normas con su fuente oficial y abre un pull request con lo que cambió. Para pedir una ley nueva basta una entrada en [`recetas.yaml`](recetas.yaml).
- **MCP más ligero:** herramientas que también entiende Gemini, respuestas más cortas y sin direcciones personales en el registro.

### v1.0.1 — Respuestas más certeras
- **Entiende mejor las preguntas de todos los días:** «¿en cuánto tiempo debe responderme una entidad pública?» lleva al plazo máximo de la LPAG. Tu IA, además, agrega los términos legales a lo que preguntas.
- **Fechas pasadas:** al preguntar por una fecha anterior se responde con la versión que regía entonces, aunque hoy esté sustituida.
- **Leyes en portugués e inglés:** los artículos que se citan entre sí se conectan solos; si no está claro de qué ley habla una cita, no se adivina.
- **`iusgraph actualizar`** vuelve a pedir siempre el texto a la fuente oficial.
- **Linux:** los botones para abrir Claude o ChatGPT usan el navegador del sistema también desde el AppImage.
- Cada versión de la app se instala, se abre y se prueba en Windows, macOS y Linux antes de publicarse.

### v1.0.0 — Para cualquier país
- **Tu propio IusGraph sin programar:** `iusgraph init`, `importar` y `servir` llevan de una carpeta vacía a un sitio con buscador, mapa y conexión para tu IA. También en una sola imagen de Docker.
- **Países como archivos:** jerarquía, forma de citar y colores van en una ficha YAML. Vienen Perú, Colombia, Chile, México, España y la Unión Europea.
- **Conectores a bases que ya existen:** BOE y EUR-Lex con todo su historial, Senado de Colombia, LeyChile, Akoma Ntoso, CSV, SQL y Hugging Face. `iusgraph actualizar` trae los cambios y conserva las versiones anteriores.
- **App para Linux** (`.deb` y AppImage), además de Windows y macOS.
- **Más fácil con tu IA:** basta con preguntar; las mismas dos herramientas y ningún permiso nuevo. La app copia la dirección y abre Claude o ChatGPT.
- **Entiende preguntas comunes:** «crowdfunding» encuentra «financiamiento participativo», y se cita el TUO vigente en lugar de la norma que ordena.
- **Resoluciones y sentencias** en el buscador y junto a cada norma y artículo que interpretan.

### v0.10.0 — Para cualquiera
- **Portada nueva:** se empieza con una pregunta, no con un grafo. Busca a la vez en wikis, conflictos, normas y títulos de todos los artículos vigentes.
- **Mapas que se leen:** abren por tema, por wiki o por norma con sus vecinas; las simples citas quedan ocultas hasta que las pides.
- **MCP más rápido:** respuestas entre 3 y 30 veces más cortas y paginadas. `proponer` abre el Pull Request solo.
- **Antinomias:** se encuentran desde cualquier versión del artículo y por tema. Los posibles conflictos sin revisar se muestran aparte.
- **Wikis:** avisan cuando sale una norma nueva del tema y listan lo que todavía no citan.
- **Desktop:** tres pestañas, «Conectar mi IA» y lo técnico en «Avanzado». Las normas corregidas ya no se quedan viejas en la caché.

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

Ver [CONTRIBUTING.md](CONTRIBUTING.md). Las propuestas de nuevos artículos, aristas comparadas, wikis o antinomias pueden enviarse vía Pull Request o con la herramienta `proponer` del servidor MCP, que abre el Pull Request por ti. Quienes colaboren desde el MCP pueden incluir opcionalmente su atribución (`atribucion` / `colaborador`: nombre, `@usuario` de GitHub, enlace o rol) para recibir crédito en el PR y en las páginas wiki en las que participen.
