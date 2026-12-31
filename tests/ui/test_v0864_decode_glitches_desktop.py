"""0.8.64: where the desktop shows the files that play with glitches.

Home's Full decode check row counts them apart from the failures (information: they need a look
but are never damaged); the Full decode check window's summary and results name them and their
rows say Plays with glitches; the Library's State filter offers them. Pure functions and one
window built offscreen; no decoder.
"""

from __future__ import annotations

from typing import Any

import pytest
from tests.unit.automation.test_v0864_glitch_recheck import library

from beatneat.application.decode_damage import HealthDecode
from beatneat.ui.decode_verify_dialog import result_text, summary_text
from beatneat.ui.home_quality import decode_item
from beatneat.ui.library_workspace import STATE_FILTERS

__all__ = ["library"]


def test_home_counts_glitches_apart_from_the_failures() -> None:
    only = decode_item(None, checked=True, glitches=5)
    assert only.state == "needs" and only.count == 5
    assert only.text == "5 files play with glitches"
    assert only.title == "Files that play with glitches"
    assert "nothing is held or removed" in only.detail
    one = decode_item(None, checked=True, glitches=1)
    assert one.text == "1 file plays with glitches"
    failed = decode_item(HealthDecode(damaged=9, undecodable=3).line, checked=True, glitches=2)
    assert failed.state == "damaged" and failed.count == 12
    assert failed.detail.endswith("2 play with glitches")
    assert decode_item(None, checked=True).state == "ok"
    part = decode_item(None, checked=True, verified=1_000, in_scope=1_200)
    assert part.state == "unknown" and part.detail == "1,000 of 1,200 files verified"
    good = decode_item(None, checked=True, verified=1_200, in_scope=1_200)
    assert good.state == "ok"
    assert good.detail == "No files failed the full decode check · 1,200 of 1,200 files verified"
    health = HealthDecode(glitches=3, checked=True)
    assert health.line is None and health.glitch_line == "3 files play with glitches"
    assert HealthDecode().glitch_line is None


def test_the_full_decode_check_window_names_them() -> None:
    summary: dict[str, Any] = {"verified_current": 10, "in_scope": 12, "damaged": 1}
    assert summary_text({**summary, "glitches": 2}) == (
        "Verified 10 of 12 files · 1 damaged · 2 play with glitches"
    )
    assert summary_text(summary) == "Verified 10 of 12 files · 1 damaged"
    assert summary_text({**summary, "verified_current": 7, "not_fully_checked": 3}) == (
        "Verified 7 of 12 files · 3 decoded, not fully checked for glitches · 1 damaged"
    )
    finished = {
        "status": "completed",
        "selected": 40,
        "processed": 40,
        "stored": 40,
        "by_status": {"verified": 39, "attention": 1},
        "glitch_recheck": 38,
        "glitches": 1,
    }
    assert result_text(finished) == (
        "Verified 40 files. 38 MP3s were checked again for glitches. 1 plays with glitches. "
        "No file changed."
    )
    kept = {
        "status": "completed",
        "selected": 2,
        "processed": 2,
        "stored": 0,
        "by_status": {"kept_earlier_result": 2},  # as the run counts them
        "kept_earlier": 2,
    }
    assert result_text(kept) == (
        "Verified 0 files. 2 files keep their earlier result: the check could not be completed. "
        "No file changed."
    )
    again = {**finished, "glitch_recheck": 0, "glitches": 0, "checksum_recheck": 1}
    assert result_text(again) == (
        "Verified 40 files. 1 MP3 was checked again for the checksums. No file changed."
    )


