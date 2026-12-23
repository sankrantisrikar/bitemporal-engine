# Stage 1: build the dashboard.
FROM node:24-slim AS dashboard
WORKDIR /dashboard
COPY dashboard/package.json dashboard/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY dashboard/ ./
RUN npm run build

# Stage 2: the API, which also serves the built dashboard.
FROM python:3.13-slim
WORKDIR /app
COPY pyproject.toml LICENSE ./
COPY src/ src/
RUN pip install --no-cache-dir ".[api]"
COPY bench/results/ bench/results/
COPY --from=dashboard /dashboard/dist dashboard/dist
ENV TM_HOST=0.0.0.0 TM_PORT=8000 TM_DATA=/data TM_STATIC=/app/dashboard/dist
EXPOSE 8000
CMD ["python", "-m", "timemachine_api.demo"]
