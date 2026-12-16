"""What a batch writer reports when its post-write Plex step could not run (0.7.58).

A bulk write's files are committed before any Plex step; Plex only reads them at its next scan.
The post-write steps (the release-id repair's duplicate-album check, the artist-name
unification's Plex sync) are informational or best effort, so a Plex that does not answer never
undoes a write. It must not lose the batch either: the result names exactly the batch's files and
the operation that covers them later, so the step is retried for those files and no other.

Plex reads are retried with bounded backoff first (``PlexReadRetry``, settings
``plex_read_retry_attempts`` and ``plex_read_retry_seconds``); this module only shapes the
result once a step still failed.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

from beatneat.application.plex_integration import (
    PlexClient,
    PlexReadRetry,
    PlexUnavailableError,
)


def unavailable_cause(error: BaseException) -> PlexUnavailableError | None:
    """The :class:`PlexUnavailableError` behind ``error`` (it may be wrapped in a ValueError)."""

    seen: set[int] = set()
    current: BaseException | None = error
    while current is not None and id(current) not in seen:
        if isinstance(current, PlexUnavailableError):
            return current
        seen.add(id(current))
        current = current.__cause__ or current.__context__
    return None


def read_retry_document(client: object) -> dict[str, Any] | None:
    """The read-retry telemetry of an operation's client, when it has one."""

    retry = client.read_retry if isinstance(client, PlexClient) else None
    return retry.document() if isinstance(retry, PlexReadRetry) else None


def failure_document(
    error: BaseException,
    *,
    files: Sequence[Path],
    client: object | None,
    retry: dict[str, Any] | None,
    note: str,
) -> dict[str, Any]:
    """``status`` ``unavailable`` (Plex did not answer, after the retries) or ``failed``.

    ``files`` are exactly the batch's written files; ``retry`` names the operation (and its
    arguments) that runs the step again for those files (``None``: no such operation).
    """

    unavailable = unavailable_cause(error)
    document: dict[str, Any] = {
        "status": "unavailable" if unavailable is not None else "failed",
        "reason": str(error) or type(error).__name__,
        "files": [str(path) for path in files],
        "file_count": len(files),
        "note": note,
    }
    if retry is not None:
        document["retry"] = retry
    if unavailable is not None:
        document["cause"] = unavailable.cause
        document["attempts"] = unavailable.attempts
    reads = read_retry_document(client) if client is not None else None
    if reads is not None:
        document["plex_reads"] = reads
    return document


__all__ = ["failure_document", "read_retry_document", "unavailable_cause"]