def test_the_window_labels_a_glitch_row(qtbot: Any) -> None:
    from PySide6.QtWidgets import QWidget

    from beatneat.ui.decode_verify_dialog import DecodeVerifyPage

    owner = QWidget()
    qtbot.addWidget(owner)
    dialog = DecodeVerifyPage(owner)
    dialog.show_items(
        [
            {
                "path": "M:/Library/a.mp3",
                "status": "attention",
                "findings": [
                    {
                        "code": "glitches",
                        "severity": "attention",
                        "text": "plays with glitches (the music jumps at 34 places)",
                    }
                ],
                "verified_at": "2026-11-29T03:00:00",
            },
            {
                "path": "M:/Library/b.mp3",
                "status": "attention",
                "findings": [{"code": "dropouts", "severity": "attention", "text": "1 dropout"}],
                "verified_at": "2026-11-29T03:00:00",
            },
        ]
    )
    assert dialog.table.item(0, 1).text() == "Plays with glitches"
    assert dialog.table.item(1, 1).text() == "Worth a look"
    assert "jumps at 34 places" in dialog.table.item(0, 2).text()


def test_the_window_marks_a_row_awaiting_a_header_recheck(qtbot: Any) -> None:
    """Review T1008t: a saved result judged with an earlier header finding says so."""

    from PySide6.QtWidgets import QWidget

    from beatneat.ui.decode_verify_dialog import DecodeVerifyPage

    owner = QWidget()
    qtbot.addWidget(owner)
    dialog = DecodeVerifyPage(owner)
    dialog.show_items(
        [
            {
                "path": "M:/Library/a.mp3",
                "status": "attention",
                "findings": [{"code": "short", "severity": "attention", "text": "decodes short"}],
                "verified_at": "2026-11-29T03:00:00",
                "header_recheck": True,
                "header_recheck_note": "Judged with an earlier header finding.",
            }
        ]
    )
    assert dialog.table.item(0, 1).text() == "Worth a look (awaits a header recheck)"
    assert "earlier header finding" in dialog.table.item(0, 2).text()


def test_the_library_offers_the_filter() -> None:
    assert ("Plays with glitches", "decode_glitches") in STATE_FILTERS


def test_the_window_offers_the_glitch_check_alone(
    qtbot: Any, tmp_path: Any, monkeypatch: Any
) -> None:
    """0.8.64: the MP3s checked before the glitch check, walked without a decode."""

    from tests.ui.test_v0837rp_desktop import _Service, _window

    from beatneat.ui.decode_verify_dialog import DecodeVerifyPage

    service = _Service()
    service.release.set()
    window = _window(qtbot, tmp_path)
    monkeypatch.setattr(window, "_create_ui_automation_service", lambda: service)
    dialog = DecodeVerifyPage(window)
    qtbot.addWidget(dialog)
    dialog.show()
    assert not dialog.workers.isVisible()
    dialog.mode.set_value("stream_only")
    assert dialog.mode.cards["stream_only"].button.text() == "Quick glitch check for MP3s"
    assert dialog.workers.isVisible() and dialog.workers.value() == 2
    # It sits under the cards that say which files, not in a window of its own.
    assert dialog.scope.isAncestorOf(dialog.workers) and not dialog.workers.isWindow()
    assert dialog.scope.isAncestorOf(dialog.mode)
    assert (dialog.workers.minimum(), dialog.workers.maximum()) == (1, 8)
    assert dialog.workers.accessibleName() == "MP3s the glitch check reads at once"
    dialog.workers.setValue(3)
    assert dialog.start()
    qtbot.waitUntil(lambda: not dialog.running, timeout=10_000)
    assert service.audits[0]["mode"] == "stream_only" and service.audits[0]["workers"] == 3
    dialog.mode.set_value("missing")
    assert not dialog.workers.isVisible()
    dialog.shutdown()
    window.close()


