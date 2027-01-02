"""Every shared tool declares its effect, including those opened outside the registry."""

from __future__ import annotations

import contextlib
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from PySide6.QtCore import Qt
from tests.ui.legacy_duplicate_tool import DuplicateCopiesTool

from beatneat.ui.jriver_playlists_tool import JRiverPlaylistsTool
from beatneat.ui.kodi_album_cover_tool import KodiAlbumCoverTool
from beatneat.ui.kodi_library_tool import KodiCachedPicturesTool, KodiLibraryTool, _CleanScope
from beatneat.ui.kodi_playlist_tool import KodiPlaylistTool
from beatneat.ui.media_servers_tool import MediaServersTool
from beatneat.ui.repair_files_tool import RepairFilesTool
from beatneat.ui.tool_catalog import ADAPTERS, TOOL_ALIASES, TOOLS_BY_KEY
from beatneat.ui.tool_header import OUTSIDE
from beatneat.ui.tool_page_view import on_new_page
from beatneat.ui.tool_run import STEP_APPLY, ToolRunPage
from beatneat.ui.write_cover_page import WriteCoverTool

# The remaining catalog entries have dedicated pages, dialogs or embedded forms.
_SEPARATE = {
    "plex_sync",
    "playlists",
    "plex_sidecars",
    "genres",
    "research",
    "musicbrainz_recheck",
    "cover_facts",
    "look_alikes",
    "integrity",
    "changed_files",
    "decode_verify",
    "sound_workshop",
    "split_album",
    "audio_leveling",
    "audio_trim",
    "tempo_key",
    "mood",
    "lossless",
}
ADAPTER_TYPES: dict[str, Any] = {
    **{key: type(adapter) for key, adapter in ADAPTERS.items()},
    **{
        cls.key: cls
        for cls in (
            MediaServersTool,
            KodiLibraryTool,
            KodiAlbumCoverTool,
            KodiPlaylistTool,
            JRiverPlaylistsTool,
            WriteCoverTool,
            RepairFilesTool,
            DuplicateCopiesTool,
        )
    },
}
FILES = {
    "artist_names",
    "release_ids",
    "credits",
    "comment_frames",
    "content_mismatch",
    "backup_compare",
    "folder_art",
    "cover_only",
    "repair_files",
    "kodi_album_covers",
    "kodi_playlists",
}
LIBRARIES = {"rolled_back_approvals", "plex_artists", "album_duplicates"}


def test_every_apply_and_more_action_has_the_right_file_warning() -> None:
    # 0.9.9: a key in TOOL_ALIASES is a task of another tool now, with an adapter of its own.
    own = ADAPTER_TYPES.keys() - {"duplicate_copies"} - TOOL_ALIASES.keys()
    assert set(TOOLS_BY_KEY) - _SEPARATE == own
    assert {
        key: getattr(cls, "apply_kind", "write") if getattr(cls, "writes", True) else "report"
        for key, cls in ADAPTER_TYPES.items()
    } == {
        **dict.fromkeys(FILES, "write"),
        **dict.fromkeys(LIBRARIES, "change"),
        **dict.fromkeys(("media_servers", "kodi_library", "jriver_playlists"), "read"),
        "missing_albums": "report",
        "duplicate_copies": "remove",
    }
    assert {
        (key, action.key): action.writes
        for key, cls in ADAPTER_TYPES.items()
        for action in getattr(cls, "actions", ())
        if action.writes
    } == {
        ("kodi_album_covers", "scan"): "change",
        ("backup_compare", "undo_latest"): "remove",
        ("folder_art", "quarantine"): "remove",
        ("folder_art", "quarantine_listed"): "remove",
        ("folder_art", "plex_posters"): "change",
        ("folder_art", "plex_posters_listed"): "change",
        ("duplicate_copies", "repair_playlists"): "change",
        # 0.9.8: looking up names in your alphabet saves MusicBrainz answers, no file changes.
        ("artist_names", "alphabet_lookup"): "change",
        ("artist_names", "remove_choice"): "change",
    }


