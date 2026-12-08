# TenderWatch API image. Data is mounted read-only at /app/data at runtime, never baked in.

# Stage 1: build the console (static files only; Node is not in the final image). ADR 0011.
FROM node:24-alpine AS console
WORKDIR /console
COPY console/package.json console/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY console/index.html console/tsconfig.json console/vite.config.ts ./
COPY console/src ./src
RUN npm run build

# Stage 2: the API, which also serves the built console at / (one origin, no CORS).
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/opt/venv PATH="/opt/venv/bin:$PATH"

WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --locked --no-dev --no-group explain --no-install-project

COPY tenderwatch ./tenderwatch
COPY migrations ./migrations
COPY alembic.ini ./
COPY eval/data/manifest.json ./eval/data/manifest.json
RUN uv sync --locked --no-dev --no-group explain
COPY --from=console /console/dist ./console/dist

RUN useradd --create-home --uid 10001 app
USER app
EXPOSE 8000
CMD ["sh", "-c", "alembic upgrade head && uvicorn tenderwatch.api.app:app --host 0.0.0.0 --port 8000"]