def test_the_glitch_check_alone_says_what_it_did() -> None:
    run = {"mode": "stream_only", "status": "completed", "selected": 5, "stored": 3, "glitches": 2}
    assert result_text({**run, "by_status": {"checked": 2, "partial": 1, "unreadable": 2}}) == (
        "Checked 3 MP3s for glitches without decoding them; 2 play with glitches. 1 file could "
        "be checked only in part. 2 files could not be read as scanned; a later check takes "
        "them. No file changed."
    )
    cancelled = result_text({**run, "status": "stopped", "stop_reason": "cancelled"})
    assert cancelled.startswith("Cancelled. 3 MP3s were checked for glitches (2 play with")
    outage = {**run, "status": "paused", "paused": True, "stop_reason": "source_unreachable"}
    assert result_text(outage).startswith(
        "Paused: the network share could not be reached. 3 MP3s were checked for glitches (2 "
        "play with glitches) and kept. When the share is back, Continue or the next check goes "
        "on with the rest, starting with the files it could not read."
    )
    unread = {**run, "status": "paused", "paused": True, "stop_reason": "share_unavailable"}
    assert result_text(unread).startswith(
        "Paused: 8 files in a row could not be read. 3 MP3s were checked for glitches (2 play "
        "with glitches) and kept. Continue reads them again, a few times at most, and goes on "
        "with the rest."
    )
    assert result_text({**run, "selected": 0, "stored": 0, "glitches": 0}) == (
        "No MP3 to check for glitches now. No file changed."
    )


# -- the window's own run and its reading (review T1008f) ------------------------------------------


def _local_window(qtbot: Any, service: Any, monkeypatch: Any) -> Any:
    """The window running checks in this process (no automation server holds the writer)."""

    from PySide6.QtWidgets import QWidget

    from beatneat.ui.decode_verify_dialog import DecodeVerifyPage

    owner = QWidget()
    qtbot.addWidget(owner)
    monkeypatch.setattr(owner, "_create_ui_automation_service", lambda: service, raising=False)
    dialog = DecodeVerifyPage(owner)
    qtbot.addWidget(dialog)
    dialog.mode.set_value("stream_only")
    dialog.workers.setValue(1)
    dialog.show()
    qtbot.waitUntil(lambda: not dialog._reader.busy, timeout=10_000)
    return dialog


def test_a_share_outage_in_the_window_offers_continue(
    qtbot: Any, library: Any, monkeypatch: Any
) -> None:
    from pathlib import Path

    from tests.unit.automation.test_v0864_stream_pass import _earlier, _row, _store

    from beatneat.audio import decode_verify
    from beatneat.automation import decode_verify_runs
    from beatneat.db.decode_verify_repository import verification_key

    service, _music, files, _decoder = library
    ordered = sorted(files, key=verification_key)
    _store(service).put_many([_earlier(path) for path in files])
    online: list[bool] = [False]
    read: list[Path] = []
    real = decode_verify.check_stream_detached

    def walk(path: str, size: int, modified_time_ns: int) -> Any:
        read.append(Path(path))
        if not online[0] and Path(path) != ordered[0]:
            return path, None, 0, "unreadable"
        return real(path, size, modified_time_ns)

    monkeypatch.setattr(decode_verify_runs, "check_stream_detached", walk)
    monkeypatch.setattr(decode_verify_runs, "_share_reachable", lambda _path: online[0])
    audits: list[dict[str, Any]] = []
    audit = service.audit_decodes

    def recorded(**options: Any) -> Any:
        audits.append({key: options.get(key) for key in ("mode", "since", "workers")})
        return audit(**options)

    monkeypatch.setattr(service, "audit_decodes", recorded)
    dialog = _local_window(qtbot, service, monkeypatch)
    try:
        assert dialog.start()
        qtbot.waitUntil(lambda: not dialog.running and not dialog._reader.busy, timeout=10_000)
        assert dialog.status_text.startswith("Paused: the network share could not be")
        assert read == ordered[:2]
        assert dialog.continue_button.isVisible() and dialog.continue_button.isEnabled()
        assert dialog.cancel_button.isEnabled() and not dialog.start_button.isEnabled()
        online[0] = True
        dialog.continue_button.click()
        qtbot.waitUntil(lambda: not dialog.running and not dialog._reader.busy, timeout=10_000)
        # The same choices, from the file the outage left unread on.
        assert read == [*ordered[:2], *ordered[1:]]
        assert audits == [{"mode": "stream_only", "since": None, "workers": 1}] * 2
        assert [_row(service, path).measurement.stream_state for path in ordered] == ["checked"] * 3
        assert not dialog.run_line.isVisible() and dialog.start_button.isEnabled()
    finally:
        dialog.shutdown()


