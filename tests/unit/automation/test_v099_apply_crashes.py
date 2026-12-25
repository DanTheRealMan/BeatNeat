"""0.9.9: the program ends at any step of an Apply that moves songs a local playlist names.

After the next start every line of the playlist names a file that is there, nothing needs a
person, no prepared copy is left, and the same change works again. For Library > Artist names,
an album Apply in Review and an Apply of one song. Synthetic songs, names and playlists only.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from shutil import copy2
from typing import Any, Protocol

import pytest
from tests.unit.automation.test_v099_artist_names_playlists import Library

import beatneat.application.file_recovery as file_recovery
import beatneat.application.metadata_mutation as metadata_mutation
from beatneat.application import playlist_file_transactions
from beatneat.application.companion_files import CompanionFileError
from beatneat.application.transaction_recovery import (
    TransactionRecoverySummary,
    recover_media_transactions,
)
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.artist_name_operations import (
    ArtistNameOperations,
    invalidate_artist_name_model_cache,
)
from beatneat.automation.service import AutomationService
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.identification import CandidateProposal


class Crash(BaseException):
    """The program ends."""


CUTS = (
    "song_backup",
    "half_a_playlist_copy",
    "one_playlist_copy",
    "one_and_a_half_playlist_copies",
    "playlist_copies",
    "half_a_song_copy",
    "song_copy",
    "PREPARED",
    "PROMOTION_INTENT",
    "song_in_place",
    "TARGET_PROMOTED",
    "SOURCE_REMOVAL_INTENT",
    "playlist_taken_away",
    "playlist_in_place",
    "old_song_gone",
    "FILESYSTEM_COMMITTED",
    "COMMITTED",
)


@contextmanager
def program_ends(monkeypatch: pytest.MonkeyPatch, cut: str, song: int) -> Iterator[None]:
    """The program ends at ``cut`` of the ``song``-th song that is written (one-based)."""

    calls = {"count": 0}

    def after(whole: Callable[..., Any], number: int) -> Callable[..., Any]:
        def run(*args: Any, **kwargs: Any) -> Any:
            result = whole(*args, **kwargs)
            calls["count"] += 1
            if calls["count"] == number:
                raise Crash
            return result

        return run

    transactions: Any = playlist_file_transactions
    mutation: Any = metadata_mutation
    write_new = transactions._write_new
    stage_song = mutation.stage_id3_copy
    append = FileTransactionEventStore.append
    copies = {"half_a_playlist_copy": 1, "one_and_a_half_playlist_copies": 2}

    def half_a_copy(path: Path, data: bytes, **kwargs: Any) -> Any:
        if path.suffix != ".part":
            return write_new(path, data, **kwargs)
        calls["count"] += 1
        if calls["count"] == copies[cut]:
            path.write_bytes(data[: len(data) // 2])
            raise Crash
        return write_new(path, data, **kwargs)

    def one_copy(path: Path, data: bytes, **kwargs: Any) -> Any:
        written = write_new(path, data, **kwargs)
        if path.suffix == ".part":
            raise Crash
        return written

    def half_a_song(source: Path, destination: Path, *args: Any, **kwargs: Any) -> Any:
        calls["count"] += 1
        if calls["count"] == song:
            whole = source.read_bytes()
            destination.write_bytes(whole[: len(whole) // 2])
            raise Crash
        return stage_song(source, destination, *args, **kwargs)

    def journal(self: FileTransactionEventStore, *args: Any, **kwargs: Any) -> Any:
        wanted = "FILESYSTEM_COMMITTED" if cut == "old_song_gone" else cut
        here = kwargs.get("event_type") == wanted and kwargs["transaction_kind"] == "file_apply"
        calls["count"] += here
        if here and calls["count"] == song and cut == "old_song_gone":
            raise Crash
        event = append(self, *args, **kwargs)
        if here and calls["count"] == song:
            raise Crash
        return event

    with monkeypatch.context() as scoped:
        if cut in copies:
            scoped.setattr(transactions, "_write_new", half_a_copy)
        elif cut == "one_playlist_copy":
            scoped.setattr(transactions, "_write_new", one_copy)
        elif cut == "playlist_copies":
            whole = transactions.prepare_review_playlist_swaps

            def prepared(*args: Any, **kwargs: Any) -> Any:
                if swaps := whole(*args, **kwargs):
                    raise Crash
                return swaps

            scoped.setattr(transactions, "prepare_review_playlist_swaps", prepared)
            if hasattr(mutation, "prepare_review_playlist_swaps"):
                scoped.setattr(mutation, "prepare_review_playlist_swaps", prepared)
        elif cut == "half_a_song_copy":
            scoped.setattr(mutation, "stage_id3_copy", half_a_song)
        elif cut in {"song_backup", "song_copy", "song_in_place"}:
            name = {
                "song_backup": "_create_or_reuse_verified_backup",
                "song_copy": "stage_id3_copy",
                "song_in_place": "_promote_without_replace",
            }[cut]
            scoped.setattr(mutation, name, after(getattr(mutation, name), song))
        elif cut == "playlist_taken_away":

            def never(*_args: Any, **_kwargs: Any) -> Any:
                raise Crash

            scoped.setattr(transactions, "_publish_and_verify", never)
        elif cut == "playlist_in_place":
            scoped.setattr(
                transactions,
                "publish_playlist_swap",
                after(transactions.publish_playlist_swap, 1),
            )
        else:
            scoped.setattr(FileTransactionEventStore, "append", journal)
        with pytest.raises(Crash):
            yield


class Change(Protocol):
    """One Apply that moves songs a playlist names."""

    service: AutomationService
    root: Path
    playlist: Path
    songs: list[Path]

    def write(self) -> Callable[[], Any]:
        """Preview and write it. Returns its Undo."""


class _ArtistNames:
    def __init__(self, base: Path) -> None:
        self.library = Library(base, 3)
        self.service, self.root = self.library.service, self.library.root
        self.songs = self.library.old
        self.playlist = self.library.playlist("Mix.m3u8", [*self.songs, self.songs[0]])
        self.library.check()

    def write(self) -> Callable[[], Any]:
        result = self.library.write(self.library.preview())
        assert result["file_count"] == len(self.songs)
        return lambda: self.library.undo(result)


class _Review:
    """An album Apply of three songs in Review, or an Apply of one song."""

    def __init__(self, base: Path, songs: int) -> None:
        seed = seed_synthetic_uat(base / "mp3-cleaner-uat-apply-crash")
        self.root = seed.source_path.parent
        self.songs = [seed.source_path]
        if songs > 1:  # the seed's own proposal can't be renewed, so an album has copies of it
            self.songs = [self.root / f"Source {number}.mp3" for number in range(1, songs + 1)]
            for song in self.songs:
                copy2(seed.source_path, song)
        self.playlist = self.root / "Mix.m3u8"
        lines = ["#EXTM3U", *(song.name for song in (*self.songs, self.songs[0]))]
        self.playlist.write_bytes("\r\n".join(lines).encode())
        self.service = AutomationService.open(seed.app_paths)
        self.candidates = [seed.candidate_id] if songs == 1 else []
        if songs > 1:
            self.service.scan(selected_files=self.songs)
        self.service.update_settings(
            {"path_update_mode": "standardized", "naming_template": "{artist} - {title}.mp3"}
        )
        self.approved = False

    def _approve(self) -> None:
        """The one song keeps its approval. An album's songs that went back need a new one."""

        if len(self.songs) > 1:
            with self.service.session_factory.begin() as session:
                reviews = IdentificationReviewRepository(session)
                self.candidates = [
                    reviews.replace_candidates(song, (_proposal(number),))[0].id
                    for number, song in enumerate(self.songs, 1)
                ]
        elif self.approved:
            return
        for song, candidate_id in zip(self.songs, self.candidates, strict=True):
            self.service.approve(song, candidate_id)
        self.approved = True

    def write(self) -> Callable[[], Any]:
        self._approve()
        if len(self.songs) == 1:
            subject = (self.songs[0], self.candidates[0])
            preview = self.service.preview_review_apply(*subject)
            receipt = self.service.execute_review_apply(*subject, **_confirmed(preview))
            return lambda: self.service.undo_review_apply(receipt["operation_id"])
        selections = [
            {"path": str(song), "candidate_id": candidate_id}
            for song, candidate_id in zip(self.songs, self.candidates, strict=True)
        ]
        preview = self.service.preview_bulk_review_apply(selections)
        receipt = self.service.execute_bulk_review_apply(selections, **_confirmed(preview))
        return lambda: self.service.undo_bulk_review_apply(receipt["operation_id"])


