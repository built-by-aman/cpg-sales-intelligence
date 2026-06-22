# Multi-purpose image for cpg-sales-intelligence.
# Builds an environment capable of running the API, the UI, or the pipeline.
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# System packages kept minimal; add build tools only if a wheel is missing.
RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential \
    && rm -rf /var/lib/apt/lists/*

# Install dependencies first for better layer caching.
COPY requirements.txt ./
RUN pip install -r requirements.txt

# Project metadata and source.
COPY pyproject.toml ./
COPY code ./code
COPY docs ./docs
COPY logs ./logs

# `code/` is the import root (see pyproject).
ENV PYTHONPATH=/app/code

# Default entrypoint launches the API; override for UI or pipeline runs.
EXPOSE 8000
CMD ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000"]
