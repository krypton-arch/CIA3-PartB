# PulseTask End-to-End DevOps Mini Project Design Specification

**Date:** 2026-12-02
**Project:** PulseTask (`pulsetask`) — End-to-End CI/CD, Kubernetes & Monitoring Demo
**Repository:** `https://github.com/krypton-arch/CIA3-PartB` (`origin`)
**Target Environment:** GitHub Actions CI/CD (with ephemeral `kind` E2E cluster) + Local Docker Desktop Kubernetes

---

## 1. Overview & Goals

PulseTask is a self-contained, production-structured DevOps mini project demonstrating full lifecycle automation from code commit to monitored Kubernetes deployment:

1. **Application:** A lightweight Python FastAPI microservice exposing CRUD APIs, Kubernetes health/readiness probes, structured JSON logs, Prometheus metrics, and controlled error/latency simulation endpoints for live observability demos.
2. **CI/CD:** A GitHub Actions pipeline performing linting, unit/integration testing, static security and Kubernetes manifest scanning, multi-stage container build, container vulnerability scanning, ephemeral `kind` cluster end-to-end deployment verification, and conditional GHCR image publishing + Helm deployment.
3. **Kubernetes Packaging:** A parameterized Helm chart (`helm/pulsetask`) implementing non-root security contexts, rolling updates, resource bounds, HPA support, and a `helm test` smoke pod.
4. **Monitoring:** Self-contained Kubernetes manifests (`monitoring/`) deploying Prometheus (with Kubernetes pod discovery and alert rules) and Grafana (with auto-provisioned datasource and pre-built dashboard JSON).
5. **Local Automation:** PowerShell automation scripts (`scripts/`) plus a shared Python verification script (`scripts/smoke_test.py`) so the exact same end-to-end checks run both locally on Docker Desktop Kubernetes and inside GitHub Actions CI.

---

## 2. Architecture & Data Flow

```text
Developer Push / PR to main
        │
        ▼
GitHub Actions CI/CD (.github/workflows/ci-cd.yml)
  ├── Job 1: lint-and-test (ruff check/format, pytest + coverage)
  ├── Job 2: security-and-helm-validate (trivy fs/config, helm lint, helm template, kubeconform)
  ├── Job 3: build-and-e2e-k8s
  │     ├── Docker Buildx build (pulsetask:<sha>) + Trivy image scan
  │     ├── Spin up kind cluster + load image
  │     ├── helm upgrade --install pulsetask (namespace: pulsetask) + helm test
  │     ├── kubectl apply monitoring/namespace.yaml, prometheus/, grafana/
  │     └── Port-forward + run scripts/smoke_test.py
  └── Job 4: publish-and-deploy (on main push)
        ├── Push ghcr.io/<owner-lowercase>/pulsetask:<sha> and :latest
        └── Deploy via Helm + kubectl if KUBECONFIG secret is configured

Runtime Topology inside Kubernetes (Docker Desktop K8s or kind):
  Namespace: pulsetask
    Service (pulsetask:8000) ──▶ Deployment Pods (replicas: 2 local / 1 CI, HPA 2..4)
                                      │ exposes /metrics on :8000
  Namespace: monitoring               │ (scraped every 15s via pod annotations)
    Prometheus (:9090) ◀──────────────┘
      ├── Evaluates alerts.yml (PulseTaskDown, HighErrorRate, HighLatencyP95)
      └── Queried by Grafana (:3000) ──▶ Pre-provisioned "PulseTask Observability" Dashboard
```

---

## 3. Repository Structure

