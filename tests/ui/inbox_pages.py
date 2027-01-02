"""Made-up Inbox folders in the real window, for the tests and the pictures of the Inbox pages.

The songs, folders and programs are those of the approved drawings; none of them exists.
"""

from __future__ import annotations

import math
import os
import random
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, fields, replace
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from pydantic import create_model
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter
from PySide6.QtWidgets import QApplication, QComboBox, QLineEdit, QWidget

from beatneat.application.standing_permission import PermissionLine, PermissionPreview
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.domain.inbox import ChoiceChange, InboxChoices, InboxFolder, Wider
from beatneat.ui.fonts import register_bundled_fonts
from beatneat.ui.inbox_choices import MenuContext, options

# Elsewhere a Windows path is no absolute folder, and no Inbox folder can have it.
_DRIVES = ("D:\\", "E:\\") if os.name == "nt" else ("/mnt/d", "/mnt/e")
MUSIC = Path(_DRIVES[0], "Music")
INBOX = MUSIC / "Inbox"
ALBUMS = Path(_DRIVES[1], "New albums")
ARCHIVE = Path(_DRIVES[1], "Archive", "Music")
GENERAL = InboxChoices(destination=MUSIC, mode="clean_and_file", check_schedule="every_15_minutes")
CHOICES = replace(
    GENERAL,
    album_wait_minutes=120,
    playlist="New Music",
    playlist_programs=("plex", "kodi"),
)


@dataclass(frozen=True)
class Folder(InboxFolder):
    """With the day of the permission, which the service tells after the branches meet."""

    given_at: datetime | None = None