def test_switching_tools_resets_apply_undo_step_and_more_warnings(qtbot: Any) -> None:
    page = ToolRunPage(object)
    qtbot.addWidget(page)
    for key in ["artist_names", *sorted(LIBRARIES), "folder_art", "jriver_playlists", "credits"]:
        # These two are no row of Tools any more: another tool took them in.
        adapter = ADAPTERS.get(key) or ADAPTER_TYPES[key]()
        page.open_tool(adapter, last_audit=None)
        for button in (page.apply_button, page.undo_button):
            # 0.9.9: a redesigned tool that changes Plex or another media server has amber buttons
            # too. One that changes only BeatNeat's own records does not.
            amber = key in FILES or (
                on_new_page(adapter) and not OUTSIDE.isdisjoint(adapter.touches)
            )
            style = "write" if amber else "primary"
            assert button.property("kind") == style, key
            assert bool(button.property("writeAction")) == (style == "write"), key
        assert ("Changes files" in page.steps.labels[STEP_APPLY].accessibleName()) == (key in FILES)
        if key not in FILES:
            assert page.footnote.isHidden() or "verified backups" not in page.footnote.text()
        for action in page.more_menu.actions():
            warning = action.property("writeAction")
            if action.property("toolActionKey") in {"quarantine", "quarantine_listed"}:
                assert warning == "remove"
            else:
                assert not warning