```text
CIA3B/
├── .github/
│   └── workflows/
│       └── ci-cd.yml
├── app/
│   ├── Dockerfile
│   ├── .dockerignore
│   ├── pyproject.toml
│   ├── requirements.txt
│   ├── requirements-dev.txt
│   ├── src/
│   │   └── pulsetask/
│   │       ├── __init__.py
│   │       ├── config.py
│   │       ├── main.py
│   │       ├── metrics.py
│   │       └── store.py
│   └── tests/
│       └── test_api.py
├── docs/
│   └── superpowers/
│       └── specs/
│           └── 2026-12-02-devops-cicd-k8s-monitoring-design.md
├── helm/
│   └── pulsetask/
│       ├── Chart.yaml
│       ├── values.yaml
│       ├── values-local.yaml
│       ├── values-ci.yaml
│       └── templates/
│           ├── _helpers.tpl
│           ├── configmap.yaml
│           ├── deployment.yaml
│           ├── hpa.yaml
│           ├── NOTES.txt
│           ├── service.yaml
│           ├── serviceaccount.yaml
│           └── tests/
│               └── test-connection.yaml
├── monitoring/
│   ├── namespace.yaml
│   ├── prometheus/
│   │   ├── rbac.yaml
│   │   ├── configmap.yaml
│   │   ├── deployment.yaml
│   │   └── service.yaml
│   └── grafana/
│       ├── secret.yaml
│       ├── datasources-configmap.yaml
│       ├── dashboards-configmap.yaml
│       ├── dashboard-json-configmap.yaml
│       ├── deployment.yaml
│       └── service.yaml
├── scripts/
│   ├── smoke_test.py
│   ├── deploy-local.ps1
│   ├── verify-local.ps1
│   ├── demo-traffic.ps1
│   └── teardown-local.ps1
├── .gitignore
└── README.md
```

---

## 4. Application Service (`app/`)

### 4.1 Configuration (`config.py`)
Loaded from environment variables with safe defaults:
- `APP_ENV` (default: `"development"`)
- `APP_VERSION` (default: `"1.0.0"`)
- `LOG_LEVEL` (default: `"INFO"`)
- `READINESS_FAIL` (boolean, default: `false`) — allows testing readiness probe failures cleanly.

### 4.2 API Endpoints (`main.py` & `store.py`)
`store.py` implements a thread-safe (`threading.Lock`) in-memory task repository with clean CRUD methods and a `reset()` method for tests. Task fields: `id` (UUID4 string), `title` (1–120 non-blank chars), `description` (optional string, max 500 chars), `completed` (bool, default `false`), `created_at` (UTC ISO-8601 string).

| Method & Path | Behavior | Status Codes |
|---|---|---|
| `GET /` | Service metadata (`service`, `version`, `environment`) | `200` |
| `GET /healthz` | Liveness probe returning `{"status": "ok"}` | `200` |
| `GET /readyz` | Readiness probe checking `READINESS_FAIL`; returns `{"status": "ready"}` or `{"status": "not_ready"}` | `200`, `503` |
| `GET /tasks` | List all tasks | `200` |
| `POST /tasks` | Create task (`title`, optional `description`, `completed`) | `201`, `422` |
| `GET /tasks/{task_id}` | Fetch single task by ID | `200`, `404` |
| `PATCH /tasks/{task_id}` | Update `title`, `description`, or `completed` | `200`, `404`, `422` |
| `DELETE /tasks/{task_id}` | Delete task by ID | `204`, `404` |
| `POST /simulate/error?status_code=500` | Increments `pulsetask_simulated_errors_total` and returns JSON error (`status_code` validated in `500..599`) | `500..599`, `422` |
| `GET /simulate/latency?seconds=0.6` | Sleeps asynchronously for `seconds` (`0.0..5.0`) and returns `{"delayed_seconds": seconds}` | `200`, `422` |
| `GET /metrics` | Exposes Prometheus metrics in OpenMetrics/text exposition format | `200` |

