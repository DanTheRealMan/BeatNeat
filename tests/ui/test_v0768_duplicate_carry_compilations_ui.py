"""Desktop for 0.7.68: the duplicate-copies tool says when a reviewed compilation album is not
carried to the kept copy (the group details, the removal confirmation and the summary). A fake
service. 0.8.37 (part RD2, 6A stage 2): the tool's window retired onto the five-step page."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

from tests.ui.test_v0761_duplicate_copies_dialog import COPY, KEPT, FakeDuplicatesService
from tests.ui.tool_pages import audit, idle, log, open_page, preview

from beatneat.ui.duplicate_details import group_details_text
from beatneat.ui.tool_adapters_duplicates import DuplicateCopiesTool

HELD = {
    "group_id": "dup-aaaaaaaaaaaaaaaaaaaa",
    "kept_path": KEPT,
    "source_path": COPY,
    "code": "carry_held_compilation",
    "reason": "various_artists",
    "reasons": ["various_artists"],
    "series": None,
    "album": "Movie Romance",
    "album_artist": "Various Artists",
    "message": "The removed copy's reviewed album 'Movie Romance' is a compilation.",
}


class HeldCarryService(FakeDuplicatesService):
    def preview_duplicate_copies_removal(
        self, *, paths: Sequence[Path], group_ids: Sequence[str] | None = None, **unused: Any
    ) -> dict[str, Any]:
        preview = super().preview_duplicate_copies_removal(
            paths=paths, group_ids=group_ids, **unused
        )
        return {
            **preview,
            "carry_count": 0,
            "carries_held_compilation": [HELD],
            "carries_held_compilation_count": 1,
        }

    def execute_duplicate_copies_removal(self, **arguments: Any) -> dict[str, Any]:
        result = super().execute_duplicate_copies_removal(**arguments)
        return {
            **result,
            "metadata_carry": None,
            "carries_held_compilation": [HELD],
            "carries_held_compilation_count": 1,
        }


def test_the_details_name_a_held_carry_and_its_reason() -> None:
    item = {
        "group_id": "dup-aaaaaaaaaaaaaaaaaaaa",
        "status": "copies",
        "members": [],
        "carry": {
            "source_path": COPY,
            "kind": "verified",
            "held": "carry_held_compilation",
            "held_reasons": ["compilation_series"],
            "held_series": "Promo Only",
            "held_message": "The removed copy's reviewed album is a compilation.",
            "changes": [{"field": "album", "from": "Escape", "to": "Promo Only"}],
        },
    }
    text = group_details_text(item)
    assert "Reviewed tags NOT carried (compilation album, held back; from " in text
    assert "compilation series (Promo Only)" in text
    assert "'Escape' -> 'Promo Only'" not in text
    carried = {
        **item,
        "carry": {
            "source_path": COPY,
            "kind": "written",
            "compilation_exception": {"because": "kept_copy_compilation_reviewer_approved"},
        },
    }
    assert "the kept copy is on a compilation too" in group_details_text(carried)


def test_the_confirmation_and_the_summary_count_the_held_carries(qtbot: Any) -> None:
    service = HeldCarryService()
    page, specs = open_page(qtbot, service, DuplicateCopiesTool())
    audit(qtbot, page, 2)
    preview(qtbot, page)
    page.apply_button.click()
    idle(qtbot, page, lambda: "Removed 1 copy" in page.message_label.text())

    (spec,) = specs
    assert any("is a compilation, so it is not carried" in problem for problem in spec.problems)
    text = log(page)
    assert "1 reviewed tag carry held back (compilation album)" in text
    assert (
        f"carry held back (compilation album 'Movie Romance', various artists): {KEPT} keeps "
        "its own tags"
    ) in text
