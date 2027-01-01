"""0.8.64: a final frame repair whose cleanup waits is shown to the owner, with two choices.

The notice in Needs you says why in plain words (the repaired file could not be checked: it could
not be read, or it changed after the repair) and that both copies of the original are kept; **Try
again now** runs the cleanup, **Keep both copies** stops the retries. A read-only window refuses
both. The Library's repair and Activity's Undo say the cleanup is waiting instead of plain success.

Every frame repair, frame Undo, Full Auto run and Apply that repaired a final frame reads the
waiting cleanups again, so the notice never outlives them; the sixth review's two desktop probes
are here as written. Synthetic paths only; no file changes.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from PySide6.QtWidgets import QLabel, QWidget

from beatneat.application.activity_feed import ActivityEntry
from beatneat.automation.apply_repairs import DoneRepair
from beatneat.ui.activity_wiring import ActivityController
from beatneat.ui.audio_tools_controller import AudioToolsController
from beatneat.ui.full_auto_controller import FullAutoController
from beatneat.ui.repair_cleanup_controller import RepairCleanupController
from beatneat.ui.review_apply_controller import ReviewApplyController
from beatneat.ui.window_banners import REPAIR_CLEANUP_KEY, WindowBanners


class _Service:
    def __init__(self, owed: list[str]) -> None:
        self.owed = list(owed)
        self.calls: list[object] = []

    def frame_trim_cleanups_owed(self) -> list[dict[str, Any]]:
        return [{"operation_id": op, "path": f"M:/Synthetic/{op}.mp3"} for op in self.owed]

    def retry_frame_trim_cleanups(self) -> dict[str, int]:
        self.calls.append("retry")
        resolved = len(self.owed)
        self.owed.clear()
        return {"resolved": resolved, "unresolved": 0}

    def keep_frame_trim_copies(self, operation_id: str) -> dict[str, Any]:
        self.calls.append(("keep", operation_id))
        self.owed.remove(operation_id)
        return {"operation_id": operation_id, "kept": True}


class _Shell:
    def __init__(self) -> None:
        self.said: list[tuple[str, str]] = []

    def announce(self, title: str, detail: str = "", **_kwargs: Any) -> None:
        self.said.append((title, detail))


class _Lease:
    def __init__(self, refusal: str | None) -> None:
        self.refusal = refusal
        self.asked: list[dict[str, Any]] = []

    def change_refused(self, show: Any, **options: Any) -> bool:
        if self.refusal is None:
            return False
        show("Not started · " + self.refusal)
        self.asked.append(options)  # 0.9.7: the click asks whether to switch to writing
        return True


class _Window(QWidget):
    def __init__(self, service: _Service, refusal: str | None = None) -> None:
        super().__init__()
        self.banners = WindowBanners(self)
        self.shell = _Shell()
        self.writer_lease_controller = _Lease(refusal)
        self.service = service

    def _create_ui_automation_service(self) -> _Service:
        return self.service


def _ready(qtbot: Any, service: _Service, refusal: str | None = None) -> tuple[_Window, Any]:
    window = _Window(service, refusal)
    qtbot.addWidget(window)
    controller = RepairCleanupController(window)
    controller.check()
    qtbot.waitUntil(lambda: not controller.busy, timeout=5000)
    return window, controller


def _buttons(window: _Window) -> dict[str, Any]:
    banner = window.banners.banner(REPAIR_CLEANUP_KEY)
    assert banner is not None
    return {button.text(): button for button in banner.action_buttons()}


def test_the_notice_says_why_and_offers_both_choices(qtbot: Any) -> None:
    window, _controller = _ready(qtbot, _Service(["first", "second"]))
    banner = window.banners.banner(REPAIR_CLEANUP_KEY)
    assert banner is not None
    assert banner.title() == "Repair cleanups are waiting"
    assert banner.text().startswith(
        "2 repaired files could not be checked: they could not be read, or changed after the "
        "repair."
    )
    assert "both copies of the original are kept" in banner.text()
    assert "tries again at each start" in banner.text()
    assert set(_buttons(window)) == {"Try again now", "Keep both copies"}


def test_none_waiting_shows_nothing(qtbot: Any) -> None:
    window, _controller = _ready(qtbot, _Service([]))
    assert window.banners.banner(REPAIR_CLEANUP_KEY) is None


def test_try_again_now_runs_the_cleanup_and_the_notice_goes(qtbot: Any) -> None:
    service = _Service(["only"])
    window, controller = _ready(qtbot, service)
    assert window.banners.banner(REPAIR_CLEANUP_KEY).title() == "A repair's cleanup is waiting"
    _buttons(window)["Try again now"].click()
    qtbot.waitUntil(lambda: not controller.busy and service.calls == ["retry"], timeout=5000)
    qtbot.waitUntil(lambda: window.banners.banner(REPAIR_CLEANUP_KEY) is None, timeout=5000)
    assert window.shell.said == [("Repair cleanup tried again", "Finished: every waiting cleanup.")]


def test_keep_both_copies_stops_the_retries(qtbot: Any) -> None:
    service = _Service(["first", "second"])
    window, controller = _ready(qtbot, service)
    _buttons(window)["Keep both copies"].click()
    qtbot.waitUntil(lambda: not controller.busy and len(service.calls) == 2, timeout=5000)
    qtbot.waitUntil(lambda: window.banners.banner(REPAIR_CLEANUP_KEY) is None, timeout=5000)
    assert service.calls == [("keep", "first"), ("keep", "second")]
    (said,) = window.shell.said
    assert said[0] == "Both copies kept" and "nothing was deleted" in said[1]
    assert said[1].endswith(
        "Where a repaired file's last check failed, the next audit checks it again."
    )


def test_a_read_only_window_refuses_both_choices(qtbot: Any) -> None:
    service = _Service(["only"])
    window, controller = _ready(qtbot, service, refusal="another program holds the writer")
    _buttons(window)["Try again now"].click()
    _buttons(window)["Keep both copies"].click()
    assert not controller.busy and service.calls == []
    refused = window.banners.banner("problem:The repair cleanup did not start")
    assert refused is not None and "another program holds the writer" in refused.text()
    assert window.banners.banner(REPAIR_CLEANUP_KEY) is not None
    lease = window.writer_lease_controller
    assert [options.get("ask") for options in lease.asked] == [True, True]


def _surface_window(checks: list[str]) -> SimpleNamespace:
    return SimpleNamespace(
        library_page=SimpleNamespace(audio_integrity_status=QLabel()),
        status_label=QLabel(),
        inventory_model=SimpleNamespace(reload=lambda: None),
        repair_cleanup_controller=SimpleNamespace(check=lambda: checks.append("check")),
    )


@pytest.mark.parametrize("waiting", [False, True])
def test_the_librarys_repair_says_when_the_cleanup_waits(qtbot: Any, waiting: bool) -> None:
    checks: list[str] = []
    window = _surface_window(checks)
    item = {"outcome": "repaired", **({"projection_pending": True} if waiting else {})}
    controller = SimpleNamespace(
        _frame_phase="execute", _window=window, _window_closed=lambda: False
    )
    AudioToolsController._on_frame_repair_finished(
        controller,  # type: ignore[arg-type]
        {"items": [item], "repaired_count": 1, "failed_count": 0},
    )
    text = window.library_page.audio_integrity_status.text()
    if waiting:
        assert text == (
            "Frame repair complete · 1 repaired · cleanup waiting for 1: both copies of the "
            "original are kept"
        )
        assert checks == ["check"]
    else:
        # Read again anyway: a repair that finished its cleanup may end an older notice.
        assert text == "Frame repair complete · 1 repaired" and checks == ["check"]


def test_activitys_undo_says_when_the_cleanup_waits(qtbot: Any) -> None:
    checks: list[str] = []
    said: list[tuple[str, str]] = []
    now = datetime.now(UTC)
    entry = ActivityEntry(
        key="audio_repair:synthetic",
        kind="tool",
        filters=("tools",),
        title="Repaired a final frame",
        detail="",
        at=now,
        first_at=now,
        source="audio_repair",
        undo_operation="audio.repair.undo",
        undo_operation_id="synthetic",
    )
    window = SimpleNamespace(
        repair_cleanup_controller=SimpleNamespace(check=lambda: checks.append("check")),
        tools_wiring=SimpleNamespace(
            after_tool_write=lambda _source: None, undone_in_activity=lambda _operations: None
        ),
        shell=SimpleNamespace(
            announce=lambda title, detail="", **_kw: said.append((title, detail))
        ),
        report_media_server_refresh=lambda _refresh: None,
    )
    controller = SimpleNamespace(
        _closed=False,
        _undo_entry=entry,
        _window=window,
        workspace=SimpleNamespace(forget_detail=lambda _key: None, show_notice=lambda _text: None),
        mark_stale=lambda: None,
        update_undo_state=lambda: None,
        open_latest=lambda: None,
        _finish_picture_job=lambda: None,
        _plex_after=lambda _phase, _result: ("", None),
    )
    ActivityController._on_tool_undone(
        controller,  # type: ignore[arg-type]
        "audio.repair.undo",
        {"outcome": "undone", "projection_pending": True},
    )
    ((title, detail),) = said
    assert title == "Undone: Repaired a final frame"
    assert detail.startswith("The original file was restored and verified. Its cleanup is waiting")
    assert "both copies of the original are kept" in detail and checks == ["check"]


# ---- the sixth review's desktop probes, as written -----------------------------------------------


def _activity_undo(controller: Any, result: dict[str, Any]) -> list[tuple[str, str]]:
    said: list[tuple[str, str]] = []
    now = datetime.now(UTC)
    entry = ActivityEntry(
        key="audio_repair:only",
        kind="tool",
        filters=("tools",),
        title="Repaired a final frame · cleanup waiting",
        detail="",
        at=now,
        first_at=now,
        source="audio_repair",
        undo_operation="audio.repair.undo",
        undo_operation_id="only",
    )
    window = SimpleNamespace(
        repair_cleanup_controller=controller,
        tools_wiring=SimpleNamespace(
            after_tool_write=lambda _source: None, undone_in_activity=lambda _operations: None
        ),
        shell=SimpleNamespace(
            announce=lambda title, detail="", **_kw: said.append((title, detail))
        ),
        report_media_server_refresh=lambda _refresh: None,
    )
    activity = SimpleNamespace(
        _closed=False,
        _undo_entry=entry,
        _window=window,
        workspace=SimpleNamespace(forget_detail=lambda _key: None, show_notice=lambda _text: None),
        mark_stale=lambda: None,
        update_undo_state=lambda: None,
        open_latest=lambda: None,
        _finish_picture_job=lambda: None,
        _plex_after=lambda _phase, _result: ("", None),
    )
    ActivityController._on_tool_undone(activity, "audio.repair.undo", result)  # type: ignore[arg-type]
    return said


def test_f3_the_notice_stays_after_an_undo_finished_the_waiting_cleanup(qtbot: Any) -> None:
    service = _Service(["only"])
    window, controller = _ready(qtbot, service)
    assert window.banners.banner(REPAIR_CLEANUP_KEY) is not None
    # The owner undoes that repair from Activity; the file reads again, so the Undo's own
    # cleanup finishes (no projection_pending) and both copies are released.
    service.owed.clear()
    said = _activity_undo(controller, {"outcome": "undone", "restored_from": "trimmed_bytes"})
    assert said and "cleanup is waiting" not in said[0][1]
    qtbot.wait(300)
    qtbot.waitUntil(lambda: not controller.busy, timeout=5000)
    # Expected: nothing waits, so the notice ("both copies of the original are kept") goes.
    assert window.banners.banner(REPAIR_CLEANUP_KEY) is None


def test_f3_keep_both_copies_on_a_stale_notice_says_copies_were_kept(qtbot: Any) -> None:
    service = _Service(["only"])
    window, controller = _ready(qtbot, service)
    service.owed.clear()  # finished meanwhile (an Undo, or a cleanup another step completed)
    _buttons(window)["Keep both copies"].click()
    qtbot.waitUntil(lambda: not controller.busy and bool(window.shell.said), timeout=5000)
    ((title, detail),) = window.shell.said
    # Expected: no claim that copies were kept when no cleanup was waiting.
    assert "copies of the original are kept" not in detail, (title, detail)


# ---- every step that may end a cleanup reads them again ------------------------------------------


def test_keep_with_nothing_waiting_says_nothing_changed(qtbot: Any) -> None:
    service = _Service(["only"])
    window, controller = _ready(qtbot, service)
    service.owed.clear()
    _buttons(window)["Keep both copies"].click()
    qtbot.waitUntil(lambda: not controller.busy and bool(window.shell.said), timeout=5000)
    assert window.shell.said == [
        ("Nothing was waiting", "No repair cleanup was waiting, so nothing changed.")
    ]
    assert window.banners.banner(REPAIR_CLEANUP_KEY) is None


def test_a_full_auto_run_reads_the_waiting_cleanups(qtbot: Any) -> None:
    """Full Auto trims a final frame before it writes: a cleanup that waits shows after the run."""

    window = MagicMock()
    window._close_after_scan = False
    window._library_processing_thread = None
    controller = SimpleNamespace(
        _window=window,
        job=MagicMock(preview_abandoned=False),
        sender=lambda: None,
        _full_auto_paths=frozenset(),
        _full_auto_current_path=None,
        _full_auto_server=None,
        _preview_cleanup=False,
    )
    FullAutoController._on_full_auto_thread_finished(controller)  # type: ignore[arg-type]
    window.repair_cleanup_controller.check.assert_called_once_with()


@pytest.mark.parametrize("kind", ["final_frames", "duration_header"])
def test_an_apply_that_repaired_a_final_frame_reads_the_waiting_cleanups(
    qtbot: Any, kind: str
) -> None:
    window = MagicMock()
    window._close_after_scan = False
    window._pending_bundled_artwork = None
    repaired = DoneRepair(
        path=Path("M:/Synthetic/Track.mp3"),
        kind=kind,  # type: ignore[arg-type]
        operation_id="synthetic",
        text="",
        before_sha256="a" * 64,
        after_sha256="b" * 64,
    )
    controller = SimpleNamespace(
        _window=window,
        _file_mutation_action="apply",
        mutation_job=SimpleNamespace(thread=None, worker=None, cancellation=None),
        _progress_finish=lambda: None,
        _queued_review_applies=[],
        _kept_backups=[],
        _last_apply_repairs=(repaired,),
        _apply_frame_repairs_planned=False,
        _undo_after_apply=None,
    )
    ReviewApplyController._on_file_mutation_thread_finished(controller)  # type: ignore[arg-type]
    checked = window.repair_cleanup_controller.check.call_count
    assert checked == (1 if kind == "final_frames" else 0)


def test_an_apply_that_put_its_trim_back_reads_the_waiting_cleanups(qtbot: Any) -> None:
    """The seventh review: an Apply whose write failed puts its trim back through Undo, and that
    Undo's cleanup may wait. Its repairs never reach the done list, so the plan says it."""

    window = MagicMock()
    window._close_after_scan = False
    window._pending_bundled_artwork = None
    controller = SimpleNamespace(
        _window=window,
        _file_mutation_action="apply",
        mutation_job=SimpleNamespace(thread=None, worker=None, cancellation=None),
        _progress_finish=lambda: None,
        _queued_review_applies=[],
        _kept_backups=[],
        _last_apply_repairs=(),
        _apply_frame_repairs_planned=True,
        _undo_after_apply=None,
    )
    ReviewApplyController._on_file_mutation_thread_finished(controller)  # type: ignore[arg-type]
    window.repair_cleanup_controller.check.assert_called_once_with()
    assert controller._apply_frame_repairs_planned is False  # read once, for this Apply