def _confirmed(preview: dict[str, Any]) -> dict[str, Any]:
    names = ("confirmation_id", "source_removal_confirmation_id")
    return {name: preview[name] for name in names}


def _proposal(number: int) -> CandidateProposal:
    return CandidateProposal(
        provider="synthetic",
        provider_recording_id=f"recording-{number}",
        provider_release_id=f"release-{number}",
        title=f"Reviewed track {number}",
        artist="Test artist",
        album="Test album",
        release_group_id=f"release-group-{number}",
        release_date="2026-01-01",
        original_release_date="2026-01-01",
        edition="Synthetic edition",
        source_url=None,
        confidence_score=0.98,
        rank=1,
        query_summary="Synthetic Review playlist test",
        retrieved_at=datetime.now(UTC),
    )


@pytest.fixture(autouse=True)
def _fresh(monkeypatch: pytest.MonkeyPatch) -> None:
    invalidate_artist_name_model_cache()
    monkeypatch.setattr(ArtistNameOperations, "verify_delays_seconds", (0.0, 0.0))


@pytest.fixture
def change(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[Change]:
    made: Change = {
        "artist_names": lambda: _ArtistNames(tmp_path),
        "album": lambda: _Review(tmp_path, 3),
        "one_song": lambda: _Review(tmp_path, 1),
    }[request.param]()
    yield made
    made.service.close()


def _wrong_lines(playlist: Path) -> list[str]:
    text = playlist.read_text(encoding="utf-8")
    lines = [line for line in text.splitlines() if line and not line.startswith("#")]
    return [line for line in lines if not (playlist.parent / line).resolve().is_file()]


def _left_copies(root: Path) -> list[str]:
    return [
        path.name
        for path in root.rglob("*")
        if path.is_file() and (path.suffix in {".part", ".tmp"} or ".stage" in path.name)
    ]


def _start_again(change: Change, memo: Path | None = None) -> TransactionRecoverySummary:
    """``memo``: where the program keeps what earlier starts judged, as server and window do."""

    return recover_media_transactions(change.service.session_factory, memo_path=memo)


def _require_settled(change: Change) -> None:
    """Nothing waits for a person, no copy is left and every line names a file."""

    assert _wrong_lines(change.playlist) == []
    assert change.service.recovery_attention()["items"] == []
    assert _left_copies(change.root) == []
    assert len({song.is_file() for song in change.songs}) == 1


def _require_it_works_again(change: Change, before: bytes) -> None:
    if not change.songs[0].is_file():  # the interrupted Apply was finished
        return
    assert change.playlist.read_bytes() == before
    undo = change.write()
    assert _wrong_lines(change.playlist) == []
    assert not any(song.is_file() for song in change.songs)
    undo()
    assert change.playlist.read_bytes() == before
    assert all(song.is_file() for song in change.songs) and _left_copies(change.root) == []


@pytest.mark.parametrize("change", ["artist_names", "album", "one_song"], indirect=True)
@pytest.mark.parametrize("cut", CUTS)
def test_every_line_is_right_after_the_program_ended_in_the_last_song(
    change: Change, monkeypatch: pytest.MonkeyPatch, cut: str
) -> None:
    before = change.playlist.read_bytes()
    with program_ends(monkeypatch, cut, len(change.songs)):
        change.write()
    _start_again(change)
    _require_settled(change)
    _require_it_works_again(change, before)


@pytest.mark.parametrize("change", ["artist_names", "album"], indirect=True)
@pytest.mark.parametrize("cut", ["song_backup", "half_a_song_copy", "song_copy", "PREPARED"])
def test_every_line_is_right_after_the_program_ended_in_an_earlier_song(
    change: Change, monkeypatch: pytest.MonkeyPatch, cut: str
) -> None:
    before = change.playlist.read_bytes()
    with program_ends(monkeypatch, cut, 2):
        change.write()
    _start_again(change)
    _require_settled(change)
    _require_it_works_again(change, before)


@pytest.mark.parametrize("change", ["artist_names", "album"], indirect=True)
@pytest.mark.parametrize("cut", ["playlist_copies", "half_a_song_copy", "song_copy"])
@pytest.mark.parametrize("by_hand", [True, False])
def test_a_song_an_older_version_left_waiting_is_settled(
    change: Change, monkeypatch: pytest.MonkeyPatch, cut: str, by_hand: bool
) -> None:
    """Up to 0.9.8 the song waited for a person, and nothing could settle it."""

    before = change.playlist.read_bytes()
    with program_ends(monkeypatch, cut, len(change.songs)):
        change.write()
    with monkeypatch.context() as older:

        def refuse(*_args: Any, **_kwargs: Any) -> Any:
            raise CompanionFileError("An intent alone cannot identify the copy.")

        older.setattr(file_recovery, "unrecorded_playlist_stages", refuse)
        _start_again(change)
    waiting = change.service.recovery_attention()["items"]
    assert {item["category"] for item in waiting} == {"batch", "file"}
    assert _left_copies(change.root) != []
    if by_hand:  # Check and resolve settles the song; its group goes back with its own Undo
        song, group = (
            next(item["operation_id"] for item in waiting if item["category"] == category)
            for category in ("file", "batch")
        )
        assert change.service.reconcile_recovery_attention([song])["reconciled"] == 1
        assert change.service.reconcile_recovery_attention([group])["blocked"] == 1
        plan = change.service.preview_stopped_batch_undo(group)
        change.service.execute_stopped_batch_undo(group, plan["confirmation_id"])
    else:
        _start_again(change)
    _require_settled(change)
    assert all(song.is_file() for song in change.songs) and change.playlist.read_bytes() == before


@pytest.mark.parametrize("change", ["artist_names", "album", "one_song"], indirect=True)
@pytest.mark.parametrize(
    "cut", ["half_a_song_copy", "PREPARED", "PROMOTION_INTENT", "TARGET_PROMOTED"]
)
def test_a_playlist_edited_after_the_crash_keeps_its_new_line(
    change: Change, monkeypatch: pytest.MonkeyPatch, cut: str
) -> None:
    """Up to the step that publishes the playlist, nothing of it was changed yet."""

    before = change.playlist.read_bytes()
    with program_ends(monkeypatch, cut, len(change.songs)):
        change.write()
    edited = before + b"\r\n#A note of mine"
    change.playlist.write_bytes(edited)
    _start_again(change)
    _require_settled(change)
    assert change.playlist.read_bytes() == edited
    assert all(song.is_file() for song in change.songs)


@pytest.mark.parametrize("change", ["one_song"], indirect=True)
@pytest.mark.parametrize("cut", ["PREPARED", "PROMOTION_INTENT", "TARGET_PROMOTED"])
@pytest.mark.parametrize("saved", [True, False])
def test_an_interrupted_undo_leaves_a_playlist_saved_since(
    change: Change, monkeypatch: pytest.MonkeyPatch, cut: str, saved: bool
) -> None:
    undo = change.write()
    written = change.playlist.read_bytes()
    append = FileTransactionEventStore.append

    def journal(self: FileTransactionEventStore, *args: Any, **kwargs: Any) -> Any:
        event = append(self, *args, **kwargs)
        if (kwargs["transaction_kind"], kwargs["event_type"]) == ("file_undo", cut):
            raise Crash
        return event

    with monkeypatch.context() as scoped:
        scoped.setattr(FileTransactionEventStore, "append", journal)
        with pytest.raises(Crash):
            undo()
    if saved:
        change.playlist.write_bytes(written + b"\r\n#A note of mine")
    else:
        change.playlist.unlink()
    _start_again(change)
    if saved:
        _require_settled(change)
        assert change.playlist.read_bytes() == written + b"\r\n#A note of mine"
    assert change.playlist.exists() == saved
    assert change.service.recovery_attention()["items"] == [] == _left_copies(change.root)
    assert not any(song.exists() for song in change.songs)


@pytest.mark.parametrize("change", ["artist_names", "one_song"], indirect=True)
def test_a_file_that_is_not_a_prepared_copy_is_never_removed(
    change: Change, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = change.playlist.read_bytes()
    with program_ends(monkeypatch, "playlist_copies", len(change.songs)):
        change.write()
    copies = [path for path in change.root.rglob("*") if path.suffix == ".part"]
    assert len(copies) == 2
    copies[0].write_bytes(b"#EXTM3U\r\nanother file\r\n")
    _start_again(change)
    assert copies[0].read_bytes() == b"#EXTM3U\r\nanother file\r\n"
    assert change.playlist.read_bytes() == before
    waiting = change.service.recovery_attention()["items"]
    assert any(item["category"] == "file" for item in waiting)
    copies[0].unlink()  # the person moved it away
    _start_again(change)
    assert change.service.recovery_attention()["items"] == []
    assert _left_copies(change.root) == []
