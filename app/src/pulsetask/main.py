from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import traceback
from collections.abc import Awaitable, Callable, Mapping
from datetime import UTC, datetime
from threading import Lock
from typing import Annotated, Any
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from pulsetask.config import Settings
from pulsetask.metrics import MetricsStore
from pulsetask.store import Task, TaskCreate, TaskStore, TaskUpdate

_REQUEST_ID_PATTERN = re.compile(r"[A-Za-z0-9._:-]{1,128}")


def _resolve_log_level(level: int | str) -> int:
    if isinstance(level, int) and not isinstance(level, bool):
        return level
    return logging.getLevelNamesMapping().get(str(level).strip().upper(), logging.INFO)


def _configure_logger(level: str) -> logging.Logger:
    logger = logging.getLogger("pulsetask")
    logger.setLevel(_resolve_log_level(level))
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(message)s"))
        logger.addHandler(handler)
    logger.propagate = False
    return logger


def _log_json(logger: logging.Logger, level: int | str, payload: Mapping[str, Any]) -> None:
    logger.log(_resolve_log_level(level), json.dumps(payload, default=str))


def _resolve_request_id(request: Request) -> str:
    state_id = getattr(request.state, "request_id", None)
    if isinstance(state_id, str) and state_id:
        return state_id
    header_id = request.headers.get("X-Request-ID") or ""
    if _REQUEST_ID_PATTERN.fullmatch(header_id):
        return header_id
    return str(uuid4())


def _resolve_paths(request: Request) -> tuple[str, str]:
    """Return bounded (metric_path, log_path) for Prometheus labels and JSON logs."""
    route = request.scope.get("route")
    route_path = getattr(route, "path", None)
    if isinstance(route_path, str) and route_path:
        return route_path, route_path
    return "__unmatched__", request.url.path


def _emit_request_log(
    *,
    logger: logging.Logger,
    cfg: Settings,
    request: Request,
    request_id: str,
    path: str,
    status_code: int,
    duration_s: float,
    error: str | None = None,
    stack_trace: str | None = None,
) -> None:
    log_level = logging.ERROR if status_code >= 500 else logging.INFO
    payload: dict[str, Any] = {
        "timestamp": datetime.now(UTC).isoformat(),
        "level": logging.getLevelName(log_level),
        "service": "pulsetask",
        "environment": cfg.app_env,
        "version": cfg.app_version,
        "request_id": request_id,
        "method": request.method,
        "path": path,
        "status_code": status_code,
        "duration_ms": round(max(duration_s, 0.0) * 1000, 3),
    }
    if error is not None:
        payload["error"] = error
    if stack_trace is not None:
        payload["traceback"] = stack_trace
    _log_json(logger, log_level, payload)


