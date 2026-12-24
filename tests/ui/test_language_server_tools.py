"""The server tools display a draft, while service scopes and user data stay untouched."""

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QComboBox
from pytestqt.qtbot import QtBot

from beatneat.db.engine import create_database, create_session_factory
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.jriver_playlists_tool import JRiverPlaylistsTool
from beatneat.ui.kodi_album_cover_tool import KodiAlbumCoverTool, _Cover
from beatneat.ui.kodi_library_tool import KodiLibraryTool
from beatneat.ui.kodi_playlist_tool import KodiPlaylistTool
from beatneat.ui.media_servers_tool import MediaServersTool
from beatneat.ui.plex_nfo_dialog import PlexNfoDialog
from beatneat.ui.plex_playlist_repeats_tool import PlexPlaylistRepeatsTool
from beatneat.ui.plex_sidecars_tool import PlexSidecarsTool
from beatneat.ui.plex_sync_form import PlexSyncForm
from beatneat.ui.tool_adapters_plex import (
    AlbumDuplicatesTool,
    PlexArtistsTool,
    merge_preview,
    va_repair_preview,
)
from beatneat.ui.tool_run import ApplyOutcome, PreviewOutcome, ToolRow, ToolRunPage


@pytest.mark.parametrize("language", ["de", "fr", "es", "pseudo"])
def test_server_tool_controls_keep_filter_data_and_command_keys(
    qtbot: QtBot, tmp_path: Path, language: str
) -> None:
    with using_catalog(load_catalog(language)):
        page = ToolRunPage(object)
        qtbot.addWidget(page)
        tools = (
            PlexArtistsTool(),
            AlbumDuplicatesTool(),
            PlexPlaylistRepeatsTool(),
            PlexSidecarsTool(tmp_path / "Example.mp3", lambda: None),
            KodiPlaylistTool(),
            KodiLibraryTool(),
            KodiAlbumCoverTool(),
            JRiverPlaylistsTool(),
            MediaServersTool(),
        )
        for tool in tools:
            page.open_tool(tool, last_audit=None)
            assert page.description_label.text() != tool.description
            assert page.table.horizontalHeaderItem(len(tool.columns) + 1).text() != tool.why_column
            for column, name in enumerate(tool.columns, 1):
                if name not in {"Album", "Kodi", "Plex", "Artist", "Albums", "Tracks"}:
                    assert page.table.horizontalHeaderItem(column).text() != name
            for spec in getattr(tool, "filters", ()):
                control = page._filter_widgets[spec.key]
                assert control.accessibleName() != spec.label
                if isinstance(control, QComboBox):
                    for index, (label, value) in enumerate(spec.choices):
                        control.setCurrentIndex(index)
                        assert page.filter_value(spec.key) == value
                        if label != "Album":
                            assert control.currentText() != label
            for spec in getattr(tool, "options", ()):
                box = page.option_checkbox(spec.key)
                assert box.text() != spec.label
                assert page.option(spec.key) == spec.default
            assert page.apply_button.text() != getattr(tool, "apply_text", None)
            assert page.undo_button.text() != getattr(tool, "undo_text", None)
            assert page.full_tool_button.text() != getattr(tool, "full_tool_label", None)
            commands = [a for a in page.more_menu.actions() if not a.isSeparator()]
            for action, spec in zip(commands, getattr(tool, "actions", ()), strict=True):
                assert action.text() != spec.label
                assert action.property("toolActionKey") == spec.key
        names = ("Playlist", "Repair playlists…", "Local {custom}")
        page.open_tool(KodiPlaylistTool(names), last_audit=None)
        combo = page._filter_widgets["device"]
        assert page.full_tool_button.text() != "Open Activity"
        for index, name in enumerate(names):
            combo.setCurrentIndex(index)
            assert combo.currentText() == name == page.filter_value("device")


def test_sync_form_keeps_scope_and_saved_column_keys(qtbot: QtBot, tmp_path: Path) -> None:
    compared = []
    controller = SimpleNamespace(
        owns_tool_job=lambda _: False,
        clear_tool_preview=lambda _: None,
        preview_tool_scope=lambda *args, **_options: compared.append(args),
    )
    factory = create_session_factory(create_database(tmp_path / "sync.sqlite3"))
    with using_catalog(load_catalog("es")):
        form = PlexSyncForm(controller, session_factory=factory)
        qtbot.addWidget(form)
        roots = (tmp_path / "Tracks",)
        form.set_scope(3, roots)
        assert "3" in form.scope_note.text() and "selected" not in form.scope_note.text()
        assert form.scope.currentText() != "Selected Library tracks"
        assert form.scope.currentData() == "tracks"
        form.compare_button.click()
        assert compared == [(form, False, roots)]
        form.begin("preview")
        assert "Comparing" not in form.status.text()
        original = (("Track.mp3", "Known field", "Album", "{value}"),)
        form.show_comparison(original, 3, 0)
        assert "compared" not in form.status.text()
        assert form.apply_button.isEnabled()
        assert form._layout_state._column_ids == ("File", "Field", "File value", "Plex value")
        assert form.table.model().horizontalHeaderItem(0).text() == "Archivo"
        assert tuple(form.table.model().item(0, i).text() for i in range(4)) == original[0]
        form.scope.setCurrentIndex(1)
        assert not form.apply_button.isEnabled()
        assert form.scope.currentData() == "folders"
        assert form.scope_note.toolTip() == str(roots[0])
        form.compare_button.click()
        assert compared[-1] == (form, True, roots)


