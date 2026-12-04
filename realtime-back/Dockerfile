FROM python:3.11-slim

RUN apt-get update && apt-get install -y --no-install-recommends libglib2.0-0 curl tzdata \
    && rm -rf /var/lib/apt/lists/*

# DEEPFACE_HOME : poids téléchargés une fois, dans le volume /data
ENV PYTHONUNBUFFERED=1 DATA_DIR=/data DEEPFACE_HOME=/data

RUN useradd -m -u 1000 app && mkdir -p /app /data && chown app:app /app /data
WORKDIR /app

COPY requirements.txt .
# torch CPU d'abord (le VPS n'a pas de GPU) : évite ~3 Go de bibliothèques CUDA
RUN pip install --no-cache-dir torch torchvision --index-url https://download.pytorch.org/whl/cpu \
 && pip install --no-cache-dir -r requirements.txt

COPY --chown=app:app . .
USER app

EXPOSE 8000
# 1 seul worker : la caméra ne doit être ouverte qu'une fois
CMD ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--proxy-headers", "--forwarded-allow-ips", "*"]
