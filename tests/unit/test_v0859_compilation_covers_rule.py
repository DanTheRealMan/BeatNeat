"""0.8.59: the compilation-covers ruling has its rule name and its row, like every other ruling.

Cover-only holds showing per-track original covers inside a
compilation album are fine. 0.8.17 made it the setting Mixed covers: compilation albums
(``mixed_covers_compilations``, default ``leave``), but the ruling had no rule name and no row in
"Every rule and its setting" (docs/album-choice-rules.md), so the rule table, the rule-name map and
the ruling-to-setting map did not know it. Its internal code stays inside the code; every client
reads the rule's name.
"""

from __future__ import annotations

from pathlib import Path

from tests.unit.test_v0784_ruling_settings_table import _field, rows_of

from beatneat.config import UserSettings
from beatneat.domain.curation_rule_names import RULE_NAMES, rule_name
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.rule_names import plain_rule_text, rule_label, rule_setting
from beatneat.ui.setting_details import SETTING_DETAILS
from beatneat.ui.setting_details.render import details_html, details_markdown, details_plain
from beatneat.ui.setting_details.rule_codes import RULE_CODES

ROOT = Path(__file__).resolve().parents[2]
FIELD = "mixed_covers_compilations"
NAME = "Mixed covers: compilation albums"
CODE = RULE_CODES[FIELD]


def test_the_ruling_has_its_name_and_its_setting() -> None:
    assert RULE_NAMES[CODE] == NAME == rule_name(CODE)
    assert rule_label(CODE) == f"“{NAME}”"
    assert rule_setting(CODE) == FIELD
    assert rule_setting(NAME) == FIELD
    # Evidence that names the rule by its code reads as its name.
    assert plain_rule_text(f"kept by {CODE}") == f"kept by “{NAME}”"


def test_the_rule_table_has_its_row_with_the_settings_default_and_choices() -> None:
    (row,) = rows_of(CODE)
    assert _field(row) == FIELD
    assert row["Rule"].startswith(f"{NAME} — ")
    assert row["Default"] == f"`{UserSettings().mixed_covers_compilations}`" == "`leave`"
    assert row["Alternatives"] == "`include`"
    assert CODE not in " ".join(row.values())


def test_the_covers_topic_lists_the_rule_and_the_index_counts_three_one_off_rules() -> None:
    covers = (ROOT / "docs" / "album-choice-rules" / "covers.md").read_text(encoding="utf-8")
    assert f"| {NAME} |" in covers and f"`{FIELD}` (`leave`)" in covers
    index = (ROOT / "docs" / "album-choice-rules.md").read_text(encoding="utf-8")
    assert "Three further rules decided individual tracks and are not settings." in index
    for text in (covers, index):
        assert CODE not in text


def test_its_informational_names_the_rule_never_its_code() -> None:
    reference = SETTINGS_BY_FIELD[FIELD]
    details = SETTING_DETAILS[FIELD]
    assert reference.label == NAME
    assert "per-track original covers inside a compilation album are fine" in details.decides
    for rendered in (
        details_html(reference, details),
        details_markdown(reference, details),
        details_plain(reference, details),
    ):
        assert CODE not in rendered
        assert "rule code" not in rendered.casefold()