FOLDERS = (
    Folder(
        INBOX,
        CHOICES,
        frozenset({"album_wait_minutes", "playlist", "playlist_programs"}),
        "given",
        given_at=datetime(2026, 12, 12, 9, 30),
    ),
    InboxFolder(
        ALBUMS,
        replace(GENERAL, mode="prepare_only", check_schedule="daily"),
        frozenset({"check_schedule", "mode"}),
    ),
)
# The general choices that are not in Settings yet, as they are after the branches meet.
LATER = create_model(  # type: ignore[call-overload]
    "LaterSettings",
    __base__=UserSettings,
    **{
        f"intake_{item.name}": (Any, getattr(GENERAL, item.name))
        for item in fields(InboxChoices)
        if item.name not in {"destination", "check_time", "full_auto"}
    },
)
PREVIEW = PermissionPreview(
    "once",
    (
        PermissionLine("tags_and_cover", "write tags and a cover"),
        PermissionLine("tempo_key", "add tempo and key"),
        PermissionLine("repair", "repair files when nothing gets lost"),
        PermissionLine(
            "rename_and_move",
            f"rename songs and move them to {MUSIC}",
            {"destination": str(MUSIC)},
        ),
        PermissionLine(
            "playlist",
            "add them to New Music in Plex and Kodi",
            {"playlist": "New Music", "programs": ("plex", "kodi")},
        ),
    ),
    (
        PermissionLine("not_sure", "when it is not sure (the sure songs of that album go ahead)"),
        PermissionLine("have_it", "when you already have a song"),
        PermissionLine("errors", "after 3 file errors in a row", {"errors": 3}),
        PermissionLine(
            "many_songs", "when more than 1,000 songs arrive in one day", {"songs": 1_000}
        ),
    ),
    (
        PermissionLine("delete", "deletes a song for good"),
        PermissionLine("lossless", "swaps a lossless copy for a smaller one"),
        PermissionLine("sound", "changes or cuts the sound"),
        PermissionLine("your_songs", "touches the songs you already have"),
    ),
)
_PLACE = MUSIC / "Halden Pike" / "True North"
_KEEPS = (
    "The new file gets the tags and the cover of the MP3 and its place in True North.\n"
    "4 stars, 41 plays and 3 playlist places move to the new file.\n"
    "The MP3 goes to the recovery folder. Undo brings it back."
)
COPY: dict[str, Any] = {
    "path": str(INBOX / "Halden Pike - Northbound.flac"),
    "title": "Northbound",
    "artist": "Halden Pike",
    "state": "waits",
    "reason": "You already have this song. The new one sounds better.",
    "library_path": str(_PLACE / "03 Northbound.mp3"),
    "library_since": "2019",
    "new": {
        "Format": "FLAC, lossless",
        "Size": "27.4 MB",
        "Length": "4:06",
        "Tags": "Artist and title only",
        "Folder": str(INBOX),
    },
    "old": {
        "Format": "MP3, 192 kbit/s",
        "Size": "5.9 MB",
        "Length": "4:06",
        "Tags": "Complete",
        "Cover": "1000 x 1000",
        "Rating, plays": "4 stars, 41 plays",
        "Playlists": "Long drive, Sunday morning, Road mix",
        "Folder": str(_PLACE),
    },
    "better": {"new": ("Format",), "old": ("Tags", "Cover")},
    "effects": {
        "new": dict.fromkeys(("old", "new", "new_fill_gaps"), _KEEPS),
        "old": dict.fromkeys(("old", "new", "new_fill_gaps"), "The new file is not used."),
        "both": dict.fromkeys(("old", "new", "new_fill_gaps"), "Both files stay."),
    },
}
ALBUM: dict[str, Any] = {
    "path": str(INBOX / "Night Harbour" / "07 saltwater.flac"),
    "title": "Saltwater",
    "artist": "Lumen Grove",
    "album": "Night Harbour",
    "year": "2024",
    "arrived": "14:20",
    "state": "waits",
    "file": "07 saltwater.flac",
    "length": "4:31",
    "lossless": True,
    "reason": "Two versions fit: the one from the album and a longer one.",
    "why": "the sound fits both. The length speaks for the long version, the folder for the album.",
    "companions": True,
    "tracks": [
        {
            "title": title,
            "length": length,
            "state": "filed",
            "time": "14:36",
            "path": str(MUSIC / "Lumen Grove" / "Night Harbour" / f"{number:02d} {title}.flac"),
        }
        if number != 7
        else {"title": title, "length": length, "state": "waits"}
        for number, (title, length) in enumerate(
            (
                ("Harbour Lights", "3:48"),
                ("Low Tide Radio", "4:05"),
                ("Night Swim", "3:21"),
                ("Lanterns Out", "5:12"),
                ("Slow Ferry", "4:40"),
                ("Salt Roads", "3:57"),
                ("Saltwater", "4:31"),
                ("Breakwater", "2:58"),
                ("The Last Pier", "4:19"),
                ("Morning Signal", "6:02"),
            ),
            1,
        )
    ],
    "candidates": [
        {
            "title": "Saltwater",
            "note": "Night Harbour, song 7",
            "length": "4:12",
            "seconds": -19,
        },
        {
            "title": "Saltwater (Long Version)",
            "note": "Single, 2024",
            "length": "4:31",
            "seconds": 0,
        },
    ],
    "places": ["Night Harbour, as song 7"],
}


def _album(title: str, artist: str, songs: int, state: str, **values: Any) -> dict[str, Any]:
    """An album that the service counted already."""

    row = {"path": str(INBOX / title), "title": title, "songs": songs, "state": state}
    return row | ({"artist": artist} if artist else {}) | values


