"""A stopped batch that moved songs before it wrote the playlists that name them (0.9.9).

The last file of a batch writes the lines of a playlist its songs share. When the program ended
before that, and the start-up recovery could not prove the state of the last file, the batch
stopped with its other songs under their new names and the playlist still naming the old ones.
Once the last file was settled, start-up (up to 0.9.8, or a later start) closed such a batch as
if nothing were wrong: the lines stayed broken, and no Undo of it worked any more.

``unwritten_playlists`` finds such a batch in the journals. ``UnwrittenPlaylists.lines`` reads
the playlists and says which places they name. Then:

* they name the old places: the songs go back, as the recovery of an interrupted batch does
  (``bulk_file_recovery``), or by the batch's Undo in Activity (``stopped_batch_undo``). Only
  that Undo when Plex or Navidrome is connected (``servers_with_history``): it takes the songs'
  plays, ratings and playlist places there along, which needs the server's answer, and a start
  never waits for one;
* they name the new places, or no song of the batch (someone corrected them, or the playlist is
  gone): nothing is wrong, and the batch is closed;
* anything else waits for a person: the batch keeps its entry in Needs you.

Example: a batch of three songs stopped at the third. Songs 1 and 2 have new names and
"Mix.m3u8" lists all three by their old ones. The next start puts songs 1 and 2 back.

Nothing here writes a file.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Final

from beatneat.application.companion_files import CompanionFileError, path_present
from beatneat.application.media_server_settings import navidrome_reads_first
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    MetadataMutationReceipt,
    receipt_from_event,
)
from beatneat.application.mutation_plan import MutationManifest, deserialize_mutation_manifest
from beatneat.application.playlist_file_updates import MAX_PLAYLIST_BYTES, PlaylistEdit
from beatneat.application.plex_nfo_planning import read_sidecar_file
from beatneat.config import UserSettings
from beatneat.db.file_transaction_repository import FileTransactionEvent, FileTransactionEventStore
from beatneat.db.models import ReviewExecutionSnapshotModel
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.domain.playlist_files import (
    PlaylistFormatError,
    playlist_path_key,
    rewrite_playlist,
)

_SHARED: Final = '"playlist_bulk_undo"'
_NAMED: Final = 3


class PlaylistLines(Enum):
    """Which places the playlists name for the songs a stopped batch moved."""

    RIGHT = "right"
    OLD = "old"
    MIXED = "mixed"
    UNREAD = "unread"


@dataclass(frozen=True, slots=True)
class UnwrittenPlaylists:
    """The songs a stopped batch moved, oldest write first, and the playlist changes that would
    have followed them. ``complete``: whether every file of the batch says which it had.
    ``servers``: the media servers that may know the songs by their new names (see
    :func:`servers_with_history`); with one, only the batch's Undo puts the songs back."""

    receipts: tuple[MetadataMutationReceipt, ...]
    edits: tuple[PlaylistEdit, ...]
    complete: bool
    servers: tuple[str, ...] = ()

    def lines(self) -> PlaylistLines:
        """Read the playlists (each at most once) and compare them with the songs' places."""

        moved: dict[Path, Path | None] = {
            receipt.source_path: receipt.target_path
            for receipt in self.receipts
            if playlist_path_key(receipt.source_path) != playlist_path_key(receipt.target_path)
        }
        if not moved:
            return PlaylistLines.RIGHT
        if not self.complete:
            return PlaylistLines.UNREAD
        taken_along = {
            playlist_path_key(move.source.path)
            for receipt in self.receipts
            for move in receipt.manifest.companions
            if not move.copy
        }
        found = {
            PlaylistLines.OLD
            if playlist_path_key(edit.path) in taken_along
            else _lines_of(edit, moved)
            for edit in {playlist_path_key(edit.path): edit for edit in self.edits}.values()
        }
        for state in (PlaylistLines.UNREAD, PlaylistLines.MIXED):
            if state in found:
                return state
        named = {state for state in found if state is not None}
        if len(named) > 1:
            return PlaylistLines.MIXED
        return named.pop() if named else PlaylistLines.RIGHT

    def undo_refusal(self) -> str | None:
        """Why the batch's Undo would leave wrong lines behind, or None when it helps."""

        lines = self.lines()
        if lines is PlaylistLines.OLD or not self.complete:
            return None
        if lines is PlaylistLines.UNREAD:
            return (
                f"{self._playlists()} could not be read, so BeatNeat can't tell which songs it "
                "names. Try again when it can be read."
            )
        if lines is PlaylistLines.MIXED:
            return (
                f"{self._playlists()} already names some of these songs at their new places. "
                "Correct the playlist first: with every line at the new places, the next start "
                "closes this batch; with every line at the old ones, you can undo it."
            )
        return (
            f"{self._playlists()} names no song at its old place any more, so nothing has to go "
            "back. The next start of BeatNeat closes this batch."
        )

    def detail(self) -> str:
        """What the person reads in Needs you. No file is read."""

        count = len(self.receipts)
        songs = "1 song has its new name" if count == 1 else f"{count:,} songs have their new names"
        stopped = (
            f"This batch stopped before it updated {self._playlists()}. {songs}, and the playlist "
            "can still name the old ones."
        )
        if self.servers:
            names = " and ".join(self.servers)
            running = "is" if len(self.servers) == 1 else "are"
            return (
                f"{stopped} Undo the batch in Activity while {names} {running} running, so the "
                "songs keep their plays, ratings and playlist places there. BeatNeat leaves this "
                f"to you, because it doesn't wait for {names} when it starts. You can also "
                "correct the playlist yourself: then the next start closes this entry."
            )
        return (
            f"{stopped} BeatNeat puts the songs back at its next start, unless a song or the "
            "playlist changed since. You can also undo the batch in Activity, or correct the "
            "playlist yourself: then the next start closes this entry."
        )

    def _playlists(self) -> str:
        names = list(dict.fromkeys(edit.path.name for edit in self.edits))
        if not names:
            return "a playlist"
        shown = ", ".join(f"“{name}”" for name in names[:_NAMED])
        more = len(names) - _NAMED
        return f"{shown} and {more:,} more" if more > 0 else shown


