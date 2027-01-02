"""0.8.11: one table places every setting in a group and a tier (0.8.60: and a sub-group).

``ui/settings_layout.py`` is the only place that decides where a setting shows: its group (one
of fourteen, in order), its section and whether it is essential or advanced. A setting
without a line, a line for an unknown setting, group or section, or a key placed twice fails
here, so a new setting cannot land in the workspace by accident.
"""

from __future__ import annotations

import re

import pytest

from beatneat.config import UserSettings
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD, SETTINGS_REFERENCE
from beatneat.ui.documentation_rendering import ICON_DIRECTORY
from beatneat.ui.settings_captions import advanced_caption
from beatneat.ui.settings_layout import (
    ADVANCED,
    ESSENTIAL,
    GROUP_KEYS,
    GROUPS_BY_KEY,
    LEGACY_FIELDS,
    PATH_SEPARATOR,
    PLACEMENTS,
    SETTINGS_GROUPS,
    SUBGROUPS,
    WORKSPACE_FIELDS,
    _parse,
    _parse_subgroups,
    group_settings,
    placement,
    reason,
    row_key,
    setting_location,
    setting_placements,
    split_review_markdown,
    subgroup_of,
    subgroup_path,
)
from beatneat.ui.settings_row_traits import (
    CHIP_ICONS,
    CHIP_KINDS,
    DEPENDENT_SETTINGS,
    GATED_BY,
    SELF_EXPLAINED_DEPENDENTS,
    SUBGROUP_GATES,
    setting_badges,
)


def test_inbox_has_its_own_settings_after_library() -> None:
    assert [group.key for group in SETTINGS_GROUPS][:2] == ["library", "inbox"]
    assert {key for key, place in PLACEMENTS.items() if place.group == "inbox"} == {
        "intake_folders",
        "intake_playlist",
        "intake_playlist_programs",
        "intake_playlist_folder",
        "intake_check_schedule",
        "intake_check_time",
        "intake_full_auto",
        "intake_run_songs",
        "intake_daily_limit",
        "intake_settle_minutes",
        "intake_source_retry_days",
        "intake_playlist_wait_hours",
        "intake_remove_empty",
        "intake_pause_full_screen",
    }


def test_every_setting_has_exactly_one_line() -> None:
    placed = {item.key for item in setting_placements()}
    fields = set(UserSettings.model_fields)
    non_form_fields = WORKSPACE_FIELDS | LEGACY_FIELDS
    assert placed == fields - non_form_fields
    assert not placed & non_form_fields
    assert fields >= non_form_fields


def test_every_group_has_essentials_and_tiers_are_known() -> None:
    for group in SETTINGS_GROUPS:
        assert group_settings(group.key, ESSENTIAL), group.key
    assert {item.tier for item in PLACEMENTS.values()} == {ESSENTIAL, ADVANCED}
    essentials = [item for item in setting_placements() if item.essential]
    # Guided by default: a small share of the settings is essential.
    assert len(essentials) < len(setting_placements()) / 4


def test_settings_that_share_a_row_share_a_place() -> None:
    for enabled, credential in (
        ("discogs_search_enabled", "discogs_credential_ref"),
        ("fanarttv_enabled", "fanarttv_credential_ref"),
        ("theaudiodb_enabled", "theaudiodb_credential_ref"),
        ("lastfm_enabled", "lastfm_credential_ref"),
        ("brave_image_search_enabled", "brave_search_credential_ref"),
    ):
        first, second = placement(enabled), placement(credential)
        assert (first.group, first.section, first.tier) == (
            second.group,
            second.section,
            second.tier,
        )


def test_rule_settings_of_the_wireframe_are_advanced_album_rules() -> None:
    assert placement("original_album_policy").essential
    assert placement("original_album_policy").group == "albums"
    for rule in ("title_repeat_suffix", "album_choice_duet_credit_order"):
        assert placement(rule).group == "albums"
        assert not placement(rule).essential
    assert advanced_caption(GROUPS_BY_KEY["albums"], 34) == "Advanced · 34 rules"
    assert advanced_caption(GROUPS_BY_KEY["plex"], 1) == "Advanced · 1 setting"
    assert advanced_caption(GROUPS_BY_KEY["plex"]) == "Advanced"


