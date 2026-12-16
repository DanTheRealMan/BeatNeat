"""A choice of tracks and risk for one fresh tag preview, never permission to apply it."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from PySide6.QtWidgets import QWidget

from beatneat.application.move_warnings import warning_lines
from beatneat.ui import navidrome_tag_choice
from beatneat.ui.write_confirmation import WriteConfirmationSpec


@dataclass(frozen=True, slots=True)
class TagPreviewChoice:
    # Keep exclusions across repeated reviews. Only the worker walks the selection.
    excluded: tuple[Sequence[str], ...] = ()
    write_now: tuple[str, ...] = ()

    def arguments(self) -> dict[str, bool]:
        return {"navidrome_write_now": True} if self.write_now else {}

    def selected(self, tracks: Sequence[tuple[int, Path]]) -> Sequence[tuple[int, Path]]:
        if not self.excluded:
            return tracks
        omitted = {path for group in self.excluded for path in group}
        kept = tuple(row for row in tracks if str(row[1]) not in omitted)
        if not kept or len(kept) + len(omitted) != len(tracks):
            raise ValueError("The Library selection changed. Select the tracks again.")
        return kept

    def review(
        self, parent: QWidget, preview: Mapping[str, Any], *, can_exclude: bool = True
    ) -> TagPreviewChoice | None:
        """Return self to confirm this preview, a different choice to preview, or None to stop."""
        paths = preview.get("navidrome_unread_moves") or []
        if preview.get("navidrome_write_now", False) is not bool(self.write_now) or (
            self.write_now and self.write_now != tuple(paths)
        ):
            raise ValueError("The songs waiting for Navidrome changed. Preview the edit again.")
        if not paths or self.write_now:
            return self
        answer = navidrome_tag_choice.ask_unread_moves(
            parent, paths, int(preview["write_count"]), can_exclude=can_exclude
        )
        if answer == "wait":
            return self
        if answer == "write":
            return replace(self, write_now=tuple(paths))
        if answer == "exclude" and can_exclude:
            return replace(self, excluded=(*self.excluded, paths))
        return None

    def confirmation(
        self, preview: Mapping[str, Any], spec: WriteConfirmationSpec
    ) -> WriteConfirmationSpec:
        problems = list(warning_lines(preview))
        if self.excluded:
            count = sum(map(len, self.excluded))
            songs = "song" if count == 1 else "songs"
            problems.append(f"Left out {count:,} {songs} waiting for Navidrome.")
        if note := preview.get("navidrome_wait_note"):
            problems.append(str(note))
        if self.write_now:
            spec = replace(
                spec,
                required_acknowledgement="Write now and lose these songs' plays in Navidrome",
            )
        return replace(spec, problems=(*problems, *spec.problems)) if problems else spec
