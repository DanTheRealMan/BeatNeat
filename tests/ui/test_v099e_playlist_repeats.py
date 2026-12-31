"""0.9.9: Plex playlist repeats on the redesigned page.

The check reads every playlist and counts its repeats; one playlist is ticked to change, after a
question that names each entry; Restore belongs to that playlist and stays reachable; a server
that is not ready says what to do. Driven against a fake automation service.
"""

from __future__ import annotations

import threading
from typing import Any

import pytest
from PySide6.QtCore import Qt
from tests.ui.tool_pages import apply, cell, headers, idle, log, open_page, run_menu_action

from beatneat.application.plex_integration import PlexIntegrationError
from beatneat.application.plex_playlist_repeat_writer import MAX_REPEAT_EDIT_ENTRIES
from beatneat.automation.plex_playlist_repeats import UNVERIFIED, WRITE_DISABLED
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui import review_messages as msg
from beatneat.ui.plex_playlist_repeats_tool import PlexPlaylistRepeatsTool
from beatneat.ui.tool_common import mapping
from beatneat.ui.tool_model import PreviewOutcome
from beatneat.ui.tool_page_view import on_new_page
from beatneat.ui.tool_run import ToolRunPage
from beatneat.ui.tool_run_labels import adapter_text
from beatneat.ui.tool_steps import PAGE_DONE

_PREFIX = "plex.playlists.repeats."


