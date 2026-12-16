"""The desktop musical-tag workflow delegates measurement, confirmation and Undo."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from threading import Event, get_ident
from types import SimpleNamespace
from typing import Any, cast

import pytest
from PySide6.QtWidgets import QComboBox, QToolButton

from beatneat.automation.service import AutomationService
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.job_choices import answer_with
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.tempo_key_page import TempoKeyPage
from beatneat.ui.tool_catalog import TOOL_GROUPS
from beatneat.ui.write_confirmation import WriteConfirmationSpec

RUN_ID = "a" * 32
PREVIEW_ID = "b" * 64
SHA256 = "c" * 64
OPERATION_ID = "d" * 32


def _run(status: str, stop_reason: str | None) -> dict[str, Any]:
    return {
        "run_id": RUN_ID,
        "status": status,
        "stop_reason": stop_reason,
        "progress": {"percent": 100 if status == "completed" else 40, "eta_seconds": 12},
        "controls": {
            "pause": status == "running",
            "cancel": status in {"running", "paused", "interrupted"},
            "resume": status in {"paused", "interrupted"},
        },
    }


@dataclass
class _Service:
    source: Path
    calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    writable: bool = True
    ready: bool = True
    allow_preview: Event | None = None
    allow_apply: Event = field(default_factory=Event)
    state: str = "completed"
    stop_reason: str | None = None
    continue_to: str = "completed"
    # 0.8.61: the status a measurement submitted after a Cancel answers with.
    submit_to: str | None = None
    failed_run: dict[str, Any] | None = None
    result_paths: tuple[Path, ...] | None = None
    reviewed: list[str] = field(default_factory=list)
    measurement_revision: bool = False
    window_evidence: dict[str, Any] = field(default_factory=dict)
    retained_count: int = 0
    current_measurement: dict[str, Any] | None = None
    operation_runs: SimpleNamespace = field(
        default_factory=lambda: SimpleNamespace(background=False)
    )
    gui_thread: int = field(default_factory=get_ident)

    def derived_writes_allowed(self) -> bool:
        assert self.gui_thread != get_ident()
        return self.writable

    def invoke(self, operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
        assert self.gui_thread != get_ident()
        self.calls.append((operation, arguments))
        if operation == "library.tempo_key.batch.plan":
            return {
                "total": 2,
                "potential_count": 2,
                "current_measurement": self.current_measurement,
            }
        if operation == "library.tempo_key.batch.results":
            offset = arguments["offset"]
            result_paths = (
                self.result_paths[offset : offset + arguments["limit"]]
                if self.result_paths is not None
                else (self.source,)
            )
            return {
                "run_id": RUN_ID,
                "offset": arguments["offset"],
                "total": len(self.result_paths) if self.result_paths is not None else 101,
                "suggestion_count": len(self.result_paths) if self.result_paths is not None else 1,
                "retained_count": self.retained_count,
                "items": [
                    {
                        "path": str(path),
                        "status": "measured",
                        "bpm": 127.9,
                        "initial_key": "F# minor",
                        **self.window_evidence,
                        "tag_comparison": {
                            "current": {},
                            "proposed": {"bpm": 128, "initial_key": "F#m"},
                            **(
                                {"measurement_revision": {"pcm_sha256": [SHA256]}}
                                if self.measurement_revision
                                else {"source_identity": {"sha256_hex": SHA256}}
                            ),
                        },
                    }
                    for path in result_paths
                ],
            }
        if operation == "library.tempo_key.batch.preview":
            self.reviewed = arguments["paths"]
            return {
                "confirmation_id": PREVIEW_ID,
                "total": len(self.reviewed),
                "ready_count": len(self.reviewed),
                "items": [
                    {
                        "path": path,
                        "status": "ready",
                        "current": {},
                        "proposed": {"bpm": 128, "initial_key": "F#m"},
                    }
                    for path in self.reviewed
                ],
            }
        if operation == "library.tempo_key.preview":
            if self.allow_preview is not None:
                assert self.allow_preview.wait(timeout=5)
            if not self.ready:
                return {"status": "no_changes", "measurement_status": "unavailable"}
            return {
                "status": "ready",
                "path": str(self.source),
                "backup_path": str(self.source.with_name("Original.mp3")),
                "current": {"bpm": ["90"]},
                "proposed": {"bpm": 128, "initial_key": "F#m"},
                "confirmation_id": PREVIEW_ID,
                "expires_at": "2100-01-01T00:00:00+00:00",
            }
        if operation == "library.tempo_key.execute":
            assert self.allow_apply.wait(timeout=5)
            return {
                "status": "written",
                "path": str(self.source),
                "operation_id": OPERATION_ID,
                "written": {"bpm": 128, "initial_key": "F#m"},
            }
        if operation == "review.undo":
            return {"operation_id": "e" * 32}
        raise AssertionError(operation)

    def submit_operation_run(
        self, operation: str, arguments: dict[str, Any], *, transport: str
    ) -> dict[str, Any]:
        assert self.gui_thread != get_ident()
        assert transport == "desktop"
        assert self.operation_runs.background
        self.calls.append((operation, arguments))
        if operation == "library.tempo_key.batch.execute":
            assert arguments == {"confirmation_id": PREVIEW_ID}
            items = [
                {
                    "path": path,
                    "status": "written",
                    "operation_id": f"{index + 1:032x}",
                    "written": {"bpm": 128, "initial_key": "F#m"},
                }
                for index, path in enumerate(self.reviewed)
            ]
            return {
                **_run("completed", None),
                "result": {"written_count": len(items), "left_out_count": 0, "items": items},
            }
        if self.submit_to is not None:
            self.state = self.submit_to
        return _run(self.state, self.stop_reason)

    def list_operation_runs(self, *, operation: str, limit: int) -> dict[str, Any]:
        assert self.gui_thread != get_ident()
        self.calls.append((operation, {"limit": limit}))
        return {"runs": [_run(self.state, self.stop_reason)]}

    def get_operation_run(self, run_id: str) -> dict[str, Any]:
        assert self.gui_thread != get_ident()
        assert run_id == RUN_ID
        if self.state == "failed" and self.failed_run is not None:
            return self.failed_run
        return _run(self.state, self.stop_reason)

    def pause_operation_run(self, run_id: str) -> dict[str, Any]:
        assert self.gui_thread != get_ident()
        self.calls.append(("pause", {"run_id": run_id}))
        self.state = "paused"
        self.stop_reason = "paused"
        return _run(self.state, self.stop_reason)

    def cancel_operation_run(self, run_id: str) -> dict[str, Any]:
        assert self.gui_thread != get_ident()
        assert self.state in {"running", "paused", "interrupted"}
        self.calls.append(("cancel", {"run_id": run_id}))
        self.state = "cancelled"
        self.stop_reason = "cancelled"
        return _run(self.state, self.stop_reason)

    def resume_operation_run(self, run_id: str) -> dict[str, Any]:
        assert self.gui_thread != get_ident()
        self.calls.append(("continue", {"run_id": run_id}))
        self.state = self.continue_to
        self.stop_reason = None
        return _run(self.state, self.stop_reason)


@pytest.fixture
def page_and_service(qtbot, tmp_path: Path):
    service = _Service(tmp_path / "Synthetic track.mp3")
    specs: list[WriteConfirmationSpec] = []
    choice = [False]

    def confirm(_page: TempoKeyPage, spec: WriteConfirmationSpec) -> bool:
        specs.append(spec)
        return choice[0]

    page = TempoKeyPage(lambda: cast(AutomationService, service), confirm=confirm)
    qtbot.addWidget(page)
    page.open_selection((service.source,), UserSettings())
    page.show()
    return page, service, specs, choice


def _open_results(qtbot, page: TempoKeyPage) -> None:
    page.count_button.click()
    qtbot.waitUntil(page.measure_button.isVisible)
    assert page.steps.current == 0
    page.measure_button.click()
    qtbot.waitUntil(lambda: page.measure_button.text() == "Review results")
    page.measure_button.click()
    qtbot.waitUntil(page.preview_button.isVisible)
    assert page.steps.current == 1


def test_library_shortcut_counts_its_scope_without_measuring(qtbot, page_and_service) -> None:
    page, service, _, _ = page_and_service
    page.open_selection((service.source,), UserSettings(), audit_on_open=True)

    qtbot.waitUntil(page.measure_button.isVisible)
    assert page.steps.current == 0
    assert service.calls == [
        ("library.tempo_key.batch.plan", {"scope": {"paths": [str(service.source)]}}),
    ]


def test_count_tracks_shows_the_last_saved_vote_without_a_run(qtbot, page_and_service):
    page, service, _, _ = page_and_service
    service.current_measurement = {
        "bpm": 125.0,
        "initial_key": "A minor",
        "windows_read": 3,
        "bpm_agreements": 2,
        "key_agreements": 3,
    }
    page.count_button.click()
    qtbot.waitUntil(page.measure_button.isVisible)
    assert "Last measurement found 125 BPM (2 of 3) and A minor (3 of 3)." in page.status.text()


def test_checking_two_tracks_uses_one_preview_and_one_confirmed_write(
    qtbot, page_and_service
) -> None:
    page, service, specs, choice = page_and_service
    service.result_paths = (service.source, service.source.with_name("Second.mp3"))
    _open_results(qtbot, page)

    page.check_page_button.click()
    assert page.preview_button.text() == "Preview 2 checked tracks"
    page.preview_button.click()
    qtbot.waitUntil(page.apply_button.isEnabled)
    assert page.steps.current == 2
    assert page.batch_preview_table.model().rowCount() == 4
    assert service.calls[-1] == (
        "library.tempo_key.batch.preview",
        {"run_id": RUN_ID, "paths": list(map(str, service.result_paths))},
    )

    choice[0] = True
    page.apply_button.click()
    qtbot.waitUntil(page.undo_button.isEnabled)
    assert len(specs) == 1
    assert "2 tracks" in specs[0].summary
    assert service.calls[-1] == ("library.tempo_key.batch.execute", {"confirmation_id": PREVIEW_ID})
    assert page.batch_results.model().rowCount() == 2
    assert "2 written" in page.status.text()
    page.batch_results.selectRow(1)
    page.undo_button.click()
    qtbot.waitUntil(lambda: "Restored the original" in page.status.text())
    assert service.calls[-1] == ("review.undo", {"operation_id": f"{2:032x}"})


def test_pilot_confirms_only_fifty_and_the_remainder_needs_its_own_preview(
    qtbot, page_and_service
) -> None:
    page, service, specs, choice = page_and_service
    service.result_paths = tuple(
        service.source.with_name(f"Checked track {index:04d}.mp3") for index in range(1_105)
    )
    _open_results(qtbot, page)
    for offset in range(0, len(service.result_paths), 100):
        qtbot.waitUntil(lambda expected=offset: page._offset == expected)
        page.check_page_button.click()
        if offset + 100 < len(service.result_paths):
            page.results_pager.findChild(QToolButton, "pageControlsNext").click()

    assert page.pilot_first.isVisible() and page.pilot_first.isChecked()
    assert page.preview_button.text() == "Preview 50 pilot tracks"
    page.preview_button.click()
    qtbot.waitUntil(page.apply_button.isEnabled)
    assert service.reviewed == [str(path) for path in service.result_paths[:50]]
    assert "1,055 tracks are outside this preview" in page.status.text()
    choice[0] = True
    page.apply_button.click()
    qtbot.waitUntil(page.review_remaining_button.isEnabled)
    assert "remaining 1,055 tracks need a separate preview" in specs[0].summary
    assert "50 written" in page.status.text()
    assert (
        len([name for name, _ in service.calls if name == "library.tempo_key.batch.execute"]) == 1
    )

    page.review_remaining_button.click()
    assert not page.pilot_first.isVisible()
    assert page.preview_button.text() == "Preview 1,055 checked tracks"
    page.preview_button.click()
    qtbot.waitUntil(page.apply_button.isEnabled)
    assert service.reviewed == [str(path) for path in service.result_paths[50:]]
    assert len(specs) == 1


def test_results_display_agreeing_windows_and_lower_tempo_confidence(qtbot, page_and_service):
    page, service, _, _ = page_and_service
    service.window_evidence = {
        "windows_read": 3,
        "bpm_agreements": 1,
        "key_agreements": 2,
        "bpm_confidence": "lower",
    }
    service.retained_count = 2
    _open_results(qtbot, page)

    assert page.results.item(0, 1).text() == "127.9 (1 of 3)"
    assert page.results.item(0, 2).text() == "F# minor (2 of 3)"
    assert "Lower tempo confidence" in page.results.item(0, 3).text()
    assert "unconfirmed" in page.status.text() and "2 tracks" in page.status.text()


def test_retained_key_and_decoder_note_mark_the_row_and_explain_the_estimate(
    qtbot, page_and_service
):
    page, service, _, _ = page_and_service
    service.window_evidence = {
        "initial_key": None,
        "retained_initial_key": "Am",
        "decoder_note": "The decoder skipped a faulty spot.",
    }
    _open_results(qtbot, page)
    assert page.results.item(0, 2).text() == "Am (unconfirmed)"
    assert "couldn't confirm" in page.results.item(0, 2).toolTip()
    assert "decoder skipped a faulty spot" in page.results.item(0, 3).text()


def test_preview_a_single_revision_bound_result_uses_the_saved_run(qtbot, page_and_service) -> None:
    page, service, _, _ = page_and_service
    service.measurement_revision = True
    _open_results(qtbot, page)

    page.results.selectRow(0)
    assert page.preview_button.isEnabled()
    page.preview_button.click()
    qtbot.waitUntil(page.apply_button.isEnabled)
    assert service.calls[-1] == (
        "library.tempo_key.batch.preview",
        {"run_id": RUN_ID, "paths": [str(service.source)]},
    )


def test_preview_comes_from_the_exact_row_and_writes_only_after_confirmation(
    qtbot, page_and_service
) -> None:
    page, service, specs, choice = page_and_service
    _open_results(qtbot, page)
    assert not page.preview_button.isEnabled()
    page.results.selectRow(0)
    page.preview_button.click()
    qtbot.waitUntil(page.apply_button.isEnabled)
    assert service.calls[-1] == (
        "library.tempo_key.preview",
        {"path": str(service.source), "expected_sha256": SHA256},
    )
    assert page.changes.item(0, 1).text() == "90"
    assert page.changes.item(0, 2).text() == "128"

    page.apply_button.click()
    assert service.calls[-1][0] == "library.tempo_key.preview"
    assert [row.field for row in specs[-1].rows] == ["BPM", "Initial key"]
    choice[0] = True
    page.apply_button.click()
    try:
        qtbot.waitUntil(lambda: page.writing)
        assert not page.back_button.isEnabled()
    finally:
        service.allow_apply.set()
    qtbot.waitUntil(page.undo_button.isEnabled)
    assert service.calls[-1] == (
        "library.tempo_key.execute",
        {"path": str(service.source), "confirmation_id": PREVIEW_ID},
    )
    page.undo_button.click()
    qtbot.waitUntil(lambda: "Restored the original" in page.status.text())
    assert service.calls[-1] == ("review.undo", {"operation_id": OPERATION_ID})
    assert not page.undo_button.isEnabled()


def test_different_selection_discards_an_in_flight_preview(qtbot, page_and_service) -> None:
    page, service, _, _ = page_and_service
    _open_results(qtbot, page)
    service.allow_preview = Event()
    page.results.selectRow(0)
    page.preview_button.click()
    other = service.source.with_name("Another synthetic track.mp3")
    try:
        qtbot.waitUntil(lambda: service.calls[-1][0] == "library.tempo_key.preview")
        page.open_selection((other,), UserSettings())
        assert page.steps.current == 0
    finally:
        service.allow_preview.set()
    qtbot.waitUntil(page.count_button.isEnabled)
    assert page.steps.current == 0
    assert not page.apply_button.isEnabled()
    page.count_button.click()
    qtbot.waitUntil(page.measure_button.isVisible)
    assert service.calls[-1] == (
        "library.tempo_key.batch.plan",
        {"scope": {"paths": [str(other)]}},
    )


def test_new_selection_does_not_hide_a_confirmed_write_receipt(qtbot, page_and_service) -> None:
    page, service, _, choice = page_and_service
    _open_results(qtbot, page)
    page.results.selectRow(0)
    page.preview_button.click()
    qtbot.waitUntil(page.apply_button.isEnabled)
    choice[0] = True
    page.apply_button.click()
    try:
        qtbot.waitUntil(lambda: page.writing)
        page.open_selection(
            (service.source.with_name("Another synthetic track.mp3"),), UserSettings()
        )
        assert page.steps.current == 3
        assert "confirmed write is finishing" in page.status.text()
    finally:
        service.allow_apply.set()
    qtbot.waitUntil(page.undo_button.isEnabled)
    assert page.steps.current == 4
    assert str(service.source) in page.receipt_text.text()
    assert service.calls[-1] == (
        "library.tempo_key.execute",
        {"path": str(service.source), "confirmation_id": PREVIEW_ID},
    )


def test_confirming_a_superseded_preview_does_not_write(qtbot, page_and_service) -> None:
    page, service, _, _ = page_and_service
    _open_results(qtbot, page)
    page.results.selectRow(0)
    page.preview_button.click()
    qtbot.waitUntil(page.apply_button.isEnabled)

    def supersede(_page: TempoKeyPage, _spec: WriteConfirmationSpec) -> bool:
        page.open_selection(
            (service.source.with_name("Another synthetic track.mp3"),), UserSettings()
        )
        return True

    page._confirm = supersede
    try:
        page.apply_button.click()
        assert page.steps.current == 0
        assert not page.writing
        assert service.calls[-1][0] == "library.tempo_key.preview"
    finally:
        service.allow_apply.set()


def test_album_scope_pause_continue_and_cancel(qtbot, page_and_service) -> None:
    page, service, _, _ = page_and_service
    service.state = "running"
    page.scope_kind.setCurrentIndex(page.scope_kind.findData("album"))
    page.album.setText(" Synthetic album ")
    page.album_artist.setText(" Synthetic artist ")
    page.count_button.click()
    qtbot.waitUntil(page.measure_button.isVisible)
    expected = {"scope": {"album": "Synthetic album", "album_artist": "Synthetic artist"}}
    assert service.calls[-1] == ("library.tempo_key.batch.plan", expected)
    page.measure_button.click()
    qtbot.waitUntil(page.pause_button.isEnabled)
    assert service.calls[-1] == ("library.tempo_key.batch.measure", expected)
    assert page.progress.value() == 40
    assert "less than a minute left" in page.status.text()
    assert page.job.active() and "40%" in page.job.line()
    # 0.8.61: Pause, Continue and Cancel (no Stop).
    assert [button.text() for button in (page.pause_button, page.continue_button)] == [
        "Pause",
        "Continue",
    ]
    assert page.cancel_button.text() == "Cancel…"
    assert not hasattr(page, "stop_button")
    assert page.job.pause()
    qtbot.waitUntil(page.continue_button.isEnabled)
    assert page.cancel_button.isEnabled()
    assert page.status.text() == "Paused."
    service.continue_to = "running"
    page.continue_button.click()
    qtbot.waitUntil(page.pause_button.isEnabled)
    # Cancel asks first; "Keep it" sends nothing.
    with answer_with(cancel=False) as asked:
        page.cancel_button.click()
    assert len(asked) == 1 and "is discarded" in asked[0].text
    assert service.calls[-1] == ("continue", {"run_id": RUN_ID})
    with answer_with(cancel=True):
        page.cancel_button.click()
    qtbot.waitUntil(lambda: page.status.text().startswith("Cancelled."))
    assert not page.continue_button.isEnabled()
    commands = ("pause", "continue", "cancel")
    assert service.calls[-3:] == [(name, {"run_id": RUN_ID}) for name in commands]
    # The next Start begins fresh.
    service.state = "completed"
    qtbot.waitUntil(page.measure_button.isEnabled)
    page.measure_button.click()
    qtbot.waitUntil(lambda: page.measure_button.text() == "Review results")
    assert service.calls[-1] == ("library.tempo_key.batch.measure", expected)


@pytest.mark.parametrize("choice", ["continue", "start_over"])
def test_start_on_a_paused_measurement_asks_continue_or_start_over(
    qtbot, page_and_service, choice: str
) -> None:
    page, service, _, _ = page_and_service
    service.state = "running"
    page.scope_kind.setCurrentIndex(page.scope_kind.findData("album"))
    page.album.setText("Synthetic album")
    page.count_button.click()
    qtbot.waitUntil(page.measure_button.isVisible)
    page.measure_button.click()
    qtbot.waitUntil(page.pause_button.isEnabled)
    page.pause_button.click()
    qtbot.waitUntil(page.continue_button.isEnabled)
    assert page.measure_button.isEnabled()
    service.continue_to = "completed"
    service.submit_to = "completed"
    with answer_with(start=choice) as asked:  # type: ignore[arg-type]
        page.measure_button.click()
    assert len(asked) == 1 and asked[0].continue_label.startswith("Continue from")
    qtbot.waitUntil(lambda: page.measure_button.text() == "Review results")
    if choice == "continue":
        assert service.calls[-1] == ("continue", {"run_id": RUN_ID})
    else:
        assert service.calls[-2] == ("cancel", {"run_id": RUN_ID})
        assert service.calls[-1][0] == "library.tempo_key.batch.measure"


@pytest.mark.parametrize("choice", ["continue", "start_over"])
def test_start_on_a_failed_measurement_offers_the_saved_scope(
    qtbot, page_and_service, choice: str
) -> None:
    page, service, _, _ = page_and_service
    service.continue_to = "completed"
    service.submit_to = "completed"
    run = _run("failed", None)
    run["controls"]["resume"] = True
    run["arguments"] = {"scope": {"library": True}}
    run["error"] = {"message": "Reconnect the library folder, then Continue."}
    service.state = "failed"
    service.failed_run = run
    page.latest_button.click()
    qtbot.waitUntil(page.measure_button.isVisible)
    assert page.measure_button.isEnabled()
    with answer_with(start=choice) as asked:  # type: ignore[arg-type]
        page.measure_button.click()
    assert len(asked) == 1
    qtbot.waitUntil(lambda: page.measure_button.text() == "Review results")
    assert not any(action == "cancel" for action, _ in service.calls)
    if choice == "continue":
        assert service.calls[-1] == ("continue", {"run_id": RUN_ID})
    else:
        assert service.calls[-1] == ("library.tempo_key.batch.measure", run["arguments"])


def test_a_new_page_can_open_an_interrupted_measurement(qtbot, page_and_service) -> None:
    page, service, _, _ = page_and_service
    service.state = "interrupted"
    page.latest_button.click()
    qtbot.waitUntil(page.continue_button.isEnabled)
    assert page.steps.current == 0
    page.continue_button.click()
    qtbot.waitUntil(lambda: page.measure_button.text() == "Review results")


def test_a_paused_scope_can_be_left_and_found_again(qtbot, page_and_service) -> None:
    page, service, _, _ = page_and_service
    service.state = "paused"
    service.stop_reason = "stopped"
    page.latest_button.click()
    qtbot.waitUntil(page.continue_button.isEnabled)
    page.back_button.click()
    assert page.steps.current == 0
    assert page.count_button.isEnabled()
    page.latest_button.click()
    qtbot.waitUntil(page.continue_button.isEnabled)
    # 0.8.61: a run paused by a Stop before 0.8.61 reads as paused.
    assert page.status.text() == "Paused."


def test_new_results_page_clears_selection_and_unavailable_preview_cannot_write(
    qtbot, page_and_service
) -> None:
    page, service, _, _ = page_and_service
    _open_results(qtbot, page)
    page.results.selectRow(0)
    page.results_pager.findChild(QToolButton, "pageControlsNext").click()
    qtbot.waitUntil(lambda: "Tracks 101" in page.status.text())
    assert not page.preview_button.isEnabled()
    assert service.calls[-1][1]["offset"] == 100
    service.writable = False
    page.results.selectRow(0)
    page.preview_button.click()
    qtbot.waitUntil(lambda: "writer must be ready" in page.status.text())
    assert not any(operation == "library.tempo_key.preview" for operation, _ in service.calls)
    service.writable = True
    service.ready = False
    page.preview_button.click()
    qtbot.waitUntil(page.apply_button.isVisible)
    assert page.steps.current == 2
    assert not page.apply_button.isEnabled()
    assert "unavailable" in page.status.text().lower()
    assert page.preview_button.minimumHeight() >= 24
    assert page.results.accessibleName() == "BPM and key results"


def test_tools_catalog_lists_the_bpm_and_key_workflow_with_audio_files() -> None:
    audio = next(group for group in TOOL_GROUPS if group.key == "audio")
    entry = next(entry for entry in audio.tools if entry.key == "tempo_key")
    assert entry.name == "BPM and key"
    assert entry.opens == "run"


def test_tools_opens_without_expanding_a_large_library_selection(
    qtbot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(factory, user_settings=UserSettings(), cache_dir=tmp_path / "cache")
    qtbot.addWidget(window)
    selection = window.library_actions_controller
    monkeypatch.setattr(selection, "inventory_selection_count", lambda: 300_000)

    def unexpected_selection() -> tuple[Path, ...]:
        pytest.fail("The GUI must not expand a larger selection than the operation accepts.")

    monkeypatch.setattr(selection, "selected_inventory_paths", unexpected_selection)
    window.navigation.setCurrentRow(Workspace.TOOLS)
    workspace = window.tools_workspace
    workspace.rows["tempo_key"].open_button.click()
    page = workspace.pages.currentWidget()
    assert isinstance(page, TempoKeyPage)
    assert page.selected_count.text() == "300,000 tracks selected in Library."
    page.count_button.click()
    assert "Select up to 10,000 tracks" in page.status.text()
    page.back_button.click()
    assert workspace.pages.currentWidget().objectName() == "toolsListPage"


def test_mood_help_and_preview_show_the_same_held_out_accuracy(
    qtbot, tmp_path, monkeypatch
) -> None:
    from beatneat.automation.mood_operations import mood_profile
    from beatneat.ui import tempo_key_page

    monkeypatch.setattr(tempo_key_page, "mood_addon_available", lambda: True)
    evidence = mood_profile().evidence()

    class MoodService(_Service):
        def invoke(self, operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
            assert self.gui_thread != get_ident()
            self.calls.append((operation, arguments))
            if operation == "library.mood.help":
                return evidence
            if operation == "library.mood.batch.plan":
                return {"total": 1, "potential_count": 1}
            if operation == "library.mood.batch.results":
                return {
                    "run_id": RUN_ID,
                    "offset": 0,
                    "total": 1,
                    "suggestion_count": 1,
                    "items": [
                        {
                            "path": str(self.source),
                            "status": "measured",
                            "mood": "Calm",
                            "tag_comparison": {
                                "proposed": {"mood": "Calm"},
                                "source_identity": {"sha256_hex": SHA256},
                            },
                        },
                    ],
                }
            if operation == "library.mood.preview":
                return {
                    "status": "ready",
                    "path": str(self.source),
                    "backup_path": str(self.source.with_name("Recovery.mp3")),
                    "current": {},
                    "proposed": {"mood": "Calm"},
                    "confirmation_id": PREVIEW_ID,
                    "evaluation": evidence,
                }
            raise AssertionError(operation)

    service = MoodService(tmp_path / "Synthetic mood.mp3")
    page = TempoKeyPage(lambda: cast(AutomationService, service), mood=True)
    qtbot.addWidget(page)
    page.open_selection([service.source], UserSettings())
    page.show()
    assert page.heading.text() == "Mood"
    assert page.help_button is not None
    page.help_button.click()
    qtbot.waitUntil(page.help_text.isVisible)
    message = "83% accurate on the 59 of 201 test tracks that received a mood suggestion."
    assert message in page.help_text.text()
    assert "83.1% (49 of 59 suggestions)" in page.help_text.text()
    assert "29.4% (59 of 201 excerpts)" in page.help_text.text()

    _open_results(qtbot, page)
    assert page.results.columnCount() == 3
    assert page.results.item(0, 1).text() == "Calm"
    page.results.selectRow(0)
    page.preview_button.click()
    qtbot.waitUntil(page.apply_button.isEnabled)
    assert service.calls[-1] == (
        "library.mood.preview",
        {"path": str(service.source), "expected_sha256": SHA256},
    )
    assert page.evaluation.isVisible()
    assert message in page.evaluation.text()
    assert "83.1% (49 of 59 suggestions)" in page.evaluation.text()
    assert page.changes.item(0, 1).text() == "Empty"


def test_mood_tool_and_settings_explain_the_missing_addon(qtbot, monkeypatch) -> None:
    from beatneat.audio.mood_signal import ADDON_REQUIRED
    from beatneat.ui import mood_settings, tempo_key_page

    monkeypatch.setattr(tempo_key_page, "mood_addon_available", lambda: False)
    monkeypatch.setattr(mood_settings, "mood_addon_available", lambda: False)
    page = TempoKeyPage(lambda: pytest.fail("No service is needed here"), mood=True)
    qtbot.addWidget(page)
    assert page.status.text() == ADDON_REQUIRED
    assert not page.count_button.isEnabled()
    settings = mood_settings.MoodSettingsGroup(UserSettings())
    qtbot.addWidget(settings.low_confidence)
    qtbot.addWidget(settings.folder)
    assert settings.folder.placeholderText() == ADDON_REQUIRED
    assert not settings.folder.isEnabled()
    assert not settings.low_confidence.isChecked()


@pytest.mark.parametrize("mood", [False, True])
def test_measurement_result_page_size_survives_reopening(qtbot, tmp_path: Path, mood: bool) -> None:
    from beatneat.db.engine import create_database, create_session_factory

    factory = create_session_factory(create_database(tmp_path / "local.sqlite3"))
    reads: list[dict[str, Any]] = []

    class Results:
        def invoke(self, operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
            assert operation.endswith(".batch.results")
            reads.append(arguments)
            return {"items": [], "offset": arguments["offset"], "total": 151, "suggestion_count": 0}

    def build() -> TempoKeyPage:
        page = TempoKeyPage(Results, mood=mood, session_factory=factory)
        qtbot.addWidget(page)
        page.show()
        page._run = {"run_id": "test-run"}
        page._load_results(0)
        return page

    page = build()
    qtbot.waitUntil(lambda: page.results_pager.isEnabled() and reads[-1]["limit"] == 100)
    picker = page.results_pager.findChild(QComboBox)
    picker.setCurrentIndex(picker.findData(25))
    qtbot.waitUntil(lambda: page.results_pager.isEnabled() and reads[-1]["limit"] == 25)
    page.results_pager.findChild(QToolButton, "pageControlsLast").click()
    qtbot.waitUntil(lambda: page.results_pager.isEnabled() and reads[-1]["offset"] == 150)
    page.close()
    reopened = build()
    qtbot.waitUntil(lambda: reopened.results_pager.isEnabled())
    assert reads[-1]["limit"] == 25
    assert reads[-1]["offset"] == 0
