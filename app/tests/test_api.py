from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from io import StringIO
from uuid import UUID

from fastapi.testclient import TestClient
from starlette.requests import Request
from starlette.types import ASGIApp, Receive, Scope, Send

from pulsetask.config import Settings
from pulsetask.main import _configure_logger, _log_json, _resolve_request_id, create_app


@contextmanager
def _make_client(readiness_fail: bool = False) -> Iterator[TestClient]:
    app = create_app(
        Settings(
            app_env="test",
            app_version="1.0.0-test",
            log_level="INFO",
            readiness_fail=readiness_fail,
        )
    )
    with TestClient(app, raise_server_exceptions=False) as client:
        yield client


@contextmanager
def _capture_pulsetask_logs() -> Iterator[StringIO]:
    logger = _configure_logger("INFO")
    buffer = StringIO()
    handler = logging.StreamHandler(buffer)
    logger.addHandler(handler)
    try:
        yield buffer
    finally:
        logger.removeHandler(handler)


def test_root_and_health_probes() -> None:
    with _make_client() as client:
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
    with _make_client(readiness_fail=True) as client:
        ready = client.get("/readyz")
        assert ready.status_code == 503
        assert ready.json() == {"status": "not_ready"}


def test_task_crud_lifecycle_and_validation() -> None:
    with _make_client() as client:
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
    with _make_client() as client:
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

    with _capture_pulsetask_logs() as buffer, TestClient(app, raise_server_exceptions=False) as c:
        resp = c.get("/boom")
        assert resp.status_code == 500
        data = resp.json()
        assert data["error"] == "Internal server error"
        assert "request_id" in data
        assert resp.headers.get("X-Request-ID") == data["request_id"]

        metrics_body = c.get("/metrics").text
        assert (
            'http_requests_total{method="GET",path="/boom",status_code="500"} 1.0' in metrics_body
        )

    records = [json.loads(line) for line in buffer.getvalue().strip().splitlines()]
    assert len(records) == 1
    boom_log = records[0]
    assert boom_log["level"] == "ERROR"
    assert boom_log["path"] == "/boom"
    assert boom_log["status_code"] == 500
    assert boom_log["request_id"] == data["request_id"]
    assert boom_log["error"] == "RuntimeError: unexpected boom"
    assert "Traceback (most recent call last):" in boom_log["traceback"]
    assert "RuntimeError: unexpected boom" in boom_log["traceback"]


def test_request_id_propagation_sanitization_and_log_suppression() -> None:
    logger = _configure_logger("INVALID_LEVEL")
    assert logger.level == logging.INFO
    handler_count = len(logger.handlers)
    assert _configure_logger("DEBUG") is logger
    assert len(logger.handlers) == handler_count

    with _capture_pulsetask_logs() as buffer, _make_client() as client:
        generated = client.get("/healthz")
        gen_id = generated.headers.get("X-Request-ID")
        assert gen_id is not None
        assert str(UUID(gen_id)) == gen_id

        propagated = client.get("/healthz", headers={"X-Request-ID": "trace_req.42:ok-1"})
        assert propagated.headers.get("X-Request-ID") == "trace_req.42:ok-1"

        bad_chars = client.get("/healthz", headers={"X-Request-ID": "bad id/with spaces"})
        bad_chars_id = bad_chars.headers.get("X-Request-ID")
        assert bad_chars_id is not None
        assert bad_chars_id != "bad id/with spaces"
        assert str(UUID(bad_chars_id)) == bad_chars_id

        oversized = client.get("/healthz", headers={"X-Request-ID": "x" * 129})
        oversized_id = oversized.headers.get("X-Request-ID")
        assert oversized_id is not None
        assert oversized_id != "x" * 129
        assert str(UUID(oversized_id)) == oversized_id

        scrape = client.get("/metrics")
        assert scrape.status_code == 200
        assert scrape.headers.get("X-Request-ID")

        wrong_method = client.post("/metrics")
        assert wrong_method.status_code == 405

        _log_json(logger, "WARNING", {"event": "manual-check"})

    logger.setLevel(logging.INFO)

    for crlf_value in ("bad\r\nid", "trailing\n", "tab\tid", ""):
        raw_req = Request(
            {
                "type": "http",
                "method": "GET",
                "path": "/healthz",
                "headers": [(b"x-request-id", crlf_value.encode("latin-1"))],
            }
        )
        resolved = _resolve_request_id(raw_req)
        assert resolved != crlf_value
        assert str(UUID(resolved)) == resolved

    records = [json.loads(line) for line in buffer.getvalue().strip().splitlines()]
    assert len(records) == 6
    first_req, second_req = records[0], records[1]
    assert first_req["request_id"] == gen_id
    assert first_req["path"] == "/healthz"
    assert first_req["status_code"] == 200
    assert first_req["level"] == "INFO"
    assert first_req["service"] == "pulsetask"
    assert first_req["duration_ms"] >= 0
    assert second_req["request_id"] == "trace_req.42:ok-1"

    metrics_logs = [record for record in records if record.get("path") == "/metrics"]
    assert len(metrics_logs) == 1
    assert metrics_logs[0]["method"] == "POST"
    assert metrics_logs[0]["status_code"] == 405
    assert records[-1] == {"event": "manual-check"}


