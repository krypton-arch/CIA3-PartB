from __future__ import annotations

from datetime import UTC, datetime
from threading import Lock
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


def _clean_non_blank_title(value: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("title must not be blank")
    return cleaned


class TaskCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=500)
    completed: bool = False

    @field_validator("title")
    @classmethod
    def title_must_not_be_blank(cls, value: str) -> str:
        return _clean_non_blank_title(value)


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
        return _clean_non_blank_title(value)


class Task(BaseModel):
    model_config = ConfigDict(frozen=True)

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
