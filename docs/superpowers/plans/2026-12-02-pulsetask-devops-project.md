# PulseTask End-to-End DevOps Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build, containerize, test, deploy, and monitor the PulseTask microservice across a complete GitHub Actions CI/CD pipeline, a parameterized Helm chart, a self-contained Prometheus + Grafana Kubernetes stack, and local Docker Desktop Kubernetes automation scripts.

**Architecture:** PulseTask is a FastAPI microservice exposing task CRUD APIs, Kubernetes health/readiness probes, controlled latency/error simulation endpoints, and Prometheus RED + business metrics on `/metrics`. It is packaged as a hardened non-root multi-stage container image, deployed via Helm (`helm/pulsetask`), scraped via Kubernetes pod service discovery by Prometheus (`monitoring/prometheus/`), visualized on a pre-provisioned Grafana dashboard (`monitoring/grafana/`), and verified identically in GitHub Actions (`kind` E2E) and locally on Docker Desktop Kubernetes using a shared Python smoke suite (`scripts/smoke_test.py`).

**Tech Stack:** Python 3.12/3.13, FastAPI, Uvicorn, Pydantic v2, `prometheus-client`, `pytest`, `httpx`, `ruff`, Docker (multi-stage non-root), Helm v3, Kubernetes (`docker-desktop` + `kind`), Prometheus `v2.54.1`, Grafana `11.2.2`, Trivy, `kubeconform`, GitHub Actions, PowerShell.

---

## File Structure

- `.gitignore`: Ignore Python caches, virtualenvs, coverage files, local test reports, and temporary kube/env artifacts.
- `app/requirements.txt`: Pinned runtime dependencies (`fastapi`, `uvicorn`, `prometheus-client`, `pydantic`).
- `app/requirements-dev.txt`: Pinned test/lint dependencies (`pytest`, `pytest-cov`, `httpx`, `ruff`).
- `app/pyproject.toml`: `ruff` and `pytest` configuration.
- `app/src/pulsetask/__init__.py`: Package marker.
- `app/src/pulsetask/config.py`: `Settings` dataclass/model loaded from environment variables.
- `app/src/pulsetask/store.py`: Thread-safe in-memory task repository with `Task`, `TaskCreate`, `TaskUpdate`, and `TaskStore`.
- `app/src/pulsetask/metrics.py`: Isolated `CollectorRegistry` and `MetricsStore` exporting HTTP RED and task domain metrics.
- `app/src/pulsetask/main.py`: `create_app()` FastAPI factory, structured JSON logging/metrics middleware, exception handler, CRUD, probe, simulation, and `/metrics` routes.
- `app/tests/test_store_and_metrics.py`: Unit tests for `Settings`, `TaskStore`, and `MetricsStore`.
- `app/tests/test_api.py`: Integration tests via `TestClient` covering all HTTP routes, probes, error handling, simulation endpoints, and `/metrics`.
- `app/.dockerignore`: Exclude tests, caches, virtualenvs from build context.
- `app/Dockerfile`: Hardened multi-stage non-root image (`python:3.12-slim`, UID `10001`).
- `helm/pulsetask/Chart.yaml`: Helm v2 chart metadata.
- `helm/pulsetask/values.yaml`, `values-local.yaml`, `values-ci.yaml`: Environment-specific Helm values.
- `helm/pulsetask/templates/_helpers.tpl`, `serviceaccount.yaml`, `configmap.yaml`, `deployment.yaml`, `service.yaml`, `hpa.yaml`, `NOTES.txt`, `tests/test-connection.yaml`: Parameterized K8s templates and `helm test` hook.
- `monitoring/namespace.yaml`: Dedicated `monitoring` namespace.
- `monitoring/prometheus/rbac.yaml`, `configmap.yaml`, `deployment.yaml`, `service.yaml`: Read-only RBAC, pod SD scrape config + alert rules, hardened deployment, NodePort service.
- `monitoring/grafana/secret.yaml`, `datasources-configmap.yaml`, `dashboards-configmap.yaml`, `dashboard-json-configmap.yaml`, `deployment.yaml`, `service.yaml`: Credentials secret, auto-provisioned Prometheus datasource and 6-panel dashboard JSON, hardened deployment, NodePort service.
- `scripts/smoke_test.py`: Zero-dependency stdlib E2E verification script testing app, Prometheus, and Grafana.
- `app/tests/test_smoke_script.py`: Unit tests for `scripts/smoke_test.py` using local mock HTTP handlers.
- `scripts/deploy-local.ps1`, `verify-local.ps1`, `demo-traffic.ps1`, `teardown-local.ps1`: Local Docker Desktop Kubernetes lifecycle and demo scripts.
- `.github/workflows/ci-cd.yml`: 4-job CI/CD pipeline (`lint-and-test`, `security-and-helm-validate`, `build-and-e2e-k8s`, `publish-and-deploy`).
- `README.md`: Architecture, quickstart, CI/CD secrets/variables, monitoring & demo runbook.

---

### Task 1: Project Scaffolding, Configuration, Task Store & Prometheus Metrics

**Files:**
- Create: `.gitignore`
- Create: `app/requirements.txt`
- Create: `app/requirements-dev.txt`
- Create: `app/pyproject.toml`
- Create: `app/src/pulsetask/__init__.py`
- Create: `app/src/pulsetask/config.py`
- Create: `app/src/pulsetask/store.py`
- Create: `app/src/pulsetask/metrics.py`
- Test: `app/tests/test_store_and_metrics.py`

- [ ] **Step 1: Create `.gitignore`, dependency manifests, and `pyproject.toml`**

Write `.gitignore`:
```gitignore
__pycache__/
*.py[cod]
*.egg-info/
.pytest_cache/
.ruff_cache/
.coverage
htmlcov/
.venv/
venv/
dist/
build/
*.log
.DS_Store
```

Write `app/requirements.txt`:
```text
fastapi==0.115.12
uvicorn==0.34.0
prometheus-client==0.21.1
pydantic==2.10.4
```

Write `app/requirements-dev.txt`:
```text
pytest==8.3.4
pytest-cov==6.0.0
httpx==0.28.1
ruff==0.8.4
```

Write `app/pyproject.toml`:
```toml
[tool.pytest.ini_options]
pythonpath = ["src"]
testpaths = ["tests"]

[tool.ruff]
line-length = 100
target-version = "py312"

[tool.ruff.lint]
select = ["E", "F", "I", "UP", "B"]
```

- [ ] **Step 2: Write the failing unit tests for `config`, `store`, and `metrics`**

Write `app/tests/test_store_and_metrics.py`:
```python
from __future__ import annotations

from prometheus_client import generate_latest

from pulsetask.config import Settings
from pulsetask.metrics import MetricsStore
from pulsetask.store import TaskCreate, TaskStore, TaskUpdate


def test_settings_from_env(monkeypatch) -> None:
    monkeypatch.setenv("APP_ENV", "staging")
    monkeypatch.setenv("APP_VERSION", "2.1.0")
    monkeypatch.setenv("LOG_LEVEL", "debug")
    monkeypatch.setenv("READINESS_FAIL", "true")

    settings = Settings.from_env()
    assert settings.app_env == "staging"
    assert settings.app_version == "2.1.0"
    assert settings.log_level == "DEBUG"
    assert settings.readiness_fail is True


def test_task_store_crud_and_counts() -> None:
    store = TaskStore()
    assert store.counts() == (0, 0)

    created = store.create(TaskCreate(title="Deploy cluster", description="Apply Helm chart"))
    assert created.title == "Deploy cluster"
    assert created.completed is False
    assert store.counts() == (1, 0)

    fetched = store.get(created.id)
    assert fetched == created

    updated = store.update(created.id, TaskUpdate(completed=True))
    assert updated is not None
    assert updated.completed is True
    assert store.counts() == (0, 1)

    assert len(store.list_all()) == 1
    assert store.delete(created.id) is True
    assert store.delete(created.id) is False
    assert store.get(created.id) is None
    assert store.counts() == (0, 0)


def test_metrics_store_isolated_registry_and_values() -> None:
    metrics = MetricsStore(version="1.2.3", environment="test")
    metrics.record_request("GET", "/tasks", 200, 0.025)
    metrics.record_task_created()
    metrics.sync_task_counts(open_count=3, completed_count=2)
    metrics.record_simulated_error(503)

    payload = generate_latest(metrics.registry).decode("utf-8")
    assert 'pulsetask_app_info{environment="test",version="1.2.3"} 1.0' in payload
    assert 'http_requests_total{method="GET",path="/tasks",status_code="200"} 1.0' in payload
    assert 'http_request_duration_seconds_count{method="GET",path="/tasks"} 1.0' in payload
    assert 'pulsetask_tasks_total{status="open"} 3.0' in payload
    assert 'pulsetask_tasks_total{status="completed"} 2.0' in payload
    assert "pulsetask_tasks_created_total 1.0" in payload
    assert 'pulsetask_simulated_errors_total{status_code="503"} 1.0' in payload
```

- [ ] **Step 3: Run tests to verify they fail (`ModuleNotFoundError`)**

Run (from `app/`): `python -m pytest tests/test_store_and_metrics.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'pulsetask'`. (Note: install `requirements.txt` and `requirements-dev.txt` into `.venv` first if `pytest` is not yet installed.)

- [ ] **Step 4: Implement `pulsetask/__init__.py`, `config.py`, `store.py`, and `metrics.py`**

Write `app/src/pulsetask/__init__.py`:
```python
"""PulseTask microservice package."""
```

Write `app/src/pulsetask/config.py`:
```python
from __future__ import annotations

import os
from dataclasses import dataclass


def _parse_bool(raw: str | None, default: bool = False) -> bool:
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    """Runtime application settings sourced from environment variables."""

    app_env: str = "development"
    app_version: str = "1.0.0"
    log_level: str = "INFO"
    readiness_fail: bool = False

    @classmethod
    def from_env(cls) -> Settings:
        return cls(
            app_env=os.getenv("APP_ENV", "development"),
            app_version=os.getenv("APP_VERSION", "1.0.0"),
            log_level=os.getenv("LOG_LEVEL", "INFO").upper(),
            readiness_fail=_parse_bool(os.getenv("READINESS_FAIL"), default=False),
        )
```

