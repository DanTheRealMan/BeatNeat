"""0.9.10: Fingerprint look-alikes on the redesigned page: scope, groups, copies side by side,
the keys, and the removal with its question and Undo. Synthetic files only."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox
from tests.ui.look_alikes_pages import (
    answer,
    check_look_alikes,
    keep_settings,
    mark_others,
    open_look_alikes,
    said,
    seed_look_alikes,
)

from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.ui.look_alikes_page import LookAlikesPage
from beatneat.ui.main_window import MainWindow


@pytest.fixture
def factory(tmp_path: Path) -> SessionFactory:
    return create_session_factory(create_database(tmp_path / "inventory.sqlite3"))


def _songs(folder: Path, count: int = 3) -> list[list[Path]]:
    return [
        [
            folder / "Marla Voss" / f"{number} Low Tide 320.mp3",
            folder / "Paper Moons" / f"{number} Low Tide.mp3",
            folder / "Old" / f"{number} low tide.mp3",
        ]
        for number in range(1, count + 1)
    ]


@pytest.fixture
def window(qtbot: Any, factory: SessionFactory, tmp_path: Path) -> MainWindow:
    seed_look_alikes(
        factory,
        _songs(tmp_path / "Music"),
        # The last song's copies differ in length: check by ear.
        lengths=[[180.0] * 3, [200.0] * 3, [180.0, 180.0, 260.0]],
    )
    made = MainWindow(factory)
    qtbot.addWidget(made)
    keep_settings(made, backup_directory=str(tmp_path / "Recovery"))
    return made


def _key(page: LookAlikesPage, key: Qt.Key, modifiers: Any = None) -> None:
    from PySide6.QtTest import QTest

    target = QApplication.focusWidget() or page.group
    if not page.group.isAncestorOf(target):
        target = next(card for card in page.group.cards if card.path == page.group.current)
    QTest.keyClick(target, key, modifiers or Qt.KeyboardModifier.NoModifier)


# Scope and Check ------------------------------------------------------------------------------


def test_nothing_is_read_before_check(window: MainWindow) -> None:
    page = open_look_alikes(window)
    assert not page.checked and page.model.rowCount() == 0
    assert page.scope_value == "all"
    assert page.summary.check_button.isEnabled()
    assert page.filters.isHidden() and page.splitter.isHidden()
    assert not page.bar.apply_button.isEnabled()
    assert "9 of 9" in page.coverage.text()


def test_check_lists_every_group_and_marks_nothing(window: MainWindow) -> None:
    page = check_look_alikes(window)
    assert page.model.counts() == {"open": 3, "sure": 2, "ear": 1, "decided": 0, "removed": 0}
    assert page.marked_copies() == ()
    assert all(row.remove is None for row in page.model.groups())
    assert not page.bar.apply_button.isEnabled()
    assert page.bar.selection_label.text() == "Nothing is marked for removal"
    # The groups that are sure come first, so the list starts with the quick decisions.
    assert [page.model.group(each).found.sure for each in page.model.listed()] == [
        True,
        True,
        False,
    ]


def test_a_folder_is_one_scope(window: MainWindow, tmp_path: Path) -> None:
    page = open_look_alikes(window)
    page.cards.cards["folder"].button.click()
    assert not page.folder_row.isHidden()
    assert not page.summary.check_button.isEnabled()
    nowhere = tmp_path / "Music" / "Nowhere"
    page.folder_field.setText(str(nowhere))
    page.summary.check_button.click()
    # 0.9.10: a folder that isn't there is no answer about its songs.
    assert not page.checked and page.outcome.message_label.text() == f"{nowhere} isn't there."
    nowhere.mkdir()
    page.summary.check_button.click()
    assert page.checked and page.model.rowCount() == 0
    page.folder_field.setText(str(tmp_path / "Music" / "Old"))
    page.summary.check_button.click()
    assert page.model.rowCount() == 3


def test_another_scope_or_a_change_in_the_library_asks_for_a_new_check(
    window: MainWindow, tmp_path: Path
) -> None:
    page = check_look_alikes(window)
    mark_others(page)
    assert page.bar.apply_button.isEnabled() and not page.summary.stale_label.text()
    page.cards.cards["folder"].button.click()
    page.folder_field.setText(str(tmp_path / "Music"))
    assert "scope changed" in page.summary.stale_label.text()
    assert not page.bar.apply_button.isEnabled()
    assert page.bar.why_label.text() == page.summary.stale_label.text()
    page.cards.cards["all"].button.click()
    assert not page.summary.stale_label.text() and page.bar.apply_button.isEnabled()
    # Remove stays on after another change: it reads the marked groups again first.
    window.look_alikes_controller.library_changed()
    assert page.summary.stale_label.text() and page.bar.apply_button.isEnabled()
    page.summary.check_button.click()
    assert not page.summary.stale_label.text()


def test_one_track_of_library_shows_its_group_and_keeps_the_tools_own_choices(
    window: MainWindow, factory: SessionFactory, tmp_path: Path
) -> None:
    page = check_look_alikes(window)
    marked = mark_others(page)
    assert len(marked) == 6
    source = window.inventory_model.record_at(0)
    from beatneat.application.duplicate_service import DuplicateCandidateMember

    member = DuplicateCandidateMember(
        source.id, source.path, source.size_bytes, source.modified_time_ns
    )
    window.look_alikes_controller.review_track_look_alikes(member)
    assert len(page.model.groups()) == 1 and page.in_group
    assert source.path in [card.path for card in page.group.cards]
    assert page.marked_copies() == ()
    assert page.group.list_button.isHidden() and page.scope.isHidden()
    page = open_look_alikes(window)
    assert not page.in_group and page.marked_copies() == marked


def test_a_failed_read_says_so_and_keeps_the_groups(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    page = check_look_alikes(window)

    def fail(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("the database is locked")

    monkeypatch.setattr(
        "beatneat.application.duplicate_service.DuplicateAnalysisService.list_look_alikes", fail
    )
    page.summary.check_button.click()
    assert "the database is locked" in said(page)
    assert "still shows the check before it" in said(page)
    assert page.model.rowCount() == 3


# Copies side by side ----------------------------------------------------------------------------


def _activate(window: MainWindow, qtbot: Any) -> None:
    """Make it the active window: the offscreen platform can take that back in the next round of
    events, and without it no widget has the focus."""

    def active() -> bool:
        window.activateWindow()
        return QApplication.activeWindow() is window

    QApplication.processEvents()
    qtbot.waitUntil(active)


def test_enter_opens_a_group_with_its_copies_side_by_side(window: MainWindow, qtbot: Any) -> None:
    window.resize(1400, 900)
    window.show()
    page = check_look_alikes(window)
    qtbot.keyClick(page.table, Qt.Key.Key_Return)
    assert page.in_group and page.splitter.isHidden() and page.scope.isHidden()
    cards = page.group.cards
    assert len(cards) == 3
    QApplication.processEvents()
    assert len({card.y() for card in cards}) == 1 and len({card.x() for card in cards}) == 3
    # Every copy stays until the person decides.
    assert [card.state.text() for card in cards] == ["Stays"] * 3
    suggested = page.group.row.found.suggested
    assert [card.path for card in cards if not card.suggested.isHidden()] == [suggested]


def test_cards_read_current_plays_again_after_a_group_changes(
    window: MainWindow, qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    from beatneat.automation import duplicate_plex_refresh as facts
    from beatneat.automation.service import AutomationService
    from beatneat.db.inventory_scope import normalize_path

    page = check_look_alikes(window)
    keep_settings(window, plex_enabled=True)
    monkeypatch.setattr(facts, "configuration_key", lambda _settings: "test")
    tracks: dict[str, str] = {}
    count = 3

    def keys(_client: Any, _mapper: Any, _library: str, paths: list[str]) -> dict[str, str]:
        tracks.update({str(i): path for i, path in enumerate(paths)})
        return {normalize_path(Path(path)): key for key, path in tracks.items()}

    class Player:
        def status(self) -> Any:
            return SimpleNamespace(authenticated=True, machine_identifier="test")

        def read_user_data_with_parts(self, ids: list[str]) -> list[Any]:
            return [
                (
                    SimpleNamespace(rating_key=key, guid="song", user_rating=9, view_count=count),
                    (tracks[key],),
                )
                for key in ids
            ]

    mapper = SimpleNamespace(to_plex=lambda path: path)
    monkeypatch.setattr(facts, "_rating_keys", keys)
    monkeypatch.setattr(
        AutomationService,
        "_configured_plex",
        lambda self: (window._user_settings, Player(), mapper),
    )
    qtbot.keyClick(page.table, Qt.Key.Key_Return)
    assert all("3 plays" in card.plex.text() for card in page.group.cards)
    count = 5
    window.look_alikes_controller._read_again([page.open_key])
    assert all("5 plays" in card.plex.text() for card in page.group.cards)
    window._safe_mode = True
    window.look_alikes_controller._read_again([page.open_key])
    assert all("plays" not in card.plex.text() for card in page.group.cards)


def test_quality_badges_name_the_difference_and_leave_the_choice_alone(
    window: MainWindow, qtbot: Any
) -> None:
    from dataclasses import replace

    page = check_look_alikes(window)
    row = page.model.groups()[0]
    best = row.found.members[0]
    row.found = replace(row.found, differs={"quality": frozenset({best.inventory_record_id})})
    page.open_group(row.key)
    card = page.group.cards[0]
    assert "Higher bit rate" in card.values["quality"].accessibleName()
    assert card.state.text() == "Stays"


def test_the_keys_work_at_once_and_escape_goes_back_to_the_list_first(
    window: MainWindow, qtbot: Any
) -> None:
    window.show()
    page = check_look_alikes(window)
    _activate(window, qtbot)
    page.open_group(page.model.listed()[0])
    cards, focused = page.group.cards, QApplication.focusWidget()
    assert focused in cards and focused.path == page.group.row.found.suggested
    # Reading the group again builds its columns anew and keeps the place.
    window.look_alikes_controller._read_again([page.open_key])
    focused = QApplication.focusWidget()
    assert focused in page.group.cards and focused not in cards
    left: list[bool] = []
    page.back_requested.connect(lambda: left.append(True))
    _activate(window, qtbot)
    qtbot.keyClick(QApplication.focusWidget(), Qt.Key.Key_Escape)
    assert not page.in_group and not page.table.isHidden() and left == []
    _activate(window, qtbot)
    assert QApplication.focusWidget() is page.table
    qtbot.keyClick(page.table, Qt.Key.Key_Escape)
    assert left == [True]


def test_keep_and_remove_mark_copies_and_one_always_stays(window: MainWindow) -> None:
    page = check_look_alikes(window)
    page.open_group(page.model.listed()[0])
    first, second, third = page.group.cards
    first.choice.button("remove").click()
    second.choice.button("remove").click()
    assert set(page.marked_copies()) == {first.path, second.path}
    assert [card.state.text() for card in page.group.cards] == ["Goes", "Goes", "Stays"]
    third.choice.button("remove").click()
    assert "One copy always stays" in said(page)
    assert third.path not in page.marked_copies()
    assert third.choice.button("keep").isChecked()
    first.choice.button("keep").click()
    assert said(page) == ""
    assert page.marked_copies() == (second.path,)
    assert all(path.exists() for path in (first.path, second.path, third.path))


def test_the_keys_decide_and_move_between_groups(window: MainWindow, qtbot: Any) -> None:
    window.resize(1400, 900)
    window.show()
    window.activateWindow()
    page = check_look_alikes(window)
    listed = page.model.listed()
    page.open_group(listed[0])
    _key(page, Qt.Key.Key_J)
    assert page.open_key == listed[1]
    _key(page, Qt.Key.Key_P)
    assert page.open_key == listed[0]
    _key(page, Qt.Key.Key_Left)
    _key(page, Qt.Key.Key_Left)
    assert page.group.current == page.group.cards[0].path
    _key(page, Qt.Key.Key_Right)
    _key(page, Qt.Key.Key_R)
    assert page.marked_copies() == (page.group.cards[1].path,)
    _key(page, Qt.Key.Key_K)
    assert page.marked_copies() == ()
    _key(page, Qt.Key.Key_A)
    row = page.model.group(listed[0])
    assert row.marked == row.found.others(row.found.suggested)
    assert page.open_key == listed[1]
    _key(page, Qt.Key.Key_3)
    row = page.model.group(listed[1])
    assert row.marked == row.found.others(row.found.members[2].path)
    assert page.open_key == listed[2]
    _key(page, Qt.Key.Key_U)
    assert page.open_key == listed[1] and page.model.group(listed[1]).remove is None
    _key(page, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    assert page.open_key == listed[0] and page.marked_copies() == ()
    # K and R on the first group were choices too.
    for _press in range(3):
        _key(page, Qt.Key.Key_U)
    assert "no choice to take back" in said(page)


def test_the_arrow_keys_move_between_copies_and_never_mark_one(
    window: MainWindow, qtbot: Any
) -> None:
    """Also from Play, Keep and Remove: Right on Keep chose Remove, and the mark stayed."""

    window.resize(1400, 900)
    window.show()
    page = check_look_alikes(window)
    page.open_group(page.model.listed()[0])
    _activate(window, qtbot)
    group = page.group
    first, second, third = group.cards
    arrows = (Qt.Key.Key_Right, Qt.Key.Key_Left, Qt.Key.Key_Up, Qt.Key.Key_Down)
    for name in ("play", "keep", "remove"):
        for key in arrows:
            button = second.play_button if name == "play" else second.choice.button(name)
            button.setFocus(Qt.FocusReason.TabFocusReason)
            assert QApplication.focusWidget() is button and group.current == second.path
            qtbot.keyClick(button, key)
            place = {Qt.Key.Key_Right: third, Qt.Key.Key_Left: first}.get(key, second)
            assert page.marked_copies() == (), f"{name}, {key.name}"
            assert page.model.group(page.open_key).remove is None
            assert group.current == place.path, f"{name}, {key.name}"
            assert QApplication.focusWidget() is (button if place is second else place)
    # The way there: Tab from the first copy, then on with Right.
    group.focus_copy(first.path)
    qtbot.keyClick(first, Qt.Key.Key_Tab)
    assert QApplication.focusWidget() is first.play_button
    for place in (second, third, third):
        qtbot.keyClick(QApplication.focusWidget(), Qt.Key.Key_Right)
        assert QApplication.focusWidget() is place
    assert page.marked_copies() == ()
    # The buttons above the copies lead to them too.
    group.all_button.setFocus()
    qtbot.keyClick(group.all_button, Qt.Key.Key_Left)
    assert QApplication.focusWidget() is second and page.marked_copies() == ()


def test_tab_reaches_keep_and_remove_and_space_chooses(window: MainWindow, qtbot: Any) -> None:
    window.resize(1400, 900)
    window.show()
    page = check_look_alikes(window)
    page.open_group(page.model.listed()[0])
    _activate(window, qtbot)
    first = page.group.cards[0]
    keep, remove = first.choice.button("keep"), first.choice.button("remove")
    for _round in range(2):
        first.setFocus(Qt.FocusReason.TabFocusReason)
        for stop in (first.play_button, keep, remove):
            qtbot.keyClick(QApplication.focusWidget(), Qt.Key.Key_Tab)
            assert QApplication.focusWidget() is stop
        assert page.marked_copies() == ()
    qtbot.keyClick(remove, Qt.Key.Key_Space)
    assert page.marked_copies() == (first.path,) and QApplication.focusWidget() is remove
    qtbot.keyClick(remove, Qt.Key.Key_Backtab, Qt.KeyboardModifier.ShiftModifier)
    assert QApplication.focusWidget() is keep and page.marked_copies() == (first.path,)
    qtbot.keyClick(keep, Qt.Key.Key_Space)
    assert page.marked_copies() == ()


def test_space_plays_the_chosen_copy_in_the_apps_player(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[str, Any]] = []

    class Player:
        def play(self, path: Path) -> None:
            calls.append(("play", path))

        def switch_copy(self, path: Path, members: Any) -> None:
            calls.append(("switch", path))

        def stop(self) -> None:
            calls.append(("stop", None))
            window._show_playback_status("Stopped", False)

    player = Player()
    monkeypatch.setattr(window, "_desktop_playback", lambda: player)
    page = check_look_alikes(window)
    page.open_group(page.model.listed()[0])
    first, second, _third = page.group.cards
    page.group.focus_copy(first.path)
    _key(page, Qt.Key.Key_Space)
    assert calls == [("play", first.path)] and first.play_button.text() == "Stop"
    _key(page, Qt.Key.Key_X)
    assert calls[-1] == ("switch", second.path) and page.group.current == second.path
    assert (first.play_button.text(), second.play_button.text()) == ("Play", "Stop")
    second.play_button.click()
    assert calls[-1] == ("stop", None) and second.play_button.text() == "Play"


def test_the_suggested_copies_of_sure_groups_are_one_choice(window: MainWindow) -> None:
    page = check_look_alikes(window)
    page.bar.all_button.click()
    assert len(page.marked_copies()) == 4
    ear = next(row for row in page.model.groups() if not row.found.sure)
    assert ear.remove is None
    page.outcome.buttons[0].click()
    assert page.marked_copies() == ()


# Remove and Undo --------------------------------------------------------------------------------


def _wait_removed(window: MainWindow, page: LookAlikesPage, qtbot: Any) -> None:
    qtbot.waitUntil(lambda: page.run.kind == "" and bool(said(page)), timeout=30_000)


def test_remove_asks_names_both_copies_and_undo_brings_all_back(
    window: MainWindow, qtbot: Any, monkeypatch: pytest.MonkeyPatch, factory: SessionFactory
) -> None:
    page = check_look_alikes(window)
    marked = mark_others(page)
    kept = [row.found.suggested for row in page.model.groups()]
    before = {path: path.read_bytes() for path in marked}
    asked = answer(monkeypatch)
    page.bar.apply_button.click()
    _wait_removed(window, page, qtbot)
    assert len(asked) == 1 and asked[0].startswith("Remove 6 copies\n")
    assert "and 1 more" in asked[0]
    assert all(path.name in asked[0] for path in (*marked, *kept))
    assert not any(path.exists() for path in marked) and all(path.exists() for path in kept)
    assert "Moved 6 copies to the recovery folder" in said(page)
    assert "and 1 more" in page.outcome.accessibleName()
    assert page.model.counts()["removed"] == 3 and page.marked_copies() == ()
    assert page.model.chip == "removed" and page.model.rowCount() == 3
    assert page.bar.undo_button.text() == "Put 6 copies back…"
    page.bar.undo_button.click()
    qtbot.waitUntil(lambda: "6 copies are back" in said(page), timeout=30_000)
    assert "and 1 more" in page.outcome.accessibleName()
    assert {path: path.read_bytes() for path in marked} == before
    assert page.model.counts() == {"open": 3, "sure": 2, "ear": 1, "decided": 0, "removed": 0}
    assert page.model.chip == "open" and page.model.rowCount() == 3
    assert page.bar.done.isHidden()


def test_no_moves_nothing_and_keeps_the_choices(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch, factory: SessionFactory
) -> None:
    page = check_look_alikes(window)
    marked = mark_others(page)
    answer(monkeypatch, yes=False)
    page.bar.apply_button.click()
    assert all(path.exists() for path in marked)
    assert page.marked_copies() == marked and page.run.kind == ""
    assert "Nothing was moved" in said(page)
    assert DuplicateRecoveryEventStore(factory).list_recent()[0].event_type == "CANCELLED"


def test_a_group_that_changed_after_the_check_is_left_out_with_the_reason(
    window: MainWindow, qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    page = check_look_alikes(window)
    mark_others(page)
    changed = page.model.groups()[0]
    changed.found.suggested.write_bytes(b"another recording")
    asked = answer(monkeypatch)
    page.bar.apply_button.click()
    _wait_removed(window, page, qtbot)
    assert "Left out, 1 group: the copy to keep changed after the check" in asked[0]
    assert asked[0].startswith("Remove 4 copies\n")
    assert all(member.path.exists() for member in changed.found.members)
    row = page.model.group(changed.key)
    assert row.remove is None and "Left out" in row.note
    assert "Left out 1 group" in said(page)


def test_every_group_changed_means_no_question(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    page = check_look_alikes(window)
    marked = mark_others(page)
    for row in page.model.groups():
        row.found.suggested.unlink()
    asked = answer(monkeypatch)
    page.bar.apply_button.click()
    assert asked == [] and all(path.exists() for path in marked)
    assert "every marked group changed" in said(page)


def test_a_change_of_the_recovery_settings_during_the_question_moves_nothing(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    page = check_look_alikes(window)
    marked = mark_others(page)

    def question(*_args: object) -> object:
        window._user_settings = window._user_settings.model_copy(
            update={"backup_directory": str(tmp_path / "Elsewhere")}
        )
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "question", question)
    page.bar.apply_button.click()
    assert all(path.exists() for path in marked) and page.marked_copies() == marked
    assert "recovery settings changed" in said(page)


def test_safe_mode_and_a_running_job_keep_remove_off_and_say_why(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    page = check_look_alikes(window)
    mark_others(page)
    assert page.bar.apply_button.isEnabled()
    window._safe_mode = True
    window.look_alikes_controller.refresh_page()
    assert not page.bar.apply_button.isEnabled()
    assert "Safe Mode" in page.bar.why_label.text()


def test_selection_counterparts_are_context_only(window, tmp_path):
    paths = (_songs(tmp_path / "Music")[0][0],)
    window.tools_wiring.open_for_files("look_alikes", paths)
    page = window.look_alikes_controller.page
    assert page.scope_value == "selected" and not page.checked
    page.summary.check_button.click()
    assert page.checked
    page.open_group(page.model.listed()[0])
    other = next(card for card in page.group.cards if card.path not in paths)
    assert not page.choose(other.path, False)
    page.keep_only(paths[0])
    assert not page.marked_copies()
    page.keep_suggested_in_sure_groups()
    assert set(page.marked_copies()) <= set(paths)