def test_cancel_after_an_outage_in_the_window_keeps_what_was_checked(
    qtbot: Any, library: Any, monkeypatch: Any
) -> None:
    from tests.unit.automation.test_v0864_stream_pass import _earlier, _row, _store

    from beatneat.audio import decode_verify
    from beatneat.automation import decode_verify_runs
    from beatneat.db.decode_verify_repository import verification_key
    from beatneat.ui.job_choices import answer_with

    service, _music, files, _decoder = library
    ordered = sorted(files, key=verification_key)
    _store(service).put_many([_earlier(path) for path in files])
    real = decode_verify.check_stream_detached

    def walk(path: str, size: int, modified_time_ns: int) -> Any:
        if path != str(ordered[0]):
            return path, None, 0, "unreadable"
        return real(path, size, modified_time_ns)

    monkeypatch.setattr(decode_verify_runs, "check_stream_detached", walk)
    monkeypatch.setattr(decode_verify_runs, "_share_reachable", lambda _path: False)
    dialog = _local_window(qtbot, service, monkeypatch)
    try:
        assert dialog.start()
        qtbot.waitUntil(lambda: not dialog.running and not dialog._reader.busy, timeout=10_000)
        with answer_with(cancel=True):
            dialog.cancel()
        assert dialog.status_text.startswith("Cancelled.")
        assert not dialog.paused and dialog.start_button.isEnabled()
        assert _row(service, ordered[0]).measurement.stream_state == "checked"
    finally:
        dialog.shutdown()


def test_the_window_reading_after_a_run_puts_nothing_on_hold(
    qtbot: Any, library: Any, monkeypatch: Any
) -> None:
    from pathlib import Path

    from tests.unit.automation.test_v0864_stream_pass import _earlier, _row, _store

    from beatneat.application.decode_damage import held_keys
    from beatneat.audio import decode_verify
    from beatneat.automation import decode_verify_runs
    from beatneat.db.decode_verify_repository import verification_key

    service, _music, files, _decoder = library
    walked, other, _rest = sorted(files, key=verification_key)
    _store(service).put_many([_earlier(walked), _earlier(other, decode_errors=1)])
    dialog = _local_window(qtbot, service, monkeypatch)
    real = decode_verify.check_stream_detached

    def walk(path: str, size: int, modified_time_ns: int) -> Any:
        if Path(path) != walked:
            return path, None, 0, "unreadable"
        return real(path, size, modified_time_ns)

    monkeypatch.setattr(decode_verify_runs, "check_stream_detached", walk)
    monkeypatch.setattr(decode_verify_runs, "_share_reachable", lambda _path: False)
    try:
        service.update_settings({"decode_verify_sensitivity": "strict"})
        assert dialog.start()
        qtbot.waitUntil(lambda: not dialog.running and not dialog._reader.busy, timeout=10_000)
        assert _row(service, walked).measurement.stream_state == "checked"
        row = _row(service, other)
        assert (row.status, row.rules) == ("attention", "standard")
        assert held_keys(service.session_factory, service._settings()) == frozenset()
        # The list shows it as Strict judges it.
        listed = {dialog.table.item(index, 0).text() for index in range(dialog.table.rowCount())}
        assert other.name in listed
    finally:
        dialog.shutdown()


