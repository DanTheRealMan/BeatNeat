"""0.7.61: the pure rules of duplicate copies: keys, versions, location priority and ranking.

The duplicate-copies rule: keep the copy with the best audio (lossless, then the higher effective
bit rate, then the integrity verdict); on a tie prefer the earliest folder of the location
priority (here ``M:\\Music\\Main Library``, then every other folder, then ``M:\\Music\\iPod
Backups``; by default only ``*``, which prefers no folder); then the copy whose tags were
reviewed, then the standard-named file.
"""

from __future__ import annotations

import pytest

from beatneat.domain import duplicate_copies as rules
from beatneat.domain.duplicate_copies import CopyFacts, rank_copies

FILED = "M:\\Music\\Main Library"
IPOD = "M:\\Music\\Device Copies"
# A library's own location priority (the default names no folder).
PRIORITY = (FILED, "*", IPOD)


def _copy(path: str, **values: object) -> CopyFacts:
    facts: dict[str, object] = {
        "path": path,
        "lossless": False,
        "bitrate": 192_000,
        "integrity": "not_checked",
        "tag_status": "none",
    }
    facts.update(values)
    return CopyFacts(**facts)  # type: ignore[arg-type]


def test_folded_keys_ignore_typography_case_and_featured_guests() -> None:
    assert rules.artist_key("The B-52's") == rules.artist_key("The B\u201052\u2019s")
    assert rules.artist_key("B-52's, The") == rules.artist_key("the b-52s")
    assert rules.artist_key("AC/DC") == rules.artist_key("AC-DC")
    assert rules.artist_key("Missy Elliott feat. Da Brat") == rules.artist_key("Missy Elliott")
    assert rules.title_key("Love Shack!") == rules.title_key("love shack")
    assert rules.title_key("Love Shack (Live)") != rules.title_key("Love Shack")
    assert rules.loose_title_key("Love Shack (Live)") == rules.loose_title_key("Love Shack")
    assert rules.loose_title_key("Song - 2011 Remaster") == rules.loose_title_key("Song")


def test_version_words_name_versions_only_in_labels() -> None:
    assert rules.version_words("Song (Live)") == {"live"}
    assert rules.version_words("Song - 2011 Remaster") == {"remaster"}
    assert rules.version_words("Song [Explicit]") == {"explicit"}
    assert rules.version_words("Song (Clean Version)") == {"clean"}
    assert rules.version_words("Song (Mono)") != rules.version_words("Song (Stereo)")
    assert rules.version_words("Song (Radio Edit)") == {"radio", "edit"}
    assert rules.version_words("Shout, Part II") == rules.version_words("Shout (Part 2)")
    assert rules.version_words("Shout, Part I") != rules.version_words("Shout, Part II")
    # The title's own words name no version.
    assert rules.version_words("Live and Let Die") == frozenset()
    assert rules.version_words("Radio Ga Ga") == frozenset()
    assert rules.version_words("Song", album_live=True) == {"live"}


def test_copy_markers_and_name_standardness() -> None:
    for stem in ("X-Copy(1)", "X - Copy", "X - Copy (2)", "X copy", "X (2)"):
        assert rules.copy_marked(stem), stem
    for stem in ("X", "Copy Cat", "Hells Bells", "Track 2"):
        assert not rules.copy_marked(stem), stem
    assert rules.name_standardness("The B-52's - Love Shack.mp3") == 2
    assert rules.name_standardness("The B\u201052\u2019s - Love Shack.mp3") == 1
    assert rules.name_standardness("Love Shack-Copy(1).mp3") == 0
    # The name the naming template renders from the copy's tags is the standard name.
    rendered = "AC_DC - Hells Bells.mp3"
    assert rules.name_standardness("AC_DC - Hells Bells.mp3", rendered) == 4
    assert rules.name_standardness("01 AC-DC - Hells Bells.mp3", rendered) == 3
    assert rules.name_standardness("01 Hells Bells.mp3", rendered) == 2
    assert rules.name_standardness("AC_DC - Hells Bells-Copy(1).mp3", rendered) == 0
    assert rules.filename_key("01 Hells Bells.mp3") == rules.filename_key("Hells Bells-Copy(1).mp3")


