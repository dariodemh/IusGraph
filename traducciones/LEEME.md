# Traducciones

Aquí está lo que se escribió para IusGraph y se muestra también en otro idioma: la wiki, los conflictos entre normas y los resúmenes de decisiones. **El texto de las leyes no se traduce**: siempre aparece en su idioma oficial, y una frase citada se deja en ese idioma con su traducción al lado.

- `en/wiki/`, `en/antinomias/`, `en/jurisprudencia/`: una página por archivo, con el mismo nombre que el original.
- `en/textos.yaml`: nombres de materias, preguntas, notas y el vocabulario para buscar en inglés dentro de leyes escritas en español.

La primera línea de cada archivo guarda la huella del original. Si alguien cambia la página en español, la versión en inglés muestra un aviso hasta que se vuelva a traducir. Si falta una traducción, se ve el original con otro aviso.

Para saber qué falta o quedó atrás, con la base compilada en `dist/`:

```
python -m iusgraph.traducciones
```

Después de poner al día las traducciones, `python -m iusgraph.traducciones --sellar` renueva las huellas. Sella todas las que hay, así que antes revisa las que aparecían como atrasadas.