Write `app/src/pulsetask/store.py`:
```python
from __future__ import annotations

from datetime import UTC, datetime
from threading import Lock
from uuid import uuid4

from pydantic import BaseModel, Field, field_validator, model_validator


class TaskCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=500)
    completed: bool = False

    @field_validator("title")
    @classmethod
    def title_must_not_be_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("title must not be blank")
        return cleaned


class TaskUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=500)
    completed: bool | None = None

    @model_validator(mode="before")
    @classmethod
    def reject_explicit_null_required_fields(cls, data: object) -> object:
        if isinstance(data, dict):
            for field in ("title", "completed"):
                if field in data and data[field] is None:
                    raise ValueError(f"{field} cannot be null")
        return data

    @field_validator("title")
    @classmethod
    def title_must_not_be_blank(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("title must not be blank")
        return cleaned


class Task(BaseModel):
    id: str
    title: str
    description: str | None = None
    completed: bool = False
    created_at: str


class TaskStore:
    """Thread-safe in-memory repository for tasks."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._tasks: dict[str, Task] = {}

    def list_all(self) -> list[Task]:
        with self._lock:
            return list(self._tasks.values())

    def get(self, task_id: str) -> Task | None:
        with self._lock:
            return self._tasks.get(task_id)

    def create(self, payload: TaskCreate) -> Task:
        task = Task(
            id=str(uuid4()),
            title=payload.title,
            description=payload.description,
            completed=payload.completed,
            created_at=datetime.now(UTC).isoformat(),
        )
        with self._lock:
            self._tasks[task.id] = task
        return task

    def update(self, task_id: str, payload: TaskUpdate) -> Task | None:
        with self._lock:
            existing = self._tasks.get(task_id)
            if existing is None:
                return None
            updates = payload.model_dump(exclude_unset=True)
            updated = existing.model_copy(update=updates)
            self._tasks[task_id] = updated
            return updated

    def delete(self, task_id: str) -> bool:
        with self._lock:
            return self._tasks.pop(task_id, None) is not None

    def counts(self) -> tuple[int, int]:
        """Return (open_count, completed_count)."""
        with self._lock:
            completed = sum(1 for task in self._tasks.values() if task.completed)
            open_count = len(self._tasks) - completed
            return open_count, completed

    def reset(self) -> None:
        with self._lock:
            self._tasks.clear()
```

Write `app/src/pulsetask/metrics.py`:
```python
from __future__ import annotations

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram

LATENCY_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0)


class MetricsStore:
    """Encapsulates Prometheus collectors in an isolated registry."""

    def __init__(self, version: str, environment: str) -> None:
        self.registry = CollectorRegistry()
        self.http_requests_total = Counter(
            "http_requests",
            "Total HTTP requests handled by PulseTask",
            labelnames=("method", "path", "status_code"),
            registry=self.registry,
        )
        self.http_request_duration_seconds = Histogram(
            "http_request_duration_seconds",
            "HTTP request latency in seconds",
            labelnames=("method", "path"),
            buckets=LATENCY_BUCKETS,
            registry=self.registry,
        )
        self.tasks_total = Gauge(
            "pulsetask_tasks_total",
            "Current number of tasks by completion status",
            labelnames=("status",),
            registry=self.registry,
        )
        self.tasks_created_total = Counter(
            "pulsetask_tasks_created",
            "Total number of tasks created",
            registry=self.registry,
        )
        self.simulated_errors_total = Counter(
            "pulsetask_simulated_errors",
            "Total number of simulated error responses triggered",
            labelnames=("status_code",),
            registry=self.registry,
        )
        self.app_info = Gauge(
            "pulsetask_app_info",
            "Static application build and environment metadata",
            labelnames=("version", "environment"),
            registry=self.registry,
        )
        self.app_info.labels(version=version, environment=environment).set(1)
        self.sync_task_counts(open_count=0, completed_count=0)

    def record_request(self, method: str, path: str, status_code: int, duration_s: float) -> None:
        self.http_requests_total.labels(
            method=method,
            path=path,
            status_code=str(status_code),
        ).inc()
        self.http_request_duration_seconds.labels(method=method, path=path).observe(duration_s)

    def sync_task_counts(self, open_count: int, completed_count: int) -> None:
        self.tasks_total.labels(status="open").set(open_count)
        self.tasks_total.labels(status="completed").set(completed_count)

    def record_task_created(self) -> None:
        self.tasks_created_total.inc()

    def record_simulated_error(self, status_code: int) -> None:
        self.simulated_errors_total.labels(status_code=str(status_code)).inc()
```

- [ ] **Step 5: Run tests to verify they pass, then commit**

Run (from `app/`): `python -m pytest tests/test_store_and_metrics.py -v`
Expected: `3 passed`.
Commit:
```bash
git add .gitignore app/requirements.txt app/requirements-dev.txt app/pyproject.toml app/src/pulsetask/__init__.py app/src/pulsetask/config.py app/src/pulsetask/store.py app/src/pulsetask/metrics.py app/tests/test_store_and_metrics.py
git commit -m "feat(app): add config, thread-safe task store, and Prometheus metrics"
```

---

### Task 2: FastAPI Service, Probes, Middleware, Simulation Endpoints & Integration Tests

**Files:**
- Create: `app/tests/test_api.py`
- Create: `app/src/pulsetask/main.py`

- [ ] **Step 1: Write failing integration tests for the FastAPI endpoints and middleware**

Write `app/tests/test_api.py`:
```python
from __future__ import annotations

from fastapi.testclient import TestClient

from pulsetask.config import Settings
from pulsetask.main import create_app


def _make_client(readiness_fail: bool = False) -> TestClient:
    app = create_app(
        Settings(
            app_env="test",
            app_version="1.0.0-test",
            log_level="INFO",
            readiness_fail=readiness_fail,
        )
    )
    return TestClient(app, raise_server_exceptions=False)


def test_root_and_health_probes() -> None:
    client = _make_client()
    root = client.get("/")
    assert root.status_code == 200
    assert root.json() == {
        "service": "pulsetask",
        "version": "1.0.0-test",
        "environment": "test",
    }

    health = client.get("/healthz")
    assert health.status_code == 200
    assert health.json() == {"status": "ok"}

    ready = client.get("/readyz")
    assert ready.status_code == 200
    assert ready.json() == {"status": "ready"}


def test_readiness_returns_503_when_disabled() -> None:
    client = _make_client(readiness_fail=True)
    ready = client.get("/readyz")
    assert ready.status_code == 503
    assert ready.json() == {"status": "not_ready"}


def test_task_crud_lifecycle_and_validation() -> None:
    client = _make_client()

    blank = client.post("/tasks", json={"title": "   "})
    assert blank.status_code == 422

    created = client.post(
        "/tasks",
        json={"title": "Configure Prometheus", "description": "Add pod SD"},
    )
    assert created.status_code == 201
    task = created.json()
    task_id = task["id"]
    assert task["title"] == "Configure Prometheus"
    assert task["completed"] is False

    listed = client.get("/tasks")
    assert listed.status_code == 200
    assert len(listed.json()) == 1

    fetched = client.get(f"/tasks/{task_id}")
    assert fetched.status_code == 200
    assert fetched.json()["id"] == task_id

    updated = client.patch(f"/tasks/{task_id}", json={"completed": True})
    assert updated.status_code == 200
    assert updated.json()["completed"] is True

    null_title = client.patch(f"/tasks/{task_id}", json={"title": None})
    assert null_title.status_code == 422

    deleted = client.delete(f"/tasks/{task_id}")
    assert deleted.status_code == 204

    missing = client.get(f"/tasks/{task_id}")
    assert missing.status_code == 404


def test_simulation_endpoints_and_metrics_exposition() -> None:
    client = _make_client()

    client.post("/tasks", json={"title": "Metric task"})
    err = client.post("/simulate/error?status_code=503")
    assert err.status_code == 503
    assert err.json()["status_code"] == 503

    invalid_err = client.post("/simulate/error?status_code=200")
    assert invalid_err.status_code == 422

    lat = client.get("/simulate/latency?seconds=0.01")
    assert lat.status_code == 200
    assert lat.json() == {"delayed_seconds": 0.01}

    invalid_lat = client.get("/simulate/latency?seconds=9.0")
    assert invalid_lat.status_code == 422

    metrics_resp = client.get("/metrics")
    assert metrics_resp.status_code == 200
    body = metrics_resp.text
    assert 'http_requests_total{method="POST",path="/tasks",status_code="201"} 1.0' in body
    assert 'pulsetask_simulated_errors_total{status_code="503"} 1.0' in body
    assert "pulsetask_tasks_created_total 1.0" in body
    assert 'path="/metrics"' not in body


def test_unhandled_exception_returns_structured_500_and_records_metric() -> None:
    app = create_app(Settings(app_env="test", app_version="1.0.0", log_level="INFO"))

    @app.get("/boom")
    def boom() -> None:
        raise RuntimeError("unexpected boom")

    client = TestClient(app, raise_server_exceptions=False)
    resp = client.get("/boom")
    assert resp.status_code == 500
    data = resp.json()
    assert data["error"] == "Internal server error"
    assert "request_id" in data

    metrics_body = client.get("/metrics").text
    assert 'http_requests_total{method="GET",path="/boom",status_code="500"} 1.0' in metrics_body
```

- [ ] **Step 2: Run tests to verify failure**

Run (from `app/`): `python -m pytest tests/test_api.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'pulsetask.main'`.

- [ ] **Step 3: Implement `app/src/pulsetask/main.py`**

