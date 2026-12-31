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
git checkout -b mi-aporte
```

Cambia lo que haga falta en `vault/` (leyes, relaciones, sentencias, wiki) o en `src/`. Después comprueba y envía:

```bash
python scripts/comprobar.py        # lo mismo que corre GitHub, en tu computadora (en macOS y Linux, python3)
git add -A && git commit -m "Qué cambia" && git push -u origin mi-aporte
gh pr create                       # o el botón que muestra GitHub
```

Ese comando funciona en Windows, macOS y Linux con Python 3.11 o posterior. La primera vez instala lo necesario en `.venv`; después tarda alrededor de un minuto, según tu computadora. Si solo cambiaste leyes o wiki, agrega `--rapido` y termina en segundos. GitHub lo repite al recibir el pull request, porque un aporte no se acepta solo con que haya pasado en la computadora de quien lo envía.

En el pull request di de qué fuente oficial sale el cambio. En unos minutos llega un comentario automático que dice qué está bien, qué falta y cómo arreglarlo. Para verlo antes de enviar, activa el entorno y compara con la base publicada:

```bash
source .venv/bin/activate          # Git Bash en Windows: source .venv/Scripts/activate · PowerShell: .\.venv\Scripts\Activate.ps1
python scripts/pull_from_hf.py --repo-id dariodemh/iusgraph --out-dir dist    # la base publicada, unos 150 MB
python -m iusgraph.revisar_aporte --archivos . --db dist/iusgraph.db
```

Con el entorno activado y esa base también puedes correr en tu computadora:

| Para qué | Comando |
| --- | --- |
| Abrir el visor en tu navegador | `iusgraph ui --db dist/iusgraph.db` |
| Buscar | `iusgraph search "secreto bancario"` |
| Comparar una norma con su fuente oficial | `iusgraph nocturno --norma co/ley/1231-2008` (si algo cambió, lo escribe en `vault/`) |
| Conectar tu IA a tu copia | `iusgraph mcp --db dist/iusgraph.db --proposals-dir proposals` |

En GitHub solo está una parte de las leyes, la que se cuida a mano. El corpus completo está en [Hugging Face](https://huggingface.co/datasets/dariodemh/iusgraph). Si la ley que quieres corregir no aparece en `vault/`, usa el formulario del sitio o tu IA.

## Lo que se pide siempre

- La frase literal y el enlace o número de la fuente oficial.
- La versión que rige hoy. Si cambias una versión, la anterior se conserva con la fecha en que dejó de regir.
- Relaciones de un artículo a otro, con la frase que las demuestra.
- Nada de datos personales, de clientes ni de expedientes reservados.

Las reglas completas están en [docs/REGLAS_EDITORIALES.md](docs/REGLAS_EDITORIALES.md). Para sumar una ley completa o un país, [docs/SUMAR_LEYES.md](docs/SUMAR_LEYES.md). Para sumar sentencias o escribir el lector de un tribunal, [docs/SUMAR_JURISPRUDENCIA.md](docs/SUMAR_JURISPRUDENCIA.md). Para quien mantiene el proyecto: [publicar desde GitHub](docs/PUBLICAR_DESDE_GITHUB.md) y [manual de marca](docs/MANUAL_DE_MARCA.md).

## Licencia de lo que envías

El código entra con licencia MIT. Las relaciones, resúmenes y páginas de wiki entran con CC BY-SA 4.0, y tu nombre queda en el ranking si firmas. Los textos oficiales conservan su propio régimen, que está en [DATA_LICENSE.md](DATA_LICENSE.md). Al enviar un aporte aceptas estas condiciones.
