FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN groupadd -r appuser && useradd -r -g appuser -s /sbin/nologin appuser

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# api・opensite・memo（起動するアプリは docker-compose.yml の command で選ぶ）
FROM base AS web
COPY *.py ./
USER appuser
EXPOSE 8000

# renderer（ヘッドレスブラウザを同じコンテナの中で動かす）
FROM base AS renderer
RUN apt-get update \
    && apt-get install -y --no-install-recommends chromium-headless-shell fonts-noto-cjk \
    && rm -rf /var/lib/apt/lists/*
COPY *.py ./
USER appuser
EXPOSE 8000
