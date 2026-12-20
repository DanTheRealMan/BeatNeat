"""A disc title and its source, or the reason this approved song will keep its tags."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Literal

type DiscTitleStatus = Literal[
    "ready",
    "present",
    "protected",
    "needs_research",
    "incomplete",
    "unsupported",
    "untitled",
    "single_disc",
    "mismatch",
]
_REASONS: dict[DiscTitleStatus, str] = {
    "ready": "",
    "present": "The file already has a disc title or a field that may contain one.",
    "protected": "An older tag or several possible disc titles are kept.",
    "needs_research": (
        "This song needs research first. There is no complete saved track list "
        "for the approved release."
    ),
    "incomplete": (
        "The saved track list is incomplete. Research the song again to get the disc title."
    ),
    "unsupported": "Disc titles are not supported for this file format or tag version.",
    "untitled": "The approved release gives this disc no title.",
    "single_disc": "The approved release has only one disc.",
    "mismatch": "The approved release, recording and track position do not agree.",
}


def valid_disc_title(title: object) -> bool:
    return (
        isinstance(title, str)
        and 0 < len(title) <= 200
        and title == title.strip()
        and title.isprintable()
    )


@dataclass(frozen=True, slots=True)
class DiscTitlePlan:
    status: DiscTitleStatus
    title: str | None = None
    release_id: str | None = None
    previous: str | None = field(default=None, metadata={"omit_if_none": True})

    def __post_init__(self) -> None:
        if not isinstance(self.status, str) or self.status not in _REASONS:
            raise ValueError("Unknown disc title status.")
        if self.previous is not None and (
            not valid_disc_title(self.previous)
            or self.status in {"present", "protected", "unsupported"}
        ):
            raise ValueError("Invalid previous disc title.")
        if self.status == "ready":
            if (
                not valid_disc_title(self.title)
                or not isinstance(self.release_id, str)
                or not re.fullmatch(
                    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", self.release_id
                )
            ):
                raise ValueError("The disc needs a named title and its approved release.")
        elif self.title is not None or self.release_id is not None:
            raise ValueError("A skipped disc title cannot supply a value.")

    @property
    def reason(self) -> str:
        return _REASONS[self.status]

    @property
    def changes(self) -> bool:
        return self.title is not None or self.previous is not None

    def skip_reason(self, disc: object) -> str:
        if self.previous is not None and self.title is None:
            return "The previous disc title is cleared. No new title is confirmed."
        if self.status in {"needs_research", "untitled"} and type(disc) is int:
            return f"The title of disc {disc} isn't known, so it stays empty."
        return self.reason

    def document(self) -> dict[str, str | None]:
        return {
            "status": self.status,
            "title": self.title,
            "release_id": self.release_id,
            **({"previous": self.previous} if self.previous is not None else {}),
        }

    @classmethod
    def from_document(cls, document: object) -> DiscTitlePlan:
        keys = {"status", "title", "release_id"}
        if not isinstance(document, dict) or set(document) not in (keys, keys | {"previous"}):
            raise ValueError("The disc title document has an unexpected shape.")
        return cls(**document)