def test_continue_in_the_window_counts_from_the_first_file(
    qtbot: Any, library: Any, monkeypatch: Any
) -> None:
    """Review T1008g: after Continue the progress and the result cover the whole check."""

    from pathlib import Path

    from tests.unit.automation.test_v0864_stream_pass import _earlier, _store

    from beatneat.audio import decode_verify
    from beatneat.automation import decode_verify_runs
    from beatneat.db.decode_verify_repository import verification_key

    service, _music, files, _decoder = library
    ordered = sorted(files, key=verification_key)
    _store(service).put_many([_earlier(path) for path in ordered])
    online: list[bool] = [False]
    read: list[Path] = []
    real = decode_verify.check_stream_detached

    def walk(path: str, size: int, modified_time_ns: int) -> Any:
        read.append(Path(path))
        if not online[0] and Path(path) != ordered[0]:
            return path, None, 0, "unreadable"
        return real(path, size, modified_time_ns)

    monkeypatch.setattr(decode_verify_runs, "check_stream_detached", walk)
    monkeypatch.setattr(decode_verify_runs, "_share_reachable", lambda _path: online[0])
    dialog = _local_window(qtbot, service, monkeypatch)
    try:
        assert dialog.start()
        qtbot.waitUntil(lambda: not dialog._runner.busy and not dialog._reader.busy, timeout=15_000)
        assert dialog.continue_button.isVisible() and read == ordered[:2]
        online[0] = True
        dialog.continue_button.click()
        qtbot.waitUntil(lambda: not dialog._runner.busy and not dialog._reader.busy, timeout=15_000)
        assert read == [*ordered[:2], *ordered[1:]]
        assert (dialog.progress_bar.value(), dialog.progress_bar.maximum()) == (3, 3)
        assert dialog.status_text.startswith("Checked 3 MP3s for glitches without decoding them"), (
            dialog.status_text
        )
    finally:
        dialog.shutdown()


def _paused_after_the_first_of_three(qtbot: Any, library: Any, monkeypatch: Any) -> Any:
    """The window's check paused by the share after the first of three MP3s, and the switches
    for the rest: whether the share answers, and an event that holds the next file's read."""

    import threading
    from pathlib import Path

    from tests.unit.automation.test_v0864_stream_pass import _earlier, _store

    from beatneat.audio import decode_verify
    from beatneat.automation import decode_verify_runs
    from beatneat.db.decode_verify_repository import verification_key

    service, _music, files, _decoder = library
    ordered = sorted(files, key=verification_key)
    _store(service).put_many([_earlier(path) for path in ordered])
    online: list[bool] = [False]
    hold: dict[str, threading.Event] = {}
    real = decode_verify.check_stream_detached

    def walk(path: str, size: int, modified_time_ns: int) -> Any:
        if not online[0] and Path(path) != ordered[0]:
            return path, None, 0, "unreadable"
        if online[0] and "release" in hold:
            hold["waiting"].set()
            if not hold["release"].wait(10):
                raise AssertionError("The test did not release the read.")
        return real(path, size, modified_time_ns)

    monkeypatch.setattr(decode_verify_runs, "check_stream_detached", walk)
    monkeypatch.setattr(decode_verify_runs, "_share_reachable", lambda _path: online[0])
    dialog = _local_window(qtbot, service, monkeypatch)
    assert dialog.start()
    qtbot.waitUntil(lambda: not dialog._runner.busy and not dialog._reader.busy, timeout=15_000)
    assert dialog.continue_button.isVisible()
    assert (dialog.progress_bar.value(), dialog.progress_bar.maximum()) == (1, 3)
    return service, ordered, dialog, online, hold


def test_continue_in_the_window_estimates_over_the_whole_check(
    qtbot: Any, library: Any, monkeypatch: Any
) -> None:
    """Review T1008h: the first update after Continue counts the file done before the pause in
    the time it took, not in a fresh clock (no time left from one second for two files)."""

    import threading
    import time

    from tests.unit.automation.test_v0864_stream_pass import _row

    from beatneat.application.job_progress import ScopeProgress
    from beatneat.ui import decode_verify_dialog

    service, ordered, dialog, online, hold = _paused_after_the_first_of_three(
        qtbot, library, monkeypatch
    )
    try:
        worked = getattr(dialog._paused_run, "seconds", 0.0)
        # The window's own estimate after Continue and this one on one clock, held still: on
        # the real clock the window's read could come just after the start (Linux's clock is
        # that fine), less than a second before the read below, and was counted down instead.
        frozen = time.monotonic()
        monkeypatch.setattr(
            decode_verify_dialog, "ScopeProgress", lambda: ScopeProgress(clock=lambda: frozen)
        )
        hold.update(waiting=threading.Event(), release=threading.Event())
        online[0] = True
        dialog.continue_button.click()
        qtbot.waitUntil(
            lambda: hold["waiting"].is_set() and dialog._progress.started, timeout=5_000
        )
        progress = dialog._progress
        assert (progress.done, progress.total) == (1, 3)
        resumed = progress._resumed_at
        assert resumed == frozen
        progress.clock = lambda: resumed + 1
        eta = progress.eta_seconds()
        if worked > 0:
            # Over the whole check: (the seconds before the pause + 1 s) for a third of it.
            assert progress.carried_seconds == pytest.approx(worked)
            assert eta == pytest.approx((worked + 1) * 2)
        else:
            assert eta is None  # too short to measure: its own pace, after a few files
        hold["release"].set()
        qtbot.waitUntil(lambda: not dialog._runner.busy and not dialog._reader.busy, timeout=15_000)
        assert all(_row(service, path).measurement.stream_state == "checked" for path in ordered)
        assert (dialog.progress_bar.value(), dialog.progress_bar.maximum()) == (3, 3)
    finally:
        if "release" in hold:
            hold["release"].set()
        dialog.shutdown()


