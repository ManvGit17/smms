# Production Dockerfile for SMMS background workers (scheduler, relay, publisher, results, collector).
FROM python:3.14.10-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1
WORKDIR /app

# Debian's fixes released since the base image was built. pip goes: uv installs everything, and
# pip carries its own older copies of urllib3, msgpack and setuptools.
RUN apt-get update && apt-get upgrade -y && rm -rf /var/lib/apt/lists/* \
    && python -m pip uninstall -y pip

COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /usr/local/bin/uv
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project

COPY backend/ ./backend/

RUN useradd --create-home --uid 10001 smms && chown -R smms:smms /app
USER smms

CMD ["uv", "run", "--no-sync", "python", "-m", "backend.app.workers.dev"]