Write `app/src/pulsetask/main.py`:
```python
from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import UTC, datetime
from typing import Annotated
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Query, Request, Response, status
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from pulsetask.config import Settings
from pulsetask.metrics import MetricsStore
from pulsetask.store import Task, TaskCreate, TaskStore, TaskUpdate


def _configure_logger(level: str) -> logging.Logger:
    logger = logging.getLogger("pulsetask")
    logger.setLevel(getattr(logging, level, logging.INFO))
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(message)s"))
        logger.addHandler(handler)
    return logger


def _log_json(logger: logging.Logger, level: int, payload: dict[str, object]) -> None:
    record = {"timestamp": datetime.now(UTC).isoformat(), **payload}
    logger.log(level, json.dumps(record))


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build and configure a PulseTask FastAPI application instance."""
    cfg = settings or Settings.from_env()
    logger = _configure_logger(cfg.log_level)
    store = TaskStore()
    metrics = MetricsStore(version=cfg.app_version, environment=cfg.app_env)

    app = FastAPI(title="PulseTask API", version=cfg.app_version)
    app.state.settings = cfg
    app.state.store = store
    app.state.metrics = metrics

    @app.middleware("http")
    async def observability_middleware(request: Request, call_next) -> Response:
        request_id = request.headers.get("X-Request-ID", str(uuid4()))
        request.state.request_id = request_id
        start = time.perf_counter()
        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code
        except Exception as exc:  # pragma: no cover - defensive fallback
            duration_s = time.perf_counter() - start
            route = request.scope.get("route")
            route_path = route.path if route is not None else request.url.path
            if route_path != "/metrics":
                metrics.record_request(request.method, route_path, 500, duration_s)
            _log_json(
                logger,
                logging.ERROR,
                {
                    "level": "ERROR",
                    "request_id": request_id,
                    "method": request.method,
                    "path": route_path,
                    "status_code": 500,
                    "duration_ms": round(duration_s * 1000, 2),
                    "error": str(exc),
                },
            )
            return JSONResponse(
                status_code=500,
                content={"error": "Internal server error", "request_id": request_id},
                headers={"X-Request-ID": request_id},
            )

        duration_s = time.perf_counter() - start
        route = request.scope.get("route")
        route_path = route.path if route is not None else request.url.path
        if route_path != "/metrics":
            metrics.record_request(request.method, route_path, status_code, duration_s)
            _log_json(
                logger,
                logging.INFO,
                {
                    "level": "INFO",
                    "request_id": request_id,
                    "method": request.method,
                    "path": route_path,
                    "status_code": status_code,
                    "duration_ms": round(duration_s * 1000, 2),
                },
            )
        response.headers["X-Request-ID"] = request_id
        return response

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        request_id = getattr(request.state, "request_id", str(uuid4()))
        _log_json(
            logger,
            logging.ERROR,
            {
                "level": "ERROR",
                "request_id": request_id,
                "method": request.method,
                "path": request.url.path,
                "error": str(exc),
            },
        )
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"error": "Internal server error", "request_id": request_id},
        )

    @app.get("/")
    def root() -> dict[str, str]:
        return {
            "service": "pulsetask",
            "version": cfg.app_version,
            "environment": cfg.app_env,
        }

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz")
    def readyz() -> JSONResponse:
        if cfg.readiness_fail:
            return JSONResponse(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                content={"status": "not_ready"},
            )
        return JSONResponse(
            status_code=status.HTTP_200_OK,
            content={"status": "ready"},
        )

    @app.get("/tasks", response_model=list[Task])
    def list_tasks() -> list[Task]:
        return store.list_all()

    @app.post("/tasks", response_model=Task, status_code=status.HTTP_201_CREATED)
    def create_task(payload: TaskCreate) -> Task:
        task = store.create(payload)
        metrics.record_task_created()
        metrics.sync_task_counts(*store.counts())
        return task

    @app.get("/tasks/{task_id}", response_model=Task)
    def get_task(task_id: str) -> Task:
        task = store.get(task_id)
        if task is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")
        return task

    @app.patch("/tasks/{task_id}", response_model=Task)
    def update_task(task_id: str, payload: TaskUpdate) -> Task:
        task = store.update(task_id, payload)
        if task is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")
        metrics.sync_task_counts(*store.counts())
        return task

    @app.delete("/tasks/{task_id}", status_code=status.HTTP_204_NO_CONTENT)
    def delete_task(task_id: str) -> Response:
        if not store.delete(task_id):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")
        metrics.sync_task_counts(*store.counts())
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    @app.post("/simulate/error")
    def simulate_error(
        status_code: Annotated[int, Query(ge=500, le=599)] = 500,
    ) -> JSONResponse:
        metrics.record_simulated_error(status_code)
        return JSONResponse(
            status_code=status_code,
            content={
                "error": "Simulated server error",
                "status_code": status_code,
            },
        )

    @app.get("/simulate/latency")
    async def simulate_latency(
        seconds: Annotated[float, Query(ge=0.0, le=5.0)] = 0.6,
    ) -> dict[str, float]:
        await asyncio.sleep(seconds)
        return {"delayed_seconds": seconds}

    @app.get("/metrics")
    def prometheus_metrics() -> Response:
        return Response(
            content=generate_latest(metrics.registry),
            media_type=CONTENT_TYPE_LATEST,
        )

    return app


app = create_app()
```

- [ ] **Step 4: Run pytest + ruff lint/format checks**

Run (from `app/`):
```powershell
python -m pytest -v --cov=pulsetask --cov-report=term-missing
python -m ruff check .
python -m ruff format --check .
```
Expected: All tests pass (`8 passed`), zero ruff lint or format errors.

- [ ] **Step 5: Commit FastAPI application and tests**

```bash
git add app/src/pulsetask/main.py app/tests/test_api.py
git commit -m "feat(app): implement PulseTask FastAPI service and integration tests"
```

---

### Task 3: Hardened Multi-Stage Dockerfile & Container Verification

**Files:**
- Create: `app/.dockerignore`
- Create: `app/Dockerfile`

- [ ] **Step 1: Write `app/.dockerignore` and `app/Dockerfile`**

Write `app/.dockerignore`:
```dockerignore
__pycache__/
*.pyc
.pytest_cache/
.ruff_cache/
.coverage
.venv/
tests/
```

Write `app/Dockerfile`:
```dockerfile
FROM python:3.12-slim AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /build
RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

COPY requirements.txt .
RUN pip install --upgrade pip && pip install -r requirements.txt

FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:$PATH" \
    PYTHONPATH="/app/src"

RUN groupadd --gid 10001 appuser \
    && useradd --uid 10001 --gid 10001 --create-home --shell /sbin/nologin appuser

WORKDIR /app
COPY --from=builder /opt/venv /opt/venv
COPY --chown=10001:10001 src ./src

USER 10001:10001
EXPOSE 8000

CMD ["uvicorn", "pulsetask.main:app", "--host", "0.0.0.0", "--port", "8000"]
```

- [ ] **Step 2: Build the container image and smoke-test `/healthz` (when Docker engine is running)**

Run:
```powershell
docker build -t pulsetask:local ./app
docker run -d --rm --name pulsetask-smoke -p 18080:8000 pulsetask:local
for ($i = 0; $i -lt 15; $i++) {
    try {
        $res = Invoke-RestMethod -Uri http://127.0.0.1:18080/healthz
        $res
        break
    } catch {
        Start-Sleep -Seconds 1
    }
}
docker stop pulsetask-smoke
```
Expected: `status` is `ok`.

- [ ] **Step 3: Commit Dockerfile**

```bash
git add app/.dockerignore app/Dockerfile
git commit -m "build(docker): add multi-stage non-root Dockerfile for PulseTask"
```

---

### Task 4: Parameterized Kubernetes Helm Chart (`helm/pulsetask/`)

**Files:**
- Create: `helm/pulsetask/Chart.yaml`
- Create: `helm/pulsetask/values.yaml`
- Create: `helm/pulsetask/values-local.yaml`
- Create: `helm/pulsetask/values-ci.yaml`
- Create: `helm/pulsetask/templates/_helpers.tpl`
- Create: `helm/pulsetask/templates/serviceaccount.yaml`
- Create: `helm/pulsetask/templates/configmap.yaml`
- Create: `helm/pulsetask/templates/deployment.yaml`
- Create: `helm/pulsetask/templates/service.yaml`
- Create: `helm/pulsetask/templates/hpa.yaml`
- Create: `helm/pulsetask/templates/NOTES.txt`
- Create: `helm/pulsetask/templates/tests/test-connection.yaml`

- [ ] **Step 1: Write `Chart.yaml` and the 3 values files**

Write `helm/pulsetask/Chart.yaml`:
```yaml
apiVersion: v2
name: pulsetask
description: End-to-end monitored PulseTask FastAPI microservice Helm chart
type: application
version: 0.1.0
appVersion: "1.0.0"
```

Write `helm/pulsetask/values.yaml`:
```yaml
replicaCount: 2

image:
  repository: pulsetask
  pullPolicy: IfNotPresent
  tag: "1.0.0"

serviceAccount:
  create: true
  name: ""

env:
  APP_ENV: "production"
  APP_VERSION: "1.0.0"
  LOG_LEVEL: "INFO"
  READINESS_FAIL: "false"

service:
  type: ClusterIP
  port: 8000
  nodePort: 30080

resources:
  requests:
    cpu: 100m
    memory: 128Mi
  limits:
    cpu: 250m
    memory: 256Mi

autoscaling:
  enabled: false
  minReplicas: 2
  maxReplicas: 4
  targetCPUUtilizationPercentage: 70

probes:
  livenessInitialDelaySeconds: 5
  readinessInitialDelaySeconds: 3
```

Write `helm/pulsetask/values-local.yaml`:
```yaml
replicaCount: 2

image:
  repository: pulsetask
  pullPolicy: Never
  tag: "local"

env:
  APP_ENV: "local"
  APP_VERSION: "1.0.0-local"
  LOG_LEVEL: "INFO"
  READINESS_FAIL: "false"

service:
  type: NodePort
  port: 8000
  nodePort: 30080
```

Write `helm/pulsetask/values-ci.yaml`:
```yaml
replicaCount: 1

image:
  repository: pulsetask
  pullPolicy: Never
  tag: "ci"

env:
  APP_ENV: "ci"
  APP_VERSION: "1.0.0-ci"
  LOG_LEVEL: "INFO"
  READINESS_FAIL: "false"

service:
  type: ClusterIP
  port: 8000

autoscaling:
  enabled: false
```

- [ ] **Step 2: Write chart templates (`_helpers.tpl`, `serviceaccount.yaml`, `configmap.yaml`, `deployment.yaml`, `service.yaml`, `hpa.yaml`, `NOTES.txt`, `tests/test-connection.yaml`)**

