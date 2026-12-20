"""Year labels shared by Analytics and the chips in Library."""

from typing import Final

from beatneat.domain.analytics import AnalyticsFilters, DateBasis
from beatneat.messages import Message
from beatneat.ui import review_messages as words

YEAR_NAMES: Final[dict[DateBasis, Message]] = {
    "original": words.LIBRARY_ORIGINAL_YEAR,
    "release": words.LIBRARY_RELEASED_YEAR,
    "added": words.LIBRARY_ADDED_YEAR,
    "played": words.LIBRARY_PLAYED_YEAR,
}


def year_range_text(filters: AnalyticsFilters) -> str:
    """Show which year counts next to the range, including a single open-ended bound."""

    first, last = filters.year_from, filters.year_to
    if first is None and last is None:
        return ""
    if first is None:
        years = words.LIBRARY_THROUGH_YEAR(year=str(last))
    elif last is None:
        years = words.LIBRARY_FROM_YEAR(year=str(first))
    elif first == last:
        years = str(first)
    else:
        years = f"{first}\u2013{last}"
    return f"{years}, {YEAR_NAMES[filters.year_by]()}"
