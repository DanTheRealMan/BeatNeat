"""0.9.9: a drive goes away, or a disk is full, in the middle of a conversion to FLAC or its Undo.

The song is always at its place, as the original or as its FLAC. A start later says where the
original is. Undo never takes the FLAC away while the original is not back.
"""

from __future__ import annotations

import contextlib
import errno
import os
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from tests.unit.application.lossless_conversion_support import write_wav
from tests.unit.application.test_v0742_lossless_conversion_service import (
    Harness,
    _convert,
    _started,
)

from beatneat.application import duplicate_recycle, lossless_conversion, volume_reachability
from beatneat.application.lossless_conversion import (
    RECOVERY_NAMESPACE,
    recover_interrupted_conversions,
)
from beatneat.db.lossless_conversion_repository import LosslessConversionEventStore

GONE = OSError(errno.ENOENT, "The system cannot find the path specified")
FULL = OSError(errno.ENOSPC, "No space left on device")


class Killed(BaseException):
    """BeatNeat ends here: nothing after it runs."""


class Library(Harness):
    """One song on a drive of its own, and the recovery folder on another one."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        super().__init__(tmp_path)
        self.source = self.media / "Song.wav"
        self.flac = self.media / "Song.flac"
        write_wav(self.source)
        self.original = self.source.read_bytes()
        self.gone = False
        monkeypatch.setattr(
            volume_reachability, "volume_answers", lambda *_a, **_options: not self.gone
        )

    def convert(self) -> dict[str, Any]:
        found: dict[str, Any] = _convert(self.service(), self.source)["items"][0]
        return found

    @property
    def operation_id(self) -> str:
        return self.store.list_recent(limit=1)[0].operation_id

    @property
    def steps(self) -> list[str]:
        return self.events(self.operation_id)

    def start(self) -> None:
        recover_interrupted_conversions(self.store)

    def unplug(self) -> None:
        """The drive goes away: Windows says "not found" for each of its files."""

        self.gone = True
        self.media.rename(self.media.with_name("unplugged"))

    def plug_in(self) -> None:
        self.gone = False
        self.media.with_name("unplugged").rename(self.media)

    def names(self) -> list[str]:
        return sorted(path.name for path in self.media.iterdir())

    def is_original(self) -> bool:
        return self.names() == ["Song.wav"] and self.source.read_bytes() == self.original


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    value = Library(tmp_path, monkeypatch)
    yield value
    value.engine.dispose()


def _always(*_arguments: Any, **_options: Any) -> bool:
    return True


def _noted(event_type: str) -> tuple[Any, str, Callable[..., bool]]:
    return (
        LosslessConversionEventStore,
        "append",
        lambda *_arguments, **event: event["event_type"] == event_type,
    )


_LEAVES = (duplicate_recycle, "_remove_verified_source", _always)
_NAMED = (lossless_conversion, "_promote_without_replace", _always)
_CONVERSION: dict[str, tuple[Any, str, Callable[..., bool]]] = {
    "the FLAC gets its name": _NAMED,
    "noted in place": _noted("PROMOTED"),
    "noted that the original goes": _noted("ORIGINAL_RECOVERY_INTENT"),
    "the original is copied": (duplicate_recycle, "_copy_verified", _always),
    "the original leaves": _LEAVES,
    "noted that it left": _noted("ORIGINAL_RECOVERED"),
    "noted at the end": _noted("COMPLETED"),
}
_UNDO: dict[str, tuple[Any, str, Callable[..., bool]]] = {
    "noted at the start": _noted("UNDO_STARTED"),
    "the original is copied back": (lossless_conversion, "_copy_verified", _always),
    "the original gets its name": _NAMED,
    "noted that it is back": _noted("ORIGINAL_RESTORED"),
    "the FLAC leaves": _LEAVES,
    "noted that the FLAC left": _noted("FLAC_RECOVERED"),
    "the copy goes": (lossless_conversion, "release_recovery_copy", _always),
    "noted at the end": _noted("UNDONE"),
}


def _stop_at(
    library: Library,
    monkeypatch: pytest.MonkeyPatch,
    step: tuple[Any, str, Callable[..., bool]],
    *,
    after: bool,
    how: str,
) -> list[int]:
    """The drive goes, or BeatNeat ends, once: before or after this step."""

    owner, name, matches = step
    real, hits = getattr(owner, name), []

    def stop() -> None:
        hits.append(1)
        if how == "BeatNeat ends":
            raise Killed
        library.unplug()
        raise GONE

    def step_(*arguments: Any, **options: Any) -> Any:
        if hits or not matches(*arguments, **options):
            return real(*arguments, **options)
        if after:
            real(*arguments, **options)
        return stop()

    monkeypatch.setattr(owner, name, step_)
    return hits


_WHEN = pytest.mark.parametrize("after", [False, True], ids=["before", "after"])
_HOW = pytest.mark.parametrize("how", ["the drive goes", "BeatNeat ends"])


@_HOW
@_WHEN
@pytest.mark.parametrize("step", _CONVERSION)
def test_a_conversion_that_stops_at_any_step_is_settled_by_the_next_start(
    library: Library, monkeypatch: pytest.MonkeyPatch, step: str, after: bool, how: str
) -> None:
    hits = _stop_at(library, monkeypatch, _CONVERSION[step], after=after, how=how)
    with contextlib.suppress(Killed, OSError):
        library.convert()
    assert hits
    before = library.steps
    library.start()
    if library.gone:
        assert library.steps == before  # nothing is noted while nobody knows
        library.plug_in()
    names = library.names()
    assert "Song.wav" in names or "Song.flac" in names

    library.start()

    names, state = library.names(), library.steps[-1]
    if state == "FAILED":
        assert library.is_original()
        return
    assert state == "COMPLETED" and "Song.flac" in names
    (told,) = library.service().history()["items"]
    copy = told["original_recovery_path"]
    assert "Song.wav" in names or Path(copy).read_bytes() == library.original

    library.service().undo(library.operation_id)

    assert library.is_original() and library.steps[-1] == "UNDONE"


@_HOW
@_WHEN
@pytest.mark.parametrize("step", _UNDO)
def test_an_undo_that_stops_at_any_step_keeps_the_song_and_can_be_finished(
    library: Library, monkeypatch: pytest.MonkeyPatch, step: str, after: bool, how: str
) -> None:
    library.convert()
    hits = _stop_at(library, monkeypatch, _UNDO[step], after=after, how=how)
    with pytest.raises((Killed, OSError, ValueError)):
        library.service().undo(library.operation_id)
    assert hits
    if library.gone:
        before = library.steps
        library.start()
        with pytest.raises(ValueError):
            library.service().undo(library.operation_id)
        assert library.steps == before
        library.plug_in()
    names = library.names()
    assert "Song.wav" in names or "Song.flac" in names

    library.start()

    if library.steps[-1] != "UNDONE":
        library.service().undo(library.operation_id)
    assert library.is_original() and library.steps[-1] == "UNDONE"


@pytest.mark.parametrize(
    "owner",
    [lossless_conversion, duplicate_recycle],
    ids=["no room for the original", "no room for the FLAC's copy"],
)
def test_an_undo_with_a_full_disk_keeps_the_song_until_there_is_room(
    library: Library, monkeypatch: pytest.MonkeyPatch, owner: Any
) -> None:
    library.convert()

    def full(_source: Path, _target: Path, *_rest: Any, **_options: Any) -> None:
        raise FULL

    with monkeypatch.context() as disk:
        # A real copy that stops half way: the part that was written goes again.
        disk.setattr(shutil, "copyfileobj", full)
        if owner is duplicate_recycle:
            real = lossless_conversion._copy_verified
            disk.setattr(
                lossless_conversion,
                "_copy_verified",
                lambda source, target: (
                    (
                        target.write_bytes(source.read_bytes()),
                        shutil.copystat(source, target),
                    )
                    and real.__name__
                ),
            )
        for _again in range(2):
            with pytest.raises(ValueError, match="No space left"):
                library.service().undo(library.operation_id)
            assert "Song.flac" in library.names()
            assert not [name for name in library.names() if name.startswith(".")]
            assert library.steps[-1] == "UNDO_FAILED"
            library.start()

    library.service().undo(library.operation_id)

    assert library.is_original()


def test_an_undo_that_ended_with_half_a_copy_is_finished_with_a_whole_one(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    library.convert()

    def half(source: Path, target: Path) -> None:
        target.write_bytes(source.read_bytes()[:100])
        raise Killed

    with monkeypatch.context() as ends:
        ends.setattr(lossless_conversion, "_copy_verified", half)
        with pytest.raises(Killed):
            library.service().undo(library.operation_id)
    assert len(library.names()) == 2
    library.start()

    library.service().undo(library.operation_id)

    assert library.is_original()
    assert any(path.stat().st_size == 100 for path in library.recovery.rglob("*"))


def _left_in_0_9_8(library: Library, *, copy: bool) -> str:
    """The original had left, and only the answer got lost. 0.9.8 noted that it was kept."""

    operation_id = "9" * 32
    _started(library, library.source, operation_id)
    library.codec.encode_flac(
        library.source, library.flac, sample_bits=16, compression_level=8, comments=()
    )
    digest = lossless_conversion._stable_identity(library.flac)[2]
    for event_type, details in (
        ("VERIFIED", {}),
        ("PROMOTED", {"flac_sha256": digest}),
        ("ORIGINAL_RECOVERY_INTENT", {"recovery_root": str(library.recovery)}),
        ("COMPLETED", {"target_path": str(library.flac), "original_replaced": False}),
    ):
        library.store.append(
            operation_id=operation_id,
            event_type=event_type,  # type: ignore[arg-type]
            source_path=library.source,
            message="x",
            details=details,
        )
    moved = library.recovery / RECOVERY_NAMESPACE / ("d" * 32) / library.source.name
    moved.parent.mkdir(parents=True)
    library.source.replace(moved)
    if not copy:
        moved.unlink()
    return operation_id


def test_undo_of_an_old_entry_finds_the_original_that_had_left(library: Library) -> None:
    operation_id = _left_in_0_9_8(library, copy=True)
    result = library.service().undo(operation_id)
    assert library.is_original() and result["original_restored"] is True


def test_undo_never_takes_the_flac_away_while_the_original_is_nowhere(library: Library) -> None:
    operation_id = _left_in_0_9_8(library, copy=False)
    with pytest.raises(ValueError, match="the only file of the song here"):
        library.service().undo(operation_id)
    assert library.names() == ["Song.flac"] and library.steps[-1] == "COMPLETED"
    library.flac.unlink()
    with pytest.raises(ValueError, match="not at its place either"):
        library.service().undo(operation_id)
    assert library.steps[-1] == "COMPLETED"


def test_undo_waits_for_the_drive(library: Library) -> None:
    library.convert()
    library.unplug()
    before = library.steps
    with pytest.raises(ValueError, match="doesn't answer"):
        library.service().undo(library.operation_id)
    assert library.steps == before
    library.plug_in()
    library.service().undo(library.operation_id)
    assert library.is_original()


@pytest.mark.parametrize("step", ["ORIGINAL_RECOVERY_INTENT", "UNDO_STARTED", "VERIFIED"])
def test_a_start_notes_nothing_when_the_drive_goes_while_it_looks(
    library: Library, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    if step == "UNDO_STARTED":
        library.convert()
    _stop_at(library, monkeypatch, _noted(step), after=True, how="BeatNeat ends")
    with pytest.raises(Killed):
        if step == "UNDO_STARTED":
            library.service().undo(library.operation_id)
        else:
            library.convert()
    before, asked = library.steps, []

    def answers(*_arguments: Any, **_options: Any) -> bool:
        asked.append(1)
        if len(asked) > 1 and not library.gone:
            library.unplug()
        return not library.gone

    with monkeypatch.context() as first:
        first.setattr(volume_reachability, "volume_answers", answers)
        library.start()
    assert library.gone and library.steps == before

    library.plug_in()
    library.start()
    assert library.steps[-1] in {"COMPLETED", "FAILED", "UNDO_FAILED"}


# What the older conversion says of the original, and which copy it takes.


def _copies(library: Library, *names: str, content: bytes | None = None) -> list[Path]:
    """Files of the recovery folder with the original's name, size and time."""

    found = []
    stat = library.source.stat()
    for name in names:
        copy = library.recovery / RECOVERY_NAMESPACE / name / library.source.name
        copy.parent.mkdir(parents=True, exist_ok=True)
        copy.write_bytes(library.original if content is None else content)
        os.utime(copy, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        found.append(copy)
    return found


@pytest.mark.parametrize("how", ["Undo", "a start"])
def test_none_is_taken_and_all_are_named_when_more_than_one_copy_fits(
    library: Library, how: str
) -> None:
    other = library.original[:-4] + b"\1\2\3\4"
    if how == "Undo":
        write = library.source
        copies = _copies(library, "a" * 32, content=other)
        operation_id = _left_in_0_9_8(library, copy=True)
        copies.append(library.recovery / RECOVERY_NAMESPACE / ("d" * 32) / write.name)
    else:
        operation_id = "9" * 32
        _started(library, library.source, operation_id)
        library.codec.encode_flac(
            library.source, library.flac, sample_bits=16, compression_level=8, comments=()
        )
        for event_type in ("VERIFIED", "PROMOTED", "ORIGINAL_RECOVERY_INTENT"):
            library.store.append(
                operation_id=operation_id,
                event_type=event_type,  # type: ignore[arg-type]
                source_path=library.source,
                message="x",
                details={"flac_sha256": lossless_conversion._stable_identity(library.flac)[2]},
            )
        copies = [*_copies(library, "a" * 32, content=other), *_copies(library, "d" * 32)]
        library.source.unlink()
        library.start()
        (told,) = library.service().history()["items"]
        assert told["state"] == "COMPLETED" and told["original_recovery_path"] is None
        assert f'The original is not at "{library.source}" now.' in told["message"]
        assert all(f'"{copy}"' in told["message"] for copy in copies)

    with pytest.raises(ValueError, match="More than one file") as refused:
        library.service().undo(operation_id)

    assert all(f'"{copy}"' in str(refused.value) for copy in copies)
    assert library.names() == ["Song.flac"] and library.steps[-1] == "COMPLETED"
    copies[0].unlink()  # the person knows
    library.service().undo(operation_id)
    assert library.is_original()


def test_a_copy_with_the_folder_of_the_conversion_is_its_own(library: Library) -> None:
    _copies(library, "a" * 32, content=library.original[:-4] + b"\1\2\3\4")
    with pytest.MonkeyPatch.context() as ends:
        hits = _stop_at(library, ends, _LEAVES, after=True, how="BeatNeat ends")
        with pytest.raises(Killed):
            library.convert()
    assert hits
    library.start()
    library.service().undo(library.operation_id)
    assert library.is_original()


def test_a_copy_with_another_checksum_is_not_the_original(library: Library) -> None:
    copies = _copies(library, "a" * 32, content=library.original[:-4] + b"\1\2\3\4")
    size, modified = library.source.stat().st_size, library.source.stat().st_mtime_ns
    started = {
        "recovery_directory": str(library.recovery),
        "size_bytes": size,
        "modified_time_ns": modified,
        "playlist_source_sha256": lossless_conversion._stable_identity(library.source)[2],
    }
    find = lossless_conversion._recovered_originals
    assert find(library.source, started, "9" * 32) == []
    copies += _copies(library, "d" * 32)
    assert [path for path, _digest in find(library.source, started, "9" * 32)] == [copies[1]]
    del started["playlist_source_sha256"]
    assert [path for path, _digest in find(library.source, started, "9" * 32)] == copies


def test_undo_checks_the_sound_of_a_copy_that_a_start_found_by_its_name(library: Library) -> None:
    operation_id = "9" * 32
    _started(library, library.source, operation_id)
    digest = library.codec.encode_flac(
        library.source, library.flac, sample_bits=16, compression_level=8, comments=()
    )
    flac = lossless_conversion._stable_identity(library.flac)[2]
    verified = {"verification": {"pcm_md5": digest.md5, "flac_bits": 16, "flac_sha256": flac}}
    for event_type, details in (
        ("VERIFIED", verified),
        ("PROMOTED", {"flac_sha256": flac}),
        ("ORIGINAL_RECOVERY_INTENT", {}),
    ):
        library.store.append(
            operation_id=operation_id,
            event_type=event_type,  # type: ignore[arg-type]
            source_path=library.source,
            message="x",
            details=details,
        )
    (copy,) = _copies(library, "a" * 32, content=library.original[:-4] + b"\1\2\3\4")
    library.source.unlink()
    library.start()
    with pytest.raises(ValueError, match="is not the original of this conversion") as refused:
        library.service().undo(operation_id)
    assert str(copy) in str(refused.value) and library.names() == ["Song.flac"]


@pytest.mark.parametrize("case", ["kept", "changed", "gone", "not readable"])
def test_a_run_says_where_the_original_is_only_after_it_looked(
    library: Library, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    real = Path.lstat

    def fails(**_options: Any) -> None:
        if case == "changed":
            library.source.write_bytes(b"another song")
        elif case == "gone":
            library.source.unlink()
        elif case == "not readable":

            def lstat(path: Path) -> Any:
                if path == library.source:
                    raise PermissionError(errno.EACCES, "Access is denied", str(path))
                return real(path)

            monkeypatch.setattr(Path, "lstat", lstat)
        raise OSError(errno.EIO, "Synthetic failure")

    with monkeypatch.context() as scoped:
        scoped.setattr(lossless_conversion, "_move_to_managed_recovery", fails)
        said = library.convert()["message"]
    monkeypatch.undo()
    assert "no longer next to the FLAC" not in said
    assert "moved to the recovery folder" not in said
    if case == "kept":
        assert "was kept next to the FLAC" in said
        return
    assert "was kept next to the FLAC" not in said and f'"{library.source}"' in said
    if case == "not readable":  # nobody knows: the next start looks
        assert library.steps[-1] == "ORIGINAL_RECOVERY_INTENT"


@pytest.mark.parametrize("step", ["PROMOTED", "ORIGINAL_RECOVERY_INTENT"])
@pytest.mark.parametrize("case", ["kept", "changed", "gone"])
def test_a_start_says_where_the_original_is_only_after_it_looked(
    library: Library, monkeypatch: pytest.MonkeyPatch, step: str, case: str
) -> None:
    with monkeypatch.context() as scoped:
        _stop_at(library, scoped, _noted(step), after=True, how="BeatNeat ends")
        with pytest.raises(Killed):
            library.convert()
    if case == "changed":
        library.source.write_bytes(b"another song")
    elif case == "gone":
        library.source.unlink()
    library.start()
    (told,) = library.service().history()["items"]
    assert ("was kept next to the FLAC" in told["message"]) is (case == "kept")
    if case == "changed":
        assert f'"{library.source}" was changed since, and it stays' in told["message"]
    elif step == "PROMOTED" and case == "gone":
        assert f'The original is not at "{library.source}" now.' in told["message"]