SONGS: tuple[dict[str, Any], ...] = (
    ALBUM,
    COPY,
    {
        "path": str(INBOX / "Static Bloom.flac"),
        "title": "Static Bloom",
        "artist": "The Copper Fields",
        "state": "waits",
        "reason": "You already have this song. Both are equally good.",
        "library_path": str(MUSIC / "The Copper Fields" / "Static Bloom.flac"),
        "new": {"Format": "FLAC"},
        "old": {"Format": "FLAC"},
    },
    {
        "path": str(INBOX / "Low Lanterns.mp3"),
        "title": "Low Lanterns",
        "note": "Mara Quell or The Late Ferry",
        "state": "waits",
        "reason": "Two artists have a song with this name.",
        "review_state": "required",
    },
    {
        "path": str(INBOX / "Track 03.mp3"),
        "title": "Track 03",
        "note": "No tags in the file",
        "state": "waits",
        "reason": "No source knows this song.",
        "review_state": "required",
        "answer": "name",
    },
    _album("Tidal Rooms", "Nightjar Society", 12, "working", reason="Writing song 2"),
    _album("Paper Weather", "Mara Quell", 10, "working", reason="Next in line"),
    _album("Glass Meridian", "", 6, "arriving"),
    _album("Copper Hours", "The Copper Fields", 10, "filed", today=True, time="14:32"),
    _album("Night Harbour", "Lumen Grove", 9, "filed", of=10, today=True, time="14:36"),
    {
        "path": str(INBOX / "Booklets.zip"),
        "title": "Booklets.zip",
        "songs": 1,
        "state": "left",
    },
)
RUNS: tuple[dict[str, Any], ...] = (
    {
        "run_id": "today",
        "when": "Today 14:44",
        "title": "Inbox: 41 new songs filed",
        "summary": "41 songs",
        "about": f"{INBOX} · by itself, with your permission from 12 December",
        "waits": 5,
        "said": f"46 songs arrived. 41 are now in {MUSIC}, with tags, cover, tempo and key. "
        "BeatNeat added them to New Music in Plex and Kodi. 5 wait for you in the Inbox. "
        "It took 24 minutes.",
        "albums": [
            {
                "title": title,
                "about": about,
                "place": place,
                "changed": changed,
                "path": str(MUSIC / place / f"{title}.flac"),
            }
            for title, about, place, changed in (
                (
                    "Copper Hours",
                    "The Copper Fields · 10 songs",
                    "The Copper Fields\\Copper Hours",
                    "Tags, cover, name",
                ),
                (
                    "Night Harbour",
                    "Lumen Grove · 9 of 10 songs",
                    "Lumen Grove\\Night Harbour",
                    "Tags, cover, name",
                ),
                (
                    "Tidal Rooms",
                    "Nightjar Society · 12 songs",
                    "Nightjar Society\\Tidal Rooms",
                    "Tags, name, 1 repair",
                ),
                (
                    "Paper Weather",
                    "Mara Quell · 10 songs",
                    "Mara Quell\\Paper Weather",
                    "Tags, cover, name",
                ),
            )
        ],
        "can_undo": True,
        "undo_until": "30 January",
        "songs": [str(MUSIC / "The Copper Fields" / f"{n:02d}.flac") for n in range(1, 42)],
    },
    {
        "run_id": "copy",
        "kind": "copy",
        "when": "Today 11:05",
        "title": "Inbox: better copy kept",
        "summary": "Afterglow · Nightjar Society · your answer",
        "can_undo": True,
        "songs": [str(MUSIC / "Nightjar Society" / "Afterglow.flac")],
    },
    {
        "run_id": "yesterday",
        "when": "Yesterday 20:15",
        "title": "Inbox: 12 new songs filed",
        "summary": f"{INBOX} · by itself",
        "can_undo": True,
        "songs": [str(MUSIC / "Mara Quell" / f"{n:02d}.flac") for n in range(1, 13)],
    },
    {
        "run_id": "away",
        "kind": "away",
        "when": "Yesterday 18:30",
        "title": "Inbox: folder not reachable",
        "summary": f"{INBOX} · reachable again at 18:45 · nothing was changed",
        "state": "Over",
    },
    {
        "run_id": "given",
        "kind": "permission",
        "when": "12 December",
        "title": "You gave permission for an Inbox folder",
        "summary": f"{INBOX} · Clean and file",
    },
)
STATUS: dict[str, Any] = {
    "path": str(INBOX),
    "counts": {
        "landed": 46,
        "name": 43,
        "compare": 41,
        "measure": 31,
        "write": 20,
        "file": 19,
    },
    "held": {"name": 3, "compare": 2},
    "total": 46,
    "running": True,
    "time_left": "About 6 minutes left",
    "next_check": "14:45",
    "waits": 5,
    "way": 22,
    "filed_today": 19,
    "runs": RUNS,
}


