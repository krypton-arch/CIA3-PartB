"""Shared end-to-end smoke verification suite for PulseTask, Prometheus, and Grafana."""

from __future__ import annotations

import argparse
import base64
import http.client
import json
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any

EXPECTED_ALERT_RULES = {
    "PulseTaskDown",
    "PulseTaskHighErrorRate",
    "PulseTaskHighLatencyP95",
}


def _http_request(
    url: str,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, str]:
    """Perform an HTTP request using stdlib urllib and return (status_code, body)."""
    req_headers = dict(headers or {})
    data = None
    if payload is not None:
        data = json.dumps(payload).encode()
        req_headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, resp.read().decode("utf-8")
    except urllib.error.HTTPError as err:
        with err:
            return err.code, err.read().decode("utf-8")


def _wait_ready(url: str, timeout_s: int = 15) -> None:
    """Poll an endpoint until it returns HTTP 200 or the timeout expires."""
    deadline = time.monotonic() + timeout_s
    last_status: int | None = None
    last_error: Exception | None = None
    while True:
        try:
            code, _ = _http_request(url)
            last_status = code
            if code == 200:
                return
        except (urllib.error.URLError, http.client.HTTPException, OSError) as err:
            last_error = err
        if time.monotonic() >= deadline:
            break
        time.sleep(0.5)
    raise AssertionError(
        f"Service at {url} not ready within {timeout_s}s "
        f"(last status={last_status}, error={last_error})"
    )


def verify_app(app_url: str, timeout_s: int = 15) -> None:
    """Verify PulseTask probes, task CRUD lifecycle, and Prometheus /metrics."""
    base = app_url.rstrip("/")
    _wait_ready(f"{base}/healthz", timeout_s=timeout_s)
    for probe in ("/healthz", "/readyz"):
        code, _ = _http_request(f"{base}{probe}")
        if code != 200:
            raise AssertionError(f"Expected 200 on {probe}, got {code}")

    code, body = _http_request(
        f"{base}/tasks",
        method="POST",
        payload={"title": "Smoke test task"},
    )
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


def _is_pulsetask_target_up(target: dict[str, Any]) -> bool:
    """Return True when a Prometheus active target belongs to pulsetask-pods and is up."""
    labels = target.get("labels", {})
    return labels.get("job") == "pulsetask-pods" and target.get("health") == "up"


def verify_prometheus(prom_url: str, timeout_s: int = 60) -> None:
    """Poll Prometheus until pulsetask-pods is up and all alert rules are loaded."""
    base = prom_url.rstrip("/")
    deadline = time.monotonic() + timeout_s
    target_up = False
    last_status: int | None = None
    last_target_count: int | None = None
    last_error: Exception | None = None
    while True:
        try:
            code, body = _http_request(f"{base}/api/v1/targets")
            last_status = code
            if code == 200:
                targets = json.loads(body).get("data", {}).get("activeTargets", [])
                last_target_count = len(targets)
                if any(_is_pulsetask_target_up(target) for target in targets):
                    target_up = True
                    break
        except (urllib.error.URLError, http.client.HTTPException, OSError) as err:
            # Port-forwards and Prometheus API startup may fail transiently before ready.
            last_error = err
        if time.monotonic() >= deadline:
            break
        time.sleep(2)
    if not target_up:
        raise AssertionError(
            f"Timed out waiting for pulsetask-pods target to become 'up' within {timeout_s}s "
            f"(last status={last_status}, target_count={last_target_count}, error={last_error})"
        )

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


def _poll_grafana_endpoint(
    url: str,
    headers: dict[str, str],
    timeout_s: int,
    predicate: Callable[[int, str], bool],
    failure_label: str,
) -> None:
    """Poll a Grafana API endpoint until predicate passes, failing fast on auth errors."""
    deadline = time.monotonic() + timeout_s
    last_status: int | None = None
    last_error: Exception | None = None
    while True:
        try:
            code, body = _http_request(url, headers=headers)
            last_status = code
            if code in {401, 403}:
                raise AssertionError(f"Grafana authentication failed with HTTP {code}")
            if predicate(code, body):
                return
        except (urllib.error.URLError, http.client.HTTPException, OSError) as err:
            last_error = err
        if time.monotonic() >= deadline:
            break
        time.sleep(0.5)

    raise AssertionError(
        f"{failure_label} within {timeout_s}s (last status={last_status}, error={last_error})"
    )


def _has_prometheus_datasource(code: int, body: str) -> bool:
    """Return True when Grafana /api/datasources includes the prometheus datasource."""
    if code != 200:
        return False
    datasources = json.loads(body)
    return isinstance(datasources, list) and any(
        ds.get("uid") == "prometheus" for ds in datasources
    )


def verify_grafana(
    grafana_url: str,
    username: str = "admin",
    password: str = "admin",
    timeout_s: int = 15,
) -> None:
    """Verify Grafana health, Prometheus datasource, and provisioned dashboard."""
    base = grafana_url.rstrip("/")
    _wait_ready(f"{base}/api/health", timeout_s=timeout_s)
    token = base64.b64encode(f"{username}:{password}".encode()).decode("ascii")
    headers = {"Authorization": f"Basic {token}"}

    # Datasource and file-based dashboard provisioning can lag slightly after /api/health.
    _poll_grafana_endpoint(
        url=f"{base}/api/datasources",
        headers=headers,
        timeout_s=timeout_s,
        predicate=_has_prometheus_datasource,
        failure_label="Grafana Prometheus datasource ('prometheus') not provisioned",
    )
    _poll_grafana_endpoint(
        url=f"{base}/api/dashboards/uid/pulsetask-observability",
        headers=headers,
        timeout_s=timeout_s,
        predicate=lambda code, body: code == 200 and "pulsetask-observability" in body,
        failure_label="Grafana dashboard 'pulsetask-observability' not provisioned",
    )


def run_smoke_suite(
    app_url: str,
    prom_url: str,
    grafana_url: str,
    timeout_s: int = 60,
) -> None:
    """Run all end-to-end smoke checks across PulseTask, Prometheus, and Grafana."""
    verify_app(app_url, timeout_s=min(timeout_s, 30))
    print("[OK] PulseTask API CRUD, probes, and /metrics verified")
    verify_prometheus(prom_url, timeout_s=timeout_s)
    print("[OK] Prometheus active targets and alert rules verified")
    verify_grafana(grafana_url, timeout_s=timeout_s)
    print("[OK] Grafana health, Prometheus datasource, and dashboard verified")


def main() -> None:
    """Parse CLI arguments and run the PulseTask E2E smoke suite."""
    parser = argparse.ArgumentParser(
        description="Verify PulseTask E2E K8s + Monitoring stack",
    )
    parser.add_argument("--app-url", default="http://127.0.0.1:18000")
    parser.add_argument("--prom-url", default="http://127.0.0.1:19090")
    parser.add_argument("--grafana-url", default="http://127.0.0.1:13000")
    parser.add_argument("--timeout", type=int, default=60)
    args = parser.parse_args()
    if args.timeout <= 0:
        parser.error("--timeout must be positive")
    run_smoke_suite(
        app_url=args.app_url,
        prom_url=args.prom_url,
        grafana_url=args.grafana_url,
        timeout_s=args.timeout,
    )


if __name__ == "__main__":
    main()
