FROM yanwk/comfyui-boot:cu126-slim

ARG HTTP_PROXY=""
ARG HTTPS_PROXY=""

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app
RUN pip install --no-cache-dir qwen-tts fastapi "uvicorn[standard]" soundfile

EXPOSE 7865
ENTRYPOINT []
CMD ["python3", "/app/qwen3_tts_server.py"]
