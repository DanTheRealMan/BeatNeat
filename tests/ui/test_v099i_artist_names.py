"""0.9.9: Artist names on the redesigned page.

Every spelling is a chip on its row and a radio button in the detail pane. A pick stays on the
page: nothing is saved or read again before Apply, so it works in a window that only reads. Apply
saves the picks of the ticked artists as the person's own choices, plans, asks once and writes.
The writes run against the synthetic library of the automation tests; no real file is touched.
"""

from __future__ import annotations

import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QCheckBox, QComboBox, QLineEdit
from tests.ui.tool_pages import apply, idle, log, open_page, row_of, run_menu_action
from tests.unit.automation import test_artist_alphabet_service as alphabet
from tests.unit.automation.test_v0746_artist_names import _library, write_mp3
from tests.unit.automation.test_v0748_artist_unify_isolation import (
    POISON,
    _acdc,
    _add_acdc,
    _failing_writes,
)

from beatneat.automation.artist_name_operations import (
    ArtistNameOperations,
    invalidate_artist_name_model_cache,
)
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.domain.artist_names import artist_spelling_key
from beatneat.ui.artist_names_panel import ArtistNamesPanel, chip_boxes
from beatneat.ui.artist_names_tool import ArtistNamesTool, Spelling, artist_of, as_shown
from beatneat.ui.release_ids_tool import ReleaseIdsTool
from beatneat.ui.tool_page_view import on_new_page
from beatneat.ui.tool_run import ToolRunPage
from beatneat.ui.tool_server_service import ToolServerService
from beatneat.ui.tool_steps import PAGE_DONE, PAGE_REVIEW


@pytest.fixture(autouse=True)
def _fresh() -> None:
    invalidate_artist_name_model_cache()


def _artist(
    spellings: dict[str, int],
    *,
    source: str | None = "plex",
    classes: tuple[str, ...] = ("auto",),
    aliases: dict[str, int] | None = None,
    **more: Any,
) -> dict[str, Any]:
    """One artist as the service describes it; its first spelling is the one in use."""

    names = list(spellings)
    canonical = names[0] if source else None
    total, extra = sum(spellings.values()), sum((aliases or {}).values())
    key = artist_spelling_key(names[0])
    return {
        "identity_id": f"k:{key}",
        "key": key,
        "name": names[0],
        "canonical": canonical,
        "canonical_source": source,
        "status": "ok" if source else "needs_decision",
        "reasons": [],
        "classes": list(classes),
        "files_to_change": total - spellings[names[0]] if source else 0,
        "alternatives": {},
        "spellings": [
            {"value": name, "files": files * 2, "canonical": name == canonical}
            for name, files in spellings.items()
        ],
        "files_by_spelling": {
            name: {
                "files": files,
                "to_change": total - files,
                "to_change_with_review": total - files + extra,
            }
            for name, files in {**spellings, "": 0}.items()
        },
        "variants": [
            {"class": "review", "field": "artist", "value": name, "files": files, "target": None}
            for name, files in (aliases or {}).items()
        ],
        "plex_artists": [],
        "musicbrainz_evidence": [],
        **more,
    }


_MARA = _artist(
    {"Mara Quill": 212, "mara quill": 9, "MARA QUILL": 3},
    alternatives={"plex": "Mara Quill", "musicbrainz": "Mara Quill", "majority": "Mara Quill"},
    plex_artists=[
        {"title": "Mara Quill", "role": "canonical"},
        {"title": "mara quill", "role": "duplicate"},
    ],
    musicbrainz_evidence=[{"artist_id": "a" * 36, "files": 200}],
    variants=[
        {
            "class": "featured",
            "field": "artist",
            "value": "mara quill ft. Ode",
            "files": 2,
            "target": "Mara Quill feat. Ode",
            "kinds": ["featured"],
        }
    ],
)
_STATIC = _artist({"Northbound Static": 140, "NORTHBOUND STATIC": 31}, source="majority")
_JUNO = _artist(
    {"Juno & The Tides": 41, "Juno and the Tides": 5},
    source=None,
    classes=("needs_decision",),
    reasons=["several_plex_artists"],
)
_SOL = _artist({"Sol Rios": 8}, classes=("review",), aliases={"Sól Ríos": 2})
_BOTH = _artist(
    {"Cassia Bloom": 88, "cassia bloom": 3}, classes=("auto", "review"), aliases={"C. Bloom": 4}
)
_TWO = _artist({"Harbor": 5, "HARBOR": 2}, source=None, classes=("keep_separate",)) | {
    "status": "keep_separate"
}
_ALL = [_MARA, _STATIC, _JUNO, _SOL, _BOTH, _TWO]


class _Service:
    """Answers the operations with the given artists and records what the page asked for."""

    def __init__(self, items: list[dict[str, Any]], **answers: Any) -> None:
        self.items, self.answers = items, answers
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.overrides: dict[str, str] = {}

    def called(self, name: str) -> list[dict[str, Any]]:
        return [kwargs for call, kwargs in self.calls if call == name]

    def audit_artist_names(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("audit", kwargs))
        kwargs["progress"](1, 4, "library")
        items = [
            {**item, "canonical": chosen, "canonical_source": "user_override", "status": "ok"}
            if (chosen := self.overrides.get(item["identity_id"]))
            else item
            for item in self.items
        ]
        return {
            "items": items,
            "total": len(items),
            "next_offset": None,
            "filtered_summary": {"files_with_auto_or_featured_change": 46},
            "sources": self.answers.get(
                "sources", {"library_rows": 18_402, "plex": {"status": "read"}}
            ),
        }

    def _artist_names(self) -> _Service:
        return self

    def looked_up(self, text: str, **_more: Any) -> dict[str, Any]:
        return {
            "right": [],
            "other": [],
            "near": (),
            **self.answers.get("looked_up", {}).get(text, {}),
        }

    def set_artist_name_override(self, value: str, *, identity_id: str) -> dict[str, Any]:
        self.calls.append(("choose", {"value": value, "identity_id": identity_id}))
        self.overrides[identity_id] = value
        return {}

    def preview_artist_name_unify(self, **kwargs: Any) -> dict[str, Any]:
        """One file of each artist, and the merges of what Plex lists beside its spelling."""

        self.calls.append(("preview", kwargs))
        files, decisions, merges = [], [], []
        for index, identity in enumerate(kwargs["identity_ids"]):
            item = next(item for item in self.items if item["identity_id"] == identity)
            canonical = self.overrides.get(identity) or item["canonical"]
            names = [entry["value"] for entry in (*item["spellings"], *item["variants"])]
            path = f"M:/Music/{index}"
            # An artist whose files agree has none to change.
            files += [
                {
                    "path": f"{path}.mp3",
                    "target_path": f"{path}{' new' if index == 0 else ''}.mp3",
                    "changes": [
                        {
                            "field": "album_artist",
                            "from": name,
                            "to": canonical,
                            "identity_id": identity,
                        }
                    ],
                }
                for name in names
                if name != canonical
            ][:1]
            decisions.append({"identity_id": identity, "canonical": canonical})
            joined = [
                {"track_count": 2, **entry}
                for entry in item["plex_artists"]
                if entry["title"] != canonical
            ]
            if joined and kwargs["merge_plex_artists"]:
                merges.append(
                    {"identity_id": identity, "canonical": canonical, "duplicate_items": joined}
                )
        plan = {
            "confirmation_id": "c" * 64,
            "files": files,
            "canonical_decisions": decisions,
            "rename_count": 1,
            "plex_artist_merges_planned": merges,
            **self.answers.get("preview", {}),
        }
        for change in self.answers.get("changed", ()):
            change(plan)  # what is no longer as the check found it
        self.planned = plan["files"]
        return plan

    def execute_artist_name_unify(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("execute", kwargs))
        return {
            "status": "completed",
            "operation_id": "u" * 32,
            "files": self.planned,
            "file_count": 2,
            "rename_count": 1,
            "plex_artist_merges": [{"outcome": "verified"}],
            **self.answers.get("execute", {}),
        }


