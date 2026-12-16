FROM node:22-slim AS web
WORKDIR /build
COPY frontend/package*.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 DATA_ROOT=/data FRONTEND_DIST=/app/frontend/dist
WORKDIR /app
COPY deploy/python-lock.txt ./deploy/python-lock.txt
RUN pip install --no-cache-dir -r deploy/python-lock.txt
COPY backend/ ./backend/
COPY scripts/index_entities.py ./scripts/
COPY deploy/initial-index.json ./deploy/
COPY deploy/standardized-index.json ./deploy/
COPY deploy/structures-index.json deploy/polybench-index.json ./deploy/
COPY sdk/polymer_atlas/ ./sdk/polymer_atlas/
COPY --from=web /build/dist ./frontend/dist
RUN chmod -R a+rX /app/backend /app/frontend && groupadd -g 10001 atlas && useradd -u 10001 -g atlas -M atlas && mkdir -p /data && chown atlas:atlas /data
USER 10001:10001
EXPOSE 8000
CMD ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips=127.0.0.1"]