def test_continue_in_the_window_keeps_the_first_count_when_another_check_took_a_file(
    qtbot: Any, library: Any, monkeypatch: Any
) -> None:
    """Review T1008h: paused at 1 of 3, another check records one of the two left; the window's
    count stays 3. Review T1008i: it counts the files it checked itself, so it ends at 2 of 3."""

    from tests.unit.automation.test_v0864_stream_pass import _row

    service, ordered, dialog, online, _hold = _paused_after_the_first_of_three(
        qtbot, library, monkeypatch
    )
    try:
        online[0] = True
        saved = service.audit_decodes(mode="stream_only", paths=[ordered[1]], workers=1)
        assert saved["stored"] == 1
        dialog.continue_button.click()
        qtbot.waitUntil(lambda: not dialog._runner.busy and not dialog._reader.busy, timeout=15_000)
        assert all(_row(service, path).measurement.stream_state == "checked" for path in ordered)
        assert (dialog.progress_bar.value(), dialog.progress_bar.maximum()) == (2, 3)
    finally:
        dialog.shutdown()


def test_continue_in_the_window_counts_no_file_now_waiting_for_verify(
    qtbot: Any, library: Any, monkeypatch: Any
) -> None:
    """Review T1008i: paused at 1 of 3; the two left have findings, and Strict is chosen before
    Continue, so they wait for a Verify: the window stays at 1 of 3 and says they wait."""

    from pathlib import Path

    from tests.unit.automation.test_v0864_stream_pass import _earlier, _row, _store

    from beatneat.audio import decode_verify
    from beatneat.automation import decode_verify_runs
    from beatneat.db.decode_verify_repository import verification_key

    service, _music, files, _decoder = library
    ordered = sorted(files, key=verification_key)
    _store(service).put_many(
        [_earlier(path, decode_errors=int(n > 0)) for n, path in enumerate(ordered)]
    )
    online: list[bool] = [False]

    def walk(path: str, size: int, modified_time_ns: int) -> Any:
        if not online[0] and Path(path) != ordered[0]:
            return path, None, 0, "unreadable"
        return decode_verify.check_stream_detached(path, size, modified_time_ns)

    monkeypatch.setattr(decode_verify_runs, "check_stream_detached", walk)
    monkeypatch.setattr(decode_verify_runs, "_share_reachable", lambda _path: online[0])
    dialog = _local_window(qtbot, service, monkeypatch)
    try:
        assert dialog.start()
        qtbot.waitUntil(lambda: not dialog._runner.busy and not dialog._reader.busy, timeout=15_000)
        assert dialog.continue_button.isVisible()
        assert (dialog.progress_bar.value(), dialog.progress_bar.maximum()) == (1, 3)
        online[0] = True
        service.update_settings({"decode_verify_sensitivity": "strict"})
        dialog.continue_button.click()
        qtbot.waitUntil(lambda: not dialog._runner.busy and not dialog._reader.busy, timeout=15_000)
        assert [_row(service, path).measurement.stream_state for path in ordered] == [
            "checked",
            None,
            None,
        ]
        assert "2 MP3s wait" in dialog.status_text
        assert (dialog.progress_bar.value(), dialog.progress_bar.maximum()) == (1, 3)
    finally:
        dialog.shutdown()


