"""Side-effect-free structured logging helpers."""

from __future__ import annotations

import logging
import os
import stat
import sys
from collections.abc import Callable, Iterator, Mapping, MutableMapping
from functools import partial
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

import structlog

from beatneat.providers.acoustid_keys import application_key_log_filter
from beatneat.security import is_sensitive_key


def uvicorn_log_config() -> dict[str, Any] | None:
    """Keep Uvicorn's console logging only when both of its streams exist.

    The windowed launcher can run the API with neither stream. Uvicorn's default
    formatter calls stdout.isatty() before the server starts and logs to stderr.
    """
    if sys.stdout is None or sys.stderr is None:
        return None
    from uvicorn.config import LOGGING_CONFIG

    return LOGGING_CONFIG


def redact_sensitive_values(
    _logger: Any,
    _method_name: str,
    event_dict: MutableMapping[str, Any],
    *,
    filter_text: Callable[[str], str] | None = None,
) -> MutableMapping[str, Any]:
    """Redact secret-looking structured values before they reach log renderers."""
    return _redact_mapping(event_dict, filter_text or application_key_log_filter("<redacted>"))


DEFAULT_LOG_MAX_BYTES = 1_048_576
DEFAULT_LOG_BACKUP_COUNT = 3
_CURRENT_LOG = "beatneat.jsonl"
_EARLIER_LOG = "mp3-cleaner.jsonl"


def _log_parts(folder: Path, name: str) -> Iterator[tuple[Path, os.stat_result]]:
    """Only the app's regular, unshared parts, newest first. Never follow a link."""
    from beatneat.file_locations import DataFolderStartupError, verify_file_location

    if folder.is_symlink() or folder.is_junction():
        return
    for index in range(DEFAULT_LOG_BACKUP_COUNT + 1):
        path = folder / (name if not index else f"{name}.{index}")
        try:
            info = path.lstat()
            if (
                stat.S_ISREG(info.st_mode)
                and info.st_nlink == 1
                and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            ):
                verify_file_location(path)
                yield path, info
        except (OSError, DataFolderStartupError):
            continue


def diagnostic_log_files(folder: Path) -> tuple[Path, ...]:
    """Find both generations for help. These paths are not a crash report."""
    return tuple(
        path for name in (_CURRENT_LOG, _EARLIER_LOG) for path, _ in _log_parts(folder, name)
    )


class _DiagnosticHandler(RotatingFileHandler):
    def doRollover(self) -> None:
        """Age one older part per successful rotation, never by calendar age."""
        super().doRollover()
        current = Path(self.baseFilename)
        if current.name != _CURRENT_LOG or self.backupCount <= 0:
            return
        from beatneat.application.filesystem_safety import remove_verified_file_by_handle

        try:
            parts = list(_log_parts(current.parent, _EARLIER_LOG))
            if not parts:
                return
            oldest, before = parts[-1]

            def unchanged(fd: int) -> bool:
                opened = os.fstat(fd)
                return (
                    os.path.samestat(before, opened)
                    and opened.st_nlink == 1
                    and opened.st_size == before.st_size
                    and opened.st_mtime_ns == before.st_mtime_ns
                )

            remove_verified_file_by_handle(oldest, unchanged)
        except OSError:
            # A busy or inaccessible file must not disable new diagnostics.
            return


def configure_logging(
    *,
    log_path: Path | None = None,
    max_bytes: int = DEFAULT_LOG_MAX_BYTES,
    backup_count: int = DEFAULT_LOG_BACKUP_COUNT,
) -> None:
    """Configure structlog processors, optionally writing rotating JSON lines to a file."""
    processors: list[Any] = [
        partial(redact_sensitive_values, filter_text=application_key_log_filter("<redacted>")),
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.add_log_level,
        structlog.processors.JSONRenderer(),
    ]
    if log_path is None:
        _clear_file_handlers()
        structlog.configure(
            processors=processors,
            cache_logger_on_first_use=False,
        )
        return

    _configure_file_handler(log_path, max_bytes=max_bytes, backup_count=backup_count)
    structlog.configure(
        processors=processors,
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=False,
    )


DIAGNOSTICS_LOGGER = "beatneat.diagnostics"


def diagnostics_active() -> bool:
    """Whether a diagnostic log file is configured (``configure_logging`` with a path)."""

    return any(
        isinstance(handler, RotatingFileHandler)
        for handler in logging.getLogger("beatneat").handlers
    )


def diagnostic_event(event: str, **fields: Any) -> None:
    """Write one redacted JSON line to the diagnostic log, when one is configured (0.7.71).

    The desktop's setting ``diagnostics_enabled`` decides whether ``configure_logging`` opens the
    log; without it this writes nothing (and never prints). Secret-looking fields are redacted
    like every other entry.
    """

    if not diagnostics_active():
        return
    structlog.get_logger(DIAGNOSTICS_LOGGER).info(event, **fields)


def _redact_mapping(
    mapping: MutableMapping[str, Any], filter_text: Callable[[str], str]
) -> MutableMapping[str, Any]:
    for key, value in list(mapping.items()):
        if filter_text(key) != key:
            # An echoed credential in a field name could otherwise survive value redaction.
            del mapping[key]
        elif is_sensitive_key(key):
            mapping[key] = "<redacted>"
        else:
            mapping[key] = _redact_value(value, filter_text)
    return mapping


def _redact_value(value: Any, filter_text: Callable[[str], str]) -> Any:
    if isinstance(value, str):
        return filter_text(value)
    if isinstance(value, MutableMapping):
        return _redact_mapping(value, filter_text)
    if isinstance(value, Mapping):
        return _redact_mapping(dict(value), filter_text)
    if isinstance(value, list):
        return [_redact_value(item, filter_text) for item in value]
    if isinstance(value, tuple):
        return tuple(_redact_value(item, filter_text) for item in value)
    return value


def _configure_file_handler(log_path: Path, *, max_bytes: int, backup_count: int) -> None:
    logger = logging.getLogger("beatneat")
    _replace_handlers(
        logger,
        _DiagnosticHandler(
            log_path,
            maxBytes=max_bytes,
            backupCount=backup_count,
            encoding="utf-8",
        ),
    )
    logger.setLevel(logging.INFO)
    logger.propagate = False


def _clear_file_handlers() -> None:
    logger = logging.getLogger("beatneat")
    _replace_handlers(logger)


def _replace_handlers(logger: logging.Logger, *handlers: logging.Handler) -> None:
    for handler in logger.handlers[:]:
        logger.removeHandler(handler)
        handler.close()
    for handler in handlers:
        handler.setFormatter(logging.Formatter("%(message)s"))
        logger.addHandler(handler)
