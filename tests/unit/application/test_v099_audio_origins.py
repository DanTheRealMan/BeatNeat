"""Which lossless files were made from a lossy one, from the journals alone (no FFmpeg)."""

from __future__ import annotations

import hashlib
import os
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from mutagen.flac import FLAC
from sqlalchemy import select
from tests.lossy_made_fixtures import journal_conversion, undo_conversion
from tests.unit.automation.test_v0761_duplicate_copies import _fingerprint

from beatneat.application.audio_origins import AudioOrigins, FoundOrigin, flac_stream_md5
from beatneat.application.duplicate_copies import AuditSettings
from beatneat.application.intake_inbox import IntakeFile
from beatneat.audio.synthetic_media import mpeg_frames, write_flac, write_wav
from beatneat.automation.intake_operations import _assess, _comparisons, _copy_facts, library_key
from beatneat.automation.playlist_repair_operations import DuplicatePlaylistRepair, Removal
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths, UserSettings
from beatneat.db.lossless_conversion_repository import LosslessConversionEventStore
from beatneat.db.models import InventoryRecordModel
from beatneat.domain.audio_quality import LossyOrigin
from beatneat.domain.duplicate_copies import CopyFacts
from beatneat.domain.duplicate_playlist_target import RetainedCopy


class Shelf:
    """An MP3 file, the FLAC file made from it, and a real FLAC file of the same length."""

    def __init__(self, service: AutomationService, music: Path) -> None:
        self.service, self.music = service, music
        self.source = music / "A" / "Low Tide.mp3"
        self.source.parent.mkdir(parents=True)
        self.source.write_bytes(mpeg_frames(layer=3, frames=40, kbps=320))
        self.made = write_flac(self.source.with_suffix(".flac"), comments={"TITLE": "Low Tide"})
        (music / "B").mkdir()
        self.real = write_flac(music / "B" / "Low Tide.flac", seconds=2.0)
        self.scan()

    def scan(self) -> None:
        self.service.scan(roots=[self.music])

    def origins(self, **options: Any) -> AudioOrigins:
        return AudioOrigins(self.service.session_factory, **options)

    def of(self, path: Path, **options: Any) -> FoundOrigin | None:
        from beatneat.application.duplicate_copies import load_rows

        (row,) = [row for row in load_rows(self.service.session_factory) if Path(row.path) == path]
        return self.origins(**options).of(row)

    def journal(self, **options: Any) -> str:
        return journal_conversion(self.service.session_factory, self.source, self.made, **options)


@pytest.fixture
def shelf(tmp_path: Path) -> Iterator[Shelf]:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    music = tmp_path / "Music"
    music.mkdir()
    service.add_root(music)
    try:
        yield Shelf(service, music)
    finally:
        service.close()


def retag(path: Path) -> None:
    opened: Any = FLAC(str(path))  # type: ignore[no-untyped-call]
    opened["comment"] = "Other words. " * 60
    opened.save()


def test_nothing_is_known_and_nothing_is_opened_without_a_conversion(shelf: Shelf) -> None:
    assert shelf.of(shelf.made, stream_md5=lambda _path: pytest.fail("a file was opened")) is None
    assert shelf.origins().format_class(shelf.made) == "lossless"


def test_a_conversion_from_a_lossy_file_is_known_and_its_undo_forgets_it(shelf: Shelf) -> None:
    entry = shelf.journal()
    found = shelf.of(shelf.made)
    assert found == FoundOrigin(
        LossyOrigin("mp3", 320.0, "cbr", 44_100, sources=(str(shelf.source),))
    )
    assert shelf.of(shelf.real) is None
    origins = shelf.origins()
    assert origins.format_class(shelf.made) == "lossy"
    assert origins.format_class(shelf.real) == "lossless"
    assert origins.format_class(shelf.source) == "lossy"

    undo_conversion(shelf.service.session_factory, entry, shelf.source)
    assert shelf.of(shelf.made) is None


def test_a_conversion_from_a_lossless_file_says_nothing(shelf: Shelf) -> None:
    shelf.journal(lossy=False)
    assert shelf.of(shelf.made) is None


