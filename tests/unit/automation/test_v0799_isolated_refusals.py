"""0.7.99 (unreleased): a refusal before a file's write leaves that file out, and the user-data
restore writes the retained copies as the inventory spells them now.

Example (a ``library.duplicates.user_data.restore.execute`` run): two
retained copies were renamed case-only after their removal run ("Marmalade - Reflections Of My
Life.mp3" became "... Reflections of My Life.mp3", "MFSB - TSOP (The Sound Of Philadelphia).mp3"
became "... (The Sound of Philadelphia).mp3"). The restore planned with the removal journal's
spelling, the decision recorder stored the inventory's, binding the execution snapshot raised
"Execution snapshot requires the exact matching approved Review decision." and that one
``ValueError`` failed the whole run before anything was written. Synthetic files, a temporary
database and in-process fakes only.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from tests.unit.automation.test_v0745_plex_playlist_carry import Mapper
from tests.unit.automation.test_v0797b_plex_agent_mismatch import AUSSIE, OFFSHOOT, _service
from tests.unit.automation.test_v0798a_duplicate_user_data import _Library, make_library
from tests.unit.automation.test_v0798a_user_data_restore import _backup, _past_removal

import beatneat.automation.plex_agent_file_ids as file_ids_module
from beatneat.application.bulk_metadata_mutation import (
    BulkMetadataMutationError,
    BulkMetadataMutationExecutor,
)
from beatneat.application.metadata_mutation import capture_source_identity
from beatneat.audio.release_identity import read_musicbrainz_identifiers
from beatneat.audio.user_frames import read_user_frames
from beatneat.db.repositories import normalize_path


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Library]:
    yield from make_library(tmp_path, monkeypatch)


def test_a_refused_decision_leaves_one_file_out_and_the_others_are_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """3 files, the second one's decision refused at the decision/bind stage: 2 written, 1
    refused (``decision_refused``), the run completed partially instead of failing."""

    service, _plex = _service(
        tmp_path,
        files_id=AUSSIE,
        backup_directory=str(tmp_path / "backups"),
        backup_strategy="full_file",
        plex_agent_match_same_name_acts="rewrite_all",
    )
    music = tmp_path / "Music"
    try:
        service.add_root(music)
        service.scan(roots=[music])
        paths = sorted(music.rglob("*.mp3"))
        arguments: dict[str, Any] = {
            "paths": [str(path) for path in paths],
            "from_musicbrainz_ids": [AUSSIE],
            "to_musicbrainz_id": OFFSHOOT,
        }
        preview = service.invoke("plex.artists.agent_mismatch.file_ids.preview", arguments)
        assert preview["file_count"] == 3
        real = file_ids_module.record_release_ids_decision

        def refusing(session: Any, *, path: Path, **values: Any) -> Any:
            if path.name == "Sappho.mp3":
                raise ValueError(
                    "Execution snapshot requires the exact matching approved Review decision."
                )
            return real(session, path=path, **values)

        monkeypatch.setattr(file_ids_module, "record_release_ids_decision", refusing)
        result = service.invoke(
            "plex.artists.agent_mismatch.file_ids.execute",
            {**arguments, "confirmation_id": preview["confirmation_id"]},
        )
        after = {path.name: read_musicbrainz_identifiers(path) for path in paths}
    finally:
        service.close()

    assert result["status"] == "partial", result
    assert result["file_count"] == 2
    (refused,) = result["failed_files"]
    assert refused["reason"] == "decision_refused"
    assert refused["path"].endswith("Sappho.mp3")
    assert "exact matching approved Review decision" in refused["message"]
    assert refused["recovery_required"] is False
    assert result["recovery_required"] is False
    for name in ("Banyan Tree.mp3", "Corrina.mp3"):
        written = after[name]
        assert written is not None and written.album_artist_ids == (OFFSHOOT,)
    untouched = after["Sappho.mp3"]
    assert untouched is not None and untouched.album_artist_ids == (AUSSIE,)


def test_a_file_changed_since_the_preview_is_left_out_not_the_batch(tmp_path: Path) -> None:
    service, _plex = _service(
        tmp_path,
        files_id=AUSSIE,
        backup_directory=str(tmp_path / "backups"),
        backup_strategy="full_file",
        plex_agent_match_same_name_acts="rewrite_all",
    )
    music = tmp_path / "Music"
    try:
        service.add_root(music)
        service.scan(roots=[music])
        paths = sorted(music.rglob("*.mp3"))
        planned = service._plex_agent_file_ids()._plan(paths, [AUSSIE], OFFSHOOT)
        changed = next(plan for plan in planned["files"] if plan.path.name == "Corrina.mp3")
        os.utime(changed.path, ns=(changed.modified_time_ns, changed.modified_time_ns + 10**9))
        outcome = (
            service._plex_agent_file_ids()
            ._writer()
            .write_isolating(planned["files"], planned["backup_root"], planned["settings"], None)
        )
    finally:
        service.close()

    assert len(outcome.written["files"]) == 2
    (left_out,) = outcome.failed_files
    assert left_out["reason"] == "changed_since_preview"
    assert left_out["path"].endswith("Corrina.mp3")
    assert outcome.stop is None


def _replace_bytes_keep_stat(path: Path) -> bytes:
    status = path.stat()
    before = path.read_bytes()
    replacement = before[:-1] + bytes([before[-1] ^ 1])
    path.write_bytes(replacement)
    os.utime(path, ns=(status.st_atime_ns, status.st_mtime_ns))
    after = path.stat()
    assert (after.st_size, after.st_mtime_ns) == (status.st_size, status.st_mtime_ns)
    return replacement


@pytest.mark.parametrize(
    "case",
    [
        "same_size_and_time",
        "missing",
        "empty",
        "different_path",
        "different_size",
        "different_time",
    ],
)
def test_an_exact_reviewed_source_is_required_before_recording_a_decision(
    tmp_path: Path, case: str
) -> None:
    service, _plex = _service(
        tmp_path,
        files_id=AUSSIE,
        backup_directory=str(tmp_path / "backups"),
        backup_strategy="full_file",
        plex_agent_match_same_name_acts="rewrite_all",
    )
    music = tmp_path / "Music"
    try:
        service.add_root(music)
        service.scan(roots=[music])
        operations = service._plex_agent_file_ids()
        planned = operations._plan(sorted(music.rglob("*.mp3")), [AUSSIE], OFFSHOOT)
        files = planned["files"]
        reviewed = {normalize_path(plan.path): capture_source_identity(plan.path) for plan in files}
        path = files[1].path
        key = normalize_path(path)
        before = path.read_bytes()
        if case == "same_size_and_time":
            before = _replace_bytes_keep_stat(path)
            planned["settings"] = planned["settings"].model_copy(
                update={"external_edit_response": "rescan"}
            )
        elif case == "missing":
            del reviewed[key]
        elif case == "empty":
            reviewed.clear()
        elif case == "different_path":
            reviewed[key] = replace(reviewed[key], path=path.with_name(path.name.upper()))
        elif case == "different_size":
            reviewed[key] = replace(reviewed[key], size_bytes=reviewed[key].size_bytes + 1)
        else:
            reviewed[key] = replace(
                reviewed[key], modified_time_ns=reviewed[key].modified_time_ns + 1
            )

        writer = operations._writer()
        record_decision = writer._record_decision
        recorded: list[Path] = []

        def record(*args: Any) -> None:
            recorded.append(args[1].path)
            record_decision(*args)

        writer._record_decision = record
        outcome = writer.write_isolating(
            files,
            planned["backup_root"],
            planned["settings"],
            None,
            is_cancelled=(lambda: False) if case == "missing" else None,
            chunk_size=2,
            reviewed_sources=reviewed,
        )
        refused = [plan.path for plan in files if case == "empty" or plan.path == path]
        accepted = [plan.path for plan in files if plan.path not in refused]
        assert recorded == accepted
        assert [entry["source"] for entry in outcome.written["files"]] == list(map(str, accepted))
        assert [(entry["path"], entry["reason"]) for entry in outcome.failed_files] == [
            (str(source), "changed_since_preview") for source in refused
        ]
        assert path.read_bytes() == before
        if case == "same_size_and_time":
            report = outcome.failed_files[0]["external_edit"]
            assert report["requires_preview"] and report["differences"]["contents"] == "changed"
    finally:
        service.close()


def test_reviewed_sources_keep_the_same_bytes_check_on_a_compensated_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _plex = _service(
        tmp_path,
        files_id=AUSSIE,
        backup_directory=str(tmp_path / "backups"),
        backup_strategy="full_file",
        plex_agent_match_same_name_acts="rewrite_all",
    )
    music = tmp_path / "Music"
    try:
        service.add_root(music)
        service.scan(roots=[music])
        operations = service._plex_agent_file_ids()
        planned = operations._plan(sorted(music.rglob("*.mp3")), [AUSSIE], OFFSHOOT)
        failed, restored, changed = planned["files"]
        reviewed = {
            normalize_path(plan.path): capture_source_identity(plan.path)
            for plan in planned["files"]
        }
        replacement: bytes | None = None

        def fail_after_compensation(*_args: Any, **_kwargs: Any) -> Any:
            nonlocal replacement
            status = restored.path.stat()
            os.utime(restored.path, ns=(status.st_atime_ns, status.st_mtime_ns + 10**9))
            replacement = _replace_bytes_keep_stat(changed.path)
            raise BulkMetadataMutationError(
                "First file could not be written.",
                failed_member_index=0,
                compensated=True,
            )

        monkeypatch.setattr(BulkMetadataMutationExecutor, "apply", fail_after_compensation)
        outcome = operations._writer().write_isolating(
            planned["files"],
            planned["backup_root"],
            planned["settings"].model_copy(update={"external_edit_response": "ask"}),
            None,
            reviewed_sources=reviewed,
        )
        (written,) = outcome.written["files"]
        assert written["source"] == str(restored.path)
        assert [entry["path"] for entry in outcome.failed_files] == [
            str(failed.path),
            str(changed.path),
        ]
        assert outcome.failed_files[1]["reason"] == "source_changed"
        assert outcome.failed_files[1]["external_edit"] == {
            "response": "ask",
            "requires_preview": True,
        }
        assert replacement is not None and changed.path.read_bytes() == replacement
        assert outcome.stop is None
    finally:
        service.close()


@pytest.mark.skipif(os.name != "nt", reason="a case-only rename keeps one file on Windows only")
def test_the_restore_writes_a_retained_copy_renamed_case_only_after_its_removal(
    library: _Library, tmp_path: Path
) -> None:
    _past_removal(library)
    backup = _backup(library, tmp_path)
    # The retained copy is renamed case-only after the removal run (Windows keeps one file);
    # the removal journal still names "High Hopes.mp3", the inventory now "High hopes.mp3".
    renamed = library.kept.with_name("High hopes.mp3")
    library.kept.rename(renamed)
    # As the tool's own case-only rename projects it (a rescan keeps a row's spelling).
    with library.service.session_factory.begin() as session:
        session.execute(
            text("UPDATE inventory_records SET path = :path WHERE normalized_path = :key"),
            {"path": str(renamed), "key": normalize_path(renamed)},
        )
    library.plex.add_track("101", Mapper(library.music).to_plex(renamed))
    preview = library.service.invoke(
        "library.duplicates.user_data.restore.preview", {"backup_path": str(backup)}
    )

    result = library.service.invoke(
        "library.duplicates.user_data.restore.execute",
        {"backup_path": str(backup), "confirmation_id": preview["confirmation_id"]},
    )

    assert preview["target_count"] == 1
    (target,) = preview["targets"]
    assert target["target_path"] == str(renamed)
    assert result["status"] == "completed", result
    (item,) = result["items"]
    assert item["frames_written"] is True and item["state"] == "CARRIED"
    # Written in place under the inventory's spelling (no case-only rename back).
    assert sorted(path.name for path in renamed.parent.iterdir()) == ["High hopes.mp3"]
    frames = read_user_frames(renamed)
    assert frames is not None
    assert {frame.identity for frame in frames.frames} == {"id3:popm:no@email", "id3:pcnt"}
    assert library.plex.user["101"]["userRating"] == 8.0
