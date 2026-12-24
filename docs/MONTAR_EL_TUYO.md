# Monta tu propio IusGraph

Un sitio con las normas de tu país, su buscador, su mapa y una dirección para que tu IA las consulte. No hace falta programar. Funciona en Linux, macOS y Windows.

## 1. Instala

Con Python 3.11 o superior:

```bash
pip install "iusgraph[mcp] @ git+https://github.com/dariodemh/IusGraph@v1.5.2"
```

O solo con Docker, sin instalar Python:

```bash
alias iusgraph='docker run --rm -v "$PWD:/proyecto" ghcr.io/dariodemh/iusgraph:1'
```

## 2. Crea el proyecto

```bash
iusgraph init mis-normas --pais es
cd mis-normas
```

Vienen incluidos Perú (`pe`), Colombia (`co`), Chile (`cl`), México (`mx`), España (`es`) y la Unión Europea (`ue`). Para otro país agrega su nombre y se crea una ficha lista para ajustar ([cómo se llena](PAISES.md)):

```bash
iusgraph init normas-bolivia --pais bo --nombre-pais "Bolivia"
```

Con el alias de Docker, entra antes a una carpeta vacía y usa `iusgraph init . --pais es`.

## 3. Trae normas

```bash
iusgraph conectores                                   # qué fuentes hay
iusgraph importar boe_es -o numero=39/2015 -o tipo=Ley --materias materia/administrativo
```

¿Tus normas ya están en un Excel guardado como CSV, en una base SQL, en Akoma Ntoso o en Hugging Face? Mira [CONECTORES.md](CONECTORES.md).

Para traer los cambios de la fuente más adelante, sin perder las versiones anteriores:

```bash
iusgraph actualizar
```

## 4. Ábrelo

```bash
iusgraph servir
```

- Visor: <http://localhost:8000>
- Dirección para tu IA: <http://localhost:8000/mcp>

Con Docker: `docker compose up -d`. El sitio se recompila solo cuando cambian los archivos; si un archivo tiene un error, avisa en la consola y sigue mostrando la última versión buena.

## 5. Publícalo (opcional)

**Solo la web.** `iusgraph export-web` genera una carpeta estática que sirve en cualquier hosting, incluido GitHub Pages.

**Web y conexión para la IA.** Sube la carpeta a un servidor con Docker y pon delante un proxy con HTTPS (Caddy, Nginx, Traefik) apuntando al puerto 8000. Claude y ChatGPT necesitan una dirección `https://`. El visor y la consulta son públicos para quien tenga la dirección: no guardes ahí nada reservado.

Completa entonces `iusgraph.yaml`:

```yaml
nombre: Normas de Bolivia
descripcion: Las normas de Bolivia, explicadas y conectadas.
pais_principal: bo
web_url: https://normas.ejemplo.org
mcp_url: https://normas.ejemplo.org/mcp
repositorio: organizacion/normas-bolivia   # a dónde van las propuestas
aviso: Proyecto de la Facultad de Derecho. No reemplaza la publicación oficial.
```

Para recibir propuestas como Pull Requests, define en el servidor la variable `IUSGRAPH_GITHUB_TOKEN` con permiso solo sobre ese repositorio. Sin ella, las propuestas quedan guardadas en `.iusgraph/datos/buzon_salida/`.

## Qué funciona en cualquier país y qué no

| Función | Alcance |
|---|---|
| Guardar versiones, buscar, comparar, mapas, wikis, MCP | Cualquier país |
| Jerarquía entre normas | La que digas en la ficha del país |
| Detectar solo que un artículo remite a otro | Textos en español, portugués e inglés. En otros idiomas, las relaciones se agregan a mano |
| Traer el historial completo de cada artículo | Donde la fuente lo publica: España (BOE), Unión Europea (EUR-Lex), archivos Akoma Ntoso con fechas y tablas con vigencia |
| Interfaz | Español |
