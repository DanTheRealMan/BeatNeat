"""The Tools check-up is rendered at the desktop, independently of recorded audit text."""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from beatneat.application.library_checkup import CheckupRunOverview
from beatneat.application.tool_states import ToolState, states_document
from beatneat.db.ui_state_repository import ToolAuditRecord
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.tools_checkup import LibraryCheckup
from beatneat.ui.tools_list import make_badge, row_facts


@pytest.mark.parametrize("language", ["en", "de", "fr", "es", "pseudo"])
def test_checkup_is_in_the_viewers_language(qtbot: Any, language: str) -> None:
    now = datetime.now(UTC) - timedelta(days=15)
    audit = ToolAuditRecord(now, 3, "Keep {literal} <Artist> & Album")
    source = {
        "artist_names": ToolState("ready", "3 to fix", audit=audit),
        "cover_only": ToolState("not_started", "Never run", missing_covers=1, unknown_covers=4),
    }
    english = states_document(source)
    opened = []
    with using_catalog(load_catalog(language)):
        page = LibraryCheckup(lambda: None, opened.append)
        qtbot.addWidget(page)
        page.show_results(source, plex_enabled=False)
        card = page._cards["artist_names"]
        assert card.accessibleDescription() == audit.summary
        card.button.click()
        assert opened == ["artist_names"]
        assert ("Review " in card.button.text()) is (language == "en")
        assert ("weeks ago" in card.accessibleName()) is (language == "en")
        # The texts of 0.9.9, in the languages that always have them.
        for original, shown in (
            ("artists spelled", card.what.text()),
            ("has no cover", page._missing.text),
        ):
            assert language not in {"en", "pseudo"} or (original in shown) is (language == "en")
        assert ("Saved results" in page._status.text()) is (language == "en")
        page.show_results(
            source, plex_enabled=False, overview=CheckupRunOverview(11, 3, now, 14, 2)
        )
        assert "11" in page._status.text() and "2" in page._changed.text
        for key, text in (("artist_names", "3 to fix"), ("cover_only", "Select tracks first")):
            facts = row_facts(key, source[key])
            assert facts.badge is not None
            badge = make_badge(facts.badge)
            qtbot.addWidget(badge)
            assert language not in {"en", "pseudo"} or (text in badge.text()) is (language == "en")
            assert badge.text() == badge.accessibleName()
        assert states_document(source) == english
