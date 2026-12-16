from types import SimpleNamespace

from PySide6.QtCore import Qt

from beatneat.application.data_cutover_copy import CutoverCancelled
from beatneat.ui import data_cutover_dialog


def test_ready_dialog_shows_preflight_and_can_select_the_old_folder(qtbot, monkeypatch) -> None:
    returned = []

    def prepare(*, progress, cancelled, admit_writes):
        assert not admit_writes
        progress("space", 13_000_000_000, 25_000_000_000)
        progress("copying", 4_200_000_000, 13_000_000_000)
        progress("promoting", 0, None)

    monkeypatch.setattr(
        data_cutover_dialog, "retained_copy_detail", lambda _: "The original folder is retained."
    )
    cutover = SimpleNamespace(prepare=prepare, rollback=lambda: returned.append(True))
    dialog = data_cutover_dialog._MoveDialog(cutover)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(dialog._continue.isEnabled)
    assert "13.0 GB" in dialog._space.text()
    assert "25.0 GB" in dialog._space.text()
    assert dialog._retained.text() == "The original folder is retained."
    assert not dialog._cancel_button.isEnabled()
    qtbot.mouseClick(dialog._return_to_original, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(dialog._continue.isEnabled)
    assert returned == [True]
    assert dialog._status.text() == "The original data folder is ready"


def test_cancel_uses_the_copy_cancellation_boundary(qtbot) -> None:
    seen = []

    def prepare(*, progress, cancelled, admit_writes):
        progress("copying", 2, 100)
        from time import sleep

        for _ in range(300):
            if cancelled():
                seen.append(True)
                raise CutoverCancelled("fixture cancelled")
            sleep(0.01)
        raise RuntimeError("Cancel was not delivered to the worker")

    dialog = data_cutover_dialog._MoveDialog(SimpleNamespace(prepare=prepare))
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog._progress.value() == 2)
    qtbot.mouseClick(dialog._cancel_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: dialog._finished)
    assert seen == [True]
    assert dialog.error is None
