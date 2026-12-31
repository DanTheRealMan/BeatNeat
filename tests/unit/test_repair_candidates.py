"""0.9.10: which Library files Repair files looks at, read from the database alone."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from tests.unit.automation.test_v08xd_audio_repairs import _store_audit

from beatneat.application import repair_candidates as candidates
from beatneat.automation.repair_files import KINDS, repairs_for
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths

_ALL = KINDS


@pytest.fixture
def library(tmp_path: Path) -> Iterator[tuple[AutomationService, Path]]:
    music = tmp_path / "Music"
    for name in (
        "a/one.mp3",
        "a/two.flac",
        "a/deep/three.m4a",
        "ab/four.mp3",
        "b/five.ogg",
        "b/six_%.MP3",
    ):
        path = music / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"not a song")
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    service.add_root(music)
    service.scan(roots=[music])
    yield service, music
    service.close()


def _names(paths: tuple[Path, ...]) -> list[str]:
    return [path.name for path in paths]


def test_the_file_names_are_those_the_repairs_fit() -> None:
    for kind, suffixes in candidates._SUFFIXES.items():
        for suffix in suffixes:
            assert kind in repairs_for(Path(f"song{suffix}")), suffix
    assert tuple(sorted(candidates._SUFFIXES)) == tuple(sorted(KINDS))


def test_the_whole_library_or_one_folder_in_folder_order(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    factory = service.session_factory
    every = candidates.repair_candidates(factory, _ALL, flagged=False)
    assert _names(every) == ["three.m4a", "one.mp3", "two.flac", "four.mp3", "six_%.MP3"]
    # A folder holds what is below it, never a neighbor whose name begins the same way.
    inside = candidates.repair_candidates(factory, _ALL, flagged=False, folder=music / "a")
    assert _names(inside) == ["three.m4a", "one.mp3", "two.flac"]
    only = candidates.repair_candidates(factory, ("final_frames",), flagged=False)
    assert _names(only) == ["one.mp3", "four.mp3", "six_%.MP3"]
    for kinds, folder in ((_ALL, None), (("flac_rebuild",), music / "a"), ((), None)):
        found = candidates.repair_candidates(factory, kinds, flagged=False, folder=folder)
        assert len(found) == candidates.count_repair_candidates(
            factory, kinds, flagged=False, folder=folder
        )
    outside = candidates.repair_candidates(factory, _ALL, flagged=False, folder=music.parent / "x")
    assert outside == ()


def test_flagged_are_todays_findings_that_a_chosen_repair_fixes(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    factory = service.session_factory
    cut = {"code": "truncated_final_frame", "severity": "fail", "message": "cut short"}
    header = {"code": "duration_header_wrong", "severity": "fail", "message": "wrong length"}
    other = {"code": "no_audio_frames", "severity": "fail", "message": "no frames"}
    _store_audit(service, music / "a" / "one.mp3", [cut, header])
    _store_audit(service, music / "ab" / "four.mp3", [header])
    _store_audit(service, music / "b" / "six_%.MP3", [other])

    def flagged(*kinds: str) -> list[str]:
        return _names(candidates.repair_candidates(factory, kinds, flagged=True))

    assert flagged(*_ALL) == ["one.mp3", "four.mp3"]
    assert flagged("final_frames") == ["one.mp3"]
    assert flagged("flac_rebuild") == []
    with factory() as session:
        assert candidates.flagged_repairs(session) == 2


def test_a_file_that_left_the_library_is_not_listed_any_more(
    library: tuple[AutomationService, Path],
) -> None:
    service, music = library
    there, gone = music / "a" / "one.mp3", music / "a" / "gone.mp3"
    assert candidates.still_in_library(service.session_factory, [there, gone]) == {there}
    assert candidates.still_in_library(service.session_factory, []) == frozenset()
