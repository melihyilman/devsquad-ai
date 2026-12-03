"""Structured correlation logging using structlog with automatic secret scrubbing."""

from __future__ import annotations

import logging
import sys
from typing import Any

import structlog

from app.config import Settings
from app.observability.redaction import SecretRedactor


def configure_logging(settings: Settings) -> SecretRedactor:
    """Configure structlog and stdlib logging with secret redaction."""
    redactor = SecretRedactor(settings.collect_secret_values())

    def _redact_event_dict(_: Any, __: str, event_dict: dict[str, Any]) -> dict[str, Any]:
        return redactor.redact_obj(event_dict)

    shared_processors: list[Any] = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        _redact_event_dict,
    ]

    renderer: Any = (
        structlog.processors.JSONRenderer()
        if settings.log_json
        else structlog.dev.ConsoleRenderer(colors=False)
    )

    structlog.configure(
        processors=[
            *shared_processors,
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            renderer,
        ],
        wrapper_class=structlog.make_filtering_bound_logger(
            getattr(logging, settings.log_level.upper(), logging.INFO)
        ),
        context_class=dict,
        logger_factory=structlog.PrintLoggerFactory(file=sys.stdout),
        cache_logger_on_first_use=True,
    )
    return redactor


def get_logger(name: str = "devsquad", **initial_values: Any) -> Any:
    """Return a structured logger bound with optional correlation context."""
    return structlog.get_logger(name, **initial_values)
