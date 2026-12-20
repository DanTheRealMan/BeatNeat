"""Closing an interrupted copy in Activity must leave the disputed file alone."""

from tests.unit.application.test_lyric_exports import _interrupted, _song
from tests.unit.application.test_lyric_exports import exports as exports
from tests.unit.automation.test_local_lyrics_import import local_song as local_song

from beatneat.application.lyric_exports import LyricExports
from beatneat.ui import activity_wiring
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace


def test_only_the_interrupted_lyrics_notice_changes_on_the_open_page(
    qtbot, tmp_path, local_song, monkeypatch
):
    service, _, _ = local_song
    writer = LyricExports(service.session_factory)
    window = MainWindow(service.session_factory)
    qtbot.addWidget(window)
    window.show()
    window.navigation.setCurrentRow(int(Workspace.ACTIVITY))
    page = window.activity_workspace
    controller = window.activity_controller
    qtbot.waitUntil(lambda: page.loaded and not page.rendering(), timeout=30000)
    rows = page._rows.copy()
    assert page.lyrics_banner.isHidden()

    event = _interrupted(writer, _song(tmp_path, "Interrupted"), monkeypatch)
    event.target.write_bytes(b"Keep this edit")
    writer.recover_pending()
    (entry,) = service.invoke("library.lyrics.local.interrupted", {})["entries"]
    controller.look()
    assert page.lyrics_banner.isVisible()
    assert str(event.target) in page.lyrics_file.text()
    assert page._rows == rows

    service.invoke(
        "library.lyrics.local.keep",
        {
            "operation_id": entry["operation_id"],
            "event_index": entry["event_index"],
            "confirm": True,
        },
    )
    controller.look()
    assert page.lyrics_banner.isHidden()
    assert controller._interrupted_lyrics is None
    assert page._rows == rows
    assert event.target.read_bytes() == b"Keep this edit"
    window.close()


def test_activity_offers_one_exact_receipt_and_never_changes_lyrics(
    qtbot, tmp_path, exports, monkeypatch
):
    event = _interrupted(exports, _song(tmp_path, "Original"), monkeypatch)
    event.target.write_bytes(b"My version")
    exports.recover_pending()
    window = MainWindow(exports.factory)
    qtbot.addWidget(window)
    page = window.activity_workspace
    window.activity_controller.refresh()
    qtbot.waitUntil(lambda: not page.lyrics_banner.isHidden(), timeout=15000)
    assert event.target.name in page.lyrics_file.text()
    assert page.keep_lyrics.text() == "Keep this file and close the entry"
    seen = []

    def confirm(parent, spec):
        seen.append(spec)
        return len(seen) == 2

    monkeypatch.setattr(activity_wiring, "confirm_write", confirm)
    notices = []
    with monkeypatch.context() as busy:
        from types import SimpleNamespace

        busy.setattr(window.activity_controller, "_undo_runner", SimpleNamespace(busy=True))
        busy.setattr(page, "show_notice", notices.append)
        page.keep_lyrics.click()
    assert notices == [activity_wiring.msg.ACTIVITY_BLOCK_UNDO_UNDO()]
    assert not seen and exports.store.unresolved()
    assert event.target.read_bytes() == b"My version"
    page.keep_lyrics.click()
    assert seen[0].scope == str(event.target)
    assert seen[0].eyebrow == "Activity"
    assert seen[0].problems == ("You cannot reopen this entry or undo this copy.",)
    assert seen[0].show_details and not seen[0].rows
    assert exports.store.unresolved()
    page.keep_lyrics.click()
    qtbot.waitUntil(lambda: not exports.store.unresolved(), timeout=15000)
    qtbot.waitUntil(page.lyrics_banner.isHidden, timeout=15000)
    assert event.target.read_bytes() == b"My version"
    assert exports.store.latest(event.operation_id).phase == "KEPT"
    window.close()


def test_interrupted_lyrics_shows_the_full_name_even_after_a_late_result(
    qtbot, tmp_path, exports, monkeypatch, qapp
):
    from PySide6.QtCore import QCoreApplication, QEvent

    from beatneat.ui.appearance import set_application_style_sheet
    from beatneat.ui.fonts import register_bundled_fonts
    from beatneat.ui.theme import stylesheet_for_theme

    event = _interrupted(exports, _song(tmp_path, "Original"), monkeypatch)
    event.target.write_bytes(b"My version")
    exports.recover_pending()
    register_bundled_fonts()
    set_application_style_sheet(qapp, stylesheet_for_theme("light"))
    window = MainWindow(exports.factory)
    qtbot.addWidget(window)
    window.resize(1180, 790)
    window.show()
    window.navigation.setCurrentRow(int(Workspace.ACTIVITY))
    page = window.activity_workspace
    window.activity_controller.refresh()
    qtbot.waitUntil(page.lyrics_banner.isVisible, timeout=15000)
    label = page.lyrics_file
    QCoreApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest)
    assert label.height() >= label.heightForWidth(label.width())
    assert page.keep_lyrics.geometry().bottom() < page.lyrics_banner.height()
    window.close()
