"""Only the drive and byte counts belong in a refusal, even for a private share."""

import errno
import shutil
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path, PureWindowsPath
from types import SimpleNamespace

import pytest

from beatneat.application import filesystem_safety, plex_nfo_transactions
from beatneat.application.playlist_contract import error_words
from beatneat.application.streamed_payload import StreamedPayload
from beatneat.application.write_space import (
    UnfinishedCopy,
    drive_full,
    space_status,
    unfinished_copy,
)
from beatneat.audio.lossless_codec import check_encoder_space
from beatneat.filesystem import file_identity
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.charts import format_bytes
from beatneat.ui.playlist_arrange_model import playlist_words
from beatneat.ui.sound_words import said_by_service
from beatneat.ui.window_text import safe_status_error


def test_wrapped_full_disk_and_an_unrelated_error() -> None:
    wrapped = RuntimeError("Write failed")
    wrapped.__cause__ = OSError(errno.ENOSPC, "full")
    assert drive_full(wrapped)
    wrapped.__context__, wrapped.__cause__ = wrapped.__cause__, None
    wrapped.__suppress_context__ = False
    assert drive_full(wrapped)
    wrapped.__suppress_context__ = True
    assert not drive_full(wrapped)
    wrapped.__cause__ = PermissionError("No space left on device")
    assert not drive_full(wrapped)
    wrapped.__cause__ = wrapped
    assert not drive_full(wrapped)


def test_encoder_diagnostics_are_not_paths_or_tag_errors() -> None:
    check_encoder_space(1, "No space left on device.wav: Invalid data")
    with pytest.raises(OSError) as caught:
        check_encoder_space(
            228, "Error writing trailer: No space left on device\nConversion failed!"
        )
    assert drive_full(caught.value)


def _full(*parts: bytes) -> StreamedPayload:
    """A playlist whose drive is full after ``parts``."""

    def chunks() -> Iterator[bytes]:
        yield from parts
        raise OSError(errno.ENOSPC, "full")

    return StreamedPayload(chunks, StreamedPayload.prepare(lambda: [b"song"]).identity)


def _kind_of_drive(patch: pytest.MonkeyPatch, *, proven: bool) -> None:
    """Whether a file number proves which file it is. The folder of a test can be on any drive."""

    patch.setattr(file_identity, "supported", lambda _volume: proven)


@pytest.mark.parametrize("taken", [False, True])
def test_only_our_empty_playlist_stage_can_go(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, taken: bool
) -> None:
    _kind_of_drive(monkeypatch, proven=True)
    stage = tmp_path / "unfinished"
    other = tmp_path / "other"
    other.touch()
    remove = filesystem_safety.remove_verified_file_by_handle

    def race(path: Path, verifier: filesystem_safety.DescriptorVerifier) -> bool:
        if taken:
            other.replace(path)
        return remove(path, verifier)

    monkeypatch.setattr(filesystem_safety, "remove_verified_file_by_handle", race)
    with pytest.raises(OSError, match="full") as caught:
        plex_nfo_transactions._write_new(stage, _full())
    assert stage.exists() == taken
    assert other.exists() != taken
    assert (str(stage) in unfinished_copy(caught.value)) == taken


def test_a_drive_without_steady_file_numbers_keeps_the_file_and_names_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _kind_of_drive(monkeypatch, proven=False)
    monkeypatch.setattr(
        filesystem_safety,
        "remove_verified_file_by_handle",
        lambda *_: pytest.fail("nothing proves whose file this is"),
    )
    stage = tmp_path / "unfinished"
    with pytest.raises(OSError, match="full") as caught:
        plex_nfo_transactions._write_new(stage, _full())
    assert stage.read_bytes() == b""
    left = f'An unfinished file may be left at "{stage}". Check it before you delete it.'
    assert drive_full(caught.value)
    assert unfinished_copy(caught.value) == left
    assert error_words(caught.value) == f"The disk is full. {left}"
    assert space_status(tmp_path, error=caught.value).endswith(f"Nothing changed. {left}")
    stage.unlink()  # a settlement can prove more than the failed copy did
    assert not unfinished_copy(caught.value)
    assert error_words(caught.value) == "The disk is full."