def test_nfo_kind_and_replace_controls_clear_the_pending_write(
    qtbot: QtBot, tmp_path: Path
) -> None:
    with using_catalog(load_catalog("fr")):
        dialog = PlexNfoDialog(object, tmp_path / "Artist.mp3")
        qtbot.addWidget(dialog)
        assert dialog.windowTitle() != "Plex music sidecars"
        assert dialog.kind.currentData() == "album"
        assert dialog.kind.accessibleName() != "Sidecar type"
        dialog.kind.setCurrentIndex(1)
        assert dialog.kind.currentText() == "Artiste" and dialog.kind.currentData() == "artist"
        dialog.replace_checkbox.click()
        assert not dialog.write_button.isEnabled()
        assert "Preview" not in dialog.status.text()


def _server_previews(tmp_path: Path) -> tuple[PreviewOutcome, ...]:
    name = "Artist & {label}"
    token = "receipt-{key}"
    row = ToolRow("entry", (name, "1", "from.mp3", "to.mp3"), "", payload=token)
    cover = {
        "path": str(tmp_path / "Original.mp3"),
        "album": name,
        "target": str(tmp_path / "cover.jpg"),
        "state": "new",
        "size_bytes": 1200,
        "existing_size_bytes": None,
        "confirmation_id": token,
    }
    change = {"status": "ready", "request_count": 1, "mapped_change_count": 1}
    playlist = [
        {
            "title": name,
            "artist": "Artist",
            "playlist_item_id": str(i),
            "rating_key": "example",
            "position": i,
        }
        for i in (1, 2)
    ]
    replies = {
        "media_servers.kodi.album_covers.preview": cover,
        "plex.playlists.repeats.preview": {
            "playlist": {"title": name},
            "remove_count": 1,
            "plan_id": token,
            "before": playlist,
            "after": playlist[:1],
            "removal_available": True,
            "decisions": [{"kept": playlist[0], "removed": playlist[1:]}],
        },
        "plex.nfo.preview": {
            "path": str(tmp_path / "album.nfo"),
            "action": "replace",
            "xml": "<album><title>Artist &amp; {label}</title></album>",
            "confirmation_id": token,
            "existing": {"identity": {"size_bytes": 1200, "sha256_hex": "d" * 64}},
        },
    }
    service = SimpleNamespace(
        invoke=lambda operation, _: replies[operation],
        derived_writes_allowed=lambda: True,
        preview_plex_artist_repair=lambda _: {
            "items": [{"rating_key": "1", "title": name}],
            "confirmation_id": token,
        },
        preview_plex_album_consolidation=lambda _: {
            "confirmation_id": token,
            "duplicate_count": 1,
            "groups": [
                {
                    "title": name,
                    "group_id": "entry",
                    "duplicates": [{}],
                    "primary": {"rating_key": "9"},
                }
            ],
        },
    )
    refresh = SimpleNamespace(
        invoke=lambda *_: {
            "operation_ids": [token],
            "targets": {
                "JRiver": change,
                "Kodi ({name})": change,
                "Navidrome": change,
                "Lidarr": change,
                "Emby": change,
            },
            "change_count": 2,
            "mapped_change_count": 1,
            "folder_count": 1,
            "left_out": 1,
        }
    )
    kodi = KodiLibraryTool()
    clean = kodi.audit(
        SimpleNamespace(
            invoke=lambda *_: {
                "status": "ready",
                "device": name,
                "confirmation_id": token,
                "count": 1,
                "lines": [{"songid": 42, "file": "Track.mp3", "history": {"plays": 3}}],
            }
        ),
        lambda *_: None,
        lambda: False,
    )
    return (
        KodiPlaylistTool().preview(service, [replace(row, payload=(name, token, 1))]),
        JRiverPlaylistsTool().preview(service, [row], query={"removals": "all"}),
        kodi.preview(service, clean.rows, query={"action": "clean"}),
        KodiLibraryTool().preview(service, [row], query={"action": "covers"}),
        KodiAlbumCoverTool().preview(service, [replace(row, payload=_Cover.read(name, cover))]),
        MediaServersTool().preview(refresh, [row]),
        PlexSidecarsTool(tmp_path / "Track.mp3", lambda: None).preview(service, [row]),
        PlexPlaylistRepeatsTool().preview(service, [row]),
        PlexArtistsTool().preview(service, [replace(row, payload={"repairable": True})]),
        AlbumDuplicatesTool().preview(service, [row]),
        merge_preview(
            {
                "confirmation_id": token,
                "groups": [{"primary": {"title": name}, "duplicates": [{"title": "Other"}]}],
            },
            ["entry"],
        ),
        va_repair_preview(
            {
                "confirmation_id": token,
                "paths": ["Track.mp3"],
                "folders": [{"album": name}],
                "batch_count": 1,
            }
        ),
    )


