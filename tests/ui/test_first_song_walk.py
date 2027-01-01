"""A fresh desktop with synthetic songs and in-process answers only."""

import json

import pytest
from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractButton, QApplication, QCheckBox
from scripts.trial import answers, demo_music

from beatneat.audio.fingerprint import (
    ChromaprintAdapter,
    FingerprintAvailability,
    FingerprintResult,
)
from beatneat.audio.synthetic_media import flac_bytes
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.ui_state_repository import FirstStartRepository
from beatneat.providers import http
from beatneat.ui.first_run import FirstRunDialog
from beatneat.ui.main_window import MainWindow
from beatneat.ui.theme import app_stylesheet
from beatneat.ui.toast import ToastHost


@pytest.mark.timeout(480)
def test_first_song(qtbot, tmp_path, monkeypatch):
    music = tmp_path / "Songs"
    music.mkdir()
    album = demo_music.ALBUMS[0]
    known = {}
    for n in range(161):
        number = n % len(album.songs) + 1
        name = f"Song{n:03}"
        tags = {"ARTIST": album.artist, "TITLE": album.songs[number - 1]}
        (music / f"{name}.flac").write_bytes(flac_bytes(comments=tags))
        known[name] = album.recording_id(number)
    (tmp_path / answers.FINGERPRINTS).write_text(json.dumps(known))
    monkeypatch.setattr(http.UrllibTransport, "send", http.UrllibTransport.send)
    monkeypatch.setattr(http.RateLimiter, "acquire", http.RateLimiter.acquire)
    answers.install(tmp_path)
    monkeypatch.setattr(
        ChromaprintAdapter,
        "availability",
        lambda self: FingerprintAvailability(True, "fpcalc", "Ready"),
    )
    monkeypatch.setattr(
        ChromaprintAdapter,
        "fingerprint",
        lambda self, path, **kw: FingerprintResult(path.stem, 180),
    )
    monkeypatch.setattr("beatneat.ui.removal_recovery.volume_roots", lambda _: [tmp_path])

    def songs():
        return {path: path.read_bytes() for path in music.rglob("*.flac")}

    before = songs()
    factory = create_session_factory(create_database(tmp_path / "fresh.sqlite3"))
    with factory.begin() as session:
        FirstStartRepository(session).expect()
    window = MainWindow(factory)
    window.guidance.choose_folder = lambda *_: music
    qtbot.addWidget(window)
    window.setStyleSheet(app_stylesheet())
    window.resize(1440, 900)
    window.show()
    window.start_guidance(first_install=True)
    qtbot.waitUntil(lambda: window.findChild(FirstRunDialog) is not None)
    dialog = window.findChild(FirstRunDialog)
    clicks = []

    def click(button):
        assert button and button.isVisible() and button.isEnabled(), getattr(
            button, "text", lambda: ""
        )()
        pos = (
            QPoint(8, button.height() // 2)
            if isinstance(button, QCheckBox)
            else button.rect().center()
        )
        clicks.append(button.objectName())
        QTest.mouseClick(button, Qt.MouseButton.LeftButton, pos=pos)
        qtbot.wait(60)

    click(dialog.next_button)
    click(dialog.findChild(QAbstractButton, "firstRunAddFolderButton"))
    click(dialog.next_button)
    click(dialog.online_checkbox)
    if not dialog.acoustid_checkbox.isChecked():
        click(dialog.acoustid_checkbox)
    if dialog.acoustid_key_edit.isVisible():
        QTest.keyClicks(dialog.acoustid_key_edit, "madeupclient")
    click(dialog.summary_button)
    assert dialog.scan_checkbox.isChecked()
    click(dialog.finish_tour_button)
    tour = window.guidance.tour
    qtbot.waitUntil(lambda: tour.running)
    while tour.running and len(clicks) < 40:
        click(tour.popover.next_button)
    qtbot.waitUntil(lambda: window.scan_controller.job.thread is None, timeout=30000)
    home = window.home_workspace
    qtbot.waitUntil(
        lambda: home.first_step is not None and home.first_step.action == "process", timeout=10000
    )
    assert home.isVisible()
    assert home._pipeline_counts.indexed == 161
    click(home.running_panel.step_button)
    qtbot.wait(400)
    assert (
        window.library_processing_controller.job.thread is not None
        or window.scan_controller.job.thread is not None
    ), window.status_label.text()
    qtbot.waitUntil(
        lambda: (
            window.library_processing_controller.job.thread is None
            and window.scan_controller.job.thread is None
        ),
        timeout=300000,  # A walk, not a race: a busy computer takes about two minutes here.
    )
    qtbot.waitUntil(lambda: home._pipeline_counts.identified == 161, timeout=10000)
    qtbot.waitUntil(lambda: window.review_page.review_table.model().rowCount() > 0, timeout=10000)
    table = window.review_page.review_table
    assert table.model().rowCount() > 0, window.status_label.text()
    assert home._pipeline_counts.fingerprint_ready == 161
    assert home._pipeline_counts.identified == 161
    assert songs() == before
    QTest.mouseClick(
        table.viewport(),
        Qt.MouseButton.LeftButton,
        pos=table.visualRect(table.model().index(0, 1)).center(),
    )
    clicks.append("choose")
    qtbot.wait(300)
    timer = QTimer(window)
    timer.setInterval(150)
    questions = []
    applied = []

    def confirm():
        modal = QApplication.activeModalWidget()
        if modal is None:
            return
        if applied and home._pipeline_counts.applied != 1:
            return
        button = modal.findChild(QAbstractButton, "confirmWriteButton")
        questions.append(modal.windowTitle())
        if not button or not button.isEnabled() or len(questions) > 1:
            modal.reject()
            return
        clicks.append("confirm")
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)

    timer.timeout.connect(confirm)
    timer.start()

    # Click as soon as Undo appears, while Apply still owns the task.
    def undo_at_once(toast):
        if applied or toast.undo_button is None:
            return
        assert toast.undo_button.isEnabled()
        assert window._file_mutation_thread is not None
        assert len(questions) == 1 and len(clicks) == 17
        applied.append(songs())
        questions.clear()
        toast.undo_button.click()

    window.findChild(ToastHost).message_shown.connect(undo_at_once)
    click(window.review_page.approve_button)
    qtbot.wait(600)
    bar = window.review_workspace.apply_bar
    assert bar.apply_button.isEnabled(), (questions, bar.apply_button.toolTip())
    click(bar.apply_button)
    qtbot.waitUntil(lambda: bool(applied), timeout=30000)
    (after,) = applied
    assert len(after) == 161 and len(before.items() - after.items()) == 1
    qtbot.waitUntil(lambda: bool(questions), timeout=30000)
    qtbot.waitUntil(lambda: home._pipeline_counts.applied == 0 and songs() == before, timeout=60000)
    timer.stop()
    assert len(questions) == 1
    assert songs() == before