### 4.3 Prometheus Metrics (`metrics.py`)
Metrics are registered in a dedicated `CollectorRegistry` instance attached to `MetricsStore` (preventing duplicate metric registration during `pytest` runs):
- `http_requests_total` (`Counter`, labels: `method`, `path`, `status_code`) — uses FastAPI route template paths (e.g. `/tasks/{task_id}`) rather than raw URLs to prevent high-cardinality label explosion.
- `http_request_duration_seconds` (`Histogram`, labels: `method`, `path`, buckets tailored from `0.005s` to `5.0s`).
- `pulsetask_tasks_total` (`Gauge`, labels: `status` in `["open", "completed"]`) — kept synchronized with store state.
- `pulsetask_tasks_created_total` (`Counter`) — incremented on each task creation.
- `pulsetask_simulated_errors_total` (`Counter`, labels: `status_code`) — incremented by `/simulate/error`.
- `pulsetask_app_info` (`Gauge`, labels: `version`, `environment`) — fixed at `1`.

### 4.4 Error Handling & Structured Logging
- Middleware emits JSON logs (`timestamp`, `level`, `request_id`, `method`, `path`, `status_code`, `duration_ms`) and updates HTTP RED metrics for all endpoints except `/metrics` (or keeps `/metrics` minimal without distorting app latency). Decision: exclude `/metrics` from `http_request_duration_seconds` and `http_requests_total` so Prometheus scraping does not inflate application RPS/latency panels.
- Global exception handler catches unexpected runtime errors, logs the exception with `request_id`, increments `500` metrics, and returns a clean JSON error payload (`{"error": "Internal server error", "request_id": "..."}`).

### 4.5 Container Image (`app/Dockerfile`)
- Multi-stage build using `python:3.12-slim`:
  - Builder stage installs pinned runtime dependencies from `requirements.txt` into a virtual environment `/opt/venv`.
  - Runtime stage copies `/opt/venv` and `app/src`, creates non-root user/group `appuser` (UID/GID `10001`), sets `PYTHONPATH=/app/src`, exposes `8000`, and runs `uvicorn pulsetask.main:app --host 0.0.0.0 --port 8000`.

### 4.6 Unit & Integration Tests (`app/tests/test_api.py`)
- Uses `pytest` and FastAPI `TestClient` with store reset between tests.
- Covers: root metadata, `/healthz`, `/readyz` (both ready and `READINESS_FAIL=true` 503 case), full CRUD cycle (`POST` -> `GET` -> `PATCH` -> `DELETE`), `404` & `422` validation responses, `/simulate/error` & `/simulate/latency` bounds, unhandled exception handling, and `/metrics` verification confirming expected Prometheus metric names and values.

---

## 5. Kubernetes Helm Chart (`helm/pulsetask/`)

### 5.1 Configuration Profiles
- `values.yaml`: Common defaults (`replicaCount: 2`, `image.repository: pulsetask`, `image.tag: "1.0.0"`, `image.pullPolicy: IfNotPresent`, `service.type: ClusterIP`, `service.port: 8000`, `autoscaling.enabled: false`, CPU `100m`/`250m`, Memory `128Mi`/`256Mi`).
- `values-local.yaml`: Local Docker Desktop profile (`replicaCount: 2`, `image.repository: pulsetask`, `image.tag: "local"`, `image.pullPolicy: Never`, `service.type: NodePort`, `service.nodePort: 30080`, `env.APP_ENV: "local"`).
- `values-ci.yaml`: Fast CI profile (`replicaCount: 1`, `image.repository: pulsetask`, `image.pullPolicy: Never`, `service.type: ClusterIP`, `env.APP_ENV: "ci"`).

### 5.2 Chart Templates
- `serviceaccount.yaml`: Dedicated `ServiceAccount` (`automountServiceAccountToken: false`).
- `configmap.yaml`: Injects `APP_ENV`, `APP_VERSION`, `LOG_LEVEL`, `READINESS_FAIL`.
- `deployment.yaml`:
  - `RollingUpdate` (`maxUnavailable: 0`, `maxSurge: 1`) for zero-downtime rollouts.
  - Pod annotations: `prometheus.io/scrape: "true"`, `prometheus.io/port: "8000"`, `prometheus.io/path: "/metrics"`.
  - Pod/container security context: `runAsNonRoot: true`, `runAsUser: 10001`, `runAsGroup: 10001`, `allowPrivilegeEscalation: false`, `readOnlyRootFilesystem: true`, `capabilities.drop: ["ALL"]`, plus an `emptyDir` mounted at `/tmp`.
  - Probes: `livenessProbe` on `GET /healthz` (`initialDelaySeconds: 5`, `periodSeconds: 10`), `readinessProbe` on `GET /readyz` (`initialDelaySeconds: 3`, `periodSeconds: 5`).
  - `checksum/config` annotation so ConfigMap updates trigger automatic pod rollouts.
