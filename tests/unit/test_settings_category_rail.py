"""The approved Settings category rail follows the setting's purpose."""

from beatneat.ui.documentation_business_logic import group_references
from beatneat.ui.settings_layout import SETTINGS_GROUPS, placement


def test_category_rail_uses_the_fifteen_approved_labels() -> None:
    assert [group.label for group in SETTINGS_GROUPS] == [
        "Library and scanning",
        "Inbox",
        "Identification and research",
        "Albums and releases",
        "Tags and names",
        "Covers and art",
        "Duplicates",
        "Audio and formats",
        "Plex and media servers",
        "AI providers",
        "Automation",
        "Plugins",
        "Backups and recovery",
        "Appearance",
        "Updates and diagnostics",
    ]


def test_technical_and_status_rows_follow_the_category_where_they_are_used() -> None:
    destinations = {
        "@cacheSpaceStatusLabel": ("library", "space"),
        "@diskFreePercentIndicator": ("library", "space"),
        "cache_space_warning_percent": ("library", "space"),
        "cache_ttl_days": ("library", "space"),
        "assistant_enabled": ("ai", "assistant"),
        "duplicate_copies_quality_order": ("duplicates", "quality"),
        "lossless_conversion_enabled": ("audio", "formats"),
        "full_auto_processing_enabled": ("automation", "full_auto"),
        "update_check_schedule": ("updates", "updates"),
    }
    for field, destination in destinations.items():
        actual = placement(field)
        assert (actual.group, actual.section) == destination, field


def test_reviewed_categories_have_short_summaries_and_examples() -> None:
    references = tuple(
        reference
        for category in ("library", "safety", "appearance", "updates")
        for reference in group_references(category)
    )
    assert references
    for reference in references:
        assert 0 < len(reference.governs) <= 90, reference.field
        assert reference.details is not None and reference.details.example, reference.field