def test_a_share_is_never_trusted_with_its_file_numbers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    facts = file_identity.handle_facts

    def shared(fd: int, path: Path) -> file_identity.ObjectFacts:
        found = facts(fd, path)
        volume = replace(found.volume, file_system="NTFS", remote=True)
        return replace(found, volume=volume)

    monkeypatch.setattr(file_identity, "handle_facts", shared)
    stage = tmp_path / "unfinished"
    with pytest.raises(OSError, match="full") as caught:
        plex_nfo_transactions._write_new(stage, _full())
    assert stage.exists() and str(stage) in unfinished_copy(caught.value)


def test_a_partly_written_file_stays_and_is_named(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _kind_of_drive(monkeypatch, proven=True)
    stage = tmp_path / "unfinished"
    with pytest.raises(OSError, match="full") as caught:
        plex_nfo_transactions._write_new(stage, _full(b"song" * 500_000))
    assert stage.stat().st_size and str(stage) in unfinished_copy(caught.value)


@pytest.mark.parametrize("language", ["de", "fr", "es"])
def test_the_file_that_stays_is_named_in_every_language(tmp_path: Path, language: str) -> None:
    stage = tmp_path / "Mix (1) [new].part"
    stage.touch()
    error = UnfinishedCopy(stage, OSError(errno.ENOSPC, "full"))
    for said in (space_status(tmp_path, 97, error=error), error_words(error)):
        assert safe_status_error(said) == said
        with using_catalog(load_catalog(language)):
            translated = playlist_words(said)
        assert str(stage) in translated
        assert "unfinished" not in translated and "is full" not in translated


def test_hidden_share_and_missing_reading(monkeypatch: pytest.MonkeyPatch) -> None:
    def missing(_path: Path) -> None:
        raise OSError("private")

    monkeypatch.setattr(shutil, "disk_usage", missing)
    share = PureWindowsPath(r"\\hidden\private\notes")
    assert space_status(share, 2010, backup=True) == (
        "The drive for the backup folder is full. This copy needs at least 2.01 KB. "
        "BeatNeat couldn't check the free space. Nothing changed."
    )


@pytest.mark.parametrize("language", ["de", "fr", "es"])
def test_unknown_size_and_translated_refusal(
    monkeypatch: pytest.MonkeyPatch, language: str
) -> None:
    monkeypatch.setattr(shutil, "disk_usage", lambda _: SimpleNamespace(free=31))
    drive = PureWindowsPath(r"R:\hidden\private")
    said = space_status(drive)
    assert said == "Drive R: is full. 31 bytes free. Nothing changed."
    assert safe_status_error(said) == said
    with using_catalog(load_catalog(language)):
        translated = safe_status_error(space_status(drive, 97))
        assert playlist_words(space_status(drive, 97)) == translated
        assert said_by_service(space_status(drive, 97)) == translated
        assert "R:" in translated and "31" in translated and "97" in translated
        assert "Nothing changed" not in translated and "needs" not in translated
        assert safe_status_error("Drive R: is full. Private.") == "Drive R: is full. Private."


@pytest.mark.parametrize(
    ("size", "english", "german"),
    [
        (0, "0 bytes", "0 B"),
        (1, "1 byte", "1 B"),
        (999, "999 bytes", "999 B"),
        (1_000, "1.00 KB", "1,00 KB"),
        (980_400, "980 KB", "980 KB"),
        (5_368_709_120, "5.37 GB", "5,37 GB"),
        (1_234_567_890_123_456_789, "1,235 PB", "1.235 PB"),
    ],
)
def test_sizes_read_like_those_of_the_window(
    monkeypatch: pytest.MonkeyPatch, size: int, english: str, german: str
) -> None:
    monkeypatch.setattr(shutil, "disk_usage", lambda _: SimpleNamespace(free=size))
    said = space_status(PureWindowsPath("R:/hidden"), size)
    assert said == (
        f"Drive R: is full. This copy needs at least {english}. {english} free. Nothing changed."
    )
    with using_catalog(load_catalog("de")):
        assert safe_status_error(said).count(german) == 2
        assert format_bytes(size) == german
