"""One song and one repair of it, for the tests of what the repairs share: the trim and the other
lossless repairs, the MPEG Layer II conversion and the RIFF-wrapped MP3 remux."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

import pytest
from tests.unit.audio import duration_header_fixtures as dh
from tests.unit.audio import riff_fixtures as rf
from tests.unit.automation import audio_trim_support as support
from tests.unit.automation.test_v0797b_mp2_in_mp3 import _generated_mp2
from tests.unit.automation.test_v0797b_mp2_in_mp3 import _service as _mp2_service
from tests.unit.automation.test_v08xd_audio_repairs import _service as _repair_service
from tests.unit.automation.test_v0801_riff_wrapped_mp3 import _service as _riff_service
from tests.unit.automation.test_v0861_repair_on_apply import _library_service
from tests.unit.automation.test_v0863_audit_false_positives import _aac_m4a
from tests.unit.automation.test_v0863_repair_transactions import _stale_media_size
from tests.unit.automation.test_v0863_sibling_repair_transactions import _verified

from beatneat.audio import mpeg_header_repair, riff_mp3
from beatneat.automation import media_repairs, riff_wrapped_mp3_operations
from beatneat.automation.service import AutomationService
from beatneat.db.plex_repair_journal import JournalEntry, NewJournalEvent, RepairJournal

KINDS: Final = ("trim", "header", "mp2", "riff")
# The other lossless repairs: the same journal and code as the header's.
MORE_KINDS: Final = ("flac", "mp4", "backup")
_PREVIEWS: Final = {
    "header": "duration_header",
    "flac": "flac_rebuild",
    "mp4": "mp4_container",
    "backup": "backup",
}


class Stopped(BaseException):
    """The program ends here: nothing after this line runs."""


@dataclass
class Bench:
    kind: str
    service: AutomationService
    song: Path
    original: bytes

    # Where every repair and every Undo takes its file steps from: ``copy_to_backup``,
    # ``take_off``, ``put_in_place``, ``stage_copy``, ``give_back`` and ``discard``.
    module = media_repairs

    @property
    def operations(self) -> Any:
        if self.kind == "mp2":
            return self.service._mp2_in_mp3()
        if self.kind == "riff":
            return riff_wrapped_mp3_operations.RiffWrappedMp3Operations(self.service)
        return self.service._audio_repairs()

    @property
    def journal(self) -> RepairJournal:
        return self.operations._journal()

    def entry(self) -> JournalEntry:
        (entry,) = self.journal.list_recent()
        return entry

    def previewed(self) -> dict[str, Any]:
        if self.kind == "trim":
            return dict(support.preview(self.service, support.request(self.song)))
        name = _PREVIEWS.get(self.kind)
        preview = getattr(self.operations, f"{name}_preview" if name else "preview")
        return dict(preview([self.song]))

    def confirmed(self) -> tuple[Any, dict[str, Any]]:
        """The execute of a fresh preview: its function and arguments."""

        confirmation = {"confirmation_id": str(self.previewed()["confirmation_id"])}
        if self.kind == "trim":
            request = support.request(self.song)
            return self.service._audio_trims().execute, {"requests": [request], **confirmation}
        name = _PREVIEWS.get(self.kind)
        execute = getattr(self.operations, f"{name}_execute" if name else "execute")
        return execute, {"paths": [self.song], **confirmation}

    def repair(self) -> dict[str, Any]:
        execute, arguments = self.confirmed()
        (outcome,) = execute(**arguments)["results"]
        return dict(outcome)

    def undo(self) -> dict[str, Any]:
        (result,) = self.undo_all()["results"]
        return dict(result)

    def undo_all(self) -> dict[str, Any]:
        name = "conversion_ids" if self.kind == "mp2" else "repair_ids"
        return dict(self.operations.undo(**{name: [self.entry().entry_id]}))

    def another_program_journals(self, state: str, details: dict[str, Any] | None = None) -> None:
        entry = self.entry()
        self.journal.append(
            NewJournalEvent(
                entry.entry_id, state, entry.run_id, entry.scope, "Written elsewhere.", details
            )
        )

    def files(self) -> list[str]:
        return support.names(self.song.parent)

    def stop_after(self, monkeypatch: pytest.MonkeyPatch, step: str) -> None:
        """Run the repair until ``step`` is done, then end the program."""

        with monkeypatch.context() as patch:
            real = getattr(self.module, step)

            def stopping(*args: Any, **kwargs: Any) -> Any:
                real(*args, **kwargs)
                raise Stopped

            patch.setattr(self.module, step, stopping)
            with pytest.raises(Stopped):
                self.repair()


def sample_file(
    path: Path,
    kind: str,
    generate: Callable[[Path], Path],
    samples: dict[str, bytes] | None,
) -> Path:
    """Reuse only the fixed encoder output. Every repair still gets a new writable file."""
    if samples is None:
        return generate(path)
    if kind not in samples:
        song = generate(path)
        samples[kind] = song.read_bytes()
        return song
    return dh.write(path, samples[kind])


@contextmanager
def opened(
    kind: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    samples: dict[str, bytes] | None = None,
) -> Iterator[Bench]:
    if kind != "riff" and not dh.has_lame():
        pytest.skip("ffmpeg with libmp3lame is missing")
    music = tmp_path / "Music" / "Album"
    if kind == "trim":
        song = support.write_song(music)
        service = support.open_library(tmp_path)
    elif kind == "header":
        song = dh.zero_frames_mp3(music / "Song.mp3")
        service = _repair_service(tmp_path)
    elif kind == "mp2":
        song = sample_file(music / "Song.mp3", kind, _generated_mp2, samples)
        service = _mp2_service(tmp_path, [song])
    elif kind == "flac":
        song = sample_file(music / "Song.flac", kind, dh.stray_padding_flac, samples)
        service = _repair_service(tmp_path)
    elif kind == "mp4":
        song = sample_file(
            music / "Song.m4a", kind, lambda path: _aac_m4a(path, seconds=2.0), samples
        )
        _stale_media_size(song)
        service = _library_service(tmp_path)
    elif kind == "backup":
        song = _damaged_with_a_better_copy(tmp_path, music / "Song.mp3")
        mirror = f"{tmp_path / 'Music'}={tmp_path / 'Mirror'}"
        service = _repair_service(tmp_path, genre_restore_mirror_roots=[mirror])
    else:
        monkeypatch.setattr(
            riff_wrapped_mp3_operations.RiffWrappedMp3Operations, "_ffmpeg", lambda _self: "ffmpeg"
        )
        monkeypatch.setattr(riff_mp3, "verify_remux", _verified)
        song = rf.write_riff_mp3(
            music / "Song.mp3", rf.synthetic_frames(60), leading_tag=True, id3v1=True
        )
        service = _riff_service(tmp_path, [song])
    try:
        yield Bench(kind, service, song, song.read_bytes())
    finally:
        service.close()


def _damaged_with_a_better_copy(tmp_path: Path, song: Path) -> Path:
    frames = dh.vbr_frames()
    layout = mpeg_header_repair.read_layout(frames)
    assert layout is not None
    cut = layout.frame_offsets[len(layout.frame_offsets) // 2]
    damaged = frames[:cut] + frames[cut : cut + 120] + b"U" * 400 + frames[cut:]
    dh.write(song, dh.tag_bytes() + damaged + dh.id3v1())
    dh.write(tmp_path / "Mirror" / "Album" / "Song.mp3", dh.tag_bytes(tlen="12345") + frames)
    if dh.decode(song)[1] == 0:
        pytest.skip("this ffmpeg decodes the damage without an error line")
    return song


def beatneat_moves(bench: Bench, name: str) -> Path:
    """The song and its record at another name, as after a rename by BeatNeat."""

    from beatneat.db.repositories import InventoryRepository

    target = bench.song.with_name(name)
    bench.song.rename(target)
    found = target.stat()
    with bench.service.session_factory.begin() as session:
        InventoryRepository(session).relocate_discovered_file(
            source_path=bench.song,
            target_path=target,
            size_bytes=found.st_size,
            modified_time_ns=found.st_mtime_ns,
            status="ok",
        )
    return target