# The service calls made through Apply, More and Undo, including grouped edits.
ROUTES: dict[str, dict[str, Any]] = {
    "artist_names": {
        "apply": ("library.artist_names.unify.execute",),
        "more": {
            # Reversible BeatNeat spelling preference. No media or outside library changes.
            "remove_choice": (
                "library.artist_names.overrides.list",
                "library.artist_names.overrides.list",
                "library.artist_names.overrides.remove",
            ),
            "choices": ("library.artist_names.overrides.list",),
            "journal": ("library.artist_names.journal",),
            # 0.9.8: saves MusicBrainz answers for names in your alphabet. No media changes.
            "alphabet_lookup": ("library.artist_names.alphabet_lookup.run",),
        },
        "choose": ("library.artist_names.overrides.set",),  # Row choice, outside More.
        "undo": ("library.artist_names.unify.undo",),
    },
    "release_ids": {
        "apply": ("library.release_ids.repair.execute",),
        "more": {},
        "undo": ("library.release_ids.repair.undo",),
    },
    "credits": {
        "apply": ("library.credits.repair.execute",),
        "more": {},
        "undo": ("library.credits.repair.undo",),
    },
    "comment_frames": {
        "apply": ("library.comment_frames.repair.execute",),
        "more": {},
        "undo": ("library.comment_frames.repair.undo",),
    },
    "content_mismatch": {
        "apply": ("library.content_mismatch.rename.execute",),
        "more": {},
        "undo": ("library.content_mismatch.rename.undo",),
    },
    "backup_compare": {
        "apply": ("library.recovery.restore.execute",),
        "more": {
            # 0.9.10: the same reviewed Undo, for the newest restore after the page was closed.
            "undo_latest": (
                "library.recovery.restore.undo.preview",
                "library.recovery.restore.undo.execute",
            ),
        },
        "undo": (),  # Always reviewed first.
        "review_undo": ("library.recovery.restore.undo.preview",),
        "undo_reviewed": ("library.recovery.restore.undo.execute",),
    },
    "missing_albums": {
        "apply": (),  # Read-only adapter.
        "more": {
            "use_artist": (),  # In-memory choice. Page reaudits via library.missing_albums.report.
            "change_artist": (),  # Takes that choice back.
            "open_page": (),  # The selected album's or artist's page in the browser.
            "export_csv": (),  # Local write_csv only after the user selects a destination.
        },
        "undo": (),
    },
    "rolled_back_approvals": {
        "apply": ("review.rolled_back_approvals.execute",),
        "more": {},
        "undo": ("review.rolled_back_approvals.undo",),
    },
    "plex_artists": {
        # Repairs, or the merge of an artist's items: the chosen chip says which.
        "apply": ("plex.artists.repair.execute", "plex.artists.merge.execute"),
        "more": {},
        "undo": ("plex.artists.repair.undo",),  # No automatic Undo for merge.
    },
    "album_duplicates": {
        # Merges, or the Various Artists splits: the chosen chip says which.
        "apply": (
            "plex.album_duplicates.consolidate.execute",
            "plex.various_artists_splits.repair.execute",
        ),
        "more": {"journal": ("plex.album_duplicates.journal",)},
        "undo": (),  # Plex merges have no automatic Undo.
    },
    "folder_art": {
        "apply": ("artwork.cover_only_batch.execute",),  # Shared service batch starter.
        "more": {
            "quarantine": (
                "library.folder_art.quarantine.preview",
                "library.folder_art.quarantine.execute",
            ),
            "quarantine_listed": (
                "library.folder_art.quarantine.preview",
                "library.folder_art.quarantine.execute",
            ),
            "plex_posters": ("plex.folder_art.repair.preview", "plex.folder_art.repair.execute"),
            "plex_posters_listed": (
                "plex.folder_art.repair.preview",
                "plex.folder_art.repair.execute",
            ),
        },
        "undo": ("artwork.undo", "library.folder_art.restore"),  # Covers OR quarantine.
    },
    # Additional scoped adapters and explicit constructions outside ADAPTERS.
    "cover_only": {
        "apply": ("artwork.cover_only_batch.execute",),
        "more": {},
        "undo": ("artwork.undo",),
    },
    # 0.9.10: one tool for the four audio repairs.
    "repair_files": {
        "apply": ("audio.repair_files.execute",),
        "more": {},
        "undo": ("audio.repair_files.undo",),
    },
    "media_servers": {
        # Recheck the exact scope, then ask the servers to refresh.
        "apply": ("media_servers.refresh.preview", "media_servers.refresh"),
        "more": {},
        "undo": (),
    },
    "kodi_library": {
        # Alternate paths. Clean is irreversible. Only the cached cover refresh is exempt.
        "apply": ("media_servers.kodi.clean", "media_servers.kodi.covers.refresh"),
        "more": {},
        "undo": (),
    },
    "kodi_album_covers": {
        # Either single covers, or the verified group.
        "apply": (
            "media_servers.kodi.album_covers.execute",
            "media_servers.kodi.album_covers.group.execute",
        ),
        "more": {
            # Scan updates Kodi only, after its own confirmation.
            "scan": (
                "media_servers.kodi.album_covers.scan.preview",
                "media_servers.kodi.album_covers.scan",
            ),
        },
        "undo": ("media_servers.kodi.album_covers.undo",),  # Single cover.
        "review_undo": ("media_servers.kodi.album_covers.group.undo.preview",),
        "undo_reviewed": ("media_servers.kodi.album_covers.group.undo.execute",),
    },
    "kodi_playlists": {
        "apply": ("media_servers.kodi.playlists.repair.execute",),
        "more": {},
        "undo": ("library.playlists.catch_up.undo",),  # Shared playlist receipt.
    },
    "jriver_playlists": {
        "apply": ("media_servers.jriver.playlists.repair.execute",),
        "more": {},
        "undo": ("media_servers.jriver.playlists.repair.undo",),
    },
    # Adapter still exists and is used in tests, even though it is absent from ADAPTERS.
    "duplicate_copies": {
        "apply": ("library.duplicates.remove.execute",),
        "more": {
            "broken_albums": ("library.duplicates.albums.audit",),
            "repair_playlists": (
                "plex.playlists.duplicate_removals.repair.preview",
                "plex.playlists.duplicate_removals.repair.execute",
            ),
        },
        "undo": ("library.duplicates.restore",),
    },
}


