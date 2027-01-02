"""Every setting has a detailed explanation (``ui/setting_details``).

The details of a setting say what it decides, every value and its effect, the default and why,
the settings it works with, when to change it and what never changes. A new ``UserSettings``
field fails ``test_every_setting_has_details`` by name until its ``SettingDetails`` is written in
the module of its Settings tab; ``docs/business-logic.md`` carries the same text
(``scripts/settings_details.py --write``). The texts describe current behavior neutrally: no
owner references, no "ruling" prose, no internal rule codes and no version tags.
"""

from __future__ import annotations

import re
import typing
from collections import defaultdict

import pytest
from scripts.settings_details import (
    BEGIN_MARKER,
    BUSINESS_LOGIC_DOC,
    END_MARKER,
    outputs,
    settings_pages,
    stale_pages,
)

from beatneat.application.settings_profile import (
    V0859_LOCAL_DISPLAY_FIELDS,
    V0859_PROFILE_FIELDS,
)
from beatneat.config import UserSettings
from beatneat.ui.documentation_business_logic import (
    SETTINGS_BY_FIELD,
    SETTINGS_DETAILS_SECTION,
    SETTINGS_REFERENCE,
    SettingReference,
)
from beatneat.ui.documentation_model import DocCollapsible, DocHeading
from beatneat.ui.setting_details import SETTING_DETAILS
from beatneat.ui.setting_details.model import SettingDetails, SettingOption
from beatneat.ui.setting_details.render import (
    details_html,
    details_markdown,
    details_plain,
    inline_html,
    inline_markdown,
)
from beatneat.ui.settings_layout import GROUP_KEYS, LEGACY_FIELDS

# An informational contains several paragraphs in addition to the short Settings row summary.
MINIMUM_TOTAL_CHARACTERS = 450
MINIMUM_PART_CHARACTERS = 40


_EMPTY = SettingDetails("", (), "", "", "", "")


@pytest.mark.parametrize(
    "field",
    (
        "intake_check_schedule",
        "intake_check_time",
        "intake_pause_full_screen",
        "intake_playlist_wait_hours",
        "intake_remove_empty",
        "intake_settle_minutes",
        "intake_source_retry_days",
    ),
)
def test_inbox_advice_and_example_add_to_the_explanation(field: str) -> None:
    details = SETTING_DETAILS[field]
    parts = (details.decides, details.when_to_change, details.example)
    assert len(set(parts)) == 3
    assert all(part and len(part) >= MINIMUM_PART_CHARACTERS for part in parts)
    assert details.decides != details.default
    if field == "intake_check_time":
        assert "daily" in details.example.lower()


def _d() -> SettingDetails:
    details = SETTINGS_BY_FIELD["full_auto_moderate_evidence"].details
    assert details is not None
    return details


def _literal_values(field: str) -> frozenset[str] | None:
    annotation = UserSettings.model_fields[field].annotation
    if typing.get_origin(annotation) is typing.Literal:
        return frozenset(str(value) for value in typing.get_args(annotation))
    return None


def test_every_setting_has_details() -> None:
    missing = [field for field in UserSettings.model_fields if field not in SETTING_DETAILS]

    assert missing == [], (
        "These settings have no informational: add a SettingDetails for each in the module of "
        "its Settings tab under src/beatneat/ui/setting_details, then run "
        f"`uv run python scripts/settings_details.py --write`: {missing}"
    )
    assert set(SETTING_DETAILS) <= set(UserSettings.model_fields), "Details of an unknown field."


def test_every_setting_has_a_short_row_summary_and_an_example() -> None:
    over_length = {
        reference.field: len(reference.governs)
        for reference in SETTINGS_REFERENCE
        if len(reference.governs) > 90
    }
    missing_example = {
        reference.field
        for reference in SETTINGS_REFERENCE
        if not SETTING_DETAILS.get(reference.field, _EMPTY).example.strip()
    }

    assert (over_length, missing_example) == ({}, set())


@pytest.mark.parametrize("field", list(UserSettings.model_fields))
def test_the_details_are_complete(field: str) -> None:
    details = SETTING_DETAILS.get(field)
    if details is None:
        pytest.fail(f"{field} has no informational (see test_every_setting_has_details).")
    for part in ("decides", "default", "when_to_change", "safety"):
        text = getattr(details, part)
        assert len(text.strip()) >= MINIMUM_PART_CHARACTERS, f"{field}: {part} is too short"
    assert len(details.options) >= 2, f"{field}: name every value (at least two)"
    assert all(option.name.strip() and option.effect.strip() for option in details.options)
    total = sum(len(text) for text in details.texts())
    assert total >= MINIMUM_TOTAL_CHARACTERS, f"{field}: {total} characters"
    for text in (*details.texts(), details.title):
        assert text.count("`") % 2 == 0, f"{field}: unbalanced backticks in {text!r}"
        assert "\n" not in text and "  " not in text, f"{field}: stray whitespace in {text!r}"