def test_a_real_apply_that_puts_its_trim_back_reads_the_waiting_cleanups(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The window's own Apply: the trim runs, the tag write fails, the trim is put back through
    Undo (synthetic files only). The waiting cleanups are read after it."""

    from PySide6.QtWidgets import QPushButton
    from tests.ui.test_uat_workflow import _accept_confirmations, _select_and_approve
    from tests.ui.test_v0861_repair_on_apply_ui import _idle, _sandbox, _window

    from beatneat.application.metadata_mutation import (
        MetadataMutationError,
        MetadataMutationExecutor,
    )
    from beatneat.ui.main_window import MainWindow

    seeded, original = _sandbox(tmp_path, "ui-put-back", "truncated_final_frame")
    _accept_confirmations(monkeypatch, [])
    monkeypatch.setattr(MainWindow, "_show_operation_warning", lambda *_args: None)

    def refused(*_args: Any, **_kwargs: Any) -> Any:
        raise MetadataMutationError("Synthetic refusal after the repair.")

    monkeypatch.setattr(MetadataMutationExecutor, "apply", refused)
    checks: list[str] = []
    monkeypatch.setattr(RepairCleanupController, "check", lambda _self: checks.append("check"))
    window = _window(qtbot, seeded)
    _select_and_approve(window)
    apply_button = window.findChild(QPushButton, "applySelectedChangesButton")
    assert apply_button is not None and apply_button.isEnabled()
    before = len(checks)
    apply_button.click()
    _idle(qtbot, window)
    assert seeded.source_path.read_bytes() == original  # the trim was put back
    assert window.review_apply_controller._last_apply_repairs == ()
    assert len(checks) == before + 1


def test_a_bulk_apply_that_puts_its_trim_back_reads_the_waiting_cleanups(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Bulk Apply: the damaged member's trim runs, the batch's write fails, the trim is put back
    (synthetic files only). The waiting cleanups are read after it."""

    from contextlib import closing
    from shutil import copyfile

    from tests.ui.test_uat_workflow import _accept_confirmations
    from tests.ui.test_v0861_repair_on_apply_ui import _damage, _idle, _window

    from beatneat.application.bulk_metadata_mutation import (
        BulkMetadataMutationError,
        BulkMetadataMutationExecutor,
    )
    from beatneat.application.uat_seed import seed_synthetic_uat
    from beatneat.automation.service import AutomationService
    from beatneat.db.review_repository import IdentificationReviewRepository
    from beatneat.domain.identification import CandidateProposal
    from beatneat.ui.main_window import MainWindow

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-ui-bulk-put-back")
    second = seeded.source_path.with_name("Second source.mp3")
    copyfile(seeded.source_path, second)
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.update_settings({"backup_directory": str(seeded.backup_directory)})
        service.scan(selected_files=[second])
        with service.session_factory.begin() as session:
            candidate = IdentificationReviewRepository(session).replace_candidates(
                second,
                (
                    CandidateProposal(
                        provider="musicbrainz",
                        provider_recording_id="12345678-1234-4234-9234-123456789003",
                        provider_release_id=None,
                        title="Second Title",
                        artist="Synthetic Artist",
                        album="Synthetic Repairs",
                        release_group_id=None,
                        release_date=None,
                        original_release_date=None,
                        edition=None,
                        source_url=None,
                        confidence_score=0.95,
                        rank=1,
                        query_summary="Synthetic candidate.",
                        retrieved_at=datetime.now(UTC),
                    ),
                ),
            )[0]
        service.approve(seeded.source_path, seeded.candidate_id)
        service.approve(second, candidate.id)
        damaged = _damage(service, second, "truncated_final_frame")
    _accept_confirmations(monkeypatch, [])
    monkeypatch.setattr(MainWindow, "_show_operation_warning", lambda *_args: None)

    def refused(*_args: Any, **_kwargs: Any) -> Any:
        raise BulkMetadataMutationError("Synthetic refusal after the repairs.")

    monkeypatch.setattr(BulkMetadataMutationExecutor, "apply", refused)
    checks: list[str] = []
    monkeypatch.setattr(RepairCleanupController, "check", lambda _self: checks.append("check"))
    window = _window(qtbot, seeded)
    before = len(checks)
    window.review_apply_controller.start_bulk_apply((seeded.source_path, second), scope="selected")
    _idle(qtbot, window)
    assert second.read_bytes() == damaged  # the trim was put back
    assert window.review_apply_controller._last_apply_repairs == ()
    assert len(checks) == before + 1


def test_keep_refused_while_a_file_is_in_use_says_so_and_the_notice_stays(qtbot: Any) -> None:
    """The eighth review: another program holds one repaired file. Keep is refused for it, in
    plain words; the notice stays, read again, with what still waits."""

    in_use = (
        "The repaired file is in use by another program, so nothing changed. Try again once it "
        "is closed."
    )

    class _Busy(_Service):
        def keep_frame_trim_copies(self, operation_id: str) -> dict[str, Any]:
            if operation_id == "second":
                raise ValueError(in_use)
            return super().keep_frame_trim_copies(operation_id)

    service = _Busy(["first", "second"])
    window, controller = _ready(qtbot, service)
    _buttons(window)["Keep both copies"].click()
    qtbot.waitUntil(
        lambda: window.banners.banner("problem:The repair cleanup did not finish") is not None,
        timeout=5000,
    )
    qtbot.waitUntil(lambda: not controller.busy, timeout=5000)
    problem = window.banners.banner("problem:The repair cleanup did not finish")
    assert problem is not None and in_use in problem.text()
    qtbot.waitUntil(
        lambda: (
            window.banners.banner(REPAIR_CLEANUP_KEY) is not None
            and window.banners.banner(REPAIR_CLEANUP_KEY).title() == "A repair's cleanup is waiting"
        ),
        timeout=5000,
    )
    assert service.owed == ["second"]
