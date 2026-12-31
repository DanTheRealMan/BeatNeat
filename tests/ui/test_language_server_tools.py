"""The server tools display a draft, while service scopes and user data stay untouched."""

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from pytestqt.qtbot import QtBot
from scripts.message_catalog import waiting

from beatneat.db.engine import create_database, create_session_factory
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui import review_messages as words
from beatneat.ui.album_duplicates_tool import AlbumDuplicatesTool, split_preview
from beatneat.ui.jriver_playlists_tool import JRiverPlaylistsTool, _Place, _Plan
from beatneat.ui.kodi_album_cover_tool import KodiAlbumCoverTool, _Cover
from beatneat.ui.kodi_library_tool import KodiCachedPicturesTool, _CachedFile, _CachedScope
from beatneat.ui.kodi_playlist_tool import KodiPlaylistTool, _Playlist
from beatneat.ui.media_servers_tool import MediaServersTool, _RefreshPlan
from beatneat.ui.plex_artists_tool import PlexArtistsTool, merge_preview
from beatneat.ui.plex_nfo_dialog import PlexNfoDialog
from beatneat.ui.plex_playlist_repeats_tool import PlexPlaylistRepeatsTool
from beatneat.ui.plex_sync_form import PlexSyncForm
from beatneat.ui.plex_sync_rows import sync_review
from beatneat.ui.tool_model import Change
from beatneat.ui.tool_run import ApplyOutcome, PreviewOutcome, ToolRow, ToolRunPage
from beatneat.ui.write_confirmation import WriteConfirmationSpec


@pytest.mark.parametrize("language", ["de", "fr", "es", "pseudo"])
def test_device_names_stay_as_they_are_in_settings(qtbot: QtBot, language: str) -> None:
    """0.9.9: these tools are redesigned. test_v099a_tool_seams.py and
    test_v099h_media_servers.py read their texts and choices."""

    with using_catalog(load_catalog(language)):
        page = ToolRunPage(object)
        qtbot.addWidget(page)
        names = ("Playlist", "Repair playlists…", "Local {custom}")
        page.open_tool(KodiPlaylistTool(names), last_audit=None)
        combo = page._filter_widgets["device"]
        for index, name in enumerate(names):
            combo.setCurrentIndex(index)
            assert combo.currentText() == name == page.filter_value("device")


