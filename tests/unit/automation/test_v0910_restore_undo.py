"""0.9.10: Undo for a restore from the recovery folder (``library.recovery.restore.undo``).

A restore brings a removed song back, puts its playlist lines back and takes back the ratings,
plays, tags and rating frames the kept copy had received. Its Undo returns all of that to the
state before the restore, byte for byte, or leaves the song alone and says why. Synthetic audio,
a temporary database and an in-process fake Plex; nothing real is contacted.
"""

from __future__ import annotations

import asyncio
import json
import os
import uuid
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from mutagen.id3 import ID3, TRCK
from sqlalchemy import select
from tests.unit.automation.test_v0745_plex_playlist_carry import Mapper
from tests.unit.automation.test_v0798a_duplicate_user_data import _Library, _mp3, make_library

from beatneat.application import duplicate_recycle
from beatneat.application.activity_feed import read_activity
from beatneat.application.release_policy import VERIFIED_AS_IS_REASON
from beatneat.audio.media import inspect_media
from beatneat.audio.user_frames import read_user_frames
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.restore_undo import (
    CHANGED_SINCE_PREVIEW,
    REFUSALS,
    RUN_KEY,
    UNKNOWN_RUN,
)
from beatneat.automation.service import AutomationService
from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore
from beatneat.db.models import InventoryRecordModel, ReviewDecisionModel
from beatneat.db.repositories import normalize_path

PREVIEW = "library.recovery.restore.undo.preview"
EXECUTE = "library.recovery.restore.undo.execute"


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Library]:
    yield from make_library(tmp_path, monkeypatch)


def _removed_ids(result: dict[str, Any]) -> list[str]:
    return [str(item["operation_id"]) for group in result["groups"] for item in group["removed"]]


def _restore(service: AutomationService, operation_ids: Sequence[str]) -> dict[str, Any]:
    preview = service.preview_recovery_restore(
        operation_ids=list(operation_ids), synchronize_plex=False
    )
    result = service.execute_recovery_restore(
        operation_ids=list(operation_ids),
        confirmation_id=str(preview["confirmation_id"]),
        synchronize_plex=False,
    )
    assert result["restored_count"] == len(operation_ids), [
        item["message"] for item in result["failed"]
    ]
    return result


def _undo(service: AutomationService, run_id: str, **options: Any) -> dict[str, Any]:
    preview = service.invoke(PREVIEW, {"restore_run_id": run_id, "synchronize_plex": False})
    assert preview["confirmation_id"], preview["refused"]
    return service.execute_recovery_restore_undo(
        restore_run_id=run_id,
        confirmation_id=str(preview["confirmation_id"]),
        synchronize_plex=False,
        **options,
    )


def _refused(service: AutomationService, run_id: str) -> list[str]:
    """The preview's reasons; nothing can be confirmed."""

    preview = service.preview_recovery_restore_undo(restore_run_id=run_id, synchronize_plex=False)
    assert preview["confirmation_id"] is None and preview["undoable"] == []
    for item in preview["refused"]:
        assert item["message"] == REFUSALS[item["code"]]
    return [str(item["code"]) for item in preview["refused"]]


def _state(library: _Library) -> dict[str, Any]:
    """What the listener would notice: the files, and what Plex holds for the kept copy."""

    kept = library.plex.user["101"]
    return {
        "kept": library.kept.read_bytes(),
        "removed": library.removed.read_bytes() if library.removed.exists() else None,
        "rating": kept.get("userRating"),
        "plays": kept.get("viewCount") or 0,
        "tags": {kind: list(values) for kind, values in kept["tags"].items() if values},
        "locked": sorted(kept["locked"]),
    }


def _completed(service: AutomationService, kind: str) -> list[dict[str, Any]]:
    return [
        {"operation_id": event.operation_id, **dict(event.payload["details"])}  # type: ignore[call-overload]
        for event in reversed(
            DuplicateRecoveryEventStore(service.session_factory).list_recent(limit=200)
        )
        if event.event_type == "COMPLETED" and event.transaction_kind == kind
    ]


