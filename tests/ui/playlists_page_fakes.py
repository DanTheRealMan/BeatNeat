"""The Playlists page with a made-up music program (0.9.11)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, ClassVar, cast

from tests.fake_playlists import FakePlaylists, FakePlaylistServer, sample_server
from tests.ui.plex_playlist_page import PlaylistService, playlist_page

from beatneat.application.playlist_contract import blocked
from beatneat.ui.playlists_page import PlaylistsPage
from beatneat.ui.write_confirmation import WriteConfirmationSpec


class FakeCopies:
    """The answers of ``library.playlists.export.*``. ``no_file`` and ``outside``: the titles of
    songs without a file, or outside the other program's folders. ``there``: files that exist."""

    REASONS: ClassVar = {
        "no_file": "BeatNeat knows no file for this song.",
        "outside": "Its file is outside the folders the other program knows.",
        "not_listed": "JRiver doesn't list this file. Import it in JRiver first.",
    }

    def __init__(self, server: FakePlaylistServer) -> None:
        self.server = server
        self.targets: list[dict[str, Any]] = [
            {"program": "kodi", "device": "Living room", "folder": "K:\\Lists", "blocked": None},
            {
                "program": "kodi",
                "device": "Attic",
                "folder": None,
                "blocked": {
                    "code": "no_playlist_folder",
                    "reason": "BeatNeat doesn't know where Attic keeps its playlists.",
                    "help": "Set the playlist folder of this device in Settings.",
                    "copy": False,
                },
            },
            {"program": "navidrome", "device": None, "folder": "D:\\Music", "blocked": None},
            {"program": "jriver", "device": None, "folder": None, "blocked": None},
        ]
        self.no_file: set[str] = set()
        self.outside: set[str] = set()
        self.not_listed: set[str] = set()
        # The playlists of JRiver with what they hold.
        self.jriver: dict[str, list[str]] = {}
        self.there: set[str] = set()
        self.files: dict[str, list[str]] = {}
        # What the next write answers instead: a status with its message.
        self.ends: tuple[str, str] | None = None
        self._looked: dict[str, dict[str, Any]] = {}
        # The copies that BeatNeat made before, and how the last night went.
        self.nights: list[dict[str, Any]] = []
        self.last_run: dict[str, Any] | None = None
        self.unreadable = False  # choices of the person that could not be read

    def invoke(self, step: str, values: dict[str, Any]) -> dict[str, Any]:
        if step == "targets":
            return {"formats": ["m3u8", "m3u", "pls", "xspf", "csv"], "targets": self.targets}
        return self._preview(values) if step == "preview" else self._execute(values)

    def nightly(self, step: str, values: dict[str, Any]) -> dict[str, Any]:
        """The answers of ``library.playlists.copies.list`` and ``.set``."""

        if step == "list":
            on = any(row["every_night"] for row in self.nights)
            return {
                "copies": [dict(row) for row in self.nights],
                "unreadable": self.unreadable,
                "schedule": {"start": "02:00", "end": "06:30"},
                "next_at": "2026-12-25T02:00:00+00:00" if on else None,
                "last_run": self.last_run,
            }
        (row,) = [row for row in self.nights if row["copy_id"] == values["copy_id"]]
        row["every_night"], self.unreadable = values["every_night"], False
        return dict(row)

    def _preview(self, values: dict[str, Any]) -> dict[str, Any]:
        read = self.server.invoke(
            "library.playlists.read", {"playlist": values["playlist"], "limit": 10_000}
        )
        row: dict[str, Any] = {
            "playlist": values["playlist"],
            "name": read["name"],
            "program": values["program"],
            "format": values.get("format", "m3u8"),
            "path": None,
            "copy_name": None,
            "written": 0,
            "left_out": [],
            "replaces": None,
            "confirmation_id": None,
        }
        if values["digest"] != read["digest"]:
            return {**row, "status": "blocked", "blocked": blocked("changed").document()}
        entries = {entry["entry"]: entry for entry in read["entries"]}
        order = values.get("order") or list(entries)
        written, left = [], []
        for place, name in enumerate(order, 1):
            entry = entries[name]
            reason = next(
                (why for why in self.REASONS if entry["title"] in getattr(self, why)), None
            )
            if reason is None:
                written.append(entry["title"])
                continue
            said = {key: entry[key] for key in ("entry", "title", "artist")}
            left.append({**said, "place": place, "reason": reason, "message": self.REASONS[reason]})
        found = {**row, "written": len(written), "left_out": left}
        if values["program"] == "jriver":
            name = values["name"]
            if name not in self.jriver:
                missing = blocked("copy_missing", name=name).document()
                return {**row, "status": "blocked", "blocked": missing}
            there = self.jriver[name]
            found |= {"copy_name": name, "replaces": {"songs": len(there)} if there else None}
        else:
            folder = values.get("folder") or "K:\\Lists"
            path = values.get("path") or f"{folder}\\{values['name']}.m3u8"
            replaces = {"size_bytes": 9, "changed_at": ""} if path in self.there else None
            found |= {"path": path, "replaces": replaces}
        key = f"{len(self._looked):032x}-look"
        self._looked[key] = {**found, "songs": written}
        return {**found, "status": "ready", "blocked": None, "confirmation_id": key}

    def _execute(self, values: dict[str, Any]) -> dict[str, Any]:
        looked = dict(self._looked[values["confirmation_id"]])
        songs = looked.pop("songs")
        if looked.pop("replaces") is not None and not values.get("replace"):
            raise ValueError("The file is there already. Say with replace that it may go.")
        if self.ends is not None:
            status, message = self.ends
            return {**looked, "status": status, "message": message, "help": ""}
        if looked["program"] == "jriver":
            self.jriver[looked["copy_name"]] = songs
        else:
            self.files[looked["path"]] = songs
        return {**looked, "status": "applied", "message": "Written.", "help": ""}


