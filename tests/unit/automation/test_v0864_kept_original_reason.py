"""0.8.64: an original kept in recovery after a promotion collision says why, in its journal.

When the new file of a lossless repair, an MPEG Layer II conversion or a RIFF remux cannot take
the name (another file arrived there) and the original cannot go back either, the entry stays at
``ORIGINAL_RECOVERED`` for Undo. Until 0.8.64 nothing more was journaled at that point: the entry
kept the move's "The original is in managed recovery" and showed no reason. Now an
``ORIGINAL_RECOVERED`` event follows with the reason in plain words; the journal, the result and
Activity show it, and Undo still puts the original back once the name is free.

All paths and media are synthetic temporary fixtures.
"""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0797b_mp2_in_mp3 import _generated_mp2, needs_lame
from tests.unit.automation.test_v0797b_mp2_in_mp3 import _service as _mp2_service
from tests.unit.automation.test_v0861_repair_on_apply import _library_service
from tests.unit.automation.test_v0863_audit_false_positives import _aac_m4a
from tests.unit.automation.test_v0863_repair_transactions import (
    _deliver_late_arrival,
    _execute_mp4,
    _preview_mp4,
    _RenameReplaces,
    _stale_media_size,
    needs_ffmpeg,
)

from beatneat.application.activity_feed import read_activity
from beatneat.automation import audio_repair_operations as repair_ops

_LATE = b"synthetic file delivered while the library name was vacant"


def _kept_reason(message: str) -> None:
    """The reason's words: the name is taken, the original is kept, and Undo puts it back."""

    assert "could not take the name" in message, message
    assert "another file holds the name" in message, message
    assert "kept in managed recovery" in message, message
    assert "Undo puts it back once the name is free" in message, message


