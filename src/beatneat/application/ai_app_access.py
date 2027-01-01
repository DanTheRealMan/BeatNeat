"""Whether connected AI apps may apply changes (0.8.67): one choice for all of them.

The choice is a row of its own in ``app_settings``. It isn't a field of the settings document, so
``settings.update``, a settings profile and an import can neither read nor set it: an app can't
turn it on. Setup and the desktop's Settings write it.

* No row: off. A new library starts without it.
* ``may_apply`` with ``why``: ``connected_before`` or ``chosen``. The first one is stored once, by
  the update that brought this choice (migration 0182), where an AI app was connected already.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from beatneat.ai_app_choice import (
    AI_APP_ACCESS_KEY,
    OFF,
    AiAppAccess,
    choice_text,
    parse_choice,
)
from beatneat.application.playlist_copy_state import end_app_ticks
from beatneat.db.models import AppSettingModel


def read_ai_app_access(session: Session) -> AiAppAccess:
    """The stored choice. A row that can't be read counts as off."""

    value = read_stored_choice(session)
    return OFF if value is None else parse_choice(value)


def save_ai_app_access(
    session: Session,
    may_apply: bool,
    *,
    why: Literal["connected_before", "chosen"] = "chosen",
) -> AiAppAccess:
    """Store the person's choice, or that a connection from before the update keeps it on."""

    access = AiAppAccess(may_apply, why if may_apply else "chosen")
    model = session.get(AppSettingModel, AI_APP_ACCESS_KEY)
    if model is None:
        model = AppSettingModel(key=AI_APP_ACCESS_KEY)
        session.add(model)
    model.value = choice_text(access)
    model.updated_at = datetime.now(UTC)
    if not may_apply:
        end_app_ticks(session)  # 0.9.12: what an app chose to renew every night ends with it
    return access


def read_stored_choice(session: Session) -> str | None:
    """The stored row as it is, for setup's Undo."""

    return session.scalar(
        select(AppSettingModel.value).where(AppSettingModel.key == AI_APP_ACCESS_KEY)
    )


def restore_stored_choice(session: Session, value: str | None) -> None:
    """Put a row back as :func:`read_stored_choice` found it."""

    model = session.get(AppSettingModel, AI_APP_ACCESS_KEY)
    if value is None:
        if model is not None:
            session.delete(model)
        return
    if model is None:
        model = AppSettingModel(key=AI_APP_ACCESS_KEY)
        session.add(model)
    model.value = value
    model.updated_at = datetime.now(UTC)


__all__ = [
    "AI_APP_ACCESS_KEY",
    "OFF",
    "AiAppAccess",
    "read_ai_app_access",
    "read_stored_choice",
    "restore_stored_choice",
    "save_ai_app_access",
]
