"""0.9.10: a FLAC whose checksum of all samples is right and whose length is full is whole,
whatever the decoder says about single frames. Every place that judges damage agrees."""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from tests.duplicate_group_fixtures import SETTINGS, Copy, _member, audited
from tests.unit.automation.cover_facts_support import track
from tests.unit.test_v0910_dup_truth import ONE_COPY, SONG, _album, kept, panel, ranked

from beatneat.application import decode_damage
from beatneat.application.library_checkup_sources import read_decode_audit
from beatneat.audio import decode_verify, quality_analysis
from beatneat.automation import duplicate_reaudit
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.decode_verify_repository import DecodeVerifyStore, VerificationEntry
from beatneat.domain import audio_quality as aq
from beatneat.domain import duplicate_albums as albums
from beatneat.domain import duplicate_copies as rules
from beatneat.domain.decode_verify import SENSITIVITIES, DecodeMeasurement, verdict

FFMPEG = shutil.which("ffmpeg")
# What ffmpeg says about a FLAC with an old ID3 tag after its last frame.
STUMBLED: dict[str, Any] = {"decode_errors": 3, "decode_warnings": 40}
PROVEN: dict[str, Any] = {**STUMBLED, "md5_ok": True}
# Each of them proves nothing, so the decoder's errors count.
UNPROVEN: tuple[dict[str, Any], ...] = (
    {**STUMBLED, "md5_ok": None},
    {**STUMBLED, "md5_ok": False},
    {**PROVEN, "decoded_seconds": None},
    {**PROVEN, "decoded_seconds": 0.0},
    {**PROVEN, "truncated_seconds": 1.5},
    {**PROVEN, "whole_file": False},
)
A, B = (Copy(f"{name}.flac", kbps=900) for name in "ab")


def _facts(found: dict[str, Any]) -> aq.DecodedFacts:
    return aq.DecodedFacts(**{"seconds": 214.0, "decoded_seconds": 214.0, **found})


def _measured(**values: Any) -> DecodeMeasurement:
    whole: dict[str, Any] = {
        "status": "decoded",
        "codec": "flac",
        "header_seconds": 6.0,
        "decoded_seconds": 6.0,
        "decode_errors": 30,
        "md5": "match",
    }
    return DecodeMeasurement(**{**whole, **values})


# -- the rule -------------------------------------------------------------------------------------


def test_a_right_checksum_and_a_full_length_prove_a_file_whole() -> None:
    assert aq.error_score(_facts(PROVEN)) == (0, 0)
    assert not aq.decoder_damage(_facts({**PROVEN, "decode_errors": 9_000}))
    assert not aq.decoder_damage(_facts({**PROVEN, "truncated_seconds": aq.TRUNCATED_SECONDS}))


@pytest.mark.parametrize("found", UNPROVEN)
def test_without_the_whole_proof_the_errors_count(found: dict[str, Any]) -> None:
    assert aq.decoder_damage(_facts(found))


# -- the kind of file -----------------------------------------------------------------------------


@pytest.mark.skipif(FFMPEG is None, reason="ffmpeg is not installed")
def test_a_flac_with_an_old_tag_after_its_audio(tmp_path: Path) -> None:
    song = tmp_path / "01 - Afterglow.flac"
    tone = ["-f", "lavfi", "-i", "sine=frequency=440:duration=6", "-ac", "2"]
    subprocess.run([str(FFMPEG), "-loglevel", "error", *tone, str(song)], check=True)
    audio = song.read_bytes()
    tagged = audio + b"TAG" + b"Afterglow".ljust(125, b"\0")

    def look(data: bytes) -> tuple[aq.DecodedFacts, DecodeMeasurement]:
        song.write_bytes(data)
        options = quality_analysis.DecodeOptions(ffmpeg=str(FFMPEG))
        header = quality_analysis.read_header(song)
        return (
            quality_analysis.decode_profile(song, header, options),
            decode_verify.verify_file(song, ffmpeg=FFMPEG),
        )

    decoded, checked = look(tagged)
    assert decoded.md5_ok and verdict(checked, "strict").verdict == "verified"
    if not decoded.decode_errors:
        pytest.skip("this FFmpeg reads over the old tag without a message (4.4 does)")
    assert decoded.decode_errors > aq.DAMAGE_CLASSES[0]
    assert decoded.error_messages and not aq.decoder_damage(decoded)
    assert checked.decode_errors and verdict(checked, "strict").verdict == "verified"
    # The same file with a checksum of zeros: the encoder stored none, so nothing is proven.
    decoded, checked = look(tagged[:26] + bytes(16) + tagged[42:])
    assert decoded.md5_ok is None and aq.decoder_damage(decoded)
    assert checked.md5 == "absent" and verdict(checked, "strict").verdict == "damaged"