@needs_ffmpeg
def test_a_lossless_promotion_collision_journals_why_the_original_stays(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _aac_m4a(tmp_path / "Music" / "Song.m4a")
    original = _stale_media_size(source)
    with closing(_library_service(tmp_path)) as service:
        confirmation = _preview_mp4(service, source)
        with monkeypatch.context() as patch:
            patch.setattr(repair_ops, "os", _RenameReplaces())
            _deliver_late_arrival(patch, source, _LATE)
            kept = _execute_mp4(service, source, confirmation)
        assert kept["state"] == "ORIGINAL_RECOVERED"
        assert source.read_bytes() == _LATE

        journal = service.invoke("audio.lossless_repairs.journal", {})
        (entry,) = [item for item in journal["entries"] if item["id"] == kept["repair_id"]]
        # STARTED, STAGED, ORIGINAL_RECOVERED (the move), ORIGINAL_RECOVERED (the reason).
        assert entry["event_count"] == 4
        assert entry["state"] == "ORIGINAL_RECOVERED"
        _kept_reason(entry["message"])
        assert entry["outcome"]["recovery_path"] == kept["recovery_path"]
        assert entry["outcome"]["kept_in_recovery"] == "name_taken"
        assert kept["repair_id"] in journal["interrupted"]
        # The result says the same.
        assert kept["error"] == entry["message"]

        # Activity shows the reason and offers the Undo.
        (row,) = [
            item
            for item in read_activity(service.session_factory).entries
            if item.key == f"lossless_repair:{kept['repair_id']}"
        ]
        _kept_reason(row.detail)
        assert row.kind == "stopped"
        assert row.undo_operation == "audio.lossless_repairs.undo"
        assert row.undo_operation_id == kept["repair_id"]

        # Undo, once the name is free, still puts the original back from the new event.
        source.rename(source.with_name("arrival.m4a"))
        undone = service.undo_lossless_repairs(repair_ids=[kept["repair_id"]])
        assert undone["undone_count"] == 1
        assert source.read_bytes() == original


def _late_arrival_after_first(monkeypatch: pytest.MonkeyPatch, operations: type, act: Any) -> None:
    """Run ``act()`` once, right after the move's ``ORIGINAL_RECOVERED`` is journaled."""

    original_append = operations._append  # type: ignore[attr-defined]
    done: list[bool] = []

    def append_then_act(self, entry, kind, run, path, message, details=None):  # type: ignore[no-untyped-def]
        original_append(self, entry, kind, run, path, message, details)
        if kind == "ORIGINAL_RECOVERED" and not done:
            done.append(True)
            act()

    monkeypatch.setattr(operations, "_append", append_then_act)


@needs_lame
def test_an_mp2_promotion_collision_journals_why_the_original_stays(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.unit.automation.test_v0863_sibling_repair_transactions import (
        _convert,
        _mp2_undo,
    )

    from beatneat.automation import mp2_in_mp3_operations as mp2_ops

    song = _generated_mp2(tmp_path / "Music" / "Synthetic Layer II.mp3")
    original = song.read_bytes()
    service = _mp2_service(tmp_path, [song])
    try:
        with monkeypatch.context() as patch:
            _late_arrival_after_first(
                patch, mp2_ops.Mp2InMp3Operations, lambda: song.write_bytes(_LATE)
            )
            kept = _convert(service, song)
        assert kept["state"] == "ORIGINAL_RECOVERED"
        assert song.read_bytes() == _LATE
        journal = service.invoke("library.mp2_in_mp3.journal", {})
        (entry,) = [item for item in journal["entries"] if item["id"] == kept["conversion_id"]]
        assert entry["event_count"] == 4
        _kept_reason(entry["message"])
        assert kept["error"] == entry["message"]
        song.rename(song.with_name("arrival.mp3"))
        undone = _mp2_undo(service, kept["conversion_id"])
    finally:
        service.close()
    assert undone["state"] == "UNDONE", undone
    assert song.read_bytes() == original


def test_a_riff_promotion_collision_journals_why_the_original_stays(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.unit.audio import riff_fixtures as rf
    from tests.unit.automation.test_v0801_riff_wrapped_mp3 import (
        REAL_VERIFY,
        _production_file,
    )
    from tests.unit.automation.test_v0801_riff_wrapped_mp3 import _service as _riff_service

    from beatneat.audio import riff_mp3
    from beatneat.automation.riff_wrapped_mp3_operations import RiffWrappedMp3Operations

    def verified(_ffmpeg: Any, layout: Any, result: Any) -> dict[str, Any]:
        report = REAL_VERIFY(None, layout, result)
        report["checks"]["decodes_cleanly"] = True
        report["checks"]["decoded_duration_within_tolerance"] = True
        report["verified"] = all(report["checks"].values())
        return report

    monkeypatch.setattr(RiffWrappedMp3Operations, "_ffmpeg", lambda _self: "ffmpeg")
    monkeypatch.setattr(riff_mp3, "verify_remux", verified)
    song = _production_file(tmp_path / "Music", rf.synthetic_frames(60))
    original = song.read_bytes()
    _late_arrival_after_first(
        monkeypatch, RiffWrappedMp3Operations, lambda: song.write_bytes(_LATE)
    )
    service = _riff_service(tmp_path, [song])
    riff = RiffWrappedMp3Operations(service)
    try:
        preview = riff.preview([song])
        result = riff.execute([song], confirmation_id=preview["confirmation_id"])
        (kept,) = result["results"]
        assert kept["state"] == "ORIGINAL_RECOVERED", kept
        assert song.read_bytes() == _LATE
        journal = riff.journal()
        (entry,) = [item for item in journal["entries"] if item["id"] == kept["repair_id"]]
        assert entry["event_count"] == 4
        _kept_reason(entry["message"])
        assert kept["error"] == entry["message"]
        song.rename(song.with_name("arrival.mp3"))
        undone = riff.undo(repair_ids=[kept["repair_id"]])
    finally:
        service.close()
    (back,) = undone["results"]
    assert back["state"] == "UNDONE", back
    assert song.read_bytes() == original
