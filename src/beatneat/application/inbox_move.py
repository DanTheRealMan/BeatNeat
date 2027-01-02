"""Move the finished songs of an Inbox folder into the library (0.9.13).

A Rename does the work: the same names, records, recovery after a stop and Undo. Only two things
differ. The new name is below another folder than the old one, also on another drive. And every
write rests on the folder's permission, which is asked in the transaction that records the move.

Cover, booklet, lyrics and log go with the last song of their album. Then the empty album folder
goes, never the Inbox folder itself.
"""

from __future__ import annotations

import stat
import sys
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any, Final, Literal

from sqlalchemy.orm import Session

from beatneat.application import inbox_rules
from beatneat.application.companion_files import (
    TRACK_COMPANION_SUFFIXES,
    CompanionFileError,
    folder_paths,
    is_album_companion,
    is_audio_name,
)
from beatneat.application.cue_sheets import CueSheetPlan
from beatneat.application.filename_rename import (
    FilenameRenameError,
    FilenameRenameMember,
    FilenameRenamePlan,
    FilenameRenamePreview,
    FilenameRenameReceipt,
    FilenameRenameService,
    FilenameRenameSkip,
    InboxCopy,
    InboxOrigin,
    _album_key,
    _single_album,
    _with_own_id,
)
from beatneat.application.folder_rest_plan import album_folder, is_system_name, path_key
from beatneat.application.intake_inbox import is_manual_lane
from beatneat.application.library_boundaries import available_mutation_roots
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    _assert_no_reparse_components,
)
from beatneat.application.path_readiness import settings_backup_root
from beatneat.application.standing_permission import PermissionRefusedError
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.db.inventory_path_history import left_folder
from beatneat.db.repositories import InventoryRepository, RootRepository
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.domain.inbox import InboxGrant

ENDED: Final = "This Inbox folder has no permission for this any more. Nothing was moved."
OTHER_PLAN: Final = "This plan is not from this Inbox folder. Nothing was moved."
STAYS: Final = "This Inbox folder is set to leave its songs where they are."
NO_RECOVERY: Final = "Choose a recovery folder in Settings first. Nothing was moved."
NOT_SAVED: Final = "The folder for finished songs is not one of your music folders any more."
NOT_THERE: Final = "The folder for finished songs can't be reached now."
INSIDE: Final = "Finished songs can't go to a folder inside an Inbox folder."
IN_RECOVERY: Final = "Finished songs can't go to the recovery folder or a folder around it."
CUE_ALBUM: Final = "The album waits, because its cue sheet names its files."