def test_undo_returns_the_song_playlist_ratings_and_plex_and_can_be_repeated(
    library: _Library,
) -> None:
    service = library.service
    playlist = library.music / "Mix.m3u8"
    with_song = b"#EXTM3U\r\nDevice Copies/iPod-1/High Hopes.mp3\r\nOther.mp3\r\n"
    playlist.write_bytes(with_song)
    audio = library.removed.read_bytes()
    operations = _removed_ids(library.remove())
    before_restore = _state(library)
    playlist_before = playlist.read_bytes()
    assert playlist_before != with_song and before_restore["plays"] == 7

    for _round in range(2):
        restored = _restore(service, operations)
        run_id = str(restored["restore_run_id"])
        assert restored["undo"] == {
            **restored["undo"],
            "available": True,
            "operation": EXECUTE,
            "restore_run_id": run_id,
        }
        assert library.removed.read_bytes() == audio and playlist.read_bytes() == with_song
        assert _state(library)["plays"] == 0

        preview = service.invoke(PREVIEW, {"synchronize_plex": False})

        assert preview["restore_run_id"] == run_id  # the newest restore, when none is named
        (song,) = preview["undoable"]
        assert song["path"] == str(library.removed) and song["kept_path"] == str(library.kept)
        (rating,) = preview["gives_back"]["ratings"]
        assert (rating["rating"], rating["plays"]) == (8.0, 7) and rating["rating_frames"]
        assert rating["plex_tags"]["collection"] == ["Road Trip"]
        assert [edit["original"]["identity"]["path"] for edit in preview["playlist_edits"]] == [
            str(playlist)
        ]
        assert library.removed.read_bytes() == audio  # the preview changes nothing

        confirmation = str(preview["confirmation_id"])
        result = service.invoke(
            EXECUTE,
            {
                "restore_run_id": run_id,
                "confirmation_id": confirmation,
                "synchronize_plex": False,
            },
        )

        assert result["status"] == "completed", [item["message"] for item in result["failed"]]
        assert result["moved_count"] == 1 and result["problems"] == [], result["problems"]
        assert _state(library) == before_restore
        assert playlist.read_bytes() == playlist_before
        (moved,) = result["moved_to_recovery"]
        assert Path(moved["recovery_path"]).read_bytes() == audio
        newest = _completed(service, "library_delete")[-1]
        assert newest["duplicate_undo_of_restore"] == song["restore_operation_id"]
        assert newest["duplicate_kept_path"] == str(library.kept)
        # The confirmation is used once.
        with pytest.raises(ValueError, match="can be undone now"):
            service.execute_recovery_restore_undo(
                restore_run_id=run_id, confirmation_id=confirmation, synchronize_plex=False
            )
        assert _refused(service, run_id) == ["already_undone"]
        operations = result["undo"]["operation_ids"]


def test_the_undo_has_its_own_activity_entry(library: _Library) -> None:
    restored = _restore(library.service, _removed_ids(library.remove()))

    result = _undo(library.service, str(restored["restore_run_id"]))

    titles = [entry.title for entry in read_activity(library.service.session_factory).entries]
    assert result["activity_id"] and "Undid the restore of 1 file" in titles