@pytest.mark.parametrize("field", list(UserSettings.model_fields))
def test_every_value_is_named(field: str) -> None:
    details = SETTING_DETAILS.get(field)
    if details is None:
        pytest.fail(f"{field} has no informational (see test_every_setting_has_details).")
    literal = _literal_values(field)
    if literal is not None:
        missing = sorted(literal - details.option_values())
        unknown = sorted(details.option_values() - literal)
        assert missing == [], f"{field}: the details name no choice for {missing}"
        assert unknown == [], f"{field}: the details name values the setting refuses: {unknown}"
    elif UserSettings.model_fields[field].annotation is bool:
        assert [option.name for option in details.options] == ["On", "Off"], field
        assert details.option_values() == frozenset(), field


# Wording a public explanation must not carry: a person who owns the project, "ruling" prose
# and version tags of BeatNeat itself. The
# identifiers owner_order and library.ruling_impact.preview and third-party versions stay.
_NOT_NEUTRAL = re.compile(
    r"\bowner(?!_order)|\bruling(?!_impact)|(?<!pysqlite3 )\b0\.[5-8]\.\d+\b", re.IGNORECASE
)


@pytest.mark.parametrize("field", list(UserSettings.model_fields))
def test_the_texts_are_neutral(field: str) -> None:
    reference = SETTINGS_BY_FIELD[field]
    details = SETTING_DETAILS.get(field, _EMPTY)
    texts = (
        reference.label,
        reference.default,
        reference.governs,
        details.title,
        *details.texts(),
        *(option.name for option in details.options),
    )
    found = [match.group(0) for text in texts for match in _NOT_NEUTRAL.finditer(text)]
    assert found == [], f"{field}: {found}"


# An internal rule code: a letter or two in parentheses, "(v)", "(cf)", never after a letter (the
# plural "file(s)" is not one), or the words "rule code".
_RULE_CODE_TEXT = re.compile(r"(?<![A-Za-z])\([a-d]?[a-z]\)|[Rr]ule codes?")


@pytest.mark.parametrize("field", list(UserSettings.model_fields))
def test_the_texts_name_no_rule_codes(field: str) -> None:
    """A rule is named by what it does and by its setting, never by its internal code: codes are
    identifiers for the API, MCP and the developer table (docs/album-choice-rules.md)."""

    reference = SETTINGS_BY_FIELD[field]
    details = SETTING_DETAILS.get(field, _EMPTY)
    texts = (
        reference.label,
        reference.governs,
        details.title,
        *details.texts(),
        details_plain(reference, details),
        details_html(reference, details),
    )
    found = [match.group(0) for text in texts for match in _RULE_CODE_TEXT.finditer(text)]
    assert found == [], f"{field}: {found}"


def test_settings_that_share_a_row_have_their_own_titles() -> None:
    rows: dict[tuple[str, str], list[str]] = defaultdict(list)
    for reference in SETTINGS_REFERENCE:
        rows[(reference.tab, reference.label)].append(reference.field)
    shared = {row: fields for row, fields in rows.items() if len(fields) > 1}

    assert shared, "The provider rows hold two settings each."
    for fields in shared.values():
        titles = [SETTING_DETAILS[field].title for field in fields if field in SETTING_DETAILS]
        assert all(titles) and len(set(titles)) == len(titles), fields
    single = [field for fields in rows.values() if len(fields) == 1 for field in fields]
    assert [field for field in single if SETTING_DETAILS.get(field, _EMPTY).title] == []


def test_the_reference_exposes_the_details_and_keeps_the_summary() -> None:
    reference = SETTINGS_BY_FIELD["full_auto_moderate_evidence"]

    assert reference.details is SETTING_DETAILS["full_auto_moderate_evidence"]
    assert reference.governs and len(reference.governs) < len(details_plain(reference, _d()))
    assert reference.topic == reference.label
    assert SETTINGS_BY_FIELD["fanarttv_credential_ref"].topic != "Fanart.tv"


