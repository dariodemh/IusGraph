# Guía de Contribución — LexGraph (Humanos y Agentes MCP)

¡Gracias por colaborar! LexGraph acepta aportes tanto de colaboradores humanos (vía Markdown / Pull Request) como de agentes de IA (vía herramientas MCP de propuestas en staging).

## Convención de IDs canónicos multijurisdicción

Prefijos válidos de jurisdicción (`<jur>`): `pe` (Perú), `co` (Colombia), `cl` (Chile), `mx` (México), `mila` (Mercado Integrado Latinoamericano), `can` (Comunidad Andina), `int` (Internacional).

- **Materia:** `materia/<rama>/<subrama>` (ej. `materia/mercado-valores/integracion-mila`)
- **Norma:** `<jur>/<tipo>/<numero>` (ej. `pe/ley/27444`, `co/ley/964-2005`, `mila/mou/2010-supervisores`)
- **Artículo versionado:** `<jur>/<tipo>/<numero>/art/<articulo>@<YYYY-MM-DD>` (ej. `pe/const/1993/art/87@2026-07-28`, `co/decreto/2555-2010/art/5-2-4-1-5@2010-07-15`)
- **Jurisprudencia:** `<jur>/jur/<organo>/<expediente>` (ej. `pe/jur/tc/02050-2002-aa-tc`)
- **Antinomia:** `antinomia/<slug>`
- **Proyecto de Ley:** `<jur>/pl/<anio>-<numero>`
- **Arista:** `arista/<slug>`

## Niveles de confianza (`nivel_confianza`)

- `parser`: extraída automáticamente de remisiones explícitas del texto normativo.
- `llm`: propuesta generada por un agente vía MCP o script asistido (pendiente de verificación).
- `verificado_humano`: revisada y aprobada por un colaborador humano mediante Pull Request o `lexgraph apply-proposal --verify`.

## Flujo para agentes externos vía MCP

1. El agente consulta el grafo usando `buscar_texto`, `buscar_por_materia`, `obtener_contexto_articulo` o `comparar_jurisdicciones`.
2. Para sugerir cambios, el agente invoca `proponer_articulo`, `proponer_arista` o `proponer_antinomia` declarando obligatoriamente `fuente_oficial` (ej. `SPIJ`, `SUIN-Juriscol`, `El Peruano`, `Diario Oficial`) y `justificacion`.
3. El servidor valida el esquema y guarda la propuesta en `proposals/<proposal_id>.json` **sin modificar `vault/` directamente**.
4. Un mantenedor revisa las propuestas (`lexgraph list-proposals`), las promueve con `lexgraph apply-proposal <proposal_id> --verify`, ejecuta `lexgraph validate && lexgraph compile` y publica el dataset actualizado a Hugging Face Hub.

## Flujo directo para colaboradores humanos

1. Crea una rama nueva (`git checkout -b feat/mi-aporte`).
2. Agrega o edita los archivos Markdown en `vault/` indicando `id_spij` (Perú) o `id_suin` (Colombia) cuando corresponda.
3. Ejecuta `lexgraph validate` y `pytest`.
4. Abre un Pull Request indicando la fuente oficial verificada.