@pytest.mark.parametrize("change", ["bytes", "same_size", "gone"])
def test_a_song_that_changed_since_the_restore_stays(library: _Library, change: str) -> None:
    restored = _restore(library.service, _removed_ids(library.remove()))
    run_id = str(restored["restore_run_id"])
    data = bytearray(library.removed.read_bytes())
    stat = library.removed.stat()
    if change == "gone":
        library.removed.unlink()
    elif change == "bytes":
        library.removed.write_bytes(bytes(data) + b"\x00")
    else:
        data[-1] ^= 0xFF
        library.removed.write_bytes(bytes(data))
        os.utime(library.removed, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    after = _state(library)

    assert _refused(library.service, run_id) == ["missing" if change == "gone" else "changed"]
    with pytest.raises(ValueError, match="can be undone now"):
        library.service.execute_recovery_restore_undo(
            restore_run_id=run_id, confirmation_id="0" * 64
        )
    assert _state(library) == after


def test_a_change_after_the_preview_ends_the_confirmation(library: _Library) -> None:
    restored = _restore(library.service, _removed_ids(library.remove()))
    run_id = str(restored["restore_run_id"])
    playlist = library.music / "Mix.m3u8"
    preview = library.service.preview_recovery_restore_undo(restore_run_id=run_id)
    playlist.write_text("#EXTM3U\nDevice Copies/iPod-1/High Hopes.mp3\n", encoding="utf-8")
    after = _state(library)

    with pytest.raises(ValueError) as refused:
        library.service.execute_recovery_restore_undo(
            restore_run_id=run_id, confirmation_id=str(preview["confirmation_id"])
        )

    assert str(refused.value) == CHANGED_SINCE_PREVIEW
    assert _state(library) == after


def test_a_restore_without_the_record_has_no_undo(library: _Library) -> None:
    (operation,) = _removed_ids(library.remove())
    library.service.restore_duplicate(operation)  # as every restore before 0.9.10

    assert RUN_KEY not in _completed(library.service, "duplicate_restore")[-1]
    with pytest.raises(ValueError, match="No restore with an Undo"):
        library.service.preview_recovery_restore_undo()
    with pytest.raises(ValueError) as refused:
        library.service.preview_recovery_restore_undo(restore_run_id="0" * 32)
    assert str(refused.value) == UNKNOWN_RUN
    with pytest.raises(ValueError, match="32 lowercase hex"):
        library.service.preview_recovery_restore_undo(restore_run_id="wrong")


def test_the_only_copy_never_leaves(library: _Library) -> None:
    library.service.update_settings({"duplicate_copies_carry_user_data": "off"})
    restored = _restore(library.service, _removed_ids(library.remove()))
    run_id = str(restored["restore_run_id"])
    library.kept.unlink()

    assert _refused(library.service, run_id) == ["kept_copy_missing"]
    # A second name of the restored file is no second copy.
    os.link(library.removed, library.kept)
    library.service.scan(selected_files=[library.kept])
    assert _refused(library.service, run_id) == ["kept_copy_is_same_file"]
    library.kept.unlink()
    _mp3(library.kept)
    assert _refused(library.service, run_id) == ["kept_copy_not_current"]
    library.service.scan(selected_files=[library.kept])
    assert _undo(library.service, run_id)["status"] == "completed"


def test_a_song_removed_again_belongs_to_the_later_step(library: _Library) -> None:
    restored = _restore(library.service, _removed_ids(library.remove()))
    again = library.remove()
    assert again["files_removed"] == 1

    assert _refused(library.service, str(restored["restore_run_id"])) == [
        "removed_or_restored_later"
    ]
    second = _restore(library.service, _removed_ids(again))
    assert _refused(library.service, str(restored["restore_run_id"])) == [
        "removed_or_restored_later"
    ]
    assert _undo(library.service, str(second["restore_run_id"]))["status"] == "completed"


def test_what_the_listener_changed_since_stays(library: _Library) -> None:
    restored = _restore(library.service, _removed_ids(library.remove()))
    library.plex.set_user("101", userRating=4.0, viewCount=2)

    result = _undo(library.service, str(restored["restore_run_id"]))

    assert result["status"] == "completed"
    state = _state(library)
    assert state["rating"] == 4.0  # the listener's new rating
    assert state["plays"] == 9  # two new plays, and the seven the restore took away
    assert state["tags"]["mood"] == ["Upbeat"]


def test_plex_that_cannot_be_read_refuses_and_changes_nothing(library: _Library) -> None:
    restored = _restore(library.service, _removed_ids(library.remove()))
    library.plex.fail_reads = True
    after = _state(library)

    assert _refused(library.service, str(restored["restore_run_id"])) == ["plex_not_readable"]
    assert _state(library) == after


def test_a_gift_that_fails_is_taken_back_and_the_song_stays(library: _Library) -> None:
    restored = _restore(library.service, _removed_ids(library.remove()))
    run_id = str(restored["restore_run_id"])
    after = _state(library)
    preview = library.service.preview_recovery_restore_undo(
        restore_run_id=run_id, synchronize_plex=False
    )
    library.plex.scrobbles, library.plex.fail_scrobbles_after = 0, 3

    result = library.service.execute_recovery_restore_undo(
        restore_run_id=run_id,
        confirmation_id=str(preview["confirmation_id"]),
        synchronize_plex=False,
    )

    assert result["status"] == "failed" and result["moved_count"] == 0
    assert "Plex did not take every rating" in result["failed"][0]["message"]
    assert _state(library) == after
    library.plex.fail_scrobbles_after = None
    # The first attempt used the confirmation; a new preview works.
    with pytest.raises(ValueError, match="this confirmation was used"):
        library.service.execute_recovery_restore_undo(
            restore_run_id=run_id,
            confirmation_id=str(preview["confirmation_id"]),
            synchronize_plex=False,
        )
    assert _undo(library.service, run_id)["status"] == "completed"
    assert _state(library)["plays"] == 7 and not library.removed.exists()


def test_an_undo_cut_short_after_the_gift_never_gives_twice(
    library: _Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    operations = _removed_ids(library.remove())
    before = _state(library)
    restored = _restore(library.service, operations)
    run_id = str(restored["restore_run_id"])

    def power_cut(*_args: Any, **_kwargs: Any) -> Any:
        raise SystemExit("synthetic power cut")

    with monkeypatch.context() as patch:
        patch.setattr(library.service, "preview_library_delete", power_cut)
        with pytest.raises(SystemExit):
            _undo(library.service, run_id)
    assert _state(library)["plays"] == 7 and library.removed.exists()

    result = _undo(library.service, run_id)

    assert result["status"] == "completed" and result["gave_back"] == []
    assert _state(library) == before
    # A new restore still takes everything back once.
    again = _restore(library.service, result["undo"]["operation_ids"])
    assert _state(library)["plays"] == 0
    assert _undo(library.service, str(again["restore_run_id"]))["status"] == "completed"
    assert _state(library) == before


def test_a_kept_copy_that_changed_refuses_its_own_frames(library: _Library) -> None:
    restored = _restore(library.service, _removed_ids(library.remove()))
    with library.kept.open("ab") as stream:
        stream.write(b"\x00" * 16)
    library.service.scan(selected_files=[library.kept])

    assert _refused(library.service, str(restored["restore_run_id"])) == ["kept_copy_changed"]


# -- two removed copies of one kept song ------------------------------------------------------


@pytest.fixture
def pair(library: _Library) -> tuple[_Library, Path]:
    """A second removed copy: its rating and plays join the kept copy's in one carry."""

    second = _mp3(library.music / "Device Copies" / "iPod-2" / "High Hopes.mp3")
    library.service.scan(selected_files=[second])
    library.plex.add_track("105", Mapper(library.music).to_plex(second))
    library.plex.set_user("105", viewCount=3)
    return library, second


def _remove_all(library: _Library, paths: list[Path]) -> dict[str, Any]:
    plan = library.service.preview_duplicate_copies_removal(paths=paths, synchronize_plex=False)
    assert plan["confirmation_id"], plan["refused"]
    return library.service.execute_duplicate_copies_removal(
        paths=paths, confirmation_id=str(plan["confirmation_id"]), synchronize_plex=False
    )


def test_songs_that_share_a_carry_are_undone_together(pair: tuple[_Library, Path]) -> None:
    library, second = pair
    operations = _removed_ids(_remove_all(library, [library.kept, library.removed, second]))
    before = _state(library)
    assert before["plays"] == 10
    restored = _restore(library.service, operations)
    run_id = str(restored["restore_run_id"])
    data = second.read_bytes()
    second.write_bytes(data + b"\x00")

    assert sorted(_refused(library.service, run_id)) == ["belongs_together", "changed"]
    second.write_bytes(data)
    library.service.scan(selected_files=[second])

    result = _undo(library.service, run_id)

    assert result["moved_count"] == 2, result
    assert _state(library) == before and not second.exists()


def test_a_partial_restore_leaves_the_carry_and_its_undo_too(pair: tuple[_Library, Path]) -> None:
    library, second = pair
    result = _remove_all(library, [library.kept, library.removed, second])
    library.service.update_settings({"recovery_restore_whole_albums": False})
    before = _state(library)
    (first, other) = _removed_ids(result)
    restored = _restore(library.service, [first])
    assert _state(library)["plays"] == 10  # the other copy is still removed

    undone = _undo(library.service, str(restored["restore_run_id"]))

    assert undone["gave_back"] == [] and _state(library) == before
    # Both copies back again: the shared carry is taken back once, as without any Undo.
    _restore(library.service, [*undone["undo"]["operation_ids"], other])
    assert _state(library)["plays"] == 0
    frames = read_user_frames(library.kept)
    assert frames is not None and frames.frames == ()


def test_a_later_restore_that_took_the_ratings_goes_first(pair: tuple[_Library, Path]) -> None:
    library, second = pair
    result = _remove_all(library, [library.kept, library.removed, second])
    library.service.update_settings({"recovery_restore_whole_albums": False})
    first, other = _removed_ids(result)
    before = _state(library)
    one = _restore(library.service, [first])
    two = _restore(library.service, [other])

    assert _refused(library.service, str(one["restore_run_id"])) == ["changed_by_later_undo"]
    _undo(library.service, str(two["restore_run_id"]))
    assert _state(library)["plays"] == 10
    # Its ratings are back with the later Undo; which carry they belong to is not guessed.
    assert _refused(library.service, str(one["restore_run_id"])) == ["changed_by_later_undo"]
    assert before["plays"] == 10


def test_stop_ends_between_songs_and_the_rest_can_be_undone_later(library: _Library) -> None:
    service = library.service
    songs = []
    for name in ("Amber Road", "Cobalt Hill"):
        kept = _mp3(library.music / "Main Library" / "Marble Kite" / f"{name}.mp3")
        copy = library.music / "Device Copies" / "Spare" / f"{name}.mp3"
        copy.parent.mkdir(parents=True, exist_ok=True)
        data = bytearray(kept.read_bytes())
        data[-1] = len(songs) + 1  # each pair is one recording of its own
        kept.write_bytes(bytes(data))
        copy.write_bytes(bytes(data))
        songs.append((kept, copy))
    service.update_settings({"duplicate_copies_carry_user_data": "off"})
    service.scan(selected_files=[path for pair in songs for path in pair])
    copies = [copy for _kept, copy in songs]
    preview = service.preview_library_delete(copies)
    removed = service.execute_library_delete(
        copies, confirmation_id=str(preview["confirmation_id"]), rescan_plex=False
    )
    operations = [str(item["operation_id"]) for item in removed["completed"]]
    playlist = library.music / "Mix.m3u8"
    restored = _restore(service, operations)
    playlist.write_text(
        "#EXTM3U\nDevice Copies/Spare/Amber Road.mp3\nDevice Copies/Spare/Cobalt Hill.mp3\n",
        encoding="utf-8",
    )
    run_id = str(restored["restore_run_id"])
    asked: list[int] = []

    def stop_after_one() -> bool:
        asked.append(1)
        return not all(copy.exists() for copy in copies)

    result = _undo(service, run_id, is_cancelled=stop_after_one)

    assert result["status"] == "stopped" and result["moved_count"] == 1 and asked
    assert result["remaining_count"] == 1
    assert sum(copy.exists() for copy in copies) == 1
    rest = _undo(service, run_id)
    assert rest["status"] == "completed" and rest["moved_count"] == 1
    assert not any(copy.exists() for copy in copies)
    assert playlist.read_text(encoding="utf-8") == "#EXTM3U\n"


# -- the reviewed tags of a kept copy ---------------------------------------------------------


@pytest.fixture
def tagged(library: _Library) -> tuple[_Library, list[Path]]:
    """The removed copy has verified tags the kept copy lacks, a lyrics file and a picture."""

    tags = ID3(library.removed)
    tags.add(TRCK(encoding=3, text=["8/10"]))  # type: ignore[no-untyped-call]
    tags.save(library.removed, v2_version=3)
    library.service.scan(selected_files=[library.removed])
    with library.service.session_factory.begin() as session:
        model = session.scalar(
            select(InventoryRecordModel).where(
                InventoryRecordModel.normalized_path == normalize_path(library.removed)
            )
        )
        assert model is not None
        model.review_state = "rejected"
        session.add(
            ReviewDecisionModel(
                id=str(uuid.uuid4()),
                batch_id=str(uuid.uuid4()),
                inventory_record_id=model.id,
                candidate_id="verified",
                path=str(library.removed),
                decision="kept_unresolved",
                reason=VERIFIED_AS_IS_REASON + ": the folder names the album.",
                provider="musicbrainz-deep-research",
                proposed_title=str(model.title),
                proposed_artist=str(model.artist),
                confidence_score=1.0,
                decided_at=datetime.now(UTC),
                origin="manual",
            )
        )
    companions = [library.removed.with_suffix(".lrc"), library.removed.with_suffix(".png")]
    companions[0].write_bytes(b"[00:00.00]Synthetic lyrics")
    companions[1].write_bytes(b"synthetic image")
    return library, companions


def _track_number(path: Path) -> int | None:
    return inspect_media(path).metadata.track_number


@pytest.mark.parametrize("frames", [True, False])
def test_the_kept_copy_gets_its_tags_back_byte_for_byte_and_companions_leave_too(
    tagged: tuple[_Library, list[Path]], frames: bool
) -> None:
    library, companions = tagged
    service = library.service
    if not frames:
        service.update_settings({"duplicate_copies_carry_user_data": "off"})
    removed = library.remove()
    assert removed["metadata_carry"]["file_count"] == 1, removed["groups"]
    assert _track_number(library.kept) == 8 and not any(path.exists() for path in companions)
    before = library.kept.read_bytes()
    preview = service.preview_recovery_restore(
        run_ids=[str(removed["run_id"])], synchronize_plex=False
    )
    restored = service.execute_recovery_restore(
        run_ids=[str(removed["run_id"])],
        confirmation_id=str(preview["confirmation_id"]),
        synchronize_plex=False,
    )
    assert restored["restored_count"] == 3 and _track_number(library.kept) is None
    run_id = str(restored["restore_run_id"])

    result = _undo(service, run_id)

    assert result["status"] == "completed", [item["message"] for item in result["failed"]]
    assert library.kept.read_bytes() == before
    assert not library.removed.exists() and not any(path.exists() for path in companions)
    assert len(result["companions_moved"]) == 2 and result["problems"] == []
    (tags,) = [item for item in result["gave_back"] if item["what"] == "tags"]
    assert tags["byte_identical"] is True
    # The songs' new removal restores everything once more, and takes the tags back again.
    again = _restore(service, result["undo"]["operation_ids"])
    assert _track_number(library.kept) is None and library.removed.exists()
    assert _undo(service, str(again["restore_run_id"]))["status"] == "completed"
    assert library.kept.read_bytes() == before


def test_a_companion_file_changed_since_stays(tagged: tuple[_Library, list[Path]]) -> None:
    library, companions = tagged
    removed = library.remove()
    preview = library.service.preview_recovery_restore(
        run_ids=[str(removed["run_id"])], synchronize_plex=False
    )
    restored = library.service.execute_recovery_restore(
        run_ids=[str(removed["run_id"])],
        confirmation_id=str(preview["confirmation_id"]),
        synchronize_plex=False,
    )
    companions[0].write_bytes(b"[00:00.00]My own words")

    result = _undo(library.service, str(restored["restore_run_id"]))

    assert result["moved_count"] == 1
    assert companions[0].read_bytes() == b"[00:00.00]My own words" and not companions[1].exists()
    assert [item["code"] for item in result["refused"]] == ["changed"]


@pytest.mark.parametrize("failure", ["tag_write", "removal"])
def test_tags_given_back_are_taken_again_when_the_song_stays(
    tagged: tuple[_Library, list[Path]], monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    library, _companions = tagged
    service = library.service
    operations = _removed_ids(library.remove())
    before = library.kept.read_bytes()
    restored = _restore(service, operations)
    run_id = str(restored["restore_run_id"])
    after = _state(library)

    def refuse(*_args: Any, **_kwargs: Any) -> Any:
        raise ValueError("A synthetic refusal.")

    with monkeypatch.context() as patch:
        if failure == "removal":
            patch.setattr(service, "execute_library_delete", refuse)
        else:
            patch.setattr(
                "beatneat.automation.isolated_writes.IsolatedMetadataWriter.write_isolating",
                refuse,
            )
        result = _undo(service, run_id)

    assert result["status"] == "failed" and "synthetic refusal" in result["failed"][0]["message"]
    assert result["gave_back"] == [] and result["problems"] == []
    assert _state(library) == after
    assert _undo(service, run_id)["status"] == "completed"
    assert library.kept.read_bytes() == before


def test_an_undo_cut_short_after_the_tags_goes_on_from_them(
    tagged: tuple[_Library, list[Path]], monkeypatch: pytest.MonkeyPatch
) -> None:
    library, _companions = tagged
    service = library.service
    operations = _removed_ids(library.remove())
    before = _state(library)
    restored = _restore(service, operations)
    run_id = str(restored["restore_run_id"])

    def power_cut(*_args: Any, **_kwargs: Any) -> Any:
        raise SystemExit("synthetic power cut")

    with monkeypatch.context() as patch:
        patch.setattr(
            "beatneat.automation.duplicate_user_data_operations.DuplicateUserDataOperations.apply",
            power_cut,
        )
        with pytest.raises(SystemExit):
            _undo(service, run_id)
    assert _track_number(library.kept) == 8 and library.removed.exists()

    result = _undo(service, run_id)

    assert result["status"] == "completed", [item["message"] for item in result["failed"]]
    assert _state(library) == before
    again = _restore(service, result["undo"]["operation_ids"])
    assert _track_number(library.kept) is None
    assert _undo(service, str(again["restore_run_id"]))["status"] == "completed"
    assert _state(library) == before


def test_tags_written_to_the_kept_copy_since_are_never_overwritten(
    tagged: tuple[_Library, list[Path]],
) -> None:
    library, _companions = tagged
    restored = _restore(library.service, _removed_ids(library.remove()))
    tags = ID3(library.kept)
    tags.add(TRCK(encoding=3, text=["5"]))  # type: ignore[no-untyped-call]
    tags.save(library.kept, v2_version=3)
    library.service.scan(selected_files=[library.kept])

    assert _refused(library.service, str(restored["restore_run_id"])) == ["kept_copy_changed"]
    assert _track_number(library.kept) == 5


# -- playlists and chains -----------------------------------------------------------------------


def test_playlist_updates_that_are_off_refuse_a_song_whose_playlists_changed(
    library: _Library,
) -> None:
    playlist = library.music / "Mix.m3u8"
    playlist.write_text("#EXTM3U\nDevice Copies/iPod-1/High Hopes.mp3\n", encoding="utf-8")
    restored = _restore(library.service, _removed_ids(library.remove()))
    back = playlist.read_bytes()
    library.service.update_settings({"playlist_files_follow_changes": False})

    assert _refused(library.service, str(restored["restore_run_id"])) == ["playlist_updates_off"]
    assert playlist.read_bytes() == back and library.removed.exists()


def test_an_unreadable_playlist_needs_its_own_confirmation(library: _Library) -> None:
    service = library.service
    restored = _restore(service, _removed_ids(library.remove()))
    run_id = str(restored["restore_run_id"])
    broken = library.music / "Broken.m3u8"
    broken.write_bytes(b"#EXTM3U\n" + bytes(range(128, 256)) + b"/High Hopes.mp3\n")
    preview = service.preview_recovery_restore_undo(restore_run_id=run_id, synchronize_plex=False)
    if not preview["playlist_exception_confirmation_id"]:
        pytest.skip("this playlist reader accepts the bytes")
    arguments = {
        "restore_run_id": run_id,
        "confirmation_id": str(preview["confirmation_id"]),
        "synchronize_plex": False,
    }

    with pytest.raises(ValueError):
        service.execute_recovery_restore_undo(**arguments)

    assert library.removed.exists()
    result = service.execute_recovery_restore_undo(
        **arguments,
        playlist_exception_confirmation_id=str(preview["playlist_exception_confirmation_id"]),
    )
    assert result["status"] == "completed"


def test_a_kept_copy_that_leaves_too_hands_over_to_its_own_kept_copy(library: _Library) -> None:
    """The first removal kept a copy that a second removal gave up for a third: after both came
    back in one restore, both leave again and the third copy stays."""

    service = library.service
    service.update_settings({"duplicate_copies_carry_user_data": "off"})
    playlist = library.music / "Mix.m3u8"
    playlist.write_text("#EXTM3U\nDevice Copies/iPod-1/High Hopes.mp3\n", encoding="utf-8")
    first = library.remove()
    third = _mp3(library.music / "Main Library" / "Archive" / "High Hopes.mp3")
    data = bytearray(library.kept.read_bytes())
    third.write_bytes(bytes(data))
    service.scan(selected_files=[third])
    service.update_settings(
        {
            "duplicate_copies_location_priority": [
                str(library.music / "Main Library" / "Archive"),
                "*",
            ]
        }
    )
    second = _remove_all(library, [third, library.kept])
    before = playlist.read_bytes()
    assert b"Archive" in before and not library.kept.exists()
    operations = [*_removed_ids(second), *_removed_ids(first)]
    restored = _restore(service, operations)
    assert library.kept.exists() and library.removed.exists()

    preview = service.preview_recovery_restore_undo(
        restore_run_id=str(restored["restore_run_id"]), synchronize_plex=False
    )
    assert {item["kept_path"] for item in preview["undoable"]} == {str(third)}
    result = _undo(service, str(restored["restore_run_id"]))

    assert result["moved_count"] == 2, [item["message"] for item in result["failed"]]
    assert third.exists() and not library.kept.exists() and not library.removed.exists()
    assert playlist.read_bytes() == before


def test_a_song_deleted_without_another_copy_says_so_and_can_go_back(library: _Library) -> None:
    service = library.service
    preview = service.preview_library_delete([library.kept])
    deleted = service.execute_library_delete(
        [library.kept], confirmation_id=str(preview["confirmation_id"]), rescan_plex=False
    )
    restored = _restore(service, [str(deleted["completed"][0]["operation_id"])])

    plan = service.preview_recovery_restore_undo(restore_run_id=str(restored["restore_run_id"]))

    assert plan["only_copy_count"] == 1 and plan["undoable"][0]["kept_path"] is None
    assert _undo(service, str(restored["restore_run_id"]))["status"] == "completed"
    assert not library.kept.exists()


# -- Plex and the interfaces ----------------------------------------------------------------------


def test_plex_rescans_the_folder_the_song_left(library: _Library) -> None:
    service = library.service
    restored = _restore(service, _removed_ids(library.remove()))
    run_id = str(restored["restore_run_id"])
    preview = service.preview_recovery_restore_undo(restore_run_id=run_id)
    assert preview["synchronize_plex"] is True
    library.plex.requests.clear()

    result = service.execute_recovery_restore_undo(
        restore_run_id=run_id, confirmation_id=str(preview["confirmation_id"])
    )

    assert result["status"] == "completed"
    assert result["plex_rescan"]["kind"] == "removed" and result["plex_rescan"]["folder_count"] == 1
    assert ("GET", "/library/sections/1/refresh") in library.plex.requests


@pytest.mark.allow_loopback
def test_http_and_mcp_reach_the_same_undo(library: _Library) -> None:
    service = library.service
    restored = _restore(service, _removed_ids(library.remove()))
    run_id = str(restored["restore_run_id"])
    headers = {"Authorization": "Bearer synthetic-undo-token"}
    route = "/v1/library/recovery/restore/undo"
    with TestClient(create_api_app(service, api_token="synthetic-undo-token")) as client:
        assert client.post(f"{route}/preview", json={}).status_code == 401
        preview = client.post(f"{route}/preview", json={"restore_run_id": run_id}, headers=headers)
        assert preview.status_code == 200 and preview.json()["undoable_count"] == 1
        wrong = client.post(
            f"{route}/execute",
            json={"restore_run_id": run_id, "confirmation_id": "0" * 64},
            headers=headers,
        )
        assert wrong.status_code == 400 and library.removed.exists()

    async def call(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        async with Client(create_mcp_server(service)) as client:
            answer = await client.call_tool(name, arguments)
        assert not answer.is_error, answer
        content = answer.structured_content or json.loads(answer.content[0].text)
        return dict(content.get("result", content))

    planned = asyncio.run(
        call(
            "library_recovery_restore_undo_preview",
            {"restore_run_id": run_id, "synchronize_plex": False},
        )
    )
    done = asyncio.run(
        call(
            "library_recovery_restore_undo_execute",
            {
                "restore_run_id": run_id,
                "confirmation_id": planned["confirmation_id"],
                "synchronize_plex": False,
            },
        )
    )
    assert done["moved_count"] == 1 and not library.removed.exists()


@pytest.mark.parametrize("back", [True, False], ids=["record_failed", "drive_full"])
def test_a_restore_that_broke_off_says_when_its_file_is_there(
    library: _Library, monkeypatch: pytest.MonkeyPatch, back: bool
) -> None:
    """Its record could not be saved at first, but the song is in its place: it is restored."""

    service, audio = library.service, library.removed.read_bytes()
    operations = _removed_ids(library.remove())
    preview = service.preview_recovery_restore(operation_ids=operations, synchronize_plex=False)

    def fails(*_args: Any, **_options: Any) -> None:
        raise OSError(28, "No space left on device")

    broken = "project_restored_removal" if back else "_copy_verified"
    monkeypatch.setattr(duplicate_recycle, broken, fails)
    result = service.execute_recovery_restore(
        operation_ids=operations,
        confirmation_id=str(preview["confirmation_id"]),
        synchronize_plex=False,
    )
    assert result["restored_count"] == int(back)
    if back:
        (restored,) = result["restored"]
        assert "broke off after the file was back" in restored["notice"]
    else:
        (failed,) = result["failed"]
        assert "recovery_required" not in failed
    assert (library.removed.exists() and library.removed.read_bytes() == audio) is back
