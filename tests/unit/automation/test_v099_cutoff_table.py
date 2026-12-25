"""Every place that keeps or removes a copy, for every kind of copy at every audio cutoff.

A cutoff is a hint: a genuine lossless file of an old recording ends as early as a decoded MP3. One
synthetic library holds each kind of copy beside a genuine FLAC file, with the measurements that
real audio gave; only BeatNeat's own conversion journal proves what a file was made from.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any, NamedTuple

import pytest
from mutagen.mp4 import MP4
from tests.lossy_made_fixtures import journal_conversion
from tests.unit.automation.test_v0761_duplicate_copies import _fingerprint, _scan
from tests.unit.automation.test_v0788b_duplicate_reaudit import (
    _store,
    library,  # noqa: F401
)

from beatneat.application.replacement_copies import replacement_candidates
from beatneat.audio.synthetic_media import (
    id3_tag_bytes,
    mpeg_frames,
    write_flac,
    write_m4a,
)
from beatneat.automation.service import AutomationService
from beatneat.domain import audio_quality as aq

FULL = 21_800
CUTOFFS = (4_000, 8_000, 11_000, 15_000, 16_000, FULL)
LOSSY = ("MP3 128", "MP3 256", "MP3 320", "AAC 256", "MP3 320 brightened")
MADE = ("FLAC from MP3 128", "FLAC from MP3 320", "FLAC from AAC 256")
LOSSLESS = ("FLAC again", "FLAC with more noise", "FLAC 24-96")
MODES = [
    (model, keep, whole)
    for model in ("detailed", "basic")
    for keep in ("per_format_class", "single_best")
    for whole in (False, True)
]


class Pair(NamedTuple):
    kind: str
    cutoff: int
    genuine: str
    other: str


def _suffix(kind: str) -> str:
    return ".flac" if kind not in LOSSY else ".m4a" if "AAC" in kind else ".mp3"


def _kbps(kind: str) -> int:
    return next(rate for rate in (128, 256, 320) if str(rate) in kind)


def _profile(kind: str, cutoff: int) -> aq.QualityProfile:
    lossless = kind not in LOSSY
    high = kind == "FLAC 24-96"
    band: float = cutoff
    if "128" in kind:
        band = min(cutoff, 16_400)
    elif kind == "MP3 320 brightened":
        band = 20_100
    elif kind in LOSSY or kind in MADE:
        band = min(cutoff, 20_100)
    elif high and cutoff == FULL:
        band = 38_000
    return aq.QualityProfile(
        aq.HeaderFacts(
            codec={".m4a": "aac"}.get(_suffix(kind), _suffix(kind)[1:]),
            lossless=lossless,
            sample_rate=96_000 if high else 44_100,
            channels=2,
            bits_per_sample=(24 if high else 16) if lossless else None,
            bitrate_kbps=900.0 if lossless else float(_kbps(kind)),
            bitrate_mode=None if lossless else "cbr",
        ),
        aq.DecodedFacts(
            seconds=200.0,
            decoded_seconds=200.0,
            rms_dbfs=-18.0,
            cutoff_hz=band,
            # Noise under the band hides the edge that the clean copy shows.
            cutoff_sharpness_db=12.0 if kind == "FLAC with more noise" else 45.0,
            above_22k_db=-60.0 if band > 24_000 else -120.0,
            effective_bits=(24 if high else 16) if lossless else None,
        ),
        status="analysed",
    )


def _file(path: Path, kind: str, *, number: int, album: str, place: int | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    # Another length for each pair of albums, so no two of them hold the same samples.
    seconds = 2.0 + 0.2 * ((*LOSSY, *MADE, *LOSSLESS).index(album) if place is None else place)
    title = f"{album} Song {number}"
    if _suffix(kind) == ".mp3":
        tags = {
            "title": title,
            "artist": "The Harbor Lamps",
            "album": album,
            "track": f"{number}/{len(CUTOFFS)}",
        }
        frames = mpeg_frames(layer=3, frames=round(seconds * 38.28) + 1, kbps=_kbps(kind))
        path.write_bytes(id3_tag_bytes(tags) + frames)
        return path
    if _suffix(kind) == ".m4a":
        opened: Any = MP4(str(write_m4a(path, seconds=seconds, kbps=_kbps(kind))))  # type: ignore[no-untyped-call]
        opened.update({"\xa9nam": [title], "\xa9ART": ["The Harbor Lamps"], "\xa9alb": [album]})
        opened["trkn"] = [(number, len(CUTOFFS))]
        opened.save()
        return path
    high = kind == "FLAC 24-96"
    return write_flac(
        path,
        seconds=seconds if kind == "genuine" else seconds + 0.02,
        sample_rate=96_000 if high else 44_100,
        channels=2,
        comments={
            "TITLE": title,
            "ARTIST": "The Harbor Lamps",
            "ALBUM": album,
            "ALBUMARTIST": "The Harbor Lamps",
            "TRACKNUMBER": str(number),
            "TRACKTOTAL": str(len(CUTOFFS)),
        },
    )


@pytest.fixture
def shelf(library: tuple[AutomationService, Path]) -> Iterator[Any]:  # noqa: F811
    """The service and the pairs, each kind of copy as one whole album in the preferred folder."""

    service, music = library
    pairs: list[Pair] = []
    profiles: list[tuple[Path, aq.QualityProfile]] = []
    for kind in (*LOSSY, *MADE, *LOSSLESS):
        for number, cutoff in enumerate(CUTOFFS, 1):
            name = f"0{number} Song"
            genuine = _file(
                music / "Device Copies" / f"Beside {kind}" / f"{name}.flac",
                "genuine",
                number=number,
                album=kind,
            )
            other = _file(
                music / "Main Library" / kind / f"{name}{_suffix(kind)}",
                kind,
                number=number,
                album=kind,
            )
            if kind in MADE:
                _made(service, other, kind)
            pairs.append(Pair(kind, cutoff, str(genuine), str(other)))
            profiles += [(genuine, _profile("genuine", cutoff)), (other, _profile(kind, cutoff))]
    _scan(service, music)
    for index, pair in enumerate(pairs, 1):
        _fingerprint(service, [Path(pair.genuine), Path(pair.other)], f"{index:064x}")
    yield service, pairs, profiles


def _made(service: AutomationService, path: Path, kind: str) -> None:
    """The journal of BeatNeat's conversion of a lossy file to ``path``; that file is gone."""

    source = path.with_suffix(".m4a" if "AAC" in kind else ".mp3")
    source.write_bytes(mpeg_frames(layer=3, frames=78, kbps=320))
    journal_conversion(
        service.session_factory,
        source,
        path,
        kbps=float(_kbps(kind)),
        codec="aac" if "AAC" in kind else "mp3",
    )
    source.unlink()


