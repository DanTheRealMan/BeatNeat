"""0.7.95: the rules with codes (cg)-(cm) are in the table of every rule.

Every rule is a selectable setting with a clear informational: the table "Every rule and its
setting" in docs/album-choice-rules.md names each of them with its setting, default,
alternatives and example; ``test_v0784_ruling_settings_table.py`` checks every row against the code
(the setting exists, its default and alternatives are the code's, its informational has an
example). Rule code (cn) arrived in 0.7.96 part B with (co)-(cu)
(``test_v0796b_ruling_settings_table.py``).
"""

from __future__ import annotations

from tests.unit.test_v0784_ruling_settings_table import _ROWS, missing_rules

_RULINGS_0795 = {"(cg)", "(ch)", "(ci)", "(cj)", "(ck)", "(cl)", "(cm)"}


def test_the_table_names_every_ruling_of_0795() -> None:
    # 0.8.36: a coded rule's row starts with the rule's name.
    assert missing_rules(_RULINGS_0795) == [], "rules without a row"
    settings = {row["Setting"].strip("`") for row in _ROWS}
    assert {
        "artist_name_release_billing",
        "album_choice_edition_recording",
        "identity_fingerprint_conflict",
        "album_artist_joint_album",
        "representative_cover_tie_in",
        "album_write_original_frames",
        "album_choice_radio_edit_recording",
    } <= settings
