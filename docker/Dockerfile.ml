# Этап 1: Получаем бинарный файл uv
FROM ghcr.io/astral-sh/uv:0.12.23 AS uv

# Этап 2: Базовый ML-рантайм с CUDA
FROM nvidia/cuda:12.4.1-cudnn-runtime-ubuntu22.04 AS ml-runtime
ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_PYTHON_INSTALL_DIR=/opt/python \
    HF_HOME=/app/model_cache/huggingface \
    PATH=/app/.venv/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates ffmpeg libsndfile1 libgomp1 curl passwd \
    && rm -rf /var/lib/apt/lists/*

COPY --from=uv /uv /uvx /usr/local/bin/

WORKDIR /app

# Создаем пользователя и директории заранее, чтобы COPY ниже работал с правильными правами
RUN useradd --uid 10001 --create-home appuser && \
    mkdir -p /app/data/web /app/logs /app/model_cache/huggingface && \
    chown -R appuser:appuser /app

# Этап 3: Сборка приложения
FROM ml-runtime AS ml-app

# 1. Копируем ТОЛЬКО манифесты зависимостей. 
# Изменения в коде (source, webapp) НЕ сбросят кэш этого шага!
COPY --chown=appuser:appuser pyproject.toml uv.lock ./

# 2. Устанавливаем зависимости с ИСПОЛЬЗОВАНИЕМ ПОСТОЯННОГО КЭША.
# --extra ml добавит PyTorch и прочее, а базовые dependencies (fastapi, celery и т.д.) 
# установятся автоматически, так как они теперь есть в pyproject.toml.
RUN --mount=type=cache,target=/root/.cache/uv \
    uv python install 3.12 && \
    uv sync --frozen --extra ml --no-dev --python 3.12

# 3. Копируем исходный код ПОСЛЕ установки зависимостей.
# Теперь пересборка этого шага занимает секунды и не трогает pip/uv.
COPY --chown=appuser:appuser source ./source
COPY --chown=appuser:appuser webapp ./webapp
COPY --chown=appuser:appuser config.py pipeline.yaml ./

USER appuser

CMD ["celery", "-A", "webapp.tasks:celery", "worker", "-Q", "gpu", "--concurrency=1", "--loglevel=INFO", "--max-tasks-per-child=1", "--hostname=gpu@%h"]