def test_continue_in_the_window_counts_a_waiting_file_once(
    qtbot: Any, library: Any, monkeypatch: Any
) -> None:
    """Review T1008j: the first MP3 is walked but left waiting (the setting changed while it was
    read), then the share drops; after a Verify judges it and the share is back, Continue walks
    all three, each counted once."""

    from pathlib import Path

    from tests.unit.automation.test_v0864_stream_pass import _earlier, _store, _walk_whole

    from beatneat.automation import decode_verify_runs
    from beatneat.db.decode_verify_repository import verification_key

    service, _music, files, _decoder = library
    ordered = sorted(files, key=verification_key)
    _store(service).put_many(
        [_earlier(path, decode_errors=int(n == 0)) for n, path in enumerate(ordered)]
    )
    online: list[bool] = [False]

    def walk(path: str, size: int, modified_time_ns: int) -> Any:
        if not online[0]:
            if Path(path) != ordered[0]:
                return path, None, 0, "unreadable"
            service.update_settings({"decode_verify_sensitivity": "strict"})
        return _walk_whole(path, size, modified_time_ns)

    monkeypatch.setattr(decode_verify_runs, "check_stream_detached", walk)
    monkeypatch.setattr(decode_verify_runs, "_share_reachable", lambda _path: online[0])
    dialog = _local_window(qtbot, service, monkeypatch)
    try:
        assert dialog.start()
        qtbot.waitUntil(lambda: not dialog._runner.busy and not dialog._reader.busy, timeout=15_000)
        assert dialog.continue_button.isVisible()
        assert (dialog.progress_bar.value(), dialog.progress_bar.maximum()) == (0, 3)
        assert service.audit_decodes(paths=[ordered[0]])["rejudged"] == 1
        online[0] = True
        dialog.continue_button.click()
        qtbot.waitUntil(lambda: not dialog._runner.busy and not dialog._reader.busy, timeout=15_000)
        assert "Checked 3 MP3s" in dialog.status_text, dialog.status_text
        assert (dialog.progress_bar.value(), dialog.progress_bar.maximum()) == (3, 3)
    finally:
        dialog.shutdown()


def test_a_cancel_during_a_decode_in_the_window_counts_no_file(
    qtbot: Any, library: Any, monkeypatch: Any
) -> None:
    """Review T1008j: Cancel while the first file is decoded: the decode it cut short is no file
    done, in the progress or in the sentence."""

    from pathlib import Path
    from threading import Event

    from PySide6.QtWidgets import QWidget

    from beatneat.automation import decode_verify_runs
    from beatneat.db.decode_verify_repository import verification_key
    from beatneat.ui import decode_verify_dialog

    service, _music, files, _decoder = library
    first = min(files, key=verification_key)
    began, release = Event(), Event()

    def cut_short(name: str, **_options: Any) -> Any:
        assert Path(name) == first
        began.set()
        assert release.wait(10)
        return name, None, None, "the decoder did not finish"

    monkeypatch.setattr(decode_verify_runs, "verify_detached", cut_short)
    monkeypatch.setattr(decode_verify_dialog, "confirm_cancel", lambda *_a, **_k: True)
    owner = QWidget()
    qtbot.addWidget(owner)
    monkeypatch.setattr(owner, "_create_ui_automation_service", lambda: service, raising=False)
    dialog = decode_verify_dialog.DecodeVerifyPage(owner)
    qtbot.addWidget(dialog)
    dialog.show()

    def idle() -> bool:
        return not dialog._runner.busy and not dialog._reader.busy

    try:
        qtbot.waitUntil(idle, timeout=15_000)
        assert dialog.start()
        qtbot.waitUntil(began.is_set, timeout=10_000)
        dialog.cancel_button.click()
        release.set()
        qtbot.waitUntil(idle, timeout=15_000)
        assert "Cancelled after 0 files" in dialog.status_text
        assert (dialog.progress_bar.value(), dialog.progress_bar.maximum()) == (0, 3)
    finally:
        release.set()
        qtbot.waitUntil(idle, timeout=15_000)
        dialog.shutdown()
