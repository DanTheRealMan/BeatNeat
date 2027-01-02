"""Journals of changes in Kodi, JRiver and Plex playlists, and of given-back approvals, as the
tools write them (0.9.9). Synthetic names only."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

from sqlalchemy.orm import Session, sessionmaker

from beatneat.application.playlist_recipe_files import (
    PlaylistFileTransactions,
    playlist_file_bytes,
)
from beatneat.db.media_server_follow_up import MediaServerFollowUpJournal, server_scope
from beatneat.db.playlist_additions import Additions
from beatneat.db.plex_playlist_repeats import REPEAT_SPEC
from beatneat.db.plex_repair_journal import (
    PLAYLIST_RECIPE_SPEC,
    PLAYLIST_REPAIR_SPEC,
    JournalSpec,
    NewJournalEvent,
    RepairJournal,
)
from beatneat.db.rolled_back_approvals import APPROVAL_RESTORE_SPEC

type Factory = sessionmaker[Session]
type Step = tuple[str, Mapping[str, Any]]
# What an Undo writes into the journal.
type Undo = Callable[[], None]

SCOPE = "a" * 64


def follow_up(
    factory: Factory, server: str, started: Mapping[str, Any], steps: Sequence[Step]
) -> Callable[[Sequence[Step]], None]:
    """A journal entry of Kodi or JRiver; the result appends more steps to it."""

    journal, scope = MediaServerFollowUpJournal(factory), server_scope(server, "http://server.test")
    entry = journal.start(scope, "Synthetic change.", {"server": server, **started}).entry_id

    def append(more: Sequence[Step]) -> None:
        for state, details in more:
            journal.append(entry, scope, state, "Synthetic step.", details)

    append(steps)
    return append


def _entry(
    factory: Factory, spec: JournalSpec, scope: str, started: Mapping[str, Any], *, run: str = ""
) -> Callable[..., str]:
    journal, entry = RepairJournal(factory, spec), uuid4().hex

    def append(*steps: Step) -> str:
        for state, details in steps:
            event = NewJournalEvent(entry, state, run or entry, scope, "Synthetic.", dict(details))
            journal.append(event)
        return entry

    append(("STARTED", started))
    return append


def _kodi_step(lines: Sequence[Mapping[str, Any]], **more: Any) -> Step:
    return (
        "PREVIEWED",
        {
            "confirmation_id": "c" * 32,
            "expires_at": "2026-12-24T12:00:00+00:00",
            "lines": list(lines),
            "version": {"state": "tested", "version": "21.0", "interface": "13.5", "changes": True},
            **more,
        },
    )


def kodi_clean(factory: Factory, *, removed: int = 3, device: str = "Living room") -> None:
    """The lines of a Clean are songs, without a number: Kodi removes them all in one step."""

    songs = [
        {
            "action": "remove",
            "songid": 10 + n,
            "file": f"M:\\Music\\Gone\\{n:02}.mp3",
            "history": {"rating": 0, "plays": n, "last_played": ""},
        }
        for n in range(removed)
    ]
    check = _kodi_step(
        songs,
        count=removed,
        songs_digest="d" * 64,
        gone_digest="e" * 64,
        gone_count=0,
        gone_folders=[],
    )
    follow_up(
        factory,
        "kodi",
        {"kind": "clean", "device": device, "receipts": [], "changes": []},
        [
            check,
            ("ENTRY_BACKUP", {"n": 0, "songs": songs}),
            ("ENTRY_BACKUP", {"n": 0, "songs": [], "clean_request": True, "listed": removed + 1}),
            ("ENTRY_APPLIED", {"n": 0, "count": removed, "listed": removed + 1}),
            ("ENTRY_APPLIED", {"n": 1, "removed": removed, "kept": 0, "beyond": 0}),
            ("COMPLETED", {"applied": 1, "refused": 0, "failed": 0}),
        ],
    )


def kodi_pictures(factory: Factory, *, removed: int = 2) -> None:
    picture = {
        "n": 0,
        "action": "cover",
        "file": "M:\\Music\\Rain\\folder.jpg",
        "url": "image://rain/",
        "textures": [{"textureid": n, "cachedurl": f"1/{n}.jpg"} for n in range(removed)],
    }
    follow_up(
        factory,
        "kodi",
        {"kind": "covers", "device": "Living room", "receipts": [], "changes": []},
        [
            _kodi_step([picture]),
            ("ENTRY_APPLIED", {"n": 0, "removed": list(range(removed))}),
            ("COMPLETED", {"applied": 1, "refused": 0, "failed": 0}),
        ],
    )


def jriver_repair(
    factory: Factory,
    names: Sequence[str] = ("Road Songs",),
    *,
    repair: str = "",
    steps: Sequence[Step] | None = None,
) -> tuple[str, Callable[[Sequence[Step]], None]]:
    """A repair of ``names`` with two places each. ``steps``: other steps than a whole repair."""

    repair = repair or uuid4().hex
    lines = [
        {"n": n, "playlist_id": 100 + n, "name": name, "changes": [{}, {}], "action": "repair"}
        for n, name in enumerate(names)
    ]
    whole = [
        step
        for n in range(len(names))
        for step in (("ENTRY_BACKUP", {"n": n, "playlist_id": n}), ("ENTRY_APPLIED", {"n": n}))
    ]
    append = follow_up(
        factory,
        "jriver",
        {"kind": "playlist_repair", "repair_id": repair},
        [
            ("PREVIEWED", {"confirmation_id": "c" * 64, "lines": lines}),
            *(steps if steps is not None else [*whole, ("COMPLETED", {})]),
        ],
    )
    return repair, append


def jriver_copy(
    factory: Factory, name: str = "Car", songs: int = 4
) -> tuple[str, Callable[[Sequence[Step]], None]]:
    """0.9.12: a playlist copied to JRiver, with its ID and what appends more steps."""

    change, scope = uuid4().hex, server_scope("jriver", "http://server.test")
    started = {
        "server": "jriver",
        "kind": "playlist_copy",
        "playlist": "plex:101",
        "name": "Drive",
        "copy_name": name,
        "playlist_id": 7,
        "songs": songs,
        "receipts": [],
        "changes": [],
    }
    journal = MediaServerFollowUpJournal(factory)
    journal.start(scope, "Synthetic change.", started, follow_up_id=change)

    def append(more: Sequence[Step]) -> None:
        for state, details in more:
            journal.append(change, scope, state, "Synthetic step.", details)

    after = {"after": {"sha256": "b" * 64, "count": str(songs)}}
    append(
        [
            ("PREVIEWED", {"confirmation_id": change, "lines": [{"n": 0}], "library": "Main"}),
            ("ENTRY_BACKUP", {"n": 0, "key": 7, "values": {"sha256": "a" * 64}}),
            ("ENTRY_APPLIED", {"n": 0, "key": 7, **after}),
            ("COMPLETED", {}),
        ]
    )
    return change, append


def undo_repair(count: int = 1, *, skipped: int = 0) -> list[Step]:
    return [
        ("UNDO_STARTED", {}),
        *(("ENTRY_UNDONE", {"n": n, "reason": ""}) for n in range(count - skipped)),
        *(
            ("ENTRY_UNDO_SKIPPED", {"n": n, "reason": "It changed."})
            for n in range(count - skipped, count)
        ),
        ("UNDONE", {"undone": count - skipped, "skipped": skipped}),
    ]


def plex_playlist(
    factory: Factory, title: str = "Road Songs", *, before: int | None = 10, after: int = 12
) -> Callable[..., str]:
    """A change of a Plex playlist; ``before`` None: it created the playlist."""

    append = _entry(
        factory,
        PLAYLIST_RECIPE_SPEC,
        SCOPE,
        {
            "title": title,
            "playlist_key": None if before is None else "700",
            "created": before is None,
            "before_order": list(range(before or 0)),
            "after_order": list(range(after)),
        },
    )
    append(("EDITED", {"playlist_key": "700"}))
    return append


def plex_arranged(factory: Factory, title: str = "Late Shift") -> Callable[..., str]:
    """A new order from the Playlists page."""

    append = _entry(
        factory,
        PLAYLIST_RECIPE_SPEC,
        SCOPE,
        {
            "source": "arrange",
            "title": title,
            "playlist_key": "703",
            "copy_name": None,
            "songs_before": 9,
            "tracks": 8,
        },
    )
    append(("EDIT_STEP", {"phase": "moves"}), ("EDITED", {"phase": "done", "tracks": 8}))
    return append


def m3u_playlist(factory: Factory, title: str = "Night Drive", *, tracks: int = 5) -> Any:
    append = _entry(
        factory,
        PLAYLIST_RECIPE_SPEC,
        SCOPE,
        {"title": title, "source": "m3u", "created": True, "tracks": tracks},
    )
    append(("CREATED", {"playlist_key": "701"}), ("EDITED", {"playlist_key": "701"}))
    return append


UNDONE: Sequence[Step] = (("UNDO_STARTED", {}), ("UNDONE", {}))


def plex_repeats(
    factory: Factory, title: str = "Road Songs", *, key: str = "700", removed: int = 3
) -> Callable[..., str]:
    append = _entry(
        factory,
        REPEAT_SPEC,
        SCOPE,
        {"kind": "remove", "title": title, "playlist_key": key, "removed": [{}] * removed},
    )
    append(("EDIT_STEP", {}), ("EDITED", {}))
    return append


def removed_copies(factory: Factory, titles: Sequence[str] = ("Road Songs",)) -> tuple[str, Undo]:
    """Entries of removed duplicate copies went to the copy that stays, one in each playlist."""

    run = uuid4().hex
    edits = [
        _entry(factory, PLAYLIST_REPAIR_SPEC, str(700 + n), {"playlist_title": title}, run=run)
        for n, title in enumerate(titles)
    ]
    for edit in edits:
        edit(("EDITED", {"result": "replaced"}))

    def undo() -> None:
        for edit in edits:
            edit(("UNDONE", {}))

    return run, undo


def given_back(factory: Factory, paths: Sequence[str], *, stays: int = 0) -> tuple[str, Undo]:
    """Approvals of ``paths`` given back; an Undo leaves the last ``stays`` as they are."""

    run = uuid4().hex
    files = [_entry(factory, APPROVAL_RESTORE_SPEC, path, {}, run=run) for path in paths]
    for file in files:
        file(("RESTORED", {}))

    def undo() -> None:
        for file in files[: len(files) - stays]:
            file(("UNDONE", {}))

    return run, undo


def playlist_file(factory: Factory, folder: Path, name: str = "Road Songs.m3u") -> tuple[str, Undo]:
    library = folder / "Music"
    (library / "Playlists").mkdir(parents=True)
    song, target = library / "Rain.mp3", library / "Playlists" / name
    song.write_bytes(b"synthetic song")
    receipts = PlaylistFileTransactions(factory)
    data = playlist_file_bytes(target, library, [song])
    plan = receipts.plan("a" * 32, "b" * 64, target, library, folder / "Recovery", data)
    preview = receipts.preview(plan, replace_existing=False)
    written = receipts.execute(plan, preview.operation_id, data=data).operation_id
    return written, lambda: void(receipts.undo(written))


@dataclass(frozen=True)
class Added:
    """One playlist of a click: how many songs arrived, were there, are unknown and are missing.
    ``outcome`` None: a stop before the check."""

    program: str = "plex"
    name: str = "Road Songs"
    songs: int = 3
    already: int = 0
    unknown: int = 0
    short: int = 0
    outcome: str | None = "added"


def added_songs(
    factory: Factory, *lists: Added, run: str | None = None
) -> tuple[list[str], Callable[..., None]]:
    """Songs that BeatNeat added to playlists (0.9.13), and what takes one playlist back."""

    history = Additions(factory)

    def begin(program: str, plan: dict[str, Any]) -> str:
        history.begin(operation := uuid4().hex, plan, lambda _session: None)
        if program in {"plex", "emby", "jellyfin", "jriver"}:
            history.bind(operation, "7", "identity")
        return operation

    def add(one: Added) -> str:
        folder = "M:\\Music\\Neon Atlas"
        kinds = {
            "Rain": one.songs + one.short,
            "Known": one.already,
            "Other": one.unknown,
        }
        files = {
            kind: [f"{folder}\\{kind} {n:02}.mp3" for n in range(1, count + 1)]
            for kind, count in kinds.items()
        }
        items = [str(n) for n in range(one.songs + one.short)]
        operation = begin(
            one.program,
            {
                "request": {
                    "program": one.program,
                    "paths": [path for paths in files.values() for path in paths],
                    **({"run_id": run} if run else {}),
                },
                "name": one.name,
                "items": items,
                "already": files["Known"],
                "unknown": files["Other"],
            },
        )
        if one.outcome is not None:
            arrived = [(f"e{n}", item) for n, item in enumerate(items[: one.songs])]
            history.finish(operation, "7", one.outcome, arrived)
        return operation

    def take_back(addition: str, outcome: str | None = "undone") -> None:
        first = history.load(addition)
        undo = begin(
            first["request"]["program"],
            {"request": first["request"], "name": first["name"], "undo_of": addition, "remove": []},
        )
        if outcome is not None:
            history.finish(undo, "7", outcome, [], short=1 if outcome == "short" else None)

    return [add(one) for one in lists or (Added(),)], take_back


def void(_result: object) -> None:
    """An Undo of a journal gives nothing back."""