Write `helm/pulsetask/templates/_helpers.tpl`:
```gotemplate
{{- define "pulsetask.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" }}
{{- end }}

{{- define "pulsetask.fullname" -}}
{{- if .Values.fullnameOverride }}
{{- .Values.fullnameOverride | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- $name := default .Chart.Name .Values.nameOverride }}
{{- if contains $name .Release.Name }}
{{- .Release.Name | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- printf "%s-%s" .Release.Name $name | trunc 63 | trimSuffix "-" }}
{{- end }}
{{- end }}
{{- end }}

{{- define "pulsetask.labels" -}}
helm.sh/chart: {{ printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" }}
{{ include "pulsetask.selectorLabels" . }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end }}

{{- define "pulsetask.selectorLabels" -}}
app.kubernetes.io/name: {{ include "pulsetask.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end }}

{{- define "pulsetask.serviceAccountName" -}}
{{- if .Values.serviceAccount.create }}
{{- default (include "pulsetask.fullname" .) .Values.serviceAccount.name }}
{{- else }}
{{- default "default" .Values.serviceAccount.name }}
{{- end }}
{{- end }}
```

Write `helm/pulsetask/templates/serviceaccount.yaml`:
```yaml
{{- if .Values.serviceAccount.create }}
apiVersion: v1
kind: ServiceAccount
metadata:
  name: {{ include "pulsetask.serviceAccountName" . }}
  labels:
    {{- include "pulsetask.labels" . | nindent 4 }}
automountServiceAccountToken: false
{{- end }}
```

Write `helm/pulsetask/templates/configmap.yaml`:
```yaml
apiVersion: v1
kind: ConfigMap
metadata:
  name: {{ include "pulsetask.fullname" . }}-config
  labels:
    {{- include "pulsetask.labels" . | nindent 4 }}
data:
  APP_ENV: {{ .Values.env.APP_ENV | quote }}
  APP_VERSION: {{ .Values.env.APP_VERSION | quote }}
  LOG_LEVEL: {{ .Values.env.LOG_LEVEL | quote }}
  READINESS_FAIL: {{ .Values.env.READINESS_FAIL | quote }}
```

Write `helm/pulsetask/templates/deployment.yaml`:
```yaml
apiVersion: apps/v1
kind: Deployment
metadata:
  name: {{ include "pulsetask.fullname" . }}
  labels:
    {{- include "pulsetask.labels" . | nindent 4 }}
spec:
  {{- if not .Values.autoscaling.enabled }}
  replicas: {{ .Values.replicaCount }}
  {{- end }}
  strategy:
    type: RollingUpdate
    rollingUpdate:
      maxUnavailable: 0
      maxSurge: 1
  selector:
    matchLabels:
      {{- include "pulsetask.selectorLabels" . | nindent 6 }}
  template:
    metadata:
      labels:
        {{- include "pulsetask.selectorLabels" . | nindent 8 }}
      annotations:
        checksum/config: {{ include (print $.Template.BasePath "/configmap.yaml") . | sha256sum }}
        prometheus.io/scrape: "true"
        prometheus.io/port: "8000"
        prometheus.io/path: "/metrics"
    spec:
      serviceAccountName: {{ include "pulsetask.serviceAccountName" . }}
      automountServiceAccountToken: false
      securityContext:
        runAsNonRoot: true
        runAsUser: 10001
        runAsGroup: 10001
        fsGroup: 10001
        seccompProfile:
          type: RuntimeDefault
      containers:
        - name: pulsetask
          image: "{{ .Values.image.repository }}:{{ .Values.image.tag }}"
          imagePullPolicy: {{ .Values.image.pullPolicy }}
          ports:
            - name: http
              containerPort: 8000
              protocol: TCP
          envFrom:
            - configMapRef:
                name: {{ include "pulsetask.fullname" . }}-config
          securityContext:
            allowPrivilegeEscalation: false
            readOnlyRootFilesystem: true
            capabilities:
              drop:
                - ALL
          livenessProbe:
            httpGet:
              path: /healthz
              port: http
            initialDelaySeconds: {{ .Values.probes.livenessInitialDelaySeconds }}
            periodSeconds: 10
          readinessProbe:
            httpGet:
              path: /readyz
              port: http
            initialDelaySeconds: {{ .Values.probes.readinessInitialDelaySeconds }}
            periodSeconds: 5
          resources:
            {{- toYaml .Values.resources | nindent 12 }}
          volumeMounts:
            - name: tmp
              mountPath: /tmp
      volumes:
        - name: tmp
          emptyDir: {}
```

Write `helm/pulsetask/templates/service.yaml`:
```yaml
apiVersion: v1
kind: Service
metadata:
  name: {{ include "pulsetask.fullname" . }}
  labels:
    {{- include "pulsetask.labels" . | nindent 4 }}
spec:
  type: {{ .Values.service.type }}
  ports:
    - port: {{ .Values.service.port }}
      targetPort: http
      protocol: TCP
      name: http
      {{- if and (eq .Values.service.type "NodePort") .Values.service.nodePort }}
      nodePort: {{ .Values.service.nodePort }}
      {{- end }}
  selector:
    {{- include "pulsetask.selectorLabels" . | nindent 4 }}
```

Write `helm/pulsetask/templates/hpa.yaml`:
```yaml
{{- if .Values.autoscaling.enabled }}
apiVersion: autoscaling/v2
kind: HorizontalPodAutoscaler
metadata:
  name: {{ include "pulsetask.fullname" . }}
  labels:
    {{- include "pulsetask.labels" . | nindent 4 }}
spec:
  scaleTargetRef:
    apiVersion: apps/v1
    kind: Deployment
    name: {{ include "pulsetask.fullname" . }}
  minReplicas: {{ .Values.autoscaling.minReplicas }}
  maxReplicas: {{ .Values.autoscaling.maxReplicas }}
  metrics:
    - type: Resource
      resource:
        name: cpu
        target:
          type: Utilization
          averageUtilization: {{ .Values.autoscaling.targetCPUUtilizationPercentage }}
{{- end }}
```

Write `helm/pulsetask/templates/NOTES.txt`:
```text
PulseTask has been deployed!
Service: {{ include "pulsetask.fullname" . }} ({{ .Values.service.type }}:{{ .Values.service.port }})
{{- if eq .Values.service.type "NodePort" }}
Local URL: http://localhost:{{ .Values.service.nodePort }}
{{- else }}
Port-forward: kubectl port-forward -n {{ .Release.Namespace }} svc/{{ include "pulsetask.fullname" . }} 8000:{{ .Values.service.port }}
{{- end }}
```

Write `helm/pulsetask/templates/tests/test-connection.yaml`:
```yaml
apiVersion: v1
kind: Pod
metadata:
  name: "{{ include "pulsetask.fullname" . }}-test-connection"
  labels:
    {{- include "pulsetask.labels" . | nindent 4 }}
  annotations:
    "helm.sh/hook": test
    "helm.sh/hook-delete-policy": before-hook-creation,hook-succeeded
spec:
  restartPolicy: Never
  automountServiceAccountToken: false
  securityContext:
    runAsNonRoot: true
    runAsUser: 65534
    seccompProfile:
      type: RuntimeDefault
  containers:
    - name: wget-healthcheck
      image: busybox:1.36
      command: ["wget"]
      args: ["-qO-", "http://{{ include "pulsetask.fullname" . }}:{{ .Values.service.port }}/healthz"]
      securityContext:
        allowPrivilegeEscalation: false
        readOnlyRootFilesystem: true
        capabilities:
          drop:
            - ALL
      resources:
        requests:
          cpu: 25m
          memory: 32Mi
        limits:
          cpu: 50m
          memory: 64Mi
```

- [ ] **Step 3: Lint and template-render Helm chart across all profiles**

Run:
```powershell
helm lint helm/pulsetask
helm lint helm/pulsetask -f helm/pulsetask/values-local.yaml
helm lint helm/pulsetask -f helm/pulsetask/values-ci.yaml
helm template pulsetask helm/pulsetask -n pulsetask -f helm/pulsetask/values-local.yaml | Out-Null
helm template pulsetask helm/pulsetask -n pulsetask -f helm/pulsetask/values-ci.yaml | Out-Null
```
Expected: All `helm lint` commands report `0 chart(s) failed` and `helm template` exits `0`.

- [ ] **Step 4: Commit Helm chart**

```bash
git add helm/pulsetask
git commit -m "feat(k8s): add parameterized Helm chart for PulseTask"
```

---

### Task 5: Self-Contained Prometheus & Grafana Monitoring Stack (`monitoring/`)

**Files:**
- Create: `monitoring/namespace.yaml`
- Create: `monitoring/prometheus/rbac.yaml`
- Create: `monitoring/prometheus/configmap.yaml`
- Create: `monitoring/prometheus/deployment.yaml`
- Create: `monitoring/prometheus/service.yaml`
- Create: `monitoring/grafana/secret.yaml`
- Create: `monitoring/grafana/datasources-configmap.yaml`
- Create: `monitoring/grafana/dashboards-configmap.yaml`
- Create: `monitoring/grafana/dashboard-json-configmap.yaml`
- Create: `monitoring/grafana/deployment.yaml`
- Create: `monitoring/grafana/service.yaml`

- [ ] **Step 1: Write `monitoring/namespace.yaml` and Prometheus manifests**

Write `monitoring/namespace.yaml`:
```yaml
apiVersion: v1
kind: Namespace
metadata:
  name: monitoring
```

Write `monitoring/prometheus/rbac.yaml`:
```yaml
apiVersion: v1
kind: ServiceAccount
metadata:
  name: prometheus
  namespace: monitoring
---
apiVersion: rbac.authorization.k8s.io/v1
kind: ClusterRole
metadata:
  name: prometheus-pulsetask-reader
rules:
  - apiGroups: [""]
    resources: ["nodes", "services", "endpoints", "pods"]
    verbs: ["get", "list", "watch"]
---
apiVersion: rbac.authorization.k8s.io/v1
kind: ClusterRoleBinding
metadata:
  name: prometheus-pulsetask-reader
roleRef:
  apiGroup: rbac.authorization.k8s.io
  kind: ClusterRole
  name: prometheus-pulsetask-reader
subjects:
  - kind: ServiceAccount
    name: prometheus
    namespace: monitoring
```