class InboxMove:
    """Plan, do and undo the last step of a song's way through the Inbox."""

    def __init__(self, session_factory: SessionFactory) -> None:
        self._sessions = session_factory

    def preview(
        self,
        paths: Sequence[Path],
        *,
        destination: Path,
        grant: InboxGrant,
        replaces: InboxCopy | None = None,
        beside: Path | None = None,
        inbox_fields: Mapping[str, Sequence[str]] | None = None,
    ) -> FilenameRenamePreview:
        """The new names below ``destination``, and the songs that have to wait with the reason.
        Reads only.

        For ``application/inbox_copies``: ``replaces`` is the library copy that goes after this
        move, ``beside`` one that stays, so that the song gets a number when it would get its
        name."""

        settings = self._settings()
        origin = replace(_origin(grant), replaces=replaces)
        place = self._destination(destination, settings, grant)
        songs = tuple(Path(path).absolute() for path in paths)
        inboxes = [Path(folder).absolute() for folder in settings.intake_folders]
        if any(_inbox_of(song, inboxes) != path_key(origin.folder) for song in songs):
            raise FilenameRenameError("Every song has to be in this Inbox folder.")
        held = _held_by_cue_sheets(songs, settings)
        ready = tuple(song for song in songs if song not in held)
        waiting = tuple(FilenameRenameSkip(song, song, reason) for song, reason in held.items())
        backup = settings_backup_root(settings)
        if backup is None:
            raise FilenameRenameError(NO_RECOVERY)
        if not ready:
            plan = FilenameRenamePlan(
                "",
                settings.naming_template,
                settings.include_disc_when_single,
                backup.absolute(),
                (),
                inbox=origin,
            )
            return FilenameRenamePreview(_with_own_id(plan), len(songs), 0, waiting)
        service = FilenameRenameService(
            self._sessions,
            inbox=origin,
            destination=place,
            beside=beside,
            inbox_fields=inbox_fields,
        )
        while True:
            found = service.preview(
                ready,
                naming_template=settings.naming_template,
                include_disc_when_single=settings.include_disc_when_single,
                backup_root=backup,
                include_playlist_files=True,
                move_folder_rest=True,
            )
            locked = _read_only(found.plan.members)
            if not locked:
                break
            waiting += tuple(
                FilenameRenameSkip(member.source.path, member.target_path, reason)
                for member, reason in locked
            )
            stay = {member.source.path for member, _reason in locked}
            ready = tuple(song for song in ready if song not in stay)
            if not ready:
                return FilenameRenamePreview(
                    _with_own_id(replace(found.plan, members=(), folder_rest=None)),
                    len(songs),
                    0,
                    (*waiting, *found.skipped),
                )
        return replace(found, requested_count=len(songs), skipped=(*waiting, *found.skipped))

    def execute(
        self, plan: FilenameRenamePlan, *, confirmation_id: str, grant: InboxGrant
    ) -> FilenameRenameReceipt:
        """Do exactly this plan. The permission is asked in the transaction that records it:
        without it nothing is recorded and nothing moves."""

        origin = _origin(grant)
        if plan.inbox is not None:
            origin = replace(origin, replaces=plan.inbox.replaces)
        if plan.inbox != origin or not plan.members:
            raise FilenameRenameError(OTHER_PLAN)
        settings = self._settings()
        for root in {member.library_root for member in plan.members}:
            if path_key(self._destination(root, settings, grant)) != path_key(root):
                raise FilenameRenameError(OTHER_PLAN)
        if plan.backup_root != settings_backup_root(settings):
            raise FilenameRenameError("The recovery folder changed. Nothing was moved.")
        songs = tuple(member.source.path for member in plan.members)
        if held := _held_by_cue_sheets(songs, settings):
            raise FilenameRenameError(next(iter(held.values())))
        if locked := _read_only(plan.members):
            raise FilenameRenameError(locked[0][1])

        def allowed(session: Session, _operation_id: str) -> None:
            if not inbox_rules.holds(grant, session):
                raise PermissionRefusedError(ENDED)

        return FilenameRenameService(self._sessions, inbox=origin).execute(
            plan, confirmation_id=confirmation_id, on_intent=allowed
        )

    def settle(self, plan_id: str) -> FilenameRenameReceipt | Literal[False] | None:
        """What became of the move with this durable intent. One that waits for a drive or a file in
        use is settled here as soon as that can be, so the next check goes on without a new start.
        """
        from beatneat.application import recovery_availability
        from beatneat.application.filename_playlist_recovery import (
            recover_interrupted_filename_playlists,
        )

        if len(plan_id) != 64:
            return False
        event = self._standing(plan_id)
        if (
            event
            and event.event_type not in {"COMMITTED", "ROLLED_BACK", "RECOVERY_REQUIRED"}
            and not recovery_availability.is_running(event.operation_id)
        ):
            with recovery_availability.settling, recovery_availability.recovery_run():
                recover_interrupted_filename_playlists(self._sessions, only=event.operation_id)
            event = self._standing(plan_id)
        if not event:
            return event
        if event.transaction_kind == "filename_undo":
            return None if event.event_type == "COMMITTED" else False
        if event.event_type == "ROLLED_BACK":
            return None
        if event.event_type != "COMMITTED":
            return False
        operation = event.operation_id
        try:
            result = self.receipt(operation)
            self.require_undo(operation)
        except (ValueError, RuntimeError, OSError):
            return False
        return result if result.plan.plan_id == plan_id else False

    def _standing(self, plan_id: str) -> Any | Literal[False] | None:
        """The newest event of this plan that still counts. None: it never began."""
        from sqlalchemy import func, select

        from beatneat.db.models import FilenameRenameEventModel as Event

        with self._sessions() as session:
            entries = session.execute(
                select(Event.operation_id, Event.transaction_kind, Event.event_type)
                .where(func.json_extract(Event.payload_document, "$.plan_id") == plan_id)
                .order_by(Event.sequence)
            ).all()
        # An Undo that was rolled back changed nothing, so what came before it still counts.
        refused = {
            entry.operation_id
            for entry in entries
            if (entry.transaction_kind, entry.event_type) == ("filename_undo", "ROLLED_BACK")
        }
        standing = [entry for entry in entries if entry.operation_id not in refused]
        return standing[-1] if standing else False if entries else None

    def undo(self, operation_id: str) -> FilenameRenameReceipt:
        """Bring the songs back into the Inbox folder, with the files that went along. Its album
        folder is made again. This needs no permission: a person asked for it."""

        self.receipt(operation_id)
        return FilenameRenameService(self._sessions).undo(operation_id)

    def require_undo(self, operation_id: str) -> None:
        """Say why the songs can't go back now. Reads only."""

        service = FilenameRenameService(self._sessions)
        service.require_undo_layout(service.preview_undo(operation_id))

    def receipt(self, operation_id: str) -> FilenameRenameReceipt:
        """What a finished move did."""

        found = FilenameRenameService(self._sessions).committed_receipt(operation_id)
        if found.plan.inbox is None:
            raise FilenameRenameError("These songs did not come from an Inbox folder.")
        return found

    def _settings(self) -> UserSettings:
        with self._sessions() as session:
            return UserSettingsRepository(session).load()

    def _destination(self, folder: Path, settings: UserSettings, grant: InboxGrant) -> Path:
        """The saved music folder that takes the songs, as it is saved."""

        if not grant.choices.move:
            raise FilenameRenameError(STAYS)
        place = Path(folder).absolute()
        chosen = grant.choices.destination
        if chosen is not None and path_key(chosen.absolute()) != path_key(place):
            raise FilenameRenameError(OTHER_PLAN)
        if not any(
            path_key(Path(root)) == path_key(grant.folder) for root in settings.intake_folders
        ):
            raise FilenameRenameError("This folder is not one of your Inbox folders any more.")
        with self._sessions() as session:
            roots = RootRepository(session).list_roots()
        # The grant binds a separate source folder. Only destinations are music roots.
        if not grant.folder.is_dir():
            raise FilenameRenameError(OTHER_PLAN)
        _assert_no_reparse_components(grant.folder)
        saved = {path_key(root.path.absolute()): root.path.absolute() for root in roots}
        if path_key(place) not in saved:
            raise FilenameRenameError(NOT_SAVED)
        if is_manual_lane(place, settings.intake_folders):
            raise FilenameRenameError(INSIDE)
        backup = settings_backup_root(settings)
        if backup is not None and (_holds(backup, place) or _holds(place, backup)):
            raise FilenameRenameError(IN_RECOVERY)
        there = {path_key(root) for root in available_mutation_roots(roots, settings)}
        try:
            _assert_no_reparse_components(place)
            reachable = path_key(place) in there and place.is_dir()
        except (MetadataMutationError, OSError) as error:
            raise FilenameRenameError(NOT_THERE) from error
        if not reachable:
            raise FilenameRenameError(NOT_THERE)
        return saved[path_key(place)]


