# Publicar desde GitHub

El flujo [`publicar-corpus.yml`](../.github/workflows/publicar-corpus.yml) publica el corpus en Hugging Face sin usar la PC de nadie. **Viene apagado:** mientras no exista la variable `PUBLICAR_HF`, solo ensaya.

## Qué hace

1. Baja de Hugging Face el corpus completo (`vault/`) y la base publicada.
2. Le suma lo aceptado en `main`, también las relaciones que siguen en `proposals/`, lo valida y lo compila, igual que `iusgraph publish-hf`.
3. Lo compara con lo publicado (`python -m iusgraph.robot`) y decide:

| Resultado | Cuándo | Qué pasa |
|---|---|---|
| `nada` | No cambió nada | Termina |
| `incompleta` | Hay una norma nueva sin artículos | No se publica |
| `solo` | Solo suma relaciones o cambia wikis, dentro de los topes | Puede salir sola |
| `automatico` | Textos, vigencias y normas nuevas, sin pasar los frenos | Sale sola en modo `automatico`; si no, espera la aprobación |
| `persona` | Algo se retira, el cambio es muy grande o se acaba de volver a una versión anterior | Espera la aprobación siempre |

Si se perdería un artículo o una tabla bajaría de filas, el flujo falla y no publica.

## Encenderlo

1. En GitHub, *Settings → Environments*, crea `hf-visto-bueno` con una persona en *Required reviewers*, y `hf-automatico` sin ella. Limita los dos a la rama `main`. **Hazlo antes del paso 3:** si un entorno no existe, GitHub lo crea sin protección.
2. En Hugging Face, *Settings → Trusted Publishers* del dataset, agrega GitHub Actions con el repositorio escrito igual que en GitHub, con sus mayúsculas (`dariodemh/IusGraph`), la rama `main` y el flujo `publicar-corpus.yml`. Así no hay ninguna clave guardada ([documentación](https://huggingface.co/docs/hub/main/trusted-publishers)).
3. En GitHub, *Settings → Secrets and variables → Actions → Variables*, crea `PUBLICAR_HF` con `visto-bueno`. Cuando haya confianza, cámbiala a `solo` (salen solas las relaciones y wikis) o a `automatico` (sale solo todo lo aceptado en `main`, salvo lo que pasa los frenos de [`robot.py`](../src/iusgraph/robot.py)).

Encendido, revisa cada día a las 08:00 UTC si hay algo por publicar. Para apagarlo, borra la variable.

## Volver a la versión anterior

En *Actions → Publicar el corpus → Run workflow*, escribe `anterior` en `volver_a`, o el commit de Hugging Face al que quieres volver. Primero muestra qué archivos cambiarían y, con la aprobación de una persona, deja el dataset como estaba. La historia no se borra, así que volver también se puede deshacer.

Después de volver, nada sale solo hasta que una persona apruebe la siguiente publicación. Revierte también en GitHub el cambio que causó el problema: si no, la siguiente publicación lo trae de nuevo.

## Los límites de los agentes

Los agentes no publican ni tienen la clave: solo pueden hacer entrar relaciones y wikis en `main` ([`decidir.py`](../src/iusgraph/decidir.py)). Entran hasta 20 propuestas por día entre todos y 5 de cada agente. Si una persona usa el botón **Revert** de GitHub en una propuesta aceptada, quien la envió y quienes la aprobaron pierden su historial, y a quien la envió se las acepta una persona hasta que lo recupere.

## Guardar las fuentes

`python scripts/copiar_fuentes_a_hf.py usuario/iusgraph-fuentes` muestra qué textos bajados de las fuentes subiría a un dataset privado, y con `--subir` los sube. No borra nada.

## El SPIJ

El SPIJ no contesta a los servidores de GitHub. `scripts/build_full_hf_corpus.py` puede leerlo a través de un [conector](https://github.com/dariodemh/spijmcp) que esté en marcha en otro equipo: pon su dirección en `IUSGRAPH_SPIJ_URL` y, si pide clave, `IUSGRAPH_SPIJ_TOKEN`. Quien tenga la dirección puede usar ese conector, así que guárdala como secreto.
