"""What a failed file write records about its cause (0.7.60).

Example: two files of an artist-name unification failed and the journal said only
``error_kind: OSError`` (the bulk events) and nothing at all for the file (its transaction
stopped at ``RECOVERY_INTENT``). The cause, a staged name of 262 bytes the NAS refused
(``[Errno 22] Invalid argument``), had to be reconstructed by hand.

``failure_detail`` describes a failure so the next one explains itself: the exception kind, the
write step that was running, and for the first operating-system error in its chain the
``errno`` (and its symbolic name), the Windows ``winerror``, the system's message, which of the
write's own paths failed (``path_role``: ``source``, ``target``, ``staged_copy``, ``backup`` ...)
and that path's name and full-path lengths. Nothing else is recorded: an error whose file name
is not one of the write's own paths records no path, a URL error (``urllib`` raises ``OSError``
subclasses that carry request URLs) records no message, and messages are bounded. The document
goes into the file journal's recovery events (``failure``), the bulk journal's compensation
events (``error_detail``), the raised ``MetadataMutationError`` (``detail``) and the batch
writers' ``failed_files[].detail``.

0.8.62: the document also keeps the error's own words. ``message`` is its message, with every
full path shortened to its name; an operating-system error keeps ``[Errno 22] Invalid
argument`` without the path. ``reason`` is the plain clause that says why
(``application/apply_failure_text``): "the file changed after the preview". Example: a batch
stopped at its third file and the journal said only ``error_kind: MetadataMutationError`` and
``step: record_intent``. The reason (the file's change no longer matched its approval) was
recorded nowhere.
"""

from __future__ import annotations

import errno as errno_module
import json
import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final

from beatneat.application.apply_failure_text import failure_reason, plain_message
from beatneat.domain.path_limits import utf8_length, utf16_length

FAILURE_KEY: Final = "failure"
_CODE: Final = re.compile(r"\[(?:WinError|Errno) -?\d+\]\s*")
_MAX_MESSAGE_CHARACTERS: Final = 240
_MAX_DOCUMENT_CHARACTERS: Final = 8_192
_MAX_CHAIN: Final = 12
_STEP_ROLES: Final[dict[str, str]] = {
    "verify_source_identity": "source",
    "create_verified_backup": "backup",
    "write_staged_copy": "staged_copy",
    "verify_staged_copy": "staged_copy",
    "promote_staged_copy": "target",
    "verify_promoted_copy": "target",
    "remove_source": "source",
    # 0.8.65: an Undo's steps (its ``source`` is the original path it restores, its
    # ``target`` the written file it takes away).
    "create_safety_copy": "undo_safety",
    "stage_original_copy": "staged_copy",
    "restore_original": "source",
    "verify_restored_original": "source",
    "remove_written_copy": "target",
}
_DOCUMENT_KEYS: Final = frozenset(
    {"error_kind", "step", "os_error", "staged_copy_left", "path_limits", "message", "reason"}
)
_OS_ERROR_KEYS: Final = frozenset(
    {
        "kind",
        "errno",
        "errno_name",
        "winerror",
        "strerror",
        "path_role",
        "path",
        "name_utf8_bytes",
        "name_utf16_units",
        "path_utf16_units",
    }
)


def failure_detail(
    exc: BaseException,
    *,
    paths: Mapping[str, Path] | None = None,
    step: str | None = None,
) -> dict[str, Any]:
    """The bounded, path-checked description of ``exc`` (see the module)."""

    document: dict[str, Any] = {"error_kind": type(exc).__name__}
    if step is not None:
        document["step"] = step
    os_error = _first_os_error(exc)
    if os_error is not None:
        document["os_error"] = _os_error_document(os_error, paths or {}, step)
    # 0.8.62: the error's own words, without full paths, and the plain reason.
    known = tuple((paths or {}).values())
    text = os_error_text(exc) if isinstance(exc, OSError) else str(exc)
    if text.strip():
        document["message"] = plain_message(text, paths=known)
    document["reason"] = failure_reason(exc, paths=known)
    return document


def detail_of(exc: BaseException | None) -> dict[str, Any] | None:
    """The ``detail`` an exception (or one in its chain) carries, else one built from it."""

    current = exc
    seen: set[int] = set()
    while current is not None and id(current) not in seen:
        detail = getattr(current, "detail", None)
        if isinstance(detail, dict):
            return detail
        seen.add(id(current))
        current = current.__cause__ or current.__context__
    return None if exc is None else failure_detail(exc)


def os_error_text(exc: OSError) -> str:
    """``[Errno 22] Invalid argument`` / ``[WinError 123] ...``: the error without its path."""

    winerror = getattr(exc, "winerror", None)
    message = _bounded(exc.strerror) if exc.strerror else type(exc).__name__
    if isinstance(winerror, int):
        return f"[WinError {winerror}] {message}"
    if isinstance(exc.errno, int):
        return f"[Errno {exc.errno}] {message}"
    return message


def without_codes(error: object) -> str:
    """0.9.11: the words of an error without "[WinError 3]", for a reason that a person reads."""

    return _CODE.sub("", str(error)).strip()


