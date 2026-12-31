"""0.9.10: the groups a person decided in Fingerprint look-alikes go the same way as every other
duplicate: playlist places, ratings and plays go along, and Undo brings them back. Synthetic files,
a temporary database and an in-process fake Plex; no server is contacted."""

from __future__ import annotations

import os
from collections.abc import Iterator, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pytest
from mutagen.id3 import ID3, POPM, TALB, TIT2, TPE1
from sqlalchemy import select
from tests.unit.automation.test_v0745_plex_playlist_carry import Mapper
from tests.unit.automation.test_v0798a_duplicate_user_data import UserDataPlex

from beatneat.application.duplicate_service import DuplicateAnalysisService
from beatneat.application.look_alikes import ChosenFile, ChosenGroup
from beatneat.application.plex_integration import PlexClient
from beatneat.audio.synthetic_media import mpeg_frames
from beatneat.audio.user_frames import read_user_frames
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.models import FingerprintModel, InventoryRecordModel
from beatneat.db.repositories import normalize_path
from beatneat.domain.audit_currency import AUDIT_VERSION

SONGS = ("Harbor", "Low Tide", "Paper Moons")


def _mp3(path: Path, title: str, mark: bytes, *, rating: int = 0) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tags = ID3()
    tags.add(TIT2(encoding=3, text=[title]))
    tags.add(TPE1(encoding=3, text=["Marla Voss"]))
    tags.add(TALB(encoding=3, text=["Low Tide"]))
    if rating:
        tags.add(cast(Any, POPM)(email="no@email", rating=rating, count=0))
    tags.save(path, v2_version=3)
    audio = bytearray(mpeg_frames(layer=3, frames=400, kbps=128))
    audio[200:204] = mark
    with path.open("ab") as stream:
        stream.write(bytes(audio))
    return path


