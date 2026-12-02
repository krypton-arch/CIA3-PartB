from __future__ import annotations

import os
from dataclasses import dataclass


def _parse_bool(raw: str | None, default: bool = False) -> bool:
    if raw is None or not raw.strip():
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
        defaults = cls()
        return cls(
            app_env=(os.getenv("APP_ENV") or "").strip() or defaults.app_env,
            app_version=(os.getenv("APP_VERSION") or "").strip() or defaults.app_version,
            log_level=((os.getenv("LOG_LEVEL") or "").strip() or defaults.log_level).upper(),
            readiness_fail=_parse_bool(
                os.getenv("READINESS_FAIL"),
                default=defaults.readiness_fail,
            ),
        )
