FROM python:3.12-slim AS base
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /srv
COPY requirements.lock .
RUN --mount=type=cache,target=/root/.cache/pip pip install --root-user-action=ignore -r requirements.lock

# Tests and lint. Not deployed.
FROM base AS dev
COPY requirements-dev.lock .
RUN --mount=type=cache,target=/root/.cache/pip pip install --root-user-action=ignore -r requirements-dev.lock
COPY . .
CMD ["pytest"]

FROM base AS runtime
COPY alembic.ini ./
COPY migrations ./migrations
COPY config ./config
COPY app ./app
RUN useradd --system app
USER app
CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", "--proxy-headers"]
