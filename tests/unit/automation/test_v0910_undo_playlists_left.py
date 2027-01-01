"""0.9.10: an Undo decides about each playlist by itself.

A playlist that something else saved since stays as it is and is named, on the page, in Activity
and in the API. The others get their lines back, and so does the song. Synthetic songs only.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from shutil import copy2
from typing import Any

import pytest
from tests.unit.application.lossless_conversion_support import write_wav

from beatneat.application import playlist_file_transactions as transactions
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.application.uat_seed import UatSeedResult, seed_synthetic_uat
from beatneat.audio.lossless_codec import FfmpegCodec
from beatneat.automation.service import AutomationService
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.identification import CandidateProposal

OPTIONS = {"path_update_mode": "standardized", "naming_template": "{artist} - {title}.mp3"}
KINDS = ["apply", "group", "rename", "format", "lossless"]
ANOTHER = b"#EXTM3U\r\nAnother track.mp3\r\n"


class Crash(BaseException):
    """The program ends here: nothing after it runs."""


@dataclass
class Change:
    """One change of BeatNeat to a song that two playlists name."""

    service: AutomationService
    source: Path
    audio: bytes
    before: dict[Path, bytes]
    after: dict[Path, bytes]
    undo: Callable[[], dict[str, Any]]

    @property
    def playlists(self) -> list[Path]:
        return list(self.before)

    def copies(self) -> list[Path]:
        """What an Undo prepares beside a playlist. Nothing of it may stay."""

        return sorted(self.source.parent.rglob("*.part"))


@pytest.fixture
def seed(tmp_path: Path) -> UatSeedResult:
    return seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-playlists-left")


@pytest.fixture
def service(seed: UatSeedResult) -> Iterator[AutomationService]:
    with closing(AutomationService.open(seed.app_paths)) as opened:
        yield opened


def _playlists(source: Path) -> dict[Path, bytes]:
    before = {
        source.with_name("Edited.m3u8"): f"#EXTM3U\r\n{source.name}\r\n".encode(),
        source.with_name("Kept.m3u8"): f"{source.name}\n# mine\n".encode(),
    }
    for playlist, data in before.items():
        playlist.write_bytes(data)
    return before


def _approved(service: AutomationService, source: Path, candidate: str) -> dict[str, Any]:
    service.approve(source, candidate)
    preview = service.preview_review_apply(source, candidate, **OPTIONS)
    return service.execute_review_apply(
        source,
        candidate,
        confirmation_id=preview["confirmation_id"],
        source_removal_confirmation_id=preview["source_removal_confirmation_id"],
        **OPTIONS,
    )


def _renamed(service: AutomationService, source: Path) -> dict[str, Any]:
    service.update_settings(OPTIONS)
    preview = service.preview_filename_rename([source])
    return service.execute_filename_rename([source], confirmation_id=preview["confirmation_id"])


def _converted(service: AutomationService, *sources: Path) -> list[dict[str, Any]]:
    scope = {"scope": {"paths": list(map(str, sources))}, "location": "replace"}
    preview = service.invoke("library.convert_formats.preview", {"request": scope})
    run = service.invoke(
        "library.convert_formats.execute", {"confirmation_id": preview["confirmation_id"]}
    )
    if run["status"] != "completed":
        run = service.get_operation_run(run["run_id"], wait_seconds=30)
    return run["result"]["items"]


def _candidate() -> CandidateProposal:
    return CandidateProposal(
        provider="synthetic",
        provider_recording_id="other-recording",
        provider_release_id="other-release",
        title="Other reviewed song",
        artist="Test artist",
        album="Test album",
        release_group_id="other-release-group",
        release_date="2026-01-01",
        original_release_date="2026-01-01",
        edition="Synthetic edition",
        source_url=None,
        confidence_score=0.98,
        rank=1,
        query_summary="Synthetic playlist test",
        retrieved_at=datetime.now(UTC),
    )


def _undo_of(
    kind: str, service: AutomationService, seed: UatSeedResult, source: Path
) -> Callable[[], dict[str, Any]]:
    if kind == "apply":
        done = _approved(service, source, seed.candidate_id)["operation_id"]
        return lambda: service.undo_review_apply(done)
    if kind == "group":
        other = source.with_name("Other source.mp3")
        copy2(source, other)
        service.scan(selected_files=[other])
        with service.session_factory.begin() as session:
            candidates = IdentificationReviewRepository(session)
            second = candidates.replace_candidates(other, (_candidate(),))[0].id
        service.approve(source, seed.candidate_id)
        service.approve(other, second)
        service.update_settings(OPTIONS)
        chosen = [
            {"path": str(source), "candidate_id": seed.candidate_id},
            {"path": str(other), "candidate_id": second},
        ]
        preview = service.preview_bulk_review_apply(chosen)
        done = service.execute_bulk_review_apply(
            chosen,
            confirmation_id=preview["confirmation_id"],
            source_removal_confirmation_id=preview["source_removal_confirmation_id"],
        )["operation_id"]
        return lambda: service.undo_bulk_review_apply(done)
    if kind == "rename":
        done = _renamed(service, source)["operation_id"]
        return lambda: service.undo_filename_rename(done)
    if kind == "format":
        done = _converted(service, source)[0]["id"]
        return lambda: service.invoke("library.convert_formats.undo", {"operation_id": done})
    service.update_settings(
        {"lossless_conversion_enabled": True, "lossless_conversion_replace_originals": True}
    )
    preview = service.preview_lossless_conversion([source])
    done = service.execute_lossless_conversion(
        [source], confirmation_id=preview["confirmation_id"]
    )["items"][0]["operation_id"]
    return lambda: service.invoke("library.convert_lossless.undo", {"operation_id": done})


@pytest.fixture(params=KINDS)
def kind(request: pytest.FixtureRequest) -> str:
    if (
        request.param in {"format", "lossless"}
        and not FfmpegCodec().availability().available  # pragma: no cover
    ):
        pytest.skip("FFmpeg and FFprobe are required for synthetic conversion.")
    return str(request.param)


@pytest.fixture
def change(kind: str, service: AutomationService, seed: UatSeedResult) -> Change:
    source = seed.source_path
    if kind in {"format", "lossless"}:
        source = seed.media_directory / "Track.wav"
        write_wav(source)
    audio, before = source.read_bytes(), _playlists(source)
    undo = _undo_of(kind, service, seed, source)
    after = {playlist: playlist.read_bytes() for playlist in before}
    assert not source.exists()
    assert all(after[playlist] != data for playlist, data in before.items())
    return Change(service, source, audio, before, after, undo)


def _named(
    change: Change, edited: Path, code: str = "playlist_changed", *, again: bool = False
) -> None:
    """Activity and the API name the playlist that stays, and only that one. ``again``: a start took
    the first Undo back, and that has a row of its own with BeatNeat's copy of the playlist."""

    rows = change.service.invoke("history.activity", {"limit": 50})["entries"]
    found = [
        track
        for row in rows
        if not (again and row["source"] == "playlist_file")
        for track in change.service.invoke("history.activity.detail", {"key": row["key"]})["tracks"]
        if track["path"] in {str(playlist) for playlist in change.playlists}
    ]
    assert [(track["title"], track["path"]) for track in found] == [(edited.name, str(edited))]
    assert ("not in its place" in found[0]["detail"]) == (code == "playlist_missing")