def servers_with_history(
    receipts: Sequence[MetadataMutationReceipt], settings: UserSettings
) -> tuple[str, ...]:
    """The connected media servers whose history of these songs an Undo of them looks after.

    Either may have read the new names since the batch stopped. Plex then holds the plays,
    ratings and playlist places on new items, and the Undo records them before a song moves
    (``automation/plex_playlist_operations``). Navidrome must have read the last move before the
    tags change again (``media_server_settings.navidrome_reads_first``). Reads the settings only,
    never a server.
    """

    found = []
    if settings.plex_enabled and (
        settings.plex_playlist_carry or settings.plex_rename_user_data_carry == "carry"
    ):
        found.append("Plex")
    if any(
        navidrome_reads_first(settings.media_server_navidrome, receipt.target_path)
        for receipt in receipts
    ):
        found.append("Navidrome")
    return tuple(found)


def unwritten_playlists(
    written: Sequence[FileTransactionEvent],
    others: Sequence[tuple[object, FileTransactionEvent | None]],
    files: FileTransactionEventStore,
) -> UnwrittenPlaylists | None:
    """The playlist changes a settled batch never made for songs it moved, or None.

    ``written``: the last event of each file that is written and not put back. ``others``: every
    other file's saved plan (its manifest ID) and its last event, None when it never started.
    Reads the journal and, for such a batch, the settings; a batch without a shared playlist
    costs a look at its receipts.
    """

    if not any(_SHARED in str(event.payload.get("manifest_document")) for event in written):
        return None
    receipts = tuple(receipt_from_event(event, verify_current_files=False) for event in written)
    if not any(receipt.manifest.playlist_bulk_undo for receipt in receipts):
        return None
    edits: list[PlaylistEdit] = []
    complete = True
    for manifest_id, event in others:
        manifest = _manifest(manifest_id, event, files)
        if manifest is None:
            complete = False
        else:
            edits.extend(manifest.playlist_edits)
    if complete and not edits:
        return None
    with files.session_factory() as session:
        settings = UserSettingsRepository(session).read()
    return UnwrittenPlaylists(
        receipts, tuple(edits), complete, servers_with_history(receipts, settings)
    )


def _manifest(
    manifest_id: object, event: FileTransactionEvent | None, files: FileTransactionEventStore
) -> MutationManifest | None:
    document = None if event is None else event.payload.get("manifest_document")
    if not isinstance(document, str) and isinstance(manifest_id, str):
        # A file that never started has no journal; Review saved its plan.
        with files.session_factory() as session:
            snapshot = session.get(ReviewExecutionSnapshotModel, manifest_id)
            document = None if snapshot is None else snapshot.manifest_document
    return deserialize_mutation_manifest(document) if isinstance(document, str) else None


def _lines_of(edit: PlaylistEdit, moved: Mapping[Path, Path | None]) -> PlaylistLines | None:
    """The places one playlist names now; None when it names none of the moved songs."""

    try:
        if not path_present(edit.path):
            # Gone only when its library folder answers.
            return None if edit.library_root.is_dir() else PlaylistLines.UNREAD
        snapshot, data = read_sidecar_file(edit.path, maximum_bytes=MAX_PLAYLIST_BYTES)
    except (CompanionFileError, MetadataMutationError, OSError):
        return PlaylistLines.UNREAD
    original, now = edit.original.identity, snapshot.identity
    if (now.size_bytes, now.sha256_hex) == (original.size_bytes, original.sha256_hex):
        return None if edit.rewrite(data, moved) is None else PlaylistLines.OLD
    back: dict[Path, Path | None] = {
        target: source for source, target in moved.items() if target is not None
    }
    if {playlist_path_key(path) for path in moved} & {playlist_path_key(path) for path in back}:
        # One song took another's old name, so an edited line can mean either.
        return PlaylistLines.MIXED
    try:
        old, new = (
            rewrite_playlist(
                edit.path,
                data,
                places,
                report_unsupported=True,
                form=edit.kodi,
                encoding=edit.encoding,
            )
            is not None
            for places in (moved, back)
        )
    except PlaylistFormatError:
        return PlaylistLines.UNREAD
    if old and new:
        return PlaylistLines.MIXED
    if old:
        return PlaylistLines.OLD
    return PlaylistLines.RIGHT if new else None


__all__ = [
    "PlaylistLines",
    "UnwrittenPlaylists",
    "servers_with_history",
    "unwritten_playlists",
]
