"""0.8.58: the documentation names the AcoustID keys' Settings group as the app does.

Example: the providers guide pointed to "Settings > Identification and sources", a group
the app does not have. The app's group is "Identification and research", with the keys under
"Online sources".
"""

from __future__ import annotations

import re
from pathlib import Path

from beatneat.providers.credential_health import ACOUSTID_USER_KEY_SETTINGS, SETTINGS_PATHS
from beatneat.ui.settings_layout import GROUPS_BY_KEY, placement

ROOT = Path(__file__).resolve().parents[2]
GUIDE = ROOT / "docs" / "user-guide" / "providers-and-accounts.md"


def _words(path: Path) -> str:
    return re.sub(r"\s+", " ", path.read_text(encoding="utf-8"))


def test_no_document_names_the_identification_and_sources_group() -> None:
    documents = [*ROOT.glob("*.md"), *(ROOT / "docs").rglob("*.md")]
    assert documents
    # The changelog and its archive pages (docs/changelog/) are history: the old name stays there.
    named = sorted(
        str(path.relative_to(ROOT))
        for path in documents
        if path.name != "CHANGELOG.md"
        and path.parent != ROOT / "docs" / "changelog"
        and "Identification and sources" in _words(path)
    )
    assert named == []


def test_the_providers_guide_names_the_group_and_section_of_the_keys() -> None:
    group = GROUPS_BY_KEY["identification"]
    assert group.label == "Identification and research"
    for field in ("acoustid_credential_ref", "discogs_credential_ref"):
        found = placement(field)
        assert (found.group, found.section) == ("identification", "sources"), field
    online = f"Settings > {group.label} > {group.section('sources').label}"
    assert online == "Settings > Identification and research > Online sources"

    words = _words(GUIDE)
    assert "Identification & sources" not in words
    assert f"**{online}** to store the application API key" in words
    assert online in ACOUSTID_USER_KEY_SETTINGS
    assert all(online in SETTINGS_PATHS[provider] for provider in ("acoustid", "discogs"))
