"""A stand-in for every registered tool: the shared page's rules are tested over the whole list of
tools, so a new one is covered from its first day."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from typing import Any

from beatneat.ui.tool_model import ApplyOutcome, AuditOutcome, Change, PreviewOutcome, ToolRow, Why
from beatneat.ui.write_confirmation import WriteConfirmationSpec


class StandIn:
    """A registered tool's page (its look, scope, filters, options, actions and the words of its
    heading) over made-up results: nothing of the tool itself runs."""

    resumable = True

    def __init__(self, tool: Any) -> None:
        for name in dir(tool):
            if not name.startswith("_") and not callable(value := getattr(tool, name)):
                setattr(self, name, value)
        self.takes_query, self.has_details = True, False
        self.recheck_names_all = False  # below, what was written is right and no longer listed
        self.audit_key = tool.key  # Artist names changes its own with what was really checked
        self.filters = tuple(
            replace(spec, match=lambda _row, _value: True) if spec.live else spec
            for spec in getattr(tool, "filters", ())
        )
        if callable(words := getattr(tool, "found_text", None)):
            self.found_text = words
        self.paused = False
        # What the next checks give, before the usual rows.
        self.outcomes: list[AuditOutcome] = []

    def row(self, key: str, **more: Any) -> ToolRow:
        cells = (key, *("" for _ in self.columns[1:]))  # type: ignore[attr-defined]
        return ToolRow(key, cells, "", change=Change("now", "after"), **more)

    def audit(self, *_args: Any, query: Any = None, offset: int = 0) -> AuditOutcome:
        if self.outcomes:
            return self.outcomes.pop(0)
        rows = (
            self.row("one"),
            self.row("two"),
            self.row("choice", needs_choice=True, choices=("A", "B")),
            self.row("away", selectable=False, unread=True, left_out="The drive was away."),
        )
        return AuditOutcome(
            rows[2:] if offset else rows,
            "Some found",
            "Read some",
            3,
            cancelled=self.paused,
            next_offset=4 if self.paused else None,
            read=4,
            total=8 if self.paused else 4,
        )

    def why(self, row: ToolRow) -> Why:
        long = "An example kept what it had before. " * 60
        return Why(row.key, f"M:/Music/{row.key}.mp3", long, technical=(("Kind", "example"),))

    def choose(self, _service: Any, _row: ToolRow, value: str) -> str:
        return value

    def preview(self, _service: Any, rows: Sequence[ToolRow], **_more: Any) -> PreviewOutcome:
        spec = WriteConfirmationSpec(title="Change files", summary="", rows=(), steps=("Write.",))
        return PreviewOutcome(spec, len(rows), "Ready.")

    def apply(self, *_args: Any, **_more: Any) -> ApplyOutcome:
        return ApplyOutcome("Changed 1 file.", "op-1", 1, written=("one",), lines=("Changed.",))

    def recheck(self, *_args: Any, **_more: Any) -> tuple[ToolRow, ...]:
        return ()  # what was written is right now

    def undo(self, *_args: Any) -> str:
        return "Undone."

    def undo_spec(self, _outcome: ApplyOutcome) -> WriteConfirmationSpec:
        return WriteConfirmationSpec(title="Undo", summary="", rows=(), steps=("Write.",))
