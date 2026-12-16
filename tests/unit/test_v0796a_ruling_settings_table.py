"""0.7.96 part A: the rules with codes (cv)-(dg) are in the table of every rule.

Every rule is a selectable setting with a clear informational: the table "Every rule and its
setting" in docs/album-choice-rules.md names each of them with its setting, default,
alternatives and example; ``test_v0784_ruling_settings_table.py`` checks every row against the code
(the setting exists, its default and alternatives are the code's, its informational has an
example). Part B's rules (co)-(cu) are its own.
"""

from __future__ import annotations

from pathlib import Path

from tests.unit.test_v0784_ruling_settings_table import _ROWS, missing_rules

_RULINGS_0796A = {
    "(cv)",
    "(cw)",
    "(cx)",
    "(cy)",
    "(cz)",
    "(da)",
    "(db)",
    "(dc)",
    "(dd)",
    "(de)",
    "(df)",
    "(dg)",
}
_DOC = Path(__file__).resolve().parents[2] / "docs" / "album-choice-rules.md"


def test_the_table_names_every_ruling_of_0796a() -> None:
    # 0.8.36: a coded rule's row starts with the rule's name.
    assert missing_rules(_RULINGS_0796A) == [], "rules without a row"
    settings = {row["Setting"].strip("`") for row in _ROWS}
    assert {
        "album_choice_length_fingerprint_identity",
        "album_choice_long_version_lp",
        "album_choice_near_match_remix_title",
        "approved_copy_album_rips",
        "approved_longer_copy_no_fingerprint",
        "album_choice_independent_debut",
        "album_choice_reissue_soundtrack_song",
        "album_choice_remaster_outtake_date",
        "duplicate_copies_quality_remaster",
        "approved_regional_twins",
        "album_title_original_edition",
        "album_choice_implausible_musicbrainz_date",
        "album_choice_same_month_composer_soundtrack",
        "approved_contradictions_evidence",
        "approved_contradictions_identity",
        "album_artist_various_on_artist_album",
    } <= settings


def test_the_rules_anchor_and_their_research_version_exist() -> None:
    # The anchor "the-rulings-of-0796" stays for incoming links (business-logic.md, automation.md).
    text = _DOC.read_text(encoding="utf-8")
    assert '<a id="the-rulings-of-0796"></a>' in text
    assert "40-owner-rulings-0796" in text
