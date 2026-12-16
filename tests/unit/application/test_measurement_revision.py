"""Bounded measurement proofs do not stand in for whole-file digests."""

import os
import time
from hashlib import sha256
from pathlib import Path

import pytest

from beatneat.application.measurement_revision import MeasurementRevision
from beatneat.application.source_revision import read_source, source_revision


def test_reading_the_original_bytes_at_preview_matches_the_measurement_revision(
    tmp_path: Path,
) -> None:
    path = tmp_path / "synthetic.mp3"
    path.write_bytes(b"original audio content")
    # The fixture must predate a tick of the file clock before the rewrite, on every system.
    time.sleep(0.020)
    pcm_digest = sha256(b"pcm bytes from the decoded window").hexdigest()
    measured = MeasurementRevision(source_revision(path), (pcm_digest,))
    proof = MeasurementRevision.from_document(measured.document())

    exact = read_source(path)
    assert proof == measured
    assert exact.revision == proof.revision
    assert exact.sha256 == sha256(b"original audio content").hexdigest()
    assert exact.sha256 != pcm_digest

    stat = path.stat()
    path.write_bytes(b"modified audio content")
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    changed = read_source(path)
    assert changed.revision[:2] == proof.revision[:2]
    assert changed.revision != proof.revision


def test_the_digests_of_all_three_windows_round_trip() -> None:
    pcm = tuple(sha256(window).hexdigest() for window in (b"opening", b"middle", b"later"))
    proof = MeasurementRevision((42, 17, 3, 25, 40), pcm)
    assert MeasurementRevision.from_document(proof.document()) == proof


@pytest.mark.parametrize(
    "change",
    [
        {"pcm_sha256": []},
        {"pcm_sha256": ["A" * 64]},
        {"pcm_sha256": ["a" * 63]},
        {"pcm_sha256": ["a" * 64] * 4},
        {"file_id": 0},
        {"change_time": 0},
        {"size_bytes": True},
        {"unrecognized": 123},
    ],
)
def test_a_malformed_measurement_proof_is_refused(change: dict[str, object]) -> None:
    document = MeasurementRevision((42, 17, 3, 25, 40), ("a" * 64,)).document()
    with pytest.raises(ValueError, match="measurement evidence"):
        MeasurementRevision.from_document(document | change)
