# IusGraph todo en uno: visor web + MCP para la carpeta de tu proyecto.
#   docker run --rm -v "$PWD:/proyecto" ghcr.io/dariodemh/iusgraph:1 init /proyecto --pais es
#   docker run -p 127.0.0.1:8000:8000 -v "$PWD:/proyecto" ghcr.io/dariodemh/iusgraph:1
FROM python:3.12-slim

LABEL org.opencontainers.image.source="https://github.com/dariodemh/IusGraph" \
      org.opencontainers.image.description="Grafo jurídico: visor web y MCP para las normas de cualquier país" \
      org.opencontainers.image.licenses="MIT"

WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN pip install --no-cache-dir ".[mcp,sql]" "psycopg[binary]" pymysql && rm -rf /app/src

WORKDIR /proyecto
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=4s --start-period=60s CMD ["python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/salud', timeout=3)"]
ENTRYPOINT ["iusgraph"]
CMD ["servir", "--proyecto", "/proyecto", "--host", "0.0.0.0", "--port", "8000"]
