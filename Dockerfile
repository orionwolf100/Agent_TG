FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# tgcrypto necesita compiladores; si falla, se omitirá sin romper nada
RUN apt-get update \
    && apt-get install -y --no-install-recommends gcc \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt ./
RUN pip install -r requirements.txt || pip install $(grep -v tgcrypto requirements.txt)

COPY bot ./bot
COPY plugins ./plugins

# Directorio de sesión de Telegram y workspace del agente
RUN mkdir -p /app/data /app/workspace
VOLUME ["/app/data", "/app/workspace"]

CMD ["python", "-m", "bot"]
