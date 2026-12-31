"""Joined Review recording checks stay English until their desktop renderers run."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel
from pytestqt.qtbot import QtBot

from beatneat.application.apply_failure_text import changed_song_names, stale_confirmation_message
from beatneat.application.write_readiness import (
    WriteRefusal,
    WriteRefusedError,
    recording_refusal_summary,
)
from beatneat.db.filename_evidence import UNREADABLE
from beatneat.domain.pipeline import PROPOSAL_CHECK_PENDING, PROPOSAL_CHECK_REASONS
from beatneat.messages import display_number, load_catalog, using_catalog
from beatneat.ui.cover_only_run import refusal_words
from beatneat.ui.full_auto_panel import FullAutoDecisionPanel
from beatneat.ui.inventory_table_model import InventoryTableModel
from beatneat.ui.review_album_dialog import ReviewAlbumDialog
from beatneat.ui.review_apply_controller import ReviewApplyController, _RecordingBlocked
from beatneat.ui.reviewer_decisions import ReviewerDecisionPanel
from beatneat.ui.server_review_apply import ServerReviewApply

_DRAFTS = ("de", "fr", "es", "pseudo")
_FILE = "Review {name} & 水.mp3"
_REJECTED = "A reviewer rejected the release this track was approved for. Choose again in Review."
_MISSING = (
    "The file changed. The fingerprint tool (fpcalc) is missing. Set it up in "
    "Settings > Identification and research > Fingerprints, then preview again."
)


@pytest.mark.parametrize("language", _DRAFTS)
def test_library_tooltips_translate_stored_reason_only_at_display(
    qtbot: QtBot, language: str
) -> None:
    model = InventoryTableModel(Mock(), first_read_batched=True)
    row = SimpleNamespace(path=Path(_FILE), unresolved_reason="")
    model._rows = [row]
    index = model.index(0, 6)
    for reason in (*PROPOSAL_CHECK_REASONS, _REJECTED):
        row.unresolved_reason = reason
        with using_catalog(load_catalog(language)):
            text = model.data(index, Qt.ItemDataRole.ToolTipRole)
            assert text and text != reason
            assert "Listen to it" not in text and "Its length is unchanged" not in text
        assert row.unresolved_reason == reason
        assert model.data(index, Qt.ItemDataRole.ToolTipRole) == reason
    row.unresolved_reason = "Provider: " + _REJECTED
    with using_catalog(load_catalog(language)):
        assert model.data(index, Qt.ItemDataRole.ToolTipRole) == row.unresolved_reason


@pytest.mark.parametrize("language", _DRAFTS)
def test_full_auto_completion_uses_the_event_counts_without_changing_the_event(
    qtbot: QtBot, language: str
) -> None:
    panel = FullAutoDecisionPanel()
    qtbot.addWidget(panel)
    for kind, done, source in (
        ("recording_check_started", 0, "Checking recordings before Full Auto · 0 of 12,345."),
        ("recording_check_progress", 6172, "Checked recordings · 6,172 of 12,345 (50%)."),
    ):
        event = {"event": kind, "completed": done, "total": 12345, "message": source}
        with using_catalog(load_catalog(language)):
            panel.apply_event(event)
            shown = panel.summary_label.text()
            assert shown != source and display_number(12345) in shown
            assert display_number(done) in shown
            assert (
                " ".join(shown.split())
                == panel.activity_feed.item(panel.activity_feed.count() - 1).text()
            )
            assert event["message"] == source
            if done:
                assert "50" in shown and "%" in shown
            panel.apply_event({**event, "message": "Unknown diagnostic: " + source})
            assert panel.summary_label.text() == "Unknown diagnostic: " + source
        panel.apply_event(event)
        assert panel.summary_label.text() == source


@pytest.mark.parametrize("language", _DRAFTS)
def test_album_and_reviewer_refusals_keep_the_path_and_the_source(
    qtbot: QtBot, language: str
) -> None:
    status = QLabel()
    qtbot.addWidget(status)
    panel = SimpleNamespace(status=status, refresh=Mock(), decisions_changed=Mock())
    with using_catalog(load_catalog(language)):
        reason = "The file changed since the last scan. Scan it, then check again."
        shown = refusal_words(ValueError(f"{_FILE}: {reason}"))
        assert _FILE in shown and reason not in shown
        for reason in (
            "The song moved. Review it again.",
            "The proposal changed. Review the song again.",
            "Review the song again.",
        ):
            reply = {"results": [{"path": _FILE, "error": reason}]}
            status.clear()
            ReviewerDecisionPanel._on_succeeded(panel, "record", reply)
            assert reason not in status.text() and _FILE in status.text()
            assert reply["results"][0]["error"] == reason
        for reason in (
            "The file changed. Preview the album again.",
            "The confirmed album members changed. Preview the album again.",
            "The file changed or is in use. Preview the album again.",
        ):
            ReviewAlbumDialog._set_status(panel, reason)
            assert status.text() and reason not in status.text()
        ReviewAlbumDialog._set_status(panel, "Provider diagnostic: " + reason)
        assert status.text() == "Provider diagnostic: " + reason


@pytest.mark.parametrize("language", _DRAFTS)
def test_local_blocked_uses_draft_for_status_but_english_for_activity(
    qtbot: QtBot, language: str
) -> None:
    label = QLabel()
    qtbot.addWidget(label)
    window = Mock()
    window.review_page.review_action_status = label
    controller = Mock(
        _window=window, _file_workflow_operation_id="check", _file_mutation_action="apply"
    )
    refusal = WriteRefusedError(Path(_FILE), WriteRefusal("source_changed", _MISSING))
    message = f"Nothing was written. {refusal}"
    block = _RecordingBlocked("check", controller._recheck_cancel, message)
    with using_catalog(load_catalog(language)):
        ReviewApplyController._on_file_mutation_finished(controller, block)
    assert label.text() == label.toolTip()
    assert _FILE in label.text()
    if language != "pseudo":  # The stress catalog expands fixed words, including tool names.
        assert "fpcalc" in label.text()
    assert "Nothing was written" not in label.text() and "write was refused" not in label.text()
    assert _MISSING not in label.text()
    controller._record_apply_activity.assert_called_once_with(
        bulk=False, event_type="BLOCKED", message=message
    )
    assert refusal.document()["message"] == f"{_FILE}: {_MISSING}"


@pytest.mark.parametrize("language", _DRAFTS)
def test_joint_bulk_refusal_keeps_every_filename_and_unknown_diagnostic(language: str) -> None:
    from beatneat.ui.join_status import display_status, left_out

    changed = changed_song_names((_FILE, "b.mp3", "c.mp3"))
    stale = stale_confirmation_message((changed,), ("tags.mp3",), ("lost.mp3",), advice=_MISSING)
    refusal = WriteRefusal("source_changed", _MISSING).document(Path(_FILE))
    summary = recording_refusal_summary(
        [{"reason": "other", "message": "Opaque → {x}"}, refusal, refusal]
    )
    assert summary is not None
    one = f"Only one approved file is left after 3 left out ({summary}); apply it on its own."
    local = (
        "Bulk Apply needs at least two approved files that are still exactly as approved. "
        + summary
    )
    multiple = f"Nothing was written. {changed} changed since the preview. Preview again."
    for source in (stale, one, local, multiple):
        assert display_status(source) == source
        with using_catalog(load_catalog(language)):
            text = display_status(source)
            assert _FILE in text and _MISSING not in text
            assert "Nothing was written" not in text and "changed since" not in text
            assert "Check 1 more" not in text and "and 2 more" not in text
            if source in (one, local):
                assert "Opaque → {x}" in text
                assert "approved" not in text
            if source == stale:
                assert "tags.mp3" in text and "lost.mp3" in text
                if language != "pseudo":
                    assert "fpcalc" in text
    assert left_out(_FILE, refusal["message"]) == f"Left out: {_FILE}: {_MISSING}"
    with using_catalog(load_catalog(language)):
        for reason in (refusal["message"], _MISSING):
            line = left_out(_FILE, reason)
            assert line.count(_FILE) == 1 and _MISSING not in line and "Left out" not in line
        for unknown in ("provider: " + _MISSING + " ???", _FILE, "Preview again. More?"):
            assert display_status(unknown) == unknown
            assert unknown in left_out("x.mp3", unknown)


@pytest.mark.parametrize("language", _DRAFTS)
def test_server_status_and_cue_keep_provider_values(qtbot: QtBot, language: str) -> None:
    from beatneat.ui.join_status import display_cue

    status = QLabel()
    qtbot.addWidget(status)
    window = Mock(status_label=status)
    detail = f"{_FILE}: {PROPOSAL_CHECK_PENDING}"
    with using_catalog(load_catalog(language)):
        ServerReviewApply._status(SimpleNamespace(_window=window), detail)
        assert _FILE in status.text() and PROPOSAL_CHECK_PENDING not in status.text()
        for source in ("filename", "current tags"):
            cue = (
                f'Parsed {source} without the genre as artist "A & B" '
                'and title "without the genre".'
            )
            shown = display_cue("deep_research_cue", cue)
            assert shown.count("without the genre") == 1 and "A & B" in shown
            assert display_cue("provider", cue) == cue
            assert display_cue("deep_research_cue", "Unknown " + cue) == "Unknown " + cue
    assert display_cue("deep_research_cue", cue) == cue


@pytest.mark.parametrize("language", _DRAFTS)
def test_unreadable_rename_history_keeps_the_english_record(language: str) -> None:
    from beatneat.ui.join_status import display_status

    with using_catalog(load_catalog(language)):
        shown = display_status(UNREADABLE)
        assert shown != UNREADABLE
        if language != "pseudo":
            assert "BeatNeat" in shown
        assert display_status("External: " + UNREADABLE) == "External: " + UNREADABLE
    assert display_status(UNREADABLE) == UNREADABLE


@pytest.mark.parametrize("language", _DRAFTS)
def test_only_known_confirmation_tails_are_accepted_and_kept_intact(language: str) -> None:
    from beatneat.application.companion_files import COMPANION_PATH_HOLD
    from beatneat.ui.join_status import display_status

    stale = stale_confirmation_message((_FILE,), advice=_MISSING)
    cover = " A saved cover it listed may have changed."
    hold = f" Other {_FILE} {COMPANION_PATH_HOLD}."
    with using_catalog(load_catalog(language)):
        for source, tail in (
            (stale, hold),
            (stale_confirmation_message((), what="Apply"), cover),
            (stale_confirmation_message((), ("tag.mp3",)), hold + cover),
        ):
            text = display_status(source + tail)
            assert text == display_status(source) + tail
            assert "Nothing was written" not in text
        for unknown in (
            "Remote v2.1: " + _MISSING,
            "An external diagnostic changed since the preview. Preview again.",
            stale + " Unknown report.",
            stale + hold + " Incomplete",
            "Unknown. Check 3 more before applying.",
        ):
            assert display_status(unknown) == unknown