def test_settings_summaries_and_labels_use_plain_names() -> None:
    from beatneat.automation.interface_map import _catalog

    operations = _catalog()
    script_names = set(operations) | {field for field in UserSettings.model_fields if "_" in field}
    named_identifiers = re.compile(
        r"(?<!\w)(?:" + "|".join(re.escape(name) for name in sorted(script_names)) + r")(?!\w)"
    )
    namespaces = "|".join(sorted({re.escape(name.split(".", 1)[0]) for name in operations}))
    qualified_operations = re.compile(
        rf"(?<![\w.])(?:{namespaces})\.[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*|\.\*)+"
    )
    internal_values = re.compile(r"\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b|\b(?:RP|ID)-\d+\b")
    guards = (named_identifiers, qualified_operations, internal_values, _RULE_CODE_TEXT)
    offenders = {
        reference.field: sorted(set(found))
        for reference in SETTINGS_REFERENCE
        if (
            found := [
                match.group(0)
                for text in (reference.label, reference.topic, reference.governs)
                for guard in guards
                for match in guard.finditer(text)
            ]
        )
    }
    assert offenders == {}


def test_informationals_keep_their_own_script_names_behind_the_copy_action() -> None:
    from beatneat.ui.setting_info import details_markup

    rows: dict[tuple[str, str], list[SettingReference]] = defaultdict(list)
    for reference in SETTINGS_REFERENCE:
        rows[reference.tab, reference.label].append(reference)
    offenders = []
    for references in rows.values():
        markup = details_markup(tuple(references))
        offenders.extend(
            reference.field
            for reference in references
            if "_" in reference.field
            and re.search(rf"(?<!\w){re.escape(reference.field)}(?!\w)", markup)
        )
    assert offenders == []


def test_rendering_marks_code_and_escapes_markup() -> None:
    assert inline_html("a `x_y` <b> & c") == "a <code>x_y</code> &lt;b&gt; &amp; c"
    assert inline_markdown("keep * and _saved_ <x> `a_b*`") == (
        "keep \\* and \\_saved\\_ \\<x\\> `a_b*`"
    )
    details = SettingDetails(
        "Decides `a`.",
        (SettingOption("One", "first", "one"), SettingOption("Two", "second", "two")),
        "Default why.",
        "",
        "When.",
        "Never.",
    )
    reference = SETTINGS_BY_FIELD["duration_display"]
    rich = details_html(reference, details)
    markdown = details_markdown(reference, details)
    plain = details_plain(reference, details)

    assert "<code>a</code>" in rich and "<b>One</b>: first" in rich
    assert "(one)" not in plain and "(<code>one</code>)" not in rich
    assert "Works with other settings" not in rich
    assert "duration_display" not in rich and "settings profiles" in rich
    assert markdown.startswith('<a id="setting-duration-display"></a>\n<details>')
    assert "<code>duration_display</code>" in markdown
    assert "- **One** (`one`): first" in markdown and markdown.endswith("</details>")
    assert "Decides a." in plain and "`" not in plain


@pytest.mark.parametrize("field", sorted(V0859_PROFILE_FIELDS))
def test_every_v102_field_is_portable_in_the_table_and_the_footer(field: str) -> None:
    """0.8.59 composes v102 from every topic's set: each new field shows as portable in its
    settings reference table and in its footer alike (never a staged in-between state)."""

    from beatneat.application import settings_profile
    from beatneat.ui.setting_details import render

    assert field in settings_profile._PORTABLE_FIELDS
    assert field not in settings_profile._V101_PORTABLE_FIELDS
    reference = SETTINGS_BY_FIELD[field]
    assert reference.details is not None
    assert render.portability(field) == "exported and imported with settings profiles"
    assert "exported and imported with settings profiles" in details_html(
        reference, reference.details
    )
    rows = [
        line
        for content in outputs().values()
        for line in content.splitlines()
        if line.startswith(f"| `{field}` |")
    ]
    assert rows and all(row.endswith("| yes |") for row in rows)


@pytest.mark.parametrize("field", sorted(V0859_LOCAL_DISPLAY_FIELDS))
def test_every_new_display_preference_is_machine_local_in_the_table_and_the_footer(
    field: str,
) -> None:
    from beatneat.ui.setting_details import render

    reference = SETTINGS_BY_FIELD[field]
    assert reference.details is not None
    assert render.portability(field) == "machine-local: settings profiles do not export it"
    rows = [
        line
        for content in outputs().values()
        for line in content.splitlines()
        if line.startswith(f"| `{field}` |")
    ]
    assert rows and all(row.endswith("| machine-local |") for row in rows)