class _Dispatched(BaseException):
    """Stop at the service boundary, even in adapters that catch a failed service reply."""


class _RecordingService:
    """Exercise real adapter calls without opening a file, a server or an operation run."""

    writes_via_server = True

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.operation_runs = Mock()

    def derived_writes_allowed(self) -> bool:
        return True

    def __getattr__(self, name: str) -> Any:
        from beatneat.ui.tool_server_service import _OPERATIONS

        # Use the desktop writer's real translations for named calls. The remaining
        # helpers run on the local service only, without a ToolServerService route.
        local = {
            "artist_name_overrides": "library.artist_names.overrides.list",
            "artist_name_journal": "library.artist_names.journal",
            "plex_album_merge_journal": "plex.album_duplicates.journal",
            "audit_duplicate_album_breaks": "library.duplicates.albums.audit",
            "audit_plex_various_artists_splits": "plex.various_artists_splits.audit",
        }
        operation = _OPERATIONS[name] if name in _OPERATIONS else local[name]
        return lambda *args, **kwargs: self.invoke(operation, {})

    def invoke(self, operation: str, arguments: Any, **kwargs: Any) -> Any:
        self.calls.append(operation)
        # Apply rechecks the intended scope before these two final calls.
        if operation == "library.artist_names.overrides.list":
            return {"items": [{"identity_id": "id", "canonical": "Artist"}]}
        if operation == "media_servers.refresh.preview":
            return {
                "operation_ids": ["receipt"],
                "targets": {},
                "change_count": 1,
                "mapped_change_count": 0,
                "folder_count": 0,
            }
        raise _Dispatched

    submit_operation_run = invoke

    def trace(self, method: Any, *args: Any) -> tuple[str, ...]:
        self.calls.clear()
        with contextlib.suppress(_Dispatched):
            method(self, *args)
        return tuple(self.calls)