- `service.yaml`: Exposes port `8000` (`ClusterIP` or `NodePort`).
- `hpa.yaml`: Conditional `autoscaling/v2` HorizontalPodAutoscaler (`minReplicas: 2`, `maxReplicas: 4`, CPU target 70%), enabled when `autoscaling.enabled=true`.
- `tests/test-connection.yaml`: `helm.sh/hook: test` pod using `curlimages/curl` or Python/busybox `wget` to verify `http://<service>:8000/healthz` returns HTTP `200`.

---

## 6. Monitoring Stack (`monitoring/`)

Deployed into a dedicated `monitoring` namespace via `monitoring/namespace.yaml`:

### 6.1 Prometheus (`monitoring/prometheus/`)
- **Image:** `prom/prometheus:v2.54.1`
- **RBAC (`rbac.yaml`):** `ServiceAccount` (`prometheus`), `ClusterRole` granting `get`, `list`, `watch` on `nodes`, `services`, `endpoints`, and `pods`, bound via `ClusterRoleBinding`.
- **Configuration (`configmap.yaml`):**
  - `prometheus.yml`: `scrape_interval: 15s`, `evaluation_interval: 15s`, loads `/etc/prometheus/alerts.yml`.
    - Job `prometheus`: scrapes `localhost:9090`.
    - Job `pulsetask-pods`: uses `kubernetes_sd_configs` (`role: pod`, `namespaces: { names: ["pulsetask"] }`), keeps pods with annotation `prometheus.io/scrape=true`, applies `prometheus.io/path` and `prometheus.io/port`, and attaches `pod` and `namespace` labels.
  - `alerts.yml` (group `pulsetask.rules`):
    1. `PulseTaskDown`: `absent(up{job="pulsetask-pods"} == 1)` for `1m` (`severity: critical`)
    2. `PulseTaskHighErrorRate`: `(sum(rate(http_requests_total{status_code=~"5.."}[2m])) / clamp_min(sum(rate(http_requests_total[2m])), 1e-6)) > 0.05` for `1m` (`severity: warning`)
    3. `PulseTaskHighLatencyP95`: `histogram_quantile(0.95, sum(rate(http_request_duration_seconds_bucket[2m])) by (le)) > 0.5` for `1m` (`severity: warning`)
  - **Service (`service.yaml`) & Security (`deployment.yaml`):**
    - `deployment.yaml` runs as non-root (`runAsNonRoot: true`, `runAsUser: 65534`, `allowPrivilegeEscalation: false`, `capabilities.drop: ["ALL"]`) with explicit CPU/memory requests and limits (`100m`/`128Mi` request, `300m`/`512Mi` limit) and `/-/healthy` / `/-/ready` probes.
    - `service.yaml` exposes port `9090` (`NodePort` `30090` -> `9090` locally / port-forwardable on `9090` in CI and local scripts).