@pytest.mark.parametrize("language", ["de", "fr", "es", "pseudo"])
def test_preview_language_preserves_targets_authority_and_evidence(
    tmp_path: Path, language: str
) -> None:
    originals = _server_previews(tmp_path)
    with using_catalog(load_catalog(language)):
        drafts = _server_previews(tmp_path)
    for before, translated in zip(originals, drafts, strict=True):
        assert translated.context == before.context
        assert translated.count == before.count == 1
        assert translated.lines == before.lines
        assert translated.message != before.message
        if before.spec is None:
            assert translated.spec is None
            continue
        spec = translated.spec
        assert spec is not None
        assert spec.kind == before.spec.kind
        assert spec.scope == before.spec.scope
        assert spec.title != before.spec.title
        assert spec.summary != before.spec.summary
        assert spec.steps != before.spec.steps
        assert len(spec.rows) == len(before.spec.rows)
        assert spec.rows[0].field != before.spec.rows[0].field
    assert drafts[6].spec.extra_details == originals[6].spec.extra_details
    assert drafts[6].spec.rows[0].after == "Artist & {label}"
    assert "d" * 64 in drafts[6].spec.summary
    assert drafts[7].spec.scope == "Artist & {label}"


def test_repair_blockers_and_undo_keep_existing_scope() -> None:
    row = ToolRow("entry", ("Playlist", "1", "A", "B"), "", payload=("Kitchen", "saved", 2))
    tool = KodiPlaylistTool()
    outcome = ApplyOutcome("unmodified", "operation", count=2)
    adapters = (tool, JRiverPlaylistsTool(), PlexArtistsTool(), PlexPlaylistRepeatsTool())
    with using_catalog(load_catalog("de")):
        blocker = tool.preview(object(), [row])
        undos = [adapter.undo_spec(outcome) for adapter in adapters]
    assert blocker.message != tool.preview(object(), [row]).message
    assert (blocker.spec, blocker.context, blocker.count) == (None, None, 0)
    for adapter, draft in zip(adapters, undos, strict=True):
        english = adapter.undo_spec(outcome)
        assert draft.scope == english.scope
        assert draft.title != english.title and draft.steps != english.steps


def test_plex_action_preview_inherits_the_display_language_only(qtbot: QtBot) -> None:
    limits = []
    reviewed = []

    def plan(*, limit: int) -> dict[str, object]:
        limits.append(limit)
        return {
            "confirmation_id": "scope",
            "paths": ["Custom.mp3"],
            "folders": [{"album": "Artist & {custom}"}],
            "batch_count": 1,
        }

    def decline(_owner, spec):
        reviewed.append(spec)
        return False

    with using_catalog(load_catalog("fr")):
        service = SimpleNamespace(preview_plex_various_artists_splits_repair=plan)
        page = ToolRunPage(lambda: service, confirm=decline)
        qtbot.addWidget(page)
        page.open_tool(AlbumDuplicatesTool(), last_audit=None)
        page.run_action("va_pilot")
        qtbot.waitUntil(lambda: not page.busy)
        assert limits == [50]
        assert len(reviewed) == 1
        assert reviewed[0].title != "File 1 track under Various Artists"
        assert "Various Artists" in reviewed[0].title
        assert reviewed[0].rows[0].after == "Various Artists"