def _origin(grant: InboxGrant) -> InboxOrigin:
    return InboxOrigin(grant.folder.absolute(), grant.id, keep_empty=not grant.choices.remove_empty)


def _inbox_of(song: Path, inboxes: Iterable[Path]) -> str | None:
    """The Inbox folder a song belongs to: the innermost one around it."""

    around = [path_key(folder) for folder in inboxes if song != folder and _holds(folder, song)]
    return max(around, key=lambda folder: len(Path(folder).parts), default=None)


def _holds(folder: Path, path: Path) -> bool:
    return Path(path_key(path)).is_relative_to(path_key(folder))


def _held_by_cue_sheets(songs: Iterable[Path], settings: UserSettings) -> dict[Path, str]:
    """The songs that wait because a cue sheet names one of their album, as Full Auto is set."""

    if settings.full_auto_cue_sheets != "review":
        return {}
    songs = tuple(songs)
    sheets = CueSheetPlan()
    held: dict[Path, str] = {}
    for song in songs:
        if (reason := sheets.reason(song)) is not None:
            held[song] = reason
    albums = {album_folder(song) for song in held}
    return {
        song: held.get(song, CUE_ALBUM)
        for song in songs
        if song in held or album_folder(song) in albums
    }


def _read_only(
    songs: Iterable[FilenameRenameMember],
) -> list[tuple[FilenameRenameMember, str]]:
    """The songs whose old place Windows would not clear, so that they would be in both."""

    if sys.platform != "win32":
        return []
    found = []
    for song in songs:
        for path in (song.source.path, *(move.source.path for move in song.companions)):
            try:
                locked = not path.lstat().st_mode & stat.S_IWRITE
            except OSError:
                locked = False
            if locked:
                found.append((song, f"{path.name} is read-only."))
                break
    return found


