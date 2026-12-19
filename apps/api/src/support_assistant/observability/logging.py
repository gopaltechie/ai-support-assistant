"""Structured logging with correlation IDs carried through contextvars."""

from __future__ import annotations

import logging
import sys

import structlog


class _LiveStdoutLogger:
    """Writes to whatever `sys.stdout` is *now*, so cached loggers survive stream replacement
    (pytest capture, process supervisors that re-open stdout)."""

    def __init__(self, *_: object) -> None:  # structlog passes the logger name
        pass

    def msg(self, message: str) -> None:
        print(message, file=sys.stdout, flush=True)  # noqa: T201

    log = debug = info = warn = warning = err = error = critical = exception = fatal = msg
    failure = msg


def configure_logging(level: str = "INFO", *, json_output: bool = False) -> None:
    shared: list[structlog.typing.Processor] = [
        structlog.contextvars.merge_contextvars,
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.StackInfoRenderer(),
    ]
    renderer: structlog.typing.Processor = (
        structlog.processors.JSONRenderer()
        if json_output
        else structlog.dev.ConsoleRenderer(colors=False)
    )
    structlog.configure(
        processors=[*shared, structlog.processors.format_exc_info, renderer],
        wrapper_class=structlog.make_filtering_bound_logger(logging.getLevelName(level)),
        logger_factory=_LiveStdoutLogger,
        cache_logger_on_first_use=True,
    )


def get_logger(name: str | None = None) -> structlog.typing.FilteringBoundLogger:
    return structlog.get_logger(name)  # type: ignore[no-any-return]
