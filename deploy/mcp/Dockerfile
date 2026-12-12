FROM python:3.12-slim

WORKDIR /app

COPY pyproject.toml README.md ./
COPY src ./src
COPY deploy/mcp/entrypoint.py ./entrypoint.py

RUN pip install --no-cache-dir ".[mcp]"

ENV PORT=80
ENV HOST=0.0.0.0
ENV IUSGRAPH_DB_PATH=/data/iusgraph.db
ENV IUSGRAPH_REFRESH_SECONDS=3600
# Aprobar no escribe en el contenedor: se envía como pull request (requiere IUSGRAPH_GITHUB_TOKEN).
ENV IUSGRAPH_ESCRITURA=propuestas

EXPOSE 80

CMD ["python", "/app/entrypoint.py"]
