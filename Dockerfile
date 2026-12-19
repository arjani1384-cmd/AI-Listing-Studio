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
    U2NET_HOME=/var/data/models \
    STUDIO_DEMO_CHECKOUT=0

WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt \
    && mkdir -p /var/data/models \
    && chown -R 10001:10001 /var/data

COPY backend/ ./backend/
COPY web/src/categories.json ./web/src/categories.json
COPY --from=frontend /build/dist ./web/dist
RUN chmod -R a+rX /app/backend /app/web

USER 10001:10001
EXPOSE 8000
CMD ["/bin/sh", "-c", "echo STORAGE_DIAGNOSTICS; id; ls -ld /var/data /var/data/models; if test -w /var/data && test -x /var/data; then echo STORAGE_WRITABLE=yes; else echo STORAGE_WRITABLE=no; fi; exec python -m uvicorn backend.main:app --host 0.0.0.0 --port \"${PORT:-8000}\""]