@pytest.mark.parametrize("language", ["de", "fr", "es", "pseudo"])
def test_displayed_audit_copy_never_replaces_the_checked_data_or_badge(
    qtbot: QtBot, language: str
) -> None:
    name = "Playlist"
    service = SimpleNamespace(
        invoke=lambda *_: {
            "device": name,
            "confirmation_id": "e" * 64,
            "playlists": [
                {"path": name, "entries": [{"line": 1, "before": "Line", "after": "Album"}]}
            ],
            "playlist_problems": [
                {"path": "Custom", "reason": "Inventory history proves one current location."}
            ],
        }
    )
    tool = KodiPlaylistTool((name,))
    page = ToolRunPage(lambda: service)
    qtbot.addWidget(page)
    saved = []
    page.audited.connect(lambda *args: saved.append(args))
    with using_catalog(load_catalog(language)):
        page.open_tool(tool, last_audit=None)
        page._filter_widgets["device"].setCurrentIndex(0)
        page.audit()
        qtbot.waitUntil(lambda: not page.busy)
        assert saved == [("kodi_playlists", 1, "1 proposed replacement")]
        assert page.headline_label.text() != saved[0][2]
        original = page.checked_rows()[0]
        assert original.cells == (name, "1", "Line", "Album")
        assert original.why == "Inventory history proves one current location."
        assert page.table.item(0, 5).text() != original.why
        assert page.table.item(1, 5).text() == original.why
        page.table.selectRow(0)
        assert original.why not in page.details.toPlainText()
        assert "Playlist" in page.details.toPlainText()
        assert "1" in page.details.toPlainText()
        assert page.checked_rows()[0] == original
        assert tool.preview(service, [original]).context.device == name


def test_plex_review_details_keep_artist_names_and_service_notes() -> None:
    from beatneat.ui.plex_details import album_group_details_text, item_details_text

    artist = {
        "class": "title_differs",
        "title": "Another act's tracks",
        "rating_key": "991",
        "class_message": "Custom {note}",
        "plan": {
            "repairable": True,
            "steps": [{"kind": "retitle", "title": "Title differs", "lock": True}],
        },
    }
    album = {
        "title": "A & B",
        "group_id": "Folder {name}",
        "causes": ["year_differs", "custom_code"],
        "keep_separate_reasons": ["edition_conflict", "unknown_reason"],
    }
    with using_catalog(load_catalog("fr")):
        details = item_details_text(artist)
        assert "Agent match" not in details and "Tracks:" not in details
        assert "Another act's tracks" in details and "Title differs" in details
        assert "Custom {note}" in details and "991" in details
        group = album_group_details_text(album)
        assert "Keep separate" not in group and "Year differs" not in group
        for data in ("A & B", "Folder {name}", "custom_code", "unknown_reason"):
            assert data in group


def test_receipt_reply_does_not_relabel_an_owner_title_or_provider_name() -> None:
    reply = {"at": "2026-01-02T12:04:00+00:00", "status": "accepted"}
    result = {
        "status": "ready",
        "targets": {"Playlist": {"last_reply": reply}},
        "items": [
            {
                "operation_id": "f" * 32,
                "change_count": 2,
                "mapped_change_count": 1,
                "folder_count": 1,
                "mapped_servers": ["Playlist"],
            }
        ],
    }
    service = SimpleNamespace(invoke=lambda *_: result)
    original = MediaServersTool().audit(
        service, lambda *_: None, lambda: False, query={"scope": "one", "scope_value": "f" * 32}
    )
    row = original.rows[0]
    with using_catalog(load_catalog("es")):
        cells, why, _ = row.text_for_display()
        assert cells[0] != row.cells[0]
        assert cells[-1] == row.cells[-1] == "Playlist"
        assert "Accepted the refresh request" in row.why
        assert "Accepted the refresh request" not in why
        assert row.key in why and "Playlist" in why
        assert original.display_summary is not None
        assert original.display_summary()[0] != original.headline


@pytest.mark.parametrize("language", ["en", "de", "fr", "es", "pseudo"])
def test_secondary_action_progress_names_the_library_being_updated(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch, language: str
) -> None:
    # Inspect the status passed to the worker boundary without ever starting a write.
    started = []
    with using_catalog(load_catalog(language)):
        page = ToolRunPage(object, confirm=lambda *_: True)
        qtbot.addWidget(page)
        tool = AlbumDuplicatesTool()
        page.open_tool(tool, last_audit=None)
        action = next(
            item
            for item in page.more_menu.actions()
            if item.property("toolActionKey") == "va_pilot"
        )
        plan = va_repair_preview(
            {"confirmation_id": "example", "paths": ["Test.mp3"], "batch_count": 1}
        )
        monkeypatch.setattr(
            page, "_start", lambda phase, text, _work: started.append((phase, text))
        )
        page._write_action("va_pilot", plan)
        assert len(started) == 1 and started[0][0] == "action_apply"
        assert action.text()
        if language != "pseudo":
            assert "Plex" in started[0][1]
        assert "writing…" not in started[0][1]
        if language == "en":
            assert started[0][1] == "Updating Plex…"
        else:
            assert started[0][1] != "Updating Plex…"