class PageService:
    """What the page's calls reach: the fake server, and when playlist files were last looked
    for. ``errors``: the operations (their last words) that fail, with their message."""

    def __init__(self, server: FakePlaylistServer) -> None:
        self.server = server
        self.copies: FakeCopies | None = FakeCopies(server)
        self.exported: list[tuple[str, dict[str, Any]]] = []
        self.checked_at: str | None = "2026-12-24T09:00:00+00:00"
        self.errors: dict[str, Exception] = {}
        self.writes_allowed = True
        self.before_call: Callable[[str], None] = lambda _operation: None

    @property
    def plex(self) -> FakePlaylists:
        return self.server.programs["plex"]

    def derived_writes_allowed(self) -> bool:
        return self.writes_allowed

    def named(self, step: str) -> list[dict[str, Any]]:
        return [values for name, values in self.server.calls if name.endswith(f".{step}")]

    def invoke(
        self, operation: str, arguments: dict[str, Any], *, controls: Any = None
    ) -> dict[str, Any]:
        self.before_call(operation)
        step = operation.rsplit(".", 1)[1]
        if ".export." in operation:
            if self.copies is None:
                raise ValueError(f"Unknown operation: {operation}")
            self.exported.append((step, dict(arguments)))
            if f"export.{step}" in self.errors:
                raise self.errors[f"export.{step}"]
            return self.copies.invoke(step, arguments)
        if ".copies." in operation:
            if f"copies.{step}" in self.errors:
                raise self.errors[f"copies.{step}"]
            return (self.copies or FakeCopies(self.server)).nightly(step, arguments)
        if step in self.errors:
            raise self.errors[step]
        if operation == "library.playlists.check.status":
            return {"last_checked_at": self.checked_at}
        return self.server.invoke(operation, arguments, controls=controls)


class Asked:
    """Answers every question with ``answer`` and keeps what was asked."""

    def __init__(self, *, answer: bool = True) -> None:
        self.answer = answer
        self.specs: list[WriteConfirmationSpec] = []

    def __call__(self, _parent: Any, spec: WriteConfirmationSpec) -> bool:
        self.specs.append(spec)
        return self.answer


def playlists_page(
    qtbot: Any,
    server: FakePlaylistServer | None = None,
    *,
    width: int = 1180,
    height: int = 860,
    build: PlaylistService | None = None,
    wait: bool = True,
    **options: Any,
) -> tuple[PlaylistsPage, PageService, Asked]:
    """The page as Tools shows it, with its list read."""

    service = PageService(server or sample_server())
    asked = options.pop("confirm", None) or Asked()
    recipes = build or PlaylistService()
    page = PlaylistsPage(
        lambda: cast("Any", service),
        build=lambda: playlist_page(qtbot, recipes)[0],
        confirm=asked,
        seed=options.pop("seed", lambda: 7),
        draw_delay=0,
        **{"ask_name": lambda _parent, name: f"{name} (arranged)", **options},
    )
    qtbot.addWidget(page)
    page.resize(width, height)
    if wait:  # otherwise the test shows it
        page.show()
        ready(qtbot, page)
    return page, service, asked


def ready(qtbot: Any, page: PlaylistsPage) -> None:
    """Until every step has ended and its picture stands."""

    def settled() -> bool:
        return (page._listed is not None or bool(page._list_problem)) and not (
            page._runner.busy or page._drawer.busy or page._drawing
        )

    qtbot.waitUntil(settled, timeout=20_000)


def open_named(qtbot: Any, page: PlaylistsPage, *names: str) -> None:
    listed = page._listed
    if listed is None:
        raise AssertionError("The list was not read.")
    found = {row["name"]: row["playlist"] for row in listed.playlists}
    page.open_playlists([found[name] for name in names])
    ready(qtbot, page)