class Shelf:
    """Three songs with three copies each: Main keeps its copy, Phone and Loose lose theirs."""

    def __init__(self, base: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.base, self.music = base, base / "Music"
        self.plex = UserDataPlex()
        self.monkeypatch = monkeypatch
        self.of = {
            song: tuple(
                _mp3(self.music / folder / f"{song}.mp3", song, f"{song[0]}{number}00".encode())
                for number, folder in enumerate(("Main", "Phone", "Loose"))
            )
            for song in SONGS
        }
        self.service = self.open()
        self.service.update_settings(
            {
                "backup_directory": str(base / "Recovery"),
                "plex_enabled": True,
                "plex_library_key": "1",
                "plex_windows_root": str(self.music),
                "plex_server_root": "/music",
            }
        )
        self.service.add_root(self.music)
        self.service.scan(roots=[self.music])
        for number, (song, paths) in enumerate(self.of.items()):
            self.fingerprint(song, paths)
            for copy, path in enumerate(paths):
                self.plex.add_track(f"{number + 1}{copy}", Mapper(self.music).to_plex(path))

    def open(self) -> AutomationService:
        service = AutomationService.open(AppPaths.from_base(self.base / "app"))
        client = PlexClient("http://127.0.0.1:32400", transport=self.plex)
        self.monkeypatch.setattr(
            service,
            "_configured_plex",
            lambda **_kwargs: (service._settings(), client, Mapper(self.music)),
        )
        return service

    def fingerprint(self, song: str, paths: Sequence[Path], *, length: int = 10_000) -> None:
        with self.service.session_factory.begin() as session:
            model = FingerprintModel(
                algorithm="chromaprint",
                algorithm_version="2",
                duration_ms=length,
                fingerprint_payload=f"synthetic {song}",
                fingerprint_digest=f"{SONGS.index(song):064x}",
                generated_at=datetime.now(UTC),
            )
            session.add(model)
            session.flush()
            for path in paths:
                record = session.scalars(
                    select(InventoryRecordModel).filter_by(normalized_path=normalize_path(path))
                ).one()
                record.current_fingerprint_id = model.id
                record.fingerprint_state = "ready"

    def damage(self, path: Path) -> None:
        """The integrity check found this file cut off."""

        with self.service.session_factory.begin() as session:
            record = session.scalars(
                select(InventoryRecordModel).filter_by(normalized_path=normalize_path(path))
            ).one()
            record.audio_integrity_state = "fail"
            record.audio_integrity_version = AUDIT_VERSION
            record.audio_integrity_findings = (
                '[{"code": "decode_failure", "severity": "fail", "summary": "Synthetic"}]'
            )

    def chosen(self, song: str, stays: Sequence[int] = (0,)) -> ChosenGroup:
        (group,) = (
            group
            for group in DuplicateAnalysisService(self.service.session_factory).read_look_alikes(
                keys=[f"{SONGS.index(song):064x}:10000"]
            )
        )
        files = {member.path: ChosenFile.of(member) for member in group.members}
        kept = [self.of[song][number] for number in stays]
        return ChosenGroup(
            group.fingerprint_digest,
            group.duration_ms,
            tuple(files[path] for path in kept),
            tuple(files[path] for path in self.of[song] if path not in kept and path in files),
        )

    def preview(self, *groups: ChosenGroup) -> dict[str, Any]:
        return self.service.preview_duplicate_copies_removal(
            paths=(), chosen=groups, synchronize_plex=False
        )

    def remove(self, *groups: ChosenGroup, **controls: Any) -> dict[str, Any]:
        plan = self.preview(*groups)
        assert plan["confirmation_id"], plan
        return self.service.execute_duplicate_copies_removal(
            paths=(),
            chosen=groups,
            confirmation_id=str(plan["confirmation_id"]),
            synchronize_plex=False,
            **controls,
        )

    def undo(self, result: dict[str, Any]) -> dict[str, Any]:
        """What the page's Undo and Undo in Activity run."""

        ids = [
            str(entry["operation_id"]) for group in result["groups"] for entry in group["removed"]
        ]
        plan = self.service.preview_recovery_restore(operation_ids=ids)
        return self.service.execute_recovery_restore(
            operation_ids=ids, confirmation_id=str(plan["confirmation_id"])
        )


@pytest.fixture
def shelf(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Shelf]:
    # Removals go to verified managed recovery (a network share), so Undo can restore them.
    monkeypatch.setattr(
        "beatneat.application.duplicate_recycle.is_network_path", lambda _path: True
    )
    monkeypatch.setattr("beatneat.automation.service.is_network_path", lambda _path: True)
    shelf = Shelf(tmp_path, monkeypatch)
    try:
        yield shelf
    finally:
        shelf.service.close()


def test_what_belongs_to_a_removed_copy_goes_along_and_comes_back(shelf: Shelf) -> None:
    main, phone, loose = shelf.of["Low Tide"]
    shelf.plex.set_user("21", userRating=8.0, viewCount=3)
    shelf.plex.set_user("22", viewCount=2)
    shelf.plex.add_playlist("900", "Road Trip", ["10", "21", "30"])
    playlist = shelf.music / "Evening.m3u8"
    lines = b"#EXTM3U\nMain/Harbor.mp3\nPhone/Low Tide.mp3\n"
    playlist.write_bytes(lines)
    group = shelf.chosen("Low Tide")

    plan = shelf.preview(group)
    (planned,) = plan["groups"]
    assert planned["kept_by"] == "you"
    assert [member["kept"] for member in planned["members"]] == [True, False, False]
    assert planned["playlists"] == {str(phone): ["Road Trip"]}
    assert planned["playlist_targets"] == {str(phone): str(main)}
    (carry,) = plan["user_data_carries"]
    assert (carry["plex"]["rating"]["after"], carry["plex"]["plays_to_add"]) == (8.0, 5)
    assert (plan["chosen_refused"], plan["refused"]) == ([], [])
    assert main.exists() and shelf.plex.writes() == []

    result = shelf.remove(group)
    assert (result["status"], result["files_removed"]) == ("completed", 2), result
    assert main.exists() and not phone.exists() and not loose.exists()
    assert shelf.plex.user["20"]["userRating"] == 8.0 and shelf.plex.user["20"]["viewCount"] == 5
    assert result["playlist_carry"]["captured_count"] == 1
    assert b"Main/Low Tide.mp3" in playlist.read_bytes().replace(b"\\", b"/")

    # The same after a restart, from the page or from Activity: one operation.
    shelf.service.close()
    shelf.service = shelf.open()
    undone = shelf.undo(result)
    assert (undone["restored_count"], undone["failed_count"]) == (2, 0)
    assert phone.exists() and loose.exists()
    assert shelf.plex.user["20"]["userRating"] is None and shelf.plex.user["20"]["viewCount"] == 0
    assert playlist.read_bytes() == lines


def test_a_failed_copy_stays_and_undo_still_brings_back_the_other(
    shelf: Shelf, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.automation import service as module

    _main, phone, loose = shelf.of["Low Tide"]
    shelf.plex.set_user("21", viewCount=3)
    remove = module.RecoverableFileRemovalService.remove

    def some(self: Any, *, path: Path, **rest: Any) -> Any:
        if path == loose:
            raise PermissionError("The file is open in another program.")
        return remove(self, path=path, **rest)

    monkeypatch.setattr(module.RecoverableFileRemovalService, "remove", some)
    result = shelf.remove(shelf.chosen("Low Tide"))
    assert (result["status"], result["files_removed"], result["files_failed"]) == ("partial", 1, 1)
    assert loose.exists() and not phone.exists()
    assert shelf.undo(result)["restored_count"] == 1
    assert phone.exists()
    assert shelf.plex.user["20"]["viewCount"] == 0


def test_a_damaged_copy_may_stay_when_a_person_picks_it(shelf: Shelf) -> None:
    main, phone, _loose = shelf.of["Low Tide"]
    shelf.damage(main)
    plan = shelf.preview(shelf.chosen("Low Tide"))
    (group,) = plan["groups"]
    assert group["members"][0]["path"] == str(main)
    assert group["members"][0]["integrity"] == "damaged"
    assert shelf.remove(shelf.chosen("Low Tide"))["files_removed"] == 2
    assert main.exists() and not phone.exists()


def test_the_group_must_be_the_one_the_person_saw(shelf: Shelf) -> None:
    group = shelf.chosen("Low Tide")
    main, phone, loose = shelf.of["Low Tide"]
    fine = shelf.chosen("Harbor")

    def reason(changed: ChosenGroup) -> str:
        plan = shelf.preview(changed, fine)
        assert [each["kept_by"] for each in plan["groups"]] == ["you"]  # the other one stands
        (refused,) = plan["chosen_refused"]
        return str(refused["reason"])

    def with_first(files: tuple[ChosenFile, ...], **facts: Any) -> tuple[ChosenFile, ...]:
        return (replace(files[0], **facts), *files[1:])

    assert reason(replace(group, digest="f" * 64)) == "not_a_group"
    assert reason(replace(group, duration_ms=9_000)) == "not_a_group"
    assert reason(replace(group, goes=with_first(group.goes, size_bytes=5))) == "copy_changed"
    older = with_first(group.stays, modified_time_ns=5)
    assert reason(replace(group, stays=older)) == "keep_changed"
    other = with_first(group.goes, path=shelf.of["Paper Moons"][1])
    assert reason(replace(group, goes=other)) == "copy_changed"
    os.utime(phone, ns=(1, 1))
    assert reason(group) == "copy_changed"
    loose.unlink()
    main.unlink()
    assert reason(group) == "keep_changed"


def test_a_file_is_named_once_and_one_copy_always_stays(shelf: Shelf) -> None:
    group, other = shelf.chosen("Low Tide"), shelf.chosen("Harbor")
    with pytest.raises(ValueError, match="stays"):
        replace(group, stays=())
    with pytest.raises(ValueError, match="copy to remove"):
        replace(group, goes=())
    with pytest.raises(ValueError, match="named once"):
        replace(group, goes=(*group.goes, group.stays[0]))
    for twice in ((group, group), (group, replace(other, goes=(*other.goes, group.goes[0])))):
        with pytest.raises(ValueError, match=r"once|distinct"):
            shelf.preview(*twice)
    with pytest.raises(ValueError, match="themselves"):
        shelf.service.preview_duplicate_copies_removal(
            paths=list(shelf.of["Low Tide"]), chosen=(group,)
        )
    assert ChosenGroup.from_document(group.document()) == group


@pytest.mark.parametrize("event", ["gone", "written"])
def test_a_copy_goes_only_while_one_that_stays_is_there(
    shelf: Shelf, monkeypatch: pytest.MonkeyPatch, event: str
) -> None:
    main, phone, loose = shelf.of["Low Tide"]
    delete = AutomationService._delete_library_file

    def then(self: Any, source: Path, **rest: Any) -> bool:
        settled = delete(self, source, **rest)
        if event == "gone":
            main.unlink(missing_ok=True)
        else:
            main.write_bytes(b"something else")
        return settled

    monkeypatch.setattr(AutomationService, "_delete_library_file", then)
    result = shelf.remove(shelf.chosen("Low Tide"))
    assert (result["files_removed"], result["files_failed"]) == (1, 1)
    assert not phone.exists() and loose.exists()
    (group,) = result["groups"]
    assert "copy to keep is not in its place" in group["failed"][0]["message"]


def test_a_pause_leaves_the_later_groups_as_they_were(shelf: Shelf) -> None:
    for number in (1, 2, 3):
        shelf.plex.set_user(f"{number}1", viewCount=4)
    groups = [shelf.chosen(song) for song in SONGS]
    seen: list[tuple[int, int]] = []
    result = shelf.remove(
        *groups,
        progress=lambda done, total, _words: seen.append((done, total)),
        is_cancelled=lambda: len(seen) == 1,
    )
    assert seen == [(1, 3)]
    assert result["cancelled"] is True and result["not_started_count"] == 2
    assert sorted(group["status"] for group in result["groups"]) == [
        "not_started",
        "not_started",
        "removed",
    ]
    gone = [song for song in SONGS if not shelf.of[song][1].exists()]
    assert gone == ["Harbor"]
    # Plays are given with their own group, so a Continue never adds them twice.
    assert [shelf.plex.user.get(f"{n}0", {}).get("viewCount") for n in (1, 2, 3)] == [4, None, None]
    shelf.remove(*groups[1:])
    assert [shelf.plex.user[f"{n}0"]["viewCount"] for n in (1, 2, 3)] == [4, 4, 4]


def test_an_error_between_groups_names_what_was_done(
    shelf: Shelf, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.automation.duplicate_copy_operations import DuplicateCopyOperations

    carry = DuplicateCopyOperations._carry_user_data
    calls: list[str] = []

    def second_fails(self: Any, group: Any, *rest: Any, **more: Any) -> bool:
        calls.append(group.group_id)
        if len(calls) == 2:
            raise OSError("The database is busy.")
        return carry(self, group, *rest, **more)

    monkeypatch.setattr(DuplicateCopyOperations, "_carry_user_data", second_fails)
    result = shelf.remove(*(shelf.chosen(song) for song in SONGS))
    assert result["files_removed"] == 2
    assert sorted(group["status"] for group in result["groups"]) == [
        "failed",
        "not_started",
        "removed",
    ]
    assert shelf.of["Low Tide"][1].exists() and shelf.of["Paper Moons"][1].exists()


def test_a_rating_tag_follows_the_rule_of_duplicates(shelf: Shelf) -> None:
    main, phone, _loose = shelf.of["Low Tide"]
    _mp3(phone, "Low Tide", b"LL00", rating=255)
    shelf.service.scan(roots=[shelf.music])
    shelf.fingerprint("Low Tide", shelf.of["Low Tide"], length=10_001)
    (group,) = DuplicateAnalysisService(shelf.service.session_factory).read_look_alikes(
        keys=[f"{SONGS.index('Low Tide'):064x}:10001"]
    )
    files = {member.path: ChosenFile.of(member) for member in group.members}
    chosen = ChosenGroup(
        group.fingerprint_digest,
        group.duration_ms,
        (files.pop(main),),
        tuple(files.values()),
    )
    (carry,) = shelf.preview(chosen)["user_data_carries"]
    assert carry["file_write"] == "frames_only"
    result = shelf.remove(chosen)
    assert result["status"] == "completed", result
    frames = read_user_frames(main)
    assert frames is not None and [frame.rating for frame in frames.frames] == ["255"]
    shelf.undo(result)
    frames = read_user_frames(main)
    assert frames is not None and frames.frames == ()


def test_the_question_names_what_is_lost_before_anything_moves(shelf: Shelf) -> None:
    """The copy that stays is not in Plex, so nothing that Plex has for the others can go along."""

    from beatneat.ui.look_alikes_question import left_out, removal_question

    group = shelf.chosen("Low Tide")

    def said() -> tuple[str, ...]:
        return removal_question(shelf.preview(group), [group], shelf.service._settings()).problems

    shelf.plex.set_user("21", userRating=8.0, viewCount=3)
    assert not any("Lost" in line for line in said())  # the rating and the plays go along
    shelf.plex.tracks.pop("20")
    # As in Duplicates: the group is left out, unless Settings pass on only what can go along.
    plan = shelf.preview(group)
    changed, held = left_out(plan)
    assert (plan["groups"], changed, list(held)) == ([], {}, [group.key])
    assert "Plex" in held[group.key]
    shelf.service.update_settings({"duplicate_copies_carry_user_data": "carry_best_effort"})
    (lost,) = [line for line in said() if line.startswith("Lost with")]
    assert lost.startswith(f"Lost with {Path('Phone', 'Low Tide.mp3')}: what Plex has for it")
    shelf.service.update_settings({"duplicate_copies_carry_user_data": "off"})
    assert any("are lost: Settings does not pass them on" in line for line in said())
    shelf.service.update_settings({"plex_enabled": False, "playlist_files_follow_changes": False})
    words = said()
    assert any("Plex is off in Settings" in line for line in words)
    assert any("Playlist files are not changed (Settings)" in line for line in words)
    assert all(path.exists() for path in shelf.of["Low Tide"])


def test_undo_gives_every_record_what_was_known_of_it(shelf: Shelf) -> None:
    main, phone, loose = shelf.of["Low Tide"]
    shelf.damage(loose)

    def known() -> dict[str, tuple[Any, ...]]:
        with shelf.service.session_factory() as session:
            return {
                row.path: (
                    row.current_fingerprint_id,
                    row.fingerprint_state,
                    row.audio_integrity_state,
                    row.audio_integrity_version,
                    row.audio_integrity_findings,
                )
                for row in session.scalars(select(InventoryRecordModel))
                if row.path in {str(main), str(phone), str(loose)}
            }

    before = known()
    result = shelf.remove(shelf.chosen("Low Tide"))
    assert known()[str(phone)][0] is None
    shelf.undo(result)
    assert known() == before
    # The group is there again, with the same copies.
    assert len(shelf.chosen("Low Tide").goes) == 2


def test_a_pause_gives_the_room_of_the_later_copies_back(shelf: Shelf) -> None:
    from tests.ui.test_v0863_recovery_recheck_ui import _reservations

    groups = [shelf.chosen(song) for song in SONGS]
    seen: list[int] = []
    result = shelf.remove(
        *groups,
        progress=lambda done, _total, _words: seen.append(done),
        is_cancelled=lambda: bool(seen),
    )
    assert (result["files_removed"], result["not_started_count"]) == (2, 2)
    # Only what was copied takes room in the recovery folder now.
    assert sum(files for _until, files, _bytes in _reservations(shelf.base / "Recovery")) <= 2
