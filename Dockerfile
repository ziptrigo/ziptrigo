# Multi-stage build for the ZipTrigo site
# Stage 1: Builder
FROM python:3.14-slim AS builder

WORKDIR /app

# Install build dependencies
RUN apt-get update && \
    apt-get install -y --no-install-recommends gcc && \
    rm -rf /var/lib/apt/lists/*

# Install uv
RUN python -m pip install --no-cache-dir uv

# Copy locked dependency metadata
COPY pyproject.toml uv.lock /app/

# Install Python dependencies (runtime only; no dev group). Compile bytecode now: the receipts
# document child runs as `nobody`, which cannot write __pycache__, and would recompile pypdf,
# pypdfium2 and pillow-heif on every start.
ENV UV_COMPILE_BYTECODE=1
RUN uv sync --frozen --no-dev --no-install-project


# Stage 2: The compiled stylesheets: the website's (apps/web, issue #450) and the one of the pages
# that load nothing from another site (core/secure.html, issue #468). Tailwind CSS's standalone
# executable is downloaded (SHA-256 pinned in apps/web/build_css.py) and compiles the templates'
# classes; the results are not committed. Nothing else from this stage reaches the image.
FROM python:3.14-slim AS css

WORKDIR /app
COPY apps/web/build_css.py /app/apps/web/build_css.py
COPY apps/web/css/ /app/apps/web/css/
COPY apps/web/templates/ /app/apps/web/templates/
COPY apps/core/css/ /app/apps/core/css/
COPY apps/core/templates/ /app/apps/core/templates/
COPY apps/core/templatetags/ /app/apps/core/templatetags/
COPY apps/notes/templates/ /app/apps/notes/templates/
COPY apps/notes/templatetags/ /app/apps/notes/templatetags/
COPY apps/notes/forms/ /app/apps/notes/forms/
RUN python apps/web/build_css.py --target web --cache-dir /tmp/tailwindcss --output /out/web.css && \
    python apps/web/build_css.py --target secure --cache-dir /tmp/tailwindcss --output /out/secure.css


# Stage 3: Runtime
FROM python:3.14-slim

WORKDIR /app

# Copy Python dependencies from builder
COPY --from=builder /app/.venv /app/.venv

# Make sure scripts in the virtualenv are usable
ENV PATH=/app/.venv/bin:$PATH

# Copy the project
COPY manage.py docker-entrypoint.sh supervise.py gunicorn.conf.py /app/
COPY config/ /app/config/
COPY apps/ /app/apps/
# After the project: the stylesheets are always the ones built from the sources above.
COPY --from=css /out/web.css /app/apps/web/static/web/css/web.css
COPY --from=css /out/secure.css /app/apps/core/static/core/css/secure.css

# Collect static files so WhiteNoise can serve them when DEBUG is off (it only uses the app
# directories directly in DEBUG). Settings insist on an env file, so give the build a throwaway one.
RUN mkdir -p /app/media && \
    touch .env.local && \
    ENVIRONMENT=local python manage.py collectstatic --noinput && \
    rm .env.local

EXPOSE 8000

# gunicorn reads its worker count from WEB_CONCURRENCY; override it per deployment if needed.
ENV WEB_CONCURRENCY=3

# The entrypoint applies migrations first when RUN_MIGRATIONS=1 (see docker-entrypoint.sh), then
# execs the command, so `supervise.py` becomes PID 1 only after migrations finish and the queue
# worker never starts before them. It runs gunicorn (whose `gunicorn.conf.py` starts the scheduler
# thread in each worker when SCHEDULER_ENABLED) and, unless RUN_TASK_WORKER=0, `manage.py db_worker`.
# docker-compose.yml overrides the command with `runserver` for local development.
ENTRYPOINT ["/app/docker-entrypoint.sh"]
CMD ["python", "supervise.py"]
