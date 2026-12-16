"""Year labels shared by Analytics and the chips in Library."""

from typing import Final

from beatneat.domain.analytics import AnalyticsFilters, DateBasis

YEAR_NAMES: Final[dict[DateBasis, str]] = {
    "original": "original release",
    "release": "release year",
    "added": "date added",
    "played": "played in",
}


def year_range_text(filters: AnalyticsFilters) -> str:
    """Show which year counts next to the range, including a single open-ended bound."""

    first, last = filters.year_from, filters.year_to
    if first is None and last is None:
        return ""
    if first is None:
        years = f"Through {last}"
    elif last is None:
        years = f"From {first}"
    elif first == last:
        years = str(first)
    else:
        years = f"{first}\u2013{last}"
    return f"{years}, {YEAR_NAMES[filters.year_by]}"
