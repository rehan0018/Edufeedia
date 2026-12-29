# ==============================================================================
# Edufeedia Production Dockerfile
# Multi-stage secure build for FastAPI backend
# ==============================================================================

FROM python:3.12-slim AS builder

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    curl \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Final Production Image
FROM python:3.12-slim

WORKDIR /app

# Create non-root unprivileged app user for under-18 container security
RUN groupadd -r edufeedia && useradd -r -g edufeedia edufeedia

COPY --from=builder /usr/local /usr/local

COPY --chown=edufeedia:edufeedia . /app
RUN chmod +x /app/entrypoint.sh

USER edufeedia

EXPOSE 8000

ENV ENVIRONMENT=production
ENV PYTHONUNBUFFERED=1
ENV FORWARDED_ALLOW_IPS="10.0.0.0/8,172.16.0.0/12,192.168.0.0/16"
ENV UVICORN_WORKERS=2

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/live').read()"

ENTRYPOINT ["/app/entrypoint.sh"]
CMD ["sh", "-c", "exec python -m uvicorn app.main:app --app-dir backend --host 0.0.0.0 --port 8000 --workers ${UVICORN_WORKERS} --proxy-headers --forwarded-allow-ips=\"${FORWARDED_ALLOW_IPS}\""]