@pytest.mark.parametrize("gone", [False, True], ids=["saved", "deleted"])
def test_only_the_playlist_that_something_else_saved_stays_as_it_is(
    change: Change, kind: str, gone: bool
) -> None:
    edited, kept = change.playlists
    if gone:
        edited.unlink()
    else:
        edited.write_bytes(ANOTHER)
    result = change.undo()
    assert change.source.read_bytes() == change.audio
    assert kept.read_bytes() == change.before[kept]
    assert not edited.exists() if gone else edited.read_bytes() == ANOTHER
    assert result["restored_playlist_paths"] == [str(kept)]
    (left,) = result["playlists_left"]
    code = "playlist_missing" if gone else "playlist_changed"
    assert (left["path"], left["code"]) == (str(edited), code)
    assert left["message"]
    assert not change.copies()
    _named(change, edited, code)


@pytest.mark.parametrize("edit", ["duplicate", "neighbor"])
def test_every_entry_follows_a_path_that_undo_takes_away(change: Change, edit: str) -> None:
    edited, kept = change.playlists
    written = change.after[edited]
    outside = written + (written if edit == "duplicate" else b"other.mp3\n")
    edited.write_bytes(outside)
    result = change.undo()
    assert edited.read_bytes() == outside.replace(
        written.splitlines()[1], change.source.name.encode()
    )
    assert kept.read_bytes() == change.before[kept]
    assert change.source.read_bytes() == change.audio
    assert set(result["restored_playlist_paths"]) == {str(edited), str(kept)}
    (left,) = result["playlists_left"]
    assert (left["path"], left["code"]) == (str(edited), "playlist_own_lines")
    assert "Activity" in left["message"]
    assert not change.copies()


