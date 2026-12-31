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
    if room := plan.get("raise_limits"):
        return replace(
            spec, summary=spec.summary + " " + backup_words(room), confirm_label=words.RUN_RAISE()
        )
    return spec


def limit_mode(service: Any) -> str:
    """Which recovery limits the saved settings use."""
    from beatneat.db.settings_repository import UserSettingsRepository

    sessions = getattr(service, "session_factory", None)
    if sessions is None:
        return "both"
    with sessions() as session:
        return str(UserSettingsRepository(session).load().recovery_limit_mode)


def cover_allowance(documents: list[dict[str, Any]], mode: str = "both") -> dict[str, Any] | None:
    """Include all reviewed albums, even when submitted in several smaller parts."""
    checks = [d.get("recovery_capacity") for d in documents]
    if not checks or not all(checks):
        return None
    if len({doc.get("backup_directory") for doc in documents}) != 1:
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
        return dict(
            count=count,
            needed=needed,
            files=files,
            size=size,
            file_limit=file_limit,
            byte_limit=byte_limit,
        )
    return None
