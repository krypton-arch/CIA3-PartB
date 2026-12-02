from __future__ import annotations

from threading import Lock

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram

LATENCY_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0)


class MetricsStore:
    """Encapsulates Prometheus collectors in an isolated registry."""

    def __init__(self, version: str, environment: str) -> None:
        self.registry = CollectorRegistry()
        self._sync_lock = Lock()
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
        self.http_request_duration_seconds.labels(method=method, path=path).observe(
            max(duration_s, 0.0)
        )

    def sync_task_counts(self, open_count: int, completed_count: int) -> None:
        with self._sync_lock:
            self.tasks_total.labels(status="open").set(open_count)
            self.tasks_total.labels(status="completed").set(completed_count)

    def record_task_created(self) -> None:
        self.tasks_created_total.inc()

    def record_simulated_error(self, status_code: int) -> None:
        self.simulated_errors_total.labels(status_code=str(status_code)).inc()
