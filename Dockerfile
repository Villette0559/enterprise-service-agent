# Phase 11: local-only demonstration image, not a public production image.
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1
WORKDIR /srv/esa

COPY requirements.txt requirements-db.txt ./
RUN python -m pip install --no-cache-dir -r requirements-db.txt \
    && groupadd --system esa \
    && useradd --system --gid esa --no-create-home esa

COPY app/ ./app/
COPY knowledge/ ./knowledge/
COPY migrations/ ./migrations/
COPY alembic.ini ./

USER esa
EXPOSE 8000

CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
