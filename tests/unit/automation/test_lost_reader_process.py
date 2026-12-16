"""A lost isolated process is a named failure through each reader's normal result."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from beatneat.application import scan_service
from beatneat.automation import (
    audio_quality_runs,
    cover_facts_runs,
    decode_verify_runs,
    tempo_key_batch,
)
from beatneat.config import UserSettings
from beatneat.db.tempo_key_batch_repository import BatchTrack

_REASON = "BeatNeat's helper process stopped while reading this file"


def _lost(_function: Any, items: Any, **options: Any) -> Iterator[Any]:
    for item in items:
        yield options["on_worker_loss"](item, _REASON)


def test_failed_tempo_read_has_a_retryable_checkpoint(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setattr(tempo_key_batch, "ordered_map", _lost)
    tracks = [BatchTrack(i, tmp_path / f"{i}.mp3", 100, 1, True) for i in range(2)]
    settings = tempo_key_batch._BoundSettings.from_settings(UserSettings())
    results = list(
        tempo_key_batch._measure_tracks(tracks, (tmp_path,), settings, "", 2, lambda: False)
    )
    assert [result.path for result in results] == [track.path for track in tracks]
    for i, result in enumerate(results):
        checkpoint = result.checkpoint(i)
        assert checkpoint.outcome == "read_failed"
        assert not checkpoint.has_suggestion and not checkpoint.retain_bpm
        assert json.loads(checkpoint.document)["reason"] == _REASON
        assert tempo_key_batch.retryable_track_failure(result.status, result.failure_kind)


def test_failed_check_and_analysis_do_not_build_measurements(monkeypatch: Any) -> None:
    monkeypatch.setattr(decode_verify_runs, "ordered_map", _lost)
    monkeypatch.setattr(audio_quality_runs, "ordered_map", _lost)
    paths = ["first.mp3", "second.mp3"]
    verify = decode_verify_runs._Verifier(workers=2, ffmpeg=None, is_cancelled=None)
    analyse = audio_quality_runs._Analyser(
        None, workers=2, ffmpeg=None, seconds=1, decode=True, is_cancelled=None
    )
    expected = [(path, None, None, _REASON) for path in paths]
    assert list(verify.run(paths)) == expected
    assert list(analyse.run(paths)) == expected
    walk = decode_verify_runs.DecodeVerifyRuns._stream_outcomes
    assert list(walk([(p, 100, 1) for p in paths], 2, lambda: False)) == [
        (path, None, 0, _REASON) for path in paths
    ]


def test_failed_cover_reads_are_named_and_save_nothing(monkeypatch: Any) -> None:
    monkeypatch.setattr(cover_facts_runs, "ordered_map", _lost)
    monkeypatch.setattr(cover_facts_runs, "configured_worker_processes", lambda: 2)
    saved: list[Any] = []
    store = SimpleNamespace(put_many=lambda entries: saved.extend(entries) or len(entries))
    monkeypatch.setattr(cover_facts_runs, "CoverFactsStore", lambda _: store)
    targets = [cover_facts_runs.ReadTarget(i, f"{i}.mp3", 100, 1) for i in range(2)]
    report = cover_facts_runs.read_targets(None, targets, workers=2, record_activity=False)
    assert not saved and report["by_outcome"] == {"failed": 2}
    assert report["failures"] == [{"path": item.path, "reason": _REASON} for item in targets]


def test_failed_scan_inspection_reaches_the_file_error_path(
    tmp_path: Path, monkeypatch: Any
) -> None:
    monkeypatch.setattr(scan_service, "ordered_map", _lost)
    paths = [tmp_path / f"{i}.mp3" for i in range(2)]
    for path in paths:
        path.touch()
    reader = SimpleNamespace(
        _stored_identities=lambda *_: {},
        _stats=lambda names: [path.stat() for path in names],
        _detached_inspector=lambda: str,
        _processes=2,
        _cover_facts_at_scan=True,
    )
    entries = [(path, None) for path in paths]
    prepared = list(scan_service.ScanService._prepare_block(reader, entries, None, lambda: {}))
    assert [file.path for file in prepared] == paths
    for file in prepared:
        with pytest.raises(OSError, match=_REASON):
            file.inspection()