### 6.2 Grafana (`monitoring/grafana/`)
- **Image:** `grafana/grafana:11.2.2`
- **Credentials (`secret.yaml`):** Kubernetes `Secret` providing `GF_SECURITY_ADMIN_USER` (`admin`) and `GF_SECURITY_ADMIN_PASSWORD` (`admin`) for local demo access (documented clearly in `README.md`).
- **Auto-Provisioning:**
  - `datasources-configmap.yaml`: Provisions Prometheus datasource (`uid: prometheus`, URL `http://prometheus.monitoring.svc.cluster.local:9090`, default: `true`).
  - `dashboards-configmap.yaml`: Configures file dashboard provider scanning `/var/lib/grafana/dashboards`.
  - `dashboard-json-configmap.yaml`: Provisions `"PulseTask Observability"` (`uid: pulsetask-observability`) with 6 panels:
    1. **Active App Pods** (Stat: `count(up{job="pulsetask-pods"} == 1)`)
    2. **Request Rate (RPS by Status)** (Time series: `sum by (status_code) (rate(http_requests_total[1m]))`)
    3. **5xx Error Ratio (%)** (Time series: `100 * (sum(rate(http_requests_total{status_code=~"5.."}[1m])) or vector(0)) / clamp_min(sum(rate(http_requests_total[1m])), 1e-6)`)
    4. **Request Latency p50 / p95 / p99 (s)** (Time series using `histogram_quantile`)
    5. **Tasks State (Open vs Completed & Creation Rate)** (Time series: `pulsetask_tasks_total` & `rate(pulsetask_tasks_created_total[1m])`)
    6. **Simulated Errors Total** (Stat/Time series: `sum(pulsetask_simulated_errors_total)`)
- **Service (`service.yaml`) & Security (`deployment.yaml`):**
  - `deployment.yaml` runs as non-root (`runAsNonRoot: true`, `runAsUser: 472`, `fsGroup: 472`, `allowPrivilegeEscalation: false`, `capabilities.drop: ["ALL"]`) with explicit CPU/memory requests and limits (`100m`/`128Mi` request, `250m`/`256Mi` limit) and `/api/health` readiness and liveness probes.
  - `service.yaml` exposes port `3000` (`NodePort` `30300` -> `3000`).

---

## 7. CI/CD Pipeline (`.github/workflows/ci-cd.yml`)

Triggers: `push` on `main`, `pull_request` on `main`, and `workflow_dispatch`.
Workflow permissions: `contents: read` at workflow level, elevated to `contents: read, packages: write` on `publish-and-deploy` for GHCR publishing.

1. **`lint-and-test`**:
   - Sets up Python 3.12, installs `app/requirements.txt` and `app/requirements-dev.txt`.
   - Runs `ruff check app` and `ruff format --check app`.
   - Runs `pytest -v --cov=pulsetask --cov-report=term-missing` in `app/`.
2. **`security-and-helm-validate`**:
   - Runs `aquasecurity/trivy-action` (`scan-type: 'config'` and `'fs'`) on `.` checking `HIGH,CRITICAL` misconfigurations/vulnerabilities.
   - Installs Helm and `kubeconform`.
   - Runs `helm lint helm/pulsetask` (with `values.yaml`, `values-local.yaml`, and `values-ci.yaml`).
   - Renders `helm template` (with `values.yaml`, `values-local.yaml`, and `values-ci.yaml`) and validates rendered manifests + `monitoring/` YAML with `kubeconform -strict -summary`.
3. **`build-and-e2e-k8s`** (`needs: [lint-and-test, security-and-helm-validate]`):
   - Builds `pulsetask:${{ github.sha }}` via `docker/build-push-action` (`load: true`).
   - Scans the built image with Trivy (`severity: CRITICAL`, `ignore-unfixed: true`).
   - Creates ephemeral `kind` cluster (`helm/kind-action`).
   - Loads `pulsetask:${{ github.sha }}` via `kind load docker-image`.
   - Installs `pulsetask` Helm release with `values-ci.yaml` (`--wait --timeout 120s`) and runs `helm test pulsetask -n pulsetask`.
   - Applies `monitoring/namespace.yaml` first, then `monitoring/prometheus/` and `monitoring/grafana/`, and waits for Prometheus & Grafana rollouts.
   - Starts `kubectl port-forward` processes for `pulsetask` (`18000:8000`), `prometheus` (`19090:9090`), and `grafana` (`13000:3000`), and executes `python scripts/smoke_test.py`.
