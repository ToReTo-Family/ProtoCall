FROM ghcr.io/astral-sh/uv:0.12.23 AS uv
FROM nvidia/cuda:12.4.1-cudnn-runtime-ubuntu22.04
ENV DEBIAN_FRONTEND=noninteractive PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    UV_PYTHON_INSTALL_DIR=/opt/python HF_HOME=/home/appuser/.cache/huggingface \
    PATH=/app/.venv/bin:/usr/local/bin:/usr/bin:/bin
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates ffmpeg libsndfile1 libgomp1 curl \
    && rm -rf /var/lib/apt/lists/*
COPY --from=uv /uv /uvx /usr/local/bin/
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
COPY source ./source
RUN uv python install 3.12 && uv sync --frozen --extra ml --no-dev --python 3.12
COPY requirements-web.txt ./
COPY docker/ml_constraints.py /tmp/ml_constraints.py
# Preserve every version resolved by the original ML lockfile.
RUN /app/.venv/bin/python /tmp/ml_constraints.py > /tmp/ml-constraints.txt \
    && uv pip install --python /app/.venv/bin/python -c /tmp/ml-constraints.txt -r requirements-web.txt
COPY webapp ./webapp
COPY config.py pipeline.yaml ./
RUN useradd --uid 10001 --create-home appuser \
    && mkdir -p /app/data/web /app/logs /home/appuser/.cache/huggingface \
    && chown -R appuser:appuser /app /home/appuser
USER appuser
CMD ["celery", "-A", "webapp.tasks:celery", "worker", "-Q", "gpu", "--concurrency=1", "--loglevel=INFO", "--max-tasks-per-child=1", "--hostname=gpu@%h"]
