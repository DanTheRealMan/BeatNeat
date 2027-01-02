"""0.9.9: after every tool that writes, Activity's normal list has a row with its time, what
changed, its result and its Undo ("No Undo" where there is none); after an Undo it says so.
Synthetic journals only."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QLabel, QPushButton
from sqlalchemy import event, text
from tests import program_journals as made
from tests.ui.slow_server import HOLDER
from tests.ui.test_tool_effects import _SEPARATE, ADAPTER_TYPES, ROUTES

from beatneat.application.activity_feed import clear_fact_cache, read_activity
from beatneat.application.program_activity import (
    PROGRAM_SOURCES,
    PROGRAM_UNDO_OPERATIONS,
    ProgramChange,
)
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui import activity_wiring as wiring
from beatneat.ui.activity_labels import entry_words, track_words
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.program_undo import ADDITION_UNDO, undo_answer
from beatneat.ui.tool_catalog import TOOLS_BY_KEY

FILES = "file_transaction_events"
TAGS = "bulk_file_transaction_events"
COVERS = "artwork_transaction_events"
AUDIO = "audio_repair_events"
LOSSLESS = "riff_mp3_repair_events"
CONVERTED = "format_conversion_events"
MESSAGES = "media_server_follow_up_events"  # what BeatNeat did in Kodi and JRiver
WORKFLOW = "workflow_activity_events"
# Every change that a tool's Apply or More menu makes, and the journal that Activity's row of it
# comes from.
ROWS: dict[str, str | tuple[str, ...]] = {
    "library.artist_names.unify.execute": "artist_name_events",
    "library.release_ids.repair.execute": FILES,
    "library.credits.repair.execute": FILES,
    "library.comment_frames.repair.execute": FILES,
    "library.content_mismatch.rename.execute": "filename_rename_events",
    "library.recovery.restore.execute": "duplicate_recovery_events",
    "library.recovery.restore.undo.execute": WORKFLOW,
    "library.duplicates.remove.execute": "duplicate_recovery_events",
    "library.folder_art.quarantine.execute": "duplicate_recovery_events",
    "artwork.cover_only_batch.execute": COVERS,
    "audio.repair_files.execute": (AUDIO, LOSSLESS),  # final frames; the other three repairs
    "review.rolled_back_approvals.execute": "approval_restore_events",
    "plex.artists.repair.execute": "plex_artist_repair_events",
    "plex.artists.merge.execute": WORKFLOW,
    "plex.album_duplicates.consolidate.execute": "plex_album_merge_events",
    "plex.various_artists_splits.repair.execute": WORKFLOW,
    "plex.folder_art.repair.execute": WORKFLOW,
    "plex.playlists.duplicate_removals.repair.execute": "plex_playlist_repair_events",
    "media_servers.kodi.clean": MESSAGES,
    "media_servers.kodi.covers.refresh": MESSAGES,
    "media_servers.kodi.album_covers.execute": "album_cover_file_events",
    "media_servers.kodi.album_covers.group.execute": "album_cover_group_events",
    "media_servers.kodi.playlists.repair.execute": WORKFLOW,
    "media_servers.jriver.playlists.repair.execute": MESSAGES,
}
# The same for the tools with a page or a dialog of their own.
SEPARATE: dict[str, dict[str, str]] = {
    "plex_sync": {"plex.sync.execute": WORKFLOW},
    "playlists": {
        # A new order of a playlist in Plex uses the journal of the recipes.
        "library.playlists.arrange.execute": "plex_playlist_recipe_events",
        "library.playlists.arrange.execute (a playlist file)": "playlist_file_events",
        "plex.playlists.recipes.execute": "plex_playlist_recipe_events",
        "plex.playlists.recipes.execute (a playlist file)": "playlist_file_events",
        "plex.playlists.m3u.execute": "plex_playlist_recipe_events",
        # A page of its own until 0.9.11. Scripts still call it; earlier removals keep their row.
        "plex.playlists.repeats.execute": "plex_playlist_repeat_events",
        "playlists.songs.add.execute": "playlist_additions",
    },
    "plex_sidecars": {"plex.nfo.execute": "plex_nfo_events"},
    "genres": {"library.genres.repair.execute": TAGS},
    "look_alikes": {"library.duplicates.remove.execute": "duplicate_recovery_events"},
    "decode_verify": {"audio.replace_from_backup.execute": AUDIO},
    "audio_leveling": {
        "library.loudness_tags.execute": TAGS,
        "library.leveling.execute": CONVERTED,
    },
    "audio_trim": {"audio.trim.execute": LOSSLESS},
    "sound_workshop": {
        "library.sound.execute": CONVERTED,
        "library.sound.copies.update": CONVERTED,
    },
    "split_album": {
        "library.split_album.execute": CONVERTED,
        "library.split_album.execute (the big file to recovery)": "duplicate_recovery_events",
    },
    "tempo_key": {"library.tempo_key.batch.execute": TAGS},
    "mood": {"library.mood.execute": TAGS},
    "lossless": {"library.convert_lossless.execute": "lossless_conversion_events"},
}
NO_ROW = {
    "media_servers.refresh": "only asks the servers to read their folders again",
    "media_servers.kodi.album_covers.scan": "only asks Kodi to read its folders again",
    "library.artist_names.alphabet_lookup.run": "saves answers of MusicBrainz, changes no name",
}
# Reading, or a step of a change that is named here already.
_READS = (".preview", ".audit", ".list", ".journal", ".history", ".prepare", ".undo")
# BeatNeat's journals of changes that have no row of their own.
NO_ROW_JOURNALS = {
    "acoustid_submission_events": "fingerprints sent to AcoustID; its page lists them",
    "companion_creation_events": "a file beside a song, part of the row of its write",
    "duplicate_user_data_events": "ratings carried over, part of the row of the removal",
    "folder_rest_events": "what stayed in a folder, part of the row of the move",
    "lyric_export_events": "the Library's own Lyrics window, which has the Undo",
    "plex_agent_match_events": "automation only",
    "plex_playlist_carry_events": "entries carried over, part of the row of the removal",
    "plex_poster_repair_events": "automation only",
    "plex_regroup_events": "follows an update of Plex, part of its row",
    "plex_various_artists_split_events": "its update of Plex has the row",
    "rename_user_data_events": "ratings carried over, part of the row of the rename",
    "reviewed_sidecar_settlement_events": "read for a file that waits for its settlement",
    "reviewer_decision_events": "a decision, which Activity reads from its own table",
}


@pytest.fixture
def factory(tmp_path: Path) -> Iterator[made.Factory]:
    engine = create_database(tmp_path / "library.sqlite3")
    yield create_session_factory(engine)
    engine.dispose()


def test_activity_reads_the_journal_of_every_change_a_tool_makes(factory: made.Factory) -> None:
    changes = {
        operation
        for key, routes in ROUTES.items()
        if getattr(ADAPTER_TYPES[key], "writes", True)
        for operation in (
            *routes["apply"],
            *(name for names in routes["more"].values() for name in names),
        )
        if not operation.endswith(_READS) and not operation.startswith("library.artist_names.over")
    }
    assert changes == ROWS.keys() | NO_ROW.keys()
    assert SEPARATE.keys() == {key for key in _SEPARATE if TOOLS_BY_KEY[key].writes}

    said: list[str] = []
    event.listen(factory.kw["bind"], "before_cursor_execute", lambda *args: said.append(args[2]))
    clear_fact_cache()
    read_activity(factory)
    read = {name for sql in said for name in re.findall(r"(?i)\b(?:from|join)\s+(\w+)", sql)}
    named = {name for row in ROWS.values() for name in ((row,) if isinstance(row, str) else row)}
    named |= {name for rows in SEPARATE.values() for name in rows.values()}
    assert named <= read
    with factory() as session:
        journals = set(
            session.scalars(
                text("SELECT name FROM sqlite_master WHERE type = 'table' AND name LIKE '%_events'")
            )
        )
    assert journals - read == NO_ROW_JOURNALS.keys()


def test_the_tools_of_these_changes_say_that_activity_has_their_undo() -> None:
    for key in ("jriver_playlists", "rolled_back_approvals"):
        assert ADAPTER_TYPES[key].touches[1:] == ("can_undo",), key  # not of files: no backups


class _Server:
    """The automation server holds writing. Its Undo writes the journal."""

    def __init__(self) -> None:
        self.answers: dict[str, tuple[dict[str, Any], Callable[[], object]]] = {}
        self.runs: list[tuple[str, dict[str, Any]]] = []

    def run_operation(self, operation: str, arguments: Any, **_options: Any) -> dict[str, Any]:
        self.runs.append((operation, dict(arguments)))
        [change] = arguments.values()
        answer, undo = self.answers[f"{operation}:{change}"]
        undo()
        return answer


@pytest.fixture
def desk(
    qtbot: Any, factory: made.Factory, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[MainWindow, _Server, list[Any]]]:
    server = _Server()
    asked: list[Any] = []
    window = MainWindow(factory, defer_startup_work=True)
    qtbot.addWidget(window)
    lease = window.writer_lease_controller
    monkeypatch.setattr(lease, "tool_server_holder", lambda: HOLDER)
    monkeypatch.setattr(lease, "connect_tool_server", lambda **_options: server)
    monkeypatch.setattr(
        wiring, "confirm_write", lambda _parent, spec, **_o: asked.append(spec) or True
    )
    window.show()
    yield window, server, asked
    window.close()


def _seed(factory: made.Factory, folder: Path, server: _Server) -> dict[str, str]:
    """One change of each kind; the result: the source of each, with the id its Undo takes."""

    made.kodi_clean(factory)
    made.kodi_pictures(factory)
    repair, more = made.jriver_repair(factory, ["Road Songs", "Rain"])
    copied, copied_more = made.jriver_copy(factory)
    playlist, imported = made.plex_playlist(factory), made.m3u_playlist(factory)
    arranged = made.plex_arranged(factory)
    repeats = made.plex_repeats(factory)
    copies, copies_undo = made.removed_copies(factory)
    approvals, approvals_undo = made.given_back(factory, ["M:\\Music\\Neon Atlas\\Rain.mp3"])
    file, file_undo = made.playlist_file(factory, folder)
    [added], take_back = made.added_songs(factory)
    # Two steps: what the playlist gives back, and after the question the Undo.
    ready = {"status": "ready", "name": "Road Songs", "remove": 3, "confirmation_id": added}
    changes: dict[str, tuple[str, dict[str, Any], Callable[[], object]]] = {
        "jriver_playlists": (
            repair,
            {"status": "undone", "undone_count": 2},
            lambda: more(made.undo_repair(2)),
        ),
        "jriver_copy": (
            copied,
            {"status": "undone", "message": 'The old list of "Car" in JRiver is back.'},
            lambda: copied_more(made.undo_repair()),
        ),
        "plex_playlist": (playlist(), {"status": "undone"}, lambda: playlist(*made.UNDONE)),
        "m3u_playlist": (imported(), {"status": "undone"}, lambda: imported(*made.UNDONE)),
        "plex_arranged": (
            arranged(),
            {"status": "undone", "message": "The old order is back."},
            lambda: arranged(*made.UNDONE),
        ),
        "plex_repeats": (
            repeats(),
            {"status": "undone", "restored_count": 3},
            lambda: repeats(*made.UNDONE),
        ),
        "plex_removed_copies": (copies, {"status": "completed"}, copies_undo),
        "approval_restore": (
            approvals,
            {"status": "completed", "undone_count": 1, "results": []},
            approvals_undo,
        ),
        "playlist_file": (file, {"status": "undone", "file_path": "Road Songs.m3u"}, file_undo),
        "playlist_addition": (added, ready, lambda: None),
    }
    server.answers[f"{ADDITION_UNDO}:{added}"] = (
        {"status": "undone", "taken_back": 3, "moved_paths": [], "gone_paths": []},
        lambda: take_back(added),
    )
    for source, (change, answer, undo) in changes.items():
        server.answers[f"{PROGRAM_UNDO_OPERATIONS[source]}:{change}"] = answer, undo
    return {source: change for source, (change, _answer, _undo) in changes.items()}


def _rows(window: MainWindow) -> dict[str, Any]:
    rows = window.activity_workspace._rows
    return {row.entry.source: row for row in rows.values()}


def test_each_change_has_its_row_and_its_undo_says_so(
    qtbot: Any,
    factory: made.Factory,
    tmp_path: Path,
    desk: tuple[MainWindow, _Server, list[Any]],
) -> None:
    window, server, asked = desk
    changes = _seed(factory, tmp_path, server)
    page, controller = window.activity_workspace, window.activity_controller
    window.navigation.setCurrentRow(int(Workspace.ACTIVITY))

    def read() -> None:
        qtbot.waitUntil(
            lambda: page.loaded and not page.rendering() and not controller.reading, timeout=30_000
        )

    read()
    assert _rows(window).keys() == set(PROGRAM_SOURCES)
    for source, row in _rows(window).items():
        # The page says what the automation server's Activity says.
        assert entry_words(row.entry) == (row.entry.title, row.entry.detail)
        for index, track in enumerate(row.entry.tracks):
            assert track_words(row.entry, index, track) == (track.title, track.detail)
        assert re.search(r"\d:\d\d", row.findChild(QLabel, "activityTime").text())
        button = row.findChild(QPushButton, "activityUndoButton")
        assert (button is not None and button.isEnabled()) == (source in changes)
        assert ("No Undo" in row.detail_label.text()) == (source not in changes)

    def undone(source: str) -> bool:
        row = _rows(window).get(source)  # the page builds its rows anew meanwhile
        return row is not None and row.entry.outcome == "undone"

    for source, change in changes.items():
        row = _rows(window)[source]
        title, before = row.title_label.text(), len(server.runs)
        row.findChild(QPushButton, "activityUndoButton").click()
        qtbot.waitUntil(lambda source=source: undone(source), timeout=30_000)
        read()
        ran = server.runs[before:]
        assert [operation for operation, _arguments in ran] == [
            PROGRAM_UNDO_OPERATIONS[source],
            *([ADDITION_UNDO] if source == "playlist_addition" else []),
        ]
        assert all(list(arguments.values()) == [change] for _operation, arguments in ran)
        assert asked[-1].title and asked[-1].steps
        row = _rows(window)[source]
        assert "undone later" in row.detail_label.text()
        assert row.findChild(QPushButton, "activityUndoButton") is None
        assert title in page.status_label.text()
    assert len(asked) == len(changes)


@pytest.mark.parametrize(
    ("source", "result", "end", "words"),
    [
        ("plex_playlist", {"cancelled": True}, "said", "Undo cancelled"),
        ("jriver_playlists", {"status": "stopped", "undone_count": 1}, "open", "isn't finished"),
        (
            "jriver_playlists",
            {"status": "undone", "undone_count": 1, "left_alone": [{}]},
            "done",
            "1 playlist that changed in JRiver since stays as it is",
        ),
        (
            "approval_restore",
            {"undone_count": 1, "results": [{"state": "left", "path": "a", "message": "b"}]},
            "open",
            "1 changed since and stays as it is",
        ),
        ("m3u_playlist", {"status": "gone"}, "said", "There is nothing left to undo here"),
        (
            "plex_arranged",
            {"status": "refused", "message": "The playlist changed since.", "help": ""},
            "open",
            "changed since",
        ),
        (
            "plex_removed_copies",
            {
                "status": "partial",
                "items": [{"result": "undo_failed", "message": "Plex did not answer."}],
            },
            "open",
            "Plex did not answer.",
        ),
    ],
)
def test_an_undo_that_did_not_put_all_back_says_so(
    source: Any, result: dict[str, Any], end: str, words: str
) -> None:
    now = datetime.now(UTC)
    answer = undo_answer(ProgramChange(source, "a" * 32, "done", now, now), result)
    assert answer.end == end
    assert words in answer.text