def _measure(service: AutomationService, profiles: list[tuple[Path, aq.QualityProfile]]) -> None:
    for path, profile in profiles:
        _store(service, path, profile)


def _wrong(pair: Pair, gone: set[str], *, classes: bool) -> str | None:
    """Why the files ``gone`` without a person's choice are wrong for one pair (None: right)."""

    if pair.kind not in LOSSLESS and pair.genuine in gone:
        return "a genuine lossless file goes for a lossy one"
    if classes and pair.kind not in LOSSLESS and pair.other in gone:
        return "the best copy of each kind stays"
    if {pair.genuine, pair.other} <= gone:
        return "both copies go"
    if pair.kind == "FLAC 24-96" and pair.other in gone and pair.cutoff != FULL:
        return "a 24/96 transfer goes for its CD copy"
    return None


def test_no_place_removes_a_genuine_lossless_file_for_its_cutoff(shelf: Any) -> None:
    service, pairs, profiles = shelf
    _measure(service, profiles)
    wrong: list[tuple[Any, ...]] = []
    for model, keep, whole in MODES:
        classes = keep == "per_format_class"
        service.update_settings(
            {
                "duplicate_copies_quality_model": model,
                "duplicate_copies_keep_per_format_class": keep,
                "duplicate_copies_keep_whole_albums": whole,
            }
        )
        items = service.audit_duplicate_copies(statuses=["copies"])["items"]
        assert len(items) == len(pairs)
        assert {item["album_rule"] == "album_vs_album" for item in items} == {whole}
        by_path = {member["path"]: item for item in items for member in item["members"]}
        for pair in pairs:
            group = by_path[pair.genuine]
            assert group is by_path[pair.other]
            gone = set(group["remove_paths"]) if group["removable"] else set()
            place = "whole albums" if whole else "duplicates"
            if why := _wrong(pair, gone, classes=classes):
                wrong.append((why, place, model, keep, pair.kind, pair.cutoff))
            real = next(it for it in group["members"] if it["path"] == pair.genuine)
            if not real["lossless"] or real["made_from"]:
                wrong.append(("called lossy", place, model, keep, pair.kind, pair.cutoff))
            settled = pair.kind in {"FLAC again", "FLAC with more noise"} or (
                not classes
                and (pair.kind in MADE or pair.kind in {"MP3 128", "MP3 256", "MP3 320", "AAC 256"})
            )
            if settled and len(gone) != 1:
                # Nothing is in doubt between two copies that end at the same frequency.
                wrong.append(("held", *group["not_removable"], model, keep, *pair[:2]))
        paths = [Path(path) for pair in pairs for path in (pair.genuine, pair.other)]
        plan = service.preview_duplicate_copies_removal(paths=paths, synchronize_plex=False)
        planned = {
            path for group in plan["groups"] if group["removable"] for path in group["remove_paths"]
        }
        for pair in pairs:
            if why := _wrong(pair, planned, classes=classes):
                wrong.append((why, "a removal's preview", model, keep, pair.kind, pair.cutoff))
    assert not wrong, "\n".join(map(str, wrong))


