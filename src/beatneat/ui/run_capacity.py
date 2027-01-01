"""Show the additional recovery space in the question for one run."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from beatneat.ui import messages_review as words
from beatneat.ui.review_run import _size
from beatneat.ui.write_confirmation import WriteConfirmationSpec


def token(plan: Mapping[str, Any]) -> Any:
    return (
        plan.get("raise_confirmation_id")
        if plan.get("raise_limits")
        else plan.get("confirmation_id")
    )


def backup_words(room: Mapping[str, Any]) -> str:
    return (
        words.RUN_KEEP(count=f"{room['count']:,}", size=_size(room["needed"]))
        + " "
        + words.RUN_LIMIT(count=f"{room['file_limit']:,}", size=_size(room["byte_limit"]))
    )


def recovery_question(
    spec: WriteConfirmationSpec, plan: Mapping[str, Any]
) -> WriteConfirmationSpec:
    notice = plan.get("recovery_notice")
    if isinstance(notice, str) and notice and notice not in spec.problems:
        spec = replace(spec, problems=(notice, *spec.problems))
    if room := plan.get("raise_limits"):
        return replace(
            spec, summary=spec.summary + " " + backup_words(room), confirm_label=words.RUN_RAISE()
        )
    return spec


def saved_limits(service: Any) -> tuple[str, str]:
    """Use the same limits and response for all parts of a repair."""
    from beatneat.db.settings_repository import UserSettingsRepository

    sessions = getattr(service, "session_factory", None)
    if sessions is None:
        return "both", "current"
    with sessions() as session:
        saved = UserSettingsRepository(session).load()
        return saved.recovery_limit_mode, saved.full_auto_recovery_response


def cover_allowance(
    documents: list[dict[str, Any]], mode: str = "both", response: str = "current"
) -> dict[str, Any] | None:
    """Include all reviewed albums, even when submitted in several smaller parts."""
    checks = [d.get("recovery_capacity") for d in documents]
    if not checks or not all(checks):
        return None
    if len({(doc.get("backup_directory"), doc.get("recovery_notice")) for doc in documents}) != 1:
        raise ValueError(words.RUN_MISMATCH())
    count = sum(c["planned_file_count"] for c in checks if c)
    needed = sum(c["planned_bytes"] for c in checks if c)
    files = count + max(c["current_file_count"] for c in checks if c)
    size = needed + max(c["current_bytes"] for c in checks if c)
    file_limit = min(c["maximum_file_count"] for c in checks if c)
    byte_limit = min(c["maximum_bytes"] for c in checks if c)
    free = min(c["disk_free_bytes"] for c in checks if c)
    if needed > free:
        raise ValueError(words.RUN_FOLDER_SMALL())
    if (mode in {"both", "file_count"} and files > file_limit) or (
        mode in {"both", "disk_space"} and size > byte_limit
    ):
        if response != "current":
            from beatneat.ui import messages_write_safety as safety

            action = {
                "pause": safety.ROOM_RETRY,
                "cleanup": safety.ROOM_CLEANUP,
                "secondary": safety.ROOM_OTHER_FULL
                if documents[0].get("recovery_notice")
                else safety.ROOM_FIXED,
            }[response]
            raise ValueError(f"{words.RUN_FOLDER_SMALL()} {action()}")
        return dict(
            count=count,
            needed=needed,
            files=files,
            size=size,
            file_limit=file_limit,
            byte_limit=byte_limit,
        )
    return None
