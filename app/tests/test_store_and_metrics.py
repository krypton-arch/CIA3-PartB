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
