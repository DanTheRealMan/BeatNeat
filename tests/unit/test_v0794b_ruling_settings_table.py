"""0.7.94 part B: the rules with codes (bz)-(cf) (fifth set) and the album-choice
settings of A2 and A7 are in the table of every rule.

Every rule is a selectable setting with a clear informational: the table "Every rule and its
setting" in docs/album-choice-rules.md names each of them with its setting, default,
alternatives and example; ``test_v0784_ruling_settings_table.py`` checks every row against the code
(the setting exists, its default and alternatives are the code's, its informational has an
example).
"""

from __future__ import annotations

from tests.unit.test_v0784_ruling_settings_table import _ROWS, missing_rules

_RULINGS_0794 = {"(bz)", "(ca)", "(cb)", "(cc)", "(cd)", "(ce)", "(cf)"}


def test_the_table_names_every_ruling_of_the_fifth_set() -> None:
    # 0.8.36: a coded rule's row starts with the rule's name.
    assert missing_rules(_RULINGS_0794) == [], "rules without a row"
    settings = {row["Setting"].strip("`") for row in _ROWS}
    assert {
        "album_choice_demo_album",
        "album_choice_score_cue_soundtrack",
        "album_choice_bbc_session_soundtrack",
        "album_choice_remix_album",
        "album_choice_radio_edit_collection",
        "album_choice_foreign_edition_album",
        "album_choice_bonus_disc_b_side",
        "album_choice_twin_decision_lead",
        "album_choice_twin_precise_date",
        "album_artist_joint_track_credit",
        "album_choice_track_position_ambiguous",
    } <= settings
