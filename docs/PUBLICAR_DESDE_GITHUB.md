# Publicar desde GitHub

El flujo [`publicar-corpus.yml`](../.github/workflows/publicar-corpus.yml) publica el corpus en Hugging Face sin usar la PC de nadie. **Viene apagado:** mientras no exista la variable `PUBLICAR_HF`, solo ensaya.

## Qué hace

1. Baja de Hugging Face el corpus completo (`vault/`) y la base publicada.
2. Le suma lo aceptado en `main`, lo valida y lo compila, igual que `iusgraph publish-hf`.
3. Lo compara con lo publicado (`python -m iusgraph.robot`) y decide:

| Resultado | Cuándo | Qué pasa |
|---|---|---|
| `nada` | No cambió nada | Termina |
| `incompleta` | Hay una norma nueva sin artículos | No se publica |
| `solo` | Solo suma relaciones o cambia wikis, dentro de los topes | Puede salir sola |
| `persona` | Todo lo demás: textos, vigencias, retiros, normas nuevas | Espera la aprobación |

Si se perdería un artículo o una tabla bajaría de filas, el flujo falla y no publica.

## Encenderlo

1. En GitHub, *Settings → Environments*, crea `hf-visto-bueno` con una persona en *Required reviewers*, y `hf-automatico` sin ella. Limita los dos a la rama `main`. **Hazlo antes del paso 3:** si un entorno no existe, GitHub lo crea sin protección.
2. En Hugging Face, *Settings → Trusted Publishers* del dataset, agrega GitHub Actions con el repositorio, la rama `main` y el flujo `publicar-corpus.yml`. Así no hay ninguna clave guardada ([documentación](https://huggingface.co/docs/hub/main/trusted-publishers)).
3. En GitHub, *Settings → Secrets and variables → Actions → Variables*, crea `PUBLICAR_HF` con `visto-bueno`. Cuando haya confianza, cámbiala a `solo`.

Para apagarlo, borra la variable.

## El SPIJ

El SPIJ no contesta a los servidores de GitHub. `scripts/build_full_hf_corpus.py` puede leerlo a través de un [conector](https://github.com/dariodemh/spijmcp) que esté en marcha en otro equipo: pon su dirección en `IUSGRAPH_SPIJ_URL` y, si pide clave, `IUSGRAPH_SPIJ_TOKEN`. Quien tenga la dirección puede usar ese conector, así que guárdala como secreto.
