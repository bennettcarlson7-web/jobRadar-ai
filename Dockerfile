# --- Frontend build ---
FROM node:24-alpine AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# --- Runtime ---
FROM python:3.12-slim AS app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app/backend
COPY backend/requirements.lock backend/requirements.postgres.lock ./
RUN pip install -r requirements.lock -r requirements.postgres.lock
COPY backend/ ./
COPY fixtures/ /app/fixtures/
COPY --from=web /web/dist /app/frontend/dist
RUN useradd --create-home --uid 10001 jobradar && mkdir -p /data && chown jobradar /data
USER jobradar
ENV JOBRADAR_DATA_DIR=/data
EXPOSE 8000
HEALTHCHECK CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/api/health')"
CMD ["sh", "-c", "alembic upgrade head && uvicorn app.main:app --host ${JOBRADAR_HOST:-0.0.0.0} --port 8000 --proxy-headers"]
