"""A start-up after a crash: the original has left for the recovery folder, and another program put
a different song at its place. The playlist then plays the converted song, not the stranger's."""

from __future__ import annotations

import os
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from beatneat.application import lossless_conversion as conversion

_OPERATION = "1" * 32


@pytest.mark.parametrize(
    ("at_its_place", "plays"), [(b"song A", "old.wav"), (b"song B", "old.flac")]
)
def test_only_the_exact_original_takes_its_playlist_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, at_its_place: bytes, plays: str
) -> None:
    source, target = tmp_path / "old.wav", tmp_path / "old.flac"
    target.write_bytes(b"converted A")
    source.write_bytes(b"song A")
    stamp = source.stat().st_mtime_ns
    backup = conversion._original_copy(tmp_path, _OPERATION, source)
    backup.parent.mkdir(parents=True)
    source.rename(backup)
    source.write_bytes(at_its_place)
    os.utime(source, ns=(stamp, stamp))
    original = sha256(b"song A").hexdigest()

    def event(kind: str, **details: object) -> Any:
        return SimpleNamespace(event_type=kind, source_path=str(source), details=details)

    events = (
        event(
            "STARTED",
            recovery_directory=str(tmp_path),
            target_path=str(target),
            playlist_source_sha256=original,
            size_bytes=6,
            modified_time_ns=stamp,
        ),
        event("PROMOTED", flac_sha256=sha256(b"converted A").hexdigest()),
        event("ORIGINAL_RECOVERY_INTENT", recovery_path=str(backup), recovery_sha256=original),
    )
    playlist: list[str] = []

    def settle(_store: Any, swaps: Any, _operation: str, _root: Path, *, commit: bool) -> bool:
        playlist[:] = [swaps[0][int(commit)].name]
        return True

    monkeypatch.setattr(conversion, "_settle_playlists", settle)
    monkeypatch.setattr(conversion, "discard_prepared_playlist_swaps", lambda *_: None)
    service: Any = object.__new__(conversion._InterruptedConversionRecovery)
    service._store = SimpleNamespace(playlist_swaps=lambda *_a, **_k: [(source, target)])
    service._note = lambda **_note: None

    assert service._recover_one(_OPERATION, events, events[-1]) == "completed"

    assert playlist == [plays]
    assert source.read_bytes() == at_its_place
    assert backup.read_bytes() == b"song A"
