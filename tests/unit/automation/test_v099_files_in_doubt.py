"""0.9.9: what the services say of files that a write could not put back.

A batch puts the files it wrote back when one of them fails. When that does not work, those files
are changed: the result names them, and no text calls them untouched. Synthetic files only.
"""

from __future__ import annotations

from contextlib import closing, nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import text
from tests.unit.automation import test_tempo_key_batch as tempo
from tests.unit.automation import test_v0770_cover_only_writes as covers
from tests.unit.automation.test_v0748_artist_unify_isolation import (
    _add_acdc,
    _failing_writes,
    _journal,
    _library,
)
from tests.unit.automation.test_v0770_cover_only_writes import seeded
from tests.unit.automation.test_v0836lm_multi_value_genre_repair import _copy, library

from beatneat.application import artwork_mutation, metadata_mutation
from beatneat.application.artwork_mutation import ArtworkMutationError
from beatneat.application.metadata_mutation import MetadataMutationError, MetadataMutationExecutor
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation import album_details
from beatneat.automation.artist_name_operations import invalidate_artist_name_model_cache
from beatneat.automation.service import AutomationService, _CoverWriteFailed
from beatneat.db.genre_repair_repository import (
    genre_repair_open_writes_since,
    genre_repair_writes_since,
)
from beatneat.ui.artist_names_tool import ArtistNamesTool
from beatneat.ui.genre_repair_text import result_text
from beatneat.ui.tool_model import PreviewOutcome

__all__ = ["library", "seeded"]


@pytest.fixture(autouse=True)
def _fresh() -> None:
    invalidate_artist_name_model_cache()


def _no_way_back(monkeypatch: pytest.MonkeyPatch) -> None:
    def undo(self: object, *_args: object, **_kwargs: object) -> Any:
        raise MetadataMutationError("Undo restoration failed exact verification.")

    monkeypatch.setattr(MetadataMutationExecutor, "undo", undo)


def test_a_file_that_stays_written_is_named_and_not_called_untouched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, folder, _plex = _library(tmp_path)
    _add_acdc(service, folder, ("C1", "C2"))
    try:
        preview = service.preview_artist_name_unify(identity_ids=["k:acdc"])
        with _failing_writes(monkeypatch, {"C1"}):
            _no_way_back(monkeypatch)
            result = service.execute_artist_name_unify(
                confirmation_id=preview["confirmation_id"], identity_ids=["k:acdc"]
            )
        journal = _journal(service)
    finally:
        service.close()
    names = {Path(item["path"]): item["recovery_required"] for item in result["failed_files"]}
    refused = next(path for path in names if "C1" in path.name)
    # The first song was written before C1 failed, and it is the one that could not go back.
    assert names.pop(refused) is False
    assert list(names.values()) == [True]
    left = {Path(item["path"]) for item in result["not_written"]}
    assert left and not left & {refused, *names}
    assert result["recovery_required"] is True
    assert "requires transaction recovery" in journal[0]["message"]

    done = ArtistNamesTool().apply(
        SimpleNamespace(execute_artist_name_unify=lambda **_kwargs: result),
        PreviewOutcome(None, 3, "", context={"confirmation_id": "c"}),
        lambda *_: None,
    )
    assert done.problems[:2] == (
        "1 file may have changed and could not be put back. Look in Activity.",
        "1 file could not be written. Activity shows why.",
    )