# -- Duplicates, its panel and Past removals ------------------------------------------------------


def test_duplicates_never_lets_the_errors_of_a_whole_flac_decide() -> None:
    # Playback comes first. The lossless-to-lossy hold remains a separate protection.
    def held(found: dict[str, Any]) -> list[str]:
        item = ranked([replace(A, measured=found), SONG], ONE_COPY)
        assert kept(item) == ({"a.flac"} if found == PROVEN else {"x.mp3"})
        return item.not_removable

    assert held(PROVEN) == [] and held(UNPROVEN[0]) == ["kept_copy_lossy"]
    # Beside another FLAC the errors used to decide; now the two are equal, and the path decides.
    assert kept(ranked([replace(A, measured=PROVEN), B])) == {"a.flac"}
    assert kept(ranked([replace(A, measured=UNPROVEN[0]), B])) == {"b.flac"}


def test_an_album_of_whole_flacs_does_not_lose_for_the_errors() -> None:
    def errors(found: dict[str, Any]) -> bool:
        group = [_album("A", found), _album("Second", {})]
        ranking = albums.rank_albums(group, priority=("*",), quality=SETTINGS.quality)
        return ranking.order[0] == group[0].unit.unit_id

    assert errors(PROVEN) and not errors(UNPROVEN[0])


def test_the_panel_shows_the_errors_but_no_damage() -> None:
    view = panel(audited([replace(A, measured=PROVEN), replace(B, measured={})]))
    damage = next(step for step in view.rounds[0].steps if step.label == "Damage")
    assert any("3" in value for value in damage.values)
    assert all("error" not in copy.reason.casefold() for copy in view.removed)


def test_past_removals_swap_no_whole_flac_for_its_errors() -> None:
    def code(found: dict[str, Any]) -> str | None:
        stays, goes = (
            _member(copy, ONE_COPY, number).facts()
            for number, copy in enumerate([replace(A, measured=found), SONG], start=1)
        )
        winner = duplicate_reaudit._rank([stays, goes], ONE_COPY)[0]
        assert winner.facts.path == (stays.path if found == PROVEN else goes.path)
        return rules.unproven_replacement(
            stays,
            goes,
            order=ONE_COPY.quality_order,
            priority=ONE_COPY.location_priority,
            prefer_fitting_folders=ONE_COPY.prefer_fitting_folders,
            quality=ONE_COPY.quality,
        )

    assert code(PROVEN) is None and code(UNPROVEN[0]) == "kept_copy_flawed"


# -- Full decode check, Tools and Check-up --------------------------------------------------------


@pytest.mark.parametrize("sensitivity", SENSITIVITIES)
def test_the_full_decode_check_calls_it_whole_and_notes_the_errors(sensitivity: str) -> None:
    judged = verdict(_measured(), sensitivity)
    assert judged.verdict == "verified"
    assert [(item.code, item.severity) for item in judged.findings] == [("decoder_errors", "note")]
    assert judged.summary.startswith("No damage found; 30 decoder errors")
    # Digital silence is then part of the recording: worth a look, never damage.
    assert verdict(_measured(zero_runs=30), sensitivity).verdict == "attention"
    for unproven in ({"md5": "absent"}, {"md5": "not_flac"}, {"decoded_seconds": None}):
        assert verdict(_measured(**unproven), sensitivity).verdict == "damaged"
    short = verdict(_measured(header_seconds=7.5), sensitivity)
    assert short.verdict == "damaged" and short.findings[0].severity == "damage"


def test_tools_check_up_and_the_holds_count_no_damage(tmp_path: Path) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        music = tmp_path / "Music"
        song = track(music / "Neon Atlas" / "01 Afterglow.mp3", title="Afterglow")
        service.add_root(music)
        service.update_settings({"cover_facts_at_scan": "off"})
        service.scan(roots=[music])
        store = DecodeVerifyStore(service.session_factory)
        at = song.stat()
        for md5, damaged in (("absent", 1), ("match", 0)):
            measured = _measured(md5=md5)
            with service.session_factory.begin() as session:
                session.connection().exec_driver_sql("DELETE FROM decode_verifications")
            store.put_many(
                [
                    VerificationEntry(
                        path=str(song),
                        size_bytes=at.st_size,
                        modified_time_ns=at.st_mtime_ns,
                        rules="standard",
                        header_wrong=False,
                        measurement=measured,
                        judgement=verdict(measured),
                    )
                ]
            )
            with service.session_factory() as session:
                audit = read_decode_audit(session)
            assert audit is not None and audit.found == damaged
            assert len(store.damaged_keys()) == damaged
            found = decode_damage.current_damage(
                service.session_factory, song, at.st_size, at.st_mtime_ns
            )
            assert (found is not None) == bool(damaged)
    finally:
        service.close()
