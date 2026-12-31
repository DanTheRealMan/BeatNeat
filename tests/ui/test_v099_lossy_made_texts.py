"""A copy made from a lossy file says so in the cards, the steps and the reason."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from typing import Any

import pytest
from tests.duplicate_group_fixtures import SETTINGS, Copy, audited

from beatneat.domain.audio_quality import LossyOrigin, QualitySettings
from beatneat.domain.duplicate_albums import album_criterion_label
from beatneat.domain.duplicate_copies import (
    CopyFacts,
    criterion_label,
    kept_because,
    rank_copies,
    ranked_as,
)
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui import duplicate_ranking_text as words
from beatneat.ui.duplicate_why import ahead_sentence, why_view
from beatneat.ui.duplicates_presenter import quality_text

MADE = "D:/Music/A/Low Tide.flac"
REAL = "D:/Music/B/Low Tide.flac"


def _facts(path: str, origin: LossyOrigin | None = None) -> CopyFacts:
    return CopyFacts(
        path=path,
        lossless=True,
        bitrate=900_000,
        integrity="pass",
        tag_status="none",
        sample_rate=44_100,
        channels=2,
        origin=origin,
    )


def _members(quality: QualitySettings) -> tuple[list[Mapping[str, Any]], str]:
    ranked = rank_copies([_facts(MADE, LossyOrigin("mp3", 320.0)), _facts(REAL)], quality=quality)
    members = [
        {
            "path": entry.facts.path,
            "format": "flac",
            "lossless": entry.facts.lossless,
            "bitrate_kbps": entry.facts.bitrate_kbps,
            "sample_rate": 44_100,
            "integrity": "pass",
            "keep": entry.kept,
            "made_from": None if entry.facts.origin is None else entry.facts.origin.document(),
        }
        for entry in ranked
    ]
    return members, kept_because(ranked)


@pytest.mark.parametrize("model", ["basic", "detailed"])
def test_the_copy_and_the_reason_name_the_source(model: Any) -> None:
    members, reason = _members(QualitySettings(model=model))
    real, made = members
    assert real["path"] == REAL and made["path"] == MADE
    assert "made from an MP3 file" in quality_text(made)
    assert "lossless" not in quality_text(made).casefold()
    assert "made from" not in quality_text(real)
    assert "made from an MP3 file" in reason
    copies = [Copy(MADE, kbps=900, origin=LossyOrigin("mp3", 320.0)), Copy(REAL, kbps=900)]
    settings = replace(SETTINGS, quality=QualitySettings(model=model), keep_per_format_class=False)
    (shown,) = why_view(audited(copies, settings=settings)).removed
    assert shown.reason == (
        "Made from an MP3 file, so it counts as one. The FLAC you keep is truly lossless."
    )


def test_every_origin_phrase_is_translated() -> None:
    codecs = ["mp3", "mp2", "aac", "vorbis", "opus", "wma", "musepack", "unknown"]
    with using_catalog(load_catalog("pseudo")):
        for codec in codecs:
            phrase = LossyOrigin(codec, 256.0).phrase
            shown = words.origin_text(f"FLAC {phrase}")
            assert shown.startswith("FLAC ") and phrase not in shown
            assert "made from" not in shown and "file" not in shown, shown
            value = words.step_value({"id": "origin"}, phrase[0].upper() + phrase[1:])
            assert phrase[1:] not in value


def test_a_file_from_nothing_lossy_keeps_its_words() -> None:
    facts = _facts(REAL)
    assert ranked_as(facts) is facts
    assert words.origin_text("FLAC 16 bit") == "FLAC 16 bit"


def test_the_step_for_the_audio_that_reaches_higher_is_translated() -> None:
    label = criterion_label("reach")
    assert album_criterion_label("reach") == label
    english = ahead_sentence("reach")
    assert english == "It has more high tones."
    with using_catalog(load_catalog("pseudo")):
        assert ahead_sentence("reach") != english
        assert words.step_value({"id": "reach"}, "16.5 kHz") == "16.5 kHz"
