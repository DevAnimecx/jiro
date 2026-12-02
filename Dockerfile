# Jiro runtime image: Alpine, no Chromium, target < 500 MB.
#
# Wheels are built in a throwaway stage so the runtime image never ships a
# compiler. Playwright/Camoufox and any JS rendering are deliberately absent:
# the default scraper is HTTP-first, which is what keeps the image small and the
# cold start short. Add a browser in a derived image if you need JS rendering.
FROM python:3.11-alpine AS builder

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# Only needed when a dependency has no musllinux wheel for this architecture.
RUN apk add --no-cache build-base libffi-dev openssl-dev

WORKDIR /build
COPY pyproject.toml README.md ./
COPY jiro/ ./jiro/
COPY scripts/ ./scripts/
RUN pip wheel --wheel-dir /wheels .

FROM python:3.11-alpine AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    JIRO_DB__PATH=/data/jiro.db \
    JIRO_SERVER__HOST=0.0.0.0 \
    JIRO_SERVER__PORT=8000 \
    JIRO_SERVER__INSECURE=true

# libstdc++ is required by the numpy/selectolax wheels; ca-certificates by the
# HTTP clients. No gcc, no Chromium, no node.
RUN apk add --no-cache ca-certificates libstdc++ \
    && addgroup -S -g 10001 jiro \
    && adduser -S -D -H -u 10001 -G jiro jiro \
    && mkdir -p /data /app \
    && chown -R jiro:jiro /data /app

WORKDIR /app

COPY --from=builder /wheels /wheels
RUN pip install --no-cache-dir --no-index --find-links=/wheels jirosearch \
    && rm -rf /wheels

# Single-user container default: auth is off, so the non-loopback startup guard
# needs an explicit opt-in. Enable auth and set JIRO_AUTH__JWT_SECRET before
# sharing the container.
USER jiro

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=5)" || exit 1

CMD ["jiro", "serve"]
