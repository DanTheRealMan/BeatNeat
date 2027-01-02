"""The complete set of changes for one in-place Inbox write."""

from __future__ import annotations

from dataclasses import dataclass

from beatneat.domain.loudness import TAG_NAMES, LoudnessTags
from beatneat.domain.tag_editor import TAG_FIELDS, TagPatch
from beatneat.ui import messages_inbox_write as messages


@dataclass(frozen=True, slots=True)
class InboxParts:
    tags: TagPatch | None
    loudness: LoudnessTags | None
    clear: frozenset[str]
    cover: bool

    def __post_init__(self) -> None:
        if (
            type(self.cover) is not bool
            or not (self.tags or self.loudness or self.cover)
            or not isinstance(self.clear, frozenset)
            or not self.clear <= TAG_NAMES
            or (self.clear and self.loudness is None)
            or (self.loudness is not None and not isinstance(self.loudness, LoudnessTags))
            or (
                self.tags is not None
                and (
                    not isinstance(self.tags, TagPatch)
                    or self.tags.release_fill
                    or not isinstance(self.tags.fields, tuple)
                    or any(
                        name not in TAG_FIELDS or name == "lyrics" for name, _ in self.tags.fields
                    )
                )
            )
        ):
            raise ValueError(messages.INBOX_WRITE_CHOICES())

    def document(self) -> dict[str, object]:
        return {
            "tags": self.tags.document() if self.tags else None,
            "loudness": self.loudness.document() if self.loudness else None,
            "clear": sorted(self.clear),
            "cover": self.cover,
        }

    @classmethod
    def from_document(cls, raw: object) -> InboxParts:
        if (
            not isinstance(raw, dict)
            or raw.keys() != {"tags", "loudness", "clear", "cover"}
            or not isinstance(raw["clear"], list)
            or not all(isinstance(name, str) for name in raw["clear"])
        ):
            raise ValueError(messages.INBOX_WRITE_CHOICES())
        return cls(
            TagPatch.from_document(raw["tags"]) if raw["tags"] is not None else None,
            LoudnessTags.from_document(raw["loudness"]) if raw["loudness"] is not None else None,
            frozenset(raw["clear"]),
            raw["cover"],
        )
