"""Discogs styles use explicit lookup and separate write consent in Review."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event
from typing import Any

import pytest
import shiboken6
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QDialog, QLabel, QPushButton, QWidget
from pytestqt.qtbot import QtBot
from tests.ui.test_v08xr_track_menus import _review_window

RELEASE = "https://www.discogs.com/release/42"
CONFIRMATION = "a" * 64
RECEIPT = "e" * 32
LOOKUP = "library.genres.styles.review"
PREVIEW = "library.genres.repair.preview"
EXECUTE = "library.genres.repair.execute"


def _lookup_result(path: Path) -> dict[str, Any]:
    return {
        "path": str(path),
        "release_url": RELEASE,
        "attribution": "Data provided by Discogs",
        "styles": [
            {"style": "Shoegaze", "genre": "Shoegaze", "note": ""},
            {"style": "<b>Unmapped</b>", "genre": None, "note": "No matching genre."},
        ],
        "message": "",
    }


def _preview_result(path: Path) -> dict[str, Any]:
    return {
        "confirmation_id": CONFIRMATION,
        "file_count": 1,
        "samples": {
            "discogs": [
                {
                    "path": str(path),
                    "current_genres": ["Rock"],
                    "values": ["Rock", "Shoegaze"],
                }
            ]
        },
    }


def _add(dialog: QDialog) -> QPushButton | None:
    return dialog.findChild(QPushButton, "addDiscogsGenreButton")


@pytest.fixture
def style_parent(qtbot: QtBot) -> QWidget:
    # The dialog releases itself when its final worker ends.
    parent = QWidget()
    qtbot.addWidget(parent)
    parent.show()
    return parent


@pytest.mark.parametrize("offers_enabled", [True, False])
def test_discogs_styles_opens_passively_from_one_review_track(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, offers_enabled: bool
) -> None:
    window, _paths = _review_window(qtbot, tmp_path)
    window._user_settings = window._user_settings.model_copy(
        update={"genre_discogs_styles": offers_enabled}
    )
    calls: list[str] = []

    class ServiceStub:
        def invoke(self, operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
            calls.append(operation)
            return _lookup_result(Path(arguments["path"]))

    monkeypatch.setattr(window, "_create_ui_automation_service", ServiceStub)
    page = window.review_page
    page.review_table.selectAll()
    window.review_selection_controller.sync_review_menu_actions()
    assert not page.review_discogs_styles_action.isEnabled()
    assert not calls
    page.review_table.selectRow(0)
    window.review_selection_controller.sync_review_menu_actions()
    action = page.review_discogs_styles_action
    assert action.text() == "Discogs styles…"
    assert action.isEnabled()
    spec = window.track_menu_controller.review_menu()
    assert spec is not None
    research = next(item for item in spec.shown_items() if item.key == "review_research")
    assert any(item.key == "discogs_styles" for item in research.children)
    action.trigger()
    dialog = window.findChild(QDialog, "reviewDiscogsStylesDialog")
    assert dialog is not None and dialog.isVisible()
    lookup = dialog.findChild(QPushButton, "lookupDiscogsStylesButton")
    assert lookup is not None
    assert lookup.isEnabled() is offers_enabled
    if not offers_enabled:
        status = dialog.findChild(QLabel, "discogsStylesStatus")
        assert status is not None and "Offer genres from Discogs styles" in status.text()
        assert "Settings > Tags and names > Genres" in status.text()
        lookup.click()
    assert calls == []
    dialog.close()
    assert calls == []


@pytest.mark.parametrize("confirm", [False, True])
def test_discogs_styles_shows_exact_source_and_previews_a_mapped_genre_before_writing(
    qtbot: QtBot,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    confirm: bool,
    style_parent: QWidget,
) -> None:
    from beatneat.ui import review_discogs_styles_dialog as module

    path = tmp_path / "song.mp3"
    calls: list[tuple[str, dict[str, Any]]] = []
    opened: list[QUrl] = []
    activity: list[str] = []
    confirmations: list[Any] = []
    writing = Event()
    finish_write = Event()

    class ServiceStub:
        def invoke(self, operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
            calls.append((operation, arguments))
            if operation == LOOKUP:
                return _lookup_result(path)
            if operation == PREVIEW:
                return _preview_result(path)
            assert operation == EXECUTE
            writing.set()
            assert finish_write.wait(5)
            return {"written": 1, "undo": {"available": True, "operation_ids": [RECEIPT]}}

    def confirm_write(_dialog: QDialog, spec: Any, **_options: object) -> bool:
        confirmations.append(spec)
        assert not any(operation == EXECUTE for operation, _arguments in calls)
        return confirm

    monkeypatch.setattr(module, "confirm_write", confirm_write)
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda value: opened.append(value) or True)
    dialog = module.ReviewDiscogsStylesDialog(
        ServiceStub, path, open_activity=activity.append, parent=style_parent
    )
    dialog.show()
    assert not calls and not opened
    qtbot.keyClick(dialog.lookup, Qt.Key.Key_Space)
    qtbot.waitUntil(lambda: _add(dialog) is not None)
    assert calls == [(LOOKUP, {"path": str(path)})]

    links = dialog.findChildren(QLabel, "discogsStylesReleaseLink")
    assert len(links) == 2
    assert not opened
    for link, style in zip(links, ("Shoegaze", "<b>Unmapped</b>"), strict=True):
        assert link.isVisible() and link.minimumHeight() >= 24
        assert link.text() == f'<a href="{RELEASE}">Data provided by Discogs</a>'
        assert link.accessibleName() == f"Discogs data and exact release link for {style}"
        assert link.textInteractionFlags() & Qt.TextInteractionFlag.LinksAccessibleByKeyboard
        assert any(label.text() == style for label in link.parentWidget().findChildren(QLabel))
        link.linkActivated.emit(RELEASE)
    assert opened == [QUrl(RELEASE), QUrl(RELEASE)]
    (add,) = dialog.findChildren(QPushButton, "addDiscogsGenreButton")
    assert add.text() == "Add Shoegaze" and add.accessibleName() == "Add Shoegaze"
    assert add.minimumHeight() >= 24
    unmapped = [label for label in dialog.findChildren(QLabel) if label.text() == "<b>Unmapped</b>"]
    assert len(unmapped) == 1 and unmapped[0].textFormat() == Qt.TextFormat.PlainText

    qtbot.keyClick(add, Qt.Key.Key_Space)
    qtbot.waitUntil(lambda: bool(confirmations))
    (spec,) = confirmations
    assert spec.scope == str(path)
    (change,) = spec.rows
    assert (change.before, change.after) == ("Rock", "Rock · Shoegaze")
    assert calls[:2] == [
        (LOOKUP, {"path": str(path)}),
        (PREVIEW, {"paths": [str(path)], "discogs_style": "Shoegaze"}),
    ]
    if confirm:
        try:
            qtbot.waitUntil(writing.is_set)
            dialog.close()
            assert dialog.isVisible()
        finally:
            finish_write.set()
        qtbot.waitUntil(dialog.activity.isEnabled)
        assert calls[-1] == (
            EXECUTE,
            {"confirmation_id": CONFIRMATION, "synchronize_plex": False},
        )
        dialog.activity.click()
        assert activity == [RECEIPT]
    else:
        assert len(calls) == 2
        dialog.close()


def test_selection_change_during_confirmation_keeps_the_previous_track_read_only(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, style_parent: QWidget
) -> None:
    from beatneat.ui import review_discogs_styles_dialog as module

    path = tmp_path / "song.mp3"
    calls: list[str] = []
    current = True

    class ServiceStub:
        def invoke(self, operation: str, _arguments: dict[str, Any]) -> dict[str, Any]:
            calls.append(operation)
            return _lookup_result(path) if operation == LOOKUP else _preview_result(path)

    def changes_selection(_dialog: QDialog, _spec: Any, **_options: object) -> bool:
        nonlocal current
        current = False
        return True

    monkeypatch.setattr(module, "confirm_write", changes_selection)
    dialog = module.ReviewDiscogsStylesDialog(
        ServiceStub, path, selection_is_current=lambda: current, parent=style_parent
    )
    dialog.show()
    dialog.lookup.click()
    qtbot.waitUntil(lambda: _add(dialog) is not None)
    add = _add(dialog)
    assert add is not None
    add.click()
    qtbot.waitUntil(lambda: "selection changed" in dialog.status.text().lower())
    assert calls == [LOOKUP, PREVIEW]
    assert not add.isEnabled()
    dialog.close()


def test_closing_a_waiting_preview_discards_it_without_confirmation(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, style_parent: QWidget
) -> None:
    from beatneat.ui import review_discogs_styles_dialog as module

    path = tmp_path / "song.mp3"
    entered = Event()
    release = Event()
    calls: list[str] = []

    class ServiceStub:
        def invoke(self, operation: str, _arguments: dict[str, Any]) -> dict[str, Any]:
            calls.append(operation)
            if operation == LOOKUP:
                return _lookup_result(path)
            entered.set()
            assert release.wait(5)
            return _preview_result(path)

    def unexpected_confirmation(*_args: Any, **_options: object) -> bool:
        pytest.fail("A closed review must discard the delayed preview.")

    monkeypatch.setattr(module, "confirm_write", unexpected_confirmation)
    dialog = module.ReviewDiscogsStylesDialog(ServiceStub, path, parent=style_parent)
    dialog.show()
    dialog.lookup.click()
    try:
        qtbot.waitUntil(lambda: _add(dialog) is not None)
        add = _add(dialog)
        assert add is not None
        add.click()
        qtbot.waitUntil(entered.is_set)
        dialog.close()
        assert not dialog.isVisible()
    finally:
        release.set()
    qtbot.waitUntil(lambda: not shiboken6.isValid(dialog))
    assert calls == [LOOKUP, PREVIEW]


def test_a_preview_for_another_track_cannot_open_the_write_confirmation(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, style_parent: QWidget
) -> None:
    from beatneat.ui import review_discogs_styles_dialog as module

    path = tmp_path / "song.mp3"
    calls: list[str] = []

    class ServiceStub:
        def invoke(self, operation: str, _arguments: dict[str, Any]) -> dict[str, Any]:
            calls.append(operation)
            if operation == LOOKUP:
                return _lookup_result(path)
            return _preview_result(path.with_name("different.mp3"))

    def unexpected_confirmation(*_args: Any, **_options: object) -> bool:
        pytest.fail("The confirmation must match the selected file.")

    monkeypatch.setattr(module, "confirm_write", unexpected_confirmation)
    dialog = module.ReviewDiscogsStylesDialog(ServiceStub, path, parent=style_parent)
    dialog.show()
    dialog.lookup.click()
    qtbot.waitUntil(lambda: _add(dialog) is not None)
    add = _add(dialog)
    assert add is not None
    add.click()
    qtbot.waitUntil(lambda: "no genre change for this track" in dialog.status.text())
    assert calls == [LOOKUP, PREVIEW]
    dialog.close()


@pytest.mark.parametrize("case", ["untrusted_link", "expired_styles"])
def test_discogs_styles_rejects_invalid_release_attribution_and_expired_evidence(
    qtbot: QtBot, tmp_path: Path, case: str, style_parent: QWidget
) -> None:
    from beatneat.ui.review_discogs_styles_dialog import ReviewDiscogsStylesDialog

    path = tmp_path / "song.mp3"

    class ServiceStub:
        def invoke(self, operation: str, _arguments: dict[str, Any]) -> dict[str, Any]:
            assert operation == LOOKUP
            result = _lookup_result(path)
            if case == "untrusted_link":
                result["release_url"] = "https://www.discogs.com.example.test/release/42"
            else:
                result["expires_at"] = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()
            return result

    dialog = ReviewDiscogsStylesDialog(ServiceStub, path, parent=style_parent)
    dialog.show()
    dialog.lookup.click()
    qtbot.waitUntil(dialog.lookup.isEnabled)
    assert not dialog.findChildren(QLabel, "discogsStylesReleaseLink")
    assert _add(dialog) is None
    dialog.close()
