"""Database-only warnings and full Kodi scope follow the reader's language."""

from types import SimpleNamespace

import pytest
from scripts.message_catalog import waiting

from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.jriver_playlists_tool import JRiverPlaylistsTool
from beatneat.ui.kodi_library_tool import KodiLibraryTool
from beatneat.ui.tool_catalog import ADAPTERS
from beatneat.ui.tool_run import ApplyOutcome
from beatneat.ui.tool_run_labels import adapter_text


@pytest.mark.parametrize("language", ["de", "fr", "es", "pseudo"])
def test_database_progress_and_approval_heading(language: str) -> None:
    tool = ADAPTERS["rolled_back_approvals"]
    with using_catalog(load_catalog(language)):
        spec = tool.undo_spec(ApplyOutcome("Done", "receipt", 1))
        assert spec.kind == "change" and spec.eyebrow != "Changes BeatNeat's library"
        for adapter in (
            tool,
            JRiverPlaylistsTool(),
            ADAPTERS["plex_artists"],
            ADAPTERS["album_duplicates"],
            ADAPTERS["plex_playlist_repeats"],
        ):
            # 0.9.9: a redesigned tool's new texts are English until the release's join.
            if language != "pseudo" and any(f"tools.{adapter.key}." in name for name in waiting()):
                continue
            assert adapter_text(adapter, adapter.apply_progress) != adapter.apply_progress
            if progress := getattr(adapter, "undo_progress", ""):
                assert adapter_text(adapter, progress) != progress


@pytest.mark.parametrize("language", ["pseudo", "de", "fr", "es"])
def test_clean_translates_scope_and_history_but_keeps_device_and_authority(language: str) -> None:
    device = "Den & {n}"
    result = {
        "status": "ready",
        "count": 1,
        "more": 0,
        "device": device,
        "lines": [{"songid": 12, "file": "{never}.mp3", "history": {"rating": 6, "plays": 7}}],
        "confirmation_id": "scope-42",
    }
    service = SimpleNamespace(invoke=lambda *_, **__: result)
    tool = KodiLibraryTool()
    found = tool.audit(service, lambda *_: None, lambda: False, query={"device": device})
    english = tool.preview(service, found.rows)
    with using_catalog(load_catalog(language)):
        draft = tool.preview(service, found.rows)
    assert draft.context == english.context
    assert draft.context.confirmation == "scope-42"
    assert draft.spec is not None and english.spec is not None
    assert draft.count == 1 and draft.spec.kind == "remove"
    assert draft.spec.scope == device and device in draft.spec.summary
    assert draft.spec.rows[0].track == "{never}.mp3"
    # The check's own words are in the reader's language already.
    assert draft.spec.rows[0].before == found.rows[0].cells[2] == "7 plays · 3 stars"
    assert draft.spec.rows[0].after != english.spec.rows[0].after
    for field in (
        "title",
        "summary",
        "eyebrow",
        "reversibility",
        "unchanged",
        "steps",
        "required_acknowledgement",
    ):
        assert getattr(draft.spec, field) != getattr(english.spec, field)
    assert draft.message != english.message
