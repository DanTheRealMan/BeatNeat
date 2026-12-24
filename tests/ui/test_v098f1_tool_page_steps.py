"""0.9.8 (part F1): the shared five-step tool page says what it does and acts on what is shown.

The tool designers' bugs (T1, Plex group 6-8): Undo hid once a new preview existed; Apply
vanished (instead of waiting, with its reason) when a preview went out of date, and typing in a
live filter made it out of date; Plex artist items counted its duplicate items, checked for its
merge action, in "Preview N" and dropped them; "Preview N" promised more than a tool's preview
limit (256 files, silently for Duplicate albums); Plex playlist repeats said every playlist
"needs your choice" and its Undo restored the newest removal of any playlist.

Everything is synthetic: fake tools and services, invented names.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from tests.ui.tool_pages import audit, idle, open_page, preview

from beatneat.ui.plex_playlist_repeats_tool import PlexPlaylistRepeatsTool
from beatneat.ui.tool_adapters_plex import MAX_ALBUM_GROUPS, AlbumDuplicatesTool, PlexArtistsTool
from beatneat.ui.tool_run import (
    STEP_PREVIEW,
    ApplyOutcome,
    AuditOutcome,
    PreviewOutcome,
    ToolFilter,
    ToolRow,
)
from beatneat.ui.write_confirmation import WriteConfirmationSpec


def _spec(title: str) -> WriteConfirmationSpec:
    return WriteConfirmationSpec(title=title, summary="", rows=(), steps=("Write.",))


class _Service:
    def __init__(self) -> None:
        self.previewed: list[tuple[str, ...]] = []


def _contains(row: ToolRow, words: str) -> bool:
    return words.casefold() in row.cells[0].casefold()


class _Tool:
    key = "example_tool"
    name = "Example tool"
    description = "A synthetic tool."
    help_topic = "tools"
    columns = ("Name",)
    why_column = "Why"
    noun = "file"
    cancellable = False
    has_full_tool = False
    takes_query = True
    preview_limit = 3
    filters = (
        ToolFilter("name", "Show only names containing", live=True, match=_contains),
        ToolFilter("folder", "Folder to audit"),
    )

    def __init__(self, names: Sequence[str] = ("Alpha", "Beta", "Gamma")) -> None:
        self.names = tuple(names)

    def audit(
        self,
        service: _Service,
        progress: Any,
        is_cancelled: Callable[[], bool],
        *,
        query: Any = None,
    ) -> AuditOutcome:
        rows = tuple(ToolRow(name.lower(), (name,), "why") for name in self.names)
        return AuditOutcome(rows=rows, headline="listed", read_note="", found=len(rows))

    def preview(self, service: _Service, rows: Sequence[ToolRow], query: Any = None) -> Any:
        service.previewed.append(tuple(row.key for row in rows))
        return PreviewOutcome(_spec("Write"), len(rows), "Ready.")

    def apply(self, service: _Service, preview: PreviewOutcome, progress: Any) -> ApplyOutcome:
        return ApplyOutcome("Wrote.", "op-1", preview.count)

    def undo(self, service: _Service, operation_id: str) -> str:
        return "Undone."

    def undo_spec(self, outcome: ApplyOutcome) -> WriteConfirmationSpec:
        return _spec("Undo")

    def choose(self, service: _Service, row: ToolRow, value: str) -> str:
        return ""


def test_undo_stays_in_view_while_a_new_preview_is_made(qtbot: Any) -> None:
    service = _Service()
    page, _specs = open_page(qtbot, service, _Tool())
    audit(qtbot, page, 3)
    preview(qtbot, page)
    page.apply()
    idle(qtbot, page, lambda: page.undo_button.isEnabled())

    page.set_checked(["alpha"])
    preview(qtbot, page)

    assert page.current_step() == STEP_PREVIEW
    assert page.undo_button.isVisible() and page.undo_button.isEnabled()


def test_typing_in_a_live_filter_keeps_the_preview_and_an_old_one_waits_with_its_reason(
    qtbot: Any,
) -> None:
    service = _Service()
    page, _specs = open_page(qtbot, service, _Tool())
    audit(qtbot, page, 3)
    preview(qtbot, page)
    live = page._filter_widgets["name"]

    live.setText("a")  # every name contains an "a": nothing checked is hidden
    assert page.apply_button.isVisible() and page.apply_button.isEnabled()

    live.setText("alp")  # two checked rows are hidden: the preview no longer matches
    assert page.apply_button.isVisible() and not page.apply_button.isEnabled()
    assert "preview again" in page.apply_button.toolTip()

    live.clear()
    assert page.apply_button.isEnabled()
    page._filter_widgets["folder"].setText("C:/Synthetic")  # an audit filter: out of date
    assert page.apply_button.isVisible() and not page.apply_button.isEnabled()


def test_preview_promises_no_more_than_the_tool_plans(qtbot: Any) -> None:
    service = _Service()
    page, _specs = open_page(qtbot, service, _Tool(("Alpha", "Beta", "Gamma", "Delta", "Echo")))
    audit(qtbot, page, 5)

    assert page.preview_button.text() == "Preview 3 files"
    assert "Preview plans the first 3 of these 5" in page.selection_label.text()
    page.set_checked(["alpha", "beta"])
    assert page.preview_button.text() == "Preview 2 files"
    assert "Preview plans" not in page.selection_label.text()


def test_the_plex_tools_declare_their_preview_limits() -> None:
    assert PlexArtistsTool.preview_limit == 256
    assert AlbumDuplicatesTool.preview_limit == MAX_ALBUM_GROUPS == 256


class _Artists:
    def __init__(self) -> None:
        self.repaired: list[list[str]] = []

    def audit_plex_artists(self, **_arguments: Any) -> dict[str, Any]:
        def item(key: str, repairable: bool, mergeable: bool) -> dict[str, Any]:
            return {
                "rating_key": key,
                "title": f"Example Artist {key}",
                "class": "duplicate_items" if mergeable else "title_differs",
                "repairable": repairable,
                "mergeable": mergeable,
                "track_count": 3,
            }

        items = [item("1", True, False), item("2", False, True), item("3", False, True)]
        return {
            "items": items,
            "total": 3,
            "summary": {"items": 3, "repairable_items": 1, "class_counts": {}},
        }

    def preview_plex_artist_repair(self, keys: list[str]) -> dict[str, Any]:
        self.repaired.append(keys)
        return {"items": [], "refused": []}


def test_plex_artist_items_counts_only_the_items_its_preview_repairs(qtbot: Any) -> None:
    service = _Artists()
    page, _specs = open_page(qtbot, service, PlexArtistsTool())
    audit(qtbot, page, 3)

    assert len(page.checked_rows()) == 3  # the duplicate items stay checked for the merge
    assert page.preview_button.text() == "Preview 1 artist item"
    page.set_checked(["2", "3"])
    assert not page.preview_button.isEnabled()

    page.set_checked(["1", "2", "3"])
    page.preview()
    idle(qtbot, page)
    assert service.repaired == [["1"]]


def test_duplicate_albums_says_when_it_plans_only_the_first_groups() -> None:
    class Albums:
        def preview_plex_album_consolidation(self, ids: list[str]) -> dict[str, Any]:
            self.ids = ids
            return {"groups": [], "refused": []}

    service = Albums()
    rows = [ToolRow(str(index), ("A",) * 6, "why") for index in range(MAX_ALBUM_GROUPS + 4)]
    outcome = AlbumDuplicatesTool().preview(service, rows)

    assert len(service.ids) == MAX_ALBUM_GROUPS
    assert any("planning the first 256 of 260" in line for line in outcome.lines)


class _Repeats:
    def __init__(self, receipt_key: str) -> None:
        self.receipt_key = receipt_key
        self.undone: list[str] = []

    def invoke(self, operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if operation.endswith(".audit"):
            return {
                "playlists": [
                    {"rating_key": "p1", "title": "Example Road Trip", "leaf_count": 12},
                    {"rating_key": "p2", "title": "Example Workout", "leaf_count": 30},
                ]
            }
        if operation.endswith(".history"):
            return {
                "changes": [
                    {
                        "id": "change-7",
                        "state": "EDITED",
                        "started": {
                            "kind": "remove",
                            "title": "Example Workout",
                            "playlist_key": self.receipt_key,
                        },
                    }
                ]
            }
        if operation.endswith(".undo"):
            self.undone.append(arguments["change_id"])
            return {"restored_count": 2}
        raise AssertionError(operation)


def test_playlist_repeats_waits_for_no_choice_and_undoes_only_the_selected_playlist(
    qtbot: Any,
) -> None:
    service = _Repeats("p2")
    page, specs = open_page(qtbot, service, PlexPlaylistRepeatsTool())
    audit(qtbot, page, 2)

    # Nothing is checked, and no playlist "needs your choice".
    assert page.checked_rows() == []
    assert "need your choice" not in page.selection_label.text()
    assert "Needs your choice" not in page.table.item(0, page.table.columnCount() - 1).text()

    # The newest removal belongs to the second playlist: Undo waits until it is selected.
    page.table.selectRow(0)
    assert page.undo_button.isVisible() and not page.undo_button.isEnabled()
    assert page.undo_button.toolTip() == "Select “Example Workout” to undo its last change."
    page.undo()
    assert service.undone == [] and specs == []

    page.table.selectRow(1)
    assert page.undo_button.isEnabled()
    page.undo()
    idle(qtbot, page, lambda: service.undone == ["change-7"])
    assert specs[0].scope == "Example Workout"


class _JRiverJournal:
    """JRiver's service with one journaled repair that Undo can still put back."""

    def __init__(self) -> None:
        self.undone: list[str] = []

    def invoke(self, operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if operation.endswith("repair.preview"):
            return {"items": [], "counts": {}, "smartlists": []}
        if operation.endswith("journal"):
            return {
                "repairs": [
                    {
                        "operation_id": "jr-1",
                        "follow_ups": [{"state": "COMPLETED"}],
                        "playlists": [{}],
                    }
                ]
            }
        if operation.endswith("repair.undo"):
            self.undone.append(arguments["operation_id"])
            return {"undone_count": 1}
        raise AssertionError(operation)


def test_auditing_again_keeps_a_working_undo_for_a_journaled_change(qtbot: Any) -> None:
    from beatneat.ui.jriver_playlists_tool import JRiverPlaylistsTool

    service = _JRiverJournal()
    page, specs = open_page(qtbot, service, JRiverPlaylistsTool())
    for _ in range(2):
        page.audit()
        idle(qtbot, page, lambda: page._audit_summary is not None)
        assert page.undo_button.isVisible() and page._applied is not None

    page.undo()
    idle(qtbot, page)

    assert specs and service.undone == ["jr-1"]