Write `monitoring/prometheus/configmap.yaml`:
```yaml
apiVersion: v1
kind: ConfigMap
metadata:
  name: prometheus-config
  namespace: monitoring
data:
  prometheus.yml: |
    global:
      scrape_interval: 15s
      evaluation_interval: 15s

    rule_files:
      - /etc/prometheus/alerts.yml

    scrape_configs:
      - job_name: prometheus
        static_configs:
          - targets: ["localhost:9090"]

      - job_name: pulsetask-pods
        kubernetes_sd_configs:
          - role: pod
            namespaces:
              names:
                - pulsetask
        relabel_configs:
          - source_labels: [__meta_kubernetes_pod_annotation_prometheus_io_scrape]
            action: keep
            regex: "true"
          - source_labels: [__meta_kubernetes_pod_phase]
            action: keep
            regex: Running
          - source_labels: [__meta_kubernetes_pod_annotation_prometheus_io_path]
            action: replace
            target_label: __metrics_path__
            regex: (.+)
          - source_labels: [__address__, __meta_kubernetes_pod_annotation_prometheus_io_port]
            action: replace
            regex: ([^:]+)(?::\d+)?;(\d+)
            replacement: $1:$2
            target_label: __address__
          - source_labels: [__meta_kubernetes_namespace]
            action: replace
            target_label: namespace
          - source_labels: [__meta_kubernetes_pod_name]
            action: replace
            target_label: pod
          - source_labels: [__meta_kubernetes_pod_label_app_kubernetes_io_name]
            action: replace
            target_label: app

  alerts.yml: |
    groups:
      - name: pulsetask.rules
        rules:
          - alert: PulseTaskDown
            expr: absent(up{job="pulsetask-pods"} == 1)
            for: 1m
            labels:
              severity: critical
            annotations:
              summary: "No healthy PulseTask pods scraped by Prometheus"
              description: "PulseTask scrape target has been down or absent for 1 minute."

          - alert: PulseTaskHighErrorRate
            expr: (sum(rate(http_requests_total{status_code=~"5.."}[2m])) / clamp_min(sum(rate(http_requests_total[2m])), 1e-6)) > 0.05
            for: 1m
            labels:
              severity: warning
            annotations:
              summary: "PulseTask 5xx error rate exceeds 5%"
              description: "More than 5% of PulseTask requests returned HTTP 5xx over the last 2 minutes."

          - alert: PulseTaskHighLatencyP95
            expr: histogram_quantile(0.95, sum(rate(http_request_duration_seconds_bucket[2m])) by (le)) > 0.5
            for: 1m
            labels:
              severity: warning
            annotations:
              summary: "PulseTask p95 latency exceeds 500ms"
              description: "PulseTask 95th percentile request duration exceeded 0.5s over the last 2 minutes."
```

Write `monitoring/prometheus/deployment.yaml`:
```yaml
apiVersion: apps/v1
kind: Deployment
metadata:
  name: prometheus
  namespace: monitoring
  labels:
    app: prometheus
spec:
  replicas: 1
  selector:
    matchLabels:
      app: prometheus
  template:
    metadata:
      labels:
        app: prometheus
    spec:
      serviceAccountName: prometheus
      securityContext:
        runAsNonRoot: true
        runAsUser: 65534
        runAsGroup: 65534
        fsGroup: 65534
        seccompProfile:
          type: RuntimeDefault
      containers:
        - name: prometheus
          image: prom/prometheus:v2.54.1
          args:
            - "--config.file=/etc/prometheus/prometheus.yml"
            - "--storage.tsdb.path=/prometheus"
            - "--storage.tsdb.retention.time=2d"
            - "--web.enable-lifecycle"
          ports:
            - name: http
              containerPort: 9090
          securityContext:
            allowPrivilegeEscalation: false
            readOnlyRootFilesystem: true
            capabilities:
              drop:
                - ALL
          livenessProbe:
            httpGet:
              path: /-/healthy
              port: http
            initialDelaySeconds: 10
            periodSeconds: 15
          readinessProbe:
            httpGet:
              path: /-/ready
              port: http
            initialDelaySeconds: 5
            periodSeconds: 10
          resources:
            requests:
              cpu: 100m
              memory: 128Mi
            limits:
              cpu: 300m
              memory: 512Mi
          volumeMounts:
            - name: config
              mountPath: /etc/prometheus
              readOnly: true
            - name: data
              mountPath: /prometheus
      volumes:
        - name: config
          configMap:
            name: prometheus-config
        - name: data
          emptyDir: {}
```

Write `monitoring/prometheus/service.yaml`:
```yaml
apiVersion: v1
kind: Service
metadata:
  name: prometheus
  namespace: monitoring
  labels:
    app: prometheus
spec:
  type: NodePort
  ports:
    - name: http
      port: 9090
      targetPort: http
      nodePort: 30090
  selector:
    app: prometheus
```

- [ ] **Step 2: Write Grafana manifests including pre-provisioned datasource and 6-panel dashboard**

Write `monitoring/grafana/secret.yaml`:
```yaml
apiVersion: v1
kind: Secret
metadata:
  name: grafana-admin
  namespace: monitoring
type: Opaque
stringData:
  GF_SECURITY_ADMIN_USER: "admin"
  GF_SECURITY_ADMIN_PASSWORD: "admin"
```

Write `monitoring/grafana/datasources-configmap.yaml`:
```yaml
apiVersion: v1
kind: ConfigMap
metadata:
  name: grafana-datasources
  namespace: monitoring
data:
  datasources.yaml: |
    apiVersion: 1
    datasources:
      - name: Prometheus
        uid: prometheus
        type: prometheus
        access: proxy
        url: http://prometheus.monitoring.svc.cluster.local:9090
        isDefault: true
        editable: true
```

Write `monitoring/grafana/dashboards-configmap.yaml`:
```yaml
apiVersion: v1
kind: ConfigMap
metadata:
  name: grafana-dashboards-provider
  namespace: monitoring
data:
  dashboards.yaml: |
    apiVersion: 1
    providers:
      - name: PulseTask
        orgId: 1
        folder: PulseTask
        type: file
        disableDeletion: false
        updateIntervalSeconds: 15
        options:
          path: /etc/grafana/provisioning/dashboards-json
```

Write `monitoring/grafana/dashboard-json-configmap.yaml`:
```yaml
apiVersion: v1
kind: ConfigMap
metadata:
  name: grafana-dashboard-pulsetask
  namespace: monitoring
data:
  pulsetask-observability.json: |
    {
      "id": null,
      "uid": "pulsetask-observability",
      "title": "PulseTask Observability",
      "tags": ["pulsetask", "devops", "kubernetes"],
      "timezone": "browser",
      "schemaVersion": 39,
      "version": 1,
      "refresh": "10s",
      "time": { "from": "now-15m", "to": "now" },
      "panels": [
        {
          "id": 1,
          "type": "stat",
          "title": "Active App Pods",
          "gridPos": { "h": 6, "w": 6, "x": 0, "y": 0 },
          "datasource": { "type": "prometheus", "uid": "prometheus" },
          "targets": [
            {
              "expr": "count(up{job=\"pulsetask-pods\"} == 1) or vector(0)",
              "refId": "A"
            }
          ]
        },
        {
          "id": 2,
          "type": "stat",
          "title": "Simulated Errors Total",
          "gridPos": { "h": 6, "w": 6, "x": 6, "y": 0 },
          "datasource": { "type": "prometheus", "uid": "prometheus" },
          "targets": [
            {
              "expr": "sum(pulsetask_simulated_errors_total) or vector(0)",
              "refId": "A"
            }
          ]
        },
        {
          "id": 3,
          "type": "timeseries",
          "title": "Request Rate (RPS by Status)",
          "gridPos": { "h": 6, "w": 12, "x": 12, "y": 0 },
          "datasource": { "type": "prometheus", "uid": "prometheus" },
          "targets": [
            {
              "expr": "sum by (status_code) (rate(http_requests_total[1m]))",
              "legendFormat": "HTTP {{status_code}}",
              "refId": "A"
            }
          ]
        },
        {
          "id": 4,
          "type": "timeseries",
          "title": "5xx Error Ratio (%)",
          "gridPos": { "h": 8, "w": 8, "x": 0, "y": 6 },
          "datasource": { "type": "prometheus", "uid": "prometheus" },
          "targets": [
            {
              "expr": "100 * (sum(rate(http_requests_total{status_code=~\"5..\"}[1m])) or vector(0)) / clamp_min(sum(rate(http_requests_total[1m])), 1e-6)",
              "legendFormat": "5xx %",
              "refId": "A"
            }
          ]
        },
        {
          "id": 5,
          "type": "timeseries",
          "title": "Request Latency p50 / p95 / p99 (s)",
          "gridPos": { "h": 8, "w": 8, "x": 8, "y": 6 },
          "datasource": { "type": "prometheus", "uid": "prometheus" },
          "targets": [
            {
              "expr": "histogram_quantile(0.50, sum(rate(http_request_duration_seconds_bucket[2m])) by (le))",
              "legendFormat": "p50",
              "refId": "A"
            },
            {
              "expr": "histogram_quantile(0.95, sum(rate(http_request_duration_seconds_bucket[2m])) by (le))",
              "legendFormat": "p95",
              "refId": "B"
            },
            {
              "expr": "histogram_quantile(0.99, sum(rate(http_request_duration_seconds_bucket[2m])) by (le))",
              "legendFormat": "p99",
              "refId": "C"
            }
          ]
        },
        {
          "id": 6,
          "type": "timeseries",
          "title": "Tasks State & Creation Rate",
          "gridPos": { "h": 8, "w": 8, "x": 16, "y": 6 },
          "datasource": { "type": "prometheus", "uid": "prometheus" },
          "targets": [
            {
              "expr": "sum by (status) (pulsetask_tasks_total)",
              "legendFormat": "tasks ({{status}})",
              "refId": "A"
            },
            {
              "expr": "sum(rate(pulsetask_tasks_created_total[1m]))",
              "legendFormat": "created/sec",
              "refId": "B"
            }
          ]
        }
      ]
    }
```