def test_an_older_journal_entry_names_the_source_by_what_the_library_knows(shelf: Shelf) -> None:
    shelf.journal(marked=False)
    found = shelf.of(shelf.made)
    assert found is not None and found.certain
    assert found.origin.codec == "mp3" and round(found.origin.bitrate_kbps or 0) == 320
    # Its source gone, the file is still known; the source no longer competes with it.
    shelf.source.unlink()
    shelf.scan()
    found = shelf.of(shelf.made)
    assert found is not None and found.origin.sources == ()


def test_another_song_in_the_place_of_the_source_is_not_its_source(shelf: Shelf) -> None:
    shelf.journal()
    assert shelf.of(shelf.made).origin.sources == (str(shelf.source),)  # type: ignore[union-attr]
    shelf.source.write_bytes(mpeg_frames(layer=3, frames=90, kbps=192))
    shelf.scan()
    found = shelf.of(shelf.made)
    assert found is not None and found.certain and found.origin.sources == ()
    assert found.origin.bitrate_kbps == 320.0


def test_a_copy_with_other_tags_in_another_folder_is_known_by_its_audio(shelf: Shelf) -> None:
    shelf.journal()
    copy = shelf.music / "C" / "Another name.flac"
    copy.parent.mkdir()
    shutil.copyfile(shelf.made, copy)
    retag(copy)
    shelf.scan()
    assert copy.stat().st_size != shelf.made.stat().st_size
    found = shelf.of(copy)
    assert found is not None and found.certain and found.origin.codec == "mp3"

    # Only a file of the same length is opened, and a real file of that length stays one.
    opened: list[Path] = []

    def read(path: Path | str) -> str | None:
        opened.append(Path(path))
        return flac_stream_md5(path)

    assert shelf.of(shelf.real, stream_md5=read) is None
    assert opened == []


def test_a_changed_file_without_a_mark_is_not_certain(shelf: Shelf) -> None:
    shelf.journal(marked=False)
    retag(shelf.made)
    shelf.scan()
    found = shelf.of(shelf.made)
    assert found is not None and not found.certain
    assert shelf.origins().format_class(shelf.made) == "lossless"


def test_other_tags_from_another_program_leave_a_marked_file_known(shelf: Shelf) -> None:
    shelf.journal()
    retag(shelf.made)
    shelf.scan()
    found = shelf.of(shelf.made)
    assert found is not None and found.certain
    # Without its header nothing tells the change of the tags from another recording.
    unread = shelf.of(shelf.made, stream_md5=lambda _path: None)
    assert unread is not None and not unread.certain


def test_an_unmarked_file_moved_by_another_program_is_known_by_its_size_and_time(
    shelf: Shelf,
) -> None:
    shelf.journal(marked=False)
    moved = shelf.music / "C" / "Another name.flac"
    moved.parent.mkdir()
    shutil.copy2(shelf.made, moved)
    later = shelf.music / "C" / "Same size, other time.flac"
    shutil.copyfile(shelf.made, later)
    os.utime(later, ns=(1_600_000_000_000_000_000, 1_600_000_000_000_000_000))
    shelf.scan()
    found = shelf.of(moved)
    assert found is not None and found.certain and found.origin.codec == "mp3"
    assert shelf.of(later) is None


