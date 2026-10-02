# Используем образ, соответствующий версии CUDA вашего драйвера (12.4)
FROM nvidia/cuda:12.4.1-runtime-ubuntu22.04

ENV DEBIAN_FRONTEND=noninteractive
ENV TZ=Europe/Moscow

# 1. Установка системных зависимостей
RUN apt-get update && apt-get install -y \
    python3.10 \
    python3-pip \
    ffmpeg \
    libsndfile1 \
    git \
    && rm -rf /var/lib/apt/lists/*

RUN ln -s /usr/bin/python3 /usr/bin/python

# 2. Рабочая директория
WORKDIR /app

# 3. Копирование зависимостей
COPY requirements.txt .

# Установка PyTorch строго под CUDA 12.4 (cu124) для максимальной совместимости с вашим драйвером
RUN pip install --no-cache-dir torch torchvision torchaudio --index-url https://download.pytorch.org/whl/cu124

# Установка остальных библиотек
RUN pip install --no-cache-dir -r requirements.txt

# 4. Копирование исходного кода (из папки app в контейнере в /app)
COPY ./app /app

# 5. Создание пользователя и права доступа
RUN useradd -m appuser && chown -R appuser:appuser /app
USER appuser

# 6. Порт
EXPOSE 8000

# 7. Запуск. Обратите внимание на app.main:app (так как код лежит в папке app)
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]