def test_sync_form_keeps_scope_and_saved_column_keys(qtbot: QtBot, tmp_path: Path) -> None:
    compared = []
    controller = SimpleNamespace(
        owns_tool_job=lambda _: False,
        clear_tool_preview=lambda _: None,
        setup_reason=lambda: "",
        connection_problem=lambda: "",
        sync_job=SimpleNamespace(
            can_pause=lambda: True, can_cancel=lambda: True, can_continue=lambda: False
        ),
        preview_tool_scope=lambda *args, **_options: compared.append(args),
    )
    factory = create_session_factory(create_database(tmp_path / "sync.sqlite3"))
    with using_catalog(load_catalog("es")):
        form = PlexSyncForm(controller, session_factory=factory)
        qtbot.addWidget(form)
        roots = (tmp_path / "Tracks",)
        form.set_scope(3, roots)
        note = form.scope_cards.cards["tracks"].note.text()
        assert "3" in note and "selected" not in form.steps.fact(0)
        assert form.scope_cards.value() == "tracks"
        form.compare_button.click()
        assert compared == [(form, False, ())]
        form.begin("preview")
        path = str(tmp_path / "Track.mp3")
        difference = {"source_path": path, "differences": {"title": ("Album", "{value}")}}
        form.show_comparison(sync_review({"preview": {"comparisons": [difference]}}))
        assert form.apply_button.isEnabled()
        assert form.table.layout_state._column_ids == (
            "Tick",
            "Track",
            "Field",
            "In your file",
            "In Plex now",
            "After sync",
        )
        # Tag values stay as they are in every language, whatever they look like.
        shown = [form.table.model().index(0, column).data() for column in (1, 3, 4, 5)]
        assert shown == ["Track.mp3", "Album", "{value}", "Album"]
        form.scope_cards.cards["folders"].button.click()
        assert not form.apply_button.isEnabled()
        assert form.scope_cards.value() == "folders"
        assert form.coverage.toolTip() == str(roots[0])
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
                    "artist": {"title": "Example Artist"},
                    "expected_track_count": 7,
                    "duplicates": [{"rating_key": "10"}],
                    "primary": {"rating_key": "9"},
                }
            ],
        },
    )
    write = {
        "operation_id": "entry",
        "change_count": 2,
        "mapped_change_count": 1,
        "mapped_servers": ["Emby"],
    }
    copies = {
        "status": "consolidate",
        "containers": [
            {"rating_key": "9", "role": "primary"},
            {"rating_key": "10", "role": "duplicate"},
        ],
    }
    refresh = SimpleNamespace(
        invoke=lambda *_: {
            "status": "ready",
            "operation_ids": [token],
            "items": [write],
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
    scope = _CachedScope(token, 1)
    entry = replace(
        row,
        payload=_Playlist("Playlist.m3u", plan=(name, token, 1)),
        change=Change("from.mp3", "to.mp3"),
    )
    place = _Place("replace", "from.mp3", "to.mp3", plan=_Plan(token, 1, 1))
    return (
        KodiPlaylistTool().preview(service, [entry]),
        JRiverPlaylistsTool().preview(
            service, [replace(row, payload=place)], query={"removals": "all"}
        ),
        KodiCachedPicturesTool().preview(
            service, [replace(row, payload=_CachedFile(scope, "cover.jpg"))]
        ),
        KodiAlbumCoverTool().preview(service, [replace(row, payload=_Cover.read(name, cover))]),
        MediaServersTool().preview(refresh, [replace(row, payload=write)]),
        PlexPlaylistRepeatsTool().preview(service, [row]),
        PlexArtistsTool().preview(service, [replace(row, payload={"kind": "title"})]),
        AlbumDuplicatesTool().preview(service, [replace(row, payload={"item": copies})]),
        merge_preview(
            {
                "confirmation_id": token,
                "groups": [{"primary": {"title": name}, "duplicates": [{"title": "Other"}]}],
            },
            ["entry"],
        ),
        split_preview(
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
    originals = list(_server_previews(tmp_path))
    with using_catalog(load_catalog(language)):
        drafts = list(_server_previews(tmp_path))
    # 0.9.9: a redesigned tool's new texts are English until the release's join adds the drafts.
    waits = language != "pseudo" and any(
        name.startswith(("tools.plex_artists.", "tools.album_duplicates.", "tools.plex_repeats."))
        for name in waiting()
    )
    redesigned = slice(5, None)
    if waits:
        del originals[redesigned], drafts[redesigned]
    # The question of Cached pictures is as new.
    if language != "pseudo" and any(
        name.startswith("tools.servers.kodi_pictures_") for name in waiting()
    ):
        del originals[2], drafts[2]
    for before, translated in zip(originals, drafts, strict=True):
        assert translated.context == before.context
        assert translated.count == before.count == 1
        if isinstance(before.context, dict) and "group_ids" in before.context:
            assert before.context["group_ids"] == ["entry"]
            assert before.spec is not None and translated.spec is not None
            for outcome, locale in ((before, "en"), (translated, language)):
                with using_catalog(load_catalog(locale)):
                    title = "Example Artist — Artist & {label}"
                    albums = words.TOOL_PLEXPLAN_ALBUMS(n=2)
                    kept = "Artist & {label} · " + words.ALBUM_DUPLICATES_NO_YEAR()
                    tracks = words.TOOL_PLEXPLAN_TRACKS(n=7)
                    assert outcome.lines == (f"{title} · {albums} → {kept} · {tracks}",)
                    assert outcome.spec.rows[0].tooltip == "9"
        else:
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
        if isinstance(before.context, _RefreshPlan):
            assert not spec.rows
            assert before.spec.steps == before.lines
            assert len(spec.steps) == len(before.context.targets)
            for (name, _, _), step in zip(before.context.targets, spec.steps, strict=True):
                assert step.startswith(f"{name} · ")
            continue
        assert spec.rows[0].field != before.spec.rows[0].field
    assert waits or "Artist & {label}" in {draft.spec.scope for draft in drafts if draft.spec}


def test_repair_blockers_and_undo_keep_existing_scope() -> None:
    playlist = _Playlist("Playlist.m3u", plan=("Kitchen", "saved", 2))
    row = ToolRow(
        "entry", ("Playlist.m3u", "1", "A → B"), "", payload=playlist, change=Change("A", "B")
    )
    tool = KodiPlaylistTool()
    outcome = ApplyOutcome("unmodified", "operation", count=2)
    adapters = (tool, JRiverPlaylistsTool(), PlexArtistsTool(), PlexPlaylistRepeatsTool())
    with using_catalog(load_catalog("pseudo")):
        blocker = tool.preview(object(), [row])
        undos = [adapter.undo_spec(outcome) for adapter in adapters]
    assert blocker.message != tool.preview(object(), [row]).message
    assert (blocker.spec, blocker.context, blocker.count) == (None, None, 0)
    for adapter, draft in zip(adapters, undos, strict=True):
        english = adapter.undo_spec(outcome)
        assert draft.scope == english.scope
        assert draft.title != english.title and draft.steps != english.steps


def test_plex_action_preview_inherits_the_display_language_only(qtbot: QtBot) -> None:
    planned = []
    reviewed = []

    def plan(*, folders: list[str], **_how: object) -> dict[str, object]:
        planned.append(folders)
        return {
            "confirmation_id": "scope",
            "paths": ["C:/Music/Custom/Track.mp3"],
            "folders": [
                {"album": "Artist & {custom}", "folder": "C:/Music/Custom", "track_count": 1}
            ],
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
        key = "split:c:/music/custom"
        split = {"kind": "splits", "folder": "C:/Music/Custom", "units": [{"track_count": 1}]}
        page._rows = (ToolRow(key, ("Custom",) * 5, "", payload=split),)
        page._fill_table()
        page._view.chips["show"].buttons["splits"].click()
        page.set_checked([key])
        page.apply_checked()
        qtbot.waitUntil(lambda: not page.busy)
        assert planned == [["C:/Music/Custom"]]
        assert len(reviewed) == 1
        assert reviewed[0].title != "File 1 track under Various Artists"
        assert "Various Artists" in reviewed[0].title
        assert reviewed[0].rows[0].after == "Various Artists"


@pytest.mark.parametrize("language", ["pseudo"])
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
        # The saved record stays in English, and says what the check left open.
        left = "1 entry points to a file that moved \u00b7 1 can't be put right here"
        assert saved == [("kodi_playlists", 1, left)]
        assert page.headline_label.text() != saved[0][2]
        original = page.checked_rows()[0]
        # A path, an entry and the service's own reason are data: they stay as they are.
        assert original.cells[:2] == (name, "1") and "Line" in original.cells[2]
        why = tool.why(original)
        assert why.path == name and why.changes[0][1] == Change("Line", "Album")
        assert why.text != words.KODI_WHY_ENTRY.text
        reason = "Inventory history proves one current location."
        assert tool.why(page.rows[1]).text == reason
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
    query = {"scope": "one", "scope_value": "f" * 32}
    tool = MediaServersTool()
    english = tool.audit(service, lambda *_: None, lambda: False, query=query)
    with using_catalog(load_catalog("pseudo")):
        draft = tool.audit(service, lambda *_: None, lambda: False, query=query)
        why = tool.why(draft.rows[0])
        assert draft.rows[0].cells[0] != english.rows[0].cells[0]
        assert draft.rows[0].cells[-1] == english.rows[0].cells[-1] == "Playlist"
        ((server, answer),) = why.facts
        assert server == "Playlist" and "Accepted the refresh request" not in answer
        assert why.technical[0][1] == draft.rows[0].key
    # The saved record of the check stays in English, whatever the reader's language.
    assert draft.headline == english.headline == "1 write can be sent"


@pytest.mark.parametrize("language", ["en", "de", "fr", "es", "pseudo"])
def test_secondary_action_progress_names_the_library_being_updated(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch, language: str
) -> None:
    # Inspect the status passed to the worker boundary without ever starting a write.
    started = []
    with using_catalog(load_catalog(language)):
        page = ToolRunPage(object, confirm=lambda *_: True)
        qtbot.addWidget(page)
        page.open_tool(PlexPlaylistRepeatsTool(), last_audit=None)
        action = next(
            item for item in page.more_menu.actions() if item.property("toolActionKey") == "verify"
        )
        plan = PreviewOutcome(
            WriteConfirmationSpec("Check", "", (), (), kind="change"), 1, "", "example"
        )
        monkeypatch.setattr(
            page, "_start", lambda phase, text, _work, *, unit: started.append((phase, text, unit))
        )
        page._write_action("verify", plan)
        assert len(started) == 1 and started[0][0] == "action_apply"
        assert started[0][2] == ""
        assert action.text()
        if language != "pseudo":
            assert "Plex" in started[0][1]
        assert "writing…" not in started[0][1]
        if language == "en":
            assert started[0][1] == "Updating Plex…"
        else:
            assert started[0][1] != "Updating Plex…"
