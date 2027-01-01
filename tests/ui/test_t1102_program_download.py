"""The only network and version work in these screens is a synthetic worker."""

from threading import Event, current_thread

import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QWidget

from beatneat.domain.byte_sizes import size_text
from beatneat.installer.desktop_program import ProgramDownloadCancelled
from beatneat.installer.programs import program_archive


@pytest.fixture
def download(qtbot, monkeypatch, tmp_path):
    from beatneat.ui import program_download as ui

    owner = QWidget()
    qtbot.addWidget(owner)
    owner._safe_mode = False
    owner.database_writer_state = "ready"
    child = QWidget(owner)
    owner.show()
    monkeypatch.setattr(
        ui, "available_program", lambda name: program_archive(name, "win32", "AMD64")
    )

    def unexpected(*args):
        pytest.fail("No worker without explicit confirmation")

    monkeypatch.setattr(ui, "install_program", unexpected)
    return ui, owner, child, tmp_path


@pytest.mark.parametrize("name", ["fpcalc", "ffmpeg"])
def test_confirmation_shows_exact_terms_and_escape_starts_nothing(download, name, qtbot):
    ui, _owner, child, data = download
    pin = ui.available_program(name)
    dialog = ui.ProgramDownloadDialog(child, name, pin, data)
    dialog.open()
    text = " ".join(label.text() for label in dialog.findChildren(QLabel))
    assert all(
        term in text for term in (pin.distributor, pin.version, pin.license, size_text(pin.size))
    )
    assert pin.url in text.replace("\u200b", "")
    assert "SHA-256" in text
    assert ("identify songs" if name == "fpcalc" else "optional") in text
    assert ("ffprobe.exe" in text) == (name == "ffmpeg")
    assert dialog.cancel.isDefault()
    for button in dialog.findChildren(QPushButton):
        assert button.accessibleName() and button.height() >= 24
    qtbot.keyClick(dialog, Qt.Key.Key_Escape)
    assert not dialog.isVisible() and not list(data.iterdir())


def test_confirm_once_returns_the_actual_path_from_a_worker(download, monkeypatch):
    ui, _owner, child, data = download
    main = current_thread()
    seen = []
    target = data / "programs" / "synthetic" / "fpcalc.exe"

    def worker(name, pin, root, control):
        seen.append((name, pin, root, current_thread() != main))
        assert control.begin(0)
        control.partial(0.5, "Synthetic transfer")
        return target

    def approve():
        dialog = QApplication.activeModalWidget()
        dialog.findChild(QPushButton, "programDownloadConfirmButton").click()
        dialog.confirm.click()

    monkeypatch.setattr(ui, "install_program", worker)
    QTimer.singleShot(0, approve)
    assert ui.get_program(child, "fpcalc", data_dir=data) == str(target)
    assert seen == [("fpcalc", ui.available_program("fpcalc"), data, True)]


@pytest.mark.parametrize("blocked", ["safe", "writer", "shutdown"])
def test_windows_that_cannot_save_do_not_download(download, blocked):
    ui, owner, child, data = download
    dialog = ui.ProgramDownloadDialog(child, "fpcalc", ui.available_program("fpcalc"), data)
    dialog.open()
    if blocked == "safe":
        owner._safe_mode = True
    elif blocked == "writer":
        owner.database_writer_state = "read_only"
    else:
        owner._components_shut_down = True
    dialog.confirm.click()
    assert ui.program_blocker(child)
    assert not dialog.confirm.isEnabled()
    dialog.reject()
    assert ui.get_program(child, "fpcalc", data_dir=data) is None


@pytest.mark.parametrize("how", ["escape", "close", "lost-writer"])
def test_stop_waits_for_worker_cleanup_and_rejects_late_success(download, how, qtbot, monkeypatch):
    ui, owner, child, data = download
    started, stopping, finish = Event(), Event(), Event()

    def slow(_name, _pin, _data, control):

        started.set()
        while not control.stop_requested() and not finish.wait(0.01):
            pass
        stopping.set()
        if not finish.wait(4):
            raise RuntimeError("Test did not release the synthetic worker")
        if how == "lost-writer":
            return data / "late.exe"
        raise ProgramDownloadCancelled("Stopped")

    monkeypatch.setattr(ui, "install_program", slow)
    dialog = ui.ProgramDownloadDialog(child, "fpcalc", ui.available_program("fpcalc"), data)
    dialog.open()
    dialog.confirm.click()
    try:
        qtbot.waitUntil(started.is_set)
        if how == "escape":
            qtbot.keyClick(dialog, Qt.Key.Key_Escape)
        elif how == "close":
            dialog.close()
        else:
            owner.database_writer_state = "read_only"
        qtbot.waitUntil(stopping.is_set)
        assert dialog.isVisible() and not dialog.confirm.isEnabled()
    finally:
        finish.set()
    qtbot.waitUntil(lambda: not dialog.isVisible())
    assert dialog.path is None


def test_worker_errors_never_display_exception_details(download, monkeypatch, qtbot):
    ui, _owner, child, data = download

    def fail(*args):
        raise RuntimeError("Private file and user details")

    monkeypatch.setattr(ui, "install_program", fail)
    dialog = ui.ProgramDownloadDialog(child, "ffmpeg", ui.available_program("ffmpeg"), data)
    dialog.open()
    dialog.confirm.click()
    qtbot.waitUntil(lambda: dialog.confirm.isEnabled())
    assert dialog.status.isVisible() and "private" not in dialog.status.text().lower()
    assert dialog.path is None
    dialog.reject()
