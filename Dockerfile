FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOST=0.0.0.0 \
    PORT=8000 \
    TWIGGY_DB_PATH=/app/db/twiggy.db \
    SIMULATOR_INTERVAL_SECONDS=20

WORKDIR /app

# Zero third-party Python or Node dependencies; stdlib only.
COPY . /app

# Ensure the default DB directory is writable (auto-seeded from db/seed.sql on first run).
RUN mkdir -p /app/db /app/data-db

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python3 -c "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:' + os.environ.get('PORT','8000') + '/api/health', timeout=3)"

CMD ["sh", "-c", "python3 -m api.server --host ${HOST:-0.0.0.0} --port ${PORT:-8000}"]
