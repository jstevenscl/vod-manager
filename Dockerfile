# ── Stage 1: Build React frontend ────────────────────────────────────────────
# Built once on the runner's native platform: the output is static files, so
# there is no need to run npm under QEMU emulation for every target arch.
FROM --platform=$BUILDPLATFORM node:20-alpine AS frontend-build
WORKDIR /frontend
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# ── Stage 2: Python backend ───────────────────────────────────────────────────
FROM python:3.12-slim
WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg curl unzip vainfo &&     if [ "$(dpkg --print-architecture)" = amd64 ]; then apt-get install -y --no-install-recommends intel-media-va-driver; fi &&     curl -fsSL https://rclone.org/install.sh | bash &&     apt-get purge -y curl unzip && apt-get autoremove -y && rm -rf /var/lib/apt/lists/*

COPY backend/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY backend/ ./
COPY --from=frontend-build /frontend/dist ./static

ARG GIT_SHA=dev
ARG GIT_REF=local
ENV GIT_SHA=$GIT_SHA
ENV GIT_REF=$GIT_REF

ENV PYTHONUNBUFFERED=1
# glibc keeps a malloc arena per thread and holds on to freed pages; with ~40
# threads that left gigabytes resident on a large catalog. Cap the arenas.
ENV MALLOC_ARENA_MAX=2

EXPOSE 8282

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8282"]
