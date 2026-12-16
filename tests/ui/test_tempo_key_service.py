"""Drive desktop BPM and key analysis against a synthetic Library and the real service."""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path

import pytest

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio import quality_analysis, tempo_signal
from beatneat.audio.musical_tags import read_musical_tags
from beatneat.automation import tempo_key_batch
from beatneat.automation.service import AutomationService
from beatneat.config import UserSettings
from beatneat.ui.tempo_key_page import TempoKeyPage
from beatneat.ui.tool_run import STEP_AUDIT, STEP_REVIEW
from beatneat.ui.write_confirmation import WriteConfirmationSpec


def test_desktop_measures_previews_writes_and_undoes_a_synthetic_track(
    qtbot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-tempo-desktop")
    track = seeded.source_path
    original = track.read_bytes()
    estimate = tempo_signal.TempoKeyMeasurement(
        "measured", 108.7, "C minor", 12, (sha256(b"synthetic PCM").hexdigest(),)
    )

    def analyse(path: Path, **_options: object) -> tempo_signal.TempoKeyMeasurement:
        assert path == track
        return estimate

    monkeypatch.setattr(quality_analysis, "resolve_ffmpeg", lambda _path: "fixture-ffmpeg")
    monkeypatch.setattr(tempo_signal, "analyse_file", analyse)
    monkeypatch.setattr(tempo_key_batch, "resolve_ffmpeg", lambda _path: "fixture-ffmpeg")
    monkeypatch.setattr(tempo_key_batch, "analyse_file", analyse)
    confirmations: list[WriteConfirmationSpec] = []

    def confirm(_page: TempoKeyPage, spec: WriteConfirmationSpec) -> bool:
        confirmations.append(spec)
        return True

    service = AutomationService.open(seeded.app_paths)
    page = TempoKeyPage(lambda: service, confirm=confirm)
    qtbot.addWidget(page)
    page.open_selection((track,), UserSettings())
    page.show()
    try:
        page.count_button.click()
        qtbot.waitUntil(
            lambda: page.measure_button.isVisible() and page.measure_button.isEnabled(),
            timeout=15_000,
        )
        assert page.steps.current == STEP_AUDIT
        page.measure_button.click()
        qtbot.waitUntil(
            lambda: (
                page.measure_button.text() == "Review results" and page.measure_button.isEnabled()
            ),
            timeout=15_000,
        )
        page.measure_button.click()
        qtbot.waitUntil(page.preview_button.isVisible, timeout=15_000)
        assert page.steps.current == STEP_REVIEW
        assert page.results.rowCount() == 1
        assert page.results.item(0, 1).text() == "108.7"
        assert page.results.item(0, 2).text() == "C minor"
        assert track.read_bytes() == original

        page.results.selectRow(0)
        page.preview_button.click()
        qtbot.waitUntil(page.apply_button.isEnabled, timeout=15_000)
        backup = Path(page.backup.text())
        assert not backup.exists()
        assert track.read_bytes() == original
        with qtbot.waitSignal(page.wrote, timeout=15_000):
            page.apply_button.click()
        assert Path(confirmations[0].scope) == track
        assert [row.after for row in confirmations[0].rows] == ["109", "Cm"]
        assert backup.read_bytes() == original
        assert read_musical_tags(track) == {"bpm": ("109",), "initial_key": ("Cm",)}
        with qtbot.waitSignal(page.wrote, timeout=15_000):
            page.undo_button.click()
        assert track.read_bytes() == original
        assert "Restored the original" in page.status.text()
        assert len(confirmations) == 2
    finally:
        page.shutdown()
        service.close()