def test_the_in_app_documentation_lists_every_setting_by_group() -> None:
    blocks = SETTINGS_DETAILS_SECTION.blocks
    anchors = [block.anchor for block in blocks if isinstance(block, DocHeading)]
    groups = [block for block in blocks if isinstance(block, DocCollapsible)]
    texts = " ".join(paragraph.text for group in groups for paragraph in group.blocks)

    # 0.8.11: one heading per Settings group, in the workspace's order.
    assert anchors == [f"settings-details/{group}" for group in GROUP_KEYS]
    # Each anchored group heading is followed by its paragraphs, one per setting.
    assert [type(block) for block in blocks] == [DocHeading, DocCollapsible] * len(anchors)
    assert sum(len(group.blocks) for group in groups) == len(SETTINGS_BY_FIELD)
    for reference in SETTINGS_REFERENCE:
        assert f'href="settings:{reference.tab}/{reference.control}"' in texts, reference.field
    for field in LEGACY_FIELDS:
        reference = SETTINGS_BY_FIELD[field]
        anchor = f"settings-details/{reference.group}/{field}"
        (paragraph,) = (
            paragraph
            for group in groups
            for paragraph in group.blocks
            if paragraph.anchor == anchor
        )
        assert reference.label in paragraph.text and 'href="settings:' not in paragraph.text
    assert inline_html(_d().decides) in texts


def test_business_logic_markdown_carries_the_current_details() -> None:
    document = BUSINESS_LOGIC_DOC.read_text(encoding="utf-8")
    files = outputs()

    assert BEGIN_MARKER in document and END_MARKER in document
    stale = [
        path.name
        for path, content in files.items()
        if not path.is_file() or path.read_text(encoding="utf-8") != content
    ]
    assert stale == [] and stale_pages(files) == [], (
        "the settings reference is stale: run `uv run python scripts/settings_details.py --write`"
    )
    # Each canonical setting paragraph has one anchor.
    pages = "\n".join(files[page.path] for page in settings_pages())
    for reference in SETTINGS_BY_FIELD.values():
        if reference.details is not None:
            anchor = f'<a id="setting-{reference.field.replace("_", "-")}"></a>'
            redirects = pages.count(
                f"](identification.md#setting-{reference.field.replace('_', '-')})"
            )
            assert pages.count(anchor) == 1 + redirects, reference.field


def test_review_settings_keep_their_previous_documentation_links() -> None:
    from beatneat.ui.documentation_workspace import _current_setting_anchor

    pages = {path.name: content for path, content in outputs().items()}
    for field in (
        "review_album_mode",
        "review_evidence_drawer",
        "review_why_pane_start",
        "review_row_hover",
        "review_queue_reread_seconds",
    ):
        fragment = f"setting-{field.replace('_', '-')}"
        assert f'<a id="{fragment}"></a>' in pages["appearance.md"]
        assert f"](identification.md#{fragment})" in pages["appearance.md"]
        assert f'<a id="{fragment}"></a>' in pages["identification.md"]
        assert _current_setting_anchor(f"settings-details/appearance/{field}") == (
            f"settings-details/identification/{field}"
        )


def test_the_informationals_are_a_declared_desktop_only_interaction() -> None:
    from beatneat.automation.service import _DESKTOP_ONLY_INTERACTIONS

    interaction = next(
        item for item in _DESKTOP_ONLY_INTERACTIONS if item.name == "settings.details_info"
    )
    assert interaction.group == "settings"
    assert "docs/business-logic.md" in interaction.reason
    automation = (BUSINESS_LOGIC_DOC.parent / "automation.md").read_text(encoding="utf-8")
    assert "| `settings.details_info` |" in automation


def test_shared_inbox_controls_have_their_own_reference() -> None:
    titles = set()
    for field in (
        "run_songs",
        "daily_limit",
        "settle_minutes",
        "source_retry_days",
        "playlist_wait_hours",
        "remove_empty",
        "pause_full_screen",
    ):
        key = "intake_" + field
        reference = SETTINGS_BY_FIELD[key]
        assert reference.control.startswith("intake")
        assert reference.details is SETTING_DETAILS[key]
        assert reference.topic.strip() and reference.topic not in titles
        titles.add(reference.topic)
    assert SETTINGS_BY_FIELD["intake_check_schedule"].default == "15 minutes"


def test_inbox_time_explains_daily_checks_and_overdue_checks() -> None:
    clock = SETTING_DETAILS["intake_check_time"]
    assert "Daily" in clock.decides and "local" in clock.decides
    assert "03:00" in clock.default
    assert "15 minutes" in clock.interactions
    assert "asleep" in clock.safety and "closed" in clock.safety
    hourly = next(
        option
        for option in SETTING_DETAILS["intake_check_schedule"].options
        if option.value == "hourly"
    )
    assert "60 minutes" in hourly.effect
