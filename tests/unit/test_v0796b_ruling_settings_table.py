"""0.7.96 part B: the rules with codes (cn)-(cu) are in the table of every rule.

Every rule is a selectable setting with a clear informational: the table "Every rule and its
setting" in docs/album-choice-rules.md names each with its setting, default, alternatives and
example; ``test_v0784_ruling_settings_table.py`` checks every row against the code.
"""

from __future__ import annotations

from tests.unit.test_v0784_ruling_settings_table import rows_of

from beatneat.application.rule_conflicts import PRECEDENCE, RULES
from beatneat.config import UserSettings

_RULINGS = {
    "(cn)": ("content_class_detection", "names_and_signal"),
    "(co)": ("content_grouping_shape", "by_source_size"),
    "(cp)": ("content_grouping_date", "source_first_year"),
    "(cq)": ("content_comedy_genre", "comedy"),
    "(cr)": ("content_unidentified_artist", "unknown"),
    "(cs)": ("content_no_artist_credit", "label_or_series"),
    "(ct)": ("content_personal_recordings", "private_grouping"),
    "(cu)": ("content_clip_credit", "show_or_film"),
}


def test_the_table_names_every_ruling_of_0796b() -> None:
    # 0.8.36: a coded rule's row starts with the rule's name.
    for ruling, (field, default) in _RULINGS.items():
        rows = rows_of(ruling)
        assert len(rows) == 1, f"{ruling} has no row"
        (row,) = rows
        assert row["Setting"] == f"`{field}`"
        assert row["Default"] == f"`{default}`"
        assert getattr(UserSettings(), field) == default


def test_every_ruling_is_registered_in_the_rule_conflict_detector() -> None:
    tiers = {
        ruling for decision in PRECEDENCE.values() for tier in decision for ruling in tier.rulings
    }
    for ruling, (field, _default) in _RULINGS.items():
        assert RULES[ruling].setting == field
        assert ruling in tiers, f"{ruling} is in no precedence tier"