def _checked(qtbot: Any, service: Any, **more: Any) -> tuple[ToolRunPage, list[Any]]:
    page, specs = open_page(qtbot, service, ArtistNamesTool(), **more)
    # Exercise the merge workflow with the person opting in.
    page.findChild(QCheckBox, "toolRunOption_plex").setChecked(True)
    page.audit_button.click()
    idle(qtbot, page, lambda: page._audit_summary is not None)
    return page, specs


def _panel(page: ToolRunPage) -> ArtistNamesPanel:
    assert isinstance(page.picture_panel, ArtistNamesPanel)
    return page.picture_panel


def _chips(page: ToolRunPage) -> dict[str, int | None]:
    assert page._view is not None
    chips = page._view.chips["show"]
    return {chip.value: chips.count(chip.value) for chip in chips.chips}


def _pick(qtbot: Any, page: ToolRunPage, key: str, spelling: str) -> None:
    """Click a chip on its row, as a person does."""

    index = page.table.model().index(row_of(page, key), 1)
    page.table.scrollTo(index)
    # The columns take the room of the window a moment after the list is filled.
    qtbot.waitUntil(lambda: spelling in _boxes(page, key))
    boxes = _boxes(page, key)
    qtbot.mouseClick(page.table.viewport(), Qt.MouseButton.LeftButton, pos=boxes[spelling])
    qtbot.waitUntil(
        lambda: artist_of(next(row for row in page.rows if row.key == key)).used == spelling
    )


def _boxes(page: ToolRunPage, key: str) -> dict[str, QPoint]:
    from PySide6.QtWidgets import QStyleOptionViewItem

    index = page.table.model().index(row_of(page, key), 1)
    option = QStyleOptionViewItem()
    option.rect, option.font = page.table.visualRect(index), page.table.font()
    boxes, _more, _hidden = _panel(page).delegate.boxes(option, index)
    return {spelling.name: box.center() for box, spelling in boxes}


# The check --------------------------------------------------------------------------------------


def test_the_check_reads_everything_once_and_the_chips_count_it(qtbot: Any) -> None:
    service = _Service(_ALL)
    page, _specs = open_page(qtbot, service, ArtistNamesTool())
    assert on_new_page(page.adapter) and not page.more_button.isHidden()
    assert isinstance(page.findChild(QLineEdit, "toolRunFilter_query"), QLineEdit)
    assert page.option("include_review") and not page.option("plex")
    header = page._view.shell.header.touches
    assert "plex" not in header.touches
    page.findChild(QCheckBox, "toolRunOption_plex").setChecked(True)
    assert "plex" in header.touches
    page.set_filter_values({"query": "ma"})
    classes = page.findChild(QComboBox, "toolRunFilter_artist_class")
    assert isinstance(classes, QComboBox) and classes.count() == 4
    page.audit_button.click()
    idle(qtbot, page, lambda: page._audit_summary is not None)
    (audit,) = service.called("audit")
    assert audit["whole"] is True and audit["query"] == "ma" and audit["classes"] is None
    assert page.headline_label.text() == "5 artists are spelled more than one way"
    # The page keeps this line after a write, so it does not say that nothing was written.
    assert page.note_label.text().endswith(
        "At the last check, 52 files needed changes · Read 18,402 files and Plex · "
        "1 artist stays as it is"
    )
    assert _chips(page) == {"": 6, "ready": 2, "choice": 3, "alias": 2, "separate": 1}
    # Only an artist whose spelling is known and whose change can be undone is ticked.
    assert {row.key for row in page.checked_rows()} == {_STATIC["identity_id"]}
    assert page.apply_button.text() == "Unify 1 artist…"
    assert page.current_step() == PAGE_REVIEW


def test_plex_only_rows_are_ready_only_when_merging_is_chosen(qtbot: Any) -> None:
    item = _artist(
        {"Linden": 4},
        classes=(),
        plex_artists=[{"title": "linden", "role": "duplicate"}],
    )
    page, _specs = _checked(qtbot, _Service([item, _SOL]))
    merge = page.findChild(QCheckBox, "toolRunOption_plex")
    merge.setChecked(False)
    assert "plex" not in page._view.shell.header.touches.touches
    assert _chips(page)["ready"] == 0
    assert _chips(page)["choice"] == 1
    merge.setChecked(True)
    assert _chips(page)["ready"] == 1 and not page.checked_rows()


def test_a_named_check_cannot_clear_an_artist_when_plex_did_not_answer(qtbot: Any) -> None:
    sources = {"library_rows": 3, "plex": {"status": "error"}}
    page, _ = open_page(qtbot, _Service([], sources=sources), ArtistNamesTool())
    page.set_filter_values({"query": "Linden"})
    page.audit_button.click()
    idle(qtbot, page, lambda: page._audit_summary is not None)
    assert page.headline_label.text() == "Plex could not be read"
    assert "Plex could not be read" not in page.note_label.text()


def test_a_row_shows_its_spellings_files_and_who_chose(qtbot: Any) -> None:
    page, _specs = _checked(qtbot, _Service(_ALL))
    row = row_of(page, _MARA["identity_id"])
    cells = [page.table.item(row, column) for column in range(1, 4)]
    assert [cell.text() for cell in cells] == ["Mara Quill", "12", "Plex · merges in Plex"]
    assert cells[0].data(Qt.ItemDataRole.AccessibleTextRole) == (
        "Mara Quill · 212 files; mara quill · 9 files; MARA QUILL · 3 files is used"
    )
    waiting = page.table.item(row_of(page, _JUNO["identity_id"]), 3)
    assert waiting.text() == "Needs your choice: Plex knows more than one"
    apart = page.table.item(row_of(page, _TWO["identity_id"]), 3)
    assert apart.text() == "Left out: Different artists"


def test_an_artist_that_is_kept_separate_offers_nothing_to_pick(qtbot: Any) -> None:
    page, _specs = _checked(qtbot, _Service(_ALL))
    key = _TWO["identity_id"]
    page.select_key(key)
    panel = _panel(page)
    assert panel.spellings.buttons == [] and panel.inspector.buttons == []
    assert panel.inspector.why.text.startswith("Plex or MusicBrainz lists these as different")
    panel.pick(key, "HARBOR")
    page.table.setFocus()
    qtbot.keyClick(page.table, Qt.Key.Key_Right)
    qtbot.keyClick(page.table, Qt.Key.Key_Space)
    assert page.adapter.picks == {} and key not in {row.key for row in page.checked_rows()}


def test_a_failed_plex_read_is_said_and_nothing_found_reads_as_such(qtbot: Any) -> None:
    sources = {"library_rows": 3, "plex": {"status": "error", "message": "Plex is offline."}}
    page, _specs = _checked(qtbot, _Service([], sources=sources))
    assert page.headline_label.text() == "No spelling to change in the 3 files checked"
    assert "Read 3 files · Plex could not be read" in page.note_label.text()
    assert "Plex is offline." in log(page)
    assert not page.apply_button.isEnabled()


# Picking ----------------------------------------------------------------------------------------


def test_a_click_picks_a_spelling_without_saving_or_reading(qtbot: Any) -> None:
    service = _Service(_ALL)
    page, _specs = _checked(qtbot, service)
    key = _JUNO["identity_id"]
    calls = list(service.calls)
    _pick(qtbot, page, key, "Juno and the Tides")
    row = row_of(page, key)
    assert [page.table.item(row, column).text() for column in (1, 2, 3)] == [
        "Juno and the Tides",
        "41",
        "You",
    ]
    assert key in {row.key for row in page.checked_rows()}
    assert page.apply_button.text() == "Unify 2 artists…"
    # It stays where it was: the list does not jump, and its chip keeps it until the next check.
    assert _chips(page)["choice"] == 3 and service.calls == calls


def test_going_back_to_the_first_spelling_takes_the_pick_back(qtbot: Any) -> None:
    page, _specs = _checked(qtbot, _Service(_ALL))
    key = _MARA["identity_id"]
    _pick(qtbot, page, key, "MARA QUILL")
    assert page.table.item(row_of(page, key), 2).text() == "221"
    _pick(qtbot, page, key, "Mara Quill")
    assert page.table.item(row_of(page, key), 3).text() == "Plex · merges in Plex"
    assert page.adapter.picks == {}