class Service:
    """Three playlists: one with two repeated tracks, one with one, one without."""

    def __init__(self, *, reason: str | None = None, keep: str = "first") -> None:
        self.reason, self.keep = reason, keep
        self.orders = {
            "10": ("Harbor Mix", ["a", "b", "a", "c", "b", "a"]),
            "20": ("Night Drive", ["d", "d"]),
            "30": ("Slow Sunday", ["e", "f"]),
        }
        self.unread: set[str] = set()
        self.receipts: list[dict[str, Any]] = []
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.threads: set[int] = set()
        self.hold: threading.Event | None = None
        self.result: dict[str, Any] = {"status": "removed"}

    def called(self, name: str) -> list[dict[str, Any]]:
        return [arguments for call, arguments in self.calls if call == name]

    def _report(self, key: str) -> dict[str, Any]:
        title, tracks = self.orders[key]
        before = [
            {
                "playlist_item_id": int(key) * 100 + position,
                "position": position,
                "rating_key": track,
                "title": f"Song {track.upper()}",
                "artist": "Ferry Lights",
            }
            for position, track in enumerate(tracks, start=1)
        ]
        decisions: list[dict[str, Any]] = []
        removed: set[int] = set()
        for track in dict.fromkeys(tracks):
            places = [row for row in before if row["rating_key"] == track]
            if len(places) > 1:
                kept = places[0] if self.keep == "first" else places[-1]
                gone = [row for row in places if row is not kept]
                removed |= {row["playlist_item_id"] for row in gone}
                decisions.append({"rating_key": track, "kept": kept, "removed": gone})
        after = [row for row in before if row["playlist_item_id"] not in removed]
        reason = self.reason if decisions else "This playlist has no repeated Plex tracks."
        return {
            "playlist": {"title": title, "rating_key": key},
            "keep": self.keep,
            "before": before,
            "after": [{**row, "position": place} for place, row in enumerate(after, start=1)],
            "decisions": decisions,
            "remove_count": len(removed),
            "removal_available": reason is None,
            "reason": reason,
            "plan_id": f"plan-{key}",
        }

    def invoke(self, operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
        name = operation.removeprefix(_PREFIX)
        self.threads.add(threading.get_ident())
        self.calls.append((name, arguments))
        if name == "audit" and not arguments:
            return {
                "playlists": [
                    {"title": title, "rating_key": key, "leaf_count": len(tracks)}
                    for key, (title, tracks) in self.orders.items()
                ]
            }
        if name == "history":
            return {"changes": self.receipts}
        if name == "preview":
            if self.hold is not None:
                assert self.hold.wait(20)
            if arguments["playlist_key"] in self.unread:
                raise PlexIntegrationError("Plex did not answer.")
            return self._report(arguments["playlist_key"])
        if name == "prepare":
            return {"confirmation_id": "confirmed"}
        if name == "undo":
            [receipt] = [row for row in self.receipts if row["id"] == arguments["change_id"]]
            assert receipt["state"] == "EDITED", "restored twice"
            receipt["state"] = "UNDONE"
            started = receipt["started"]
            self.orders[started["playlist_key"]] = (started["title"], receipt["before"])
            return {"restored_count": 3}
        if name == "audit":
            report = self._report(arguments["playlist_key"])
            return {"entries": report["before"], "repeat_groups": [{"rating_key": "a"}]}
        raise AssertionError(operation)

    def execute_plex_playlist_repeats(
        self, key: str, confirmation_id: str, *, progress: Any, is_cancelled: Any
    ) -> dict[str, Any]:
        self.calls.append(("execute", {"key": key, "confirmation_id": confirmation_id}))
        report = self._report(key)
        if self.result["status"] == "stopped":  # after the first entry
            last = report["decisions"][0]["removed"][-1]
            report["after"] = [
                row
                for row in report["before"]
                if row["playlist_item_id"] != last["playlist_item_id"]
            ]
            report["remove_count"] = 1
        kept = {row["playlist_item_id"] for row in report["after"]}
        title, tracks = self.orders[key]
        places = [row["playlist_item_id"] for row in report["before"]]
        self.orders[key] = (
            title,
            [track for track, place in zip(tracks, places, strict=True) if place in kept],
        )
        change = f"change-{len(self.receipts) + 1}"
        self.receipts.insert(
            0,
            {
                "id": change,
                "state": "EDITED",
                "started": {"kind": "remove", "title": title, "playlist_key": key},
                "before": tracks,
            },
        )
        return {"removed_count": report["remove_count"], "change_id": change, **self.result}


def checked(qtbot: Any, service: Any, **more: Any) -> tuple[ToolRunPage, list[Any]]:
    page, specs = open_page(qtbot, service, PlexPlaylistRepeatsTool(), **more)
    page.audit_button.click()
    idle(qtbot, page, lambda: page._audit_summary is not None)
    return page, specs


def listed(page: ToolRunPage) -> list[str]:
    return [cell(page, row, 1) for row in range(page.table.rowCount())]


def test_open_from_playlist_editor_selects_the_exact_key_without_writing(qtbot: Any) -> None:
    service = Service()
    page, specs = open_page(qtbot, service, PlexPlaylistRepeatsTool(focus_key="20"))
    page.audit_button.click()
    idle(qtbot, page, lambda: page._audit_summary is not None)
    assert page._selected_row().key == "20"
    assert not specs and not service.called("prepare")


def test_the_check_reads_every_playlist_and_counts_the_repeats(qtbot: Any) -> None:
    service = Service()
    page, _specs = checked(qtbot, service)
    assert on_new_page(page.adapter)
    assert threading.get_ident() not in service.threads
    assert [call["playlist_key"] for call in service.called("preview")] == ["10", "20", "30"]
    chips = page._view.chips["show"]
    assert (chips.count("repeats"), chips.count("none")) == (2, 1)
    assert "2 playlists have repeats" in page._view.shell.summary.headline_label.text()
    assert "3 playlists read" in page._view.shell.summary.note_label.text()
    assert headers(page)[1:] == ["Playlist", "Tracks", "Repeats", "After"]
    assert listed(page) == ["Harbor Mix", "Night Drive"]
    assert [cell(page, 0, column) for column in (2, 3, 4)] == ["6", "3", "3 entries stay"]
    # Nothing is ticked, and nothing "needs a choice".
    assert not page.checked_rows() and not any(row.needs_choice for row in page.rows)
    chips.buttons["none"].click()
    assert listed(page) == ["Slow Sunday"] and cell(page, 0, 3) == "none"


def test_the_detail_names_the_places_and_which_entry_stays(qtbot: Any) -> None:
    page, _specs = checked(qtbot, Service())
    adapter = page.adapter
    assert adapter is not None
    why = adapter.why(page.rows[0])
    assert why.text == "3 entries repeat a track that is in this playlist already."
    assert why.facts == (
        ("Ferry Lights · Song A", "Stays at place 1. Removed at places 3, 6."),
        ("Ferry Lights · Song B", "Stays at place 2. Removed at place 5."),
    )
    assert "The first entry stays." in why.note
    last, _more = checked(qtbot, Service(keep="last"))
    assert last.adapter is not None
    assert "The last entry stays." in last.adapter.why(last.rows[0]).note


def test_one_ticked_playlist_is_changed_and_restored(qtbot: Any) -> None:
    service = Service()
    page, specs = checked(qtbot, service)
    assert page.apply_button.text() == "Remove repeats…"
    apply(qtbot, page, ["10"])
    assert [call["key"] for call in service.called("execute")] == ["10"]
    assert service.called("prepare") == [{"playlist_key": "10", "plan_id": "plan-10"}]
    [spec] = specs
    assert spec.kind == "remove" and spec.scope == "Harbor Mix" and len(spec.rows) == 3
    assert page.current_step() == PAGE_DONE
    assert "Removed 3 repeats from Harbor Mix." in page.message_label.text()
    chips = page._view.chips["show"]
    assert chips.count("repeats") == 1 and chips.count("none") == 2
    assert listed(page) == ["Night Drive"]
    assert page.undo_button.isVisible() and page.undo_button.text() == "Undo"
    assert page.undo_button.isEnabled()
    page.undo_button.click()
    idle(qtbot, page, lambda: bool(service.called("undo")))
    assert service.called("undo") == [{"change_id": "change-1"}]
    assert specs[-1].scope == "Harbor Mix"
    assert "Put 3 repeats back at their places." in page.message_label.text()
    # Only that playlist was read again: for the plan, after the change and after Restore.
    read = [call["playlist_key"] for call in service.called("preview")]
    assert read == ["10", "20", "30", "10", "10", "10"]
    assert len([call for call in service.called("audit") if not call]) == 1
    chips.buttons["repeats"].click()
    assert cell(page, 0, 4) == "3 entries stay"
    assert not page._view.shell.bar.all_button.isVisible()


def test_a_passed_test_ends_only_the_wait_for_the_test() -> None:
    """The other reasons stay: a list that is too long can't be changed after the test either."""

    class Tested(Service):
        def invoke(self, operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
            if operation.endswith("verify.execute"):
                return {"status": "verified"}
            return super().invoke(operation, arguments)

    service = Tested()
    service.reason = UNVERIFIED
    service.orders["20"] = ("Night Drive", ["a"] * (MAX_REPEAT_EDIT_ENTRIES + 1))
    tool = PlexPlaylistRepeatsTool()

    def notes() -> list[str]:
        return [tool.why(row).note for row in rows if mapping(row.payload).get("repeats")]

    rows = tool.audit(service, lambda *_: None, lambda: False).rows
    short, long = notes()
    assert "Test Plex" in short and "Test Plex" in long
    service.reason = "This playlist has too many entries."
    rows = [rows[0], *tool.recheck(service, ["20"], lambda *_: None, lambda: False)]
    before = notes()[1]
    outcome = tool.apply_action(
        service, "verify", PreviewOutcome(None, 1, "", context=("10", "token")), lambda *_: None
    )
    assert outcome.message == "Plex can put repeats back. You can remove repeats now."
    short, long = notes()
    assert "Test Plex" not in short
    assert long == before and f"{MAX_REPEAT_EDIT_ENTRIES:,}" in long


def test_clicking_a_second_playlist_replaces_the_first_tick(qtbot: Any) -> None:
    from PySide6.QtCore import Qt

    page, _ = checked(qtbot, Service())
    page.set_checked(["10"])
    page.table.item(1, 0).setCheckState(Qt.CheckState.Checked)
    assert [row.key for row in page.checked_rows()] == ["20"]
    assert page._selected_row().key == "20"
    assert page._view.why.title.text() == "Night Drive"


def test_playlist_choice_follows_radio_title_and_return_to_the_list(qtbot: Any) -> None:
    from PySide6.QtCore import Qt

    page, _ = checked(qtbot, Service())
    chips = page._view.chips["show"]
    chips.buttons["none"].click()
    chips.buttons["repeats"].click()
    page.table.item(1, 0).setCheckState(Qt.CheckState.Checked)
    assert page._view.why.title.text() == "Night Drive"
    page.table.selectRow(0)
    assert [row.key for row in page.checked_rows()] == ["10"]
    assert page._view.why.title.text() == "Harbor Mix"
    chips.buttons["none"].click()
    assert not page.apply_button.isEnabled()
    chips.buttons["repeats"].click()
    assert page._selected_row().key == "10"
    assert page._view.why.title.text() == "Harbor Mix"
    page.set_filter_values({"find": "Night"})
    page.table.selectRow(0)
    page.set_filter_values({"find": ""})
    assert [row.key for row in page.checked_rows()] == ["20"]
    assert page._view.why.title.text() == "Night Drive"


def test_two_ticked_playlists_are_refused_before_anything_changes(qtbot: Any) -> None:
    service = Service()
    page, specs = checked(qtbot, service)
    apply(qtbot, page, ["10", "20"])
    assert "Tick one playlist." in page.message_label.text()
    assert not specs and not service.called("prepare") and not service.called("execute")


def test_a_declined_question_changes_nothing_and_keeps_the_tick(qtbot: Any) -> None:
    service = Service()
    page, specs = checked(qtbot, service, confirm=lambda _spec: False)
    apply(qtbot, page, ["20"])
    assert len(specs) == 1 and not service.called("execute")
    assert [row.key for row in page.checked_rows()] == ["20"]


def test_verify_and_remove_label_is_localized_once_after_audit() -> None:
    tool = PlexPlaylistRepeatsTool()
    tool.audit(Service(reason=UNVERIFIED), lambda *_: None, lambda: False)
    source = tool.apply_text
    assert source == "Test Plex and remove repeats…"
    with using_catalog(load_catalog("pseudo")):
        # Like the other fixed labels, the adapter supplies the same source in every language.
        assert tool.apply_text == source
        assert adapter_text(tool, tool.apply_text) == msg.PLEX_REPEATS_TEST() != source


def test_a_server_that_is_not_ready_says_what_to_do(qtbot: Any) -> None:
    for reason, words in (
        (WRITE_DISABLED, "Turn on “Allow removing repeats from Plex playlists” in Settings."),
        ("Repeat removal needs the identity.", "Plex did not say which server"),
    ):
        service = Service(reason=reason)
        page, specs = checked(qtbot, service)
        assert words in page._view.shell.summary.note_label.text()
        assert page.adapter is not None and words in page.adapter.why(page.rows[0]).note
        apply(qtbot, page, ["10"])
        assert words in page.message_label.text() and not specs
    words = "Test Plex"
    page, _specs = checked(qtbot, Service(reason=UNVERIFIED))
    page.set_checked(["10"])
    assert words in page.apply_button.text() and page.apply_button.isEnabled()
    assert page.adapter is not None and words in page.adapter.why(page.rows[0]).note


def test_a_playlist_plex_does_not_return_is_named_and_the_rest_is_read(qtbot: Any) -> None:
    service = Service()
    service.unread = {"20"}
    page, _specs = checked(qtbot, service)
    # Nobody knows its repeats, so it is in neither list; one click shows it.
    assert listed(page) == ["Harbor Mix"]
    page._view.shell.summary.open_button.click()
    assert listed(page) == ["Night Drive"]
    assert cell(page, 0, 4) == "Left out: Could not be read" and not page.rows[1].selectable
    assert page.adapter is not None
    assert "Plex did not answer." in page.adapter.why(page.rows[1]).text
    assert page._view.chips["show"].count("repeats") == 1


def test_a_stopped_check_says_so_and_a_new_one_reads_all(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("beatneat.ui.tool_run.ask_cancel", lambda *_a, **_k: True)
    service = Service()
    service.hold = threading.Event()
    page, _specs = open_page(qtbot, service, PlexPlaylistRepeatsTool())
    page.audit_button.click()
    qtbot.waitUntil(lambda: bool(service.called("preview")), timeout=10_000)
    page.cancel_button.click()
    service.hold.set()
    idle(qtbot, page)
    assert len(service.called("preview")) == 1
    page.audit_button.click()
    idle(qtbot, page, lambda: len(page.rows) == 3)
    assert page._view.chips["show"].count("repeats") == 2


def test_a_change_plex_did_not_confirm_is_a_problem_with_its_restore(qtbot: Any) -> None:
    service = Service()
    service.result = {"status": "interrupted", "removed_count": 1, "reason": "Plex said no."}
    page, _specs = checked(qtbot, service)
    apply(qtbot, page, ["10"])
    assert "Plex did not confirm the change." in page.message_label.text()
    assert "Plex said no." in log(page)
    page.select_key("10")
    assert page.undo_button.isVisible()


def test_a_change_that_ended_before_its_first_entry_starts_with_a_word(qtbot: Any) -> None:
    service = Service()
    service.result = {"status": "interrupted", "removed_count": 0, "reason": ""}
    page, _specs = checked(qtbot, service)
    apply(qtbot, page, ["10"])
    assert page.message_label.text() == (
        "Removed 0 repeats from Harbor Mix. Plex did not confirm the change. Check again, then "
        "restore what is missing."
    )


def restore(qtbot: Any, page: ToolRunPage) -> None:
    run_menu_action(qtbot, page, "restore")
    idle(qtbot, page)


def test_each_changed_playlist_keeps_its_own_restore(qtbot: Any) -> None:
    service = Service()
    page, specs = checked(qtbot, service)
    [action] = [entry for entry in page.adapter.actions if entry.key == "restore"]
    assert not any(action.applies(row) for row in page.rows)
    apply(qtbot, page, ["10"])
    page.set_checked(["20"])
    page.apply_button.click()
    idle(qtbot, page, lambda: len(service.called("execute")) == 2)
    # The bar restores the newest one; More the one before it.
    assert [row.key for row in page.rows if action.applies(row)] == ["10"]
    page._view.chips["show"].buttons["none"].click()
    page.select_key("10")
    restore(qtbot, page)
    assert specs[-1].scope == "Harbor Mix" and specs[-1].kind == "change"
    assert service.called("undo") == [{"change_id": "change-1"}]
    assert "Put 3 repeats back at their places." in page.message_label.text()
    rows = {row.key: row for row in page.rows}
    assert rows["10"].payload["repeats"] == 3 and not rows["10"].payload["restorable"]
    # The bar still has its own.
    page.select_key("20")
    page.undo_button.click()
    idle(qtbot, page, lambda: len(service.called("undo")) == 2)
    assert service.called("undo")[1] == {"change_id": "change-2"}
    assert not any(row.payload["restorable"] for row in page.rows)


def test_two_changes_of_one_playlist_are_restored_newest_first() -> None:
    service = Service()
    service.result = {"status": "stopped"}
    adapter = PlexPlaylistRepeatsTool()
    row = adapter.audit(service, lambda *_args: None, lambda: False).rows[0]
    for _turn in range(2):
        adapter.apply(service, adapter.preview(service, [row]), lambda *_args: None)
    adapter.undo(service, "change-2")
    [row] = adapter.recheck(service, ["10"], lambda *_args: None, lambda: False)
    assert row.payload["restorable"] and row.payload["repeats"] == 2
    [action] = [entry for entry in adapter.actions if entry.key == "restore"]
    assert action.applies is not None and action.applies(row)
    plan = adapter.run_action(service, "restore", [row], {})
    assert isinstance(plan, PreviewOutcome) and plan.context == "change-1"


def test_a_removal_stopped_after_one_entry_is_not_done(qtbot: Any) -> None:
    service = Service()
    adapter = PlexPlaylistRepeatsTool()
    rows = adapter.audit(service, lambda *_args: None, lambda: False).rows
    service.result = {"status": "stopped"}
    plan = adapter.preview(service, [rows[0]])
    outcome = adapter.apply(service, plan, lambda *_args: None)
    assert outcome.message == "Removed 1 repeat from Harbor Mix. Stopped. The other repeats stay."
    service.calls.clear()
    [left] = adapter.recheck(service, ["10"], lambda *_args: None, lambda: False)
    assert left.selectable and left.payload["repeats"] == 2 and left.payload["restorable"]
    # The one playlist and the journal, never the list or another playlist.
    assert [name for name, _arguments in service.calls] == ["history", "preview"]


def test_more_reads_the_full_order(qtbot: Any) -> None:
    service = Service()
    page, _specs = checked(qtbot, service)
    page.select_key("10")
    run_menu_action(qtbot, page, "ordered_audit")
    idle(qtbot, page, lambda: "Read 6 Plex playlist entries" in page.message_label.text())
    assert "Ferry Lights · Song C" in log(page)


def test_the_keyboard_alone_checks_ticks_and_applies(qtbot: Any) -> None:
    service = Service()
    page, _specs = open_page(qtbot, service, PlexPlaylistRepeatsTool())
    page.audit_button.setFocus()
    qtbot.keyClick(page.audit_button, Qt.Key.Key_Space)
    idle(qtbot, page, lambda: page._audit_summary is not None)
    page.table.setFocus()
    page.table.setCurrentCell(1, 0)
    qtbot.keyClick(page.table, Qt.Key.Key_Space)
    page.apply_button.setFocus()
    qtbot.keyClick(page.apply_button, Qt.Key.Key_Space)
    idle(qtbot, page, lambda: bool(service.called("execute")))
    assert service.called("execute")[0]["key"] == "20"
