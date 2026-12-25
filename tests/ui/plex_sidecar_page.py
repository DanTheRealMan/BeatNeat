"""The Plex music sidecars page with a made-up service (0.9.9)."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from beatneat.application.mutation_plan import PathIdentity
from beatneat.application.plex_nfo_planning import NfoFileSnapshot
from beatneat.ui.plex_sidecars_page import PlexSidecarsPage
from beatneat.ui.write_confirmation import WriteConfirmationSpec

FOLDER = Path("Library") / "Mara Quill" / "Harbor Lights"
TRACK = FOLDER / "01 Lantern Song.mp3"
ALBUM_FILE = FOLDER / "album.nfo"
ARTIST_FILE = FOLDER.parent / "artist.nfo"
RELEASE = "217834ac-14eb-4561-85f7-fe5787888721"
GROUP = "f34db806-6a89-4957-9ffa-dcc2a271ccc2"
CREDIT = "a4f98d26-4e07-4bc5-a42b-08092930f33a"
ALBUM_XML = f"""<?xml version='1.0' encoding='utf-8'?>
<album>
  <title>Harbor Lights</title>
  <musicbrainzalbumid>{RELEASE}</musicbrainzalbumid>
  <musicbrainzreleasegroupid>{GROUP}</musicbrainzreleasegroupid>
  <albumArtistCredits>
    <artist>Mara Quill</artist>
    <musicBrainzArtistID>{CREDIT}</musicBrainzArtistID>
  </albumArtistCredits>
</album>
"""
ARTIST_XML = "<artist><name>Mara Quill</name><sortname>Quill, Mara</sortname></artist>"
# What another program wrote: another title, no release ID, and a field BeatNeat doesn't write.
OLD_XML = (
    "<album><title>Harbour Lights</title><year>2019</year>"
    f"<musicbrainzreleasegroupid>{GROUP}</musicbrainzreleasegroupid>"
    "<albumArtistCredits><artist>Mara Quill</artist></albumArtistCredits></album>"
)


def snapshot(path: Path, size: int = 311) -> dict[str, Any]:
    """The evidence as the program itself writes it."""

    identity = PathIdentity(path.absolute(), size, 1_760_000_000_000_000_000, "c" * 64)
    return NfoFileSnapshot(identity, 1, 2).document()


class SidecarService:
    """Answers like the real operations, and keeps the calls. ``existing`` is the text there."""

    def __init__(self, *, existing: str | None = None, tracks: int = 14) -> None:
        self.existing = existing
        self.tracks = tracks
        self.size = 311
        self.errors: dict[str, str] = {}
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.on_call: Callable[[str], None] = lambda _name: None
        self.plex: dict[str, Any] = {}

    def derived_writes_allowed(self) -> bool:
        return True

    def named(self, name: str) -> list[dict[str, Any]]:
        return [values for called, values in self.calls if called == f"plex.nfo.{name}"]

    def _proposal(self, kind: str) -> dict[str, Any]:
        path, xml = (ALBUM_FILE, ALBUM_XML) if kind == "album" else (ARTIST_FILE, ARTIST_XML)
        there = self.existing if kind == "album" else None
        action = "create" if there is None else "unchanged" if there == xml else "replace"
        return {
            "kind": kind,
            "path": str(path),
            "action": action,
            "existing": None if there is None else snapshot(path, self.size),
            "scope_track_count": self.tracks,
            "sha256": "d" * 64,
            "xml": xml,
        }

    def invoke(
        self, operation: str, arguments: Mapping[str, Any], *, controls: Any = None
    ) -> dict[str, Any]:
        name = operation.removeprefix("plex.nfo.")
        values = dict(arguments)
        self.calls.append((operation, values))
        self.on_call(name)
        if name in self.errors:
            raise ValueError(self.errors[name])
        if name == "audit":
            proposal = self._proposal(values["kind"])
            there = self.existing if values["kind"] == "album" else None
            return {"status": "review", **proposal, "existing_xml": there}
        if name == "preview":
            self.planned = values["kind"]
            return {"status": "ready", "confirmation_id": "e" * 32, **self._proposal(self.planned)}
        proposal = self._proposal(getattr(self, "planned", "album"))
        if name == "execute":
            self.before, self.existing = self.existing, ALBUM_XML
            return {
                "status": "committed",
                "operation_id": "f" * 32,
                "path": proposal["path"],
                "action": "create" if self.before is None else "replace",
            }
        if name == "undo":
            self.existing = self.before
            return {
                "status": "undone",
                "path": proposal["path"],
                "action": "create" if self.before is None else "replace",
            }
        assert name == "check"
        return self.plex


def sidecar_page(
    qtbot: Any,
    service: Any,
    *,
    answer: bool = True,
    track: Path | None = TRACK,
    size: tuple[int, int] = (1200, 860),
    enabled: Callable[[], bool] = lambda: True,
) -> tuple[PlexSidecarsPage, list[WriteConfirmationSpec]]:
    """The page after its check, and the confirmations it asked (answered with ``answer``)."""

    asked: list[WriteConfirmationSpec] = []

    def confirm(_page: Any, spec: WriteConfirmationSpec) -> bool:
        asked.append(spec)
        return answer

    page = PlexSidecarsPage(lambda: service, enabled=enabled, confirm=confirm)
    qtbot.addWidget(page)
    page.resize(*size)
    page.show()
    page.open_for(track)
    settle(qtbot, page)
    return page, asked


def settle(qtbot: Any, page: PlexSidecarsPage) -> None:
    qtbot.waitUntil(lambda: not page._runner.busy, timeout=5_000)
    qtbot.wait(1)
    qtbot.waitUntil(lambda: not page._runner.busy, timeout=5_000)


def cells(page: PlexSidecarsPage) -> list[tuple[str, ...]]:
    """The visible columns of the fields table."""

    table = page.table
    shown = [column for column in range(4) if not table.isColumnHidden(column)]
    rows = []
    for row in range(table.rowCount()):
        items = [table.item(row, column) for column in shown]
        rows.append(tuple("" if item is None else item.text() for item in items))
    return rows