def test_an_unlisted_setting_still_shows_folded() -> None:
    # A future Assistant setting without a line folds into the Assistant section.
    assistant = placement("assistant_some_future_setting")
    assert (assistant.group, assistant.section, assistant.tier) == (
        "ai",
        "assistant",
        ADVANCED,
    )
    other = placement("some_future_plex_setting", "integrations")
    assert (other.group, other.tier) == ("plex", ADVANCED)


@pytest.mark.parametrize(
    "text",
    [
        "[nowhere]\nfoo  bar  E\n",
        "[library]\nfoo  nowhere  E\n",
        "[library]\nfoo  scanning  X\n",
        "foo  scanning  E\n",
        "[library]\nfoo  scanning  E\nfoo  scanning  A\n",
    ],
)
def test_a_malformed_table_is_refused(text: str) -> None:
    with pytest.raises((ValueError, KeyError)):
        _parse(text)


def test_the_assistant_section_of_ai_providers() -> None:
    """The Assistant's settings: its switch, provider and privacy first, the rest folded."""

    tiers = {
        key: (placement(key).group, placement(key).section, placement(key).tier)
        for key in (
            "assistant_enabled",
            "assistant_provider",
            "assistant_privacy",
            "assistant_claude_model",
            "assistant_model",
            "assistant_endpoint_url",
        )
    }
    assert {key: tier for key, (_group, _section, tier) in tiers.items()} == {
        "assistant_enabled": ESSENTIAL,
        "assistant_provider": ESSENTIAL,
        "assistant_privacy": ESSENTIAL,
        "assistant_claude_model": ADVANCED,
        "assistant_model": ADVANCED,
        "assistant_endpoint_url": ADVANCED,
    }
    assert {(group, section) for group, section, _tier in tiers.values()} == {("ai", "assistant")}


def test_rows_without_a_setting_are_placed_by_name() -> None:
    assert row_key("environmentCard", "library", "Environment & setup") == "@environmentCard"
    # The shared documentation link's name is no key: the tab and label are.
    assert (
        row_key("documentationLinkButton", "providers", "Documentation")
        == "@providers:Documentation"
    )
    rows = [key for key in PLACEMENTS if key.startswith("@")]
    assert "@environmentCard" in rows and "@recoveryMaintenanceGroup" in rows


def test_every_setting_has_a_reason_and_a_location() -> None:
    for item in setting_placements():
        assert reason(item.key), item.key
    assert (
        setting_location("naming_template", "Path template")
        == "Settings → Tags and names → File and folder names → Path template"
    )
    assert setting_location("album_choice_duet_album", "Duet") == (
        "Settings → Albums and releases → Album choice → Advanced → Duet"
    )
    assert "Profile" in setting_location("settings_starting_profile", "Starting profile")
    for reference in SETTINGS_REFERENCE:
        assert reference.group in GROUP_KEYS


def test_the_review_document_lists_every_setting_and_profile() -> None:
    labels = {reference.field: reference.topic for reference in SETTINGS_REFERENCE}
    document = split_review_markdown(
        labels, (("careful", "Careful", "Stricter.", {"backup_retention_days": "90"}),)
    )
    for item in setting_placements():
        assert f"`{item.key}`" in document
    for group in SETTINGS_GROUPS:
        assert f"## {group.label}" in document
    assert "### Careful (`careful`)" in document
    assert SETTINGS_BY_FIELD["backup_retention_days"].topic in document


# -- 0.8.60: sub-groups, dependents and chips ------------------------------------------------------


def test_every_line_has_a_subgroup_of_its_own_section() -> None:
    for key, item in PLACEMENTS.items():
        found = subgroup_of(key)
        assert found is not None, key
        assert (found.group, found.section) == (item.group, item.section), key
    members = [member for groups in SUBGROUPS.values() for sub in groups for member in sub.members]
    assert len(members) == len(set(members))
    assert set(members) == set(PLACEMENTS)


def test_a_subgroup_is_never_split_within_a_tier() -> None:
    """A sub-group's rows are consecutive within their section and tier, so one panel holds
    them (the table's line order is the rows' order)."""

    for (group, section), groups in SUBGROUPS.items():
        for tier in (ESSENTIAL, ADVANCED):
            lines = sorted(
                (item.position, item.key)
                for item in PLACEMENTS.values()
                if (item.group, item.section, item.tier) == (group, section, tier)
            )
            runs: list[str] = []
            for _position, key in lines:
                sub = subgroup_of(key)
                assert sub is not None
                if not runs or runs[-1] != sub.key:
                    runs.append(sub.key)
            assert len(runs) == len(set(runs)), (group, section, tier, runs)
        assert [sub.tint for sub in groups] == [index % 3 + 1 for index in range(len(groups))]