def _observed_routes(key: str, sessions: Any) -> dict[str, Any]:
    """Call the adapter with a minimal synthetic preview of each supported shape."""
    from types import SimpleNamespace

    from beatneat.config import UserSettings
    from beatneat.ui.folder_art_review import FolderReview
    from beatneat.ui.kodi_album_cover_tool import _Cover, _Plan
    from beatneat.ui.kodi_playlist_tool import _Repair
    from beatneat.ui.media_servers_tool import _RefreshPlan
    from beatneat.ui.repair_files_tool import _Plan as _RepairPlan
    from beatneat.ui.repair_files_tool import _Receipt
    from beatneat.ui.tool_adapters_folder_art import (
        QUARANTINE,
        REPAIR,
        _CoverBatch,
        _CoverPlan,
        _FolderAction,
    )
    from beatneat.ui.tool_run import ApplyOutcome, PreviewOutcome, ToolRow
    from beatneat.ui.write_confirmation import WriteConfirmationSpec
    from beatneat.ui.write_cover_page import _HeldWrite

    service = _RecordingService()
    service.session_factory = sessions
    adapter = ADAPTER_TYPES[key]
    path = Path("song.mp3")
    paths = (path,)
    token = "c" * 32
    spec = WriteConfirmationSpec("Confirm", "Test", (), ())
    progress = Mock()
    common = {"confirmation_id": token, "paths": paths}
    contexts: list[Any] = [common]
    receipts = ["receipt"]
    action_contexts: dict[str, Any] = {}
    row = ToolRow("id", ("Artist",), "", payload={"mergeable": True, "class": "duplicate_items"})

    if key == "artist_names":
        from beatneat.ui.artist_names_tool import Artist

        row = ToolRow(
            "id",
            ("Artist",),
            "",
            payload=Artist({"canonical": "Artist"}, "", saved={"id": "Artist"}),
        )
        action_contexts["remove_choice"] = ("id", {"identity_id": "id", "canonical": "Artist"})

    if adapter is RepairFilesTool:
        tool = adapter(paths, 1, service_factory=lambda: service, blocker=lambda _fresh: None)
        contexts = [_RepairPlan({path: {}}, (), ("final_frame",), token, {})]
        tool._receipts = (_Receipt("receipt", str(path)),)
        tool._undo_name = "receipt"
    elif adapter is WriteCoverTool:
        tool = adapter(UserSettings(), lambda: service, paths=paths)
        album = {
            "source": str(path),
            "cohort_paths": paths,
            "cohort_count": len(paths),
            "confirmation_id": token,
        }
        contexts = [_HeldWrite(service, (album,), False)]
    else:
        tool = adapter()

    if key == "kodi_library":
        contexts = [_CleanScope(token, "Den", frozenset({"1"}), 1)]
    elif key == "kodi_playlists":
        contexts = [_Repair("Den", token, frozenset({"list.m3u"}))]
    elif key == "media_servers":
        contexts = [_RefreshPlan(("receipt",), (), 1, 0, 0, None, staged=())]
    elif key == "kodi_album_covers":
        cover = _Cover("Den", str(path), "Album", "folder.jpg", "save", 1, None)
        contexts = [(_Plan(cover, token),), (_Plan(cover, token, "group"),)]
        tool._saved = contexts[0]
        action_contexts["scan"] = token
    elif key in {"plex_artists", "album_duplicates"}:
        contexts = [{**common, "what": what} for what in ("", "merge", "splits")]
        contexts.pop(-1 if key == "plex_artists" else 1)
    elif key == "folder_art":
        contexts = [_CoverBatch(service, (_CoverPlan(path, token, 1, False, paths, True),), False)]
        tool._cover_undo = {"receipt": paths}
        receipts = ["cover:receipt", f"{QUARANTINE}:receipt"]
        row = ToolRow("folder", ("Album",), "", payload=Mock(spec=FolderReview, folder=path.parent))
        for action in tool.actions:
            family = QUARANTINE if action.key.startswith(QUARANTINE) else REPAIR
            action_contexts[action.key] = _FolderAction((path.parent,), token, family)

    observed: dict[str, Any] = {"apply": (), "undo": (), "more": {}}
    if getattr(tool, "writes", True):
        for context in contexts:
            observed["apply"] += service.trace(
                tool.apply, PreviewOutcome(spec, 1, "", context), progress
            )
        if key == "kodi_library":  # its second task
            observed["apply"] += service.trace(
                KodiCachedPicturesTool().apply,
                PreviewOutcome(spec, 1, "", token),
                progress,
            )
        if adapter is WriteCoverTool:
            # Starting Apply clears the previous receipts. Supply the synthetic completed write.
            tool._pending_undo = {"cover": ("receipt", path)}
        for receipt in receipts:
            observed["undo"] += service.trace(tool.undo, receipt)
    for action in getattr(tool, "actions", ()):
        operations = service.trace(tool.run_action, action.key, [row], {"device": "Den"})
        if action.writes:
            preview = PreviewOutcome(spec, 1, "", action_contexts.get(action.key, common))
            operations += service.trace(tool.apply_action, action.key, preview, progress)
        observed["more"][action.key] = operations
    if key == "artist_names":
        observed["choose"] = service.trace(tool.choose, row, "Artist")
    if key == "kodi_album_covers":
        observed["review_undo"] = service.trace(
            tool.review_undo, ApplyOutcome("", "group"), progress
        )
        observed["undo_reviewed"] = service.trace(
            tool.undo_reviewed, SimpleNamespace(confirmation=token), progress, lambda: False
        )
    if key == "backup_compare":
        observed["review_undo"] = service.trace(
            tool.review_undo, ApplyOutcome("", "restore"), progress
        )
        observed["undo_reviewed"] = service.trace(
            tool.undo_reviewed, {"confirmation_id": token}, progress, lambda: False
        )
    return observed


