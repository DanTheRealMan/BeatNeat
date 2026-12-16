"""How the choice for connected AI apps is stored and read (0.8.67).

Standard library only: setup reads it from an existing library before BeatNeat's packages are
installed. See application/ai_app_access.py for what the choice means.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal

type Why = Literal["off", "undecided", "connected_before", "chosen"]

AI_APP_ACCESS_KEY: Final = "ai_app_access"


@dataclass(frozen=True, slots=True)
class AiAppAccess:
    """What connected apps may do, and where the answer comes from."""

    may_apply: bool
    why: Why


OFF: Final = AiAppAccess(False, "off")
# What setup reads from a library that is older than the choice. The library itself never stays
# undecided: migration 0182 looks for an earlier connection once.
UNDECIDED: Final = AiAppAccess(True, "undecided")


def parse_choice(value: str) -> AiAppAccess:
    """A stored row. One that can't be read counts as off."""

    try:
        document = json.loads(value)
    except ValueError:
        return OFF
    if not isinstance(document, dict):
        return OFF
    why: Why = "connected_before" if document.get("why") == "connected_before" else "chosen"
    if document.get("may_apply") is True:
        return AiAppAccess(True, why)
    return AiAppAccess(False, "chosen") if document.get("why") == "chosen" else OFF


def choice_text(access: AiAppAccess) -> str:
    return json.dumps({"may_apply": access.may_apply, "why": access.why})


def starting_point(stored: AiAppAccess, *, connected: bool) -> AiAppAccess:
    """What the switch shows before the person decides: on only where an app was connected before
    this version asked about it, off everywhere else."""

    if stored != UNDECIDED:
        return stored
    return AiAppAccess(True, "connected_before") if connected else OFF


def library_choice(database: Path) -> AiAppAccess:
    """The choice of the library in this file, read without changing it. A library without one,
    from before 0.8.67, is undecided; no library, or one that can't be read, is off."""

    if not database.is_file():
        return OFF
    try:
        with closing(sqlite3.connect(f"{database.absolute().as_uri()}?mode=ro", uri=True)) as link:
            row = link.execute(
                "SELECT value FROM app_settings WHERE key = ?", (AI_APP_ACCESS_KEY,)
            ).fetchone()
            if row is not None:
                return parse_choice(str(row[0]))
            revision = link.execute("SELECT version_num FROM alembic_version").fetchone()
    except sqlite3.Error:
        return OFF
    return UNDECIDED if revision is not None and str(revision[0]) < "0182" else OFF


__all__ = [
    "AI_APP_ACCESS_KEY",
    "OFF",
    "UNDECIDED",
    "AiAppAccess",
    "Why",
    "choice_text",
    "library_choice",
    "parse_choice",
    "starting_point",
]