def songs_of_own_folders(
    songs: Sequence[FilenameRenameMember], inbox: Path, factory: SessionFactory
) -> tuple[FilenameRenameMember, ...]:
    """The songs whose old folder is their album's own, so that what else is in it goes along.

    A folder in an Inbox can have any name. What counts is what was in it: songs of one album, and
    every song that left it before went to where these go. The Inbox folder itself, and a folder
    that holds a music folder or another Inbox folder, is never an album's own."""

    groups: dict[Path, list[FilenameRenameMember]] = {}
    for song in songs:
        groups.setdefault(album_folder(song.source.path), []).append(song)
    found: list[FilenameRenameMember] = []
    with factory() as session:
        settings = UserSettingsRepository(session).load()
        places = [root.path for root in RootRepository(session).list_roots()]
        places += [Path(place) for place in settings.intake_folders]
        inventory = InventoryRepository(session)
        for folder, group in groups.items():
            targets = {path_key(album_folder(song.target_path)) for song in group}
            if (
                path_key(folder) == path_key(inbox)
                or not _holds(inbox, folder)
                or any(_holds(folder, place) for place in places)
                or len(targets) != 1
                or not _single_album(
                    {_album_key(inventory.get_by_path(song.source.path)) for song in group}
                )
                or any(
                    path_key(album_folder(now)) not in {path_key(folder), *targets}
                    for before, now in left_folder(session, folder)
                    if path_key(album_folder(before)) == path_key(folder)
                )
                or not (settings.move_folder_rest or _only_songs(folder, group))
                or not _without_links(folder)
            ):
                continue
            found.extend(group)
    return tuple(found)


def _only_songs(folder: Path, songs: Sequence[FilenameRenameMember]) -> bool:
    """Whether nothing but the songs, their lyrics and the album's pictures is in the folder."""

    places = {folder, *(song.source.path.parent for song in songs)}
    try:
        return all(
            path in places
            or is_audio_name(path)
            or is_album_companion(path)
            or is_system_name(path.name)
            or path.suffix.casefold() in TRACK_COMPANION_SUFFIXES
            for place in places
            for path in folder_paths(place)
        )
    except (CompanionFileError, OSError):
        return False


def _without_links(folder: Path) -> bool:
    try:
        _assert_no_reparse_components(folder)
    except (MetadataMutationError, OSError):
        return False
    return True


__all__ = ["InboxMove", "songs_of_own_folders"]
