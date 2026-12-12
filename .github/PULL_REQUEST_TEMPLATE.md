## Resumen del aporte jurídico / técnico

- **Tipo de cambio:** (ej. nueva norma / artículos, aristas, antinomia, jurisprudencia, observación pública, wiki, proyecto de ley, mejora de motor)
- **Fuente oficial verificada:** (El Peruano, SPIJ, SUIN-Juriscol, Congreso, TC, Poder Judicial, SMV, SBS, etc.)
- **Id SPIJ/SUIN y fecha de verificación de vigencia:** (ej. `H1437910`, 2026-12-12)
- **Nivel de confianza asignado:** `parser` / `llm` / `verificado_humano` (`observacion_humana` solo para observaciones)

## Checklist de validación

- [ ] Los IDs siguen la convención canónica (`pe/<tipo>/<num>`, `@YYYY-MM-DD`, `<norma>/prov/<n>`, `wiki/<slug>`, `obs/<ULID>`).
- [ ] Solo se incluyen textos oficiales (dominio público) y anotaciones propias de la comunidad.
- [ ] Versión vigente verificada en fuente oficial (SPIJ/SUIN), con id y fecha indicados arriba.
- [ ] Versiones anteriores cerradas (`vigente_hasta` + `SUSTITUIDO`/`MODIFICADO`) y `linaje_id` declarado si hubo renumeración de TUO.
- [ ] Sin "Norma A/B": las normas se nombran por su nombre real.
- [ ] Las observaciones públicas no contienen datos confidenciales (clientes, expedientes reservados, datos personales).
- [ ] No se persistieron aristas derivadas (`arista/intra/…`, `arista/ref/…`) salvo supresiones con `motivo_supresion` o aristas `llm`/verificadas con ancla literal.
- [ ] `lexgraph validate` pasa sin errores.
- [ ] `pytest` y `lexgraph compile` pasan sin errores.