4. **`publish-and-deploy`** (`if: github.event_name == 'push' && github.ref == 'refs/heads/main'`, `needs: [build-and-e2e-k8s]`, `permissions: { contents: read, packages: write }`):
   - Lowercases `github.repository_owner` (OCI registries require lowercase repository names) and pushes `ghcr.io/<owner-lowercase>/pulsetask:${{ github.sha }}` and `:latest`.
   - Conditional CD step (`if: vars.DEPLOY_ENABLED == 'true'`): decodes `secrets.KUBECONFIG_B64`, runs `helm upgrade --install` with GHCR image tag, applies `monitoring/namespace.yaml` followed by `monitoring/prometheus/` and `monitoring/grafana/`, and verifies rollout status.

---

## 8. Shared Smoke Tests & Local Automation (`scripts/`)

- **`scripts/smoke_test.py`:** Pure Python 3 standard-library (`urllib`, `json`, `time`) verification suite accepting `--app-url`, `--prom-url`, `--grafana-url` (defaulting to `http://127.0.0.1:18000`, `19090`, `13000`):
  1. Verifies `/healthz` and `/readyz` return `200`.
  2. Exercises `POST /tasks`, `GET /tasks`, `PATCH /tasks/{id}`, `DELETE /tasks/{id}`, and confirms `404` on deleted task.
  3. Verifies `/metrics` contains `http_requests_total`, `http_request_duration_seconds`, and `pulsetask_tasks_created_total`.
  4. Polls Prometheus `/api/v1/targets` until at least one `pulsetask-pods` target reports `health == "up"`, and verifies `/api/v1/rules` lists `PulseTaskDown`, `PulseTaskHighErrorRate`, and `PulseTaskHighLatencyP95`.
  5. Queries Grafana `/api/health`, `/api/datasources`, and `/api/dashboards/uid/pulsetask-observability` (using Basic Auth `admin:admin`) to confirm provisioning succeeded.
- **`scripts/deploy-local.ps1`:** Checks `docker info` and switches/checks `docker-desktop` kubectl context; builds `pulsetask:local`; runs `helm upgrade --install pulsetask ./helm/pulsetask -n pulsetask --create-namespace -f ./helm/pulsetask/values-local.yaml --wait`; applies `monitoring/namespace.yaml` then `monitoring/prometheus/` and `monitoring/grafana/`; waits for rollouts; runs `helm test pulsetask -n pulsetask`.
- **`scripts/verify-local.ps1`:** Starts background `kubectl port-forward` jobs (`18000`, `19090`, `13000`), waits for port readiness, runs `python scripts/smoke_test.py`, and tears down port-forward jobs in a `finally` block.
- **`scripts/demo-traffic.ps1`:** Sends realistic task traffic (`-Requests`, `-SimulateErrors`, `-SimulateLatency`) against `http://localhost:30080` (or custom `-BaseUrl`) to showcase live Grafana graphs and Prometheus alerts. Uses `POST /tasks`, `GET /tasks`, and tolerates per-pod in-memory `404` responses across load-balanced replicas (since `values-local.yaml` runs `replicaCount: 2` with per-pod memory).
- **`scripts/teardown-local.ps1`:** Runs `helm uninstall pulsetask -n pulsetask` and deletes `pulsetask` and `monitoring` namespaces cleanly.

---

## 9. Verification Criteria (Done State)

Implementation is verified complete when:
1. `ruff check app`, `ruff format --check app`, and `pytest` pass cleanly with zero failures.
2. `helm lint` passes across all three values profiles (`values.yaml`, `values-local.yaml`, `values-ci.yaml`) and `helm template` produces valid YAML.
3. Docker image `pulsetask:local` builds cleanly and passes container smoke verification.
4. On local Docker Desktop Kubernetes, `deploy-local.ps1` deploys all pods (`pulsetask`, `prometheus`, `grafana`) into `Ready` state, `helm test` passes, and `verify-local.ps1` (`smoke_test.py`) passes all checks end-to-end.