def describe(detail: Mapping[str, Any] | None) -> str | None:
    """One sentence for a message: which path failed and how (``None`` without an OS error)."""

    if not detail:
        return None
    os_error = detail.get("os_error")
    if not isinstance(os_error, dict):
        return None
    known = os_error.get("path_role")
    role = f"the {str(known).replace('_', ' ')}" if known else "a path"
    code = (
        f"WinError {os_error['winerror']}"
        if os_error.get("winerror") is not None
        else f"Errno {os_error.get('errno')}"
        if os_error.get("errno") is not None
        else str(os_error.get("kind"))
    )
    text = f"The file system refused {role} ({code}: {os_error.get('strerror') or 'no message'})"
    if os_error.get("name_utf8_bytes") is not None:
        text += (
            f"; its name is {os_error['name_utf8_bytes']} UTF-8 bytes and its path "
            f"{os_error['path_utf16_units']} characters"
        )
    return text + "."


def validate_failure_document(value: object) -> None:
    """Refuse a ``failure`` journal field that is not a bounded detail document."""

    if not isinstance(value, dict) or not set(value) <= _DOCUMENT_KEYS:
        raise ValueError("File transaction failure detail is malformed.")
    if not isinstance(value.get("error_kind"), str):
        raise ValueError("File transaction failure detail has no error kind.")
    os_error = value.get("os_error")
    if os_error is not None and (
        not isinstance(os_error, dict)
        or not set(os_error) <= _OS_ERROR_KEYS
        or any(not isinstance(item, str | int | type(None)) for item in os_error.values())
    ):
        raise ValueError("File transaction failure detail OS error is malformed.")
    for key in ("step", "staged_copy_left", "message", "reason"):
        if value.get(key) is not None and not isinstance(value[key], str):
            raise ValueError("File transaction failure detail is malformed.")
    limits = value.get("path_limits")
    if limits is not None and (
        not isinstance(limits, list)
        or len(limits) > 32
        or any(
            not isinstance(item, dict)
            or any(not isinstance(part, str | int) for part in item.values())
            for item in limits
        )
    ):
        raise ValueError("File transaction failure detail path limits are malformed.")
    if len(json.dumps(value, sort_keys=True)) > _MAX_DOCUMENT_CHARACTERS:
        raise ValueError("File transaction failure detail is too large.")


def _first_os_error(exc: BaseException) -> OSError | None:
    """The original operating-system error: the deepest in the cause/context chain."""

    found: OSError | None = None
    current: BaseException | None = exc
    seen: set[int] = set()
    while current is not None and id(current) not in seen and len(seen) < _MAX_CHAIN:
        if isinstance(current, OSError) and not _is_url_error(current):
            found = current
        seen.add(id(current))
        current = current.__cause__ or current.__context__
    return found


def _is_url_error(exc: OSError) -> bool:
    from urllib.error import URLError

    return isinstance(exc, URLError)


def _os_error_document(exc: OSError, paths: Mapping[str, Path], step: str | None) -> dict[str, Any]:
    number = exc.errno if isinstance(exc.errno, int) else None
    winerror = getattr(exc, "winerror", None)
    role, path = _failed_path(exc, paths, step)
    document: dict[str, Any] = {
        "kind": type(exc).__name__,
        "errno": number,
        "errno_name": errno_module.errorcode.get(number) if number is not None else None,
        "winerror": winerror if isinstance(winerror, int) else None,
        "strerror": _bounded(exc.strerror) if isinstance(exc.strerror, str) else None,
        "path_role": role,
    }
    if path is not None:
        text = str(path)
        document.update(
            path=text,
            name_utf8_bytes=utf8_length(path.name),
            name_utf16_units=utf16_length(path.name),
            path_utf16_units=utf16_length(text),
        )
    return document


def _failed_path(
    exc: OSError, paths: Mapping[str, Path], step: str | None
) -> tuple[str | None, Path | None]:
    """Which of the write's own paths failed: by the error's file name, else by the step."""

    by_key = {_key(path): (role, path) for role, path in paths.items()}
    names = [
        name
        for name in (exc.filename, getattr(exc, "filename2", None))
        if isinstance(name, str | os.PathLike) and name
    ]
    for name in names:
        match = by_key.get(_key(Path(os.fsdecode(name))))
        if match is not None:
            return match
    if names:
        return None, None  # a file name outside the write: no path is recorded
    role = _STEP_ROLES.get(step or "")
    if role is not None and role in paths:
        return role, paths[role]
    return role, None


def _key(path: Path) -> str:
    return os.path.normcase(os.path.abspath(os.fspath(path)))


def _bounded(text: str) -> str:
    cleaned = " ".join(text.split())
    if len(cleaned) <= _MAX_MESSAGE_CHARACTERS:
        return cleaned
    return cleaned[: _MAX_MESSAGE_CHARACTERS - 1].rstrip() + "\N{HORIZONTAL ELLIPSIS}"


__all__ = [
    "FAILURE_KEY",
    "describe",
    "detail_of",
    "failure_detail",
    "os_error_text",
    "validate_failure_document",
]
