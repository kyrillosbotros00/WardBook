FROM ghcr.io/astral-sh/uv:python3.14-trixie-slim@sha256:e77ac878fd4efce2e1def4c187ce5c96b81ad57ef7a744adb29e668650479e02 AS base

FROM base AS build
WORKDIR /app
ENV UV_PYTHON_DOWNLOADS=never UV_COMPILE_BYTECODE=1
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project

COPY README.md ./
COPY src/ src/
RUN uv sync --locked --no-dev --no-editable && chmod -R go-w .venv

FROM base
COPY --from=build /app/.venv /app/.venv
ENV PATH="/app/.venv/bin:$PATH" \
    WARDBOOK_DATA=/data
RUN install -d -o 1000 -g 1000 -m 0700 /data
USER 1000:1000
CMD ["wardbook", "serve"]
