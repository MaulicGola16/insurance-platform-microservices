# syntax=docker/dockerfile:1
# One image, two processes:
#   API    (default CMD): alembic upgrade head && uvicorn on 8002
#   worker (compose `command: python -m app.worker`): consumes RabbitMQ events and sends email/SMS
FROM python:3.14.7-slim AS build
WORKDIR /app
RUN python -m venv /venv
COPY requirements.txt .
RUN /venv/bin/pip install --no-cache-dir -r requirements.txt \
 && /venv/bin/python -m pip uninstall -y pip

FROM python:3.14.7-slim
# OS security updates; pip removed (not needed at runtime, and its vendored certifi/urllib3 lag behind)
# changes daily in CI (OS_UPDATES=<date>) so the OS-update layer below is never a stale cached copy
ARG OS_UPDATES=local
RUN apt-get update && apt-get upgrade -y && rm -rf /var/lib/apt/lists/* \
 && python -m pip uninstall -y --root-user-action ignore pip \
 && useradd --create-home --uid 10001 app
WORKDIR /app
ENV PATH="/venv/bin:$PATH" PYTHONPATH=/app PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY --from=build /venv /venv
COPY --chown=app:app alembic.ini ./
COPY --chown=app:app alembic ./alembic
COPY --chown=app:app app ./app
USER app
EXPOSE 8002
HEALTHCHECK --interval=15s --timeout=3s --start-period=20s --retries=5 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8002/health', timeout=2).status == 200 else 1)"
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app_from_env --factory --host 0.0.0.0 --port 8002"]
