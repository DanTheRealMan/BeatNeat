"""Check how much file work Album Apply does while it owns SQLite's writer slot."""

from __future__ import annotations

import os
from collections import Counter
from pathlib import Path

import pytest
from tests.unit.automation.test_review_album_mode import album as album
from tests.unit.automation.test_v092_album_recording import _ALBUM, _changed
from tests.unit.automation.test_v092_reader_previews import Album
from tests.unit.automation.test_v092_review_recording import _row

from beatneat.application import exact_files, filesystem_safety
from beatneat.application.metadata_mutation import capture_source_identity
from beatneat.application.review_recording import DeferredRecordingMatch
from beatneat.automation import album_review_operations as operations
from beatneat.automation.album_review_operations import AlbumReviewAuthority
from beatneat.db.models import InventoryRecordModel


@pytest.mark.parametrize("drive", ["stable", "changing", "same_times", "unnamed"])
@pytest.mark.parametrize("replace", [False, True], ids=["count", "replacement"])
def test_album_hashes_before_lock_and_rolls_back_a_replacement(
    album: Album, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, drive: str, replace: bool
) -> None:
    """Without a lasting file number something else has to bind the bytes to the name.

    Before the lock one read is enough if the system still knows the open file by this name. On an
    "unnamed" drive it does not say, so the name is read as well. Under the lock the name is read
    again in any case. That BeatNeat holds the file open proves nothing there.
    """
    service, (one, two, _), _other = album
    args = _changed(album, tmp_path, both=True, title=True)[_ALBUM]
    authority = AlbumReviewAuthority(one, args["review_id"])
    with service.session_factory() as session:
        selections = authority.approved_selections(session)
    songs = (one, two)
    initial = {path: _row(service, path) for path in songs}

    def observation(path):
        def save(session):
            row = session.get(InventoryRecordModel, initial[path].id)
            row.fingerprint_duration_seconds = 49.0
            session.flush()
            return initial[path]

        return DeferredRecordingMatch(capture_source_identity(path), save)

    matches = [observation(path) for path in songs]
    original = two.read_bytes()
    replacement = two.with_name("replacement.mp3")
    replacement.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
    # Force equal stamps. Then only the file number or the full read can expose a substitution.
    stamp = two.stat().st_mtime_ns
    if drive in {"stable", "same_times", "unnamed"}:
        monkeypatch.setattr(operations, "_stamp", lambda info: (info.st_size, info.st_mtime_ns, 0))
        # Some shares report no change time for the open file either.
        monkeypatch.setattr(exact_files, "stamp", exact_files.version)
    else:
        stamp -= 2_000_000_000
    os.utime(replacement, ns=(stamp, stamp))
    # On Windows the open file denies its replacement. Let the test perform the swap to
    # exercise the second check too.
    actual_open = filesystem_safety.open_for_change
    actual_hash = exact_files.descriptor_content
    actual_lock = AlbumReviewAuthority.lock_for_write
    descriptors = {}
    before: Counter[Path] = Counter()
    inside: Counter[Path] = Counter()
    locked = False

    def opened(path, **options):
        if replace:
            options["share_delete"] = True
        fd = actual_open(path, **options)
        descriptors[fd] = path
        return fd

    def counted(fd, **options):
        (inside if locked else before)[descriptors[fd]] += 1
        return actual_hash(fd, **options)

    def lock(self, session):
        nonlocal locked
        if replace:
            two.rename(two.with_name("old.mp3"))
            replacement.rename(two)
        actual_lock(self, session)
        locked = True

    if drive != "stable":
        monkeypatch.setattr(exact_files, "same_id", lambda *_: False)
    if drive == "unnamed":
        monkeypatch.setattr(exact_files, "_system_name", lambda _fd: None)
    monkeypatch.setattr(filesystem_safety, "open_for_change", opened)
    monkeypatch.setattr(exact_files, "descriptor_content", counted)
    monkeypatch.setattr(AlbumReviewAuthority, "lock_for_write", lock)
    if replace:
        with pytest.raises(ValueError, match="file changed"):
            authority.save_matches(service.session_factory, matches, selections)
        assert locked and two.read_bytes() != original
        assert {path: _row(service, path) for path in songs} == initial
    else:
        authority.save_matches(service.session_factory, matches, selections)
        assert locked
        for path in songs:
            assert before[path] == (2 if drive == "unnamed" else 1)
            assert inside[path] == (0 if drive == "stable" else 1)
            assert _row(service, path).fingerprint_duration_seconds == 49.0
