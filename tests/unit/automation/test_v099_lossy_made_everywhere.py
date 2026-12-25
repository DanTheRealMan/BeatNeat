"""Every place that keeps or removes a copy counts a file made from a lossy one as its source.

Synthetic files and conversions written into the journal: no FFmpeg, no fpcalc.
"""

from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from scripts import check_lossy_made_removals as past
from sqlalchemy import select
from tests.lossy_made_fixtures import journal_conversion
from tests.unit.automation.test_v0761_duplicate_copies import _copies, _fingerprint, _scan
from tests.unit.automation.test_v0788b_duplicate_reaudit import (
    _remove,
    _store,
    library,  # noqa: F401
)

from beatneat.application.duplicate_service import DuplicateAnalysisService, unproven_keeper
from beatneat.application.replacement_copies import replacement_candidates
from beatneat.audio.synthetic_media import id3_tag_bytes, mpeg_frames, write_flac
from beatneat.automation.service import AutomationService
from beatneat.db.audio_origin_repository import AudioOriginRepository
from beatneat.db.models import InventoryRecordModel
from beatneat.domain import audio_quality as aq
from beatneat.domain import duplicate_copies as rules
from beatneat.domain.duplicate_albums import path_key

Library = tuple[AutomationService, Path]


def _flac(path: Path, title: str, *, number: int = 1, seconds: float = 2.0, **o: Any) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    return write_flac(
        path,
        seconds=seconds,
        **{"sample_rate": 44_100, "channels": 2} | o,
        comments={
            "TITLE": title,
            "ARTIST": "The Harbor Lamps",
            "ALBUM": "Breakwater",
            "ALBUMARTIST": "The Harbor Lamps",
            "TRACKNUMBER": str(number),
            "TRACKTOTAL": "4",
        },
    )


def _mp3(path: Path, title: str, *, number: int = 1, seconds: float = 2.0) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tags = {
        "title": title,
        "artist": "The Harbor Lamps",
        "album": "Breakwater",
        "album_artist": "The Harbor Lamps",
        "track": f"{number}/4",
    }
    frames = mpeg_frames(layer=3, frames=round(seconds * 38.28) + 1, kbps=320)
    path.write_bytes(id3_tag_bytes(tags) + frames)
    return path


def _made(service: AutomationService, path: Path, title: str, **options: Any) -> Path:
    """A FLAC file with the journal of its conversion from an MP3 file that is gone since."""

    _flac(path, title, **options)
    source = path.with_suffix(".mp3")
    source.write_bytes(mpeg_frames(layer=3, frames=80, kbps=320))
    journal_conversion(service.session_factory, source, path)
    source.unlink()
    return path


def _pair(given: Library) -> tuple[Path, Path]:
    """A made file in the preferred folder, and the real copy in the last one."""

    service, music = given
    made = _made(service, music / "Main Library" / "Low Tide.flac", "Low Tide")
    real = _flac(music / "Device Copies" / "Low Tide.flac", "Low Tide", seconds=2.02)
    _scan(service, music)
    return made, real


def _analysed(bits: int = 16, rate: int = 44_100, cutoff: float = 21_800.0) -> aq.QualityProfile:
    return aq.QualityProfile(
        aq.HeaderFacts(
            codec="flac", lossless=True, sample_rate=rate, channels=2, bits_per_sample=bits
        ),
        aq.DecodedFacts(
            seconds=200.0,
            decoded_seconds=200.0,
            rms_dbfs=-18.0,
            cutoff_hz=cutoff,
            cutoff_sharpness_db=45.0,
            effective_bits=bits,
        ),
        status="analysed",
    )


