# Unbuilt: Docker is not installed on the machine this was written on.
FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
COPY src ./src
RUN uv sync --frozen --no-dev
COPY bench/dataset ./bench/dataset
COPY bench/gate ./bench/gate
COPY bench/results/results.json ./bench/results/results.json
COPY ui ./ui
EXPOSE 8000
CMD ["uv", "run", "--no-dev", "uvicorn", "trajgate.api:app_factory", "--factory", "--host", "0.0.0.0", "--port", "8000"]
