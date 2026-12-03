# PulseTask — End-to-End DevOps Mini Project (CI/CD + Kubernetes + Monitoring)

**Repository:** <https://github.com/krypton-arch/CIA3-PartB>

PulseTask (`pulsetask`) is a containerized Python FastAPI microservice integrated with a full GitHub Actions CI/CD pipeline, a hardened parameterized Helm chart, and a self-contained Prometheus + Grafana observability stack running on Kubernetes (ephemeral `kind` in CI and Docker Desktop Kubernetes locally).

## Architecture Summary

```text
Push / PR / Manual Dispatch
        │
        ▼
GitHub Actions (.github/workflows/ci-cd.yml)
  ├── lint-and-test               (Ruff lint/format + pytest coverage)
  ├── security-and-helm-validate  (Trivy fs/misconfig + helm lint + kubeconform -strict)
  ├── build-and-e2e-k8s           (Docker build + Trivy image scan + kind E2E + smoke_test.py)
  └── publish-and-deploy          (GHCR push on main + conditional Helm/monitoring CD)

Kubernetes Runtime Topology
  Namespace: pulsetask
    Service (pulsetask:8000) ──▶ PulseTask Pods (2 replicas locally / 1 in CI, optional HPA)
                                       │ exposes Prometheus metrics on /metrics
  Namespace: monitoring                │ (scraped every 15s via pod annotations)
    Prometheus (:9090) ◀───────────────┘
      ├── Evaluates alerts.yml (PulseTaskDown, PulseTaskHighErrorRate, PulseTaskHighLatencyP95)
      └── Queried by Grafana (:3000) ──▶ Auto-provisioned "PulseTask Observability" dashboard
```

### Key Components

1. **Application (`app/`)**:
   - FastAPI microservice (`pulsetask.main:create_app`) with thread-safe in-memory task storage (`TaskStore`) and an isolated Prometheus `CollectorRegistry` (`MetricsStore`).
   - Endpoints: `GET /`, `GET /healthz`, `GET /readyz` (supports `READINESS_FAIL=true` testing), Task CRUD (`/tasks`, `/tasks/{task_id}`), `POST /simulate/error?status_code=500`, `GET /simulate/latency?seconds=0.6`, and `GET /metrics`.
   - Structured JSON logging with `X-Request-ID` correlation and RED + domain Prometheus metrics (`http_requests_total`, `http_request_duration_seconds`, `pulsetask_tasks_total`, `pulsetask_tasks_created_total`, `pulsetask_simulated_errors_total`, `pulsetask_app_info`).
   - Multi-stage non-root container (`app/Dockerfile`) based on `python:3.12-slim` running as UID/GID `10001`.
2. **Helm Chart (`helm/pulsetask/`)**:
   - Supports default (`values.yaml`), local Docker Desktop (`values-local.yaml`, NodePort `30180`, `pullPolicy: IfNotPresent`, 2 replicas), and CI (`values-ci.yaml`, ClusterIP, 1 replica) profiles.
   - Enforces non-root execution, `readOnlyRootFilesystem: true`, dropped Linux capabilities, `RollingUpdate` (`maxUnavailable: 0`, `maxSurge: 1`), liveness/readiness probes, `checksum/config` rollout annotations, optional `HorizontalPodAutoscaler` (`autoscaling/v2`), and a `helm test` connection verification hook.
3. **Monitoring Stack (`monitoring/`)**:
   - **Prometheus** (`prom/prometheus:v2.54.1`) with read-only Kubernetes RBAC (`ClusterRole` `prometheus-pulsetask-reader`), automatic pod discovery in the `pulsetask` namespace, and 3 alert rules (`PulseTaskDown`, `PulseTaskHighErrorRate`, `PulseTaskHighLatencyP95`).
   - **Grafana** (`grafana/grafana:11.2.2`) auto-provisioned with the Prometheus datasource (`uid: prometheus`) and the 6-panel **PulseTask Observability** dashboard (`uid: pulsetask-observability`).
4. **CI/CD & Verification (`scripts/`, `.github/workflows/ci-cd.yml`)**:
   - Shared zero-dependency Python E2E verification script (`scripts/smoke_test.py`) runs identically against local Docker Desktop Kubernetes (`verify-local.ps1`) and the CI `kind` cluster.

## Repository Layout

