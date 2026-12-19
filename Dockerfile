FROM node:22-bookworm-slim AS frontend
WORKDIR /build
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/ ./
RUN npm run build

FROM python:3.11-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    LISTING_HISTORY_DB=/var/data/history.sqlite3 \
    U2NET_HOME=/opt/studio-models \
    HOME=/home/studio \
    NUMBA_CACHE_DIR=/home/studio/.cache/numba \
    OMP_NUM_THREADS=2 \
    STUDIO_DEMO_CHECKOUT=0

WORKDIR /app
COPY requirements.txt ./
RUN apt-get update && apt-get install -y --no-install-recommends gosu libgomp1 && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir -r requirements.txt \
    && mkdir -p /var/data/models /opt/studio-models /home/studio/.cache/numba \
    && chown -R 10001:10001 /var/data /opt/studio-models /home/studio

# Cache and initialize the real CPU model at build time as the runtime user.
# The persistent /var/data mount must not hide the packaged model.
RUN gosu 10001:10001 python -c "from rembg import new_session; new_session('u2net', providers=['CPUExecutionProvider']); print('STUDIO_MODEL_READY=yes')"

COPY backend/ ./backend/
COPY web/src/categories.json ./web/src/categories.json
COPY --from=frontend /build/dist ./web/dist
RUN chmod -R a+rX /app/backend /app/web

EXPOSE 8000
CMD ["/bin/sh", "-ec", "mkdir -p /var/data/models; chown 10001:10001 /var/data /var/data/models; gosu 10001:10001 sh -ec 'test -w /var/data && test -w /var/data/models; echo STORAGE_WRITABLE=yes; id'; exec gosu 10001:10001 python -m uvicorn backend.main:app --host 0.0.0.0 --port \"${PORT:-8000}\""]
