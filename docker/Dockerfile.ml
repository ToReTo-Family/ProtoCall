# syntax=docker/dockerfile:1
FROM ghcr.io/astral-sh/uv:0.12.23 AS uv
FROM nvidia/cuda:12.4.1-cudnn-runtime-ubuntu22.04 AS ml-runtime
ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_PYTHON_INSTALL_DIR=/opt/python \
    UV_LINK_MODE=copy \
    HF_HOME=/app/model_cache/huggingface \
    PATH=/app/.venv/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates ffmpeg libsndfile1 libgomp1 passwd \
    && rm -rf /var/lib/apt/lists/*
COPY --from=uv /uv /uvx /usr/local/bin/
WORKDIR /app
RUN useradd --uid 10001 --create-home appuser && \
    mkdir -p /app/data/web /app/logs /app/model_cache/huggingface && \
    chown -R appuser:appuser /app/data /app/logs /app/model_cache

FROM ml-runtime AS ml-app
# Python and third-party packages stay cached when only application code changes.
RUN --mount=type=cache,target=/root/.cache/uv \
    uv python install 3.12
ENV UV_PYTHON_DOWNLOADS=never
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --extra ml --no-dev --no-install-project --python 3.12

COPY source ./source
COPY webapp ./webapp
COPY README.md config.py pipeline.yaml ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --extra ml --no-dev --python 3.12

USER appuser
# No dependency installation during worker or lab startup.
CMD ["celery", "-A", "webapp.tasks:celery", "worker", "-Q", "gpu", "--concurrency=1", "--loglevel=INFO", "--max-tasks-per-child=1", "--hostname=gpu@%h"]
