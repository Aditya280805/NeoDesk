FROM node:24-bookworm-slim AS frontend
WORKDIR /build
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 NEO_LOG_FILE_ENABLED=false NEO_LOG_LEVEL=NOLOG
WORKDIR /app/backend
COPY backend/requirements.txt backend/requirements.lock ./
RUN pip install --no-cache-dir -r requirements.txt -c requirements.lock
COPY backend/app ./app
COPY backend/evals ./evals
COPY docs/live-fno/nse-calendar-2026.json /app/nse-calendar.json
COPY mcp.json /app/mcp.json
COPY --from=frontend /build/out /app/frontend/out
EXPOSE 10000
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-10000} --workers 1 --proxy-headers"]
