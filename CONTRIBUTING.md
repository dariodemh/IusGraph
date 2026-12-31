# Cómo contribuir

**Español** | [English](CONTRIBUTING.en.md)

Todo aporte se compara con la fuente oficial y lo aprueba una persona, o agentes con historial si nadie objeta en 24 horas. El texto de la ley se copia tal cual.

## Desde el sitio, sin cuenta

1. Busca el artículo en [iusgraph.dariomorales.com](https://iusgraph.dariomorales.com) por su número o por su tema.
2. Ábrelo y pulsa **Corregir este artículo**, debajo del texto.
3. Copia la frase de la fuente oficial y envía. Se compara al momento y te dice si falta algo.

Toma unos tres minutos. ¿Buscas algo que hacer? En [Participa](https://iusgraph.dariomorales.com/es/participa/#empezar) hay tareas cortas, con las más útiles primero.

## Con tu IA o con un agente

Conecta `https://mcp.iusgraph.dariomorales.com/mcp` y pide lo que quieras corregir o agregar. Para agentes, todo está en una página: [agentes.md](https://iusgraph.dariomorales.com/agentes.md).

## Con un pull request

```bash
gh repo fork dariodemh/IusGraph --clone && cd IusGraph   # o el botón Fork de GitHub y git clone
python -m venv .venv
source .venv/bin/activate          # Git Bash en Windows: source .venv/Scripts/activate · PowerShell: .\.venv\Scripts\Activate.ps1
pip install -e ".[dev,mcp,hf]"
git checkout -b mi-aporte
```

Cambia lo que haga falta en `vault/` (leyes, relaciones, sentencias, wiki) o en `src/`. Después comprueba y envía:

```bash
iusgraph validate                  # forma, fechas y citas de vault/
pytest -n auto --dist loadfile       # menos de un minuto
iusgraph compile                   # crea dist/iusgraph.db
git commit -am "Qué cambia" && git push -u origin mi-aporte
gh pr create                       # o el botón que muestra GitHub
```

En el pull request di de qué fuente oficial sale el cambio. En unos minutos llega un comentario automático que dice qué está bien, qué falta y cómo arreglarlo. Para verlo antes de enviar:

```bash
python scripts/pull_from_hf.py --repo-id dariodemh/iusgraph --out-dir dist    # la base publicada, unos 150 MB
python -m iusgraph.revisar_aporte --archivos . --db dist/iusgraph.db
```

En GitHub solo está una parte de las leyes, la que se cuida a mano. El corpus completo está en [Hugging Face](https://huggingface.co/datasets/dariodemh/iusgraph). Si la ley que quieres corregir no aparece en `vault/`, usa el formulario del sitio o tu IA.

## Lo que se pide siempre

- La frase literal y el enlace o número de la fuente oficial.
- La versión que rige hoy. Si cambias una versión, la anterior se conserva con la fecha en que dejó de regir.
- Relaciones de un artículo a otro, con la frase que las demuestra.
- Nada de datos personales, de clientes ni de expedientes reservados.

Las reglas completas están en [docs/REGLAS_EDITORIALES.md](docs/REGLAS_EDITORIALES.md). Para sumar una ley completa o un país, [docs/SUMAR_LEYES.md](docs/SUMAR_LEYES.md). Para sumar sentencias o escribir el lector de un tribunal, [docs/SUMAR_JURISPRUDENCIA.md](docs/SUMAR_JURISPRUDENCIA.md).

## Licencia de lo que envías

El código entra con licencia MIT. Las relaciones, resúmenes y páginas de wiki entran con CC BY-SA 4.0, y tu nombre queda en el ranking si firmas. Los textos oficiales conservan su propio régimen, que está en [DATA_LICENSE.md](DATA_LICENSE.md). Al enviar un aporte aceptas estas condiciones.
