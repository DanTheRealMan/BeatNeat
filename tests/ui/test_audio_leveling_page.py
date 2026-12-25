"""The desktop leveling wizard keeps measurement and exact writes separate."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtCore import Qt

from beatneat.ui.audio_leveling_page import (
    AudioLevelingPage,
    _confirmation_rows,
    _preview_row,
    _receipt_row,
)
from beatneat.ui.job_choices import answer_with
from beatneat.ui.write_confirmation import WriteConfirmationSpec

MEASURE_ID = "a" * 32
APPLY_ID = "b" * 32
CONFIRMATION = "c" * 64
OPERATION_ID = "d" * 32


def test_lossy_destination_and_warning_show_in_preview_and_confirmation(tmp_path: Path) -> None:
    item = {
        "source": str(tmp_path / "Synthetic.wma"),
        "target": str(tmp_path / "Synthetic.m4a"),
        "status": "ready",
        "applied_gain_db": -2.0,
        "warning": "This lossy re-encode loses audio quality.",
    }
    preview = _preview_row(item)
    assert "Synthetic.m4a" in preview[-1]
    assert "loses audio quality" in preview[-1]
    rows = _confirmation_rows([item])
    labels = {row.field: row.after for row in rows}
    assert labels["Destination"] == str(tmp_path / "Synthetic.m4a")
    assert "loses audio quality" in labels["Quality warning"]


def test_preview_and_result_rows_name_each_files_gain_method(tmp_path: Path) -> None:
    gained = {
        "source": str(tmp_path / "Lossless.m4a"),
        "status": "ready",
        "gain_method": "aac_frame_gain",
        "applied_gain_db": -3.0103,
    }
    tagged = {
        "source": str(tmp_path / "High efficiency.m4a"),
        "status": "ready",
        "gain_method": "tags",
        "reason": "Tags only: HE-AAC (spectral band replication) can't take lossless gain.",
    }
    assert _preview_row(gained)[-1] == "Ready · Lossless AAC gain"
    assert _preview_row(tagged)[-1] == f"Ready · {tagged['reason']}"
    receipt = {"scope": gained["source"], "state": "COMMITTED", "message": "Done."}
    assert _receipt_row({**receipt, "gain_method": "aac_frame_gain"})[-1] == (
        "Lossless AAC gain · Done."
    )
    assert _receipt_row({**receipt, "gain_method": "tags"})[-1] == "Done."


def _run(run_id: str, status: str, **fields: Any) -> dict[str, Any]:
    return {"run_id": run_id, "status": status, "progress": {"percent": 100}, **fields}


@dataclass
class _Service:
    source: Path
    writable: bool = True
    preview_ready: bool = True
    confirmation_id: str = CONFIRMATION
    calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    operation_runs: SimpleNamespace = field(
        default_factory=lambda: SimpleNamespace(background=False)
    )
    measurement: dict[str, Any] = field(default_factory=lambda: _run(MEASURE_ID, "completed"))

    def derived_writes_allowed(self) -> bool:
        return self.writable

    def invoke(self, operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((operation, arguments))
        match operation:
            case "library.leveling.plan":
                return {
                    "total": 2,
                    "potential_count": 2,
                    "notice": (
                        "Lossless gain changes MP3 and AAC-LC audio in 1.5 dB steps."
                        if arguments["request"]["method"] == "mp3"
                        else None
                    ),
                }
            case "library.leveling.preview":
                return {
                    "total": 2,
                    "ready_count": int(self.preview_ready),
                    "confirmation_id": self.confirmation_id,
                    "items": [
                        {
                            "source": str(self.source),
                            "status": "ready" if self.preview_ready else "blocked",
                            "track_gain_db": 2.1,
                            "album_gain_db": 1.5,
                            "true_peak_dbtp": -1.0,
                        },
                        {
                            "source": str(self.source.with_name("Two.mp3")),
                            "status": "blocked",
                            "reason": "This audio file could not be measured.",
                        },
                    ],
                }
            case "library.leveling.undo":
                return {"state": "UNDONE", "message": "Restored the original file."}
        raise AssertionError(operation)

    def submit_operation_run(
        self, operation: str, arguments: dict[str, Any], *, transport: str
    ) -> dict[str, Any]:
        assert transport == "desktop"
        assert self.operation_runs.background
        self.calls.append((operation, arguments))
        if operation == "library.leveling.measure":
            return self.measurement
        assert operation == "library.leveling.execute"
        return _run(
            APPLY_ID,
            "completed",
            result={
                "items": [
                    {
                        "scope": str(self.source),
                        "state": "COMMITTED",
                        "message": "Verified.",
                        "operation_id": OPERATION_ID,
                    }
                ]
            },
        )

    def get_operation_run(self, run_id: str) -> dict[str, Any]:
        assert run_id == MEASURE_ID
        return self.measurement

    def pause_operation_run(self, run_id: str) -> dict[str, Any]:
        self.calls.append(("pause", {"run_id": run_id}))
        self.measurement = _run(run_id, "paused")
        return self.measurement

    def cancel_operation_run(self, run_id: str) -> dict[str, Any]:
        self.calls.append(("cancel", {"run_id": run_id}))
        self.measurement = _run(run_id, "cancelled")
        return self.measurement

    def resume_operation_run(self, run_id: str) -> dict[str, Any]:
        self.calls.append(("continue", {"run_id": run_id}))
        self.measurement = _run(run_id, "completed")
        return self.measurement


@pytest.fixture
def page_and_service(qtbot, tmp_path: Path):
    service = _Service(tmp_path / "One.mp3")
    confirmations: list[WriteConfirmationSpec] = []
    approved = [False]

    def confirm(_page: AudioLevelingPage, spec: WriteConfirmationSpec) -> bool:
        confirmations.append(spec)
        return approved[0]

    page = AudioLevelingPage(lambda: service, confirm=confirm)
    qtbot.addWidget(page)
    page.open_selection((service.source,), SimpleNamespace(default_library_location=""))
    page.show()
    yield page, service, confirmations, approved
    page.shutdown()


def _count(qtbot, page: AudioLevelingPage) -> None:
    assert page.steps.current == 0
    page.next_button.click()
    assert page.steps.current == 0
    assert page.next_button.text() == "Count tracks"
    page.next_button.click()
    qtbot.waitUntil(lambda: page.next_button.text() == "Measure tracks")


def _measure(qtbot, page: AudioLevelingPage) -> None:
    page.next_button.click()
    qtbot.waitUntil(lambda: page.next_button.text() == "Preview changes")
    assert page.steps.current == 1


def test_a_library_shortcut_counts_its_scope_without_measuring(qtbot, page_and_service) -> None:
    page, service, _, _ = page_and_service
    settings = SimpleNamespace(default_library_location="", audio_leveling_method="mp3")
    page.open_selection((service.source,), settings, audit_on_open=True, method="tags")

    qtbot.waitUntil(lambda: page.next_button.text() == "Measure tracks")
    assert page.steps.current == 0
    assert service.calls == [
        ("library.leveling.plan", {"request": expected_request(service.source)})
    ]


def test_back_during_the_library_count_can_reopen_with_a_new_selection(
    qtbot, page_and_service, monkeypatch
) -> None:
    page, service, _, _ = page_and_service
    next_source = service.source.with_name("Other.mp3")
    invoke = service.invoke
    started, finish = Event(), Event()

    def plan(operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if arguments["request"]["scope"]["paths"] == [str(service.source)]:
            started.set()
            assert finish.wait(5)
        return invoke(operation, arguments)

    monkeypatch.setattr(service, "invoke", plan)
    settings = SimpleNamespace(default_library_location="")
    page.open_selection((service.source,), settings, audit_on_open=True)
    try:
        qtbot.waitUntil(started.is_set)
        with qtbot.waitSignal(page.back_requested, timeout=500):
            page.back_button.click()
        page.open_selection((next_source,), settings, audit_on_open=True)
    finally:
        finish.set()

    qtbot.waitUntil(lambda: page.next_button.text() == "Measure tracks")
    assert page._selected == (next_source,)
    assert service.calls == [
        ("library.leveling.plan", {"request": expected_request(service.source)}),
        ("library.leveling.plan", {"request": expected_request(next_source)}),
    ]


def test_leveling_measures_before_preview_and_uses_only_its_exact_confirmation(
    qtbot, page_and_service
) -> None:
    page, service, confirmations, approved = page_and_service
    _count(qtbot, page)
    _measure(qtbot, page)
    assert service.calls == [
        ("library.leveling.plan", {"request": expected_request(service.source)}),
        ("library.leveling.measure", {"request": expected_request(service.source)}),
    ]
    page.next_button.click()
    qtbot.waitUntil(page.write_button.isEnabled)
    assert page.steps.current == 2
    assert service.calls[-1] == (
        "library.leveling.preview",
        {"measurement_run_id": MEASURE_ID},
    )
    model = page.preview_table.model()
    assert model.rowCount() == 2
    row = [model.data(model.index(1, col), Qt.ItemDataRole.DisplayRole) for col in range(6)]
    assert any("could not be measured" in str(cell) for cell in row)

    page.write_button.click()
    assert confirmations[0].rows[0].track == service.source.name
    assert service.calls[-1][0] == "library.leveling.preview"
    approved[0] = True
    page.write_button.click()
    qtbot.waitUntil(page.undo_button.isEnabled)
    assert page.steps.current == 4
    assert page.progress.value() == 100
    assert service.calls[-1] == ("library.leveling.execute", {"confirmation_id": CONFIRMATION})
    page.undo_button.click()
    qtbot.waitUntil(lambda: "Restored the original" in page.status.text())
    assert confirmations[-1].scope == page.receipts.model().index(0, 0).data()  # which song
    assert service.calls[-1] == ("library.leveling.undo", {"operation_id": OPERATION_ID})
    assert not page.undo_button.isEnabled()
    results = page.receipts.model()
    assert results.data(results.index(0, 1), Qt.ItemDataRole.DisplayRole) == "Undone"


def test_levelling_scope_and_method_keep_lossy_reencoding_opt_in(qtbot, page_and_service) -> None:
    page, service, _, _ = page_and_service
    page.open_selection(
        (service.source,),
        SimpleNamespace(default_library_location="", audio_leveling_physical_both="tags_only"),
    )
    page.scope_kind.setCurrentIndex(page.scope_kind.findData("album"))
    page.album.setText("Sample album")
    page.album_artist.setText("Sample artist")
    page.next_button.click()
    page.mode.setCurrentIndex(page.mode.findData("both"))
    page.method.setCurrentIndex(page.method.findData("reencode"))
    assert page.mode.currentData() == "track"
    assert not page.mode.model().item(page.mode.findData("both")).isEnabled()
    assert page.allow_lossy_reencode.isVisible()
    assert not page.allow_lossy_reencode.isChecked()
    assert "quality" in page.allow_lossy_reencode.text().lower()
    page.allow_lossy_reencode.setChecked(True)
    page.target.setCurrentIndex(page.target.findData(-23))
    page.missing_only.setChecked(False)
    page.next_button.click()
    qtbot.waitUntil(lambda: page.next_button.text() == "Measure tracks")
    assert service.calls[-1] == (
        "library.leveling.plan",
        {
            "request": {
                "scope": {"album": "Sample album", "album_artist": "Sample artist"},
                "method": "reencode",
                "mode": "track",
                "target_lufs": -23,
                "missing_only": False,
                "allow_lossy_reencode": True,
            }
        },
    )


def test_physical_both_combines_album_gain_and_track_and_album_tags(
    qtbot, page_and_service
) -> None:
    page, service, _, _ = page_and_service
    page.next_button.click()
    page.method.setCurrentIndex(page.method.findData("mp3"))
    page.mode.setCurrentIndex(page.mode.findData("both"))
    assert page.mode.model().item(page.mode.findData("both")).isEnabled()
    assert "Apply album gain" in page.method_help.text()
    assert "track and album tags" in page.method_help.text()
    page.next_button.click()
    qtbot.waitUntil(lambda: page.next_button.text() == "Measure tracks")
    assert "Lossless gain changes MP3 and AAC-LC audio" in page.status.text()
    _measure(qtbot, page)
    request = {**expected_request(service.source), "method": "mp3", "mode": "both"}
    assert service.calls[-1] == ("library.leveling.measure", {"request": request})


def test_read_only_measurement_can_pause_continue_and_cancel(qtbot, page_and_service) -> None:
    page, service, _, _ = page_and_service
    service.writable = False
    service.measurement = _run(
        MEASURE_ID, "running", progress={"percent": 21, "eta_seconds": 120.0}
    )
    _count(qtbot, page)
    page.next_button.click()
    qtbot.waitUntil(page.pause_button.isEnabled)
    assert page.progress.value() == 21
    assert "min left" in page.status.text()
    assert page.job.active() and "21%" in page.job.line()
    assert not hasattr(page, "stop_button") and page.cancel_button.text() == "Cancel…"
    assert page.job.pause()
    qtbot.waitUntil(page.cancel_button.isEnabled)
    assert page.continue_button.isEnabled()
    page.continue_button.click()
    qtbot.waitUntil(lambda: page.next_button.text() == "Preview changes")
    assert [operation for operation, _ in service.calls[-2:]] == ["pause", "continue"]
    assert not page.write_button.isVisible()


def test_cancel_asks_first_and_the_next_measure_starts_fresh(qtbot, page_and_service) -> None:
    page, service, _, _ = page_and_service
    service.writable = False
    service.measurement = _run(MEASURE_ID, "running", progress={"percent": 21})
    _count(qtbot, page)
    page.next_button.click()
    qtbot.waitUntil(page.pause_button.isEnabled)
    with answer_with(cancel=True) as asked:
        page.cancel_button.click()
    assert len(asked) == 1 and "progress" in asked[0].text and "is discarded" in asked[0].text
    # A measurement writes nothing, so the question doesn't promise an Undo.
    assert "Undo" not in asked[0].detail
    qtbot.waitUntil(lambda: page.status.text() == "Cancelled")
    assert service.calls[-1] == ("cancel", {"run_id": MEASURE_ID})
    assert not page.continue_button.isEnabled()
    # A cancelled measurement can't continue: Measure starts it again from the beginning.
    service.measurement = _run(MEASURE_ID, "completed")
    qtbot.waitUntil(page.next_button.isEnabled)
    page.next_button.click()
    qtbot.waitUntil(lambda: page.next_button.text() == "Preview changes")
    assert service.calls[-1][0] == "library.leveling.measure"


@pytest.mark.parametrize("choice", ["continue", "start_over"])
def test_measure_on_a_paused_measurement_asks_continue_or_start_over(
    qtbot, page_and_service, choice: str
) -> None:
    page, service, _, _ = page_and_service
    service.writable = False
    service.measurement = _run(MEASURE_ID, "running", progress={"percent": 21})
    _count(qtbot, page)
    page.next_button.click()
    qtbot.waitUntil(page.pause_button.isEnabled)
    page.pause_button.click()
    qtbot.waitUntil(page.continue_button.isEnabled)
    assert page.next_button.isEnabled()
    measured = _run(MEASURE_ID, "completed")
    original_cancel = service.cancel_operation_run

    def cancel_then_complete(run_id: str) -> dict[str, Any]:
        document = original_cancel(run_id)
        service.measurement = measured
        return document

    service.cancel_operation_run = cancel_then_complete  # type: ignore[method-assign]
    with answer_with(start=choice) as asked:  # type: ignore[arg-type]
        page.next_button.click()
    assert len(asked) == 1 and asked[0].continue_label.startswith("Continue from")
    qtbot.waitUntil(lambda: page.next_button.text() == "Preview changes")
    if choice == "continue":
        assert service.calls[-1] == ("continue", {"run_id": MEASURE_ID})
    else:
        assert service.calls[-2] == ("cancel", {"run_id": MEASURE_ID})
        assert service.calls[-1][0] == "library.leveling.measure"


def test_blocked_preview_cannot_apply_even_with_an_id(qtbot, page_and_service) -> None:
    page, service, _, _ = page_and_service
    service.preview_ready = False
    _count(qtbot, page)
    _measure(qtbot, page)
    page.next_button.click()
    qtbot.waitUntil(page.write_button.isVisible)
    assert page.steps.current == 2
    assert not page.write_button.isEnabled()
    assert "0 ready out of 2" in page.status.text()


def test_back_from_preview_drops_its_confirmation(qtbot, page_and_service) -> None:
    page, service, _, approved = page_and_service
    _count(qtbot, page)
    _measure(qtbot, page)
    page.next_button.click()
    qtbot.waitUntil(page.write_button.isEnabled)
    page.back_button.click()
    assert page.steps.current == 1
    assert not page.write_button.isEnabled()

    service.confirmation_id = "e" * 64
    page.next_button.click()
    qtbot.waitUntil(page.write_button.isEnabled)
    approved[0] = True
    page.write_button.click()
    qtbot.waitUntil(page.undo_button.isEnabled)
    assert service.calls[-1] == (
        "library.leveling.execute",
        {"confirmation_id": service.confirmation_id},
    )


def expected_request(source: Path) -> dict[str, Any]:
    return {
        "scope": {"paths": [str(source)]},
        "method": "tags",
        "mode": "track",
        "target_lufs": -18,
        "missing_only": True,
        "allow_lossy_reencode": False,
    }


def test_back_from_measure_keeps_the_measurement_for_the_same_choices(
    qtbot, page_and_service
) -> None:
    """0.9.8: Back from the measurement to the method dropped the measurement; counting the
    same choices again had to measure again. It stays now; other choices measure again."""

    page, service, _, _ = page_and_service
    _count(qtbot, page)
    _measure(qtbot, page)
    page.back_button.click()
    assert page.next_button.text() == "Count tracks"
    page.next_button.click()
    qtbot.waitUntil(lambda: page.next_button.text() == "Preview changes")
    measured = [call for call in service.calls if call[0] == "library.leveling.measure"]
    assert len(measured) == 1, "the kept measurement is not measured again"

    page.back_button.click()
    page.mode.setCurrentIndex(page.mode.findData("album"))
    page.next_button.click()
    qtbot.waitUntil(lambda: page.next_button.text() == "Measure tracks")


def test_a_refused_write_asks_and_does_not_start(qtbot, tmp_path: Path) -> None:
    """0.9.8 (owner ruling): Measure and Write ask the window first; when it may not write
    (read-only: it asked whether to switch), nothing starts."""

    service = _Service(tmp_path / "One.mp3")
    asked: list[str] = []

    def blocked(action: str, _retry: object) -> bool:
        asked.append(action)
        return True

    page = AudioLevelingPage(lambda: service, write_blocked=blocked)
    qtbot.addWidget(page)
    page.open_selection((service.source,), SimpleNamespace(default_library_location=""))
    _count(qtbot, page)
    page.next_button.click()
    assert asked == ["level audio"]
    assert [call[0] for call in service.calls] == ["library.leveling.plan"]
    page._preview = {"confirmation_id": CONFIRMATION, "ready_count": 1}
    page._write()
    assert asked == ["level audio", "level audio"]
    assert all(call[0] != "library.leveling.execute" for call in service.calls)
    page.shutdown()
