"""0.8.37 part RP in the desktop: the field write policy and Full decode check rows, Home's
full-decode line, the Full decode check window (Pause, Continue, Stop, the progress line and Replace
from backup) and Tools' entry.

Synthetic data and fake services only; no real library.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

from PySide6.QtWidgets import QComboBox, QSpinBox

from beatneat.application.decode_damage import HealthDecode
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.decode_verify_dialog import (
    DecodeVerifyPage,
    RunToken,
    result_text,
    summary_text,
)
from beatneat.ui.home_health import HomeHealthPanel
from beatneat.ui.main_window import MainWindow
from beatneat.ui.tool_catalog import TOOLS_BY_KEY
from beatneat.ui.tool_steps import PAGE_CHECK, PAGE_REVIEW, PAGE_SCOPE


def _window(qtbot: Any, tmp_path: Path) -> MainWindow:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(factory)
    qtbot.addWidget(window)
    return window


def test_the_rows_have_their_choices_and_round_trip(qtbot: Any, tmp_path: Path) -> None:
    window = _window(qtbot, tmp_path)
    try:
        for name in ("Title", "Artist", "Album", "Date", "Genre", "Composer", "Producer"):
            combo = window.findChild(QComboBox, f"fieldPolicy{name}ComboBox")
            assert combo is not None, name
            assert [combo.itemData(index) for index in range(combo.count())] == [
                "propose",
                "fill_if_empty",
                "strong_evidence_only",
                "never_change",
            ]
            assert combo.currentData() == "propose" and "Recommended" in combo.itemText(0)
        reviewer = window.findChild(QComboBox, "fieldPolicyReviewerValuesComboBox")
        sensitivity = window.findChild(QComboBox, "decodeVerifySensitivityComboBox")
        damaged = window.findChild(QComboBox, "decodeVerifyDamagedFilesComboBox")
        workers = window.findChild(QSpinBox, "decodeVerifyWorkersSpinBox")
        pause = window.findChild(QSpinBox, "decodeVerifySharePauseSpinBox")
        assert reviewer is not None and reviewer.currentData() == "exempt"
        assert sensitivity is not None and sensitivity.currentData() == "standard"
        assert damaged is not None and damaged.currentData() == "hold"
        assert workers is not None and workers.value() == 8
        assert pause is not None and pause.value() == 0
        date = window.findChild(QComboBox, "fieldPolicyDateComboBox")
        assert date is not None
        date.setCurrentIndex(date.findData("never_change"))
        sensitivity.setCurrentIndex(sensitivity.findData("strict"))
        values = window.settings_controls.field_policy_settings.values()
        assert values["field_policy_date"] == "never_change"
        assert window.settings_controls.decode_verify_settings.values() == {
            "decode_verify_sensitivity": "strict",
            "decode_verify_damaged_files": "hold",
            "decode_verify_workers": 8,
            "decode_verify_share_pause_ms": 0,
        }
    finally:
        window.close()


def test_home_shows_the_decode_line_only_when_something_failed(qtbot: Any) -> None:
    panel = HomeHealthPanel()
    qtbot.addWidget(panel)
    panel.show()
    facts = HealthDecode(damaged=9, undecodable=3, verified=1_000, in_scope=1_200)
    panel.set_decode_line(facts.line)
    assert panel.decode_line.isVisible()
    assert panel.decode_line.text() == (
        "12 files failed the full decode check (3 can't be decoded)"
    )
    opened: list[bool] = []
    panel.decode_verify_requested.connect(lambda: opened.append(True))
    panel.decode_button.click()
    assert opened == [True]
    panel.set_decode_line(HealthDecode(verified=10, in_scope=10).line)
    assert not panel.decode_line.isVisible()


def test_tools_lists_the_check_with_the_audio_tools() -> None:
    entry = TOOLS_BY_KEY["decode_verify"]
    assert entry.name == "Full decode check" and "Replace from backup" in entry.what
    assert entry.group == "audio" and entry.opens == "run"


def test_the_summary_and_result_words() -> None:
    assert summary_text(None).startswith("Reading")
    assert summary_text(
        {
            "verified_current": 120_345,
            "current_results": 120_348,
            "in_scope": 147_907,
            "damaged": 12,
            "undecodable": 3,
            "changed_since_verified": 4_210,
            "oldest_verified_at": "2026-10-01T10:00:00+00:00",
        }
    ) == (
        "Verified 120,345 of 147,907 files · 9 damaged · 3 can't be decoded · 4,210 changed since "
        "verified · oldest check 2026-10-01"
    )
    assert result_text(
        {
            "status": "stopped",
            "processed": 41,
            "stored": 40,
            "unavailable": 1,
            "by_status": {"damaged": 1, "unavailable": 1, "verified": 39},
            "selected": 90,
        }
    ).startswith(
        "Cancelled after 40 files; the results so far are kept and Check takes the rest. "
        "1 file could not be found (moved, deleted or its drive is offline). 1 damaged"
    )
    assert result_text({"status": "completed", "selected": 0}).startswith("Every file")


def test_the_token_holds_while_paused_and_stops() -> None:
    token = RunToken()
    assert token.cancelled() is False
    token.pause()
    answered: list[bool] = []
    waiter = threading.Thread(target=lambda: answered.append(token.cancelled()))
    waiter.start()
    time.sleep(0.3)
    assert answered == [] and token.paused
    token.resume()
    waiter.join(timeout=5)
    assert answered == [False]
    token.stop()
    assert token.cancelled() is True and not token.paused


class _Service:
    """A stand-in automation service for the Full decode check window."""

    def __init__(self) -> None:
        self.release = threading.Event()
        self.audits: list[dict[str, Any]] = []
        self.previews: list[list[Path]] = []

    def decode_findings(self, **_kwargs: Any) -> dict[str, Any]:
        return {
            "summary": {
                "verified_current": 2,
                "current_results": 2,
                "in_scope": 3,
                "damaged": 1,
                "never_verified": 1,
                "changed_since_verified": 0,
            },
            "items": [
                {
                    "path": "M:\\Music\\Artist\\Album\\01 Title.flac",
                    "status": "damaged",
                    "findings": [
                        {
                            "code": "md5_mismatch",
                            "severity": "damage",
                            "text": "the decoded FLAC audio does not match the MD5 signature",
                        }
                    ],
                    "verified_at": "2026-11-22T10:00:00+00:00",
                }
            ],
        }

    def audit_decodes(self, **kwargs: Any) -> dict[str, Any]:
        self.audits.append(kwargs)
        progress = kwargs["progress"]
        cancelled = kwargs["is_cancelled"]
        for done in range(0, 4):
            progress(done, 3, f"Verified {done} of 3")
            if cancelled():
                return {"status": "stopped", "stored": done, "selected": 3, "by_status": {}}
            self.release.wait(5)
        return {"status": "completed", "stored": 3, "selected": 3, "by_status": {}}

    def preview_backup_replacement(self, paths: list[Path], **_options: Any) -> dict[str, Any]:
        self.previews.append(list(paths))
        return {"items": [], "confirmation_id": None}


def test_the_window_runs_pauses_continues_and_offers_the_backup(
    qtbot: Any, tmp_path: Path, monkeypatch: Any
) -> None:
    service = _Service()
    window = _window(qtbot, tmp_path)
    monkeypatch.setattr(window, "_create_ui_automation_service", lambda: service)
    # The synthetic FLAC has no repair that can replace the missing sound.
    monkeypatch.setattr(
        window.integrity_recheck(), "fitting_repairs", lambda paths: {str(p): () for p in paths}
    )
    dialog = DecodeVerifyPage(window)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.table.rowCount() == 1, timeout=5_000)
    assert dialog.coverage.text() == "Verified 2 of 3 files · 1 never checked"
    # The summary does not know what the run selects (changed files, files checked again).
    assert dialog.start_button.text() == "Check"
    assert "sound differs" in dialog.table.item(0, 2).text()
    # Replace from backup needs a preview, confirmation and Undo.
    assert TOOLS_BY_KEY["decode_verify"].writes
    assert dialog.steps.names == ("Scope", "Check", "Review", "Apply", "Done")
    assert dialog.steps.current == PAGE_SCOPE
    assert dialog.start()
    assert dialog.steps.current == PAGE_CHECK
    line = dialog.run_line.progress_label
    qtbot.waitUntil(lambda: "%" in line.text(), timeout=5_000)
    dialog.pause_button.click()
    assert dialog.continue_button.isVisible() and not dialog.pause_button.isVisible()
    assert line.text().startswith("Paused")
    assert dialog.steps.current == PAGE_CHECK
    dialog.continue_button.click()
    service.release.set()
    qtbot.waitUntil(lambda: not dialog.running, timeout=10_000)
    assert service.audits[0]["mode"] == "missing" and service.audits[0]["since"] is None
    assert dialog.outcome.message_label.text().startswith("Verified 3 files")
    assert dialog.steps.current == PAGE_REVIEW
    dialog.table.selectRow(0)
    assert dialog.replace_button.isEnabled()
    dialog.replace_from_backup()
    qtbot.waitUntil(lambda: bool(service.previews), timeout=5_000)
    assert service.previews[0] == [Path("M:\\Music\\Artist\\Album\\01 Title.flac")]
    dialog.shutdown()
    window.close()


def test_review_checks_and_disables_the_fields_a_policy_keeps(qtbot: Any, tmp_path: Path) -> None:
    from dataclasses import replace
    from datetime import UTC, datetime

    from beatneat.domain.identification import CandidateRecord, ReviewQueueItem

    window = _window(qtbot, tmp_path)
    try:
        window._user_settings = window._user_settings.model_copy(
            update={"field_policy_genre": "never_change", "field_policy_date": "never_change"}
        )
        item = ReviewQueueItem(
            inventory_record_id=1,
            path="M:/Music/Artist/Album/01 Title.mp3",
            current_title="Title",
            current_artist="Artist",
            current_album="Greatest Hits",
            current_album_artist="Artist",
            current_track_number=1,
            current_track_total=10,
            current_disc_number=None,
            current_disc_total=None,
            top_candidate_id="c1",
            proposed_title="Title",
            proposed_artist="Artist",
            proposed_album="Greatest Hits",
            confidence_score=0.97,
            candidate_count=1,
            review_state="required",
            provider="musicbrainz-deep-research",
            reason="",
            current_date="1989",
            current_genre="Soft Rock",
        )
        candidate = CandidateRecord(
            id="c1",
            inventory_record_id=1,
            provider="musicbrainz-deep-research",
            provider_recording_id=None,
            provider_release_id=None,
            title="Title",
            artist="Artist",
            album="Greatest Hits",
            release_group_id=None,
            release_date="1976",
            original_release_date="1976",
            edition=None,
            source_url=None,
            confidence_score=0.97,
            recording_confidence_score=0.97,
            release_confidence_score=0.49,
            rank=1,
            status="proposed",
            query_summary="",
            retrieved_at=datetime.now(UTC),
            genre="Rock",
        )
        kept = window.review_fields_controller.apply_field_policy_locks(item, candidate)
        assert set(kept) == {"date", "genre"}
        page = window.review_page
        assert page.lock_genre_field_checkbox.isChecked()
        assert not page.lock_genre_field_checkbox.isEnabled()
        assert "kept by your field policy" in page.lock_genre_field_checkbox.toolTip()
        window.review_fields_controller.set_field_locks_enabled(True)
        assert not page.lock_genre_field_checkbox.isEnabled()  # a kept field stays kept
        assert page.lock_title_field_checkbox.isEnabled()
        # Another album with the date kept: the album's Keep current says why it is needed.
        moved = replace(candidate, album="Chicago X")
        window.review_fields_controller.apply_field_policy_locks(item, moved)
        assert "half-written album" in page.lock_album_field_checkbox.toolTip()
        window.review_fields_controller.reset_field_locks(enabled=True)
        assert page.lock_genre_field_checkbox.isEnabled()
        assert not page.lock_genre_field_checkbox.isChecked()
    finally:
        window.close()


def test_the_unreadable_list_names_the_files_the_decode_could_not_read() -> None:
    from beatneat.ui.unreadable_files_dialog import UnreadableFilesDialog

    text = UnreadableFilesDialog._summary({"count": 0, "decode_failures": {"count": 2}})
    assert text == (
        "No fingerprint failures listed. · 2 more files can't be decoded "
        "(Tools > Full decode check lists them)"
    )
