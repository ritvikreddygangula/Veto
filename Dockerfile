# syntax=docker/dockerfile:1
# Veto API server. Build: make docker-build. Run: make docker-run.

FROM python:3.12-slim AS builder
COPY --from=ghcr.io/astral-sh/uv:0.13.8 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=0 \
    UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /src
# Only what the runtime package needs. The dev group's path source (sdk/python) is not
# copied: --no-dev never resolves it.
COPY pyproject.toml uv.lock README.md LICENSE ./
COPY src ./src
RUN uv sync --frozen --no-dev --no-editable

FROM python:3.12-slim
RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin veto
COPY --from=builder /app/.venv /app/.venv
COPY policies /app/policies
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    VETO_ADDR=0.0.0.0:8080 \
    VETO_POLICIES=/app/policies
WORKDIR /app
USER 10001
EXPOSE 8080
HEALTHCHECK --interval=10s --timeout=3s --start-period=5s --retries=3 \
    CMD ["python", "-c", "import os,urllib.request; port=os.environ.get('VETO_ADDR','0.0.0.0:8080').rpartition(':')[2]; urllib.request.urlopen(f'http://127.0.0.1:{port}/healthz', timeout=2)"]
# Exec form: veto is PID 1 and receives SIGTERM from docker stop directly.
ENTRYPOINT ["veto"]
CMD ["serve"]
