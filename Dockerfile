FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=Asia/Yekaterinburg

WORKDIR /app

# Установка curl для docker healthcheck
RUN apt-get update && apt-get install -y --no-install-recommends curl && rm -rf /var/lib/apt/lists/*

# Установка зависимостей
RUN pip install --no-cache-dir \
    "fastapi>=0.115.0" \
    "uvicorn[standard]>=0.30.0" \
    "pydantic>=2.8.0" \
    "pydantic-settings>=2.4.0" \
    "httpx>=0.27.0" \
    "aiofiles>=24.1.0" \
    "orjson>=3.10.0" \
    "pyyaml>=6.0.2" \
    "aiosqlite>=0.20.0" \
    "colorama>=0.4.6" \
    "python-dotenv>=1.0.0" \
    "psutil>=5.9.0" \
    "ddgs>=6.0.0"

# Копирование исходного кода и утилит поиска
COPY backend /app/backend
COPY scripts /app/scripts

# Создание директорий данных
RUN mkdir -p /app/backend/data /app/memory_diary

EXPOSE 23333

HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
    CMD curl -f http://localhost:23333/health || exit 1

CMD ["python", "-m", "uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "23333"]