def test_location_priority_is_validated_and_the_most_specific_folder_wins() -> None:
    priority = rules.validate_location_priority([FILED, "*", IPOD])
    assert rules.location_rank(FILED + "\\Toto\\IV\\Africa.mp3", priority) == (0, FILED)
    assert rules.location_rank("M:\\Music\\Assorted\\Africa.mp3", priority) == (1, "*")
    assert rules.location_rank(IPOD + "\\iPod-1\\Africa.mp3", priority) == (2, IPOD)
    # A folder sharing a prefix is not inside it.
    assert rules.location_rank("M:\\Music\\Main Library2\\x.mp3", priority) == (1, "*")
    nested = rules.validate_location_priority([IPOD + "\\iPod-1", "*", IPOD])
    assert rules.location_rank(IPOD + "\\iPod-1\\x.mp3", nested)[0] == 0
    for bad in ([FILED], ["*", "*"], ["relative\\folder", "*"], [FILED, FILED, "*"]):
        with pytest.raises(ValueError):
            rules.validate_location_priority(bad)


def test_lossless_then_bit_rate_then_integrity_outrank_the_location() -> None:
    ranked = rank_copies(
        [
            _copy(FILED + "\\a.mp3", bitrate=320_000, integrity="pass"),
            _copy(IPOD + "\\a.flac", lossless=True, bitrate=900_000, integrity="attention"),
        ]
    )
    assert ranked[0].facts.path.endswith(".flac") and ranked[0].decided_by == "lossless"
    ranked = rank_copies(
        [
            _copy(FILED + "\\a.mp3", bitrate=128_000),
            _copy(IPOD + "\\a.mp3", bitrate=320_000),
        ]
    )
    assert ranked[0].facts.path.startswith(IPOD) and ranked[0].decided_by == "bitrate"
    ranked = rank_copies(
        [
            _copy(FILED + "\\a.mp3", integrity="fail"),
            _copy(IPOD + "\\a.mp3", integrity="attention"),
        ]
    )
    assert ranked[0].facts.path.startswith(IPOD) and ranked[0].decided_by == "integrity"
    # The other quality order: the integrity verdict before the bit rate.
    ranked = rank_copies(
        [
            _copy(FILED + "\\a.mp3", bitrate=320_000, integrity="damaged"),
            _copy(IPOD + "\\a.mp3", bitrate=128_000, integrity="pass"),
        ],
        order="lossless_integrity_bitrate",
    )
    assert ranked[0].facts.path.startswith(IPOD)


def test_a_tie_prefers_organized_then_other_folders_then_ipod_backups() -> None:
    ranked = rank_copies(
        [
            _copy(IPOD + "\\iPod-1\\a.mp3"),
            _copy("M:\\Music\\Assorted\\a.mp3"),
            _copy(FILED + "\\Toto\\a.mp3"),
        ],
        priority=PRIORITY,
    )
    assert [entry.location for entry in ranked] == [FILED, "*", IPOD]
    assert ranked[0].kept and not ranked[1].kept and ranked[0].decided_by == "location"
    assert "under " + FILED in ranked[0].reasons
    # An unchecked copy counts as passing; a stored pass does not outrank it.
    ranked = rank_copies(
        [_copy(IPOD + "\\a.mp3", integrity="pass"), _copy(FILED + "\\a.mp3")],
        priority=PRIORITY,
    )
    assert ranked[0].facts.path.startswith(FILED)


def test_the_default_location_priority_prefers_no_folder() -> None:
    assert rules.DEFAULT_LOCATION_PRIORITY == ("*",)
    assert rules.validate_location_priority(rules.DEFAULT_LOCATION_PRIORITY) == ("*",)
    for path in (FILED + "\\Toto\\a.mp3", IPOD + "\\iPod-1\\a.mp3", "D:\\Other\\a.mp3"):
        assert rules.location_rank(path, rules.DEFAULT_LOCATION_PRIORITY) == (0, "*")
    # Equal audio under the default: the location never decides; the later tie-breaks do.
    ranked = rank_copies([_copy(FILED + "\\Toto\\a-Copy(1).mp3"), _copy(IPOD + "\\iPod-1\\a.mp3")])
    assert [entry.location for entry in ranked] == ["*", "*"]
    assert ranked[0].facts.path.startswith(IPOD) and ranked[0].decided_by == "standard_name"