Write `monitoring/grafana/deployment.yaml`:
```yaml
apiVersion: apps/v1
kind: Deployment
metadata:
  name: grafana
  namespace: monitoring
  labels:
    app: grafana
spec:
  replicas: 1
  selector:
    matchLabels:
      app: grafana
  template:
    metadata:
      labels:
        app: grafana
    spec:
      automountServiceAccountToken: false
      securityContext:
        runAsNonRoot: true
        runAsUser: 472
        runAsGroup: 472
        fsGroup: 472
        seccompProfile:
          type: RuntimeDefault
      containers:
        - name: grafana
          image: grafana/grafana:11.2.2
          ports:
            - name: http
              containerPort: 3000
          envFrom:
            - secretRef:
                name: grafana-admin
          env:
            - name: GF_USERS_ALLOW_SIGN_UP
              value: "false"
          securityContext:
            allowPrivilegeEscalation: false
            readOnlyRootFilesystem: true
            capabilities:
              drop:
                - ALL
          livenessProbe:
            httpGet:
              path: /api/health
              port: http
            initialDelaySeconds: 15
            periodSeconds: 15
          readinessProbe:
            httpGet:
              path: /api/health
              port: http
            initialDelaySeconds: 10
            periodSeconds: 10
          resources:
            requests:
              cpu: 100m
              memory: 128Mi
            limits:
              cpu: 250m
              memory: 256Mi
          volumeMounts:
            - name: datasources
              mountPath: /etc/grafana/provisioning/datasources
              readOnly: true
            - name: dashboards-provider
              mountPath: /etc/grafana/provisioning/dashboards
              readOnly: true
            - name: dashboard-json
              mountPath: /etc/grafana/provisioning/dashboards-json
              readOnly: true
            - name: storage
              mountPath: /var/lib/grafana
            - name: tmp
              mountPath: /tmp
      volumes:
        - name: datasources
          configMap:
            name: grafana-datasources
        - name: dashboards-provider
          configMap:
            name: grafana-dashboards-provider
        - name: dashboard-json
          configMap:
            name: grafana-dashboard-pulsetask
        - name: storage
          emptyDir: {}
        - name: tmp
          emptyDir: {}
```

Write `monitoring/grafana/service.yaml`:
```yaml
apiVersion: v1
kind: Service
metadata:
  name: grafana
  namespace: monitoring
  labels:
    app: grafana
spec:
  type: NodePort
  ports:
    - name: http
      port: 3000
      targetPort: http
      nodePort: 30300
  selector:
    app: grafana
```

- [ ] **Step 3: Validate YAML & dashboard JSON syntax**

Run:
```powershell
python -c "import json, pathlib; p = pathlib.Path('monitoring/grafana/dashboard-json-configmap.yaml').read_text(); start = p.index('{'); json.loads(p[start:]); print('Dashboard JSON valid')"
```
Expected: `Dashboard JSON valid`.

- [ ] **Step 4: Commit monitoring manifests**

```bash
git add monitoring
git commit -m "feat(monitoring): add Prometheus and Grafana Kubernetes manifests"
```

---

### Task 6: Shared E2E Smoke Suite (`scripts/smoke_test.py`) & Local Automation Scripts

**Files:**
- Create: `scripts/smoke_test.py`
- Create: `app/tests/test_smoke_script.py`
- Create: `scripts/deploy-local.ps1`
- Create: `scripts/verify-local.ps1`
- Create: `scripts/demo-traffic.ps1`
- Create: `scripts/teardown-local.ps1`

- [ ] **Step 1: Write failing unit tests for `scripts/smoke_test.py`**

Write `app/tests/test_smoke_script.py`:
```python
from __future__ import annotations

import importlib.util
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread


def _load_smoke_module():
    script_path = Path(__file__).resolve().parents[2] / "scripts" / "smoke_test.py"
    spec = importlib.util.spec_from_file_location("smoke_test", script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["smoke_test"] = module
    spec.loader.exec_module(module)
    return module


def test_smoke_script_succeeds_against_mock_services() -> None:
    tasks: dict[str, dict] = {}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args) -> None:
            return

        def _send(self, code: int, body: object, content_type: str = "application/json") -> None:
            payload = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self) -> None:
            if self.path in {"/healthz", "/readyz", "/api/health"}:
                self._send(200, {"status": "ok"})
            elif self.path == "/tasks":
                self._send(200, list(tasks.values()))
            elif self.path.startswith("/tasks/"):
                tid = self.path.split("/")[-1]
                if tid in tasks:
                    self._send(200, tasks[tid])
                else:
                    self._send(404, {"detail": "Not found"})
            elif self.path == "/metrics":
                metrics_payload = (
                    b"http_requests_total 1\n"
                    b"http_request_duration_seconds_count 1\n"
                    b"pulsetask_tasks_created_total 1\n"
                )
                self._send(200, metrics_payload, content_type="text/plain")
            elif self.path == "/api/v1/targets":
                targets = [{"labels": {"job": "pulsetask-pods"}, "health": "up"}]
                self._send(200, {"status": "success", "data": {"activeTargets": targets}})
            elif self.path == "/api/v1/rules":
                self._send(
                    200,
                    {
                        "status": "success",
                        "data": {
                            "groups": [
                                {
                                    "rules": [
                                        {"name": "PulseTaskDown"},
                                        {"name": "PulseTaskHighErrorRate"},
                                        {"name": "PulseTaskHighLatencyP95"},
                                    ]
                                }
                            ]
                        },
                    },
                )
            elif self.path == "/api/datasources":
                self._send(200, [{"uid": "prometheus", "type": "prometheus"}])
            elif self.path == "/api/dashboards/uid/pulsetask-observability":
                self._send(200, {"dashboard": {"uid": "pulsetask-observability"}})
            else:
                self._send(404, {"error": "unknown route"})

        def do_POST(self) -> None:
            if self.path == "/tasks":
                tasks["t-1"] = {"id": "t-1", "title": "smoke", "completed": False}
                self._send(201, tasks["t-1"])
            else:
                self._send(404, {"error": "unknown route"})

        def do_PATCH(self) -> None:
            tid = self.path.split("/")[-1]
            tasks[tid]["completed"] = True
            self._send(200, tasks[tid])

        def do_DELETE(self) -> None:
            tid = self.path.split("/")[-1]
            tasks.pop(tid, None)
            self.send_response(204)
            self.end_headers()

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_port}"
        smoke = _load_smoke_module()
        smoke.run_smoke_suite(app_url=base, prom_url=base, grafana_url=base, timeout_s=5)
    finally:
        server.shutdown()
        server.server_close()
```

- [ ] **Step 2: Run test to verify it fails (`FileNotFoundError`)**

Run (from `app/`): `python -m pytest tests/test_smoke_script.py -v`
Expected: FAIL because `scripts/smoke_test.py` does not exist yet.

- [ ] **Step 3: Implement `scripts/smoke_test.py`**

Write `scripts/smoke_test.py`:
```python
from __future__ import annotations

import argparse
import base64
import json
import time
import urllib.error
import urllib.request

EXPECTED_ALERT_RULES = {
    "PulseTaskDown",
    "PulseTaskHighErrorRate",
    "PulseTaskHighLatencyP95",
}


def _http_request(
    url: str,
    method: str = "GET",
    payload: dict | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, str]:
    req_headers = dict(headers or {})
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        req_headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, resp.read().decode("utf-8")
    except urllib.error.HTTPError as err:
        return err.code, err.read().decode("utf-8")


def _wait_ready(url: str, timeout_s: int = 15) -> None:
    deadline = time.monotonic() + timeout_s
    last_error: Exception | None = None
    while time.monotonic() < deadline:
        try:
            code, _ = _http_request(url)
            if code == 200:
                return
        except urllib.error.URLError as err:
            last_error = err
        time.sleep(0.5)
    raise AssertionError(f"Service at {url} not ready within {timeout_s}s: {last_error}")


def verify_app(app_url: str, timeout_s: int = 15) -> None:
    base = app_url.rstrip("/")
    _wait_ready(f"{base}/healthz", timeout_s=timeout_s)
    for probe in ("/healthz", "/readyz"):
        code, _ = _http_request(f"{base}{probe}")
        if code != 200:
            raise AssertionError(f"Expected 200 on {probe}, got {code}")

    code, body = _http_request(f"{base}/tasks", method="POST", payload={"title": "Smoke test task"})
    if code != 201:
        raise AssertionError(f"Expected 201 on POST /tasks, got {code}: {body}")
    task_id = json.loads(body)["id"]

    code, list_body = _http_request(f"{base}/tasks")
    if code != 200 or not any(item["id"] == task_id for item in json.loads(list_body)):
        raise AssertionError("Created task not returned by GET /tasks")

    code, patch_body = _http_request(
        f"{base}/tasks/{task_id}",
        method="PATCH",
        payload={"completed": True},
    )
    if code != 200 or not json.loads(patch_body)["completed"]:
        raise AssertionError(f"PATCH /tasks/{task_id} failed: {code} {patch_body}")

    code, _ = _http_request(f"{base}/tasks/{task_id}", method="DELETE")
    if code != 204:
        raise AssertionError(f"Expected 204 on DELETE /tasks/{task_id}, got {code}")

    code, _ = _http_request(f"{base}/tasks/{task_id}")
    if code != 404:
        raise AssertionError(f"Expected 404 after deleting task, got {code}")

    code, metrics_text = _http_request(f"{base}/metrics")
    if code != 200:
        raise AssertionError(f"Expected 200 on /metrics, got {code}")
    for expected in (
        "http_requests_total",
        "http_request_duration_seconds",
        "pulsetask_tasks_created_total",
    ):
        if expected not in metrics_text:
            raise AssertionError(f"Missing Prometheus metric '{expected}' in /metrics")


def verify_prometheus(prom_url: str, timeout_s: int = 60) -> None:
    base = prom_url.rstrip("/")
    deadline = time.monotonic() + timeout_s
    target_up = False
    while time.monotonic() < deadline:
        try:
            code, body = _http_request(f"{base}/api/v1/targets")
            if code == 200:
                targets = json.loads(body).get("data", {}).get("activeTargets", [])
                if any(
                    t.get("labels", {}).get("job") == "pulsetask-pods" and t.get("health") == "up"
                    for t in targets
                ):
                    target_up = True
                    break
        except urllib.error.URLError:
            pass
        time.sleep(2)
    if not target_up:
        raise AssertionError("Timed out waiting for pulsetask-pods target to become 'up'")

    code, rules_body = _http_request(f"{base}/api/v1/rules")
    if code != 200:
        raise AssertionError(f"Expected 200 on Prometheus /api/v1/rules, got {code}")
    loaded_rules = {
        rule.get("name")
        for group in json.loads(rules_body).get("data", {}).get("groups", [])
        for rule in group.get("rules", [])
    }
    missing = EXPECTED_ALERT_RULES - loaded_rules
    if missing:
        raise AssertionError(f"Missing Prometheus alert rules: {sorted(missing)}")


def verify_grafana(grafana_url: str, username: str = "admin", password: str = "admin") -> None:
    base = grafana_url.rstrip("/")
    _wait_ready(f"{base}/api/health", timeout_s=15)
    token = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
    headers = {"Authorization": f"Basic {token}"}

    code, _ = _http_request(f"{base}/api/health", headers=headers)
    if code != 200:
        raise AssertionError(f"Expected 200 on Grafana /api/health, got {code}")

    code, ds_body = _http_request(f"{base}/api/datasources", headers=headers)
    if code != 200 or not any(ds.get("uid") == "prometheus" for ds in json.loads(ds_body)):
        raise AssertionError("Grafana Prometheus datasource ('prometheus') not provisioned")

    code, dash_body = _http_request(
        f"{base}/api/dashboards/uid/pulsetask-observability",
        headers=headers,
    )
    if code != 200 or "pulsetask-observability" not in dash_body:
        raise AssertionError("Grafana dashboard 'pulsetask-observability' not provisioned")


def run_smoke_suite(app_url: str, prom_url: str, grafana_url: str, timeout_s: int = 60) -> None:
    verify_app(app_url, timeout_s=min(timeout_s, 15))
    print("[OK] PulseTask API CRUD, probes, and /metrics verified")
    verify_prometheus(prom_url, timeout_s=timeout_s)
    print("[OK] Prometheus active targets and alert rules verified")
    verify_grafana(grafana_url)
    print("[OK] Grafana health, Prometheus datasource, and dashboard verified")


def main() -> None:
    parser = argparse.ArgumentParser(description="Verify PulseTask E2E K8s + Monitoring stack")
    parser.add_argument("--app-url", default="http://127.0.0.1:18000")
    parser.add_argument("--prom-url", default="http://127.0.0.1:19090")
    parser.add_argument("--grafana-url", default="http://127.0.0.1:13000")
    parser.add_argument("--timeout", type=int, default=60)
    args = parser.parse_args()
    run_smoke_suite(args.app_url, args.prom_url, args.grafana_url, timeout_s=args.timeout)


if __name__ == "__main__":
    main()
```

