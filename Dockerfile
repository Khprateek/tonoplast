# Production Dockerfile for Tonoplast Community (Cockpit SPA + REST API + DuckDB)
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    TONOPLAST_DB_PATH=/app/data/tonoplast_db.duckdb \
    TONOPLAST_API_PORT=8000

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY pyproject.toml ./
COPY src/ ./src/
RUN pip install --no-cache-dir --no-deps -e .
COPY assets/ ./assets/
COPY docs/ ./docs/
COPY scripts/ ./scripts/
COPY .env.example ./.env

# Create non-root runtime user and ensure writable /app/data/raw without baking synthetic demo data;
# entrypoint.py seeds demo rows on boot only when TONOPLAST_DEMO_MODE=true and data/raw is empty.
RUN useradd --create-home --shell /bin/bash tonoplast \
    && mkdir -p /app/data/raw \
    && chown -R tonoplast:tonoplast /app

USER tonoplast

EXPOSE 8000

HEALTHCHECK --interval=20s --timeout=5s --start-period=10s --retries=3 \
    CMD curl -f http://localhost:8000/health || exit 1

ENTRYPOINT ["python", "scripts/entrypoint.py"]
