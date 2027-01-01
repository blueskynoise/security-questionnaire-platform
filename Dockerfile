# One image for both the api and worker containers (02 §1: three containers, one codebase).

FROM node:22-bookworm-slim AS frontend
WORKDIR /build
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npx vite build

FROM python:3.12-slim-bookworm AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /usr/local/bin/uv
RUN groupadd --system sqp && useradd --system --gid sqp --home-dir /app --shell /usr/sbin/nologin sqp
WORKDIR /app
# The local embedding model for semantic retrieval (D5; used only when SQP_SEMANTIC_RETRIEVAL=true).
# Fetched here, pinned by revision and SHA-256, so the running application never downloads anything.
COPY ops/fetch-embedding-model.py /tmp/fetch-embedding-model.py
RUN python /tmp/fetch-embedding-model.py /app/models/bge-small-en-v1.5 && rm /tmp/fetch-embedding-model.py
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY backend/sqp ./sqp
COPY backend/alembic.ini ./
RUN uv sync --frozen --no-dev
COPY --from=frontend /build/dist /app/frontend
RUN mkdir -p /data/blobs && chown -R sqp:sqp /data
ENV PATH="/app/.venv/bin:$PATH" SQP_FRONTEND_DIST=/app/frontend SQP_BLOB_PATH=/data/blobs
USER sqp
EXPOSE 8000
# PORT is set by hosts such as Railway; 8000 otherwise.
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
  CMD python -c "import os,urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:%s/api/health' % os.environ.get('PORT','8000')).status==200 else 1)"
CMD ["sh", "-c", "python -m sqp migrate && exec uvicorn --factory sqp.app:create_app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips=${SQP_FORWARDED_ALLOW_IPS:-127.0.0.1}"]
