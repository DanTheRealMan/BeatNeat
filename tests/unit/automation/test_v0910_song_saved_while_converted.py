"""0.9.10: another program saves a song while BeatNeat converts it.

That song stays as the program saved it, and nothing of its conversion waits: the other songs of
the run are converted, their Undo goes through, and the playlist is free. Synthetic songs only.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from contextlib import closing
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from tests.unit.application.lossless_conversion_support import write_wav

from beatneat.application import format_conversion_transactions as conversions
from beatneat.application import lossless_conversion
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.application.uat_seed import UatSeedResult, seed_synthetic_uat
from beatneat.audio.lossless_codec import FfmpegCodec
from beatneat.automation.service import AutomationService
from beatneat.db.format_conversion_repository import FormatConversionPlaylistStore
from beatneat.db.lossless_conversion_repository import LosslessConversionEventStore
from beatneat.db.plex_repair_journal import NewJournalEvent, RepairJournal

BEFORE = b"#EXTM3U\nOne.wav\nTwo.wav\nThree.wav\n"
MINE = b"saved by another program"


class Library:
    def __init__(self, service: AutomationService, folder: Path) -> None:
        self.service, self.folder = service, folder
        self.songs = [folder / f"{name}.wav" for name in ("One", "Two", "Three")]
        for song in self.songs:
            write_wav(song)
        self.audio = [song.read_bytes() for song in self.songs]
        self.playlist = folder / "Evening.m3u8"
        self.playlist.write_bytes(BEFORE)

    def save_the_second(self) -> None:
        self.songs[1].write_bytes(self.audio[1] + MINE)

    def convert(self) -> dict[str, dict[str, Any]]:
        request = {"scope": {"paths": list(map(str, self.songs))}, "location": "replace"}
        preview = self.service.invoke("library.convert_formats.preview", {"request": request})
        run = self.service.invoke(
            "library.convert_formats.execute", {"confirmation_id": preview["confirmation_id"]}
        )
        if run["status"] != "completed":
            run = self.service.get_operation_run(run["run_id"], wait_seconds=30)
        return {Path(item["scope"]).stem: item for item in run["result"]["items"]}

    def hidden(self) -> list[str]:
        return sorted(path.name for path in self.folder.glob(".*"))

    def attention(self) -> list[dict[str, Any]]:
        listed = self.service.invoke("history.recovery_attention", {"limit": 9})
        assert listed["count"] == len(listed["items"])
        return list(listed["items"])

    def start(self) -> None:
        recover_media_transactions(self.service.session_factory)

    def lines(self) -> list[str]:
        return self.playlist.read_text(encoding="utf-8").split()[1:]

    def check_nothing_waits(self) -> None:
        assert self.songs[1].read_bytes() == self.audio[1] + MINE
        assert not self.hidden() and not self.attention()

    def undo_the_others(self, operation: str, ids: Sequence[str]) -> None:
        for operation_id in ids:
            self.service.invoke(operation, {"operation_id": operation_id})
        self.check_nothing_waits()
        one, _two, three = self.songs
        assert (one.read_bytes(), three.read_bytes()) == (self.audio[0], self.audio[2])
        assert self.playlist.read_bytes() == BEFORE


@pytest.fixture
def seed(tmp_path: Path) -> UatSeedResult:
    if not FfmpegCodec().availability().available:  # pragma: no cover
        pytest.skip("FFmpeg and FFprobe are required for synthetic conversion.")
    return seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-saved-meanwhile")


@pytest.fixture
def library(seed: UatSeedResult) -> Iterator[Library]:
    with closing(AutomationService.open(seed.app_paths)) as service:
        service.update_settings(
            {"lossless_conversion_enabled": True, "lossless_conversion_replace_originals": True}
        )
        yield Library(service, seed.media_directory)


def _saved_at(library: Library, patch: pytest.MonkeyPatch, step: str) -> None:
    """Another program saves the second song right after its conversion wrote this step."""

    append, append_with_lists = RepairJournal.append, FormatConversionPlaylistStore.append

    def saving(real: Callable[..., Any]) -> Callable[..., Any]:
        def write(self: Any, event: NewJournalEvent, *values: Any, **options: Any) -> Any:
            done = real(self, event, *values, **options)
            if event.event_type == step and Path(event.scope).stem == "Two":
                library.save_the_second()
            return done

        return write

    patch.setattr(RepairJournal, "append", saving(append))
    patch.setattr(FormatConversionPlaylistStore, "append", saving(append_with_lists))


FORMAT_UNDO = "library.convert_formats.undo"


@pytest.mark.parametrize("step", ["STARTED", "STAGED"])
def test_a_conversion_ends_without_the_song(
    library: Library, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    with monkeypatch.context() as patch:
        _saved_at(library, patch, step)
        items = library.convert()

    assert [items[name]["state"] for name in ("One", "Two", "Three")] == [
        "COMMITTED",
        "FAILED",
        "COMMITTED",
    ], [item["message"] for item in items.values()]
    library.check_nothing_waits()
    assert library.lines() == ["One.flac", "Two.wav", "Three.flac"]
    library.start()
    library.check_nothing_waits()
    library.undo_the_others(FORMAT_UNDO, [items["Three"]["id"], items["One"]["id"]])


def _left_by_an_earlier_version(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> dict[str, dict[str, Any]]:
    """What 0.9.9 leaves: the conversion needs recovery, with its hidden files. Its playlist is
    held, so the third song was not converted."""

    with monkeypatch.context() as patch:
        _saved_at(library, patch, "STAGED")
        patch.setattr(conversions._Now, "changed_meanwhile", property(lambda _now: False))
        items = library.convert()
    assert items["Two"]["state"] == "RECOVERY_REQUIRED" and library.hidden()
    return items


def test_one_that_hangs_since_an_earlier_version_ends_with_the_next_start(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    items = _left_by_an_earlier_version(library, monkeypatch)

    library.start()

    library.check_nothing_waits()
    assert library.lines() == ["One.flac", "Two.wav", "Three.wav"]
    library.undo_the_others(FORMAT_UNDO, [items["One"]["id"]])


def test_one_that_hangs_since_an_earlier_version_ends_with_the_first_undo(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    items = _left_by_an_earlier_version(library, monkeypatch)

    library.undo_the_others(FORMAT_UNDO, [items["One"]["id"]])


def test_a_stop_while_it_settles_leaves_nothing(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    """BeatNeat ends right after the hidden new file left, before the journal has the end."""

    class Stopped(BaseException):
        pass

    def stopped(*_values: Any, **_options: Any) -> None:
        raise Stopped

    _left_by_an_earlier_version(library, monkeypatch)
    with monkeypatch.context() as patch:
        patch.setattr(conversions, "discard_prepared_playlist_swaps", stopped)
        with pytest.raises(Stopped):
            library.start()
    # The other program saves once more, or takes its file away: the choice stays with it.
    library.songs[1].unlink()

    library.start()

    assert not library.hidden() and not library.attention()
    assert not library.songs[1].exists()


def test_what_no_start_can_settle_is_in_the_recovery_list(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    items = _left_by_an_earlier_version(library, monkeypatch)
    song = library.songs[1]
    song.unlink()
    song.mkdir()  # not a song that BeatNeat can read, nor a free place

    library.start()

    (waiting,) = library.attention()
    assert waiting["operation_id"] == items["Two"]["id"]
    assert waiting["transaction_kind"] == "format_conversion"
    assert str(song) in waiting["detail"]
    answer = library.service.invoke(
        "history.recovery_attention.reconcile", {"operation_ids": [items["Two"]["id"]]}
    )
    assert answer["blocked"] == 1 and answer["reconciled"] == 0
    with pytest.raises(ValueError, match="needs recovery"):
        library.service.invoke(
            "history.recovery_attention.check", {"operation_id": items["Two"]["id"]}
        )


@pytest.mark.parametrize("after", ["STARTED", "VERIFIED", "PROMOTED", "ORIGINAL_RECOVERY_INTENT"])
def test_the_older_conversion_ends_beside_the_song(
    library: Library, monkeypatch: pytest.MonkeyPatch, after: str
) -> None:
    real = LosslessConversionEventStore.append

    def append(self: Any, **event: Any) -> Any:
        done = real(self, **event)
        if event["event_type"] == after and Path(event["source_path"]).stem == "Two":
            library.save_the_second()
        return done

    paths = library.songs
    preview = library.service.preview_lossless_conversion(paths)
    with monkeypatch.context() as patch:
        patch.setattr(LosslessConversionEventStore, "append", append)
        items = library.service.execute_lossless_conversion(
            paths, confirmation_id=preview["confirmation_id"]
        )["items"]

    library.start()
    library.check_nothing_waits()
    assert library.lines() == ["One.flac", "Two.wav", "Three.flac"]
    ids = [item["operation_id"] for item in items if item["outcome"] == "converted"]
    assert len(ids) == (2 if after == "STARTED" else 3)
    library.undo_the_others("library.convert_lossless.undo", ids[::-1])
    assert not library.songs[1].with_suffix(".flac").exists()


def test_an_older_conversion_that_waits_for_a_person_is_in_the_recovery_list(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Stopped(BaseException):
        pass

    real = LosslessConversionEventStore.append

    def append(self: Any, **event: Any) -> Any:
        done = real(self, **event)
        if event["event_type"] == "ORIGINAL_RECOVERY_INTENT":
            raise Stopped
        return done

    paths = library.songs[1:2]
    preview = library.service.preview_lossless_conversion(paths)
    with monkeypatch.context() as patch:
        patch.setattr(LosslessConversionEventStore, "append", append)
        with pytest.raises(Stopped):
            library.service.execute_lossless_conversion(
                paths, confirmation_id=preview["confirmation_id"]
            )
    made = library.songs[1].with_suffix(".flac")
    made.write_bytes(made.read_bytes() + MINE)
    library.songs[1].unlink()
    library.start()
    assert not library.attention()  # it can still be at work

    monkeypatch.setattr(lossless_conversion, "_AT_WORK", timedelta(0))

    (waiting,) = library.attention()
    assert waiting["transaction_kind"] == "lossless_conversion"
    assert str(made) in waiting["detail"]
