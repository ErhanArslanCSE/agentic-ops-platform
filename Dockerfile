# Shared image for the `app` and `mcp` services. They build the same image and differ
# only by the `command` in docker-compose.yml. Code is bind-mounted at runtime for
# `uvicorn --reload` (dev), so the COPY below is the fallback for a standalone build.
FROM python:3.12.11-slim

# uv, pinned (same version as the committed uv.lock was generated with).
COPY --from=ghcr.io/astral-sh/uv:0.9.15 /uv /uvx /bin/

WORKDIR /app

# Install dependencies from the lockfile first (cached layer), before the source is
# copied, so a code change doesn't invalidate the dependency layer.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-install-project --no-dev

# Put the project venv on PATH; don't let uv try to manage/download other Pythons.
ENV PATH="/app/.venv/bin:$PATH" \
    UV_PYTHON_DOWNLOADS=never \
    PYTHONUNBUFFERED=1

# Fallback copy of the source (overridden by bind mounts in dev compose).
COPY core ./core
COPY app ./app
COPY domains ./domains

# Default command; each compose service overrides this.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
