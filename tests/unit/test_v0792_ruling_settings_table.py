"""0.7.92: the rules with codes (bu)-(by) (fourth set) are in the table of every rule.

Every rule is a selectable setting with a clear informational: the table "Every rule and its
setting" in docs/album-choice-rules.md names each of them with its setting, default,
alternatives and example; ``test_v0784_ruling_settings_table.py`` checks every row against the code
(the setting exists, its default and alternatives are the code's, its informational has an
example).
"""

from __future__ import annotations

from tests.unit.test_v0784_ruling_settings_table import _ROWS, missing_rules

_RULINGS_0792 = {"(bu)", "(bv)", "(bw)", "(bx)", "(by)"}


def test_the_table_names_every_ruling_of_the_fourth_set() -> None:
    # 0.8.36: a coded rule's row starts with the rule's name.
    assert missing_rules(_RULINGS_0792) == [], "rules without a row"
    settings = {row["Setting"].strip("`") for row in _ROWS}
    assert {
        "album_choice_near_match_mix",
        "album_choice_themes_collection",
        "album_artist_split_single",
        "album_choice_hits_bonus_disc",
        "album_choice_soundtrack_rerecording",
    } <= settings
