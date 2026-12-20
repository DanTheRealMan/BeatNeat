"""0.7.91: the rules with codes (ay)-(bn) and (bo)-(bt) are in the table of every rule.

Every rule is a selectable setting with a clear informational: the table "Every rule and its
setting" in docs/album-choice-rules.md names each of them with its setting, default,
alternatives and example; ``test_v0784_ruling_settings_table.py`` checks every row against the code
(the setting exists, its default and alternatives are the code's, its informational has an
example). Rule code (bf) is the B-side rule.
"""

from __future__ import annotations

from tests.unit.test_v0784_ruling_settings_table import _ROWS, missing_rules

_RULINGS_1031 = {"(ay)", "(az)", *(f"(b{letter})" for letter in "abcdefghijklmnopqrst")}


def test_the_table_names_every_rule_ay_to_bt() -> None:
    # 0.8.36: a coded rule's row starts with the rule's name.
    assert missing_rules(_RULINGS_1031) == [], "rules without a row"
    settings = {row["Setting"].strip("`") for row in _ROWS}
    assert {
        "approved_copy_contradictions",
        "album_choice_unordered_single_hits_collection",
        "album_choice_later_main_edition_date",
        "album_choice_machine_renamed_file_name",
        "album_choice_instrumental_file_name",
        "album_choice_credited_name",
        "album_choice_showcase_group_album",
        "album_choice_b_side_before_soundtrack",
        "album_choice_debut_edition_country",
        "album_choice_new_mix_rerelease",
        "album_choice_va_library_copy_evidence",
        "album_choice_unordered_single_compilation",
        "album_choice_debut_singles_collection",
        "album_choice_album_before_single",
        "album_choice_reissue_only_catalog_date",
        "album_artist_accompaniment_credit",
        # The third set (bo)-(bt).
        "album_choice_title_song_soundtrack",
        "album_choice_soundtrack_edit_single",
        "album_choice_studio_cast_album",
        "album_choice_edit_b_side_parent",
        "album_choice_long_version",
        "album_choice_classical_va_copy",
    } <= settings
