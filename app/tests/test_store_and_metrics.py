from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pytest
from prometheus_client import generate_latest
from pydantic import ValidationError

from pulsetask.config import Settings, _parse_bool
from pulsetask.metrics import MetricsStore
from pulsetask.store import TaskCreate, TaskStore, TaskUpdate


def test_settings_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", "staging")
    monkeypatch.setenv("APP_VERSION", "2.1.0")
    monkeypatch.setenv("LOG_LEVEL", "debug")
    monkeypatch.setenv("READINESS_FAIL", "true")

    settings = Settings.from_env()
    assert settings.app_env == "staging"
    assert settings.app_version == "2.1.0"
    assert settings.log_level == "DEBUG"
    assert settings.readiness_fail is True


def test_settings_defaults_and_empty_fallbacks(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in ("APP_ENV", "APP_VERSION", "LOG_LEVEL", "READINESS_FAIL"):
        monkeypatch.delenv(var, raising=False)

    defaults = Settings.from_env()
    assert defaults == Settings(
        app_env="development",
        app_version="1.0.0",
        log_level="INFO",
        readiness_fail=False,
    )

    monkeypatch.setenv("APP_ENV", "   ")
    monkeypatch.setenv("APP_VERSION", "")
    monkeypatch.setenv("LOG_LEVEL", " \t ")
    monkeypatch.setenv("READINESS_FAIL", "   ")

    fallback = Settings.from_env()
    assert fallback == defaults

    monkeypatch.setenv("APP_ENV", " prod ")
    monkeypatch.setenv("APP_VERSION", " 3.0.0 ")
    monkeypatch.setenv("LOG_LEVEL", " warning ")
    monkeypatch.setenv("READINESS_FAIL", " yes ")

    trimmed = Settings.from_env()
    assert trimmed == Settings(
        app_env="prod",
        app_version="3.0.0",
        log_level="WARNING",
        readiness_fail=True,
    )


@pytest.mark.parametrize(
    ("raw", "default", "expected"),
    [
        ("1", False, True),
        ("yes", False, True),
        ("on", False, True),
        ("0", True, False),
        ("", False, False),
        ("", True, True),
        ("   ", True, True),
    ],
)
def test_parse_bool_variants(raw: str, default: bool, expected: bool) -> None:
    assert _parse_bool(raw, default=default) is expected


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


def test_task_immutability_and_validation() -> None:
    store = TaskStore()
    task = store.create(
        TaskCreate(title="  Deploy cluster  ", description="Apply Helm chart", completed=True)
    )
    assert task.title == "Deploy cluster"

    with pytest.raises(ValidationError):
        task.completed = False

    with pytest.raises(ValidationError):
        TaskCreate(title="   ")

    with pytest.raises(ValidationError):
        TaskUpdate(title="   ")

    with pytest.raises(ValidationError):
        TaskUpdate(title=None)

    with pytest.raises(ValidationError):
        TaskUpdate(completed=None)

    trimmed_update = TaskUpdate(title="  Updated title  ")
    assert trimmed_update.title == "Updated title"

    cleared_desc = store.update(task.id, TaskUpdate(description=None))
    assert cleared_desc is not None
    assert cleared_desc.description is None
    assert cleared_desc.title == "Deploy cluster"
    assert cleared_desc.completed is True

    assert store.update("missing-id", TaskUpdate(completed=True)) is None

    store.reset()
    assert store.list_all() == []
    assert store.counts() == (0, 0)


def test_task_store_concurrent_create_and_counts() -> None:
    store = TaskStore()
    workers = 8
    per_worker = 25

    def worker(worker_idx: int) -> None:
        for i in range(per_worker):
            store.create(
                TaskCreate(
                    title=f"task-{worker_idx}-{i}",
                    completed=(i % 2 == 0),
                )
            )
            open_count, completed_count = store.counts()
            assert open_count >= 0
            assert completed_count >= 0

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(worker, idx) for idx in range(workers)]
        for future in futures:
            future.result()

    total = workers * per_worker
    expected_completed = workers * ((per_worker + 1) // 2)
    expected_open = total - expected_completed
    assert len(store.list_all()) == total
    assert store.counts() == (expected_open, expected_completed)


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


def test_metrics_store_isolation_and_clamped_duration() -> None:
    primary = MetricsStore(version="1.0.0", environment="dev")
    secondary = MetricsStore(version="2.0.0", environment="prod")

    primary.record_request("POST", "/tasks", 201, -0.5)
    primary.record_task_created()

    primary_payload = generate_latest(primary.registry).decode("utf-8")
    secondary_payload = generate_latest(secondary.registry).decode("utf-8")

    assert (
        'http_requests_total{method="POST",path="/tasks",status_code="201"} 1.0' in primary_payload
    )
    assert 'http_request_duration_seconds_sum{method="POST",path="/tasks"} 0.0' in primary_payload
    assert 'http_request_duration_seconds_count{method="POST",path="/tasks"} 1.0' in primary_payload
    assert 'pulsetask_app_info{environment="dev",version="1.0.0"} 1.0' in primary_payload

    assert 'pulsetask_app_info{environment="prod",version="2.0.0"} 1.0' in secondary_payload
    assert 'version="1.0.0"' not in secondary_payload
    assert "pulsetask_tasks_created_total 0.0" in secondary_payload
    assert "http_requests_total{" not in secondary_payload
    assert "http_request_duration_seconds_count{" not in secondary_payload