def test_desktop_confirmation_and_file_warnings_follow_the_catalog(
    qtbot: Any, tmp_path: Path, request: pytest.FixtureRequest
) -> None:
    from beatneat.automation.service import _CAPABILITIES
    from beatneat.db.engine import create_database, create_session_factory
    from beatneat.ui.tool_run import PreviewOutcome

    # The cover writer rechecks standing choices before it submits the reviewed batch.
    engine = create_database(tmp_path / "inventory.sqlite3")
    request.addfinalizer(engine.dispose)
    sessions = create_session_factory(engine)
    catalog = {op.name: op for op in _CAPABILITIES}
    assert ROUTES.keys() == ADAPTER_TYPES.keys()
    page = ToolRunPage(object)
    qtbot.addWidget(page)
    # Only this request may be sent without a modal question. It changes no music file and removes
    # no song from a library.
    refreshes = {("media_servers", "media_servers.refresh")}  # Ask servers to look again.
    for key in ADAPTER_TYPES:
        paths = _observed_routes(key, sessions)
        assert paths == ROUTES[key], key
        cls = ADAPTER_TYPES[key]
        actions = {item.key: item for item in getattr(cls, "actions", ())}
        assert actions.keys() == paths["more"].keys(), key
        assert bool(paths["apply"]) == getattr(cls, "writes", True), key
        # Test the page with no spec as well as testing what the adapters declare.
        # A new adapter, including one that says "read", must fail closed.
        page.adapter = cls
        page._writes = bool(paths["apply"])
        assert not page._ready_to_apply(PreviewOutcome(None, 1, "")), key
        for op in paths["apply"]:
            capability = catalog[op]
            if op.endswith((".preview", ".prepare")):
                assert not capability.mutates_media
                continue
            assert capability.mutates_media == page._apply_changes_files(), op
            assert page._ready_to_apply(PreviewOutcome(None, 1, "", refresh_operation=op)) == (
                (key, op) in refreshes
            ), op
            if (key, op) not in refreshes:
                assert capability.confirmation != "none", op
        for op in (*paths["undo"], *paths.get("undo_reviewed", ())):
            assert catalog[op].confirmation != "none", op
            assert catalog[op].mutates_media == page._apply_changes_files(), op
        for op in (*paths.get("review_undo", ()), *paths.get("choose", ())):
            assert not catalog[op].mutates_media
        for action, operations in paths["more"].items():
            for name in operations:
                assert name in catalog
            # A change has a preview and a confirmed operation. 0.9.8: Look up names in your
            # alphabet counts and runs with one operation (the run needs the count's confirmation).
            single_change = (key, action) == ("artist_names", "alphabet_lookup")
            removal = (key, action) == ("artist_names", "remove_choice")
            change = len(operations) == 2 or single_change or removal
            assert bool(actions[action].writes) == change, (key, action)
            if change:
                op = operations[-1]
                if removal:
                    # The desktop confirms the exact saved choice before the database-only call.
                    assert catalog[op].mutates_database and not catalog[op].mutates_media
                else:
                    assert catalog[op].confirmation != "none", op
                assert catalog[op].mutates_media == (actions[action].writes in {"write", "remove"})
            elif operations:
                op = operations[0]
                capability = catalog[op]
                assert not capability.mutates_media and (
                    not capability.mutates_database or op == "library.artist_names.overrides.remove"
                ), op


