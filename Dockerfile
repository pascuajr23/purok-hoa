FROM node:24-slim AS web
WORKDIR /src/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend .
RUN npm run build

FROM ghcr.io/astral-sh/uv:python3.13-bookworm-slim
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1 MEDIA_ROOT=/data/media
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-dev
COPY . .
COPY --from=web /src/core/static/dist core/static/dist
RUN SECRET_KEY=build python manage.py collectstatic --noinput \
  && useradd --uid 1000 app && mkdir -p /data/media && chown -R app /data
USER app
CMD ["sh", "-c", "python manage.py migrate --noinput && python manage.py createcachetable && exec gunicorn config.wsgi --bind 0.0.0.0:8000 --workers 3 --worker-class gthread --threads 8 --timeout 60 --access-logfile -"]
