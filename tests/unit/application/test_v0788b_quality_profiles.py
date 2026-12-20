"""0.7.88 part B: where a duplicates audit's profiles come from (``application/audio_quality``).

A copy's cached profile wins; without one, ``headers`` mode reads the headers of a cluster's
copies side by side (a header read over the share waits on its latency), keeps them in the
process memo for the execute and never stores them; ``decode`` decodes at most its budget; ``off``
reads nothing. A fake analyser and a temporary database only.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

import pytest

from beatneat.application.audio_quality import AnalysisSettings, QualityProfiles, clear_memo
from beatneat.db.audio_quality_repository import AudioQualityStore, ProfileEntry
from beatneat.db.engine import create_database, create_session_factory
from beatneat.domain import audio_quality as aq


class _Analyser:
    """Records each read, how many ran at once, and whether it decoded."""

    def __init__(self, delay: float = 0.05) -> None:
        self.delay = delay
        self.calls: list[tuple[str, bool]] = []
        self.running = 0
        self.most = 0
        self.lock = threading.Lock()

    def __call__(
        self, path: Path, *, ffmpeg: str | None, seconds: int = 0, decode: bool = True
    ) -> aq.QualityProfile:
        with self.lock:
            self.calls.append((path.name, decode))
            self.running += 1
            self.most = max(self.most, self.running)
        time.sleep(self.delay)
        with self.lock:
            self.running -= 1
        header = aq.HeaderFacts(codec="mp3", bitrate_kbps=192.0, bitrate_mode="vbr")
        if "bad" in path.name:
            return aq.QualityProfile(header=header, status="failed", error="unreadable")
        if decode:
            return aq.QualityProfile(
                header=header, decoded=aq.DecodedFacts(seconds=10.0), status="analysed"
            )
        return aq.QualityProfile(header=header, status="header_only")


@pytest.fixture
def session_factory(tmp_path: Path) -> Any:
    clear_memo()
    try:
        yield create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    finally:
        clear_memo()


def _settings(mode: str, budget: int = 32) -> AnalysisSettings:
    return AnalysisSettings(
        enabled=True,
        seconds=0,
        workers=3,
        on_preview=mode,  # type: ignore[arg-type]
        preview_max_files=budget,
        skip_folders=(),
        ffmpeg_executable="ffmpeg",
    )


# A share folder in the host's own spelling (0.7.95): ``M:\Music\a`` on Windows, ``M:/Music/a``
# elsewhere, so ``Path(path).name`` (what the analyser records) is the file name on every host.
_FOLDER = Path("M:/Music/a")


def _files(count: int) -> list[tuple[str, int, int]]:
    return [
        (str(_FOLDER / f"{index:02d}.mp3"), 1_000 + index, 7_000 + index) for index in range(count)
    ]


def test_headers_are_read_side_by_side_and_kept_for_the_execute(session_factory: Any) -> None:
    files = _files(6)
    cached_path, cached_size, cached_mtime = files[0]
    AudioQualityStore(session_factory).put_many(
        [
            ProfileEntry(
                cached_path,
                cached_size,
                cached_mtime,
                aq.QualityProfile(
                    header=aq.HeaderFacts(codec="mp3"),
                    decoded=aq.DecodedFacts(seconds=10.0),
                    status="analysed",
                ),
            )
        ]
    )
    analyser = _Analyser()
    profiles = QualityProfiles(session_factory, _settings("headers"), analyser=analyser)
    profiles.prefetch(files)
    assert sorted(name for name, _decode in analyser.calls) == [f"{n:02d}.mp3" for n in range(1, 6)]
    assert analyser.most > 1  # side by side
    assert all(not decode for _name, decode in analyser.calls)
    for path, size, mtime in files:
        assert profiles.profile(path, size, mtime) is not None
    assert len(analyser.calls) == 5  # profile() found every one
    document = profiles.document()
    assert document["cached"] == 1 and document["headers_read"] == 5 and not document["stored"]
    # The execute's audit (another QualityProfiles in the same process) reads nothing again.
    again = _Analyser()
    execute = QualityProfiles(session_factory, _settings("headers"), analyser=again)
    execute.prefetch(files)
    assert [execute.profile(*item) is not None for item in files] == [True] * 6
    assert again.calls == [] and execute.document()["read_in_this_process"] == 5
    # Nothing was stored by the preview.
    assert AudioQualityStore(session_factory).counts() == {"analysed": 1, "decoded": 1}


def test_a_failed_header_is_none_and_off_and_decode_modes(session_factory: Any) -> None:
    files = [*_files(2), (str(_FOLDER / "bad.mp3"), 5, 6)]
    analyser = _Analyser(delay=0.0)
    profiles = QualityProfiles(session_factory, _settings("headers"), analyser=analyser)
    profiles.prefetch(files)
    assert profiles.profile(*files[2]) is None
    assert profiles.document()["unavailable"] == 1
    clear_memo()
    off = _Analyser(delay=0.0)
    quiet = QualityProfiles(session_factory, _settings("off"), analyser=off)
    quiet.prefetch(files)
    assert [quiet.profile(*item) for item in files] == [None, None, None] and off.calls == []
    clear_memo()
    decoder = _Analyser(delay=0.0)
    decoding = QualityProfiles(session_factory, _settings("decode", budget=1), analyser=decoder)
    decoding.prefetch(files)
    assert decoder.calls == []  # decode mode reads in profile(), within its budget
    first = decoding.profile(*files[0])
    second = decoding.profile(*files[1])
    assert first is not None and first.decoded is not None
    assert second is not None and second.decoded is None
    assert [decode for _name, decode in decoder.calls] == [True, False]
