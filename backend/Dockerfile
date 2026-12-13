FROM ghcr.io/astral-sh/uv:0.10.0 AS uv
FROM python:3.12.12-alpine3.22 AS base

COPY --from=uv /uv /uvx /usr/local/bin/
RUN addgroup -S -g 10001 eventkit \
    && adduser -S -u 10001 -G eventkit eventkit
ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_CACHE_DIR=/opt/uv-cache \
    UV_PYTHON_DOWNLOADS=never \
    UV_LINK_MODE=copy \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:${PATH}"
WORKDIR /app/backend
COPY pyproject.toml uv.lock ./

FROM base AS runtime
RUN UV_LINK_MODE=hardlink uv sync --frozen --no-dev --no-build \
    && chown -R eventkit:eventkit /opt/venv /opt/uv-cache
COPY app/ app/
COPY migrations/ migrations/
COPY alembic.ini .
USER eventkit
EXPOSE 8000
CMD ["python", "-m", "app.scripts.serve"]

FROM base AS test
RUN UV_LINK_MODE=hardlink uv sync --frozen --no-build \
    && chown -R eventkit:eventkit /opt/venv /opt/uv-cache /app/backend
COPY app/ app/
COPY migrations/ migrations/
COPY tests/ tests/
COPY alembic.ini .
USER eventkit
CMD ["python", "-m", "pytest"]
