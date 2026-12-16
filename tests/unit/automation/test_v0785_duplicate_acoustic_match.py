"""0.7.85: why the 2,165 Plex album groups of repeated songs kept their duplicate copies.

A read-only audit of the groups' 48,589 files found the copies were
different rips of one recording (Dave Matthews Band "Crash": three MP3 rips at 128, 224 and 256
kbps, none fingerprinted): no identical audio, no shared fingerprint digest (two encodings never
share one), no reviewed recording id, so every pair was ``unproven``. Now look-alikes whose
durations, versions and channels agree are compared by their Chromaprint fingerprints (stored,
else measured in memory by fpcalc; ``duplicate_copies_acoustic_match``): the three "Two Step"
rips differ in 1.6-3.3 % of their bits, another song of the album in 50 %. A match proves them
copies (``matching_fingerprint``); a clear difference keeps them apart
(``fingerprint_differs``). Synthetic files; fingerprints come from a fake reader (no fpcalc).
"""

from __future__ import annotations

import random
from pathlib import Path

import pytest
from tests.unit.automation.test_v0761_duplicate_copies import (
    _audit,
    _copies,
    _mp3,
    _scan,
    library,  # noqa: F401  (the fixture)
)

from beatneat.application import duplicate_copies as dc
from beatneat.automation.service import AutomationService
from beatneat.config import UserSettings
from beatneat.domain import duplicate_copies as rules
from beatneat.domain.chromaprint import (
    MATCH_BIT_ERROR_RATE,
    compress_fingerprint,
    decompress_fingerprint,
    fingerprint_bit_error_rate,
)

_RANDOM = random.Random(85)
_TWO_STEP = [_RANDOM.getrandbits(32) for _ in range(948)]
_TOO_MUCH = [_RANDOM.getrandbits(32) for _ in range(948)]


def _rip(items: list[int], flip: float, *, shift: int = 0, seed: int = 1) -> str:
    """Another encoding: ``flip`` of the bits differ, the start ``shift`` items later."""

    noise = random.Random(seed)
    changed = []
    for item in items[shift:]:
        mask = 0
        for bit in range(32):
            if noise.random() < flip:
                mask |= 1 << bit
        changed.append(item ^ mask)
    return compress_fingerprint(changed)


def test_the_chromaprint_codec_and_the_bit_error_rate() -> None:
    encoded = compress_fingerprint(_TWO_STEP)
    decoded = decompress_fingerprint(encoded)
    assert decoded is not None and list(decoded.items) == _TWO_STEP and decoded.algorithm == 1
    assert decompress_fingerprint("") is None and decompress_fingerprint("AQ") is None
    rip = decompress_fingerprint(_rip(_TWO_STEP, 0.02, shift=3))
    assert rip is not None
    same = fingerprint_bit_error_rate(_TWO_STEP, rip.items)
    # The rip starts three items (about 0.4 s) later: the first is compared from item 3.
    assert same is not None and same.matches() and same.offset_items == -3
    assert same.bit_error_rate < 0.04
    other = fingerprint_bit_error_rate(_TWO_STEP, _TOO_MUCH)
    assert other is not None and not other.matches() and other.bit_error_rate > 0.4
    assert UserSettings().duplicate_copies_acoustic_match == "measure"
    assert rules.PROOF_KINDS.index("matching_fingerprint") < rules.PROOF_KINDS.index(
        "same_recording"
    )
    assert "matching_fingerprint" in rules.REQUIRED_PROOF_KINDS["fingerprint"]
    assert "matching_fingerprint" not in rules.REQUIRED_PROOF_KINDS["identical_audio"]


