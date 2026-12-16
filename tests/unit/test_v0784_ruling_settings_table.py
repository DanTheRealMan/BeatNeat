"""Every curation rule is a selectable setting whose explanation has an example.

The table "Every rule and its setting" in docs/album-choice-rules.md maps each rule to its setting,
default, alternatives and example; this test reads it and checks the settings, their explanations
and the rules against the code. 0.8.36: the Rule column starts with the rule's name, never its
code (the codes are internal identifiers): a coded rule's row starts with its name
(``domain/curation_rule_names.RULE_NAMES``).
"""

from __future__ import annotations

import re
import typing
from pathlib import Path

import pytest

from beatneat.application.rule_conflicts import RULES
from beatneat.config import UserSettings
from beatneat.domain.curation_rule_names import RULE_NAMES
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.setting_details import SETTING_DETAILS
from beatneat.ui.setting_details.render import (
    EXAMPLE_HEADING,
    details_html,
    details_markdown,
    details_plain,
)
from beatneat.ui.setting_details.rule_codes import RULE_CODES

_DOC = Path(__file__).resolve().parents[2] / "docs" / "album-choice-rules.md"
_SECTION = "## Every rule and its setting"
_CODE = re.compile(r"`([^`]+)`")
_RULE_CODE = re.compile(r"^\(([a-z]{1,2})\) ")


def _rows() -> list[dict[str, str]]:
    text = _DOC.read_text(encoding="utf-8")
    assert _SECTION in text, "docs/album-choice-rules.md lost its rule table"
    section = text.split(_SECTION, 1)[1].split("\n## ", 1)[0]
    lines = [line for line in section.splitlines() if line.startswith("|")]
    header = [cell.strip() for cell in lines[0].strip("|").split("|")]
    assert header == ["Rule", "Setting", "Default", "Alternatives", "Example"]
    rows = []
    for line in lines[2:]:
        cells = [cell.strip() for cell in line.strip().strip("|").split(" | ")]
        assert len(cells) == len(header), line
        rows.append(dict(zip(header, cells, strict=True)))
    return rows


_ROWS = _rows()
_RULINGS = {
    "Singles take the later album",
    "VA originals",
    "Edits take the parent album",
    "Featured artists",
    "B-side single",
}
_CODED = {f"({letter})" for letter in "abcdefghijklmnopqrstuvwxyz"}


def _field(row: dict[str, str]) -> str:
    (field,) = _CODE.findall(row["Setting"])
    return field


def rows_of(code: str) -> list[dict[str, str]]:
    """The rows of the coded rule ``code``: each starts with the rule's name."""

    return [row for row in _ROWS if row["Rule"].startswith(RULE_NAMES[code])]


def missing_rules(codes: typing.Iterable[str]) -> list[str]:
    """The coded rules no row of the table starts with the name of."""

    return sorted(code for code in codes if not rows_of(code))


def test_the_table_names_every_rule() -> None:
    named = " ".join(row["Rule"] for row in _ROWS)
    missing = sorted(rule for rule in _RULINGS if rule not in named)
    assert missing == [], f"rules without a row: {missing}"
    assert missing_rules(_CODED) == []


def test_the_rule_codes_of_the_settings_follow_the_table_and_the_conflict_detector() -> None:
    # No row starts with a code; a setting that encodes a coded rule has a row starting with
    # the rule's name (its own name when two settings share a code: "Duplicate quality:
    # remasters").
    assert [row["Rule"] for row in _ROWS if _RULE_CODE.match(row["Rule"])] == []
    for field, code in RULE_CODES.items():
        names = {RULE_NAMES[code]} | {rule.name for rule in RULES.values() if rule.setting == field}
        rows = [row for row in _ROWS if _field(row) == field]
        assert rows, f"{field} has no row"
        assert any(row["Rule"].startswith(tuple(names)) for row in rows), (field, names)
    for code, rule in RULES.items():
        if re.fullmatch(r"\([a-z]{1,2}\)", code):
            assert RULE_CODES.get(rule.setting) == code, (code, rule.setting)


def test_a_rule_setting_is_named_by_its_label_never_its_rule_code() -> None:
    """A user reads the setting label and location. Script names are copied separately."""

    reference = SETTINGS_BY_FIELD["album_choice_bonus_disc_b_side"]
    details = SETTING_DETAILS[reference.field]
    code = RULE_CODES[reference.field]

    for rendered in (
        details_html(reference, details),
        details_markdown(reference, details),
        details_plain(reference, details),
    ):
        assert code not in rendered
        assert "rule code" not in rendered.casefold()
    # The desktop uses the label. The settings reference retains the script name.
    assert reference.field not in details_html(reference, details)
    assert reference.field in details_markdown(reference, details)
    assert reference.label in details_html(reference, details)
    assert details_plain(reference, details).startswith(f"{reference.label}.")


@pytest.mark.parametrize("row", _ROWS, ids=[row["Rule"][:60] for row in _ROWS])
def test_every_rule_has_a_setting_with_an_explanation_and_an_example(
    row: dict[str, str],
) -> None:
    (field,) = _CODE.findall(row["Setting"])
    assert field in UserSettings.model_fields, field
    details = SETTING_DETAILS.get(field)
    assert details is not None, f"{field} has no informational"
    assert details.decides.strip() and details.default.strip()
    assert len(details.example.strip()) >= 80, f"{field}: the informational has no real example"
    assert EXAMPLE_HEADING in details_html(SETTINGS_BY_FIELD[field], details)
    assert row["Example"].strip(), row
    # The default named here is the setting's default.
    (default,) = _CODE.findall(row["Default"])
    assert default == str(getattr(UserSettings(), field)), field
    # The alternatives named here are the setting's other choices.
    annotation = UserSettings.model_fields[field].annotation
    if typing.get_origin(annotation) is typing.Literal:
        alternatives = set(_CODE.findall(row["Alternatives"]))
        values = {str(value) for value in typing.get_args(annotation)}
        assert alternatives == values - {default}, field
        assert details.option_values() == values, field