- [ ] **Step 4: Run pytest to verify `test_smoke_script.py` passes**

Run (from `app/`): `python -m pytest tests/test_smoke_script.py -v`
Expected: `1 passed`.

- [ ] **Step 5: Write local PowerShell automation scripts (`deploy-local.ps1`, `verify-local.ps1`, `demo-traffic.ps1`, `teardown-local.ps1`)**

Write `scripts/deploy-local.ps1`:
```powershell
$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
Push-Location $RepoRoot

try {
    Write-Host "==> Checking Docker daemon and Kubernetes context..."
    docker info | Out-Null
    $currentContext = kubectl config current-context
    if ($currentContext -ne "docker-desktop") {
        kubectl config use-context docker-desktop | Out-Null
    }
    kubectl cluster-info | Out-Null

    Write-Host "==> Building local Docker image pulsetask:local..."
    docker build -t pulsetask:local ./app

    Write-Host "==> Deploying PulseTask Helm chart to namespace 'pulsetask'..."
    helm upgrade --install pulsetask ./helm/pulsetask `
        --namespace pulsetask `
        --create-namespace `
        --values ./helm/pulsetask/values-local.yaml `
        --wait `
        --timeout 180s

    Write-Host "==> Deploying Prometheus and Grafana to namespace 'monitoring'..."
    kubectl apply -f ./monitoring/namespace.yaml
    kubectl apply -f ./monitoring/prometheus/
    kubectl apply -f ./monitoring/grafana/

    Write-Host "==> Waiting for monitoring rollouts..."
    kubectl rollout status deployment/prometheus -n monitoring --timeout=180s
    kubectl rollout status deployment/grafana -n monitoring --timeout=180s

    Write-Host "==> Running Helm connection test..."
    helm test pulsetask -n pulsetask

    Write-Host ""
    Write-Host "Deployment complete!"
    Write-Host "  PulseTask API : http://localhost:30080"
    Write-Host "  Prometheus    : http://localhost:30090"
    Write-Host "  Grafana       : http://localhost:30300 (admin / admin)"
}
finally {
    Pop-Location
}
```

Write `scripts/verify-local.ps1`:
```powershell
$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
$SmokeScript = Join-Path $RepoRoot "scripts\smoke_test.py"

$processes = @()
try {
    Write-Host "==> Opening temporary kubectl port-forwards..."
    $processes += Start-Process -FilePath "kubectl" -ArgumentList @("port-forward", "-n", "pulsetask", "svc/pulsetask", "18000:8000") -PassThru -WindowStyle Hidden
    $processes += Start-Process -FilePath "kubectl" -ArgumentList @("port-forward", "-n", "monitoring", "svc/prometheus", "19090:9090") -PassThru -WindowStyle Hidden
    $processes += Start-Process -FilePath "kubectl" -ArgumentList @("port-forward", "-n", "monitoring", "svc/grafana", "13000:3000") -PassThru -WindowStyle Hidden

    foreach ($port in @(18000, 19090, 13000)) {
        $ready = $false
        for ($i = 0; $i -lt 30; $i++) {
            $client = New-Object System.Net.Sockets.TcpClient
            try {
                $client.Connect("127.0.0.1", $port)
                $ready = $true
                break
            } catch {
                Start-Sleep -Milliseconds 300
            } finally {
                $client.Dispose()
            }
        }
        if (-not $ready) {
            throw "Timed out waiting for port-forward on port $port"
        }
    }
    python $SmokeScript --app-url http://127.0.0.1:18000 --prom-url http://127.0.0.1:19090 --grafana-url http://127.0.0.1:13000 --timeout 90
}
finally {
    Write-Host "==> Closing port-forward processes..."
    foreach ($proc in $processes) {
        if ($proc -and -not $proc.HasExited) {
            Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
        }
    }
}
```

Write `scripts/demo-traffic.ps1`:
```powershell
param(
    [string]$BaseUrl = "http://127.0.0.1:30080",
    [int]$Requests = 25,
    [switch]$SimulateErrors,
    [switch]$SimulateLatency
)

$ErrorActionPreference = "Stop"

Write-Host "==> Sending $Requests baseline requests to $BaseUrl..."
for ($i = 1; $i -le $Requests; $i++) {
    $body = @{ title = "Demo task $i"; description = "Generated by demo-traffic.ps1" } | ConvertTo-Json
    try {
        $created = Invoke-RestMethod -Uri "$BaseUrl/tasks" -Method Post -ContentType "application/json" -Body $body
        Invoke-RestMethod -Uri "$BaseUrl/tasks" -Method Get | Out-Null
        if ($i % 2 -eq 0 -and $created.id) {
            # Tolerate 404 across multi-replica in-memory pods behind NodePort load balancing
            try {
                Invoke-RestMethod -Uri "$BaseUrl/tasks/$($created.id)" -Method Patch -ContentType "application/json" -Body '{"completed":true}' | Out-Null
            } catch {}
        }
    }
    catch {
        Write-Warning "Request $i failed: $_"
    }
}

if ($SimulateErrors) {
    Write-Host "==> Triggering simulated 500 error burst..."
    for ($i = 1; $i -le 15; $i++) {
        try {
            Invoke-WebRequest -Uri "$BaseUrl/simulate/error?status_code=500" -Method Post -UseBasicParsing | Out-Null
        } catch {}
    }
}

if ($SimulateLatency) {
    Write-Host "==> Triggering simulated latency burst (0.8s per call)..."
    for ($i = 1; $i -le 10; $i++) {
        Invoke-RestMethod -Uri "$BaseUrl/simulate/latency?seconds=0.8" -Method Get | Out-Null
    }
}

Write-Host "==> Traffic demo finished. Check Grafana (http://localhost:30300) and Prometheus Alerts (http://localhost:30090/alerts)."
```

Write `scripts/teardown-local.ps1`:
```powershell
$ErrorActionPreference = "Continue"

Write-Host "==> Uninstalling PulseTask Helm release and deleting namespaces..."
helm uninstall pulsetask -n pulsetask
kubectl delete -f ./monitoring/prometheus/rbac.yaml --ignore-not-found
kubectl delete namespace pulsetask --ignore-not-found
kubectl delete namespace monitoring --ignore-not-found
Write-Host "==> Teardown complete."
```

- [ ] **Step 6: Commit smoke tests and automation scripts**

```bash
git add scripts app/tests/test_smoke_script.py
git commit -m "feat(scripts): add shared E2E smoke test suite and local K8s scripts"
```

---

### Task 7: GitHub Actions CI/CD Workflow, Documentation & End-to-End Verification

**Files:**
- Create: `.github/workflows/ci-cd.yml`
- Create: `README.md`

- [ ] **Step 1: Write `.github/workflows/ci-cd.yml`**

Write `.github/workflows/ci-cd.yml`:
```yaml
name: PulseTask CI/CD Pipeline

on:
  push:
    branches: [main]
  pull_request:
    branches: [main]
  workflow_dispatch:

permissions:
  contents: read