def test_then_reviewed_tags_then_the_standard_name() -> None:
    folder = FILED + "\\B-52s\\Cosmic Thing\\"
    ranked = rank_copies(
        [
            _copy(folder + "The B-52's - Love Shack.mp3"),
            _copy(folder + "The B\u201052\u2019s - Love Shack.mp3", tag_status="written"),
        ]
    )
    assert ranked[0].facts.tag_status == "written" and ranked[0].decided_by == "tags"
    ranked = rank_copies(
        [_copy(folder + "Love Shack-Copy(1).mp3"), _copy(folder + "Love Shack.mp3")]
    )
    assert ranked[0].facts.path.endswith("Love Shack.mp3")
    assert ranked[0].decided_by == "standard_name"
    assert "standard file name" in rules.kept_because(ranked)
    ranked = rank_copies(
        [
            _copy(folder + "The B\u201052\u2019s - Love Shack.mp3"),
            _copy(folder + "The B-52's - Love Shack.mp3"),
        ]
    )
    assert ranked[0].facts.path.endswith("The B-52's - Love Shack.mp3")


def test_lossless_copies_compare_by_format_not_by_compressed_rate() -> None:
    ranked = rank_copies(
        [
            _copy(IPOD + "\\a.flac", lossless=True, bitrate=1_100_000),
            _copy(FILED + "\\a.flac", lossless=True, bitrate=700_000),
        ],
        priority=PRIORITY,
    )
    assert ranked[0].facts.path.startswith(FILED) and ranked[0].decided_by == "location"


def test_group_ids_depend_on_the_members_only() -> None:
    first = rules.group_id(["m:\\music\\a.mp3", "m:\\music\\b.mp3"])
    assert first == rules.group_id(["M:\\Music\\B.mp3", "m:\\music\\a.mp3"])
    assert first != rules.group_id(["m:\\music\\a.mp3", "m:\\music\\c.mp3"])
    assert first.startswith("dup-") and len(first) == 24


def test_durations_and_families() -> None:
    assert rules.durations_agree(200.0, 201.9, 2.0)
    assert not rules.durations_agree(200.0, 202.5, 2.0)
    assert not rules.durations_agree(None, 200.0, 2.0)
    assert rules.family(".MP3") == rules.family(".mp2") == "mpeg"
    assert rules.family(".m4a") == "mp4" and rules.family(".wav") is None
    assert rules.lossless_suffix(".FLAC") and not rules.lossless_suffix(".m4a")
    assert rules.REQUIRED_PROOF_KINDS["identical_audio"] == {"identical_file", "identical_audio"}
    assert "same_recording" in rules.REQUIRED_PROOF_KINDS["recording"]
    assert "same_recording" not in rules.REQUIRED_PROOF_KINDS["fingerprint"]


def test_detailed_compare_reports_the_exact_decoder_step() -> None:
    from beatneat.domain.audio_quality import (
        DecodedFacts,
        HeaderFacts,
        QualityProfile,
        QualitySettings,
    )

    header = HeaderFacts(codec="mp3", bitrate_kbps=192)
    copies = [
        _copy(
            rf"M:\Music\{folder}\Song.mp3",
            bitrate=192_000,
            integrity="pass",
            quality=QualityProfile(
                header, DecodedFacts(seconds=30, decode_errors=errors), "analysed"
            ),
        )
        for folder, errors in (("First", 40), ("Second", 0))
    ]

    ranked = rank_copies(copies, quality=QualitySettings(model="detailed"))
    assert ranked[0].facts == copies[1]
    assert [(entry.decided_by, entry.deciding_stage) for entry in ranked] == [
        ("integrity", "integrity.errors"),
        ("integrity", "integrity.errors"),
    ]


def test_ranking_evidence_keeps_a_bitrate_tie_and_reports_the_path() -> None:
    from beatneat.domain.audio_quality import QualitySettings

    quality = QualitySettings(model="detailed", bitrate_band_percent=10)
    first = _copy(r"M:\Music\A\Song.mp3", bitrate=300_000, integrity="pass")
    second = _copy(r"M:\Music\B\Song.mp3", bitrate=320_000, integrity="pass")
    ranked = rank_copies([second, first], quality=quality)
    evidence = rules.ranking_evidence(ranked, quality=quality)

    assert len(evidence) == 1
    contest = evidence[0]
    assert contest.paths == (first.path, second.path)
    assert len(contest.steps) == 15
    steps = {step.id: step for step in contest.steps}
    assert steps["bitrate"].state == "tie"
    assert steps["bitrate"].values == ("300 kbps", "320 kbps")
    assert steps["path"].state == "decides"
    assert ranked[0].facts == first
    assert "then A to Z" in steps["path"].label
