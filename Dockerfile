FROM python:3.11-slim

WORKDIR /app

# Install system dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    && rm -rf /var/lib/apt/lists/*

# Copy project metadata first (better layer caching), then install from pyproject
COPY pyproject.toml README.md ./
COPY jiro/ ./jiro/
COPY scripts/ ./scripts/
RUN pip install --no-cache-dir .

# Create data directory
RUN mkdir -p /data

# Nested names: JIRO_SECTION__KEY. Flat names like JIRO_DB_PATH are ignored.
ENV JIRO_DB__PATH=/data/jiro.db
ENV JIRO_SERVER__HOST=0.0.0.0
ENV JIRO_SERVER__PORT=8000
# Single-user container default: auth is off, so the non-loopback startup guard
# needs an explicit opt-in. Enable auth and set JIRO_AUTH__JWT_SECRET before
# sharing the container.
ENV JIRO_SERVER__INSECURE=true

EXPOSE 8000

# Health check
HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
    CMD python -c "import httpx; httpx.get('http://localhost:8000/health')" || exit 1

CMD ["python", "-m", "uvicorn", "jiro.server:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
