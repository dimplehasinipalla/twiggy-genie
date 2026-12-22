# Twiggy Commerce API (+ /mcp later). Built by Railway from this folder.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Install dependencies first so this layer is cached when only code changes.
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY app ./app
COPY data ./data

# Don't run as root inside the container.
# appuser owns /app so it can write /app/twiggy.db when no DATABASE_URL is set.
RUN useradd --create-home appuser && chown appuser /app
USER appuser

EXPOSE 8000

# Railway sets $PORT. One worker: startup creates tables and seeds, and two workers
# doing that at the same moment could race. --proxy-headers because Railway terminates HTTPS.
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1 --proxy-headers --forwarded-allow-ips='*'"]
