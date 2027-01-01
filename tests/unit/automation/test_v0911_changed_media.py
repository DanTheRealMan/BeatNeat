"""Confirmed conversion and removal plans must never consume later edits."""

from contextlib import closing
from pathlib import Path

import pytest
from tests.unit.automation.test_v0910v_conversion_goes_on import UNDO, _convert, _tapes
from tests.unit.automation.test_v0911_changed_plans import _edit

from beatneat.application.external_edits import collect_external_edits
from beatneat.application.metadata_mutation import MetadataMutationError
from beatneat.automation.service import AutomationService


def test_undo_of_one_review_song_compares_the_committed_target(tmp_path: Path) -> None:
    from tests.unit.automation.test_v0861_repair_on_apply import _apply, _seeded

    seed, service = _seeded(
        tmp_path,
        "later",
        path_update_mode="keep_current",
        backup_strategy="full_file",
        external_edit_response="ask",
    )
    with closing(service):
        applied = _apply(service, seed.source_path, seed.candidate_id)
        edited = _edit(seed.source_path)
        with collect_external_edits() as edits, pytest.raises(MetadataMutationError):
            service.undo_review_apply(applied["operation_id"])
        assert seed.source_path.read_bytes() == edited
        assert [edit.path for edit in edits] == [seed.source_path]
        assert edits[0].compare()["differences"]["contents"] == "changed"


def test_undo_leaves_edited_conversion_and_compares_the_output(tmp_path: Path) -> None:
    tapes = _tapes(tmp_path, count=1)
    song = tapes.songs[0]
    with closing(AutomationService.open(tapes.paths)) as service:
        service.update_settings({"external_edit_response": "rescan"})
        item = _convert(service, tapes)["result"]["items"][0]
        converted = song.with_suffix(".flac")
        edited = _edit(converted)
        with collect_external_edits() as edits:
            result = service.invoke(UNDO, {"operation_id": item["id"]})
        assert converted.read_bytes() == edited
        assert not song.exists() and not result["complete"]
        assert result["state"] == "UNDO_FAILED"
        assert [edit.path for edit in edits] == [converted]
        assert result["external_edit"]["differences"]["contents"] == "changed"


def test_convert_reports_only_the_changed_source_and_can_undo_the_other(tmp_path: Path) -> None:
    tapes = _tapes(tmp_path, count=2)
    first, second = tapes.songs
    edited = _edit(first)
    with closing(AutomationService.open(tapes.paths)) as service:
        service.update_settings({"external_edit_response": "rescan"})
        failed, done = _convert(service, tapes)["result"]["items"]
        assert failed["state"] == "FAILED" and done["state"] == "COMMITTED"
        assert failed["reason"] == "source_changed"
        assert failed["external_edit"]["differences"]["contents"] == "changed"
        service.invoke(UNDO, {"operation_id": done["id"]})
        assert first.read_bytes() == edited and tapes.is_as_it_was(second)
