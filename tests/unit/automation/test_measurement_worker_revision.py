"""The tempo/key worker reads file revisions around bounded decoder input."""

import os
import time
from hashlib import sha256
from pathlib import Path

import pytest

from beatneat.application import metadata_mutation
from beatneat.application import source_revision as revisions
from beatneat.application.measurement_revision import MeasurementRevision
from beatneat.audio.tempo_signal import TempoKeyMeasurement
from beatneat.automation import tempo_key_batch
from beatneat.db.tempo_key_batch_repository import BatchTrack

_PCM_DIGEST = sha256(b"synthetic PCM from the decoder").hexdigest()


@pytest.mark.parametrize("changes_during_decode", [False, True])
def test_tempo_worker_uses_pcm_and_file_revision_without_reading_the_whole_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, changes_during_decode: bool
) -> None:
    source = tmp_path / "synthetic.mp3"
    source.write_bytes(b"before decode")
    # Separate creation and a same-size rewrite by a tick of the file clock, on every system.
    if changes_during_decode:
        time.sleep(0.020)
    initial = source.stat()

    def forbid_full_read(_path: Path) -> None:
        pytest.fail("The measurement worker read and hashed the whole source.")

    def decode(path: Path, **options: object) -> TempoKeyMeasurement:
        assert options.get("duration_seconds") == 99.0
        if changes_during_decode:
            path.write_bytes(b"altered bytes")
            os.utime(path, ns=(initial.st_atime_ns, initial.st_mtime_ns))
        return TempoKeyMeasurement("measured", 125.0, "A minor", 15.0, (_PCM_DIGEST,))

    monkeypatch.setattr(metadata_mutation, "capture_source_identity", forbid_full_read)
    monkeypatch.setattr(revisions, "capture_source_identity", forbid_full_read)
    monkeypatch.setattr(tempo_key_batch, "capture_source_identity", forbid_full_read, raising=False)
    monkeypatch.setattr(tempo_key_batch, "_read_track_tags", lambda _source: {})
    monkeypatch.setattr(tempo_key_batch, "analyse_file", decode)

    result = tempo_key_batch._measure_track(
        BatchTrack(1, source, initial.st_size, initial.st_mtime_ns, True, duration_seconds=99.0),
        roots=(tmp_path,),
        settings=tempo_key_batch._BoundSettings(
            bpm_policy="fill_if_empty", key_policy="fill_if_empty", ffmpeg="fixture-ffmpeg"
        ),
        ffmpeg="fixture-ffmpeg",
    )

    assert source.stat().st_size == initial.st_size
    assert source.stat().st_mtime_ns == initial.st_mtime_ns
    if changes_during_decode:
        assert result.status == "source_changed"
        assert result.tag_comparison is None
    else:
        assert result.status == "measured"
        comparison = result.tag_comparison
        assert comparison is not None
        assert comparison["proposed"] == {"bpm": 125, "initial_key": "Am"}
        assert "source_identity" not in comparison
        proof = MeasurementRevision.from_document(comparison["measurement_revision"])
        assert proof.pcm_sha256 == (_PCM_DIGEST,)
        assert proof.revision == revisions.source_revision(source)


@pytest.mark.parametrize("changed", [False, True])
def test_a_pause_after_the_vote_checkpoints_only_a_revalidated_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, changed: bool
) -> None:
    source = tmp_path / "complete.mp3"
    source.write_bytes(b"before decode")
    initial = source.stat()
    paused = False

    def decode(path: Path, **options: object) -> TempoKeyMeasurement:
        nonlocal paused
        paused = True
        if changed:
            path.write_bytes(b"replacement with a new size")
        return TempoKeyMeasurement("measured", 125.0, "A minor", 15.0, (_PCM_DIGEST,))

    monkeypatch.setattr(tempo_key_batch, "_read_track_tags", lambda _source: {})
    monkeypatch.setattr(tempo_key_batch, "analyse_file", decode)
    result = tempo_key_batch._measure_track(
        BatchTrack(1, source, initial.st_size, initial.st_mtime_ns, True, duration_seconds=15.0),
        roots=(tmp_path,),
        settings=tempo_key_batch._BoundSettings(
            bpm_policy="fill_if_empty", key_policy="fill_if_empty", ffmpeg="fixture-ffmpeg"
        ),
        ffmpeg="fixture-ffmpeg",
        is_cancelled=lambda: paused,
    )
    assert result.status == ("source_changed" if changed else "measured")
    assert bool(result.tag_comparison) is not changed
