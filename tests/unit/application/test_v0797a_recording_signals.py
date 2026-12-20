"""0.7.97 part A: recording-identity signals (P3-13) and premiere dates (P3-11).

Follow-up i findings 5-6: a whole-file bit error cannot tell "another mix of the same take" from
"another recording" or "an edit"; 15-second windows aligned at their best offsets can
(followup-1101-i/work/fpseg.py). A stereo copy of a pre-stereo mono hit is a re-recording (the
Four Aces, Ned Miller 115065; work/stereo.py). Finding 9: Pretty in Pink's premiere date
(1986-01-29) was taken as its soundtrack's (1986-02-28). Synthetic prints and fake decoders only.
"""

from __future__ import annotations

import random
import subprocess
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from beatneat.application import deep_research_service as research
from beatneat.application.contradiction_evidence import pair_identity
from beatneat.application.hold_memory import Copy, HoldMemory, KnownHold, song_key
from beatneat.application.release_policy import (
    STEREO_RERECORDING_HOLD_MARKER,
    STEREO_RERECORDING_NOTE_MARKER,
    AlbumChoicePolicy,
)
from beatneat.audio.stereo_signal import has_real_side_energy, side_to_mid_db
from beatneat.domain.chromaprint import (
    Fingerprint,
    compress_fingerprint,
    window_compare,
)
from beatneat.providers.wikidata import _parse_matches

_RANDOM = random.Random(97)
TAKE = [_RANDOM.getrandbits(32) for _ in range(1500)]


def _flipped(items: list[int], rate: float, seed: int = 1) -> list[int]:
    noise = random.Random(seed)
    out = []
    for item in items:
        mask = 0
        for bit in range(32):
            if noise.random() < rate:
                mask |= 1 << bit
        out.append(item ^ mask)
    return out


def test_the_windows_tell_mix_recording_and_edit_apart() -> None:
    other = [random.Random(5).getrandbits(32) for _ in range(1500)]
    edit = TAKE[:400] + TAKE[700:1100] + TAKE[200:500]
    found = {
        "copy": window_compare(TAKE, _flipped(TAKE, 0.03)),
        "mix": window_compare(TAKE, _flipped([0] * 30 + TAKE, 0.22)),
        "other": window_compare(TAKE, other),
        "edit": window_compare(edit, TAKE),
    }
    assert {name: comparison.kind for name, comparison in found.items() if comparison} == {
        "copy": "same_recording",
        "mix": "same_take_other_mix",
        "other": "other_recording",
        "edit": "edit_or_overlay",
    }
    mix = found["mix"]
    assert mix is not None and 0.15 < mix.median_bit_error_rate <= 0.30
    assert mix.document()["windows"][0]["shift_seconds"] == pytest.approx(3.7, abs=0.2)
    assert window_compare(TAKE[:200], TAKE) is None


def test_the_audit_identity_uses_the_windows() -> None:
    def fp(items: list[int]) -> Fingerprint:
        return Fingerprint(1, tuple(items))

    mix = pair_identity(fp(TAKE), fp(_flipped(TAKE, 0.22)), left_seconds=180, right_seconds=180)
    windowed_mix = pair_identity(
        fp(TAKE), fp(_flipped(TAKE, 0.22)), left_seconds=180, right_seconds=180, window=True
    )
    other = [random.Random(9).getrandbits(32) for _ in range(1500)]
    windowed_other = pair_identity(
        fp(TAKE), fp(other), left_seconds=180, right_seconds=180, window=True
    )
    assert mix.kind == "near" and mix.window is None
    assert windowed_mix.kind == "near" and windowed_mix.window == "same_take_other_mix"
    assert windowed_other.kind == "different"
    assert windowed_other.document()["window_class"] == "other_recording"


def test_a_hold_reaches_a_copy_with_a_long_lead_in_by_its_windows() -> None:
    lead_in = [random.Random(3).getrandbits(32) for _ in range(820)]
    held = compress_fingerprint(TAKE)
    copy_print = compress_fingerprint(lead_in + TAKE)
    hold = KnownHold(
        decision_id="h1",
        inventory_record_id=1,
        path="M:/Music/a.mp3",
        reason="hold",
        decided_at="2026-11-01T00:00:00+00:00",
        song=song_key("Silhouettes", "Rays"),
        fingerprint=held,
    )
    copy = Copy(
        inventory_record_id=2,
        title="Silhouettes",
        artist="Rays",
        fingerprint=copy_print,
        recordings=frozenset(),
    )
    assert HoldMemory([hold]).known_hold(copy) is None
    found = HoldMemory([hold], window_compare=True).known_hold(copy)
    assert found is not None and found[1] == "window_fingerprint"


def test_the_stereo_side_signal_is_measured_from_the_decode() -> None:
    def runner(command: list[str]) -> subprocess.CompletedProcess[str]:
        level = "-21.0" if "0.5*c0+0.5*c1" in command[command.index("-af") + 1] else "-35.5"
        return subprocess.CompletedProcess(command, 0, "", f"mean_volume: {level} dB\n")

    difference = side_to_mid_db(Path("song.mp3"), which=lambda name: name, runner=runner)
    assert difference == pytest.approx(-14.5)
    assert has_real_side_energy(difference)
    assert not has_real_side_energy(-48.0) and not has_real_side_energy(None)
    assert side_to_mid_db(Path("song.mp3"), which=lambda _name: None) is None