def test_auto_deduplicate_never_takes_a_genuine_lossless_file_for_a_lossy_one(shelf: Any) -> None:
    service, pairs, profiles = shelf
    _measure(service, profiles)
    plan = service.preview_auto_deduplicate()["plan"]["groups"]
    assert len(plan) == len(pairs)
    planned = {path for group in plan for path in group["remove_paths"]}
    held = {entry["path"]: entry["reason"] for group in plan for entry in group.get("refused", [])}
    wrong = [
        (why, pair.kind, pair.cutoff)
        for pair in pairs
        if (why := _wrong(pair, planned, classes=False))
    ]
    assert not wrong, "\n".join(map(str, wrong))
    # Two copies with the same band: one of them goes, nobody is asked.
    for pair in pairs:
        if pair.kind == "FLAC again":
            assert len({pair.genuine, pair.other} & planned) == 1, (pair.cutoff, held)


@pytest.mark.parametrize("keep", ["per_format_class", "single_best"])
def test_find_swaps_never_brings_a_lossy_copy_back_for_a_genuine_one(shelf: Any, keep: str) -> None:
    service, pairs, profiles = shelf
    service.update_settings(
        {
            "duplicate_copies_keep_per_format_class": "single_best",
            "duplicate_copies_keep_whole_albums": False,
        }
    )
    lossy = [pair for pair in pairs if pair.kind in LOSSY]
    paths = [Path(path) for pair in lossy for path in (pair.genuine, pair.other)]
    plan = service.preview_duplicate_copies_removal(paths=paths, synchronize_plex=False)
    result = service.execute_duplicate_copies_removal(
        paths=paths, confirmation_id=str(plan["confirmation_id"]), synchronize_plex=False
    )
    places = {
        removed["path"]: Path(removed["recovery_path"])
        for group in result["groups"]
        for removed in group["removed"]
    }
    assert set(places) == {pair.other for pair in lossy}
    _measure(
        service,
        [
            (places.get(str(path), path), profile)
            for path, profile in profiles
            if path.exists() or str(path) in places
        ],
    )
    for model in ("detailed", "basic"):
        service.update_settings(
            {
                "duplicate_copies_quality_model": model,
                "duplicate_copies_keep_per_format_class": keep,
            }
        )
        items = service.preview_duplicates_reaudit()["items"]
        gone = {path for item in items for path in item["remove"]}
        assert gone.isdisjoint(pair.genuine for pair in lossy), (model, items)