def test_subgroups_have_plain_titles_lines_and_bundled_icons() -> None:
    for groups in SUBGROUPS.values():
        for sub in groups:
            assert sub.title and sub.line and sub.title[0].isupper(), sub
            assert sub.line.endswith("."), sub
            assert not re.search(r"\([a-z]{2}\)|_", sub.title + sub.line), sub
            assert (ICON_DIRECTORY / f"{sub.icon_name}.svg").is_file(), sub.icon_name
    assert subgroup_path("acoustid_credential_ref") == PATH_SEPARATOR.join(
        ("Identification and research", "Online sources", "AcoustID fingerprint lookup")
    )


@pytest.mark.parametrize(
    "text",
    [
        "[nowhere sources]\nfoo | lock | Foo\n    : A line.\n    bar\n",
        "foo | lock | Foo\n",
        "[identification sources]\n    : A line.\n",
        "[identification sources]\nfoo | lock\n",
    ],
)
def test_a_malformed_subgroup_table_is_refused(text: str) -> None:
    with pytest.raises((ValueError, KeyError)):
        _parse_subgroups(text)


def _option_values(field: str) -> frozenset[str]:
    details = SETTINGS_BY_FIELD[field].details
    return details.option_values() if details is not None else frozenset()


def test_every_dependent_hangs_under_its_parent() -> None:
    """A child sits in its parent's section, tier and sub-group, below it, with only other
    dependents of the parent's chain between them; a choice parent's values are its own."""

    for child, gate in GATED_BY.items():
        parent = PLACEMENTS[gate.parent]
        item = PLACEMENTS[child]
        assert gate.parent in SETTINGS_BY_FIELD, child
        assert (item.group, item.section, item.tier) == (parent.group, parent.section, parent.tier)
        assert subgroup_of(child) == subgroup_of(gate.parent), child
        assert parent.position < item.position, child
        between = [
            other.key
            for other in PLACEMENTS.values()
            if (other.group, other.section, other.tier) == (item.group, item.section, item.tier)
            and parent.position < other.position < item.position
        ]
        for key in between:
            chain = key
            while chain in GATED_BY and chain != gate.parent:
                chain = GATED_BY[chain].parent
            assert chain == gate.parent, (child, key)
        values = _option_values(gate.parent)
        if values:
            assert bool(gate.values) != bool(gate.unless), child
            assert set(gate.values) | set(gate.unless) <= values, child
        else:
            assert not gate.values and not gate.unless, child
        assert gate.sentence("Parent").startswith("Used when ")


def test_subgroup_gates_name_real_subgroups_and_parents() -> None:
    for (group, section, key), gate in SUBGROUP_GATES.items():
        assert key in {sub.key for sub in SUBGROUPS[group, section]}, (group, section, key)
        assert gate.parent in SETTINGS_BY_FIELD
        values = _option_values(gate.parent)
        if values:
            assert gate.values, key
            assert set(gate.values) <= values, key
        else:
            assert not gate.values, key


def test_every_disabled_dependent_says_what_it_waits_for() -> None:
    """A setting its form disables hangs from its parent, sits in a sub-group that uses one, or
    waits for something no row shows (a provider choice of either kind, an add-on)."""

    gated_subgroups = set(SUBGROUP_GATES)
    for field in DEPENDENT_SETTINGS:
        sub = subgroup_of(field)
        assert sub is not None
        assert (
            field in GATED_BY
            or (sub.group, sub.section, sub.key) in gated_subgroups
            or field in SELF_EXPLAINED_DEPENDENTS
        ), field
    assert SELF_EXPLAINED_DEPENDENTS <= DEPENDENT_SETTINGS


def test_badges_are_chips_and_only_the_write_chip_is_amber() -> None:
    assert setting_badges(("acoustid_credential_ref",)) == ("This computer only",)
    assert setting_badges(("plex_enabled",)) == ("This computer only", "Online")
    assert setting_badges(("path_update_mode",)) == ("Changes files",)
    assert setting_badges(("sqlite_library",))[-1] == "Restart needed"
    assert "Machine-local" not in CHIP_KINDS
    assert [label for label, kind in CHIP_KINDS.items() if kind == "files"] == ["Changes files"]
    for icon in CHIP_ICONS.values():
        assert (ICON_DIRECTORY / f"{icon}.svg").is_file()
