"""Long dates in recorded Review explanations. Keep the precision of the original date."""

from __future__ import annotations

import re

from PySide6.QtCore import QDate, QLocale

from beatneat.application.why_builder import display_date
from beatneat.messages import display_locale, viewing_draft


def release_date(value: str) -> str:
    """Leave a year alone. Never invent a day for a release known only to its month."""
    original = display_date(value) or ""
    if not viewing_draft():
        return original
    match = re.fullmatch(r"(\d{4})-(\d{2})(?:-(\d{2}))?", value.strip())
    if not match:
        return original
    year, month, day = match.groups()
    date = QDate(int(year), int(month), int(day or "1"))
    if not date.isValid():
        return original
    locale = display_locale()
    formats = {
        QLocale.Language.German: ("MMMM yyyy", "d. MMMM yyyy"),
        QLocale.Language.French: ("MMMM yyyy", "d MMMM yyyy"),
        QLocale.Language.Spanish: ("MMMM 'de' yyyy", "d 'de' MMMM 'de' yyyy"),
    }
    choices = formats.get(locale.language())
    return locale.toString(date, choices[int(day is not None)]) if choices else original