def test_a_wav_file_is_certain_only_with_the_time_of_its_conversion(shelf: Shelf) -> None:
    """Every WAV file of one length has the same size, so another recording fits the size too."""

    made = write_wav(shelf.source.with_suffix(".wav"), seconds=2.0)
    journal_conversion(shelf.service.session_factory, shelf.source, made)
    shelf.scan()
    found = shelf.of(made)
    assert found is not None and found.certain and found.origin.codec == "mp3"

    size, written = made.stat().st_size, made.stat().st_mtime_ns
    made.unlink()
    assert write_wav(made, seconds=2.0).stat().st_size == size
    # A drive that keeps only whole seconds (FAT, some network folders) may move a time by up to
    # two; on every other drive a file with another time is another file.
    whole = (written // 1_000_000_000 + 1) * 1_000_000_000
    for time_ns, certain in (
        (written, True),
        (whole, True),
        (whole + 500_000_000, False),
        (whole + 5_000_000_000, False),
        (written + 86_400_000_000_000, False),
    ):
        os.utime(made, ns=(time_ns, time_ns))
        shelf.scan()
        found = shelf.of(made)
        assert found is not None and found.certain is certain, time_ns - written
    assert shelf.origins().format_class(made) == "lossless"


@pytest.mark.parametrize("lossless_first", [False, True])
def test_conversions_that_disagree_about_the_origin_are_not_certain(
    shelf: Shelf, lossless_first: bool
) -> None:
    """Two files took this place within the same second of a drive that keeps whole seconds."""

    made = write_wav(shelf.source.with_suffix(".wav"), seconds=2.0)
    factory = shelf.service.session_factory
    options: list[dict[str, Any]] = [{"kbps": 128.0}, {"kbps": 128.0}]
    options.append({"lossy": False} if lossless_first else {"kbps": 320.0})
    if lossless_first:
        options.reverse()
    for index, given in enumerate(options):
        journal_conversion(factory, shelf.source, made, **given)
        shelf.scan()
        found = shelf.of(made)
        agree = index < 2 and not lossless_first
        if found is None:
            assert lossless_first and index == 0
            continue
        # The lowest rate it may have, so that every better copy waits for the person.
        assert (found.certain, found.origin.bitrate_kbps) == (agree, 128.0)


@pytest.mark.parametrize("two", [False, True])
def test_a_step_that_fits_two_different_files_is_not_certain(shelf: Shelf, two: bool) -> None:
    """MP3 to WAV to FLAC, where the last step's journal knows its source by size and time only."""

    factory = shelf.service.session_factory
    wav, flac = shelf.source.with_suffix(".wav"), shelf.music / "C" / "Low Tide.flac"
    flac.parent.mkdir()
    if two:
        # Another recording was here within the same whole second.
        wav.write_bytes(write_wav(wav, seconds=2.0).read_bytes()[:-2] + b"\x01\x02")
        os.utime(wav, ns=(1_800_000_000_000_000_000,) * 2)
        journal_conversion(factory, shelf.source, wav, kbps=320.0)
        wav.unlink()
    write_wav(wav, seconds=2.0)
    os.utime(wav, ns=(1_800_000_000_000_000_000,) * 2)
    journal_conversion(factory, shelf.source, wav, kbps=128.0)
    write_flac(flac, seconds=2.0)
    shelf.scan()
    data, written = flac.read_bytes(), flac.stat().st_mtime_ns
    begun = {
        "size_bytes": wav.stat().st_size,
        "modified_time_ns": wav.stat().st_mtime_ns,
        "target_path": str(flac),
    }
    done = {"flac_size_bytes": len(data), "flac_sha256": hashlib.sha256(data).hexdigest()}
    store, operation = LosslessConversionEventStore(factory), uuid4().hex
    for event, details in (
        ("STARTED", begun),
        ("VERIFIED", {}),
        ("PROMOTED", {"flac_modified_time_ns": written}),
        ("COMPLETED", done),
    ):
        store.append(
            operation_id=operation,
            event_type=event,  # type: ignore[arg-type]
            source_path=wav,
            message=event.title(),
            details=dict(details),
        )
    found = shelf.of(flac)
    assert found is not None
    assert (found.certain, found.origin.bitrate_kbps) == (not two, 128.0)


def test_the_checksum_names_the_conversion_the_audio_came_from(shelf: Shelf) -> None:
    """The place was converted to twice; the older file came back with other tags."""

    older = shelf.made.read_bytes()
    shelf.journal(kbps=128.0)
    os.replace(shelf.real, shelf.made)
    shelf.journal(kbps=320.0)
    shelf.made.write_bytes(older)
    retag(shelf.made)
    shelf.scan()
    found = shelf.of(shelf.made)
    assert found is not None and found.certain and found.origin.bitrate_kbps == 128.0


def test_a_marked_file_replaced_by_other_audio_is_not_certain(shelf: Shelf) -> None:
    shelf.journal()
    os.replace(shelf.real, shelf.made)
    shelf.scan()
    found = shelf.of(shelf.made)
    assert found is not None and not found.certain


# -- the callers that have no ranking of their own ---------------------------------------------


def test_a_playlist_prefers_the_real_file_over_one_a_journal_called_lossless(
    shelf: Shelf,
) -> None:
    shelf.journal()
    removal = Removal(
        operation_id="a" * 32,
        run_id="b" * 32,
        group_id="g",
        path=str(shelf.music / "gone.flac"),
        kept_path=str(shelf.made),
        retained=(
            RetainedCopy(str(shelf.made), "lossless", 1),
            RetainedCopy(str(shelf.real), "lossless", 2),
        ),
        destination=None,
        recovery_path=None,
    )
    ((_group, copies),) = DuplicatePlaylistRepair._group_retained(
        {removal.path: removal}, shelf.origins()
    ).items()
    assert {Path(copy.path): copy.format_class for copy in copies} == {
        shelf.made: "lossy",
        shelf.real: "lossless",
    }


def _file(path: str, **facts: Any) -> CopyFacts:
    values: dict[str, Any] = {
        "lossless": True,
        "bitrate": 900_000,
        "integrity": "pass",
        "tag_status": "none",
        "sample_rate": 44_100,
        "channels": 2,
        "size_bytes": 10,
        "duration": 60.0,
    }
    return CopyFacts(path=path, **(values | facts))


def test_an_arrival_made_from_a_lossy_file_is_no_better_copy() -> None:
    ranking = AuditSettings.from_user_settings(UserSettings())
    mp3 = _file("L:/Library/Low Tide.mp3", lossless=False, bitrate=320_000)
    cd = _file("L:/Library/Low Tide.flac")
    arrival = _file("L:/Inbox/Low Tide.flac", bitrate=1_500_000)
    assert _assess(arrival, [mp3], ranking)[0] == "better_copy"
    made = _file(arrival.path, bitrate=1_500_000, origin=LossyOrigin("aac", 256.0))
    assert _assess(made, [mp3], ranking)[0] == "duplicate"
    assert _assess(made, [cd], ranking)[0] == "duplicate"


def test_the_intake_reads_what_an_arrival_was_made_from(shelf: Shelf) -> None:
    def facts(path: Path) -> tuple[CopyFacts, dict[str, LossyOrigin]]:
        doubtful: dict[str, LossyOrigin] = {}
        with shelf.service.session_factory() as session:
            row = session.scalars(
                select(InventoryRecordModel).where(InventoryRecordModel.path == str(path))
            ).one()
            return _copy_facts(row, shelf.origins(), doubtful), doubtful

    shelf.journal(marked=False)
    made, doubtful = facts(shelf.made)
    assert made.origin is not None and made.origin.codec == "mp3" and not doubtful
    assert facts(shelf.real)[0].origin is None
    retag(shelf.made)
    shelf.scan()
    changed, doubtful = facts(shelf.made)
    assert changed.origin is None and set(doubtful) == {str(shelf.made)}


@pytest.mark.parametrize("changed", [False, True], ids=["as converted", "changed elsewhere"])
def test_an_arrival_with_an_uncertain_origin_is_not_called_better(
    shelf: Shelf, changed: bool
) -> None:
    owned = shelf.music / "B" / "Low Tide.mp3"
    shutil.copyfile(shelf.source, owned)
    shelf.journal(marked=False)
    shelf.source.unlink()
    if changed:
        retag(shelf.made)
    shelf.scan()
    _fingerprint(shelf.service, [shelf.made, owned], "e" * 64)
    facts = shelf.made.stat()
    counts = _comparisons(
        shelf.service,
        [IntakeFile(shelf.made, facts.st_size, facts.st_mtime_ns)],
        (Path(library_key(shelf.made.parent)),),
        AuditSettings.from_user_settings(UserSettings()),
        shelf.origins(),
    )
    assert counts == {"uncertain" if changed else "duplicate": 1}


def test_an_arrival_that_only_claims_a_higher_rate_is_not_called_better() -> None:
    ranking = AuditSettings.from_user_settings(UserSettings())
    cd = _file("L:/Library/Low Tide.flac")
    studio = _file("L:/Inbox/Low Tide.flac", bitrate=2_900_000, sample_rate=96_000)
    assert _assess(studio, [cd], ranking) == ("duplicate", cd.path)
