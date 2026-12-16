"""Activity can check older failures without retrying them or changing the current list."""

from threading import Event, current_thread
from types import SimpleNamespace

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QAbstractItemView, QDialog, QPushButton
from tests.unit.application.test_earlier_conversion_failures import _failed_conversion

from beatneat.application import activity_feed, earlier_failures
from beatneat.ui.main_window import MainWindow
from beatneat.ui.window_text import local_stamp


def test_activity_checks_again_without_selection_or_permission_to_write(
    qtbot, tmp_path, monkeypatch
):
    factory, item, transaction, entry = _failed_conversion(tmp_path, monkeypatch)
    before = transaction.journal.events(entry.entry_id)
    window = MainWindow(factory, cache_dir=tmp_path / "cache")
    qtbot.addWidget(window)
    try:
        controller = window.history_controller
        assert not controller.check_recovery_entries_button.isEnabled()
        button = window.findChild(QPushButton, "checkEarlierFailuresButton")
        assert button is not None and button.isEnabled()
        assert button.accessibleName() and button.minimumHeight() >= 24
        assert button.property("kind") != "write"
        button.click()
        dialog = window.findChild(QDialog, "earlierFailuresDialog")
        assert dialog is not None
        qtbot.waitUntil(dialog.again.isEnabled, timeout=10_000)
        assert dialog.model.rowCount() == 1
        assert "Conversion" in dialog.model.item(0, 0).text()
        assert item.source.name in dialog.model.item(0, 1).text()
        assert "matches" in dialog.model.item(0, 2).text()
        assert "Convert to FLAC." in dialog.detail.text()
        assert "Recovery was needed." in dialog.detail.text()
        assert local_stamp(before[-1].occurred_at, seconds=True) in dialog.detail.text()
        assert str(item.source) in dialog.detail.text()
        assert "matches" in dialog.detail.text()
        assert dialog.table.editTriggers() == QAbstractItemView.EditTrigger.NoEditTriggers
        assert entry.entry_id not in dialog.status.text()
        assert all(b.property("kind") != "write" for b in dialog.findChildren(QPushButton))

        item.target.write_bytes(b"Different song")
        qtbot.keyClick(dialog.again, Qt.Key.Key_Space)
        qtbot.waitUntil(dialog.again.isEnabled, timeout=10_000)
        assert "do not prove" in dialog.model.item(0, 2).text()
        assert transaction.journal.events(entry.entry_id) == before
        assert item.target.read_bytes() == b"Different song"
        qtbot.waitUntil(dialog.open_entry.isVisible)
        qtbot.keyClick(dialog.open_entry, Qt.Key.Key_Space)
        workspace = window.activity_workspace
        activity_row = workspace.row(f"format_conversion:{entry.run_id}")
        assert activity_row is not None and activity_row.expanded
        assert entry.entry_id in activity_row.entry.operation_ids
        assert not controller.check_recovery_entries_button.isEnabled()
    finally:
        window.close()
        factory.kw["bind"].dispose()


def test_closing_while_the_drive_is_slow_discards_the_result(qtbot, tmp_path, monkeypatch):
    from beatneat.ui.earlier_failures_dialog import EarlierFailuresDialog

    entered, cancelled_seen = Event(), Event()
    threads = []

    def slow(factory, *, cancelled, **kwargs):
        threads.append(current_thread())
        entered.set()
        for _ in range(500):
            if cancelled():
                cancelled_seen.set()
                break
            cancelled_seen.wait(0.01)
        return earlier_failures.EarlierFailureReport({}, ())

    monkeypatch.setattr(earlier_failures, "check_earlier_failures", slow)
    dialog = EarlierFailuresDialog(None, object())
    dialog.open()
    qtbot.waitUntil(entered.is_set)
    assert threads != [current_thread()]
    assert not dialog.again.isEnabled()
    dialog.reject()
    qtbot.waitUntil(cancelled_seen.is_set)


def test_only_a_row_with_an_activity_group_can_open_it(qtbot, tmp_path, monkeypatch):
    from beatneat.ui.earlier_failures_dialog import EarlierFailuresDialog

    factory, first, _, old = _failed_conversion(tmp_path, monkeypatch, name="First.wav")
    factory.kw["bind"].dispose()
    factory, second, _, new = _failed_conversion(
        tmp_path, monkeypatch, name="Second.wav", stop="UNDONE"
    )
    monkeypatch.setattr(activity_feed, "TOOL_JOURNAL_LIMIT", 1)
    reads = []
    read = activity_feed.read_activity

    def groups(*args, **kwargs):
        reads.append(current_thread())
        return read(*args, **kwargs)

    monkeypatch.setattr(activity_feed, "read_activity", groups)
    opened = []
    dialog = EarlierFailuresDialog(None, factory, open_activity=opened.append)
    dialog.open()
    try:
        qtbot.waitUntil(dialog.again.isEnabled, timeout=20_000)
        assert dialog.model.rowCount() == 2
        dialog.table.selectRow(1)
        qtbot.waitUntil(dialog.open_entry.isVisible, timeout=10_000)
        assert str(second.source) in dialog.detail.text()
        assert (
            "Undo the conversion." in dialog.detail.text()
            and "Undo failed." in dialog.detail.text()
        )
        assert local_stamp(new.updated_at, seconds=True) in dialog.detail.text()
        dialog.table.selectRow(0)
        assert not dialog.open_entry.isVisible()
        assert str(first.source) in dialog.detail.text()
        assert (
            "Convert to FLAC." in dialog.detail.text()
            and "Recovery was needed." in dialog.detail.text()
        )
        assert local_stamp(old.updated_at, seconds=True) in dialog.detail.text()
        dialog.table.activated.emit(dialog.model.index(0, 1))
        assert opened == [] and dialog.isVisible()
        dialog.table.selectRow(1)
        assert dialog.open_entry.isVisible()
        assert len(reads) == 1 and reads[0] != current_thread()
    finally:
        dialog.reject()
        factory.kw["bind"].dispose()


