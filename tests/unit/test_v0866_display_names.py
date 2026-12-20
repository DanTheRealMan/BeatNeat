"""Refresh evidence and path labels without changing retained facts or generated docs."""

from datetime import UTC, datetime
from pathlib import Path

import pytest

from beatneat.domain.identification import EvidenceItem


@pytest.mark.parametrize("suffix", ["rules", "audio", "transaction history", "user comment"])
def test_retained_source_is_translated_only_for_display(suffix: str) -> None:
    from beatneat.ui.rule_names import display_evidence

    original = f"MP3 Cleaner {suffix}"
    item = EvidenceItem(original, "fact", True, 0.5, original, None, datetime.now(UTC))
    display = display_evidence(item)
    expected = original if suffix == "user comment" else f"BeatNeat {suffix}"
    assert display.source == expected
    assert display.summary == item.summary == item.source == original


@pytest.mark.parametrize("family", ["MP3 Cleaner", "BeatNeat"])
def test_default_token_paths_come_from_the_admitted_library(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, family: str
) -> None:
    from beatneat import platform_paths
    from beatneat.automation import access
    from beatneat.automation.access import PLAYBACK_TOKEN_FILE_NAME, TOKEN_FILE_NAME
    from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD

    folder = tmp_path / family / "v0"
    paths = platform_paths.AppPaths(folder, folder, folder, folder / "inventory.sqlite3")
    monkeypatch.setattr(platform_paths, "_ADMITTED_PATHS", paths)
    monkeypatch.setattr(
        access, "default_token_directory", lambda: platform_paths.platform_data_dir().parent
    )
    for name, filename in (
        ("automation_token_file", TOKEN_FILE_NAME),
        ("automation_playback_token_file", PLAYBACK_TOKEN_FILE_NAME),
    ):
        reference = SETTINGS_BY_FIELD[name]
        assert reference.display_default == str(folder.parent / filename)
        assert str(tmp_path) not in reference.default
    assert not folder.parent.exists()
