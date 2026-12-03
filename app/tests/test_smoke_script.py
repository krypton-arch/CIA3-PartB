from __future__ import annotations

import base64
import http.client
import importlib.util
import json
import sys
import urllib.error
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from typing import Any

import pytest


def _load_smoke_module() -> Any:
    cached = sys.modules.get("smoke_test")
    if cached is not None:
        return cached
    script_path = Path(__file__).resolve().parents[2] / "scripts" / "smoke_test.py"
    spec = importlib.util.spec_from_file_location("smoke_test", script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["smoke_test"] = module
    spec.loader.exec_module(module)
    return module


def _install_fake_clock(monkeypatch: pytest.MonkeyPatch, smoke: Any) -> None:
    now = [0.0]

    def fake_monotonic() -> float:
        return now[0]

    def fake_sleep(seconds: float) -> None:
        now[0] += seconds

    monkeypatch.setattr(smoke.time, "monotonic", fake_monotonic)
    monkeypatch.setattr(smoke.time, "sleep", fake_sleep)


@contextmanager
def _mock_server(handler_cls: type[BaseHTTPRequestHandler]) -> Iterator[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()


def _make_handler(
    *,
    readyz_status: int = 200,
    fail_targets_attempts: int = 0,
    targets_always_down: bool = False,
    fail_datasources_attempts: int = 0,
    fail_dashboard_attempts: int = 0,
    datasource_uid: str = "prometheus",
    omit_rule: str | None = None,
    auth_error_code: int = 401,
    counts: dict[str, int] | None = None,
) -> type[BaseHTTPRequestHandler]:
    tasks: dict[str, dict[str, Any]] = {}
    call_counts = counts if counts is not None else {}
    expected_auth = "Basic " + base64.b64encode(b"admin:admin").decode("ascii")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send(
            self,
            code: int,
            body: object,
            content_type: str = "application/json",
        ) -> None:
            payload = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.end_headers()
            self.wfile.write(payload)

        def _is_authorized(self) -> bool:
            return self.headers.get("Authorization") == expected_auth

        def do_GET(self) -> None:
            if self.path in {"/healthz", "/api/health"}:
                self._send(200, {"status": "ok"})
            elif self.path == "/readyz":
                status_label = "ready" if readyz_status == 200 else "not_ready"
                self._send(readyz_status, {"status": status_label})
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
                call_counts["targets"] = call_counts.get("targets", 0) + 1
                is_down = targets_always_down or call_counts["targets"] <= fail_targets_attempts
                health = "down" if is_down else "up"
                targets = [{"labels": {"job": "pulsetask-pods"}, "health": health}]
                self._send(200, {"status": "success", "data": {"activeTargets": targets}})
            elif self.path == "/api/v1/rules":
                all_rules = ["PulseTaskDown", "PulseTaskHighErrorRate", "PulseTaskHighLatencyP95"]
                rules = [{"name": name} for name in all_rules if name != omit_rule]
                self._send(200, {"status": "success", "data": {"groups": [{"rules": rules}]}})
            elif self.path == "/api/datasources":
                call_counts["datasources"] = call_counts.get("datasources", 0) + 1
                if not self._is_authorized():
                    self._send(auth_error_code, {"message": "Unauthorized"})
                    return
                if call_counts["datasources"] <= fail_datasources_attempts:
                    self._send(200, [])
                    return
                self._send(200, [{"uid": datasource_uid, "type": "prometheus"}])
            elif self.path == "/api/dashboards/uid/pulsetask-observability":
                call_counts["dashboard"] = call_counts.get("dashboard", 0) + 1
                if not self._is_authorized():
                    self._send(auth_error_code, {"message": "Unauthorized"})
                    return
                if call_counts["dashboard"] <= fail_dashboard_attempts:
                    self._send(404, {"message": "Dashboard not found"})
                    return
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
            if tid not in tasks:
                self._send(404, {"detail": "Not found"})
                return
            tasks[tid]["completed"] = True
            self._send(200, tasks[tid])

        def do_DELETE(self) -> None:
            tid = self.path.split("/")[-1]
            tasks.pop(tid, None)
            self.send_response(204)
            self.end_headers()

    return Handler


def test_smoke_script_succeeds_against_mock_services() -> None:
    smoke = _load_smoke_module()
    with _mock_server(_make_handler()) as base:
        smoke.run_smoke_suite(app_url=base, prom_url=base, grafana_url=base, timeout_s=5)


def test_smoke_script_retries_transient_readiness_and_provisioning(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    smoke = _load_smoke_module()
    _install_fake_clock(monkeypatch, smoke)
    counts: dict[str, int] = {}

    with _mock_server(
        _make_handler(
            fail_targets_attempts=1,
            fail_datasources_attempts=1,
            fail_dashboard_attempts=1,
            counts=counts,
        )
    ) as base:
        smoke.verify_prometheus(base, timeout_s=5)
        smoke.verify_grafana(base, timeout_s=5)

    assert counts["targets"] == 2
    assert counts["datasources"] == 2
    assert counts["dashboard"] == 2


def test_smoke_script_retries_url_errors_and_remote_disconnected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    smoke = _load_smoke_module()
    _install_fake_clock(monkeypatch, smoke)
    attempts = {"wait": 0, "prom": 0, "graf_ds": 0, "graf_dash": 0}
    expected_auth = "Basic " + base64.b64encode(b"admin:admin").decode("ascii")

    def fake_request(
        url: str,
        method: str = "GET",
        payload: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, str]:
        if url.endswith("/healthz"):
            attempts["wait"] += 1
            if attempts["wait"] == 1:
                raise urllib.error.URLError("connection refused")
            return 200, '{"status": "ok"}'
        if url.endswith("/api/health"):
            return 200, '{"status": "ok"}'
        if url.endswith("/api/v1/targets"):
            attempts["prom"] += 1
            if attempts["prom"] == 1:
                raise http.client.RemoteDisconnected("port-forward closed")
            data = {
                "status": "success",
                "data": {"activeTargets": [{"labels": {"job": "pulsetask-pods"}, "health": "up"}]},
            }
            return 200, json.dumps(data)
        if url.endswith("/api/v1/rules"):
            rules = [{"name": name} for name in smoke.EXPECTED_ALERT_RULES]
            return 200, json.dumps({"status": "success", "data": {"groups": [{"rules": rules}]}})
        if url.endswith("/api/datasources"):
            assert headers is not None and headers.get("Authorization") == expected_auth
            attempts["graf_ds"] += 1
            if attempts["graf_ds"] == 1:
                raise http.client.RemoteDisconnected("transient reset")
            return 200, json.dumps([{"uid": "prometheus"}])
        if url.endswith("/api/dashboards/uid/pulsetask-observability"):
            assert headers is not None and headers.get("Authorization") == expected_auth
            attempts["graf_dash"] += 1
            if attempts["graf_dash"] == 1:
                raise http.client.RemoteDisconnected("transient reset")
            return 200, '{"dashboard": {"uid": "pulsetask-observability"}}'
        raise AssertionError(f"Unexpected URL: {url}")

    monkeypatch.setattr(smoke, "_http_request", fake_request)
    smoke._wait_ready("http://127.0.0.1:18000/healthz", timeout_s=5)
    smoke.verify_prometheus("http://127.0.0.1:19090", timeout_s=5)
    smoke.verify_grafana("http://127.0.0.1:13000", timeout_s=5)

    assert attempts == {"wait": 2, "prom": 2, "graf_ds": 2, "graf_dash": 2}


def test_verify_app_fails_when_readyz_returns_503() -> None:
    smoke = _load_smoke_module()
    with (
        _mock_server(_make_handler(readyz_status=503)) as base,
        pytest.raises(AssertionError, match=r"Expected 200 on /readyz, got 503"),
    ):
        smoke.verify_app(base, timeout_s=5)


def test_verify_prometheus_fails_when_alert_rule_missing() -> None:
    smoke = _load_smoke_module()
    with (
        _mock_server(_make_handler(omit_rule="PulseTaskHighLatencyP95")) as base,
        pytest.raises(AssertionError, match=r"PulseTaskHighLatencyP95"),
    ):
        smoke.verify_prometheus(base, timeout_s=5)


def test_verify_prometheus_times_out_with_diagnostic_details(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    smoke = _load_smoke_module()
    _install_fake_clock(monkeypatch, smoke)
    with (
        _mock_server(_make_handler(targets_always_down=True)) as base,
        pytest.raises(AssertionError, match=r"last status=200, target_count=1"),
    ):
        smoke.verify_prometheus(base, timeout_s=4)


@pytest.mark.parametrize("status_code", [401, 403])
def test_verify_grafana_fails_fast_on_auth_error(
    monkeypatch: pytest.MonkeyPatch,
    status_code: int,
) -> None:
    smoke = _load_smoke_module()
    _install_fake_clock(monkeypatch, smoke)
    counts: dict[str, int] = {}
    with (
        _mock_server(_make_handler(auth_error_code=status_code, counts=counts)) as base,
        pytest.raises(AssertionError, match=rf"HTTP {status_code}"),
    ):
        smoke.verify_grafana(base, username="admin", password="wrong", timeout_s=5)

    assert counts["datasources"] == 1


def test_verify_grafana_fails_when_datasource_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    smoke = _load_smoke_module()
    _install_fake_clock(monkeypatch, smoke)
    with (
        _mock_server(_make_handler(datasource_uid="other")) as base,
        pytest.raises(AssertionError, match=r"Grafana Prometheus datasource.*not provisioned"),
    ):
        smoke.verify_grafana(base, timeout_s=2)


def test_main_parses_cli_args_and_validates_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    smoke = _load_smoke_module()
    captured: dict[str, Any] = {}

    def fake_run(app_url: str, prom_url: str, grafana_url: str, timeout_s: int = 60) -> None:
        captured["app_url"] = app_url
        captured["prom_url"] = prom_url
        captured["grafana_url"] = grafana_url
        captured["timeout_s"] = timeout_s

    monkeypatch.setattr(smoke, "run_smoke_suite", fake_run)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "smoke_test.py",
            "--app-url",
            "http://127.0.0.1:28000",
            "--prom-url",
            "http://127.0.0.1:29090",
            "--grafana-url",
            "http://127.0.0.1:23000",
            "--timeout",
            "75",
        ],
    )
    smoke.main()
    assert captured == {
        "app_url": "http://127.0.0.1:28000",
        "prom_url": "http://127.0.0.1:29090",
        "grafana_url": "http://127.0.0.1:23000",
        "timeout_s": 75,
    }

    for invalid_timeout in ("0", "-5"):
        monkeypatch.setattr(sys, "argv", ["smoke_test.py", "--timeout", invalid_timeout])
        with pytest.raises(SystemExit):
            smoke.main()


def test_run_smoke_suite_forwards_timeouts(monkeypatch: pytest.MonkeyPatch) -> None:
    smoke = _load_smoke_module()
    timeouts: dict[str, int] = {}

    def fake_app(app_url: str, timeout_s: int = 15) -> None:
        timeouts["app"] = timeout_s

    def fake_prom(prom_url: str, timeout_s: int = 60) -> None:
        timeouts["prom"] = timeout_s

    def fake_graf(
        grafana_url: str,
        username: str = "admin",
        password: str = "admin",
        timeout_s: int = 15,
    ) -> None:
        timeouts["grafana"] = timeout_s

    monkeypatch.setattr(smoke, "verify_app", fake_app)
    monkeypatch.setattr(smoke, "verify_prometheus", fake_prom)
    monkeypatch.setattr(smoke, "verify_grafana", fake_graf)

    smoke.run_smoke_suite("http://app", "http://prom", "http://grafana", timeout_s=90)
    assert timeouts == {"app": 30, "prom": 90, "grafana": 90}