@pytest.mark.parametrize("sensitivity", ["balanced", "aggressive", "off"])
def test_replacements_of_a_damaged_song_call_a_genuine_file_lossless(
    shelf: Any, sensitivity: str
) -> None:
    service, pairs, profiles = shelf
    _measure(service, profiles)
    service.update_settings({"duplicate_copies_transcode_sensitivity": sensitivity})
    offered = {
        candidate["path"]: candidate
        for start in range(0, len(pairs), 50)
        for entry in replacement_candidates(
            service.session_factory, [Path(pair.other) for pair in pairs[start : start + 50]]
        )
        for candidate in entry["candidates"]
    }
    for pair in pairs:
        found = offered[pair.genuine]
        assert found["lossless"] is True and "made_from" not in found, pair


# The copy with the clearly higher known bit rate, and the other one.
KNOWN_RATES = [
    ("MP3 256", "FLAC from MP3 128"),
    ("MP3 320", "FLAC from MP3 128"),
    ("AAC 256", "FLAC from MP3 128"),
    ("FLAC from MP3 320", "MP3 128"),
    ("FLAC from AAC 256", "MP3 128"),
]


@pytest.mark.parametrize("preferred", ["the better copy", "the other copy"])
def test_a_made_file_and_a_real_lossy_copy_are_compared_by_their_known_bit_rates(
    library: tuple[AutomationService, Path],  # noqa: F811
    preferred: str,
) -> None:
    """Where the recording itself ends early, the measured audio says nothing of their rates."""

    service, music = library
    folders = ["Main Library", "Device Copies"]
    if preferred == "the other copy":
        folders.reverse()
    rows: list[tuple[str, str, int, str, str]] = []
    profiles: list[tuple[Path, aq.QualityProfile]] = []
    for cutoff in (8_000, 15_000, FULL):
        for better, worse in KNOWN_RATES:
            place = len(rows) // 4
            album = f"{better} beside {worse} {cutoff}"
            for number in range(1, 5):
                paths = [
                    music / folder / f"Album {place}" / f"0{number} Song{_suffix(kind)}"
                    for folder, kind in zip(folders, (better, worse), strict=True)
                ]
                for path, kind in zip(paths, (better, worse), strict=True):
                    _file(path, kind, number=number, album=album, place=place)
                    if kind in MADE:
                        _made(service, path, kind)
                    profiles.append((path, _profile(kind, cutoff)))
                rows.append((better, worse, cutoff, str(paths[0]), str(paths[1])))
    _scan(service, music)
    for index, row in enumerate(rows, 1):
        _fingerprint(service, [Path(row[3]), Path(row[4])], f"{index:064x}")
    wrong: list[tuple[Any, ...]] = []
    for analysed in (False, True):
        if analysed:
            _measure(service, profiles)
        for model, keep, whole in MODES:
            service.update_settings(
                {
                    "duplicate_copies_quality_model": model,
                    "duplicate_copies_keep_per_format_class": keep,
                    "duplicate_copies_keep_whole_albums": whole,
                }
            )
            items = service.audit_duplicate_copies(statuses=["copies"])["items"]
            assert len(items) == len(rows)
            by_path = {member["path"]: item for item in items for member in item["members"]}
            for better, worse, cutoff, good, poor in rows:
                group = by_path[good]
                assert group is by_path[poor]
                gone = set(group["remove_paths"]) if group["removable"] else set()
                mode = (analysed, model, keep, whole, better, worse, cutoff)
                if good in gone:
                    wrong.append(("the higher bit rate goes", *mode))
                # Without an early end nothing is in doubt.
                settled = cutoff == FULL or not analysed or model == "basic"
                if settled and gone != {poor}:
                    wrong.append(("held", *group["not_removable"], *mode))
        planned = {
            path
            for group in service.preview_auto_deduplicate()["plan"]["groups"]
            for path in group["remove_paths"]
        }
        wrong += [("Auto Deduplicate", analysed, *row[:3]) for row in rows if row[3] in planned]
    assert not wrong, "\n".join(map(str, wrong))
