"""0.7.97 part A (P3-10): the stale-fingerprint refresh run.

Example: ``library.deep_research.deferred`` listed 7,587 runs, 7,276 of them for a
stale fingerprint. ``library.fingerprint.missing`` with ``deferred_stale`` refreshes exactly those
rows (Various Artists first with ``va_first``) and names A1's completion pass as the next step. A
fake fpcalc and a temporary library only."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0766_duplicate_whole_albums import _track
from tests.unit.automation.test_v0787_fingerprint_missing import _Fpcalc

from beatneat.automation import fingerprint_runs
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    # One fpcalc at a time: with parallel workers the fake records the calls in completion order,
    # which varies on a loaded Linux runner (master CI on f7269258); va_first orders the hand-out.
    service.update_settings({"fingerprint_run_workers": 1})
    music = tmp_path / "Music"
    files = {
        "artist": _track(music / "Main Library" / "Rush" / "01 Song.mp3", title="Song", number=1),
        "va": _track(
            music / "Main Library" / "Various Artists" / "Hits" / "02 Hit.mp3",
            title="Hit",
            number=2,
        ),
        "untouched": _track(music / "Other" / "Loose.mp3", title="Loose", number=None),
    }
    service.add_root(music)
    service.scan(roots=[music])
    _Fpcalc.calls = []
    monkeypatch.setattr(fingerprint_runs, "ChromaprintAdapter", _Fpcalc)
    stale = [Path(files["artist"]), Path(files["va"])]
    monkeypatch.setattr(
        fingerprint_runs.MissingFingerprints,
        "_deferred_stale_paths",
        lambda _self, _cancelled: stale,
    )
    try:
        yield service, files
    finally:
        service.close()


def test_the_deferred_stale_rows_are_refreshed_various_artists_first(library: Any) -> None:
    service, files = library
    counted = service.invoke(
        "library.fingerprint.missing",
        {"deferred_stale": True, "va_first": True, "count_only": True},
    )
    result = service.invoke(
        "library.fingerprint.missing", {"deferred_stale": True, "va_first": True}
    )

    assert counted["selected"] == 2 and counted["deferred_stale"] is True
    assert counted["sample"] == [str(files["va"]), str(files["artist"])]
    assert result["processed"] == 2 and result["fingerprinted"] == 2
    assert _Fpcalc.calls == [str(files["va"]), str(files["artist"])]
    step = result["next_step"]
    assert step["operation"] == "library.deep_research"
    assert step["arguments"]["complete_deferred"] is True
    assert sorted(step["arguments"]["paths"]) == sorted([str(files["va"]), str(files["artist"])])


def test_deferred_stale_takes_no_paths(library: Any) -> None:
    service, files = library
    with pytest.raises(ValueError, match="deferred_stale"):
        service.fingerprint_missing(paths=[Path(files["untouched"])], deferred_stale=True)