def test_the_first_row_and_progress_arrive_before_cancel_and_stay_after(qtbot, monkeypatch):
    from beatneat.ui.earlier_failures_dialog import EarlierFailuresDialog

    candidate = earlier_failures.EarlierFailure(
        "child",
        "Lyrics file",
        "Song.lrc",
        False,
        "output",
        "Matches the verified file.",
        "parent",
    )
    cancelled_seen = Event()
    opened = []

    def slow(factory, *, cancelled, progress, **kwargs):
        progress(0, 480, None)
        progress(1, 480, candidate)
        for _ in range(1000):
            if cancelled():
                cancelled_seen.set()
                break
            cancelled_seen.wait(0.01)
        return earlier_failures.EarlierFailureReport(
            {"output": 1, "uncertain": 0, "waiting": 0},
            (candidate,),
            available=480,
            checked=1,
            cancelled=True,
            next_offset=1,
        )

    def groups(factory, *, focus, **kwargs):
        focus(SimpleNamespace(operation_ids=("parent",)))

    monkeypatch.setattr(activity_feed, "read_activity", groups)
    monkeypatch.setattr(earlier_failures, "check_earlier_failures", slow)
    dialog = EarlierFailuresDialog(None, object(), open_activity=opened.append)
    dialog.open()
    try:
        qtbot.waitUntil(lambda: dialog.model.rowCount() == 1)
        assert "1 of 480" in dialog.status.text()
        assert dialog.cancel.isEnabled() and not dialog.again.isEnabled()
        qtbot.keyClick(dialog.cancel, Qt.Key.Key_Space)
        qtbot.waitUntil(dialog.again.isEnabled)
        assert cancelled_seen.is_set()
        assert "Cancelled" in dialog.status.text() and "1 of 480" in dialog.status.text()
        assert dialog.model.rowCount() == 1
        assert "Song.lrc" in dialog.detail.text()
        assert not dialog.cancel.isEnabled()
    except BaseException:
        dialog.reject()
        raise
    qtbot.waitUntil(dialog.open_entry.isVisible)
    dialog.open_entry.click()
    assert opened == ["parent"]


def test_a_late_or_failed_activity_lookup_never_hides_receipts_or_opens_the_wrong_row(
    qtbot, monkeypatch
):
    from beatneat.ui.earlier_failures_dialog import EarlierFailuresDialog

    row = earlier_failures.EarlierFailure(
        "old", "Removal", "First.wav", False, "uncertain", "Uncertain.", "old", "Remove a song."
    )
    opened, reads = [], []
    started, release = Event(), Event()

    def groups(factory, *, focus, **kwargs):
        reads.append(current_thread())
        if len(reads) == 1:
            started.set()
            assert release.wait(5)
            focus(SimpleNamespace(operation_ids=("old",)))
        else:
            raise OSError("Synthetic feed unavailable")

    def checked(factory, *, progress, **kwargs):
        progress(1, 1, row)
        return earlier_failures.EarlierFailureReport(
            {**earlier_failures.empty_counts(), "uncertain": 1}, (row,), available=1, checked=1
        )

    monkeypatch.setattr(activity_feed, "read_activity", groups)
    monkeypatch.setattr(earlier_failures, "check_earlier_failures", checked)
    dialog = EarlierFailuresDialog(None, object(), open_activity=opened.append)
    dialog.open()
    try:
        qtbot.waitUntil(started.is_set)
        qtbot.waitUntil(dialog.again.isEnabled)
        assert "Remove a song." in dialog.detail.text()
        assert not dialog.open_entry.isVisible()
        dialog.again.click()
        qtbot.waitUntil(dialog.again.isEnabled)
        release.set()
        qtbot.waitUntil(lambda: len(reads) == 2 and not dialog._links.busy)
        assert "First.wav" in dialog.detail.text()
        assert not dialog.open_entry.isVisible()
        dialog.table.activated.emit(dialog.model.index(0, 1))
        assert opened == [] and dialog.isVisible()
    finally:
        release.set()
        dialog.reject()
