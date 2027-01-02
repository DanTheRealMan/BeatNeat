"""Show the expanded captions in real widgets without invoking services or writing files."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QSize
from PySide6.QtWidgets import QLabel, QMessageBox, QPushButton, QWidget

from beatneat.application.service_control import Waiting, Work
from beatneat.domain.saved_views import TrackViewLayout
from beatneat.messages import Message, load_catalog, using_catalog
from beatneat.ui import database_size, tray, tray_health, tray_logs, tray_panel
from beatneat.ui.acoustid_link_dialog import AcoustIdLinkDialog
from beatneat.ui.artist_images_dialog import ArtistImagesDialog
from beatneat.ui.data_move import MoveDialog
from beatneat.ui.free_recovery_space import FreeRecoverySpaceDialog
from beatneat.ui.install_offers import InstallOffers
from beatneat.ui.interrupted_stage_dialog import InterruptedStageDialog
from beatneat.ui.recovery_check_dialog import RecoveryCheckDialog
from beatneat.ui.saved_views_dialog import SavedViewsDialog
from beatneat.ui.settings_captions import group_caption
from beatneat.ui.settings_layout import GROUP_KEYS, GROUPS_BY_KEY
from beatneat.ui.tag_import_dialog import TagImportDialog
from beatneat.ui.unreadable_files_dialog import UnreadableFilesDialog
from beatneat.ui.writer_handover_dialog import WriterHandoverProgressDialog
from beatneat.ui.writer_takeover_dialog import WriterTakeoverProgressDialog


@pytest.fixture
def desktop(qtbot):
    with using_catalog(load_catalog("pseudo")):
        parent = QWidget()
        qtbot.addWidget(parent)
        parent.resize(1280, 720)
        parent._session_factory = None
        parent._safe_mode = False
        parent.register_tool_job = Mock()
        yield parent


def _fits(qtbot, window, text):
    qtbot.addWidget(window)
    screen = QSize(1280, 720)
    window.resize(window.sizeHint().expandedTo(window.size()).boundedTo(screen))
    window.show()
    if layout := window.layout():
        layout.activate()
    assert window.width() <= screen.width() and window.height() <= screen.height()
    expected = Message("test.caption", text, "Full pseudo caption.")()
    candidates = [*window.findChildren(QLabel), *window.findChildren(QPushButton)]
    label = next((w for w in candidates if w.isVisible() and w.text() == expected), None)
    assert label is not None, (expected, [w.text() for w in candidates if w.isVisible()])
    if isinstance(label, QLabel) and label.wordWrap():
        assert label.heightForWidth(label.width()) <= label.height()
    else:
        assert label.fontMetrics().horizontalAdvance(expected) <= label.contentsRect().width()
    window.hide()


def test_status_menu_and_window(qtbot, desktop):
    menu = tray.Menu(dispatch=Mock())
    qtbot.addWidget(menu)
    assert menu.health.text() == Message("test.menu", "Health and logs", "Menu.")()
    assert menu.sizeHint().width() <= 1280
    window = tray.StatusWindow(menu)
    window.update_view(tray.View("unreachable"))
    _fits(qtbot, window, "Can't reach the server")


def test_health(qtbot, desktop):
    window = tray_health.HealthWindow(Mock(), Mock())
    window.display(tray.View("unreachable"), folders=False, mirror=None)
    _fits(qtbot, window, "BeatNeat could not verify the local server.")


def test_partial_health_is_not_an_all_clear(qtbot, desktop, monkeypatch):
    window = tray_health.HealthWindow(Mock(), Mock())
    qtbot.addWidget(window)
    rows = [tray_health._Row("A", "B"), tray_health._Row("C", "D", state="unchecked")]
    monkeypatch.setattr(tray_health, "_rows", lambda *_: rows)
    window.display(tray.View("stopped"), folders=False, mirror=None)
    assert (
        Message(
            "test.partial",
            "Choose Check now to check your music folders and recovery drive.",
            "Partial.",
        )()
        in window.summary.text()
    )


def test_panel(qtbot, desktop):
    menu = tray.Menu(dispatch=Mock())
    qtbot.addWidget(menu)
    window = tray_panel.TrayPanel(menu)
    window.update_view(tray.View("down"))
    _fits(qtbot, window, "Check the server before continuing.")


def test_panel_translates_known_work_only(qtbot, desktop):
    menu = tray.Menu(dispatch=Mock())
    qtbot.addWidget(menu)
    window = tray_panel.TrayPanel(menu)
    qtbot.addWidget(window)
    window._job(Work(job="Scanning", upcoming=(Waiting("Custom work", 2, "files"),)))
    assert window.job.text() == Message("test.job", "Scanning", "Job.")()
    assert "Custom work" in window.next_jobs.accessibleName()
    assert Message("test.unit", "files", "Unit.")() in window.next_jobs.accessibleName()


def test_logs(qtbot, desktop, monkeypatch):
    monkeypatch.setattr(tray_logs.LogPage, "_load", lambda self: None)
    window = tray_logs.LogPage(lambda: None)
    _fits(qtbot, window, "Follow new lines · Off")


@pytest.mark.parametrize(
    ("dialog", "text"),
    [
        (WriterTakeoverProgressDialog, "Reading what the background server is doing…"),
        (WriterHandoverProgressDialog, "Waiting until nothing runs in this window…"),
    ],
)
def test_writer_progress(qtbot, desktop, dialog, text):
    window = dialog(desktop)
    _fits(qtbot, window, text)
    window.finish()


def test_install_offer(qtbot, desktop, monkeypatch):
    seen = []

    def inspect(box):
        seen.append(box.defaultButton())
        _fits(qtbot, box, "Give the shortcuts and the command the new name")
        return 0

    monkeypatch.setattr(QMessageBox, "exec", inspect)
    assert not InstallOffers(desktop, None)._confirm()
    assert seen


def test_writer_confirmation_text(qtbot, desktop):
    from beatneat.ui.writer_handover_dialog import WriterHandoverDialogs
    from beatneat.ui.writer_takeover import CancelDrainOutcome, DrainAccess, idle_choice_text

    box, accept = WriterHandoverDialogs.build_confirmation(desktop)
    qtbot.addWidget(box)
    assert (
        Message(
            "test.offer",
            "This window first waits until nothing runs here, then stops starting changes.",
            "Step.",
        )()
        in box.text()
    )
    assert accept.text() == Message("test.write", "Hand writing to the server", "Button.")()
    assert "recommended" not in idle_choice_text(DrainAccess())
    outcome = CancelDrainOutcome("cancelled", "Service reply.")
    assert outcome.title == Message("test.drain", "The server accepts writes again", "Title.")()
    assert outcome.message == "Service reply."


def test_column_keys_and_user_labels_are_data(desktop):
    from beatneat.domain.tag_editor import CUSTOM_PREFIX
    from beatneat.ui.saved_views_dialog import _ViewRows

    model = _ViewRows(desktop)
    model.set_page(
        {
            "columns": [
                {"key": "title", "label": "Title"},
                {"key": CUSTOM_PREFIX + "Title", "label": "Title"},
            ],
            "rows": [],
        }
    )
    assert model.keys == ("title", CUSTOM_PREFIX + "Title")
    assert model.labels == (Message("test.title", "Title", "Column.")(), "Title")


def test_database(qtbot, desktop, monkeypatch):
    monkeypatch.setattr(database_size, "database_path_of", lambda _: None)
    _fits(
        qtbot,
        database_size.MakeDatabaseSmallerDialog(desktop),
        "Measuring the database in the background…",
    )


def test_move(qtbot, desktop, tmp_path, monkeypatch):
    monkeypatch.setattr(MoveDialog, "_run", lambda *_: None)
    item = SimpleNamespace(back=False, source=tmp_path, old=tmp_path, new=tmp_path / "new")
    window = MoveDialog(item)
    _fits(qtbot, window, "Checking your library…")


def test_recovery_check(qtbot, desktop):
    _fits(qtbot, RecoveryCheckDialog(desktop, ["sample"]), "Checking the files in the background…")


def test_free_space(qtbot, desktop, tmp_path):
    _fits(
        qtbot,
        FreeRecoverySpaceDialog(desktop, tmp_path, 30),
        "Preview what would be removed first.",
    )


def test_incomplete_copies(qtbot, desktop):
    _fits(qtbot, InterruptedStageDialog(desktop), "Preview what would be cleared first.")


def test_unreadable(qtbot, desktop):
    _fits(qtbot, UnreadableFilesDialog(desktop), "Reading the unreadable files…")


def test_unreadable_row_and_confirmation(desktop):
    from beatneat.ui import unreadable_flow

    item = {"path": "sample.flac", "copy": "copy.flac", "status": "removable", "kind": "not_audio"}
    row = unreadable_flow.row_words(item)
    assert row[1] == Message("test.reason", "Not audio", "Reason.")()
    assert row[4] == Message("test.copy", "Has a readable copy", "Copy.")()
    assert row[2] == "copy.flac"
    ready = {**item, "status": "ready", "destination": "managed_recovery"}
    confirmation = unreadable_flow.removal_confirmation({"items": [ready]})
    assert confirmation.kind == "remove"
    assert confirmation.title == Message(
        "test.remove", "Remove {count} unreadable file", "Title.", fields={"count": "number"}
    )(count=1)
    assert confirmation.confirm_label == confirmation.title
    assert "copy.flac" in confirmation.rows[0].after


def test_artist(qtbot, desktop, tmp_path):
    window = ArtistImagesDialog(
        Mock(), tmp_path / "sample.flac", write_blocker=lambda: None, parent=desktop
    )
    window._show_credit({"provider_name": "Sample", "source_url": "https://fanart.tv/sample"})
    link = Message(
        "test.source", "Open {provider} source page", "Link.", fields={"provider": "text"}
    )
    assert link(provider="Sample") in window.credit["Source page"].text()
    _fits(qtbot, window, "Search for the scanned track's album artist.")


def test_tags(qtbot, desktop, tmp_path):
    window = TagImportDialog(
        tmp_path / "sample.csv", invoke=Mock(), field_labels={}, max_rows=10, parent=desktop
    )
    _fits(qtbot, window, "Choose the spreadsheet's encoding, then read its columns.")


def test_account(qtbot, desktop):
    window = AcoustIdLinkDialog(desktop, Mock())
    window._result("start", {"status": "failed", "message": "A message from the service."})
    assert window._status.text() == "A message from the service."
    window._result("start", {"status": "approved"})
    _fits(qtbot, window, "AcoustID account connected.")


def test_saved_columns(qtbot, desktop, monkeypatch):
    monkeypatch.setattr(SavedViewsDialog, "_run", lambda *_: None)
    window = SavedViewsDialog(
        desktop, TrackViewLayout(), invoke=Mock(), apply=Mock(), writable=True
    )
    _fits(qtbot, window, "Add custom")


def test_group_names(qtbot, desktop, tmp_path):
    from tests.ui.test_v08xs_settings_workspace import _open_settings, _window

    window = _window(qtbot, tmp_path / "settings.sqlite3")
    window.resize(1280, 720)
    _open_settings(window)
    workspace = window.settings_workspace
    index, choice = workspace.group_index, workspace.group_choice
    for key in ("plex", "covers"):
        group = GROUPS_BY_KEY[key]
        row = GROUP_KEYS.index(key)
        expected = Message("test.name", group.label, "Settings.")()
        assert group_caption(group) == index.item(row).text() == choice.itemText(row) == expected
        control = index if index.isVisible() else choice
        assert control.isVisible()
        assert control.fontMetrics().horizontalAdvance(expected) <= control.width() - 24
