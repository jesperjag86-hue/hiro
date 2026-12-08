# Invoice pipeline as an HTTP API: POST a PDF to /invoices, get the extracted invoice.
# Stateless: a request reads and writes no files (PDF in memory, no cache, no
# run folder, keys from environment variables). Run it with a read-only filesystem.
#
# The same image runs the run service (HIRO inside Horizon, runs/): it keeps the
# runs in /data, the only writable place it needs. Start it with
#   --entrypoint python ... -m runs      (see compose.yaml)
FROM python:3.14-slim

COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never \
    PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

# Dependencies first, so code changes do not reinstall them.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY main.py hyperparams.py ./
COPY pipeline ./pipeline
COPY runs ./runs
# Bytecode is compiled now, so Python never tries to write __pycache__ at runtime.
RUN python -m compileall -q main.py hyperparams.py pipeline runs

# The app user owns nothing and has no home directory: even on a writable
# filesystem it could not change the app. The server also refuses to start
# unless the filesystem is read-only (--require-read-only below).
RUN useradd --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin --uid 1000 app \
 && mkdir /data && chown app:app /data
# /data: only for the run service's volume (runs.db and the PDFs). The pipeline
# never writes there: its container is read-only and has no volume.
USER app

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health')"

# Run with: docker run --read-only -p 8080:8000 --env-file .env invoice-pipeline
ENTRYPOINT ["python", "main.py", "--serve", "--require-read-only", "--host", "0.0.0.0", "--port", "8000"]
