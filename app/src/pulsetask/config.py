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
