# Single multi-purpose image for cpg-sales-intelligence.
# Docker-compose spins up three services (pipeline, api, ui) all using
# this same image — only the `command` differs. Keeps the build matrix
# trivial and means the layered pip install is cached across all three.
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Build-essential covers the few pure-python packages with sdist-only releases
# at any given pin; we strip apt lists afterwards to keep the image small.
RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential \
    && rm -rf /var/lib/apt/lists/*

# Install dependencies first so requirements changes don't bust the source
# layer cache.
COPY requirements.txt ./
RUN pip install -r requirements.txt

# Project metadata + source.
COPY pyproject.toml ./
COPY code ./code
COPY docs ./docs
COPY logs ./logs

# Ensure data/ exists so a mounted-empty volume still has the medallion
# subfolders the pipeline expects. `data/` itself is intended to be a
# docker-compose volume mount; treat anything inside `data/` here as
# fall-back, not as the build artefact.
RUN mkdir -p /app/data/raw /app/data/bronze /app/data/silver /app/data/gold

# `code/` is the import root (see pyproject.toml `pythonpath = ["code"]`).
ENV PYTHONPATH=/app/code

# Default command is the API. docker-compose overrides this per service.
EXPOSE 8000 8501
CMD ["uvicorn", "api.app:app", "--host", "0.0.0.0", "--port", "8000"]
