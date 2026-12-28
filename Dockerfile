FROM node:22-bookworm-slim AS dashboard
WORKDIR /dashboard
COPY frontend/package*.json ./
RUN npm ci --ignore-scripts
COPY frontend ./
RUN npm run build

FROM python:3.13-slim
COPY --from=ghcr.io/astral-sh/uv:0.10.12 /uv /usr/local/bin/uv
RUN apt-get update && apt-get install -y --no-install-recommends libpango-1.0-0 libpangoft2-1.0-0 fonts-dejavu-core fonts-noto-core && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY pyproject.toml uv.lock README.md .python-version ./
RUN uv sync --frozen --no-dev --no-install-project --compile-bytecode
COPY src src
RUN .venv/bin/python -m compileall -q src
COPY --from=dashboard /dashboard/dist /app/src/financial_agent/nexus
ENV PYTHONPATH=/app/src MPLCONFIGDIR=/tmp/mpl HOME=/tmp LITELLM_LOCAL_MODEL_COST_MAP=True
USER 65532
CMD [".venv/bin/python","-m","financial_agent"]
