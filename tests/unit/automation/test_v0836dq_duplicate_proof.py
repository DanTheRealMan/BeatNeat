"""0.8.36 part DQ: a duplicate is removed only when its fingerprints agree.

Seventeen past removals took another recording: two files carried the same reviewed MusicBrainz
recording (``same_recording``), but their fingerprints differed in 23-47 % of their bits. Under
``duplicate_copies_recording_proof`` = ``fingerprints_agree`` (the default) a recording id proves
copies only when the fingerprints agree too (a match, or the segmented comparison); without
fingerprints the files are unproven (``recording_unconfirmed``), with differing ones kept apart
(``fingerprint_differs``, or ``other_mix`` for the same take in another mix, under
``duplicate_copies_other_mix``). Synthetic files; fingerprints come from a fake reader.
"""

from __future__ import annotations

import random
from pathlib import Path

import pytest
from tests.unit.automation.test_v0761_duplicate_copies import (
    OTHER_RECORDING,
    RECORDING,
    _audit,
    _copies,
    _mp3,
    _recording,
    _scan,
    library,  # noqa: F401  (the fixture)
)

from beatneat.application import duplicate_copies as dc
from beatneat.automation.service import AutomationService
from beatneat.config import UserSettings
from beatneat.domain.chromaprint import compress_fingerprint

_RANDOM = random.Random(836)
_SONG = [_RANDOM.getrandbits(32) for _ in range(948)]
_OTHER = [_RANDOM.getrandbits(32) for _ in range(948)]


def _variant(items: list[int], flip: float, seed: int) -> str:
    noise = random.Random(seed)
    changed = []
    for item in items:
        mask = 0
        for bit in range(32):
            if noise.random() < flip:
                mask |= 1 << bit
        changed.append(item ^ mask)
    return compress_fingerprint(changed)


def _pair(service: AutomationService, music: Path) -> tuple[Path, Path]:
    first = _mp3(music / "Main Library" / "Mark Dinning" / "Teen Angel.mp3", title="Teen Angel")
    second = _mp3(
        music / "Assorted" / "Billboard 1960" / "Teen Angel.mp3",
        title="Teen Angel",
        kbps=192,
        marker=b"TTTT",
    )
    _scan(service, music)
    for path in (first, second):
        _recording(service, path, RECORDING)
    return first, second


def _prints(monkeypatch: pytest.MonkeyPatch, by_path: dict[str, str | None]) -> None:
    monkeypatch.setattr(
        dc.FileReader, "measured_fingerprint", lambda _self, path: by_path.get(path)
    )


def _reasons(items: list[dict[str, object]], status: str) -> set[str]:
    return {
        str(reason["code"])
        for item in items
        if item["status"] == status
        for reason in item.get("reasons") or []  # type: ignore[union-attr]
    }


def test_the_settings_default_to_fingerprints_that_agree() -> None:
    settings = UserSettings()
    assert settings.duplicate_copies_recording_proof == "fingerprints_agree"
    assert settings.duplicate_copies_other_mix == "different_recording"
    audit = dc.AuditSettings.from_user_settings(settings)
    assert audit.document()["recording_proof"] == "fingerprints_agree"
    assert audit.document()["other_mix"] == "different_recording"
    assert RECORDING != OTHER_RECORDING


def test_a_recording_id_without_fingerprints_proves_nothing(
    library: tuple[AutomationService, Path],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, music = library
    _pair(service, music)
    _prints(monkeypatch, {})

    items = _audit(service)

    assert not _copies(items)
    assert "recording_unconfirmed" in _reasons(items, "unproven")
    # The 0.8.35 proof: the recording id alone.
    service.update_settings({"duplicate_copies_recording_proof": "recording_id"})
    (group,) = _copies(_audit(service))
    assert group["proof_kind"] == "same_recording" and group["removable"]


def test_agreeing_fingerprints_confirm_the_recording(
    library: tuple[AutomationService, Path],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, music = library
    first, second = _pair(service, music)
    _prints(
        monkeypatch,
        {str(first): compress_fingerprint(_SONG), str(second): _variant(_SONG, 0.04, 1)},
    )

    (group,) = _copies(_audit(service))

    assert group["proof_kind"] == "same_recording" and group["removable"]
    (proof,) = group["proofs"]
    assert proof["kind"] == "same_recording" and 0 < proof["bit_error_rate"] < 0.15


def test_another_recording_under_the_same_recording_id_is_kept_apart(
    library: tuple[AutomationService, Path],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, music = library
    first, second = _pair(service, music)
    _prints(
        monkeypatch,
        {str(first): compress_fingerprint(_SONG), str(second): compress_fingerprint(_OTHER)},
    )

    items = _audit(service)

    assert not _copies(items)
    assert "fingerprint_differs" in _reasons(items, "keep_separate")


def test_the_same_take_in_another_mix_is_kept_apart_unless_the_setting_allows_it(
    library: tuple[AutomationService, Path],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, music = library
    first, second = _pair(service, music)
    _prints(
        monkeypatch,
        {str(first): compress_fingerprint(_SONG), str(second): _variant(_SONG, 0.18, 2)},
    )

    items = _audit(service)
    assert not _copies(items)
    assert "other_mix" in _reasons(items, "keep_separate")

    service.update_settings({"duplicate_copies_other_mix": "same_recording"})
    (group,) = _copies(_audit(service))
    assert group["proof_kind"] == "same_recording"