def _server_error_response(request_id: str) -> JSONResponse:
    return JSONResponse(
        status_code=500,
        content={"error": "Internal server error", "request_id": request_id},
        headers={"X-Request-ID": request_id},
    )


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure a PulseTask FastAPI application instance."""
    cfg = settings if settings is not None else Settings.from_env()
    logger = _configure_logger(cfg.log_level)
    store = TaskStore()
    metrics = MetricsStore(version=cfg.app_version, environment=cfg.app_env)
    # Coordinate TaskStore mutations with gauge synchronization so concurrent
    # writers cannot publish out-of-order task counts.
    mutation_lock = Lock()

    app = FastAPI(title="PulseTask", version=cfg.app_version)
    app.state.settings = cfg
    app.state.store = store
    app.state.metrics = metrics

    @app.middleware("http")
    async def observability_middleware(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        request_id = _resolve_request_id(request)
        request.state.request_id = request_id
        start = time.perf_counter()
        error_detail: str | None = None
        stack_trace: str | None = None

        try:
            response = await call_next(request)
        except Exception as exc:
            error_detail = f"{type(exc).__name__}: {exc}"
            stack_trace = traceback.format_exc()
            response = _server_error_response(request_id)
        else:
            response.headers["X-Request-ID"] = request_id

        duration_s = max(time.perf_counter() - start, 0.0)
        metric_path, log_path = _resolve_paths(request)
        if metric_path != "/metrics":
            metrics.record_request(request.method, metric_path, response.status_code, duration_s)
        request.state.metrics_recorded = True

        is_routine_metrics_scrape = (
            request.method == "GET"
            and metric_path == "/metrics"
            and response.status_code < 400
            and error_detail is None
        )
        if not is_routine_metrics_scrape:
            _emit_request_log(
                logger=logger,
                cfg=cfg,
                request=request,
                request_id=request_id,
                path=log_path,
                status_code=response.status_code,
                duration_s=duration_s,
                error=error_detail,
                stack_trace=stack_trace,
            )
        return response

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        request_id = _resolve_request_id(request)
        metric_path, log_path = _resolve_paths(request)
        if not getattr(request.state, "metrics_recorded", False) and metric_path != "/metrics":
            metrics.record_request(request.method, metric_path, 500, 0.0)
            request.state.metrics_recorded = True
        _emit_request_log(
            logger=logger,
            cfg=cfg,
            request=request,
            request_id=request_id,
            path=log_path,
            status_code=500,
            duration_s=0.0,
            error=f"{type(exc).__name__}: {exc}",
            stack_trace=traceback.format_exc(),
        )
        return _server_error_response(request_id)

    @app.get("/", tags=["meta"])
    def root() -> dict[str, str]:
        return {
            "service": "pulsetask",
            "version": cfg.app_version,
            "environment": cfg.app_env,
        }

    @app.get("/healthz", tags=["probes"])
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz", tags=["probes"])
    def readyz() -> JSONResponse:
        if cfg.readiness_fail:
            return JSONResponse(status_code=503, content={"status": "not_ready"})
        return JSONResponse(status_code=200, content={"status": "ready"})

    @app.get("/tasks", response_model=list[Task], tags=["tasks"])
    def list_tasks() -> list[Task]:
        return store.list_all()

    @app.post("/tasks", response_model=Task, status_code=201, tags=["tasks"])
    def create_task(payload: TaskCreate) -> Task:
        with mutation_lock:
            task = store.create(payload)
            metrics.record_task_created()
            metrics.sync_task_counts(*store.counts())
            return task

    @app.get("/tasks/{task_id}", response_model=Task, tags=["tasks"])
    def get_task(task_id: str) -> Task:
        task = store.get(task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="Task not found")
        return task

    @app.patch("/tasks/{task_id}", response_model=Task, tags=["tasks"])
    def update_task(task_id: str, payload: TaskUpdate) -> Task:
        with mutation_lock:
            task = store.update(task_id, payload)
            if task is None:
                raise HTTPException(status_code=404, detail="Task not found")
            metrics.sync_task_counts(*store.counts())
            return task

    @app.delete("/tasks/{task_id}", status_code=204, tags=["tasks"])
    def delete_task(task_id: str) -> Response:
        with mutation_lock:
            if not store.delete(task_id):
                raise HTTPException(status_code=404, detail="Task not found")
            metrics.sync_task_counts(*store.counts())
            return Response(status_code=204)

    @app.post("/simulate/error", tags=["simulation"])
    def simulate_error(
        status_code: Annotated[int, Query(ge=500, le=599)] = 500,
    ) -> JSONResponse:
        metrics.record_simulated_error(status_code)
        return JSONResponse(
            status_code=status_code,
            content={"error": "Simulated server error", "status_code": status_code},
        )

    @app.get("/simulate/latency", tags=["simulation"])
    async def simulate_latency(
        seconds: Annotated[float, Query(ge=0.0, le=5.0)] = 0.6,
    ) -> dict[str, float]:
        await asyncio.sleep(seconds)
        return {"delayed_seconds": seconds}

    @app.get("/metrics", tags=["observability"])
    def metrics_endpoint() -> Response:
        return Response(
            content=generate_latest(metrics.registry),
            media_type=CONTENT_TYPE_LATEST,
        )

    return app


app = create_app()
