# Quilt trial image: Python 3.12 (same minor version as Pyodide), non-root, no build tools at runtime.
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_PROJECT_ENVIRONMENT=/opt/venv PATH=/opt/venv/bin:$PATH
COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /usr/local/bin/uv
WORKDIR /srv/quilt
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY app ./app
COPY content ./content
COPY migrations ./migrations
COPY scripts ./scripts
COPY alembic.ini ./
RUN useradd --system --uid 10001 quilt && mkdir -p var && chown quilt var
USER quilt
EXPOSE 8765
CMD ["sh", "-c", "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port 8765 --proxy-headers --forwarded-allow-ips='*' --workers 2"]