def test_only_a_tool_that_activity_can_undo_says_so() -> None:
    """The header, the steps and the line beside Undo follow ``touches``. Activity undoes a
    change by the operation of its own list. An Undo only on its page was lost there with the next
    tool, so only Compare with a backup has it: More finds its latest restore again."""

    from beatneat.automation.repair_files import KINDS, REPAIR_FILES_UNDO, UNDO_OPERATIONS
    from beatneat.ui.activity_wiring import _TOOL_UNDOS

    class Service:
        session_factory = None  # Full file backups are on.

    in_activity, only_here = set(), set()
    for key, cls in ADAPTER_TYPES.items():
        if not on_new_page(cls) or not getattr(cls, "has_undo", True):
            continue
        tool = cls.__new__(cls) if isinstance(cls.__dict__.get("touches"), property) else cls
        if tool is not cls:  # what a check reads from the settings
            tool._keeps_backups = tool.keeps_backup = True
            tool._plex = False
        read = getattr(cls, "read_undo", None)
        claims = {*tool.touches, *((read(Service()),) if read else ())}
        undo = ROUTES.get(key, {}).get("review_undo", ()) + ROUTES.get(key, {}).get("undo", ())
        if undo == (REPAIR_FILES_UNDO,):  # Activity takes back each repair of the song by itself
            undo = tuple(UNDO_OPERATIONS[kind] for kind in KINDS)
        if claims & {"undo", "can_undo"}:
            in_activity.add(key)
            assert undo and set(undo) <= _TOOL_UNDOS, key
        elif "undo_here" in claims:
            only_here.add(key)
            assert undo and not set(undo) & _TOOL_UNDOS, key
    assert in_activity == {
        "artist_names",
        "release_ids",
        "credits",
        "comment_frames",
        "kodi_album_covers",
        "kodi_playlists",
        "jriver_playlists",
        "rolled_back_approvals",
        "content_mismatch",
        "cover_only",
        "folder_art",
        "plex_artists",
        "repair_files",
    }
    assert only_here == {"backup_compare"}
    assert "undo_latest" in {action.key for action in ADAPTER_TYPES["backup_compare"].actions}


def test_a_cover_question_says_where_its_undo_is() -> None:
    from beatneat.ui.cover_only_dialog import cover_backup_note, cover_write_spec

    here = "Undo is on this page and in Activity."
    assert cover_backup_note(3, 3) == here
    preview = {"cohort_paths": [r"C:\Music\a.mp3", r"C:\Music\b.mp3"], "backup_retained": True}
    assert cover_write_spec(preview).reversibility == here
    history = cover_write_spec({**preview, "backup_retained": False}).reversibility
    assert "Undo" in history and "covers from the database" in history


def test_sorted_kodi_clean_confirms_all_songs_and_submits_only_the_audited_run(qtbot: Any) -> None:
    service = Mock()
    service.invoke.return_value = {
        "status": "ready",
        "device": "Den",
        "confirmation_id": "c" * 32,
        "count": 2,
        "more": 0,
        "lines": [{"songid": i, "file": f"gone-{i}.mp3", "history": {"plays": i}} for i in (7, 8)],
    }
    service.submit_operation_run.return_value = {"run_id": "1" * 32}
    confirm = Mock(return_value=True)
    page = ToolRunPage(lambda: service, confirm=confirm)
    qtbot.addWidget(page)
    page.open_tool(KodiLibraryTool(), last_audit=None)
    page.set_filter_values({"device": "Den"})
    page.audit_button.click()
    qtbot.waitUntil(lambda: not page.busy)
    page.table.sortItems(1, Qt.SortOrder.DescendingOrder)
    assert not page.checked_rows()  # there is no Undo
    page.set_checked(["7", "8"])
    assert [r.key for r in page.checked_rows()] == ["8", "7"]
    assert page.apply_button.isEnabled(), page.message_label.text()
    service.submit_operation_run.assert_not_called()
    page.apply_button.click()
    qtbot.waitUntil(lambda: not page.busy)
    confirm.assert_called_once()
    spec = confirm.call_args.args[1]
    assert spec.kind == "remove" and spec.scope == "Den" and "2 songs" in spec.title
    assert spec.no_undo and spec.required_acknowledgement
    assert [row.track for row in spec.rows] == ["gone-8.mp3", "gone-7.mp3"]
    assert "8 plays" in spec.rows[0].before and "7 plays" in spec.rows[1].before
    service.submit_operation_run.assert_called_once_with(
        "media_servers.kodi.clean", {"confirmation_id": "c" * 32}, transport="desktop"
    )