def _as_before_0_9_9(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    monkeypatch.setattr(AudioOriginRepository, "made_files", lambda _self: [])
    return monkeypatch


@pytest.mark.parametrize("model", ["basic", "detailed"])
def test_a_whole_album_made_from_mp3_files_goes_for_the_real_one(
    library: Library,  # noqa: F811
    model: str,
) -> None:
    service, music = library
    titles = ["Low Tide", "Lantern", "Salt", "Harbor Light"]
    made = [
        _made(
            service,
            music / "Main Library" / "Breakwater" / f"0{n} {title}.flac",
            title,
            number=n,
            seconds=1.0 + n / 2,
        )
        for n, title in enumerate(titles, 1)
    ]
    real = [
        _flac(
            music / "Device Copies" / "Breakwater" / f"0{n} {title}.flac",
            title,
            number=n,
            seconds=1.02 + n / 2,
        )
        for n, title in enumerate(titles, 1)
    ]
    _scan(service, music)
    for n, paths in enumerate(zip(made, real, strict=True)):
        _fingerprint(service, list(paths), f"{n:x}" * 64)
    service.update_settings(
        {
            "duplicate_copies_quality_model": model,
            "duplicate_copies_keep_per_format_class": "single_best",
            "duplicate_copies_whole_album_min_tracks": 4,
        }
    )
    groups = _copies(list(service.audit_duplicate_copies(statuses=["copies"])["items"]))
    assert len(groups) == 4
    for group in groups:
        assert group["album_rule"] == "album_vs_album"
        assert Path(group["kept_path"]) in real and group["removable"], group["not_removable"]
        assert [Path(path) in made for path in group["remove_paths"]] == [True]

    # The best copy of each kind: the album made from MP3 files is the best lossy album.
    service.update_settings({"duplicate_copies_keep_per_format_class": "per_format_class"})
    for group in _copies(list(service.audit_duplicate_copies(statuses=["copies"])["items"])):
        assert len(group["kept_paths"]) == 2 and group["remove_paths"] == []


def test_the_person_may_keep_the_made_file(library: Library) -> None:  # noqa: F811
    service, _music = library
    made, real = _pair(library)
    _fingerprint(service, [made, real], "a" * 64)
    # The best copy of each kind: the made file is the lossy one, so both stay.
    (group,) = _copies(list(service.audit_duplicate_copies(statuses=["copies"])["items"]))
    assert sorted(group["kept_paths"]) == sorted([str(made), str(real)])
    service.update_settings({"duplicate_copies_keep_per_format_class": "single_best"})
    (group,) = _copies(list(service.audit_duplicate_copies(statuses=["copies"])["items"]))
    assert group["kept_path"] == str(real)
    plan = service.preview_duplicate_copies_removal(
        paths=[made, real], keep={group["group_id"]: made}, synchronize_plex=False
    )
    assert plan["files_removed"] == 1
    (planned,) = plan["groups"]
    assert planned["kept_paths"] == [str(made)] and planned["not_removable"] == []


@pytest.mark.parametrize("model", ["basic", "detailed"])
@pytest.mark.parametrize("keep", ["per_format_class", "single_best"])
def test_a_mixed_album_never_takes_a_lossless_song_for_a_lossy_one(
    library: Library,  # noqa: F811
    model: str,
    keep: str,
) -> None:
    """The better whole album holds one song as an MP3 file; the other one has it lossless."""

    service, music = library
    titles = ["Low Tide", "Lantern", "Salt", "Harbor Light"]
    groups: list[tuple[Path, Path]] = []
    for n, title in enumerate(titles, 1):
        name, length = f"0{n} {title}", 1.0 + n / 2
        better = music / "Main Library" / "Breakwater" / name
        other = music / "Device Copies" / "Breakwater" / name
        if n < 4:
            kept = _flac(better.with_suffix(".flac"), title, number=n, seconds=length)
        else:
            kept = _mp3(better.with_suffix(".mp3"), title, number=n, seconds=length)
        if n in {1, 4}:
            gone = _flac(other.with_suffix(".flac"), title, number=n, seconds=length + 0.02)
        else:
            gone = _mp3(other.with_suffix(".mp3"), title, number=n, seconds=length)
        groups.append((kept, gone))
    _scan(service, music)
    for n, paths in enumerate(groups):
        _fingerprint(service, list(paths), f"{n:x}" * 64)
    service.update_settings(
        {
            "duplicate_copies_quality_model": model,
            "duplicate_copies_keep_per_format_class": keep,
            "duplicate_copies_whole_album_min_tracks": 4,
        }
    )
    # The other album is removed whole or not at all: all of it stays.
    found = _copies(list(service.audit_duplicate_copies(statuses=["copies"])["items"]))
    assert len(found) == 4
    for group in found:
        assert group["album_rule"] == "album_vs_album" and len(group["kept_paths"]) == 2
        assert group["remove_paths"] == [] and group["not_removable"] == ["album_removal_blocked"]
    plan = service.preview_duplicate_copies_removal(
        paths=[path for pair in groups for path in pair], synchronize_plex=False
    )
    assert plan["files_removed"] == 0


@pytest.mark.parametrize("chosen", ["the kept lossless copy", "the MP3 file"])
def test_a_choice_releases_only_what_it_decides(
    library: Library,  # noqa: F811
    chosen: str,
) -> None:
    """The best of each kind stays: an unmeasured 48 kHz file, held against the CD copy, and an
    MP3 file."""

    service, music = library
    cd = _flac(music / "Device Copies" / "Low Tide.flac", "Low Tide")
    claimed = _flac(
        music / "Main Library" / "Low Tide.flac", "Low Tide", seconds=2.02, sample_rate=48_000
    )
    mp3 = _mp3(music / "Main Library" / "Low Tide.mp3", "Low Tide")
    _scan(service, music)
    files = [cd, claimed, mp3]
    _fingerprint(service, files, "c" * 64)
    service.update_settings({"duplicate_copies_quality_model": "detailed"})
    for path, rate in ((cd, 44_100), (claimed, 48_000)):
        header = replace(_analysed(16, rate), decoded=None, status="header_only")
        _store(service, path, header)
    (group,) = _copies(list(service.audit_duplicate_copies(statuses=["copies"])["items"]))
    assert group["kept_paths"] == [str(claimed), str(mp3)]
    assert group["not_removable"] == ["kept_copy_detail_unproven"]

    keep = claimed if chosen == "the kept lossless copy" else mp3
    plan = service.preview_duplicate_copies_removal(
        paths=files, keep={group["group_id"]: keep}, synchronize_plex=False
    )
    if keep is claimed:
        (planned,) = plan["groups"]
        assert plan["files_removed"] == 1 and planned["remove_paths"] == [str(cd)]
    else:
        assert plan["files_removed"] == 0 and plan["groups"] == []
        assert plan["refused_by_reason"] == {"kept_copy_detail_unproven": 1}


@pytest.mark.parametrize("same", [True, False], ids=["the same audio", "a fingerprint match"])
def test_only_copies_with_other_audio_wait_for_an_early_end(
    library: Library,  # noqa: F811
    same: bool,
) -> None:
    service, music = library
    kept = _flac(music / "Main Library" / "Low Tide.flac", "Low Tide")
    other = _flac(
        music / "Device Copies" / "Low Tide.flac", "Low Tide", seconds=2.0 if same else 2.02
    )
    _scan(service, music)
    _fingerprint(service, [kept, other], "d" * 64)
    service.update_settings({"duplicate_copies_quality_model": "detailed"})
    _store(service, kept, _analysed(cutoff=8_000.0))
    (group,) = _copies(list(service.audit_duplicate_copies(statuses=["copies"])["items"]))
    assert group["kept_path"] == str(kept) and group["removable"] is same
    assert group["not_removable"] == ([] if same else ["kept_copy_origin_unclear"])
    # Measured to end there too, the other copy is the same old recording.
    _store(service, other, _analysed(cutoff=8_300.0))
    (group,) = _copies(list(service.audit_duplicate_copies(statuses=["copies"])["items"]))
    assert group["removable"] and group["remove_paths"] == [str(other)]


@pytest.mark.parametrize("keep", ["single_best", "per_format_class"])
def test_a_past_removal_of_the_real_copy_is_found_and_brought_back(
    library: Library,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    keep: str,
) -> None:
    service, _music = library
    made, real = _pair(library)
    service.fingerprint([made, real])
    with monkeypatch.context() as before:
        _as_before_0_9_9(before)
        (outcome,) = _remove(service, [made, real])["groups"]
    (removed,) = outcome["removed"]
    assert removed["path"] == str(real) and not real.exists()

    database = Path(str(service.paths.database_path))
    found = past.check(past.read_only_factory(database))
    journal = found["kept_file_made_from_lossy"]["by_the_conversion_journal"]
    assert journal["count"] == 1 and journal["by_state"]["in_recovery"] == 1
    (operation,) = journal["operation_ids"]["in_recovery"]
    assert operation == removed["operation_id"]
    assert found["lossless_files_removed"] == 1
    assert found["kept_by_bit_depth_or_sample_rate"]["detail_not_shown"]["count"] == 0

    service.update_settings(
        {
            "duplicate_copies_quality_model": "detailed",
            "duplicate_copies_keep_per_format_class": keep,
        }
    )
    _store(service, made, _analysed(24))
    _store(service, removed["recovery_path"], _analysed())
    preview = service.preview_duplicates_reaudit()
    (item,) = preview["items"]
    if keep == "single_best":
        assert item["verdict"] == "swap" and item["remove"] == [str(made)]
        assert "made from an MP3 file, 320 kbps" in item["reason"]
    else:
        assert item["verdict"] == "restore_keep_both" and item["remove"] == []
    service.execute_duplicates_reaudit(
        confirmation_id=str(preview["confirmation_id"]), synchronize_plex=False
    )
    assert real.is_file() and made.exists() == (keep == "per_format_class")
    again = past.check(past.read_only_factory(database))["kept_file_made_from_lossy"]
    assert again["by_the_conversion_journal"]["by_state"]["restored"] == 1


def test_the_check_prints_no_paths_and_cannot_write(
    library: Library,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from sqlalchemy import text

    service, _music = library
    made, real = _pair(library)
    service.fingerprint([made, real])
    with monkeypatch.context() as before:
        _as_before_0_9_9(before)
        _remove(service, [made, real])
    database = Path(str(service.paths.database_path))
    assert past.main(["--database", str(database)]) == 0
    printed = capsys.readouterr().out
    assert json.loads(printed)["lossless_files_removed"] == 1
    assert "Tide" not in printed and "Library" not in printed and "\\\\" not in printed
    with past.read_only_factory(database)() as session, pytest.raises(Exception, match="readonly"):
        session.execute(text("DELETE FROM duplicate_recovery_events"))


@pytest.mark.parametrize("analysed", [True, False], ids=["analysed", "never analysed"])
def test_the_check_counts_removals_that_only_a_higher_rate_decided(
    library: Library,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    analysed: bool,
) -> None:
    service, music = library
    cd = _flac(music / "Main Library" / "Low Tide.flac", "Low Tide")
    studio = _flac(
        music / "Device Copies" / "Low Tide.flac", "Low Tide", seconds=2.02, sample_rate=48_000
    )
    _scan(service, music)
    service.fingerprint([cd, studio])
    service.update_settings({"duplicate_copies_quality_model": "detailed"})
    for path, profile in ((cd, _analysed()), (studio, _analysed(16, 48_000, 23_800.0))):
        _store(
            service,
            path,
            profile if analysed else replace(profile, decoded=None, status="header_only"),
        )
    if not analysed:
        # As before 0.9.9: what the header says is taken for real.
        monkeypatch.setattr(rules, "resolution_is_real", lambda *_values: True)
    (outcome,) = _remove(service, [cd, studio])["groups"]
    (removed,) = outcome["removed"]
    assert removed["path"] == str(cd)

    found = past.check(past.read_only_factory(Path(str(service.paths.database_path))))
    counts = {
        name: entry["by_state"]["in_recovery"]
        for name, entry in found["kept_by_bit_depth_or_sample_rate"].items()
    }
    assert counts == {"detail_shown": int(analysed), "detail_not_shown": int(not analysed)}
    Path(removed["recovery_path"]).unlink()
    gone = past.check(past.read_only_factory(Path(str(service.paths.database_path))))
    entry = gone["kept_by_bit_depth_or_sample_rate"][
        "detail_shown" if analysed else "detail_not_shown"
    ]
    assert entry["operation_ids"] == {"recovery_file_missing": [removed["operation_id"]]}


@pytest.mark.parametrize("case", ["same_audio", "other_audio", "not_compared"])
def test_the_check_counts_an_early_end_apart_and_compares_the_audio(
    library: Library,  # noqa: F811
    case: str,
) -> None:
    service, music = library
    first = _flac(music / "Main Library" / "Low Tide.flac", "Low Tide")
    second = _flac(
        music / "Device Copies" / "Low Tide.flac",
        "Low Tide",
        seconds=2.0 if case == "same_audio" else 2.02,
    )
    _scan(service, music)
    service.fingerprint([first, second])
    service.update_settings({"duplicate_copies_quality_model": "detailed"})
    for path in (first, second):
        _store(service, path, _analysed(cutoff=8_000.0))
    (outcome,) = _remove(service, [first, second])["groups"]
    (removed,) = outcome["removed"]
    if case == "not_compared":
        Path(removed["recovery_path"]).unlink()

    found = past.check(past.read_only_factory(Path(str(service.paths.database_path))))
    counts = {name: entry["count"] for name, entry in found["kept_file_ends_early"].items()}
    assert counts == {
        name: int(name == case) for name in ("same_audio", "other_audio", "not_compared")
    }
    assert {entry["count"] for entry in found["kept_file_made_from_lossy"].values()} == {0}


def test_a_removed_high_resolution_copy_nobody_measured_is_not_brought_back(
    library: Library,  # noqa: F811
) -> None:
    service, music = library
    cd = _flac(music / "Main Library" / "Low Tide.flac", "Low Tide")
    claimed = _flac(
        music / "Device Copies" / "Low Tide.flac", "Low Tide", seconds=2.02, sample_rate=48_000
    )
    _scan(service, music)
    service.fingerprint([cd, claimed])
    (outcome,) = _remove(service, [cd, claimed])["groups"]
    assert outcome["removed"][0]["path"] == str(claimed)
    service.update_settings({"duplicate_copies_quality_model": "detailed"})
    preview = service.preview_duplicates_reaudit(require_analysis=False)
    assert preview["by_verdict"] == {"kept": 1}, preview["items"]


def test_look_alikes_hold_a_claimed_resolution_and_a_doubtful_origin(
    library: Library,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, music = library
    cd = _flac(music / "Device Copies" / "Low Tide.flac", "Low Tide")
    claimed = _flac(
        music / "Main Library" / "Low Tide.flac", "Low Tide", seconds=2.02, sample_rate=48_000
    )
    _scan(service, music)
    _fingerprint(service, [cd, claimed], "b" * 64)
    (group,) = DuplicateAnalysisService(service.session_factory).list_groups(limit=10)
    members = {path_key(str(member.path)): member for member in group.members}
    first, second = members[path_key(str(claimed))], members[path_key(str(cd))]
    assert unproven_keeper(first, second) == "kept_copy_detail_unproven"
    assert unproven_keeper(second, first) is None

    # A copy that may come from an MP3 file replaces nothing that is at least as good as that.
    unclear = replace(second, possible_origin=aq.LossyOrigin("mp3", 320.0))
    lossy = replace(first, path=music / "Low Tide.mp3", bitrate=320_000)
    assert unclear.lossless and not lossy.lossless
    assert unproven_keeper(unclear, first) == "kept_copy_origin_unclear"
    assert unproven_keeper(unclear, lossy) == "kept_copy_origin_unclear"
    assert unproven_keeper(unclear, replace(lossy, bitrate=128_000)) is None
    # Its audio ends early: a hint, unless the other lossless copy ends there too.
    early = replace(second, cutoff_hz=8_000.0, early_end_kbps=32.0)
    assert unproven_keeper(early, replace(second, cutoff_hz=8_400.0)) is None
    for other in (second, replace(second, cutoff_hz=10_900.0), replace(lossy, bitrate=32_000)):
        assert unproven_keeper(early, other) == "kept_copy_origin_unclear"
    # A lossless copy never goes for a lossy one.
    assert unproven_keeper(lossy, second) == "kept_copy_lossy"
    assert unproven_keeper(lossy, early) == "kept_copy_lossy"
    assert unproven_keeper(lossy, replace(lossy, bitrate=128_000)) is None

    # The stated bit depths decide what a copy claims; without them its size does.
    deep = replace(second, bits_per_sample=24)
    assert unproven_keeper(deep, replace(second, bits_per_sample=16)) == "kept_copy_detail_unproven"
    assert unproven_keeper(replace(deep, detail_proven=True), second) is None
    assert unproven_keeper(replace(second, bits_per_sample=16), deep) is None
    plain = replace(second, bits_per_sample=None, bitrate=900_000)
    assert unproven_keeper(replace(plain, bitrate=1_600_000), plain) == "kept_copy_detail_unproven"
    assert unproven_keeper(replace(plain, bitrate=1_000_000), plain) is None
    (planned,) = service.preview_auto_deduplicate()["plan"]["groups"]
    assert planned["remove_paths"] == [] or planned["keep_path"] == str(cd)


def test_full_auto_offers_a_real_copy_for_a_damaged_song_before_a_made_one(
    library: Library,  # noqa: F811
) -> None:
    """The replacements Full Auto lists for a damaged file (it removes no copy itself)."""

    service, music = library
    made, real = _pair(library)
    good = _made(service, music / "Main Library" / "Unused" / "Low Tide.flac", "Low Tide")
    damaged = music / "Broken" / "Low Tide.mp3"
    damaged.parent.mkdir()
    damaged.write_bytes(mpeg_frames(layer=3, frames=80, kbps=128))
    _scan(service, music)
    with service.session_factory.begin() as session:
        for record in session.scalars(select(InventoryRecordModel)):
            record.duration_seconds, record.title = 200.0, "Low Tide"
            record.artist, record.fingerprint = "The Harbor Lamps", None
    (entry,) = replacement_candidates(service.session_factory, [damaged])
    offered = {candidate["path"]: candidate for candidate in entry["candidates"]}
    assert entry["candidates"][0]["path"] == str(real)
    assert offered[str(real)]["lossless"] is True and "made_from" not in offered[str(real)]
    for path in (made, good):
        candidate = offered[str(path)]
        assert (candidate["lossless"], candidate["bitrate_kbps"]) == (False, 320.0)
        assert candidate["made_from"]["description"] == "made from an MP3 file, 320 kbps"


def test_the_script_runs_on_its_own() -> None:
    script = Path(past.__file__)
    shown = subprocess.run(
        [sys.executable, str(script), "--help"], capture_output=True, text=True, check=True
    )
    assert "--database" in shown.stdout