def test_three_rips_of_one_recording_are_proven_copies_and_another_song_is_not(
    library: tuple[AutomationService, Path],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, music = library
    filed = music / "Main Library" / "Dave Matthews Band" / "Crash"
    rip_256 = _mp3(filed / "02 Two Step.mp3", title="Two Step", kbps=256, marker=b"R256")
    rip_224 = _mp3(
        music / "Main Library" / "Dave Matthews" / "Crash" / "02 Two Step.mp3",
        title="Two Step",
        kbps=224,
        marker=b"R224",
    )
    rip_128 = _mp3(
        music / "Device Copies" / "iPod-1" / "Crash" / "02 Two Step.mp3",
        title="Two Step",
        kbps=128,
        marker=b"R128",
    )
    _scan(service, music)
    measured: list[str] = []
    by_path = {
        str(rip_256): compress_fingerprint(_TWO_STEP),
        str(rip_224): _rip(_TWO_STEP, 0.016, shift=1, seed=2),
        str(rip_128): _rip(_TWO_STEP, 0.033, seed=3),
    }
    monkeypatch.setattr(
        dc.FileReader,
        "measured_fingerprint",
        lambda _self, path: measured.append(path) or by_path.get(path),
    )

    (group,) = _copies(_audit(service))

    assert group["proof_kind"] == "matching_fingerprint"
    assert group["kept_paths"] == [str(rip_256)]
    assert set(group["remove_paths"]) == {str(rip_224), str(rip_128)}
    assert group["removable"]
    # Each file was measured once, in memory (nothing stored).
    assert sorted(measured) == sorted(by_path)
    # "stored": unfingerprinted files are not measured, and stay unproven.
    service.update_settings({"duplicate_copies_acoustic_match": "stored"})
    measured.clear()
    items = _audit(service)
    assert not _copies(items) and {item["status"] for item in items} == {"unproven"}
    assert measured == []
    service.update_settings({"duplicate_copies_acoustic_match": "off"})
    assert not _copies(_audit(service))
    # The required proof "identical_audio" lists the group but does not remove it.
    service.update_settings(
        {
            "duplicate_copies_acoustic_match": "measure",
            "duplicate_copies_required_proof": "identical_audio",
        }
    )
    (group,) = _copies(_audit(service))
    assert not group["removable"] and "proof_below_required" in group["not_removable"]


def test_a_look_alike_whose_fingerprint_differs_is_kept_separate(
    library: tuple[AutomationService, Path],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, music = library
    studio = _mp3(music / "Main Library" / "DMB" / "Two Step.mp3", title="Two Step", kbps=256)
    other = _mp3(
        music / "Device Copies" / "Two Step.mp3", title="Two Step", kbps=128, marker=b"OTHR"
    )
    _scan(service, music)
    by_path = {
        str(studio): compress_fingerprint(_TWO_STEP),
        str(other): compress_fingerprint(_TOO_MUCH),
    }
    monkeypatch.setattr(
        dc.FileReader, "measured_fingerprint", lambda _self, path: by_path.get(path)
    )

    items = _audit(service)

    assert not _copies(items)
    (separate,) = [item for item in items if item["status"] == "keep_separate"]
    (reason,) = separate["reasons"]
    assert reason["code"] == "fingerprint_differs"
    assert reason["detail"]["bit_error_rate"] > 0.4
    assert MATCH_BIT_ERROR_RATE < 0.3


def test_the_measurement_limit_is_reported_and_lists_the_rest_unproven(
    library: tuple[AutomationService, Path],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Example: the look-alikes of the 2,165 Plex groups alone needed more than
    50,000 measurements. Files the limit leaves unmeasured are listed unproven with the reason,
    and the audit says how many it measured."""

    service, music = library
    first = _mp3(music / "Main Library" / "DMB" / "Two Step.mp3", title="Two Step", kbps=256)
    second = _mp3(
        music / "Device Copies" / "Two Step.mp3", title="Two Step", kbps=128, marker=b"R128"
    )
    _scan(service, music)
    by_path = {
        str(first): compress_fingerprint(_TWO_STEP),
        str(second): _rip(_TWO_STEP, 0.02, seed=4),
    }
    monkeypatch.setattr(
        dc.FileReader, "measured_fingerprint", lambda _self, path: by_path.get(path)
    )
    assert dc.MAX_MEASURED_FINGERPRINTS == 200_000
    monkeypatch.setattr(dc, "MAX_MEASURED_FINGERPRINTS", 1)

    result = service.audit_duplicate_copies(statuses=["copies", "keep_separate", "unproven"])

    (item,) = result["items"]
    assert item["status"] == "unproven"
    (reason,) = item["reasons"]
    assert reason["code"] == "fingerprint_limit_reached"
    assert reason["detail"]["not_measured"] == 1
    assert result["acoustic"] == {
        "mode": "measure",
        "fingerprints_measured": 1,
        "fingerprints_compared": 0,
        "measure_limit": 1,
        "limit_reached": True,
        "files_not_measured": 1,
    }
    assert "Fingerprint the library" in dc.REASON_MESSAGES["fingerprint_limit_reached"]


def test_a_chain_of_matching_rips_groups_the_rips_whose_lengths_agree(
    library: tuple[AutomationService, Path],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Example: Lenny Kravitz "Rock and Roll Is Dead" in six rips of 203.6 to
    205.8 s whose fingerprints all match (1.3-7.5 % of their bits differ). The 203.6 and 205.8 s
    rips differ by more than the tolerance, and that one pair kept the whole chain from being
    grouped (and its files out of the report). Now matching fingerprints join groups closest
    first, only while every pair agrees: the rest are copies and the long rip stays apart."""

    service, music = library
    short = _mp3(music / "Main Library" / "LK" / "Dead.mp3", title="Rock and Roll Is Dead")
    middle = _mp3(
        music / "Device Copies" / "LK" / "Dead.mp3",
        title="Rock and Roll Is Dead",
        frames=446,
        marker=b"MIDL",
    )
    long = _mp3(
        music / "Other" / "LK" / "Dead.mp3",
        title="Rock and Roll Is Dead",
        frames=492,
        marker=b"LONG",
    )
    _scan(service, music)
    by_path = {
        str(short): compress_fingerprint(_TWO_STEP),
        str(middle): _rip(_TWO_STEP, 0.01, seed=5),
        str(long): _rip(_TWO_STEP, 0.03, seed=6),
    }
    monkeypatch.setattr(
        dc.FileReader, "measured_fingerprint", lambda _self, path: by_path.get(path)
    )

    items = _audit(service)

    (group,) = _copies(items)
    assert group["proof_kind"] == "matching_fingerprint"
    assert {member["path"] for member in group["members"]} == {str(short), str(middle)}
    assert group["kept_paths"] == [str(short)]
    (proof,) = group["proofs"]
    assert proof["kind"] == "matching_fingerprint" and 0 < proof["bit_error_rate"] < 0.05
    (separate,) = [item for item in items if item["status"] == "keep_separate"]
    assert {member["path"] for member in separate["members"]} == {str(short), str(long)}
    assert separate["reasons"][0]["code"] == "duration_differs"
