"""0.7.90 (part A): the rules with codes (aa)-(an) are in the table of every rule.

Every rule is a selectable setting with a clear informational: the table "Every rule and its
setting" in docs/album-choice-rules.md names each of them with its setting, default,
alternatives and example; ``test_v0784_ruling_settings_table.py`` checks every row against the code
(the setting exists, its default and alternatives are the code's, its informational has an
example).
"""

from __future__ import annotations

from tests.unit.test_v0784_ruling_settings_table import _ROWS, missing_rules

_RULINGS_1030 = {f"(a{letter})": None for letter in "abcdefghijklmn"}


def test_the_table_names_every_rule_aa_to_an() -> None:
    # 0.8.36: a coded rule's row starts with the rule's name.
    assert missing_rules(_RULINGS_1030) == [], "rules without a row"
    settings = {row["Setting"].strip("`") for row in _ROWS}
    assert {
        "album_choice_debut_best_of_album",
        "album_choice_name_tag_artist_conflict",
        "album_choice_duet_credit_order",
        "album_choice_regional_title",
        "album_choice_retitled_reissue",
        "artist_name_preferred_spellings",
        "album_choice_charity_ensemble",
        "album_choice_va_soundtrack_lead_act",
        "album_choice_duet_credited_artist_album",
        "album_choice_va_original_album_edition",
        "album_choice_date_source_order",
        "album_choice_unordered_single_soundtrack",
        "album_choice_concept_album",
        "artwork_original_country_front",
    } <= settings
