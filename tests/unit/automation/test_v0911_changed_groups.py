"""Outside edits leave independent confirmed songs and their Undo intact."""

from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0911_changed_plans import _edit

from beatneat.application.external_edits import collect_external_edits


@pytest.mark.parametrize(("count", "desktop"), [(2, False), (3, True)])
def test_plain_apply_keeps_exact_approvals_and_one_undo(
    tmp_path: Path, count: int, desktop: bool
) -> None:
    from tests.unit.automation.test_v0861_repair_on_apply import _second_track, _seeded

    from beatneat.automation.review_runs import ReviewRuns

    seed, service = _seeded(
        tmp_path,
        "outside",
        backup_strategy="full_file",
        path_update_mode="keep_current",
        external_edit_response="ask",
    )
    try:
        picks = [(seed.source_path, seed.candidate_id)]
        for index in range(1, count):
            picks.append(_second_track(service, seed, f"Song {index}.mp3", f"Title {index}"))
        rows = [{"path": str(path), "candidate_id": candidate} for path, candidate in picks]
        options: dict[str, Any] = {}
        if desktop:
            pages: list[dict[str, Any]] = []
            preview = ReviewRuns(service).preview(rows, _pages=pages)
            options["_prepared"] = preview["choice"], pages
        else:
            preview = service.preview_bulk_review_apply(rows)
        changed = picks[-1][0]
        original = changed.read_bytes()
        stamp = changed.stat()
        _edit(changed)
        before = {path: path.read_bytes() for path, _ in picks}
        with collect_external_edits() as edits:
            result = service.execute_bulk_review_apply(
                rows, confirmation_id=preview["confirmation_id"], synchronize_plex=False, **options
            )
        assert [edit.path for edit in edits] == [changed]
        assert result["written"] == count - 1 and result["refused_count"] == 1
        assert result["refused"][0]["external_edit"]["response"] == "ask"
        assert changed.read_bytes() == before[changed]
        assert all(path.read_bytes() != before[path] for path, _ in picks[:-1])
        # Putting the refused song back must not let it join a second execution.
        import os

        changed.write_bytes(original)
        os.utime(changed, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        with pytest.raises(ValueError):
            service.execute_bulk_review_apply(
                rows, confirmation_id=preview["confirmation_id"], synchronize_plex=False, **options
            )
        assert changed.read_bytes() == original
        changed.write_bytes(before[changed])
        service.undo_bulk_review_apply(result["operation_id"])
        assert {path: path.read_bytes() for path, _ in picks} == before
    finally:
        service.close()


def test_changed_song_cannot_authorize_a_different_backup_choice(tmp_path: Path) -> None:
    from tests.unit.automation.test_v0861_repair_on_apply import _second_track, _seeded

    seed, service = _seeded(
        tmp_path, "choice", backup_strategy="full_file", path_update_mode="keep_current"
    )
    try:
        other, candidate = _second_track(service, seed, "Song.mp3", "Title")
        rows = [
            {"path": str(seed.source_path), "candidate_id": seed.candidate_id},
            {"path": str(other), "candidate_id": candidate},
        ]
        preview = service.preview_bulk_review_apply(rows)
        _edit(other)
        before = (seed.source_path.read_bytes(), other.read_bytes())
        service.update_settings({"backup_strategy": "database_history"})
        with pytest.raises(ValueError):
            service.execute_bulk_review_apply(
                rows, confirmation_id=preview["confirmation_id"], synchronize_plex=False
            )
        assert before == (seed.source_path.read_bytes(), other.read_bytes())
    finally:
        service.close()


def test_full_auto_leaves_a_changed_song_out_of_preparation_and_undo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.naming_fixtures import named_library
    from tests.unit.automation.test_v0930_release_folders import researched
    from tests.unit.automation.test_v0950_full_auto_names import _prepare, _songs

    with named_library(tmp_path) as library:
        paths = _songs(library, "1999")[:3]
        for song in paths:
            researched(library, song, approve=False, duration=0.7)
        _prepare(library, monkeypatch)
        service = library.service
        service.update_settings(
            {"external_edit_response": "rescan", "path_update_mode": "keep_current"}
        )
        preview = service.preview_full_auto(paths)
        edited = _edit(paths[1])
        with collect_external_edits() as edits:
            result = service.execute_full_auto(paths, confirmation_id=preview["confirmation_id"])
        assert [edit.path for edit in edits] == [paths[1]]
        assert result["applied_count"] == 2
        assert result["song_results"]["left_out"] == 1
        refused = next(row for row in result["items"] if row["path"] == str(paths[1]))
        assert not refused["processed"] and refused["requires_attention"]
        assert refused["external_edit"]["differences"]["contents"] == "changed"
        assert paths[1].read_bytes() == edited
        later = _edit(paths[0])
        with collect_external_edits() as undo_edits:
            answer = service.undo_bulk_review_apply(result["operation_id"])
        assert answer["undone_count"] == 1 and answer["status"] == "partial"
        assert answer["left_out"][0]["external_edit"]["differences"]["contents"] == "changed"
        assert [edit.path for edit in undo_edits] == [paths[0]]
        assert paths[0].read_bytes() == later
        assert paths[1].read_bytes() == edited
