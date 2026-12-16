"""Read failures that a best-effort reader swallowed (0.8.64).

Several readers of a file give up quietly when a read fails. The tag reader reports an error,
the technical reader empty metadata, and the length measurement nothing. For a scan that is the
right answer.

A caller that must know whether every read finished records them. A repair receipt is one: it
releases a full copy of the original only after the file was judged. Within :func:`recording`,
each reader notes an I/O error it swallowed (:func:`note`), and the caller reads the list.

Format errors are not I/O errors and are never noted: bytes that are no audio, or a tag the
parser refuses, are verdicts.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

_RECORDED: ContextVar[list[OSError] | None] = ContextVar("read_failures", default=None)


@contextmanager
def recording() -> Iterator[list[OSError]]:
    """Collect the I/O errors the readers swallow until the block ends."""

    failures: list[OSError] = []
    token = _RECORDED.set(failures)
    try:
        yield failures
    finally:
        _RECORDED.reset(token)


def note(error: BaseException) -> None:
    """Note ``error`` when it is (or wraps) an I/O error and a recording is on."""

    failures = _RECORDED.get()
    if failures is None:
        return
    found = io_error(error)
    if found is not None:
        failures.append(found)


def io_error(error: BaseException) -> OSError | None:
    """The I/O error behind ``error``: itself, or one a library raised again as its own error
    (Mutagen raises its ``MutagenError`` from inside the handler of the ``OSError``)."""

    seen: set[int] = set()
    current: BaseException | None = error
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, OSError):
            return current
        if current.args and isinstance(current.args[0], OSError):
            return current.args[0]
        current = current.__cause__ or current.__context__
    return None
