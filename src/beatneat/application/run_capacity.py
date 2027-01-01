"""One confirmed run's recovery allowance, scoped to this thread of work and folder."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import TYPE_CHECKING, Any, TypedDict

from beatneat.ui import messages_review as run_words

if TYPE_CHECKING:
    from beatneat.application.recovery_capacity import RecoveryCapacityAssessment
    from beatneat.config import UserSettings


class Allowance(TypedDict):
    root: str
    files: int
    size: int
    count: int
    needed: int
    file_limit: int
    byte_limit: int


_room: ContextVar[Allowance | None] = ContextVar("run_room", default=None)


def offer(root: Path, check: RecoveryCapacityAssessment) -> Allowance | None:
    """Only a configured ceiling can be raised. No room is claimed by the preview."""
    from beatneat.application.recovery_capacity import FixedLimitRefusal

    if (
        isinstance(check, FixedLimitRefusal)
        or check.allowed
        or check.planned_bytes > check.disk_free_bytes
    ):
        return None
    return Allowance(
        root=str(root.absolute()),
        files=check.projected_file_count,
        size=check.projected_bytes,
        count=check.planned_file_count,
        needed=check.planned_bytes,
        file_limit=check.maximum_file_count or 0,
        byte_limit=check.maximum_bytes or 0,
    )


@contextmanager
def allowed_for_run(room: Allowance | None) -> Iterator[None]:
    token = _room.set(room)
    try:
        yield
    finally:
        _room.reset(token)


def run_settings(settings: UserSettings, root: Path) -> UserSettings:
    room = _room.get()
    if room is None or str(root.absolute()) != room["root"]:
        return settings
    return settings.model_copy(
        update={
            "recovery_limit_sizing": "manual",
            "recovery_max_file_count": max(1, room["files"]),
            "recovery_max_bytes": max(1, room["size"]),
        }
    )


def proposal(root: Path, check: RecoveryCapacityAssessment) -> Allowance | None:
    """Insufficient disk space cannot be answered by accepting a different ceiling."""
    if check.planned_bytes > check.disk_free_bytes:
        raise ValueError(run_words.RUN_FOLDER_SMALL.text)
    room = offer(root, check)
    if not check.allowed and not room:
        raise ValueError(check.message)
    return room


def confirmation_fields(token: str | None, room: Allowance | None) -> dict[str, Any]:
    """An unattended caller that only knows ordinary confirmations cannot opt in."""
    if not room:
        return {"confirmation_id": token}
    return {"confirmation_id": None, "raise_confirmation_id": token, "raise_limits": room}


def repair_fields(
    plan: dict[str, Any],
    token: str | None,
    check: RecoveryCapacityAssessment,
) -> dict[str, Any]:
    """Bind a repair's existing authority and the exact ceiling to one explicit choice."""
    import hashlib
    import json

    room = offer(plan["backup_root"], check) if token else None
    if room:
        data = json.dumps([token, room], sort_keys=True).encode("utf8")
        token = hashlib.sha256(data).hexdigest()
    return {**confirmation_fields(token, room), "preview_id": token}


def repair_token(preview: dict[str, Any]) -> str | None:
    return preview.get("raise_confirmation_id") or preview.get("confirmation_id")