def _research(policy: AlbumChoicePolicy) -> Any:
    service = research.DeepResearchService.__new__(research.DeepResearchService)
    service._album_choice = policy
    service._now = lambda: datetime(2026, 11, 2, tzinfo=UTC)
    return service


def _lead(year: str = "1955-03-01") -> Any:
    return SimpleNamespace(
        title="Love Is a Many-Splendored Thing",
        artist="The Four Aces",
        album="Love Is a Many-Splendored Thing",
        original_release_date=year,
        release_date=year,
        query_summary="Deep Research",
        evidence=(),
        provider="musicbrainz-deep-research",
    )


@pytest.mark.parametrize(
    ("setting", "channels", "side", "year", "marker"),
    [
        ("hold", 2, -12.0, "1955-03-01", STEREO_RERECORDING_HOLD_MARKER),
        ("report", 2, -12.0, "1955-03-01", STEREO_RERECORDING_NOTE_MARKER),
        ("hold", 2, -50.0, "1955-03-01", None),
        ("hold", 1, -12.0, "1955-03-01", None),
        ("hold", 2, -12.0, "1964-01-01", None),
        ("off", 2, -12.0, "1955-03-01", None),
    ],
)
def test_a_stereo_copy_of_a_mono_era_original_is_held(
    monkeypatch: pytest.MonkeyPatch,
    setting: str,
    channels: int,
    side: float,
    year: str,
    marker: str | None,
) -> None:
    import beatneat.audio.stereo_signal as stereo

    monkeypatch.setattr(stereo, "side_to_mid_db", lambda *_a, **_k: side)
    monkeypatch.setattr(
        research, "replace", lambda item, **changes: replace_namespace(item, changes)
    )
    service = _research(AlbumChoicePolicy(stereo_rerecording_signal=setting))  # type: ignore[arg-type]
    inventory = SimpleNamespace(
        channels=channels, title="Love Is a Many-Splendored Thing", path="M:/a.mp3"
    )
    (lead,) = service._with_stereo_rerecording(inventory, (_lead(year),))
    if marker is None:
        assert "re-recording" not in lead.query_summary
    else:
        assert marker in lead.query_summary
        assert lead.evidence[-1].kind == "stereo_rerecording"
        assert lead.evidence[-1].source == "BeatNeat audio"


def replace_namespace(item: Any, changes: dict[str, Any]) -> Any:
    if isinstance(item, SimpleNamespace):
        return SimpleNamespace(**{**vars(item), **changes})
    return replace(item, **changes)


def _claim(entity_id: str) -> dict[str, object]:
    return {
        "mainsnak": {
            "snaktype": "value",
            "datavalue": {
                "type": "wikibase-entityid",
                "value": {"entity-type": "item", "id": entity_id},
            },
        }
    }


def _time(value: str) -> dict[str, object]:
    return {
        "mainsnak": {
            "snaktype": "value",
            "datavalue": {
                "type": "time",
                "value": {
                    "time": value,
                    "precision": 11,
                    "timezone": 0,
                    "before": 0,
                    "after": 0,
                    "calendarmodel": "http://www.wikidata.org/entity/Q1985727",
                },
            },
        }
    }


def test_a_film_entity_linked_as_the_album_dates_nothing() -> None:
    song = {
        "Q1": {
            "labels": {"en": {"value": "If You Leave"}},
            "claims": {"P175": [_claim("Q2")], "P13602": [_claim("Q3")]},
        }
    }
    referenced = {
        "Q2": {"labels": {"en": {"value": "OMD"}}, "claims": {}},
        "Q3": {
            "labels": {"en": {"value": "Pretty in Pink"}},
            "claims": {
                "P175": [_claim("Q2")],
                "P31": [_claim("Q11424")],
                "P577": [_time("+1986-01-29T00:00:00Z")],
            },
        },
    }
    (match,) = _parse_matches(
        song,
        referenced,
        title="If You Leave",
        artist="OMD",
        retrieved_at=datetime(2026, 11, 2, tzinfo=UTC),
        from_cache=False,
    )
    assert match.album_kind == "film" and match.release_date == "1986-01-29"
    recording: Any = SimpleNamespace(
        title="If You Leave", artist_credit="OMD", releases=(), duration_ms=None
    )
    common: dict[str, Any] = {
        "recording": recording,
        "album": "Pretty in Pink",
        "release_group_id": None,
        "original_release_date": "1986",
        "local_seconds": None,
        "matches": (match,),
        "musicbrainz_dated": True,
        "refine_precision": True,
    }
    allowed = research._catalog_evidence_tier(**common)
    ignored = research._catalog_evidence_tier(**common, matches_without_premieres=True)
    assert allowed.original_release_date == "1986-01-29"
    assert ignored.original_release_date == "1986"
