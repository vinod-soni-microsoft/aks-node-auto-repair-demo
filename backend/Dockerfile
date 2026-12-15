# One image for both apps:
#   dashboard-api (default CMD, port 8000)
#   experiment-runner (override command: uvicorn runner.main:app --host 0.0.0.0 --port 8001)
# Build from the repository root:  docker build -f backend/Dockerfile -t <acr>.azurecr.io/dashboard-api:<tag> .
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

COPY backend/requirements.txt ./requirements.txt
RUN pip install -r requirements.txt

COPY backend/app ./app
COPY backend/runner ./runner
# Baked-in manifests used by the experiment-runner (workload deploy/delete).
COPY kubernetes/workloads/ /app/kubernetes/workloads/
# Seed recording(s), clearly labelled with their true origin.
COPY reports/recordings/ /app/reports/recordings/
COPY reports/recordings/ /app/seed-recordings/

RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin appuser \
    && mkdir -p /app/reports/events /app/reports/audit \
    && chown -R 10001:10001 /app/reports

ENV EVENT_STORE_DIR=/app/reports/events \
    RECORDINGS_DIR=/app/reports/recordings \
    RUNNER_AUDIT_DIR=/app/reports/audit \
    WORKLOAD_MANIFEST_DIR=/app/kubernetes/workloads

USER 10001
EXPOSE 8000 8001

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