class Rules:
    """The calls of ``application/inbox_rules`` with made-up folders."""

    def __init__(self, folders: tuple[InboxFolder, ...] = FOLDERS) -> None:
        self.items = folders
        self.wider: tuple[Wider, ...] = ()

    def folders(self) -> tuple[InboxFolder, ...]:
        return self.items

    def choices(self, folder: Path) -> InboxChoices:
        return next((item.choices for item in self.items if item.path == folder), CHOICES)

    def change(
        self, folder: Path, values: Mapping[str, Any], *, in_window: bool = False
    ) -> ChoiceChange:
        old = next(item for item in self.items if item.path == folder)
        if self.wider:
            return ChoiceChange(old, frozenset(), self.wider)
        new = replace(old, choices=replace(old.choices, **values), own=old.own | set(values))
        self.items = tuple(new if item == old else item for item in self.items)
        return ChoiceChange(new, frozenset(values))

    def preview_permission(self, folder: Path) -> PermissionPreview:
        return replace(PREVIEW, new=self.wider)

    def give_permission(self, folder: Path, confirmation_id: str) -> InboxFolder:
        return self.items[0]

    def withdraw_permission(self, folder: Path) -> InboxFolder:
        return self.items[0]


def peaks(path: str) -> list[float]:
    """The shape of a made-up song, always the same for one path."""

    chance = random.Random(path)
    return [
        min(1.0, 0.25 + 0.55 * abs(math.sin(n / 17)) * chance.uniform(0.5, 1.2)) for n in range(120)
    ]


def covers(paths: Iterable[str], side: int = 128) -> dict[str, QImage]:
    """Drawn covers in place of those in the files."""

    colours = ("#3b6c8f", "#b5793a", "#6b5b95", "#4f7a5a", "#9a4f5c")
    found: dict[str, QImage] = {}
    for path in paths:
        name = Path(path).stem
        if name.startswith(("Low Lanterns", "Track 03", "Halden Pike")):
            continue
        image = QImage(side, side, QImage.Format.Format_RGB32)
        first = QColor(colours[sum(map(ord, name)) % len(colours)])
        slope = QLinearGradient(0, 0, side, side)
        slope.setColorAt(0, first)
        slope.setColorAt(1, first.darker(230))
        painter = QPainter(image)
        painter.fillRect(image.rect(), slope)
        painter.end()
        found[path] = image
    return found


class Service:
    """The operations that the pages ask for."""

    def __init__(self, **status: Any) -> None:
        self.status = STATUS | status
        self.songs: tuple[dict[str, Any], ...] = SONGS
        self.calls: list[tuple[str, Mapping[str, Any]]] = []

    def invoke(self, operation: str, params: Mapping[str, Any]) -> dict[str, Any]:
        self.calls.append((operation, params))
        if operation == "library.intake.status":
            other = {"path": str(ALBUMS), "next_check": "03:00", "waits": 0}
            return {"folders": [self.status, other]}
        if operation == "library.intake.arrivals.list":
            first = params["offset"]
            return {"items": self.songs[first : first + 100], "total": len(self.songs)}
        if operation == "playlists.songs.add.preview":
            if "paths" not in params:
                names = (("New Music", 64), ("Long drive", 57), ("Sunday morning", 212))
                rows = [
                    {"playlist_id": name, "name": name, "count": count, "available": True}
                    for name, count in names
                ]
                rows.append(
                    {
                        "playlist_id": "smart",
                        "name": "Loud and new",
                        "count": 0,
                        "available": False,
                        "reason": "Smart playlist: Plex fills it by itself",
                    }
                )
                return {"status": "listed", "playlists": rows}
            return {
                "status": "ready",
                "confirmation_id": "one",
                "new": 10,
                "already": 2,
                "unknown": 0,
                "name": "New Music",
            }
        if operation == "library.duplicates.waveforms":
            return {"copies": [{"path": path, "peaks": peaks(path)} for path in params["paths"]]}
        if operation.endswith(".preview"):
            return {"confirmation_id": "one", "summary": "One song", "can_undo": True, "count": 1}
        return {}


