"""Third independent check of 0.8.65's "one unreadable file" part, on the joined version.

Synthetic fixtures only, built in each test's own temporary folder.
"""

from __future__ import annotations

import shutil
import struct
import subprocess
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import pytest

from beatneat.application.uat_seed import UatSeedResult, seed_synthetic_uat
from beatneat.application.unreadable_files import health_fingerprint_failures
from beatneat.audio.lossless_codec import FfmpegCodec
from beatneat.automation.service import AutomationService
from beatneat.db.repositories import InventoryRepository

TEMPO = "library.tempo_key.batch.measure"


@pytest.fixture
def library(
    temporary_worker_limit: None, tmp_path: Path
) -> Iterator[tuple[AutomationService, UatSeedResult]]:
    if not FfmpegCodec().availability().available:
        pytest.skip("FFmpeg is needed for the real decode.")
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-verify2")
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.update_settings({"worker_processes": 1})
        yield service, seeded


def _seen(service: AutomationService, path: Path) -> tuple[object, ...]:
    with service.session_factory() as session:
        record = InventoryRepository(session).get_by_path(path)
    assert record is not None
    return record.status, str(record.fingerprint_state), record.fingerprint_failure_kind


def _box(kind: bytes, payload: bytes) -> bytes:
    return struct.pack(">I", 8 + len(payload)) + kind + payload


def _cut_short() -> bytes:
    head = _box(b"ftyp", b"M4A \x00\x00\x02\x00M4A mp42isom\x00\x00\x00\x00")
    return (head + _box(b"mdat", bytes(200 * 1024)))[: 51 * 1024]


@pytest.mark.parametrize(
    ("name", "payload"),
    [
        ("Zeros.m4a", bytes(256 * 1024)),
        ("Cut short.m4a", _cut_short()),
        ("Zeros.flac", bytes(64 * 1024)),
        ("Zeros.ogg", bytes(64 * 1024)),
        # The scan opens it (an MP3 without tags): its failed fingerprint is the evidence.
        pytest.param(
            "Zeros.mp3",
            bytes(64 * 1024),
            marks=pytest.mark.skipif(
                shutil.which("fpcalc") is None, reason="fpcalc is needed for the real fingerprint"
            ),
        ),
        ("Empty.mp3", b""),
        ("Ten bytes.m4a", b"0123456789"),
    ],
    ids=["zeros-m4a", "cut-m4a", "zeros-flac", "zeros-ogg", "zeros-mp3", "empty-mp3", "ten-m4a"],
)
def test_a_truly_unreadable_file_is_in_the_unreadable_list(library, name, payload) -> None:
    """The files that stopped earlier runs: no reader can make anything of them. After the
    usual jobs (scan, fingerprinting, tempo and key) the user must find them in Unreadable
    files, whose count Home shows."""

    service, seeded = library
    path = seeded.source_path.with_name(name)
    path.write_bytes(payload)
    service.scan(roots=[path.parent])
    if shutil.which("fpcalc") is not None:  # without it the file stays unfingerprinted, as here
        service.invoke("library.fingerprint.missing", {"paths": [str(path)]})
    run = service.invoke(TEMPO, {"scope": {"paths": [str(path)]}})
    assert run["status"] == "completed"
    results = service.invoke("library.tempo_key.batch.results", {"run_id": run["run_id"]})
    [measured] = results["items"]
    assert "may still play" not in measured["reason"]
    if not payload:
        assert measured["reason"] == "The file is empty."
    listed = service.list_unreadable_files(paths=[path])
    home = health_fingerprint_failures(service.session_factory).unreadable_line
    found = listed["count"] + listed["measurement_failures"]["count"]
    assert (found, home) == (1, "1 file BeatNeat can't read"), _seen(service, path)


def test_a_picture_only_file_is_listed_and_a_repaired_one_is_not(library, tmp_path) -> None:
    """The one case the new rule covers (no audio stream), then the same file made whole."""

    service, seeded = library
    path = seeded.source_path.with_name("Video only.m4a")
    ffmpeg = str(FfmpegCodec().availability().ffmpeg)
    command = [ffmpeg, "-v", "error", "-y", "-f", "lavfi"]
    subprocess.run(
        [*command, "-i", "color=d=1:s=64x64", "-c:v", "mpeg4", "-f", "mp4", str(path)], check=True
    )
    service.scan(roots=[path.parent])
    service.invoke(TEMPO, {"scope": {"paths": [str(path)]}})
    assert service.list_unreadable_files(paths=[path])["measurement_failures"]["count"] == 1
    subprocess.run([*command, "-i", "anoisesrc=d=20:c=pink", "-f", "mp4", str(path)], check=True)
    service.scan(roots=[path.parent])
    listed = service.list_unreadable_files(paths=[path])
    assert listed["count"] + listed["measurement_failures"]["count"] == 0