def test_a_pick_changes_one_row_and_leaves_the_rest_of_the_list_alone(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Also in a long list: it is not filled again, so nothing moves under the pointer."""

    items = [_artist({f"Act {index}": 9, f"act {index}": 1}) for index in range(700)]
    page, _specs = _checked(qtbot, _Service(items))
    qtbot.waitUntil(lambda: not page.filling)
    key = items[600]["identity_id"]
    page.select_key(key)
    place, scrolled = row_of(page, key), page.table.verticalScrollBar().value()
    other = page.table.item(3, 1)
    monkeypatch.setattr(page, "_fill_table", lambda: pytest.fail("The list was filled again."))
    _pick(qtbot, page, key, "act 600")
    assert row_of(page, key) == place and page.table.verticalScrollBar().value() == scrolled
    assert page.table.item(3, 1) is other and page._selected_row().key == key
    assert page.table.item(place, 2).text() == "9" and page.table.isSortingEnabled()
    # A new plan follows the new spelling.
    assert page._preview is None


def test_a_pick_ticks_a_row_that_was_unticked(qtbot: Any) -> None:
    page, _specs = _checked(qtbot, _Service(_ALL))
    page.set_checked([])
    _pick(qtbot, page, _STATIC["identity_id"], "NORTHBOUND STATIC")
    assert [row.key for row in page.checked_rows()] == [_STATIC["identity_id"]]


def test_an_artist_that_merges_in_plex_waits_for_the_tick(qtbot: Any) -> None:
    """BeatNeat can't undo a Plex merge: neither the check nor a pick ticks such an artist."""

    alone = _artist(
        {"Vesper Lane": 20, "vesper lane": 2},
        plex_artists=[{"title": "Vesper Lane", "role": "canonical"}],
    )
    matched = _artist(
        {"Ode Marrow": 20, "ode marrow": 2},
        plex_artists=[{"title": "Ode Marrow", "role": "canonical", "agent_matched": True}],
    )
    page, _specs = _checked(qtbot, _Service([_MARA, alone, matched]))
    mara, vesper, ode = (item["identity_id"] for item in (_MARA, alone, matched))

    def ticked() -> set[str]:
        return {row.key for row in page.checked_rows()}

    assert ticked() == {vesper, ode}
    page.select_key(mara)
    note = "BeatNeat can't undo a merge in Plex, so this artist waits for your tick."
    assert note in _panel(page).inspector.why.note
    _pick(qtbot, page, mara, "mara quill")
    assert ticked() == {vesper, ode} and note in _panel(page).inspector.why.note
    # Plex has this one under the other spelling, so with the pick it would merge too.
    _pick(qtbot, page, vesper, "vesper lane")
    assert ticked() == {ode}
    assert page.table.item(row_of(page, vesper), 3).text() == "You · merges in Plex"
    # Plex knows whose spelling this is and only renames it.
    _pick(qtbot, page, ode, "ode marrow")
    assert ticked() == {ode} and page.table.item(row_of(page, ode), 3).text() == "You"
    # The person's own tick stays through another pick, and Tick all may tick everyone.
    page.set_checked([mara])
    _pick(qtbot, page, mara, "Mara Quill")
    assert ticked() == {mara}
    # Without the merge in Plex there is nothing that can't be undone.
    page.set_checked([])
    page.audit_button.click()
    idle(qtbot, page)
    page.findChild(QCheckBox, "toolRunOption_plex").setChecked(False)
    assert mara in ticked()
    assert page.table.item(row_of(page, mara), 3).text() == "Plex"


def test_the_keyboard_moves_between_the_spellings_and_picks_one(qtbot: Any) -> None:
    page, _specs = _checked(qtbot, _Service(_ALL))
    key = _JUNO["identity_id"]
    assert page.select_key(key)
    page.table.setFocus()
    qtbot.keyClick(page.table, Qt.Key.Key_Right)
    assert _panel(page)._cursor_name(key) == "Juno & The Tides"
    qtbot.keyClick(page.table, Qt.Key.Key_Right)
    qtbot.keyClick(page.table, Qt.Key.Key_Right)  # the last one: it stays there
    assert _panel(page)._cursor_name(key) == "Juno and the Tides"
    qtbot.keyClick(page.table, Qt.Key.Key_Space)
    assert artist_of(page._selected_row()).used == "Juno and the Tides"
    # Before the first spelling, Space ticks and unticks the row itself.
    qtbot.keyClick(page.table, Qt.Key.Key_Left)
    qtbot.keyClick(page.table, Qt.Key.Key_Left)
    assert _panel(page)._cursor_name(key) == ""
    qtbot.keyClick(page.table, Qt.Key.Key_Space)
    assert key not in {row.key for row in page.checked_rows()}
    # Another row starts afresh, and Up and Down stay the table's own.
    qtbot.keyClick(page.table, Qt.Key.Key_Down)
    assert page._selected_row().key != key and _panel(page)._cursor == ("", "")


def test_the_keys_act_only_in_the_table(qtbot: Any) -> None:
    page, _specs = _checked(qtbot, _Service(_ALL))
    page.select_key(_JUNO["identity_id"])
    field = page.findChild(QLineEdit, "toolRunFilter_query")
    field.setFocus()
    qtbot.keyClicks(field, "a b")
    qtbot.keyClick(field, Qt.Key.Key_Right)
    assert field.text() == "a b" and _panel(page)._cursor == ("", "")


# The detail pane --------------------------------------------------------------------------------


def test_the_pane_lists_every_spelling_and_says_what_plex_does(qtbot: Any) -> None:
    page, _specs = _checked(qtbot, _Service(_ALL))
    page.select_key(_MARA["identity_id"])
    panel = _panel(page)
    assert [button.accessibleName() for button in panel.spellings.buttons] == [
        "Mara Quill · 212 files",
        "mara quill · 9 files",
        "MARA QUILL · 3 files",
    ]
    assert panel.spellings.buttons[0].isChecked()
    assert panel.spellings.changes.text() == "12 files change"
    why = panel.inspector.why
    assert why is not None and why.text == "Plex uses this spelling."
    assert [(name, change.text()) for name, change in why.changes] == [
        ("Featured", "mara quill ft. Ode → Mara Quill feat. Ode")
    ]
    assert dict(why.facts)["In Plex"] == (
        "“Mara Quill”, “mara quill”. After the files are written they merge into one."
    )
    page.findChild(QCheckBox, "toolRunOption_plex").setChecked(False)
    page.select_key(_STATIC["identity_id"])
    page.select_key(_MARA["identity_id"])
    assert "They stay apart" in dict(panel.inspector.why.facts)["In Plex"]

    panel.spellings.buttons[1].click()
    qtbot.waitUntil(lambda: artist_of(page._selected_row()).used == "mara quill")
    assert panel.inspector.why.text == "You chose this spelling."
    assert panel.spellings.changes.text() == "215 files change"
    # The featured credit follows the picked spelling.
    assert panel.inspector.why.changes[0][1].after == "mara quill feat. Ode"


@pytest.mark.parametrize(
    ("typed", "said"),
    [
        ("Juno And The Tides", ""),
        ("Juno", "“Juno” is another name, not a spelling of Juno & The Tides."),
        ("Juno \u2044 The Tides", "has stand-in characters"),
    ],
)
def test_a_typed_spelling_must_be_a_spelling_of_the_artist(
    qtbot: Any, typed: str, said: str
) -> None:
    service = _Service(_ALL)
    page, _specs = _checked(qtbot, service)
    page._ask_text = lambda *_args: typed
    page.select_key(_JUNO["identity_id"])
    button = next(b for b in _panel(page).inspector.buttons if b.text() == "Type another spelling…")
    button.click()
    used = artist_of(page._selected_row()).used
    if said:
        assert said in page.message_label.text() and used == ""
    else:
        assert used == typed and page.table.item(row_of(page, _JUNO["identity_id"]), 2).text() == (
            "46"
        )
    assert not service.called("choose")


def test_an_alias_counts_with_the_files_shown_and_undo_reports_the_merge(qtbot: Any) -> None:
    service = _Service([_BOTH])
    service.undo_artist_name_unify = lambda _operation_id: {"restored_count": 7}
    page, _specs = _checked(qtbot, service)
    assert "At the last check, 7 files needed changes" in page.note_label.text()
    page.set_checked([_BOTH["identity_id"]])
    apply(qtbot, page)
    page._view.list.undo_kinds.clear()
    page._view.list.undo_kinds.add("no_undo")
    page._view._show_undo_kind()
    assert "some_undo" in page._view.touches
    page.undo_button.click()
    idle(qtbot, page, lambda: page._undo_operation is None)
    assert "stay merged" in page.message_label.text()


def test_a_lookup_refreshes_the_spellings_and_labels_itself(qtbot: Any) -> None:
    class Lookup(_Service):
        def invoke(self, _op: str, args: dict[str, Any], **kw: Any) -> dict[str, Any]:
            if not args:
                return {"confirmation_id": "lookup", "missing": 1, "message": "Look up one artist"}
            self.items = [_artist({"Quiet Fox": 2})]
            return {"looked_up": 1, "message": "Looked up one artist."}

    service = Lookup([_artist({"Тихий Лис": 2}, classes=(), alphabet={"status": "needs_lookup"})])
    page, specs = _checked(qtbot, service)
    assert "look up" in page.headline_label.text().lower()
    statuses = []
    start = page._start

    def record(phase: str, text: str, *args: Any, **kwargs: Any) -> None:
        if phase == "action_apply":
            statuses.append(text)
        start(phase, text, *args, **kwargs)

    page._start = record
    page.run_action("alphabet_lookup")
    idle(qtbot, page, lambda: len(service.called("audit")) == 2)
    assert specs[0].eyebrow == "Reads only"
    assert statuses == ["Look up 1 artist"]
    assert page.rows[0].cells[0] == "Quiet Fox"


def test_a_spelling_chip_fits_the_entire_name_and_lists_the_plex_title(qtbot: Any) -> None:
    from PySide6.QtGui import QFontMetrics

    from beatneat.ui import artist_names_panel as panel
    from beatneat.ui.fonts import register_bundled_fonts

    # As in the program. The letters of the tests' own font are twice as wide, and in a column
    # that is too narrow for the name a chip ends where the column does.
    register_bundled_fonts()
    item = _artist(
        {"Soren Halvik": 3}, plex_artists=[{"title": "Soren HALVIK", "role": "duplicate"}]
    )
    page, _specs = _checked(qtbot, _Service([item]))
    artist = panel.artist_of(page.rows[0])
    spellings = artist.spellings()
    assert {s.name for s in spellings} == {"Soren Halvik", "Soren HALVIK"}
    font = page.table.font()
    boxes, _, _ = chip_boxes(font, page.table.visualRect(page.table.model().index(0, 1)), spellings)
    for box, s in boxes:
        width = (
            box.width()
            - 1
            - 2 * panel._PAD
            - panel._GAP
            - panel._dot_width(s)
            - panel._text_width(font, str(s.files))
        )
        assert (
            width
            >= QFontMetrics(panel._bold(font) if s.used else font).horizontalAdvance(s.name) + 2
        )


def test_a_long_list_of_spellings_shows_four_and_the_rest_in_the_pane(qtbot: Any) -> None:
    names = ["Ada Vale", "ADA VALE", "ada vale", "Ada vale", "ada Vale", "ADA Vale", "aDA VALE"]
    page, _specs = _checked(
        qtbot, _Service([_artist({name: 9 - i for i, name in enumerate(names)})])
    )
    boxes, more, hidden = chip_boxes(
        page.table.font(), page.table.visualRect(page.table.model().index(0, 1)), _spells(names)
    )
    assert len(boxes) <= 4 and more is not None and hidden == len(names) - len(boxes)
    page.table.selectRow(0)
    assert len(_panel(page).spellings.buttons) == len(names)


def _spells(names: list[str]) -> list[Spelling]:
    return [Spelling(name, 3, used=not index) for index, name in enumerate(names)]


def test_a_narrow_cell_still_shows_the_first_spelling(qtbot: Any) -> None:
    from PySide6.QtCore import QRect
    from PySide6.QtGui import QFont

    boxes, _more, hidden = chip_boxes(
        QFont(), QRect(0, 0, 90, 46), _spells(["A very long artist name", "a very long one"])
    )
    assert len(boxes) == 1 and hidden == 1 and boxes[0][0].right() <= 90


# Aliases ----------------------------------------------------------------------------------------


def test_aliases_wait_for_a_tick_or_stay_out(qtbot: Any) -> None:
    service = _Service(_ALL)
    page, _specs = _checked(qtbot, service)
    sol, both = _SOL["identity_id"], _BOTH["identity_id"]
    assert page.table.item(row_of(page, sol), 3).text() == "Needs your choice: Same artist?"
    assert page.table.item(row_of(page, both), 2).text() == "7"  # with the alias's files
    page.select_key(sol)
    assert _panel(page).inspector.why.changes[0][1].text() == "Sól Ríos → Sol Rios"

    page.findChild(QCheckBox, "toolRunOption_include_review").setChecked(False)
    # An artist with only an alias can't be ticked; the plain spellings of the other are ready.
    assert page.table.item(row_of(page, sol), 3).text() == "Left out: Alias or typo"
    assert page.table.item(row_of(page, both), 2).text() == "3"
    assert _chips(page) == {"": 6, "ready": 3, "choice": 1, "alias": 1, "separate": 1}
    page.apply_button.click()
    idle(qtbot, page, lambda: bool(service.called("execute")))
    (preview,) = service.called("preview")
    assert preview["classes"] == ["auto", "featured"]
    assert _MARA["identity_id"] not in preview["identity_ids"]
    assert sol not in preview["identity_ids"] and both in preview["identity_ids"]


# Apply ------------------------------------------------------------------------------------------


def test_apply_saves_the_picks_plans_asks_once_and_writes(qtbot: Any) -> None:
    service = _Service(_ALL)
    page, specs = _checked(qtbot, service)
    juno, mara = _JUNO["identity_id"], _MARA["identity_id"]
    _pick(qtbot, page, juno, "Juno and the Tides")
    _pick(qtbot, page, _STATIC["identity_id"], "NORTHBOUND STATIC")
    apply(qtbot, page, [juno, mara])
    # Only the ticked artists' picks are saved, before the plan that follows them.
    assert [name for name, _kwargs in service.calls if name != "audit"] == [
        "choose",
        "preview",
        "execute",
    ]
    assert service.overrides == {juno: "Juno and the Tides"}
    (preview,) = service.called("preview")
    assert sorted(preview["identity_ids"]) == sorted([juno, mara])
    assert preview["classes"] == ["auto", "featured", "review"] and preview["merge_plex_artists"]
    (spec,) = specs
    assert spec.title == "Unify 2 files"
    assert spec.summary.startswith("The artist and album artist tags change in 2 files. 1 of them")
    assert (
        "Then Plex merges 1 duplicate artist with 2 songs. BeatNeat can't undo a Plex merge"
        in spec.summary
    )
    assert "Your spelling for 1 artist is saved as your choice, also when you" in spec.summary
    # The merge comes first: it is the part that can't be undone.
    assert [row.field for row in spec.rows] == [
        "Artist in Plex",
        "Album artist",
        "File name",
        "Album artist",
    ]
    assert (spec.rows[0].before, spec.rows[0].after) == ("mara quill · 2 songs", "Mara Quill")
    assert spec.no_undo and spec.reversibility == (
        "Undo puts your files back. BeatNeat can't undo a merge in Plex."
    )
    assert page.message_label.text() == "Unified 2 files. Renamed 1 file. Plex merged 1 artist."
    assert page.current_step() == PAGE_DONE and page.undo_button.text() == "Undo 2 changes…"
    # Nothing is read again, and the pick that was not written still stands.
    static = next(row for row in page.rows if row.key == _STATIC["identity_id"])
    assert artist_of(static).picked == "NORTHBOUND STATIC" and static.selectable
    assert len(service.called("audit")) == 1


# After a write: only its artists change on the page ----------------------------------------------

_LEFT = "not checked since the last write"


def _one_file(name: str, **more: Any) -> dict[str, Any]:
    """An artist with one file to change, which the pretended plan holds."""

    return _artist({name: 7, name.lower(): 1}, **more)


def _merging(name: str) -> dict[str, Any]:
    listed = [
        {"title": name, "role": "canonical", "rating_key": f"{name}1"},
        {"title": name.lower(), "role": "duplicate", "rating_key": f"{name}2"},
    ]
    return _one_file(name, plex_artists=listed)


@pytest.mark.parametrize("reverse", [False, True])
def test_empty_artist_list_does_not_promise_another_write(qtbot: Any, reverse: bool) -> None:
    artists = [_one_file("Bay"), _one_file("Pier")]
    if reverse:
        artists.reverse()
    service = _Service(artists)
    service.undo_artist_name_unify = lambda _operation_id: {"restored_count": 2}
    page, _ = _checked(qtbot, service)
    keys = [artist["identity_id"] for artist in artists]
    for _ in range(2):
        apply(qtbot, page, keys)
        assert not page.rows and page.headline_label.text() == "Every artist has one spelling"
        assert "files to change" not in page.note_label.text()
        assert page.note_label.text().count("At the last check, 2 files needed changes") == 1
        page.undo_button.click()
        idle(qtbot, page, lambda: page._undo_operation is None)
        assert {row.key for row in page.rows} == set(keys)
        assert page.note_label.text().count("At the last check, 2 files needed changes") == 1


def test_after_a_write_and_its_undo_only_the_written_artists_change(qtbot: Any) -> None:
    ada, bix, kit = _one_file("Ada Fern"), _merging("Bix Moss"), _one_file("Kit Vale")
    service = _Service([ada, bix, kit, _STATIC])
    service.undo_artist_name_unify = lambda _operation_id: {"restored_count": 3}  # type: ignore[attr-defined]
    page, specs = _checked(qtbot, service)
    keys = {name: item["identity_id"] for name, item in zip("abks", service.items, strict=True)}
    assert _chips(page)["ready"] == 4
    before = {row.key: (row.cells, row.selectable, row.left_out) for row in page.rows}
    apply(qtbot, page, [keys["a"], keys["b"], keys["s"]])
    # Two artists are finished and leave the list. The plan held 1 of the 31 files of the third
    # one, so that waits; the fourth can be written at once.
    rows = {row.key: row for row in page.rows}
    assert set(rows) == {keys["k"], keys["s"]} and _chips(page)["ready"] == 1
    assert rows[keys["k"]].selectable and not rows[keys["k"]].left_out
    held = rows[keys["s"]]
    assert held.left_out == _LEFT and not held.selectable
    assert len(service.called("audit")) == 1 and page.current_step() == PAGE_DONE
    assert "2 changed since then" in page.note_label.text()
    # Neither a pick nor the option above the list makes it ready again.
    _panel(page).pick(held.key, "NORTHBOUND STATIC")
    page.findChild(QCheckBox, "toolRunOption_include_review").setChecked(False)
    idle(qtbot, page)
    still = next(row for row in page.rows if row.key == held.key)
    assert still.left_out == _LEFT and not still.selectable and artist_of(still).picked == ""
    page.select_key(held.key)
    assert not _panel(page).spellings.buttons
    assert _panel(page).inspector.why.text == (
        "The last write did not finish this artist. Check again to see what is left."
    )
    assert "The write took 1 of 31 files." in _panel(page).inspector.note.text()
    page.findChild(QCheckBox, "toolRunOption_include_review").setChecked(True)
    idle(qtbot, page)

    page.undo_button.click()
    idle(qtbot, page, lambda: "Undo restored 3 files." in page.message_label.text())
    assert {row.key: (row.cells, row.selectable, row.left_out) for row in page.rows} == before
    assert _chips(page)["ready"] == 4 and len(service.called("audit")) == 1
    apply(qtbot, page, [keys["k"]])
    assert keys["k"] not in {row.key for row in page.rows} and specs[-1].title == "Unify 1 file"


@pytest.mark.parametrize(
    ("execute", "left"),
    [
        ({}, set()),
        ({"files": []}, {"adafern", "bixmoss"}),
        (
            {"plex_artist_merges": [{"outcome": "unverified", "identity_id": "k:bixmoss"}]},
            {"bixmoss"},
        ),
        # Plex did not answer: only the artist that was to be merged waits.
        ({"plex_artist_merges": [{"outcome": "failed", "message": "timed out"}]}, {"bixmoss"}),
    ],
)
def test_an_artist_the_write_did_not_finish_waits_for_the_next_check(
    qtbot: Any, execute: dict[str, Any], left: set[str]
) -> None:
    items = [_one_file("Ada Fern"), _merging("Bix Moss")]
    page, _specs = _checked(qtbot, _Service(items, execute=execute))
    apply(qtbot, page, [item["identity_id"] for item in items])
    assert {row.key.removeprefix("k:"): row.left_out for row in page.rows} == {
        key: _LEFT for key in left
    }


def test_going_back_to_the_first_spelling_replaces_the_choice_a_plan_saved(qtbot: Any) -> None:
    service = _Service([_STATIC])
    page, specs = _checked(qtbot, service, confirm=lambda _spec: False)
    key = _STATIC["identity_id"]
    _pick(qtbot, page, key, "NORTHBOUND STATIC")
    apply(qtbot, page)
    # The plan saved the choice, so More can remove it, though nothing was checked again.
    action = next(one for one in page.adapter.actions if one.key == "remove_choice")
    assert service.overrides == {key: "NORTHBOUND STATIC"} and action.applies(page.rows[0])
    _pick(qtbot, page, key, "Northbound Static")
    apply(qtbot, page)
    assert service.overrides == {key: "Northbound Static"} and len(specs) == 2
    assert not any("changed since" in problem for problem in specs[1].problems)


_STAYS = {"files_not_undone": [{"path": "M:/Music/1.mp3"}]}


@pytest.mark.parametrize(
    ("answer", "said"),
    [
        (
            _STAYS | {"refusal": "Mix.m3u8 was edited since"},
            "Undo restored 1 file. 1 file stays as it is now. Mix.m3u8 was edited since. "
            "Undo again to go on with it.",
        ),
        (
            _STAYS,
            "Undo restored 1 file. 1 file stays as it is now. Undo stopped before them. "
            "Undo again to go on with it.",
        ),
        # An older server names the parts of the run only.
        (
            {"refusal": "The backup is gone."},
            "Undo restored 1 file. The other files stay repaired: The backup is gone.",
        ),
        ({}, "Undo restored 1 file. The other files stay repaired: Undo stopped before them."),
    ],
)
def test_an_undo_that_stops_before_the_end_says_why_and_stays_offered(
    qtbot: Any, answer: dict[str, Any], said: str
) -> None:
    service = _Service([_one_file("Ada Fern")])
    service.undo_artist_name_unify = lambda _operation_id: {  # type: ignore[attr-defined]
        "restored_count": 1,
        "chunks_not_undone": ["c1"],
        **answer,
    }
    page, _specs = _checked(qtbot, service)
    apply(qtbot, page)
    page.undo_button.click()
    idle(qtbot, page, lambda: "Undo restored" in page.message_label.text())
    assert page.message_label.text().endswith(said)
    assert page.undo_button.isVisibleTo(page) and page.undo_button.isEnabled()
    assert ("not restored: M:/Music/1.mp3" in log(page)) == ("files_not_undone" in answer)


def test_cancel_writes_nothing_and_a_new_plan_does_not_save_the_choice_twice(qtbot: Any) -> None:
    service = _Service(_ALL)
    answers = iter([False, True])
    page, specs = _checked(qtbot, service, confirm=lambda _spec: next(answers))
    _pick(qtbot, page, _JUNO["identity_id"], "Juno and the Tides")
    apply(qtbot, page)
    assert not service.called("execute") and len(service.called("choose")) == 1
    apply(qtbot, page)
    assert len(service.called("execute")) == 1 and len(service.called("choose")) == 1
    assert len(specs) == 2


def test_plex_off_leaves_plex_alone(qtbot: Any) -> None:
    service = _Service(_ALL)
    page, specs = _checked(qtbot, service)
    page.findChild(QCheckBox, "toolRunOption_plex").setChecked(False)
    apply(qtbot, page)
    (preview,) = service.called("preview")
    assert preview["synchronize_plex"] is False and preview["merge_album_splits"] is False
    assert "Plex is not synchronized" in specs[0].summary and "merges" not in specs[0].summary
    assert not specs[0].no_undo and not specs[0].reversibility
    assert "Artist in Plex" not in {row.field for row in specs[0].rows}


def test_the_question_names_every_merge_also_the_two_hundred_and_first(qtbot: Any) -> None:
    titles = [f"mara quill {'!' * index}" for index in range(1, 260)]
    many = _MARA | {
        "plex_artists": [
            {"title": "Mara Quill", "role": "canonical", "rating_key": "1"},
            *(
                {"title": title, "role": "duplicate", "rating_key": str(index)}
                for index, title in enumerate(titles, 2)
            ),
        ]
    }
    page, specs = _checked(qtbot, _Service([many]))
    apply(qtbot, page, [many["identity_id"]])
    merged = [row.before for row in specs[0].rows if row.field == "Artist in Plex"]
    assert merged == [f"{title} · 2 songs" for title in titles]
    assert "Then Plex merges 259 duplicate artists with 518 songs." in specs[0].summary


def _plan_other_spelling(plan: dict[str, Any]) -> None:
    for entry in plan["canonical_decisions"]:
        if entry["identity_id"] == _STATIC["identity_id"]:
            entry["canonical"] = "NORTHBOUND STATIC"


def _plan_more_files(plan: dict[str, Any]) -> None:
    known = [file for file in plan["files"] if _of(file, _STATIC)]
    plan["files"] += [
        {**file, "path": f"M:/Music/new {index}.mp3"} for file in known for index in range(40)
    ]


def _plan_new_name(plan: dict[str, Any]) -> None:
    for file in plan["files"]:
        if _of(file, _STATIC):
            file["changes"][0]["from"] = "Northbound  Static!"


def _plan_new_merge(plan: dict[str, Any]) -> None:
    if any(entry["identity_id"] == _STATIC["identity_id"] for entry in plan["canonical_decisions"]):
        plan["plex_artist_merges_planned"].append(
            {
                "identity_id": _STATIC["identity_id"],
                "canonical": "Northbound Static",
                "duplicate_items": [{"title": "northbound static", "rating_key": "77"}],
            }
        )


def _of(file: dict[str, Any], item: dict[str, Any]) -> bool:
    return file["changes"][0]["identity_id"] == item["identity_id"]


@pytest.mark.parametrize(
    "change", [_plan_other_spelling, _plan_more_files, _plan_new_name, _plan_new_merge]
)
def test_an_artist_that_changed_since_the_check_is_left_out(qtbot: Any, change: Any) -> None:
    """Another spelling, more files, a name or a Plex artist that the row did not show."""

    service = _Service(_ALL, changed=[change])
    page, specs = _checked(qtbot, service)
    static, both = _STATIC["identity_id"], _BOTH["identity_id"]
    apply(qtbot, page, [static, both])
    first, second = service.called("preview")
    assert static in first["identity_ids"] and second["identity_ids"] == [both]
    assert specs[0].title == "Unify 1 file"
    assert specs[0].problems[0] == (
        "1 artist changed since this check and is left out. Check again to see it."
    )
    assert service.called("execute")[0]["identity_ids"] == [both]


def test_nothing_is_asked_when_every_artist_changed_since_the_check(qtbot: Any) -> None:
    service = _Service([_STATIC], changed=[_plan_other_spelling])
    page, specs = _checked(qtbot, service)
    page.apply_button.click()
    idle(qtbot, page, lambda: bool(service.called("preview")))
    assert not specs and not service.called("execute")
    assert "1 artist changed since this check and is left out." in page.message_label.text()


def test_merges_the_check_could_not_ask_plex_for_are_left_out_as_such(qtbot: Any) -> None:
    sources = {"library_rows": 9, "plex": {"status": "error", "message": "Plex is offline."}}
    service = _Service([_STATIC], sources=sources, changed=[_plan_new_merge])
    page, specs = _checked(qtbot, service)
    page.apply_button.click()
    idle(qtbot, page, lambda: bool(service.called("preview")))
    text = page.message_label.text()
    assert not specs and "The check got no answer from Plex, so 1 artist is left out." in text
    assert "changed since" not in text


def test_a_write_and_an_undo_drop_the_windows_kept_model(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The background server may have written: this window's model of ten minutes is stale."""

    service = _Service(_ALL)
    service.undo_artist_name_unify = lambda _operation_id: {"restored_count": 2}  # type: ignore[attr-defined]
    page, _specs = _checked(qtbot, service)
    dropped: list[str] = []
    monkeypatch.setattr(
        "beatneat.automation.artist_name_operations.invalidate_artist_name_model_cache",
        lambda: dropped.append("dropped"),
    )
    apply(qtbot, page)
    assert len(dropped) == 1
    page.undo_button.click()
    idle(qtbot, page, lambda: "Undo restored" in page.message_label.text())
    assert len(dropped) == 2
    # A saved choice changes the list too.
    page.adapter.choose(service, page.rows[0], "Mara Quill")
    assert len(dropped) == 3


def test_a_partly_failed_write_says_so_in_red(qtbot: Any) -> None:
    execute = {
        "status": "partial",
        "failed_files": [{"path": "M:/Music/9.mp3", "message": "In use."}],
        "plex_artist_merges": [
            {"outcome": "failed", "message": "Still two artists.", "identity_id": "k:maraquill"}
        ],
        "remaining_files": 7,
    }
    service = _Service(_ALL, execute=execute, preview={"remaining_files": 7})
    page, specs = _checked(qtbot, service)
    apply(qtbot, page)
    assert "7 more files follow after the next check." in specs[0].problems
    text = page.message_label.text()
    assert "1 file could not be written. Activity shows why." in text
    assert "Not merged in Plex: “maraquill”. Still two artists." in text
    assert page._view.shell.outcome.property("outcome") == "danger"
    assert "failed, left unchanged: M:/Music/9.mp3 · In use." in log(page)
    assert "Still two artists." in log(page)


def test_a_plex_that_did_not_answer_after_the_write_is_said_as_such(qtbot: Any) -> None:
    failed = [{"outcome": "failed", "message": "Plex artists unreadable: timed out"}]
    page, _specs = _checked(qtbot, _Service(_ALL, execute={"plex_artist_merges": failed}))
    apply(qtbot, page, [_MARA["identity_id"]])
    text = page.message_label.text()
    assert "Plex did not answer, so no artist was merged there." in text
    assert "did not merge" not in text


def test_more_artists_than_one_write_holds_are_said_before_and_in_the_confirmation(
    qtbot: Any,
) -> None:
    items = [_artist({f"Act {index}": 2, f"act {index}": 1}) for index in range(130)]
    service = _Service(items)
    page, specs = _checked(qtbot, service)
    _panel(page).pick(items[120]["identity_id"], "act 120")
    assert page.apply_button.text() == "Unify 64 artists…"
    apply(qtbot, page)
    assert len(service.called("preview")[0]["identity_ids"]) == 64
    assert any("64" in problem and "130" in problem for problem in specs[0].problems)
    # A pick beyond them is neither saved nor lost.
    assert not service.called("choose")
    kept = next(row for row in page.rows if row.key == items[120]["identity_id"])
    assert artist_of(kept).picked == "act 120"
    # The others are still ticked: the next go needs no new check.
    assert len(page.rows) == len(page.checked_rows()) == 66
    apply(qtbot, page)
    apply(qtbot, page)
    # The pretended plan holds one of the two files that its pick changes.
    assert [(row.key, row.left_out) for row in page.rows] == [(kept.key, _LEFT)]
    assert len(service.called("audit")) == 1
    assert service.overrides == {items[120]["identity_id"]: "act 120"}


def test_one_write_takes_no_more_artists_than_plex_merges() -> None:
    from beatneat.automation import artist_name_operations as service

    assert ArtistNamesTool.preview_limit == service.MAX_PLEX_MERGES <= service.MAX_IDENTITIES


# Read-only, running, and the page of the next tool ------------------------------------------------


def test_a_read_only_window_checks_and_picks_and_asks_only_at_apply(qtbot: Any) -> None:
    service = _Service(_ALL)
    asked: list[str] = []

    def blocker(action: str, _retry: Any) -> str:
        asked.append(action)
        return "This window only reads."

    page = ToolRunPage(lambda: service, confirm=lambda *_args: True, write_blocker=blocker)
    qtbot.addWidget(page)
    page.resize(1200, 800)
    page.show()
    page.open_tool(ArtistNamesTool(), last_audit=None)
    page.audit_button.click()
    idle(qtbot, page, lambda: page._audit_summary is not None)
    _pick(qtbot, page, _JUNO["identity_id"], "Juno & The Tides")
    assert not service.called("choose")
    asked.clear()
    page.apply_button.click()
    qtbot.wait(20)
    assert asked and not service.called("choose") and not service.called("preview")
    assert artist_of(page._selected_row()) is not None


def test_nothing_can_be_picked_while_the_check_runs(qtbot: Any) -> None:
    service = _Service(_ALL)
    page, _specs = _checked(qtbot, service)
    gate = threading.Event()
    answer = service.audit_artist_names

    def held(**kwargs: Any) -> dict[str, Any]:
        gate.wait(20)
        return answer(**kwargs)

    service.audit_artist_names = held  # type: ignore[method-assign]
    page.audit_button.click()
    qtbot.waitUntil(lambda: page.busy)
    try:
        qtbot.waitUntil(lambda: "Reading your files" in page.progress_label.text())
        _panel(page).pick(_MARA["identity_id"], "mara quill")
        assert page.adapter.picks == {} and not _panel(page).isEnabled()
    finally:
        gate.set()
    idle(qtbot, page)


def test_the_next_tool_gets_the_table_back(qtbot: Any) -> None:
    page, _specs = _checked(qtbot, _Service(_ALL))
    height = page.table.verticalHeader().defaultSectionSize()
    page.open_tool(ReleaseIdsTool(), last_audit=None)
    assert page.table.itemDelegateForColumn(1) is None
    assert page.table.verticalHeader().defaultSectionSize() < height
    # Coming back starts without the picks of the last visit.
    tool = ArtistNamesTool()
    tool.picks["k:juno"] = "x"
    page.open_tool(tool, last_audit=None)
    assert tool.picks == {}


# Real files ---------------------------------------------------------------------------------------


def _saved_names(service: Any) -> set[str]:
    return {item["canonical"] for item in service.artist_name_overrides()["items"]}


def test_a_picked_spelling_is_written_to_the_files_and_undone(qtbot: Any, tmp_path: Path) -> None:
    from mutagen.id3 import ID3

    service, library, _plex = _library(tmp_path)
    before = {path: path.read_bytes() for path in library.rglob("*.mp3")}
    try:
        page, specs = _checked(qtbot, service)
        eagles = next(row for row in page.rows if row.key == "k:eagles")
        assert artist_of(eagles).used != "The Eagles"
        _panel(page).pick("k:eagles", "The Eagles")
        promised = artist_of(page._rows_by_key["k:eagles"]).to_change()
        # Nothing is saved yet, not even the choice.
        assert "The Eagles" not in _saved_names(service)
        apply(qtbot, page, ["k:eagles"])
        assert specs[0].title == f"Unify {promised} file{'' if promised == 1 else 's'}"
        assert page.undo_button.isVisible(), page.message_label.text()
        names = {str(ID3(path)["TPE2"]) for path in library.rglob("*.mp3") if "Eagles" in str(path)}
        assert names == {"The Eagles"} and "k:eagles" not in page._rows_by_key
        page.undo_button.click()
        idle(qtbot, page, lambda: "Undo restored" in page.message_label.text())
        assert {path: path.read_bytes() for path in library.rglob("*.mp3")} == before
        assert page._rows_by_key["k:eagles"].selectable
        # The choice stays the person's until they remove it.
        idle(qtbot, page)
        assert page.select_key("k:eagles")
        run_menu_action(qtbot, page, "remove_choice")
        idle(qtbot, page, lambda: "Removed your choice" in page.message_label.text())
        assert "The Eagles" not in _saved_names(service)
    finally:
        service.close()


def test_a_unification_renames_merges_in_plex_and_can_be_undone(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ArtistNameOperations, "verify_delays_seconds", (0.0,))
    service, library, plex = _library(tmp_path, plex_enabled=True)
    service.preview_plex_sync = lambda paths, **_kw: {"confirmation_id": "c"}
    service.execute_plex_sync = lambda paths, **_kw: {"status": "accepted"}
    try:
        page, specs = _checked(qtbot, service)
        # Plex knows two such artists, so this one waits for a spelling, also a typed one.
        kingsmen = next(row for row in page.rows if row.key == "k:kingsmen")
        assert kingsmen.needs_choice and not kingsmen.selectable
        page._ask_text = lambda *_args: "The  Kingsmen"
        page.select_key("k:kingsmen")
        _panel(page).inspector.buttons[0].click()
        assert artist_of(page._rows_by_key["k:kingsmen"]).used == "The Kingsmen"

        key = next(row.key for row in page.rows if row.cells[0] == "AC/DC")
        page.select_key(key)
        # A listed spelling is the person's choice, even an old tagger's punctuation.
        stand_in = next(
            b for b in _panel(page).spellings.buttons if b.spelling.name == "AC\u2044DC"
        )
        assert stand_in.isEnabled()
        apply(qtbot, page, [key])
        assert specs[0].title == "Unify 2 files"
        assert "Then Plex merges 1 duplicate artist with 2 songs." in specs[0].summary
        assert any("Synchronize Plex" in step for step in specs[0].steps)
        text = log(page)
        assert "renamed:" in text and "AC_DC - Back in Black.mp3" in text
        assert "Plex artist 272586 merged into 31967" in text
        assert "Renamed 2 files. Plex merged 1 artist." in page.message_label.text()
        assert (library / "AC/AC_DC - Hells Bells.mp3").exists() and "272586" not in plex.artists
        # Kingsmen was not ticked for this write: its pick waits, and nothing was saved for it.
        assert artist_of(page._rows_by_key["k:kingsmen"]).picked == "The Kingsmen"
        assert "The Kingsmen" not in _saved_names(service)

        page.undo_button.click()
        idle(qtbot, page, lambda: "Undo restored 2 files" in page.message_label.text())
        assert (library / "AC/AC\u2044DC - Hells Bells.mp3").exists()
        idle(qtbot, page)
        for action, said in (("choices", "Your spellings"), ("journal", "plex_artist_merge")):
            run_menu_action(qtbot, page, action)
            idle(qtbot, page, lambda said=said: said in log(page))
        assert "unify_undo" in log(page)
    finally:
        service.close()


class _RunsServer:
    """The background server as the page meets it: real runs of the real service."""

    def __init__(self, service: Any) -> None:
        self.service = service
        self.runs: list[str] = []

    def call(self, operation: str, arguments: Any) -> Any:
        answer = self.service.invoke(operation, dict(arguments))
        return answer.get("result", answer)

    def run_operation(self, operation: str, arguments: Any, *, progress: Any, **_more: Any) -> Any:
        self.runs.append(operation)
        run = self.service.submit_operation_run(operation, dict(arguments), transport="desktop")
        finished = self.service.get_operation_run(run["run_id"], wait_seconds=60)
        assert finished["status"] == "completed", finished
        progress(1, 1, "")
        return finished["result"]


def test_through_the_server_the_plan_the_write_and_the_undo_are_runs(
    qtbot: Any, tmp_path: Path
) -> None:
    service, library, _plex = _library(tmp_path)
    before = {path: path.read_bytes() for path in library.rglob("*.mp3")}
    server = _RunsServer(service)
    try:
        page, specs = _checked(qtbot, ToolServerService(service, server))  # type: ignore[arg-type]
        _panel(page).pick("k:eagles", "The Eagles")
        apply(qtbot, page, ["k:eagles"])
        assert specs and page.undo_button.isVisible(), page.message_label.text()
        assert specs[0].problems == ()
        assert {path: path.read_bytes() for path in library.rglob("*.mp3")} != before
        page.undo_button.click()
        idle(qtbot, page, lambda: "Undo restored" in page.message_label.text())
        assert {path: path.read_bytes() for path in library.rglob("*.mp3")} == before
        names = "library.artist_names.unify"
        assert server.runs == [f"{names}.preview", f"{names}.execute", f"{names}.undo"]
        # The row is back as it was, and a new check says the same.
        for _time in range(2):
            eagles = artist_of(page._rows_by_key["k:eagles"])
            assert eagles is not None and eagles.used == "The Eagles" and eagles.to_change() == 1
            page.audit_button.click()
            idle(qtbot, page)
    finally:
        service.close()


def test_without_kept_backups_nothing_is_ticked_and_no_undo_is_promised(
    qtbot: Any, tmp_path: Path
) -> None:
    """The setting that keeps only the history: the files can't be put back."""

    service, _library_folder, _plex = _library(tmp_path)
    service.update_settings({"backup_strategy": "database_history"})
    settings = service._settings().model_copy(update={"backup_strategy": "database_history"})
    service._settings = lambda: settings
    said = "With your backup setting, these changes cannot be undone."
    try:
        page, specs = _checked(qtbot, service)
        assert page.checked_rows() == [] or page.checked_rows() == ()
        assert said in page.note_label.text()
        page.select_key("k:eagles")
        assert "can't be undone, so this artist waits for your tick" in (
            _panel(page).inspector.why.note
        )
        apply(qtbot, page, ["k:eagles"])
        assert specs[0].no_undo and specs[0].reversibility.startswith(said)
        assert said in specs[0].summary and "Undo needs" not in specs[0].summary
        assert "Unified 1 file." in page.message_label.text()
        assert not page.undo_button.isVisible()
    finally:
        service.close()


def _as_shown(service: Any, **options: Any) -> dict[str, list[str]]:
    """Every artist of a real check, planned with every spelling it offers: the plan must do what
    the row says. The spellings tried, by artist."""

    tool = ArtistNamesTool()
    found = tool.audit(service, lambda *_args: None, lambda: False, query=options)
    tried: dict[str, list[str]] = {}
    for row in found.rows:
        artist = artist_of(row)
        assert artist is not None
        for name in [one.name for one in artist.spellings() if one.usable]:
            picked = tool.pick(row, name)
            chosen = artist_of(picked)
            assert chosen is not None and chosen.used == name
            if chosen.picked:
                service.set_artist_name_override(name, identity_id=row.key)
            plan = service.preview_artist_name_unify(**tool._request([picked], options))
            assert as_shown(chosen, plan), (name, artist.item, plan)
            merges = bool(plan["plex_artist_merges_planned"])
            assert merges == chosen.merges == picked.starts_unchecked, (name, artist.item, plan)
            tried.setdefault(row.key, []).append(name)
            if chosen.picked:
                service.remove_artist_name_override(row.key)
    return tried


@pytest.mark.parametrize("options", [{}, {"include_review": False}, {"plex": True}])
def test_an_unchanged_library_is_planned_exactly_as_the_rows_say(
    tmp_path: Path, options: dict[str, bool]
) -> None:
    """Featured credits, stand-in characters, an alias, an orchestra and Plex duplicates."""

    service, library, _plex = _library(tmp_path, plex_enabled=True)
    for name in ("Missy Elliott & Her Orchestra", "Hotel Birds"):
        write_mp3(
            library / "More" / f"{name}.mp3", title=name, artist=name, album_artist=name, album="B"
        )
    service.scan(roots=[library])
    with service.session_factory.begin() as session:
        IdentificationWorkRepository(session).store_artist_alias_names(
            provider="musicbrainz",
            artist_id="e" * 8 + "-0000-4000-8000-" + "e" * 12,
            names=["Eagles", "Hotel Birds"],
            retrieved_at=datetime(2026, 12, 1, tzinfo=UTC),
        )
    try:
        kinds = {
            str(kind)
            for item in service.audit_artist_names(refresh=True)["items"]
            for variant in item["variants"]
            for kind in variant["kinds"]
        }
        assert {"alias", "accompaniment", "featured", "lookalike"} <= kinds, kinds
        tried = _as_shown(service, **options)
        assert sum(map(len, tried.values())) >= 8, tried
    finally:
        service.close()


def test_names_that_go_back_from_the_persons_alphabet_are_planned_as_shown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    alphabet._musicbrainz(monkeypatch)
    service, _library_folder = alphabet._service(tmp_path)
    try:
        assert "k:tikhiylis" not in _as_shown(service)
        alphabet._convert(service)
        service.update_settings({"artist_names_alphabet": False})
        invalidate_artist_name_model_cache()
        tool = ArtistNamesTool()
        rows = tool.audit(service, lambda *_args: None, lambda: False).rows
        back = next(row for row in rows if row.key == "k:тихийлис")
        # The row says how many files change and the pane which name goes back.
        assert back.cells[1] == "2"
        assert [change.text() for _name, change in tool.why(back).changes] == [
            "Tikhiy Lis → Тихий Лис"
        ]
        assert "k:тихийлис" in _as_shown(service)
    finally:
        service.close()


def test_a_song_that_arrived_after_the_check_leaves_its_artist_out(
    qtbot: Any, tmp_path: Path
) -> None:
    service, library, _plex = _library(tmp_path)
    try:
        page, specs = _checked(qtbot, service, confirm=lambda _spec: False)
        page.findChild(QCheckBox, "toolRunOption_plex").setChecked(False)
        slashed = "AC\u2044DC"
        write_mp3(
            library / "AC" / "New.mp3",
            title="New",
            artist=slashed,
            album_artist=slashed,
            album="New",
        )
        service.scan(roots=[library])
        invalidate_artist_name_model_cache()
        acdc = next(row.key for row in page.rows if row.cells[0] == "AC/DC")
        eagles = next(row.key for row in page.rows if row.key == "k:eagles")
        apply(qtbot, page, [acdc, eagles])
        assert specs[0].problems[0].startswith("1 artist changed since this check")
        assert not any("AC" in row.track for row in specs[0].rows)
    finally:
        service.close()


def test_a_file_that_fails_is_left_as_it_was_and_the_rest_is_written(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, library, _plex = _library(tmp_path)
    _add_acdc(service, library, (POISON,))
    poison = _acdc(library, POISON)
    original = poison.read_bytes()
    try:
        page, _specs = _checked(qtbot, service)
        key = next(row.key for row in page.rows if row.cells[0] == "AC/DC")
        with _failing_writes(monkeypatch, {POISON}):
            apply(qtbot, page, [key])
        assert "1 file could not be written." in page.message_label.text()
        assert page.undo_button.isVisible()
        assert "partly done · 1 failed" in log(page)
        assert f"failed, left unchanged: {poison}" in log(page)
        assert poison.read_bytes() == original
        assert (library / "AC" / "AC_DC - Back in Black.mp3").exists()
    finally:
        service.close()


def test_a_declined_confirmation_changes_no_file(qtbot: Any, tmp_path: Path) -> None:
    service, library, plex = _library(tmp_path)
    before = {path: path.read_bytes() for path in library.rglob("*.mp3")}
    try:
        page, specs = _checked(qtbot, service, confirm=lambda _spec: False)
        apply(qtbot, page)
        assert specs and "Nothing was changed" in page.message_label.text()
        assert {path: path.read_bytes() for path in library.rglob("*.mp3")} == before
        assert plex.writes() == []
    finally:
        service.close()
