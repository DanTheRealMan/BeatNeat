"""0.7.96 part A, rule dc: "remasters typically have better
audio". ``duplicate_copies_quality_remaster`` = ``after_measured`` (default): a copy from a
remaster wins when the measured quality factors tie, before the location priority, in both
quality models; a remaster label alone keeps no copies apart; ``off`` treats it as no evidence.
"""

from __future__ import annotations

from beatneat.application.duplicate_copies import AuditSettings
from beatneat.config import UserSettings
from beatneat.domain import audio_quality as aq
from beatneat.domain import duplicate_copies as rules
from beatneat.domain.curation_rules_0796 import names_remaster
from beatneat.domain.duplicate_copies import CopyFacts

FILED = "M:\\Music\\Main Library"
OTHER = "M:\\Music\\Other"


def _copy(path: str, *, remaster: bool = False, bitrate: int = 320_000) -> CopyFacts:
    return CopyFacts(
        path=path,
        lossless=False,
        bitrate=bitrate,
        integrity="passed",
        tag_status="none",
        remaster=remaster,
    )


def test_a_remaster_wins_a_measured_tie_before_the_location() -> None:
    plain = _copy(f"{FILED}\\Act\\Album\\01 Song.mp3")
    remaster = _copy(f"{OTHER}\\Act\\Album (Remastered)\\01 Song.mp3", remaster=True)
    for quality in (None, aq.QualitySettings(model="basic"), aq.QualitySettings()):
        ranked = rules.rank_copies([plain, remaster], quality=quality)
        kept = next(entry for entry in ranked if entry.kept)
        assert kept.facts.path == remaster.path, quality
        removed = next(entry for entry in ranked if not entry.kept)
        assert removed.decided_by == "remaster"


def test_measured_quality_still_comes_first() -> None:
    better = _copy(f"{OTHER}\\Act\\Album\\01 Song.mp3", bitrate=320_000)
    remaster = _copy(
        f"{OTHER}\\Act\\Album (Remastered)\\01 Song.mp3", remaster=True, bitrate=128_000
    )
    ranked = rules.rank_copies([better, remaster])
    assert next(entry for entry in ranked if entry.kept).facts.path == better.path


def test_without_remasters_the_criteria_are_unchanged() -> None:
    assert "remaster" not in rules.criteria("lossless_bitrate_integrity")
    assert rules.criteria("lossless_bitrate_integrity", remaster=True).index("remaster") == 3


def test_the_setting_and_the_remaster_names() -> None:
    assert AuditSettings.from_user_settings(UserSettings()).prefer_remasters is True
    off = UserSettings(duplicate_copies_quality_remaster="off")
    assert AuditSettings.from_user_settings(off).prefer_remasters is False
    assert AuditSettings.from_user_settings(off).document()["prefer_remasters"] is False
    assert names_remaster("Song (2011 Remaster)")
    assert names_remaster(None, "Rumours (Remastered)")
    assert names_remaster("Digitally Remastered")
    assert not names_remaster("Master of Puppets")