```text
.
├── .github/
│   └── workflows/
│       └── ci-cd.yml                      # 4-job GitHub Actions CI/CD workflow
├── app/
│   ├── .dockerignore
│   ├── Dockerfile                         # Multi-stage non-root Python 3.12 container
│   ├── pyproject.toml                     # Ruff & pytest configuration
│   ├── requirements.txt                   # Runtime dependencies
│   ├── requirements-dev.txt               # Test & lint dependencies
│   ├── src/pulsetask/
│   │   ├── __init__.py
│   │   ├── config.py                      # Environment-driven Settings
│   │   ├── main.py                        # FastAPI app factory, routes, middleware
│   │   ├── metrics.py                     # Isolated Prometheus metrics registry
│   │   └── store.py                       # Thread-safe in-memory TaskStore
│   └── tests/
│       ├── test_api.py
│       ├── test_smoke_script.py
│       └── test_store_and_metrics.py
├── docs/
│   └── superpowers/
│       ├── plans/
│       │   └── 2026-12-02-pulsetask-devops-project.md
│       └── specs/
│           └── 2026-12-02-devops-cicd-k8s-monitoring-design.md
├── helm/pulsetask/
│   ├── Chart.yaml
│   ├── values.yaml                        # Default production-style values
│   ├── values-local.yaml                  # Docker Desktop Kubernetes NodePort profile
│   ├── values-ci.yaml                     # Ephemeral kind CI profile
│   └── templates/
│       ├── _helpers.tpl
│       ├── configmap.yaml
│       ├── deployment.yaml
│       ├── hpa.yaml
│       ├── NOTES.txt
│       ├── service.yaml
│       ├── serviceaccount.yaml
│       └── tests/test-connection.yaml
├── monitoring/
│   ├── namespace.yaml
│   ├── prometheus/
│   │   ├── configmap.yaml                 # Scrape config + alert rules
│   │   ├── deployment.yaml
│   │   ├── rbac.yaml
│   │   └── service.yaml                   # NodePort 30090
│   └── grafana/
│       ├── dashboard-json-configmap.yaml  # PulseTask Observability 6-panel dashboard
│       ├── dashboards-configmap.yaml
│       ├── datasources-configmap.yaml
│       ├── deployment.yaml
│       ├── secret.yaml                    # Local demo admin/admin credentials
│       └── service.yaml                   # NodePort 30300
├── scripts/
│   ├── demo-traffic.ps1                   # Traffic, 5xx error, and latency generator
│   ├── deploy-local.ps1                   # Build image + Helm/monitoring deploy + helm test
│   ├── smoke_test.py                      # Shared E2E smoke test (app + Prom + Grafana)
│   ├── teardown-local.ps1                 # Uninstall release and delete namespaces
│   └── verify-local.ps1                   # Port-forward + run scripts/smoke_test.py
├── .gitignore
└── README.md
```

## Quickstart (Local Docker Desktop Kubernetes)

### Prerequisites

- Docker Desktop with **Kubernetes** enabled (`docker-desktop` context)
- `kubectl`
- `helm` (v3.17+)
- Python 3.12+
- PowerShell

### Lifecycle Commands

Run from the repository root:

```powershell
# 1. Build pulsetask:local, deploy Helm chart + Prometheus + Grafana, and run helm test
./scripts/deploy-local.ps1

# 2. Port-forward services and run the shared E2E verification suite (scripts/smoke_test.py)
./scripts/verify-local.ps1

# 3. Generate live task traffic, 5xx errors, and latency spikes for Grafana & Prometheus alerts
./scripts/demo-traffic.ps1 -Requests 30 -SimulateErrors -SimulateLatency

# 4. Uninstall Helm release and delete pulsetask + monitoring namespaces
./scripts/teardown-local.ps1
```

> **Note:** `values-local.yaml` runs `replicaCount: 2` with per-pod in-memory task state behind NodePort `30180`. `demo-traffic.ps1` accounts for load-balanced `PATCH` requests across replicas.

## Local Endpoints & Credentials

| Service | Local URL | Credentials / Notes |
|---|---|---|
| **PulseTask API & Swagger UI** | `http://localhost:30180/docs` | Probes: `/healthz`, `/readyz`; Metrics: `/metrics` |
| **Prometheus UI & Alerts** | `http://localhost:30090/alerts` | Targets: `http://localhost:30090/targets` (no auth) |
| **Grafana Dashboard** | `http://localhost:30300` | Username: `admin` / Password: `admin` (defined in `monitoring/grafana/secret.yaml`) |

> **Multi-node Docker Desktop note:** On multi-node (`kind`-backed) Docker Desktop clusters, `NodePort`s are bound to cluster node IPs rather than `localhost`. `verify-local.ps1` and `demo-traffic.ps1` open temporary `kubectl port-forward` tunnels automatically; to browse Prometheus or Grafana manually in that mode, run `kubectl port-forward -n monitoring svc/prometheus 19090:9090` or `kubectl port-forward -n monitoring svc/grafana 13000:3000`.

## Running Tests & Linting Locally

Use a local virtual environment inside `app/.venv`:

```powershell
cd app
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt -r requirements-dev.txt

ruff check .
ruff format --check .
pytest -v --cov=pulsetask --cov-report=term-missing
```

## Optional GitHub CD Configuration

The `publish-and-deploy` job runs on `push` to `main` after `build-and-e2e-k8s` succeeds:

1. It loads the exact scanned and `kind`-tested Docker image artifact, tags it as `ghcr.io/<owner-lowercase>/pulsetask:<sha>` and `:latest`, and pushes both tags to GitHub Container Registry using `GITHUB_TOKEN`.
2. To also deploy automatically to a remote Kubernetes cluster via Helm and `kubectl`:
   - Add a **Repository Variable** named `DEPLOY_ENABLED` with value `true`.
   - Add a **Repository Secret** named `KUBECONFIG_B64` containing your base64-encoded kubeconfig:
     ```powershell
     # PowerShell
     [Convert]::ToBase64String([IO.File]::ReadAllBytes("$HOME\.kube\config"))
     ```
     ```bash
     # Linux / macOS
     base64 < ~/.kube/config | tr -d '\n'
     ```

When `DEPLOY_ENABLED == 'true'`, the workflow decodes `KUBECONFIG_B64` into a temporary file, runs an atomic Helm upgrade (`helm upgrade --install --atomic`) for `pulsetask` using the promoted GHCR image tag (`${{ github.sha }}`), applies the `monitoring/` manifests, waits for Prometheus and Grafana rollouts to complete, and runs `helm test pulsetask -n pulsetask`.

> **Production Hardening Reminder:** Before enabling CD against a shared or production cluster, replace the default `admin`/`admin` credentials in `monitoring/grafana/secret.yaml`, switch the `monitoring/` `NodePort` services (`prometheus` and `grafana`) to `ClusterIP` behind an authenticated Ingress or gateway, and ensure the target cluster can pull the `ghcr.io/<owner-lowercase>/pulsetask` package (either public package visibility or an image pull secret).