jobs:
  lint-and-test:
    name: Lint & Pytest
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4

      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
          cache: pip
          cache-dependency-path: app/requirements*.txt

      - name: Install dependencies
        run: |
          python -m pip install --upgrade pip
          pip install -r app/requirements.txt -r app/requirements-dev.txt

      - name: Ruff lint and format check
        working-directory: app
        run: |
          ruff check .
          ruff format --check .

      - name: Run pytest with coverage
        working-directory: app
        run: pytest -v --cov=pulsetask --cov-report=term-missing

  security-and-helm-validate:
    name: Trivy & Helm/YAML Validation
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4

      - name: Trivy config and filesystem scan
        uses: aquasecurity/trivy-action@0.28.0
        with:
          scan-type: fs
          scan-ref: .
          scanners: vuln,misconfig
          severity: HIGH,CRITICAL
          exit-code: "1"

      - name: Set up Helm
        uses: azure/setup-helm@v4
        with:
          version: v3.17.0

      - name: Install kubeconform
        run: |
          curl -sSL https://github.com/yannh/kubeconform/releases/download/v0.6.7/kubeconform-linux-amd64.tar.gz | tar xz -C /tmp
          sudo mv /tmp/kubeconform /usr/local/bin/kubeconform

      - name: Helm lint and kubeconform schema validation
        run: |
          helm lint helm/pulsetask
          helm lint helm/pulsetask -f helm/pulsetask/values-local.yaml
          helm lint helm/pulsetask -f helm/pulsetask/values-ci.yaml
          helm template pulsetask helm/pulsetask -n pulsetask -f helm/pulsetask/values.yaml | kubeconform -strict -summary
          helm template pulsetask helm/pulsetask -n pulsetask -f helm/pulsetask/values-local.yaml | kubeconform -strict -summary
          helm template pulsetask helm/pulsetask -n pulsetask -f helm/pulsetask/values-ci.yaml | kubeconform -strict -summary
          kubeconform -strict -summary monitoring/namespace.yaml monitoring/prometheus/ monitoring/grafana/

  build-and-e2e-k8s:
    name: Docker Build, Trivy Image Scan & kind E2E
    runs-on: ubuntu-latest
    needs: [lint-and-test, security-and-helm-validate]
    steps:
      - uses: actions/checkout@v4

      - name: Set up Docker Buildx
        uses: docker/setup-buildx-action@v3

      - name: Build Docker image
        uses: docker/build-push-action@v6
        with:
          context: ./app
          load: true
          tags: pulsetask:${{ github.sha }}

      - name: Scan Docker image with Trivy
        uses: aquasecurity/trivy-action@0.28.0
        with:
          image-ref: pulsetask:${{ github.sha }}
          severity: CRITICAL
          ignore-unfixed: true
          exit-code: "1"

      - name: Create ephemeral kind cluster
        uses: helm/kind-action@v1.10.0
        with:
          cluster_name: kind

      - name: Load image into kind
        run: kind load docker-image pulsetask:${{ github.sha }} --name kind

      - name: Set up Helm
        uses: azure/setup-helm@v4
        with:
          version: v3.17.0

      - name: Deploy PulseTask Helm chart & run helm test
        run: |
          helm upgrade --install pulsetask ./helm/pulsetask \
            --namespace pulsetask \
            --create-namespace \
            --values ./helm/pulsetask/values-ci.yaml \
            --set-string image.tag=${{ github.sha }} \
            --wait \
            --timeout 120s
          helm test pulsetask -n pulsetask

      - name: Deploy Prometheus and Grafana monitoring stack
        run: |
          kubectl apply -f monitoring/namespace.yaml
          kubectl apply -f monitoring/prometheus/
          kubectl apply -f monitoring/grafana/
          kubectl rollout status deployment/prometheus -n monitoring --timeout=120s
          kubectl rollout status deployment/grafana -n monitoring --timeout=120s

      - name: Run E2E smoke test suite
        run: |
          kubectl port-forward -n pulsetask svc/pulsetask 18000:8000 >/tmp/pf-app.log 2>&1 &
          PF_APP=$!
          kubectl port-forward -n monitoring svc/prometheus 19090:9090 >/tmp/pf-prom.log 2>&1 &
          PF_PROM=$!
          kubectl port-forward -n monitoring svc/grafana 13000:3000 >/tmp/pf-graf.log 2>&1 &
          PF_GRAF=$!
          trap "kill $PF_APP $PF_PROM $PF_GRAF 2>/dev/null || true" EXIT
          sleep 4
          python3 scripts/smoke_test.py --timeout 90

  publish-and-deploy:
    name: Publish to GHCR & Conditional CD
    runs-on: ubuntu-latest
    needs: [build-and-e2e-k8s]
    if: github.event_name == 'push' && github.ref == 'refs/heads/main'
    permissions:
      contents: read
      packages: write
    steps:
      - uses: actions/checkout@v4

      - name: Compute lowercase GHCR image name
        id: meta
        run: |
          OWNER_LOWER=$(echo "${{ github.repository_owner }}" | tr '[:upper:]' '[:lower:]')
          echo "image=ghcr.io/${OWNER_LOWER}/pulsetask" >> "$GITHUB_OUTPUT"

      - name: Log in to GitHub Container Registry
        uses: docker/login-action@v3
        with:
          registry: ghcr.io
          username: ${{ github.actor }}
          password: ${{ secrets.GITHUB_TOKEN }}

      - name: Set up Docker Buildx
        uses: docker/setup-buildx-action@v3

      - name: Build and push GHCR image
        uses: docker/build-push-action@v6
        with:
          context: ./app
          push: true
          tags: |
            ${{ steps.meta.outputs.image }}:${{ github.sha }}
            ${{ steps.meta.outputs.image }}:latest

      - name: Set up Helm
        if: vars.DEPLOY_ENABLED == 'true'
        uses: azure/setup-helm@v4
        with:
          version: v3.17.0

      - name: Deploy to target Kubernetes cluster (optional CD)
        if: vars.DEPLOY_ENABLED == 'true'
        env:
          KUBECONFIG_B64: ${{ secrets.KUBECONFIG_B64 }}
        run: |
          echo "$KUBECONFIG_B64" | base64 -d > /tmp/kubeconfig
          export KUBECONFIG=/tmp/kubeconfig
          helm upgrade --install pulsetask ./helm/pulsetask \
            --namespace pulsetask \
            --create-namespace \
            --set image.repository=${{ steps.meta.outputs.image }} \
            --set-string image.tag=${{ github.sha }} \
            --wait \
            --timeout 180s
          kubectl apply -f monitoring/namespace.yaml
          kubectl apply -f monitoring/prometheus/
          kubectl apply -f monitoring/grafana/
          kubectl rollout status deployment/prometheus -n monitoring --timeout=120s
          kubectl rollout status deployment/grafana -n monitoring --timeout=120s
```

- [ ] **Step 2: Write `README.md`**

Write `README.md`:
```markdown
# PulseTask — End-to-End DevOps Mini Project (CI/CD + Kubernetes + Monitoring)

PulseTask is a containerized Python FastAPI microservice integrated with an end-to-end GitHub Actions CI/CD pipeline, a parameterized Helm chart, and a self-contained Prometheus + Grafana observability stack running on Kubernetes.

## Architecture

1. **Application (`app/`):** FastAPI CRUD Task service with `/healthz`, `/readyz`, `/metrics` (Prometheus client), structured JSON logging, and controlled `/simulate/error` + `/simulate/latency` endpoints.
2. **Kubernetes (`helm/pulsetask/`):** Hardened non-root Deployment (`RollingUpdate`, liveness/readiness probes, CPU/memory bounds, read-only root filesystem), ConfigMap, ServiceAccount, optional HPA, and `helm test` verification pod.
3. **Monitoring (`monitoring/`):**
   - **Prometheus** (`monitoring` namespace) with Kubernetes pod discovery scraping `/metrics` across `pulsetask` replicas every 15s, plus 3 alert rules (`PulseTaskDown`, `PulseTaskHighErrorRate`, `PulseTaskHighLatencyP95`).
   - **Grafana** (`monitoring` namespace) auto-provisioned with the Prometheus datasource and the **PulseTask Observability** 6-panel dashboard.
4. **CI/CD (`.github/workflows/ci-cd.yml`):**
   - `lint-and-test`: Ruff lint/format + `pytest` coverage.
   - `security-and-helm-validate`: Trivy filesystem/misconfiguration scan, `helm lint`, and `kubeconform` strict validation.
   - `build-and-e2e-k8s`: Docker build, Trivy image scan, ephemeral `kind` cluster deployment, `helm test`, monitoring stack deploy, and `scripts/smoke_test.py`.
   - `publish-and-deploy`: Pushes `ghcr.io/<owner>/pulsetask:<sha>` + `:latest` on `main` pushes and runs Helm CD when `DEPLOY_ENABLED=true` and `KUBECONFIG_B64` are configured.

## Quickstart (Local Docker Desktop Kubernetes)

Prerequisites: Docker Desktop with Kubernetes enabled, `kubectl`, `helm`, and Python 3.12+.

```powershell
# 1. Build image, deploy Helm chart + Prometheus + Grafana, and run helm test
./scripts/deploy-local.ps1

# 2. Verify API CRUD, /metrics, Prometheus targets/rules, and Grafana provisioning
./scripts/verify-local.ps1

# 3. Generate live traffic, errors, and latency spikes for dashboards & alerts
./scripts/demo-traffic.ps1 -Requests 30 -SimulateErrors -SimulateLatency

# 4. Clean up all local Kubernetes resources
./scripts/teardown-local.ps1
```

## Local Endpoints

- **PulseTask API / Swagger:** `http://localhost:30080/docs`
- **Prometheus UI & Alerts:** `http://localhost:30090/alerts`
- **Grafana Dashboard:** `http://localhost:30300` (login: `admin` / `admin`)

## Running Tests Locally

```powershell
cd app
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt -r requirements-dev.txt
pytest -v --cov=pulsetask
ruff check .
ruff format --check .
```

## Optional GitHub CD Configuration

To enable automatic deployment from `main` to a remote Kubernetes cluster:
1. Add repository variable `DEPLOY_ENABLED` = `true`.
2. Add repository secret `KUBECONFIG_B64` containing your base64-encoded kubeconfig.
```

- [ ] **Step 3: Run full local verification suite**

Run (from PowerShell):
```powershell
Push-Location app
python -m pytest -v --cov=pulsetask --cov-report=term-missing
python -m ruff check .
python -m ruff format --check .
Pop-Location
./scripts/deploy-local.ps1
./scripts/verify-local.ps1
./scripts/demo-traffic.ps1 -Requests 15 -SimulateErrors -SimulateLatency
kubectl get all -n pulsetask
kubectl get all -n monitoring
```

- [ ] **Step 4: Commit workflow and documentation**

```bash
git add .github/workflows/ci-cd.yml README.md
git commit -m "feat(ci): add GitHub Actions CI/CD workflow and README"
```
