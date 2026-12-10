# Built from the project root (hyperparams.py is there): docker build -f backend/Dockerfile .
# In the image everything sits together in /app, as before.
# Invoice pipeline as an HTTP API: POST a PDF to /invoices, get the extracted invoice.
# Stateless: a request reads and writes no files (PDF in memory, no cache, no
# run folder, keys from environment variables). Run it with a read-only filesystem.
#
# The same image runs the service, which also serves the web page (WEB_DIR) (HIRO inside Horizon, service/): it keeps the
# runs in its database (DATABASE_URL), so it is read-only too. Start it with
#   --entrypoint python ... -m service   (see compose.yaml)
# ---- the web page: built here, served by the service (service/web.py) ----
FROM node:24-alpine AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.14-slim

COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never \
    PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    WEB_DIR=/app/web

WORKDIR /app

# Dependencies first, so code changes do not reinstall them.
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY hyperparams.py backend/main.py backend/production.py ./
COPY backend/pipeline ./pipeline
COPY backend/service ./service
COPY backend/integrations ./integrations
COPY backend/invoices ./invoices
COPY backend/database ./database
COPY backend/dummy_data ./dummy_data
COPY --from=web /web/dist ./web
# Bytecode is compiled now, so Python never tries to write __pycache__ at runtime.
RUN python -m compileall -q main.py production.py hyperparams.py pipeline service integrations invoices database dummy_data

# The app user owns nothing and has no home directory: even on a writable
# filesystem it could not change the app. The server also refuses to start
# unless the filesystem is read-only (--require-read-only below).
RUN useradd --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin --uid 1000 app
# The document store's folder (DOCUMENTS_URL=file:///data/documents): a volume mounted here
# takes this owner, so the app may write there and nowhere else.
RUN mkdir -p /data/documents && chown app /data/documents
USER app

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health')"

# Run with: docker run --read-only -p 8080:8000 --env-file .env invoice-pipeline
ENTRYPOINT ["python", "main.py", "--serve", "--require-read-only", "--host", "0.0.0.0", "--port", "8000"]
