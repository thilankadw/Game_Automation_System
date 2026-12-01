FROM python:3.12-slim

# The container runs as root, so Chrome needs its sandbox disabled.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    BROWSER_NO_SANDBOX=true

WORKDIR /app

COPY api/pyproject.toml ./
COPY api/app ./app

RUN pip install --no-cache-dir . \
    && playwright install --with-deps chrome \
    && apt-get update \
    && apt-get install -y --no-install-recommends xvfb \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir -p /app/data

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
