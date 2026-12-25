FROM python:3.11-slim AS dependencies

WORKDIR /build
COPY pet_manager/requirements.lock .
RUN python -m venv /opt/venv \
    && /opt/venv/bin/pip install --no-cache-dir -r requirements.lock \
    && /opt/venv/bin/pip check

FROM python:3.11-slim

ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

RUN groupadd --gid 10001 pet-manager \
    && useradd --uid 10001 --gid pet-manager --no-create-home --shell /usr/sbin/nologin pet-manager

WORKDIR /app
COPY --from=dependencies /opt/venv /opt/venv
COPY pet_manager/ pet_manager/
COPY migrations/ migrations/
COPY alembic.ini .

USER pet-manager
EXPOSE 8001
HEALTHCHECK --interval=15s --timeout=5s --start-period=15s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8001/health', timeout=3).close()"]

CMD ["uvicorn", "pet_manager.api.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8001"]
