"""0.9.10: one song that was edited since stays converted, and the others of its playlist go back.

The playlist follows exactly the songs that went back. It isn't held afterwards, and none of the
copies that an Undo prepares beside it stays. Synthetic songs only.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from tests.unit.application.lossless_conversion_support import write_wav

from beatneat.application import format_conversion_transactions as conversions
from beatneat.application import playlist_file_transactions as playlists
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.application.uat_seed import UatSeedResult, seed_synthetic_uat
from beatneat.audio.lossless_codec import FfmpegCodec
from beatneat.automation.service import AutomationService
from beatneat.db import format_conversion_repository as repository

NAMES = ("One", "Two", "Three")
BEFORE = b"\xef\xbb\xbf#EXTM3U\r\nOne.wav\r\nTwo.wav\r\nThree.wav\r\nOne.wav\r\n"


class Crash(BaseException):
    """The program ends here: nothing after it runs."""


class Converted:
    """Three songs of one playlist, converted in one run. The second was edited since."""

    def __init__(self, service: AutomationService, folder: Path, kind: str) -> None:
        self.service, self.folder, self.kind = service, folder, kind
        self.songs = [folder / f"{name}.wav" for name in NAMES]
        for song in self.songs:
            write_wav(song)
        self.audio = [song.read_bytes() for song in self.songs]
        self.playlist = folder / "Evening.m3u8"
        self.playlist.write_bytes(BEFORE)
        self.ids = self.convert(*self.songs)
        assert self.playlist.read_bytes() == BEFORE.replace(b".wav", b".flac")
        self.edited = folder / "Two.flac"
        self.whole = self.edited.read_bytes()
        self.edit(self.whole + b"a tag of mine")

    def edit(self, data: bytes) -> None:
        with self.edited.open("r+b") as stream:  # the same file, as a tag editor leaves it
            stream.write(data)
            stream.truncate()

    def convert(self, *songs: Path) -> list[str]:
        if self.kind == "lossless":
            preview = self.service.preview_lossless_conversion(list(songs))
            items = self.service.execute_lossless_conversion(
                list(songs), confirmation_id=preview["confirmation_id"]
            )["items"]
            return [item["operation_id"] for item in items]
        request = {"scope": {"paths": list(map(str, songs))}, "location": "replace"}
        preview = self.service.invoke("library.convert_formats.preview", {"request": request})
        run = self.service.invoke(
            "library.convert_formats.execute", {"confirmation_id": preview["confirmation_id"]}
        )
        if run["status"] != "completed":
            run = self.service.get_operation_run(run["run_id"], wait_seconds=30)
        assert {item["state"] for item in run["result"]["items"]} == {"COMMITTED"}, run
        return [item["id"] for item in run["result"]["items"]]

    def undo(self, number: int) -> str:
        """ "" when the song is back, else what the Undo says."""

        name = "formats" if self.kind == "format" else "lossless"
        try:
            answer = self.service.invoke(
                f"library.convert_{name}.undo", {"operation_id": self.ids[number]}
            )
        except (ValueError, RuntimeError) as error:
            return str(error)
        done = answer.get("outcome") == "undone" or answer.get("state") == "UNDONE"
        return "" if done else str(answer["message"])

    def start(self) -> None:
        recover_media_transactions(self.service.session_factory)

    def copies(self) -> list[str]:
        return sorted(path.name for path in self.folder.glob(".*"))

    def check_the_others_are_back(self) -> None:
        one, two, three = self.songs
        assert (one.read_bytes(), three.read_bytes()) == (self.audio[0], self.audio[2])
        assert not two.exists() and self.edited.read_bytes() == self.whole + b"a tag of mine"
        assert self.playlist.read_bytes() == BEFORE.replace(b"Two.wav", b"Two.flac")
        assert not self.copies()


@pytest.fixture
def seed(tmp_path: Path) -> UatSeedResult:
    if not FfmpegCodec().availability().available:  # pragma: no cover
        pytest.skip("FFmpeg and FFprobe are required for synthetic conversion.")
    return seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-one-stays")


@pytest.fixture(params=["format", "lossless"])
def converted(request: pytest.FixtureRequest, seed: UatSeedResult) -> Iterator[Converted]:
    with closing(AutomationService.open(seed.app_paths)) as service:
        service.update_settings(
            {"lossless_conversion_enabled": True, "lossless_conversion_replace_originals": True}
        )
        yield Converted(service, seed.media_directory, request.param)


def _another(converted: Converted) -> Path:
    """One more song that the playlist names, not converted yet."""

    song = converted.folder / "Five.wav"
    write_wav(song)
    converted.playlist.write_bytes(converted.playlist.read_bytes() + b"Five.wav\r\n")
    return song


@pytest.mark.parametrize("converted", ["lossless"], indirect=True)
@pytest.mark.parametrize("moved", [False, True])
def test_missing_flac_does_not_strand_the_original_or_playlist(
    converted: Converted, moved: bool
) -> None:
    flac = converted.folder / "Three.flac"
    other = converted.folder / "Elsewhere.flac"
    audio = flac.read_bytes()
    if moved:
        flac.rename(other)
    else:
        flac.unlink()
    result = converted.service.invoke(
        "library.convert_lossless.undo", {"operation_id": converted.ids[2]}
    )
    assert result["outcome"] == "undone" and result["new_file_missed"]
    assert "another name" in result["new_file_note"]
    assert converted.songs[2].read_bytes() == converted.audio[2]
    assert converted.playlist.read_bytes() == BEFORE.replace(b".wav", b".flac").replace(
        b"Three.flac", b"Three.wav"
    )
    if moved:
        assert other.read_bytes() == audio


@pytest.mark.parametrize("newer", ["conversion", "removal"])
def test_a_newer_change_of_the_song_itself_is_undone_first(
    converted: Converted, newer: str
) -> None:
    """Before, the original came back beside the newer file, or in place of a removed song."""

    service, flac = converted.service, converted.folder / "Three.flac"
    if newer == "conversion":
        request = {"scope": {"paths": [str(flac)]}, "location": "replace", "target": "alac"}
        plan = service.invoke("library.convert_formats.preview", {"request": request})
        confirmed = {"confirmation_id": plan["confirmation_id"]}
        run = service.invoke("library.convert_formats.execute", confirmed)
        if run["status"] != "completed":
            run = service.get_operation_run(run["run_id"], wait_seconds=30)
        (item,) = run["result"]["items"]
        said = 'converted "Three.flac" to "Three.m4a"'
    else:
        paths = {"paths": [str(flac)]}
        plan = service.invoke("library.delete.preview", paths)
        confirmed = {**paths, "confirmation_id": plan["confirmation_id"]}
        (item,) = service.invoke("library.delete.execute", confirmed)["completed"]
        said = 'removed "Three.flac"'
    before = sorted(path.name for path in converted.folder.iterdir())
    refused = converted.undo(2)
    assert "Undo the newer change first" in refused and said in refused
    assert sorted(path.name for path in converted.folder.iterdir()) == before
    if newer == "conversion":
        service.invoke("library.convert_formats.undo", {"operation_id": item["id"]})
    else:
        removed = {"operation_ids": [item["operation_id"]]}
        plan = service.invoke("library.recovery.restore.preview", removed)
        confirmed = {**removed, "confirmation_id": plan["confirmation_id"]}
        service.invoke("library.recovery.restore.execute", confirmed)
    assert (converted.undo(2), converted.undo(0)) == ("", "")
    converted.check_the_others_are_back()


@pytest.mark.parametrize("order", [(2, 1, 0), (1, 0, 2), (0, 2, 1)], ids=str)
def test_every_other_song_goes_back_and_the_playlist_with_it(
    converted: Converted, order: tuple[int, ...]
) -> None:
    said = {number: converted.undo(number) for number in order}
    assert (said[0], said[2]) == ("", "")
    assert "Two.flac" in said[1] and "changed" in said[1]
    converted.check_the_others_are_back()
    # The playlist is free: another change of it goes through, and so does its Undo.
    (converted.ids[0],) = converted.convert(converted.songs[0])
    assert converted.playlist.read_bytes().count(b"One.flac") == 2
    assert converted.undo(0) == ""
    converted.check_the_others_are_back()
    # Once its edit is taken back, the song goes back, too, and the playlist is as it was.
    converted.edit(converted.whole)
    assert converted.undo(1) == ""
    assert converted.playlist.read_bytes() == BEFORE
    assert [song.read_bytes() for song in converted.songs] == converted.audio
    assert not converted.copies()


def test_only_its_own_lines_change_in_what_something_else_saved(converted: Converted) -> None:
    converted.undo(1)
    mine = converted.playlist.read_bytes() + b"# mine\r\n"
    converted.playlist.write_bytes(mine)
    assert converted.undo(2) == ""
    assert converted.songs[2].exists()
    assert converted.playlist.read_bytes() == mine.replace(b"Three.flac", b"Three.wav") != mine
    assert not converted.copies()


@pytest.mark.parametrize("restored", ["first", "between", "last"])
def test_a_removal_since_can_be_undone_before_or_after(converted: Converted, restored: str) -> None:
    """Each Undo changes only its own lines, so no line is lost in any order."""

    four = converted.folder / "Four.wav"
    write_wav(four)
    with_four = converted.playlist.read_bytes() + b"Four.wav\r\n"
    converted.playlist.write_bytes(with_four)
    service = converted.service
    (five,) = converted.convert(_another(converted))
    service.scan(selected_files=[four])
    paths = {"paths": [str(four)]}
    preview = service.invoke("library.delete.preview", paths)
    confirmation = {"confirmation_id": preview["confirmation_id"]}
    done = service.invoke("library.delete.execute", {**paths, **confirmation})
    converted.ids.append(five)
    assert b"Four.wav" not in converted.playlist.read_bytes()
    removed = {"operation_ids": [item["operation_id"] for item in done["completed"]]}

    def restore() -> None:
        plan = service.invoke("library.recovery.restore.preview", removed)
        result = service.invoke(
            "library.recovery.restore.execute",
            {**removed, "confirmation_id": plan["confirmation_id"]},
        )
        assert "playlists_left" not in result["restored"][0], result

    if restored == "first":
        restore()
    assert (converted.undo(0), converted.undo(2)) == ("", "")
    if restored == "between":
        restore()
    assert converted.undo(3) == ""
    if restored == "last":
        restore()
    assert (
        converted.playlist.read_bytes()
        == with_four.replace(b"Three.flac", b"Three.wav").replace(b"One.flac", b"One.wav")
        + b"Five.wav\r\n"
    )
    assert not converted.copies()


@pytest.mark.parametrize("starts", [0, 1, 2])
def test_a_library_of_an_earlier_version_opens_up(
    converted: Converted, monkeypatch: pytest.MonkeyPatch, starts: int
) -> None:
    """0.9.8 and 0.9.9 left the copies beside the playlist and held it. ``starts``: how often such a
    version started since: the second one no longer looked at the files."""

    if converted.kind == "lossless":
        pytest.skip("This Undo refuses before it prepares anything.")
    with monkeypatch.context() as earlier:
        for name in ("discard_settled_copies", "discard_failed_undo_copies"):
            earlier.setattr(conversions, name, lambda *_arguments: None)
        assert "stays" in converted.undo(1)
        for _ in range(starts):
            converted.start()
    assert len(converted.copies()) == 2
    converted.start()
    assert not converted.copies()
    assert (converted.undo(2), converted.undo(0)) == ("", "")
    converted.check_the_others_are_back()


def test_the_next_undo_opens_it_up_without_a_start(
    converted: Converted, monkeypatch: pytest.MonkeyPatch
) -> None:
    if converted.kind == "lossless":
        pytest.skip("This Undo refuses before it prepares anything.")
    with monkeypatch.context() as earlier:
        earlier.setattr(conversions, "discard_settled_copies", lambda *_arguments: None)
        converted.undo(1)
    assert (converted.undo(2), converted.undo(0)) == ("", "")
    converted.undo(1)
    converted.check_the_others_are_back()


def _ends_at(
    patch: pytest.MonkeyPatch, module: Any, name: str, *, after: bool, turn: int = 1
) -> None:
    real: Callable[..., Any] = getattr(module, name)
    turns: list[int] = []

    def ends(*arguments: Any, **options: Any) -> Any:
        turns.append(1)
        if len(turns) == turn and not after:
            raise Crash
        result = real(*arguments, **options)
        if len(turns) == turn:
            raise Crash
        return result

    patch.setattr(module, name, ends)


@pytest.mark.parametrize("after", [False, True], ids=["before", "after"])
@pytest.mark.parametrize("step", ["prepared", "row", "copy", "second copy"])
def test_the_program_ends_while_an_undo_that_changes_nothing_settles(
    converted: Converted, monkeypatch: pytest.MonkeyPatch, step: str, after: bool
) -> None:
    if converted.kind == "lossless":
        pytest.skip("This Undo refuses before it prepares anything.")
    with monkeypatch.context() as patch:
        if step == "prepared":
            _ends_at(patch, conversions, "prepare_undo_again", after=after)
        elif step == "row":
            _ends_at(patch, conversions.FormatConversionTransactions, "_leave", after=after)
        else:
            turn = 1 if step == "copy" else 2
            real = conversions.discard_settled_copies

            def settle(*arguments: Any) -> None:
                with monkeypatch.context() as inner:
                    _ends_at(inner, playlists, "_discard_exact_stage", after=after, turn=turn)
                    real(*arguments)

            patch.setattr(conversions, "discard_settled_copies", settle)
        with pytest.raises(Crash):
            converted.undo(1)
    converted.start()
    assert (converted.undo(2), converted.undo(0)) == ("", "")
    assert converted.undo(1)
    converted.check_the_others_are_back()


@pytest.mark.parametrize("again", ["a start", "Undo"])
@pytest.mark.parametrize(
    ("name", "after", "turn", "left"),
    [
        ("_write_new", False, 1, 0),
        ("_write_new", True, 1, 1),
        ("_write_new", True, 2, 2),
        ("conversion_playlist_document", False, 1, 2),
        ("conversion_playlist_document", True, 1, 2),
    ],
    ids=["no copy yet", "one copy", "both copies", "before the journal", "in its commit"],
)
def test_the_program_ends_before_the_journal_names_the_copies(
    converted: Converted,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    after: bool,
    turn: int,
    left: int,
    again: str,
) -> None:
    """Nothing has changed yet, and only a note says whose the copies are. The next start removes
    them, and so does the Undo that is asked for again. Before, it was refused for good."""

    with monkeypatch.context() as patch:
        _ends_at(
            patch,
            playlists if name == "_write_new" else repository,
            name,
            after=after,
            turn=turn,
        )
        with pytest.raises(Crash):
            converted.undo(2)
    factory = converted.service.session_factory
    assert len(converted.copies()) == left
    assert repository.noted_undo_copies(factory) == (converted.ids[2],)
    if again == "a start":
        converted.start()
        assert not converted.copies()
        assert repository.noted_undo_copies(factory) == ()
        assert converted.playlist.read_bytes() == BEFORE.replace(b".wav", b".flac")
    assert (converted.undo(2), converted.undo(0)) == ("", "")
    assert repository.noted_undo_copies(factory) == ()
    converted.undo(1)
    converted.check_the_others_are_back()


@pytest.mark.parametrize("marker", ["next", "prior"])
def test_a_file_of_somebody_else_at_the_name_of_a_copy_stays(
    converted: Converted, monkeypatch: pytest.MonkeyPatch, marker: str
) -> None:
    with monkeypatch.context() as patch:
        _ends_at(patch, playlists, "_write_new", after=True, turn=2)
        with pytest.raises(Crash):
            converted.undo(2)
    (theirs,) = (path for path in converted.folder.glob(".*") if f"playlist-{marker}" in path.name)
    theirs.write_bytes(b"Not a playlist of BeatNeat")
    converted.start()
    said = converted.undo(2)
    assert "Check the prepared playlist copy" in said and theirs.name in said
    assert theirs.read_bytes() == b"Not a playlist of BeatNeat"
    assert not converted.songs[2].exists()
    theirs.unlink()
    assert (converted.undo(2), converted.undo(0)) == ("", "")
    converted.undo(1)
    converted.check_the_others_are_back()


@pytest.mark.parametrize("step", ["_retire", "_publish_and_verify"])
@pytest.mark.parametrize("after", [False, True], ids=["before", "after"])
def test_the_program_ends_while_a_song_gets_its_own_lines_back(
    converted: Converted, monkeypatch: pytest.MonkeyPatch, step: str, after: bool
) -> None:
    """The third song stands in the playlist, too, so this Undo writes only its own lines."""

    with monkeypatch.context() as patch:
        _ends_at(patch, playlists, step, after=after)
        with pytest.raises(Crash):
            converted.undo(0)
    converted.start()
    assert converted.songs[0].read_bytes() == converted.audio[0]
    assert converted.playlist.read_bytes() == BEFORE.replace(b"Two.wav", b"Two.flac").replace(
        b"Three.wav", b"Three.flac"
    )
    assert converted.undo(2) == ""
    converted.check_the_others_are_back()


def test_an_undo_that_stopped_in_the_middle_still_holds_its_playlist(
    converted: Converted, monkeypatch: pytest.MonkeyPatch
) -> None:
    with monkeypatch.context() as patch:
        _ends_at(patch, playlists, "_publish_and_verify", after=False)
        with pytest.raises(Crash):
            converted.undo(2)
    assert not converted.playlist.exists()
    assert "needs recovery" in converted.undo(0)
    converted.start()
    assert converted.undo(0) == ""
    converted.check_the_others_are_back()