def test_an_undo_with_every_playlist_as_it_was_names_none(change: Change) -> None:
    result = change.undo()
    assert change.source.read_bytes() == change.audio
    assert {path: path.read_bytes() for path in change.before} == change.before
    assert result["restored_playlist_paths"] == [str(path) for path in change.playlists]
    assert "playlists_left" not in result
    assert not change.copies()


def test_every_playlist_can_stay(change: Change) -> None:
    for playlist in change.playlists:
        playlist.write_bytes(ANOTHER)
    result = change.undo()
    assert change.source.read_bytes() == change.audio
    assert all(playlist.read_bytes() == ANOTHER for playlist in change.playlists)
    assert result["restored_playlist_paths"] == []
    assert len(result["playlists_left"]) == 2
    assert not change.copies()


def test_a_playlist_saved_while_the_undo_runs_stays_too(
    change: Change, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The copies are prepared already. The other program is faster than their publication."""

    edited, kept = change.playlists
    leave = transactions.leave_changed_playlists
    saved: list[Path] = []

    def slow(swaps: Any, **options: Any) -> Any:
        if len(swaps) == 2 and not saved:
            saved.append(edited)
            edited.write_bytes(ANOTHER)
        return leave(swaps, **options)

    from beatneat.application import (
        filename_playlist_recovery,
        format_conversion_transactions,
        lossless_conversion,
    )

    for module in (
        transactions,
        filename_playlist_recovery,
        format_conversion_transactions,
        lossless_conversion,
    ):
        monkeypatch.setattr(module, "leave_changed_playlists", slow)
    result = change.undo()
    assert saved
    assert change.source.read_bytes() == change.audio
    assert edited.read_bytes() == ANOTHER
    assert kept.read_bytes() == change.before[kept]
    assert [each["path"] for each in result["playlists_left"]] == [str(edited)]
    assert result["restored_playlist_paths"] == [str(kept)]
    assert not change.copies()


@pytest.mark.parametrize("published", [0, 1], ids=["before", "between"])
def test_a_later_start_finishes_the_undo_and_leaves_what_was_saved_meanwhile(
    change: Change, kind: str, monkeypatch: pytest.MonkeyPatch, published: int
) -> None:
    """The program ends before the first or the second playlist. Then another program saves one."""

    from beatneat.application import filename_playlist_recovery

    publish, align = transactions.publish_playlist_swap, transactions.align_playlist_swap
    done: list[Path] = []

    def stopped(swap: transactions.PlaylistSwap, step: Callable[[], None]) -> None:
        if len(done) == published:
            raise Crash
        step()
        done.append(swap.edit.path)

    def stop(swap: transactions.PlaylistSwap, operation_id: str) -> None:
        stopped(swap, lambda: publish(swap, operation_id))

    def stop_conversion(
        swap: transactions.PlaylistSwap, operation_id: str, *, commit: bool
    ) -> None:
        stopped(swap, lambda: align(swap, operation_id, commit=commit))

    with monkeypatch.context() as scoped:
        if kind in {"format", "lossless"}:
            scoped.setattr(transactions, "align_playlist_swap", stop_conversion)
        else:
            for module in (transactions, filename_playlist_recovery):
                scoped.setattr(module, "publish_playlist_swap", stop)
        with pytest.raises(Crash):
            change.undo()
    edited, kept = change.playlists
    edited.write_bytes(ANOTHER)
    recover_media_transactions(change.service.session_factory)
    assert change.service.recovery_attention()["items"] == []
    again = not change.source.exists()
    if again:  # the start took the Undo back: it can be asked again
        assert kept.read_bytes() == change.after[kept]
        change.undo()
    assert change.source.read_bytes() == change.audio
    assert edited.read_bytes() == ANOTHER
    assert kept.read_bytes() == change.before[kept]
    assert not change.copies()
    _named(change, edited, again=again)


@pytest.mark.parametrize("song", [1, 2])
def test_a_song_that_a_start_tried_again_names_the_playlist_too(
    service: AutomationService, seed: UatSeedResult, monkeypatch: pytest.MonkeyPatch, song: int
) -> None:
    """The program ends before the Undo of a group wrote anything. The next start puts the song
    back with another Undo than the group planned, and Activity still finds what it left."""

    source = seed.source_path
    audio, before = source.read_bytes(), _playlists(source)
    undo = _undo_of("group", service, seed, source)
    after = {playlist: playlist.read_bytes() for playlist in before}
    change = Change(service, source, audio, before, after, undo)
    append = FileTransactionEventStore.append
    prepared: list[Any] = []

    def ends(store: Any, *args: Any, **kwargs: Any) -> Any:
        event = append(store, *args, **kwargs)
        if kwargs["event_type"] == "PREPARED":
            prepared.append(event)
            if len(prepared) == song:
                raise Crash
        return event

    with monkeypatch.context() as scoped:
        scoped.setattr(FileTransactionEventStore, "append", ends)
        with pytest.raises(Crash):
            change.undo()
    edited, kept = change.playlists
    edited.write_bytes(ANOTHER)
    recover_media_transactions(service.session_factory)
    assert service.recovery_attention()["items"] == []
    assert source.read_bytes() == audio
    assert edited.read_bytes() == ANOTHER
    assert kept.read_bytes() == before[kept]
    assert not change.copies()
    _named(change, edited)


@pytest.mark.skipif(os.name != "nt", reason="only Windows refuses a file another program locks")
def test_a_playlist_that_is_in_use_holds_the_undo_back(change: Change) -> None:
    """Its lines would be lost for good: the song has no second Undo."""

    import msvcrt

    edited, kept = change.playlists
    edited.write_bytes(ANOTHER)
    with kept.open("r+b") as stream:
        msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        try:
            with pytest.raises((ValueError, RuntimeError), match="Another program may be using it"):
                change.undo()
        finally:
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
    assert not change.source.exists()
    assert kept.read_bytes() == change.after[kept]
    assert edited.read_bytes() == ANOTHER
    assert not change.copies()
    assert change.undo()["restored_playlist_paths"] == [str(kept)]
    assert change.source.read_bytes() == change.audio


@pytest.mark.parametrize("saved", [False, True], ids=["ours", "saved"])
def test_an_undo_beside_a_newer_change_puts_back_only_its_own_lines(
    kind: str, service: AutomationService, seed: UatSeedResult, saved: bool
) -> None:
    """The order doesn't matter, also when another program saved the playlist since. Then the
    answer names the playlist: its earlier version is in the recovery folder."""

    first = seed.source_path
    second = first.with_name("Second source.mp3")
    if kind in {"format", "lossless"}:
        first, second = (seed.media_directory / f"{name}.wav" for name in ("First", "Second"))
        write_wav(first)
    copy2(first, second)
    if kind not in {"format", "lossless"}:
        service.scan(selected_files=[second])
    playlist = first.with_name("Both.m3u8")
    before = f"{first.name}\n{second.name}\n".encode()
    playlist.write_bytes(before)
    undo_first = _undo_of(kind, service, seed, first)
    between = playlist.read_bytes()
    if kind in {"format", "lossless"}:
        undo_second = _undo_of(kind, service, seed, second)
    else:
        service.update_settings({**OPTIONS, "naming_template": "Other - {title}.mp3"})
        preview = service.preview_filename_rename([second])
        done = service.execute_filename_rename(
            [second], confirmation_id=preview["confirmation_id"]
        )["operation_id"]

        def undo_second() -> dict[str, Any]:
            return service.undo_filename_rename(done)

    after = playlist.read_bytes()
    assert len({before, between, after}) == 3
    theirs = b""
    if saved:
        theirs = b"# theirs\n"
        playlist.write_bytes(after + theirs)
    named = [(str(playlist), "playlist_own_lines")] if saved else []

    def left(answer: dict[str, Any]) -> list[tuple[str, str]]:
        return [(each["path"], each["code"]) for each in answer.get("playlists_left", [])]

    assert left(undo_first()) == named
    first_line, second_line = playlist.read_bytes().splitlines()[:2]
    assert first_line == first.name.encode() and second_line == after.splitlines()[1]
    assert first.exists() and not second.exists()
    assert left(undo_second()) == named
    assert playlist.read_bytes() == before + theirs
    assert first.exists() and second.exists()


def test_the_question_before_the_undo_of_a_rename_tells_both(
    service: AutomationService, seed: UatSeedResult
) -> None:
    before = _playlists(seed.source_path)
    done = _renamed(service, seed.source_path)["operation_id"]
    edited, kept = before
    edited.write_bytes(ANOTHER)
    preview = service.preview_filename_undo(done)
    assert preview["restored_playlist_paths"] == [str(kept)]
    assert [each["path"] for each in preview["playlists_left"]] == [str(edited)]


def test_a_missing_copy_of_a_playlist_still_refuses(change: Change, tmp_path: Path) -> None:
    """Then nobody can tell what the playlist held. Nothing is changed."""

    for copy in tmp_path.rglob("playlists/*"):
        if copy.is_file():
            copy.unlink()
    with pytest.raises((ValueError, RuntimeError)):
        change.undo()
    assert not change.source.exists()
    assert {path: path.read_bytes() for path in change.after} == change.after