def test_missing_tasks_route_template_metrics_and_gauge_sync() -> None:
    with _capture_pulsetask_logs() as buffer, _make_client() as client:
        first = client.post("/tasks", json={"title": "First task"}).json()
        second = client.post("/tasks", json={"title": "Second task"}).json()

        assert client.patch(f"/tasks/{first['id']}", json={"completed": True}).status_code == 200
        assert client.delete(f"/tasks/{second['id']}").status_code == 204

        assert client.patch("/tasks/nonexistent-id", json={"completed": True}).status_code == 404
        assert client.delete("/tasks/nonexistent-id").status_code == 404
        assert client.get("/unknown-route").status_code == 404

        metrics_resp = client.get("/metrics")
        assert "text/plain" in metrics_resp.headers["content-type"]
        body = metrics_resp.text
        assert 'pulsetask_tasks_total{status="open"} 0.0' in body
        assert 'pulsetask_tasks_total{status="completed"} 1.0' in body
        assert "pulsetask_tasks_created_total 2.0" in body
        assert (
            'http_requests_total{method="PATCH",path="/tasks/{task_id}",status_code="404"} 1.0'
            in body
        )
        assert (
            'http_requests_total{method="DELETE",path="/tasks/{task_id}",status_code="404"} 1.0'
            in body
        )
        assert (
            'http_requests_total{method="GET",path="__unmatched__",status_code="404"} 1.0' in body
        )
        assert first["id"] not in body
        assert "nonexistent-id" not in body
        assert "/unknown-route" not in body

    records = [json.loads(line) for line in buffer.getvalue().strip().splitlines()]
    assert any(
        record.get("path") == "/unknown-route" and record.get("status_code") == 404
        for record in records
    )


def test_simulation_defaults_and_boundary_validation() -> None:
    with _make_client() as client:
        default_err = client.post("/simulate/error")
        assert default_err.status_code == 500
        assert default_err.json() == {"error": "Simulated server error", "status_code": 500}

        assert client.post("/simulate/error?status_code=600").status_code == 422

        zero_lat = client.get("/simulate/latency?seconds=0")
        assert zero_lat.status_code == 200
        assert zero_lat.json() == {"delayed_seconds": 0.0}

        assert client.get("/simulate/latency?seconds=-0.1").status_code == 422

        body = client.get("/metrics").text
        assert 'pulsetask_simulated_errors_total{status_code="500"} 1.0' in body


def test_concurrent_task_mutations_preserve_consistent_gauges() -> None:
    app = create_app(Settings(app_env="test", app_version="1.0.0-test", log_level="INFO"))

    def worker(worker_idx: int) -> None:
        with TestClient(app, raise_server_exceptions=False) as worker_client:
            for item_idx in range(4):
                created = worker_client.post(
                    "/tasks",
                    json={"title": f"task-{worker_idx}-{item_idx}", "completed": False},
                )
                assert created.status_code == 201
                task_id = created.json()["id"]
                if item_idx == 0:
                    updated = worker_client.patch(f"/tasks/{task_id}", json={"completed": True})
                    assert updated.status_code == 200
                elif item_idx == 1:
                    deleted = worker_client.delete(f"/tasks/{task_id}")
                    assert deleted.status_code == 204
                elif item_idx == 2:
                    updated = worker_client.patch(f"/tasks/{task_id}", json={"completed": True})
                    assert updated.status_code == 200
                    deleted = worker_client.delete(f"/tasks/{task_id}")
                    assert deleted.status_code == 204

    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(worker, idx) for idx in range(4)]
        for future in futures:
            future.result()

    with TestClient(app, raise_server_exceptions=False) as verify_client:
        tasks = verify_client.get("/tasks").json()
        assert len(tasks) == 8
        completed = sum(1 for task in tasks if task["completed"])
        open_count = len(tasks) - completed
        assert (open_count, completed) == (4, 4)
        body = verify_client.get("/metrics").text
        assert 'pulsetask_tasks_total{status="open"} 4.0' in body
        assert 'pulsetask_tasks_total{status="completed"} 4.0' in body
        assert "pulsetask_tasks_created_total 16.0" in body


def test_outer_middleware_exception_triggers_unhandled_exception_handler() -> None:
    app = create_app(Settings(app_env="test", app_version="1.0.0", log_level="INFO"))

    class FailingOuterMiddleware:
        def __init__(self, asgi_app: ASGIApp) -> None:
            self.asgi_app = asgi_app

        async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
            if scope["type"] == "http" and scope["path"] == "/outer-boom":
                raise RuntimeError("outer failure")
            await self.asgi_app(scope, receive, send)

    app.add_middleware(FailingOuterMiddleware)

    with _capture_pulsetask_logs() as buffer, TestClient(app, raise_server_exceptions=False) as c:
        resp = c.get("/outer-boom", headers={"X-Request-ID": "outer-req-1"})
        assert resp.status_code == 500
        assert resp.json() == {"error": "Internal server error", "request_id": "outer-req-1"}
        assert resp.headers.get("X-Request-ID") == "outer-req-1"

        metrics_body = c.get("/metrics").text
        assert (
            'http_requests_total{method="GET",path="__unmatched__",status_code="500"} 1.0'
            in metrics_body
        )

    records = [json.loads(line) for line in buffer.getvalue().strip().splitlines()]
    assert len(records) == 1
    outer_log = records[0]
    assert outer_log["level"] == "ERROR"
    assert outer_log["path"] == "/outer-boom"
    assert outer_log["status_code"] == 500
    assert outer_log["request_id"] == "outer-req-1"
    assert outer_log["error"] == "RuntimeError: outer failure"
    assert "Traceback (most recent call last):" in outer_log["traceback"]
    assert "RuntimeError: outer failure" in outer_log["traceback"]
