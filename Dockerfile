FROM ghcr.io/astral-sh/uv:0.12.3 AS uv

FROM python:3.13-slim AS base
COPY --from=uv /uv /usr/local/bin/uv
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_PYTHON_DOWNLOADS=never \
    UV_CACHE_DIR=/tmp/uv-cache \
    PATH="/app/.venv/bin:$PATH"
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --locked --no-dev --no-install-project
COPY . .
RUN useradd --create-home --uid 10001 stockroom \
    && chown -R stockroom:stockroom /app

FROM base AS test
RUN uv sync --locked --no-install-project
USER stockroom
CMD ["pytest", "-q"]

FROM base AS runtime
USER stockroom
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]