def context(**values: Any) -> MenuContext:
    """What the menus offer: two music folders, one playlist, Plex and Kodi."""

    offered: dict[str, Any] = {
        "settings": LATER(
            online_lookup_enabled=True,
            loudness_tags_enabled=True,
            embed_artwork=True,
            artwork_max_dimension=3000,
            intake_check_schedule="every_15_minutes",
            recovery_max_bytes=60 * 1024**3,
        ),
        "roots": (MUSIC, ARCHIVE),
        "playlists": ("New Music",),
        "connected": ("plex", "kodi"),
        "room": "48 GB",
        "room_bytes": 48 * 1024**3,
        "help": lambda: None,
        "play": lambda _paths: None,
        "search": lambda _path: None,
    }
    return MenuContext(**(offered | values))


def hidden_controls(host: QWidget) -> dict[str, QWidget]:
    """An editor for every general choice, as Settings has one for each after the merge."""

    values = options(GENERAL, context())
    found: dict[str, QWidget] = {}
    for item in fields(InboxChoices):
        if item.name == "destination":
            continue
        value = getattr(GENERAL, item.name)
        control: QWidget
        if item.name == "check_time":
            control = QLineEdit(value, host)
        else:
            control = QComboBox(host)
            choices = ["on", "off"] if isinstance(value, bool) else [*values.get(item.name, ())]
            for choice in choices or [value]:
                control.addItem(str(choice), choice)
            chosen = ("on" if value else "off") if isinstance(value, bool) else value or ""
            control.setCurrentIndex(max(0, control.findData(chosen)))
        control.hide()
        found["intake_" + item.name] = control
    return found


@contextmanager
def inbox_window(
    monkeypatch: pytest.MonkeyPatch,
    place: Path,
    *,
    rules: Rules | None = None,
    service: Service | None = None,
    menus: Callable[[], MenuContext] = context,
    theme: str = "light",
    text: str = "medium",
) -> Iterator[Any]:
    """The whole window with menu and top bar. Nothing outside ``place`` is read or written."""

    from beatneat.application import inbox_rules
    from beatneat.ui import inbox_settings
    from beatneat.ui.app import build_main_window
    from beatneat.ui.main_window import MainWindow

    app = QApplication.instance()
    assert isinstance(app, QApplication)
    register_bundled_fonts()
    rules, service = rules or Rules(), service or Service()
    monkeypatch.setattr(inbox_rules, "InboxRules", lambda _sessions: rules)
    monkeypatch.setattr(inbox_settings, "context", lambda _window: menus())
    for name in ("inbox_page", "inbox_answers", "inbox_activity"):
        monkeypatch.setattr(f"beatneat.ui.{name}.read_covers", covers)
    for name in ("inbox_settings", "inbox_setup"):
        monkeypatch.setattr(f"beatneat.ui.{name}.folder_access", lambda _path: True)
    engine = create_database(place / "inventory.sqlite3")
    before = app.styleSheet()
    settings = UserSettings(
        theme=theme, font_size=text, intake_folders=[str(item.path) for item in rules.items]
    )
    window = build_main_window(
        app, settings, lambda: MainWindow(create_session_factory(engine), user_settings=settings)
    )
    window.review_page.intake_inbox.service = lambda: service
    try:
        yield window
    finally:
        window.close()
        window.deleteLater()
        app.setStyleSheet(before)
        engine.dispose()