def test_a_genre_repair_that_broke_off_says_so_in_its_result_and_in_the_journal(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded_track, service = library
    for name in ("A1", "A2", "A3"):
        _copy(service, seeded_track, name, ["Hard Rock/Rock Music"])
    began = datetime.now(UTC)
    plan = service.plan_genre_repair()
    preview = service.preview_genre_repair(plan_id=plan["plan_id"])
    apply, written = MetadataMutationExecutor.apply, []

    def third_fails(self: Any, *args: Any, **kwargs: Any) -> Any:
        if len(written) == 2:
            raise MetadataMutationError("The disk is full.")
        written.append(apply(self, *args, **kwargs))
        return written[-1]

    monkeypatch.setattr(MetadataMutationExecutor, "apply", third_fails)
    _no_way_back(monkeypatch)
    result = service.execute_genre_repair(
        confirmation_id=preview["confirmation_id"], synchronize_plex=False
    )
    changed = sum(item["recovery_required"] for item in result["failed_files"])
    assert result["recovery_required"] is True and changed == len(written) == 2
    said = result_text(result)
    assert f"{changed} files may have changed and could not be put back. Look in Activity." in said
    with service.session_factory() as session:
        # They are written, so the journal's count for the page has them.
        assert genre_repair_writes_since(session, began) == changed
        assert genre_repair_open_writes_since(session, began) == (0, 0)


def test_the_journal_tells_a_file_in_doubt_from_one_on_its_way(library: Any) -> None:
    seeded_track, service = library
    _copy(service, seeded_track, "A1", ["Hard Rock/Rock Music"])
    began = datetime.now(UTC)
    plan = service.plan_genre_repair()
    preview = service.preview_genre_repair(plan_id=plan["plan_id"])
    result = service.execute_genre_repair(
        confirmation_id=preview["confirmation_id"], synchronize_plex=False
    )
    operation = result["batches"][0]["file_operation_ids"][0]

    def ends_with(event: str) -> tuple[int, int]:
        with service.session_factory() as session:
            for name in session.scalars(
                text(
                    "SELECT name FROM sqlite_master WHERE type = 'trigger' "
                    "AND tbl_name = 'file_transaction_events'"
                )
            ).all():
                session.execute(text(f'DROP TRIGGER "{name}"'))
            session.execute(
                text(
                    "UPDATE file_transaction_events SET event_type = :event WHERE sequence = "
                    "(SELECT max(sequence) FROM file_transaction_events "
                    "WHERE operation_id = :operation)"
                ),
                {"event": event, "operation": operation},
            )
            found = genre_repair_open_writes_since(session, began)
            session.rollback()
            return found

    assert ends_with("COMMITTED") == ends_with("ROLLED_BACK") == (0, 0)
    assert ends_with("RECOVERY_REQUIRED") == (1, 0)
    assert ends_with("PROMOTION_INTENT") == (0, 1)


@pytest.mark.usefixtures("temporary_worker_limit")
def test_a_bpm_batch_marks_the_track_that_it_could_not_put_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded_track = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-bpm-doubt")
    song = tempo._candidate(seeded_track.source_path, "01 Synthetic.mp3")
    tempo._estimate_patches(monkeypatch)

    def full_disk(*_args: Any, **_kwargs: Any) -> Any:
        raise MetadataMutationError("The disk is full.")

    with closing(AutomationService.open(seeded_track.app_paths)) as service:
        service.scan(roots=[song.parent])
        service.update_settings({"worker_processes": 1})
        measured = service.invoke(
            "library.tempo_key.batch.measure", {"scope": {"paths": [str(song)]}}
        )
        preview = service.invoke(
            "library.tempo_key.batch.preview", {"run_id": measured["run_id"], "paths": [str(song)]}
        )
        monkeypatch.setattr(metadata_mutation, "stage_id3_copy", full_disk)
        monkeypatch.setattr(metadata_mutation, "_rollback_apply", lambda **_paths: False)
        run = service.invoke(
            "library.tempo_key.batch.execute", {"confirmation_id": preview["confirmation_id"]}
        )
    (item,) = run["result"]["items"]
    assert (item["status"], item["recovery_required"]) == ("blocked", True)


# Covers ---------------------------------------------------------------------------------------


def test_a_cover_write_names_the_file_it_could_not_put_back(
    seeded: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    track = seeded.values_track
    image = tmp_path / "reviewed.png"
    image.write_bytes(covers._png("navy", size=400))
    service = AutomationService.open(seeded.app_paths)
    try:
        preview = service.preview_cover_only(track, image_path=str(image))
        plans = [{"path": str(track), "confirmation_id": preview["confirmation_id"]}]
        same = artwork_mutation._same_content

        def nobody_can_tell(one: Any, other: Any) -> bool:
            new_cover = covers._cover(track) == image.read_bytes()
            return False if new_cover else same(one, other)

        monkeypatch.setattr(artwork_mutation, "_same_content", nobody_can_tell)
        run = service.execute_cover_only_batch(plans, synchronize_plex=False)
        for _ in range(20):
            run = service.get_operation_run(run["run_id"], wait_seconds=0.5)
            if run["status"] == "completed":
                break
        problems = run["result"]["problems"]
    finally:
        service.close()
    assert problems[0] == (
        f"{track.name} may have changed and could not be put back. Look in Activity."
    )


def test_an_error_of_the_cover_writer_says_whether_the_file_is_in_doubt() -> None:
    assert ArtworkMutationError("Stopped.").recovery_required is False
    assert ArtworkMutationError("Stopped.", recovery_required=True).recovery_required is True


@dataclass
class _Plan:
    paths: list[Path]
    backup_retained: bool = False


def test_a_copied_cover_gives_the_reason_of_the_file_in_doubt(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The songs of each format are written on their own: a plain refusal of the second one must
    not hide that a file of the first one may be changed."""

    songs = [tmp_path / "01 Cinder.mp3", tmp_path / "02 Harbor.flac"]
    for song in songs:
        song.write_bytes(b"synthetic")

    def execute(plan: _Plan, **_options: Any) -> dict[str, Any]:
        if plan.paths == [songs[0]]:
            raise _CoverWriteFailed("01 Cinder.mp3 could not be put back.", [str(songs[0])])
        raise ValueError("02 Harbor.flac is in use.")

    records = {number: SimpleNamespace(path=song) for number, song in enumerate(songs)}
    monkeypatch.setattr(
        album_details,
        "InventoryRepository",
        lambda _session: SimpleNamespace(get_by_ids=lambda _ids: records),
    )
    monkeypatch.setattr(album_details, "_cover_plan", lambda *given: _Plan(given[2]))
    service: Any = SimpleNamespace(
        session_factory=lambda: nullcontext(), _execute_confirmed_artwork_plan=execute
    )
    facts = [
        (number, str(song), *(album_details._identity(song) or ()))
        for number, song in enumerate(songs)
    ]
    with pytest.raises(ValueError, match="could not be put back"):
        album_details._write_cover(service, {"targets": facts}, set(), b"", "image/png", None)
