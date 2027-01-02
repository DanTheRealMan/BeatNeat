"""What happens when a song that arrived is already in the library (0.9.13).

``decide`` says which copy stays. It ranks them the way Duplicates does and leaves everything
doubtful to a person. ``merged`` says whose tags the song gets, before its one write.
``InboxCopies`` then puts the song in the place of the library copy, or takes it away:

* **Another name:** the song is filed first. Then Duplicates removes the library copy, so that its
  plays, rating and playlist places go to the song. Can't they go along, the song goes back to the
  Inbox folder and a person decides.
* **The same name:** the library copy goes to the recovery folder first, and the song takes its
  name. The path stays, so playlists and media servers keep what they have.

Both ways keep a record in the journal of their first write. After a stop ``recover`` finishes what
was decided, or it puts both songs back where they were. Nothing is ever deleted for good.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Literal, Protocol

from sqlalchemy import exists, func, or_, select, true
from sqlalchemy.orm import Session, aliased

from beatneat.application import inbox_rules
from beatneat.application.companion_files import path_present
from beatneat.application.duplicate_recycle import removal_destination
from beatneat.application.filename_rename import (
    INBOX_COPY,
    FilenameRenameError,
    FilenameRenamePlan,
    FilenameRenameReceipt,
    InboxCopy,
    _with_own_id,
)
from beatneat.application.folder_rest_plan import album_folder, path_key
from beatneat.application.inbox_move import ENDED, InboxMove
from beatneat.application.look_alikes import ChosenFile, ChosenGroup
from beatneat.application.metadata_mutation import capture_file_identity, capture_source_identity
from beatneat.application.move_folders import MoveFolders, is_away
from beatneat.application.removal_playlists import (
    RemovalPlaylistBatch,
    preview_playlist_removal,
)
from beatneat.application.standing_permission import PermissionRefusedError, running_grant
from beatneat.audio.user_frames import read_user_frames
from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore, payload_path
from beatneat.db.engine import SessionFactory
from beatneat.db.inventory_path_history import places_since
from beatneat.db.models import (
    DuplicateRecoveryEventModel,
    FilenameRenameEventModel,
    FingerprintModel,
    InventoryRecordModel,
)
from beatneat.db.repositories import RootRepository, normalize_path
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.domain.duplicate_copies import (
    REQUIRED_PROOF_KINDS,
    TIE_BREAK_CRITERIA,
    CopyFacts,
    ProofKind,
    durations_agree,
    rank_copies,
    ranked_as,
    unproven_replacement,
)
from beatneat.domain.inbox import CopyTags, InboxChoices, InboxGrant
from beatneat.domain.user_frames import USER_FRAME_SUFFIXES, plan_user_frames
from beatneat.logging import diagnostic_event
from beatneat.platform_paths import managed_path

if TYPE_CHECKING:
    from beatneat.application.duplicate_copies import AuditSettings
    from beatneat.domain.audio_quality import LossyOrigin

type CopyResult = Literal["new", "ask", "replace", "leave", "both"]
type CopyReason = Literal[
    "",
    "no_copy",  # nothing in the library sounds like it
    "your_choice",  # the setting says so
    "better",  # the new song is the better copy
    "not_better",  # the library copy is as good, or better
    "second_format",  # Duplicates keeps the best lossless and the best smaller file
    "several_copies",
    "weak_proof",
    "other_length",
    "length_unknown",
    "damaged",
    "not_checked",
    "lossless_for_lossy",
    "whole_album",
    "other_album",  # Duplicates keeps copies of different albums
    "same_name",
    "other_song",  # the same sound, but another place on the album, or another version
    "sound_changed",
    "unclear",  # nobody can say which one is better
    "recycle_bin",
    "recovery_full",
    "old_stars",  # a player's rating or plays are only in the library copy
    "new_stars",  # a player's rating or plays are only in the new song
    "cannot_go_along",  # plays, a rating or a playlist place has no way to the new song
    "copy_changed",  # the library copy is not the one that was compared
]

# The integrity classes that show something wrong, and those that show nothing at all.
_DAMAGED: Final = frozenset({"fail", "damaged", "repairable"})
_NOT_CHECKED: Final = frozenset({"not_checked", "outdated"})
# These belong to the sound of the new file, so nothing of the old one is kept.
_MEASURED: Final = frozenset({"bpm", "initial_key"})
_LOUDNESS: Final = ("replaygain_", "r128_", "loudness")
# What the person gave to the song. Only the library copy has it.
_YOURS: Final = frozenset({"rating", "play_count"})
_COVER: Final = "cover"
# How far back a start looks for a step that was cut off.
_LOOK_BACK: Final = timedelta(days=30)

# A removal writes these down before it touches its file, so an entry without all of them never did.
_PROVEN_COPY: Final = frozenset(
    {
        "managed_removal_intent",
        "recovery_path",
        "recovery_sha256",
        "size_bytes",
        "modified_time_ns",
    }
)
# In the record of a song that went because its library copy stays: that copy.
INBOX_LEFT: Final = "inbox_song_left"

CHANGED: Final = "The library copy changed. Nothing was removed."
RECYCLE_BIN: Final = "The Windows recycle bin promises no Undo."
NOT_BACK: Final = "The file couldn't come back. It is in the recovery folder."
NO_LONGER_THERE: Final = (
    "The other file is no longer in the recovery folder, so this can't be undone."
)
FULL: Final = "The recovery folder has no room for this. Nothing was removed."
RATED: Final = (
    "The file that would go holds a rating or plays from a player, and the other one doesn't."
)


@dataclass(frozen=True, slots=True)
class LibraryCopy:
    """A song of the library that is the same recording, and how that is known."""

    facts: CopyFacts
    proof: ProofKind = "same_fingerprint"
    # How many songs its album has in the library, and for how many of them a copy arrived.
    album_songs: int = 0
    album_arrived: int = 0
    # Why Duplicates doesn't call the two copies although they sound the same. Empty: it does.
    apart: str = ""
    # Its album isn't the song's. ``gives_album``: the song would get its tags, so also its album.
    other_album: bool = False
    gives_album: bool = False
    # It belongs to a whole album of the library.
    whole: bool = False


@dataclass(frozen=True, slots=True)
class CopyDecision:
    result: CopyResult
    reason: CopyReason = ""
    library_path: Path | None = None
    # Whose tags the song gets. A person can choose another way for this song.
    tags_from: CopyTags = "new"


def decide(
    song: CopyFacts,
    library_copies: Sequence[LibraryCopy],
    choices: InboxChoices,
    ranking: AuditSettings,
    *,
    doubtful: Mapping[str, LossyOrigin] | None = None,
    to_recycle_bin: bool = False,
    whole: bool = False,
    whole_there: bool = False,
    keep_old: bool = False,
    answered: bool = False,
) -> CopyDecision:
    """What happens to a song and its copy in the library. ``library_copies`` holds only what is
    the same recording by its sound. Reads nothing.

    ``doubtful``: what a file (by its path) may have been made from, when that isn't certain. If
    that would change the answer, a person decides. ``to_recycle_bin``: a removed copy would go to
    the Windows recycle bin, which promises no Undo. ``whole``: the song came with its whole album.
    ``whole_there``: the folder of the library copy has every song of that album.
    ``answered``: the person chose this single replacement. The run checks its final album
    position and folder separately before it can offer the choice.
    """

    def _decide(song: CopyFacts, library_copies: Sequence[LibraryCopy]) -> CopyDecision:
        return _decided_for(
            song,
            library_copies,
            choices,
            ranking,
            to_recycle_bin=to_recycle_bin,
            whole=whole,
            whole_there=whole_there,
            keep_old=keep_old,
            answered=answered,
        )

    decided = _decide(song, library_copies)
    if not doubtful:
        return decided

    def maybe(facts: CopyFacts) -> CopyFacts:
        return replace(facts, origin=doubtful.get(facts.path, facts.origin))

    copies = [replace(copy, facts=maybe(copy.facts)) for copy in library_copies]
    if _decide(maybe(song), copies).result == decided.result:
        return decided
    return CopyDecision("ask", "unclear", decided.library_path, choices.copy_tags)


def _decided_for(
    song: CopyFacts,
    library_copies: Sequence[LibraryCopy],
    choices: InboxChoices,
    ranking: AuditSettings,
    *,
    to_recycle_bin: bool,
    whole: bool,
    whole_there: bool,
    keep_old: bool,
    answered: bool,
) -> CopyDecision:
    if not library_copies:
        return CopyDecision("new", "no_copy")
    copy = library_copies[0]
    path = Path(copy.facts.path)

    def ask(reason: CopyReason) -> CopyDecision:
        return CopyDecision("ask", reason, path, choices.copy_tags)

    if choices.copies == "ask":
        return ask("your_choice")
    if doubt := _doubt_of(song, [item.facts for item in library_copies], ranking):
        return ask(doubt)
    if choices.copies == "both":
        return CopyDecision("both", "your_choice", path)
    # From here on one of the two goes.
    if len(library_copies) > 1:
        return ask("several_copies")
    if copy.apart:
        return ask("other_song")
    if whole and copy.other_album:
        # A song from another whole album is no copy. Both albums stay whole.
        return CopyDecision("new", "no_copy")
    if copy.proof not in REQUIRED_PROOF_KINDS[ranking.required_proof]:
        return ask("weak_proof")
    if to_recycle_bin:
        return ask("recycle_bin")
    if keep_old:
        stays, reason = copy.facts, "your_choice"
    elif choices.copies == "new":
        stays, reason = song, "your_choice"
    else:
        new, old = ranked_as(song), ranked_as(copy.facts)
        if ranking.keep_per_format_class and new.lossless != old.lossless:
            return CopyDecision("both", "second_format", path)
        stays, reason = _better(song, copy.facts, ranking)
    goes = copy.facts if stays is song else song
    if hold := _hold(stays, goes, ranking, new=stays is song):
        return ask(hold)
    same_album_only = ranking.album_scope == "same_album"
    if stays is not song:
        if copy.other_album and same_album_only:
            return ask("other_album")
        if whole and not whole_there:  # the other songs of its album would be filed without it
            return ask("whole_album")
        return CopyDecision("leave", "your_choice" if keep_old else "not_better", path)
    # Inheriting tags does not make a loose song part of an existing whole album.
    if copy.other_album and (copy.whole or (same_album_only and not copy.gives_album)):
        return ask("other_album")
    if (
        not answered
        and copy.album_songs >= ranking.whole_album_min_tracks
        and copy.album_arrived * 2 > copy.album_songs
    ):
        return ask("whole_album")
    return CopyDecision(
        "replace", "better" if reason == "better" else "your_choice", path, choices.copy_tags
    )


def _doubt_of(
    song: CopyFacts, copies: Sequence[CopyFacts], ranking: AuditSettings
) -> CopyReason | None:
    """What a person has to look at, whatever the choice for copies is."""

    if song.integrity in _DAMAGED:
        return "damaged"
    if song.duration is None or any(copy.duration is None for copy in copies):
        return "length_unknown"
    if not all(durations_agree(song.duration, copy.duration, ranking.tolerance) for copy in copies):
        return "other_length"
    return None


def _better(
    song: CopyFacts, copy: CopyFacts, ranking: AuditSettings
) -> tuple[CopyFacts, CopyReason]:
    """The better one by the order of Duplicates. As good is not better: playlists know the
    library copy."""

    ranked = rank_copies(
        [song, copy],
        order=ranking.quality_order,
        priority=ranking.location_priority,
        prefer_fitting_folders=False,
        quality=ranking.quality,
    )
    last = next(item for item in ranked if item.facts.path == copy.path)
    if (
        ranked[0].facts.path == song.path
        and last.decided_by is not None
        and last.decided_by not in TIE_BREAK_CRITERIA
    ):
        return song, "better"
    return copy, "not_better"


def _hold(
    stays: CopyFacts, goes: CopyFacts, ranking: AuditSettings, *, new: bool
) -> CopyReason | None:
    """Why no copy goes for the other one without a person. ``new``: the song is what stays."""

    if goes.lossless and not ranked_as(stays).lossless:
        return "lossless_for_lossy"
    if stays.integrity in _DAMAGED:
        return "damaged"
    if new and stays.integrity in _NOT_CHECKED:
        return "not_checked"
    if any(copy.sound is not None and copy.sound.changed for copy in (stays, goes)):
        return "sound_changed"
    code = unproven_replacement(
        stays,
        goes,
        order=ranking.quality_order,
        priority=ranking.location_priority,
        prefer_fitting_folders=False,
        quality=ranking.quality,
    )
    if code is None:
        return None
    return "lossless_for_lossy" if code == "kept_copy_lossy" else "unclear"


def merged(
    decision: CopyDecision,
    old_fields: Mapping[str, Any],
    new_fields: Mapping[str, Any],
    choice: CopyTags | None = None,
    *,
    locked: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """The tags for the one write of a song that takes the place of a library copy.

    ``choice``: what the person chose for this song, else what the decision says. ``locked`` are
    the values that always stay. A cover is anything with a ``width`` and a ``height``. A field
    without a value is not in the answer."""

    choice = choice or decision.tags_from
    first, then = (new_fields, old_fields) if choice != "old" else (old_fields, new_fields)
    found: dict[str, Any] = {}
    for name in dict.fromkeys((*first, *then)):
        old, new = old_fields.get(name), new_fields.get(name)
        if name in _MEASURED or name.startswith(_LOUDNESS):
            value = new
        elif name in _YOURS:
            value = new if _empty(old) else old
        elif name == _COVER:
            value = _larger(old, new, first=first.get(name))
        elif choice == "new":
            value = new
        else:
            value = then.get(name) if _empty(first.get(name)) else first.get(name)
        if not _empty(value):
            found[name] = value
    for name, value in (locked or {}).items():
        found.pop(name, None)
        if not _empty(value):
            found[name] = value
    return found


def _empty(value: object) -> bool:
    """Whether a tag says nothing. A number does, also 0: a rating of 0 is a choice."""

    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    return isinstance(value, Collection) and not value


def _larger(old: Any, new: Any, *, first: Any) -> Any:
    if _empty(old) or _empty(new):
        return new if _empty(old) else old
    sizes = [cover.width * cover.height for cover in (old, new)]
    if sizes[0] == sizes[1]:
        return first
    return old if sizes[0] > sizes[1] else new


class Library(Protocol):
    """The writes of the program that this needs (``automation/service``)."""

    @property
    def session_factory(self) -> SessionFactory: ...

    def preview_duplicate_copies_removal(
        self, *, paths: Sequence[Path], chosen: Sequence[ChosenGroup]
    ) -> dict[str, Any]: ...

    def execute_duplicate_copies_removal(
        self, *, paths: Sequence[Path], chosen: Sequence[ChosenGroup], confirmation_id: str
    ) -> dict[str, Any]: ...

    def preview_library_delete(
        self,
        paths: list[Path],
        *,
        include_companions: bool,
        include_playlist_files: bool,
        _approved_playlists: RemovalPlaylistBatch | None,
    ) -> dict[str, Any]: ...

    def execute_library_delete(
        self,
        paths: list[Path],
        *,
        confirmation_id: str,
        successor_paths: Mapping[Path, Path] | None,
        event_details: Mapping[Path, Mapping[str, object]] | None,
        rescan_plex: bool,
        include_companions: bool,
        include_playlist_files: bool,
        _approved_playlists: RemovalPlaylistBatch | None,
        _refusal: Callable[[Path], str | None] | None,
        _name_stays: bool,
    ) -> dict[str, Any]: ...

    def preview_recovery_restore(
        self,
        *,
        run_ids: Sequence[str] | None = None,
        operation_ids: Sequence[str] | None = None,
        retry_refused: bool,
    ) -> dict[str, Any]: ...

    def execute_recovery_restore(
        self,
        *,
        confirmation_id: str,
        run_ids: Sequence[str] | None = None,
        operation_ids: Sequence[str] | None = None,
        retry_refused: bool,
    ) -> dict[str, Any]: ...


@dataclass(frozen=True, slots=True)
class CopyReceipt:
    """What was done with a song and its copy, for the list and for Undo."""

    result: CopyResult
    # Where the song is now. None: it is in the recovery folder.
    path: Path | None
    library_path: Path
    reason: CopyReason = ""
    # What the program said when something couldn't be done.
    message: str = ""
    # The move of the song and the removal of the other one.
    move: str | None = None
    removal: str | None = None

    @property
    def same_name(self) -> bool:
        """Whether the song has the name of its library copy, which went for it."""

        return self.path is not None and path_key(self.path) == path_key(self.library_path)


class CopyStaysError(ValueError):
    """The other copy can't go. Nothing was removed."""

    def __init__(self, reason: CopyReason, message: str) -> None:
        super().__init__(message)
        self.reason: CopyReason = reason


class InboxCopies:
    """Put a song in the place of its library copy, or take it away, and undo either."""

    def __init__(self, library: Library, *, filed: Callable[[Path], object] | None = None) -> None:
        """``filed`` hears where a song is now, right before its library copy goes. A media server
        has to know the song by then, or it can't take over plays, stars and playlist places."""

        self._library = library
        self._filed = filed
        self._sessions = library.session_factory
        self._move = InboxMove(self._sessions)

    # -- what the run asks for ----------------------------------------------------------------

    def check_removal(self, decision: CopyDecision, song: Path) -> None:
        """Check recovery and playlist capacity before offering a choice."""
        if decision.result == "leave":
            old = _decided(decision, "leave")
            self._plan_removal(song, along=True, lists=self._playlists(song, old))
        elif decision.result == "replace":
            self._plan_removal(_decided(decision, "replace"), along=False)

    def preview_move(
        self,
        decision: CopyDecision,
        song: Path,
        *,
        destination: Path,
        grant: InboxGrant,
        projected: Mapping[str, Sequence[str]] | None = None,
    ) -> FilenameRenamePlan:
        """Bind both files, the permission, companions and playlist changes before either moves."""
        name = decision.library_path
        if name is None or decision.result not in {"both", "replace"}:
            raise CopyStaysError("copy_changed", CHANGED)
        copy = self._compared(name, grant, replacing=decision.result == "replace")
        found = self._move.preview(
            [song],
            destination=destination,
            grant=grant,
            replaces=copy if decision.result == "replace" else None,
            beside=name if decision.result == "both" else None,
            inbox_fields=projected,
        )
        # A same-name replacement must use the verified successor path when available.
        if (
            projected is not None
            and decision.result == "replace"
            and any(path_key(item.target_path) == path_key(name) for item in found.skipped)
        ):
            raise CopyStaysError("same_name", CHANGED)
        if found.playlist_problems or (found.numbered_names and decision.result != "both"):
            raise CopyStaysError("copy_changed", CHANGED)
        return found.plan

    def replace(
        self,
        decision: CopyDecision,
        song: Path,
        *,
        destination: Path,
        grant: InboxGrant,
        expected: FilenameRenamePlan | None = None,
        intent: str = "",
    ) -> CopyReceipt:
        """File ``song`` and send its library copy to the recovery folder. ``result`` is "ask"
        when that can't be done as decided: both are then where they were."""

        name = _decided(decision, "replace")
        self._require(grant)
        try:  # before the first write
            copy = self._compared(name, grant, replacing=True)
            self._plan_removal(name, along=False)
        except CopyStaysError as why:
            return CopyReceipt("ask", song, name, why.reason, str(why))
        with inbox_rules.running(grant):
            found = self._move.preview([song], destination=destination, grant=grant, replaces=copy)
            if expected is not None and (not expected.members or expected != found.plan):
                return CopyReceipt("ask", song, name, "copy_changed", CHANGED)
            if found.plan.waits_for_copy:
                if found.playlist_problems or found.numbered_names or found.skipped:
                    return CopyReceipt("ask", song, name, "copy_changed", CHANGED)
                return self._same_name(found.plan, copy, destination, grant, intent)
            if found.plan.members:
                moved = self._file(found.plan, grant)
                if isinstance(moved, str):
                    return CopyReceipt("ask", song, name, "", moved)
                return self._after_move(moved, copy)
            waiting = found.skipped[0] if found.skipped else None
            return CopyReceipt(
                "ask", song, copy.path, "", "" if waiting is None else waiting.reason
            )

    def beside(
        self,
        decision: CopyDecision,
        song: Path,
        *,
        destination: Path,
        grant: InboxGrant,
        expected: FilenameRenamePlan | None = None,
    ) -> CopyReceipt:
        """File ``song`` beside its library copy, which stays. It gets a number when the copy has
        its name."""

        name = _decided(decision, "both")
        try:
            copy = self._compared(name, grant)
        except CopyStaysError as why:
            return CopyReceipt("ask", song, name, why.reason, str(why))
        found = self._move.preview([song], destination=destination, grant=grant, beside=copy.path)
        if expected is not None and expected != found.plan:
            return CopyReceipt("ask", song, name, "copy_changed", CHANGED)
        if not found.plan.members:
            said = found.skipped[0].reason if found.skipped else ""
            return CopyReceipt("ask", song, name, "", said)
        moved = self._file(found.plan, grant)
        if isinstance(moved, str):
            return CopyReceipt("ask", song, name, "", moved)
        return CopyReceipt(
            "both",
            moved.plan.members[0].target_path,
            copy.path,
            decision.reason,
            move=moved.operation_id,
        )

    def leave(
        self, decision: CopyDecision, song: Path, *, grant: InboxGrant, intent: str = ""
    ) -> CopyReceipt:
        """Send ``song`` to the recovery folder, because the library copy stays."""

        name = _decided(decision, "leave")
        self._require(grant)
        song = song.absolute()
        if path_key(song) == path_key(name) or not _inside(grant.folder, song):
            raise ValueError("Only a song of this Inbox folder can go for its library copy.")
        with inbox_rules.running(grant):
            try:
                copy = self._compared(name, grant)
                if decision.reason != "your_choice":
                    self._require_same_stars(copy.path, song, "new_stars")
                removal = self._to_recovery(
                    song,
                    stays=copy,
                    successor=copy.path,
                    details={INBOX_LEFT: str(copy.path), "inbox_intent": intent},
                )
            except CopyStaysError as why:
                self._require(grant)
                return CopyReceipt("ask", song, name, why.reason, str(why))
        if grant.choices.remove_empty:
            _remove_empty(song.parent, grant.folder)
        return CopyReceipt("leave", None, copy.path, decision.reason, removal=removal)

    def settled_leave(self, intent: str, source: Path) -> CopyReceipt | None:
        if not intent:
            return None
        event = DuplicateRecoveryEventModel
        with self._sessions() as session:
            rows = session.scalars(
                select(event.operation_id).where(
                    event.event_type == "STARTED",
                    func.json_extract(event.payload_document, "$.details.inbox_intent") == intent,
                    payload_path("$.source_path") == str(source),
                )
            ).all()
        if len(rows) == 1 and self._is_kept(rows[0]) and not self._restored(rows[0]):
            return self.receipt(rows[0])
        return None

    def settled_name(
        self,
        intent: str,
        song: Path,
        digest: str,
        name: Path,
        library_digest: str,
        *,
        answer: str | None = None,
    ) -> FilenameRenameReceipt | Literal[False] | None:
        """Follow the run's single-use intent through the removal to its exact move.

        None means neither write remains. False keeps the step pending for recovery.
        """
        event = DuplicateRecoveryEventModel
        with self._sessions() as session:
            rows = session.execute(
                select(event.operation_id, event.payload_document)
                .where(
                    event.transaction_kind == "library_delete",
                    event.event_type == "STARTED",
                    func.json_extract(event.payload_document, "$.details.inbox_intent") == intent,
                )
                .limit(2)
            ).all()
        if not rows:
            return None if path_present(song) and path_present(name) else False
        if len(rows) != 1:
            return False
        removal, document = rows[0]
        pair_of = _pair_of(document)
        if pair_of is None:
            # It failed before the recovery folder had a proven copy, so it touched no file.
            if _untouched_pair(document, answer) != (name, library_digest, song, digest):
                return False
            return self._as_before(song, digest, name, library_digest, removal)
        gone, came, record = pair_of
        if (
            gone.path,
            came.path,
            record.get("digest"),
            gone.digest,
            record.get("inbox_answer"),
        ) != (
            name,
            song,
            digest,
            library_digest,
            answer,
        ):
            return False
        if self._restored(removal):
            return self._as_before(song, digest, name, library_digest, removal)
        pair = self.receipt(removal)
        if not pair or not pair.move or not self._is_kept(removal):
            return False
        moved = self._move.receipt(pair.move)
        plan = moved.plan
        origin = plan.inbox
        if not origin or not origin.replaces or origin.replaces.removal != removal:
            return False
        preview = replace(origin, replaces=replace(origin.replaces, removal=None))
        if (
            _with_own_id(replace(plan, inbox=preview)).plan_id != record.get("plan_id")
            or capture_source_identity(name).sha256_hex != digest
        ):
            return False
        self._move.require_undo(pair.move)
        return moved

    def _as_before(
        self, song: Path, digest: str, name: Path, library_digest: str, removal: str
    ) -> Literal[False] | None:
        """None: no removal stands, and both files lie at their places with their own bytes."""

        if (
            self._restored(removal)
            and capture_source_identity(song).sha256_hex == digest
            and capture_source_identity(name).sha256_hex == library_digest
        ):
            return None
        return False

    def undo(self, receipt: CopyReceipt) -> list[dict[str, Any]]:
        """Both songs go back to where they were, with plays, ratings and playlist places. What is
        back already stays, so a cut off Undo can be done again. Returns the playlists that changed
        since and keep their lines, as ``playlists_left`` of a restore names them."""

        # What can't be undone is refused before the first of the two goes back.
        if receipt.removal is not None and not self._restored(receipt.removal):
            self._require_kept(receipt.removal)
        if receipt.move is not None and not self.undone(receipt.move):
            self._move.require_undo(receipt.move)
        left: list[dict[str, Any]] = []
        if receipt.same_name:
            self._undo_move(receipt.move)
        if receipt.removal is not None and not self._restored(receipt.removal):
            left = self._restore(receipt.removal)
        if not receipt.same_name:
            self._undo_move(receipt.move)
        # Last, because the song that went back may have had the place of one of these files.
        if receipt.removal is not None:
            self._restore_along(receipt.removal)
        return left

    def receipt(self, operation: str) -> CopyReceipt | None:
        """What a move or a removal in Activity was part of, for ``undo``. None: it has nothing to
        do with a copy, and its own Undo is the right one."""

        event = DuplicateRecoveryEventModel
        with self._sessions() as session:
            removed = session.scalar(
                select(event.payload_document).where(
                    event.operation_id == operation, event.event_type == "STARTED"
                )
            )
            if removed is not None:
                payload = json.loads(removed)
                details = payload["details"]
                if INBOX_LEFT in details:
                    return CopyReceipt(
                        "leave", None, Path(details[INBOX_LEFT]), "not_better", removal=operation
                    )
                if INBOX_COPY not in details:
                    return None
            row = session.execute(self._move_of(operation, removal=removed is not None)).first()
        if removed is not None and row is None:  # the song never got the name
            pair = _pair_of(removed)
            if pair is None:
                return None
            gone, came, _record = pair
            return CopyReceipt("ask", came.path, gone.path, removal=operation)
        if row is None or row.path is None:
            return None
        (member,) = self._move.receipt(row.operation_id).plan.members
        return CopyReceipt(
            "replace",
            member.target_path,
            Path(row.path),
            move=row.operation_id,
            removal=row.removal,
        )

    @staticmethod
    def _move_of(operation: str, *, removal: bool) -> Any:
        """The finished move with this number, or the one that took the name this removal freed."""

        move, back = aliased(FilenameRenameEventModel), aliased(FilenameRenameEventModel)
        undone = (
            select(func.min(back.occurred_at))
            .where(back.parent_operation_id == move.operation_id, back.event_type == "COMMITTED")
            # It stands two levels deep. Without this it is the first Undo of any move at all.
            .correlate(move)
            .scalar_subquery()
        )
        mine = _of_copy(move, "removal") == operation if removal else move.operation_id == operation
        gone = _removal_between(_of_copy(move, "path"), move.occurred_at, undone)
        return (
            select(
                move.operation_id,
                _of_copy(move, "path").label("path"),
                func.coalesce(_of_copy(move, "removal"), gone).label("removal"),
            )
            .where(
                move.event_type == "COMMITTED",
                move.transaction_kind == "filename_apply",
                _names_a_copy(move),
                mine,
            )
            .order_by(move.sequence.desc())
            .limit(1)
        )

    def recover(self) -> tuple[CopyReceipt, ...]:
        """Finish or take back what a stop cut in two. Call it at the start, after the recovery of
        the single writes and before the first run of an Inbox folder."""

        return (*self._recover_moves(), *self._recover_undone(), *self._recover_same_names())

    def go_on(self, intent: str) -> Path | None:
        """Finish or take back the one replacement of this intent, which a drive that was away or
        another file with the name held up. Returns where the song is as long as it can't be done:
        its library copy is in the recovery folder then, and no song of the library has the name."""

        for plan in self._moves_of(intent):  # One that began, and then its drive went away.
            self._move.settle(plan)
        self._recover_same_names(intent)
        for _removal, document, _at, _unsure in self._names_without_song(intent):
            pair = _pair_of(document)
            if pair is not None and path_present(pair[1].path):
                return pair[1].path
        return None

    # -- another name: the song first ---------------------------------------------------------

    def _after_move(self, moved: FilenameRenameReceipt, copy: InboxCopy) -> CopyReceipt:
        (member,) = moved.plan.members
        try:
            if self._filed is not None:
                try:
                    listed = self._filed(member.target_path)
                except (ValueError, RuntimeError, OSError) as error:
                    raise CopyStaysError("cannot_go_along", CHANGED) from error
                if listed is False:
                    raise CopyStaysError("cannot_go_along", CHANGED)
            # A rescan may take a while, and startup may be resuming an old move.
            # Re-read the bytes after listing, before starting any removal.
            try:
                identity = capture_source_identity(member.target_path)
            except (OSError, ValueError, RuntimeError) as error:
                raise CopyStaysError("copy_changed", CHANGED) from error
            if identity.sha256_hex != member.source.sha256_hex:
                raise CopyStaysError("copy_changed", CHANGED)
            removal = self._by_duplicates(member.target_path, copy)
        except CopyStaysError as why:
            try:
                self._move.undo(moved.operation_id)
            except (ValueError, RuntimeError, OSError):
                # Something has its old place now. Both songs are in the library, and Undo stays.
                return CopyReceipt(
                    "ask",
                    member.target_path,
                    copy.path,
                    why.reason,
                    str(why),
                    move=moved.operation_id,
                )
            grant = running_grant()
            if isinstance(grant, InboxGrant):
                self._require(grant)
            return CopyReceipt("ask", member.source.path, copy.path, why.reason, str(why))
        return CopyReceipt(
            "replace",
            member.target_path,
            copy.path,
            move=moved.operation_id,
            removal=removal,
        )

    def _by_duplicates(self, song: Path, copy: InboxCopy) -> str:
        """The removal that Duplicates does for two copies a person chose."""

        group = self._group(song, copy)
        try:
            plan = self._library.preview_duplicate_copies_removal(paths=(), chosen=[group])
            if plan["chosen_refused"]:
                raise CopyStaysError("copy_changed", CHANGED)
            _require_recovery(plan)
            result = self._library.execute_duplicate_copies_removal(
                paths=(), chosen=[group], confirmation_id=str(plan["confirmation_id"])
            )
        except CopyStaysError:
            raise
        except (ValueError, RuntimeError, OSError) as error:
            raise CopyStaysError("cannot_go_along", str(error)) from error
        for entry in (entry for row in result["groups"] for entry in row["removed"]):
            if path_key(Path(entry["path"])) == path_key(copy.path):
                return str(entry["operation_id"])
        raise CopyStaysError("cannot_go_along", _said(result))

    def _group(self, song: Path, copy: InboxCopy) -> ChosenGroup:
        with self._sessions() as session:
            rows = {
                row.normalized_path: row
                for row in session.scalars(
                    select(InventoryRecordModel).where(
                        InventoryRecordModel.normalized_path.in_(
                            [normalize_path(song), normalize_path(copy.path)]
                        )
                    )
                )
            }
            mine, other = (rows.get(normalize_path(path)) for path in (song, copy.path))
            if (
                mine is None
                or other is None
                or mine.fingerprint_state != "ready"
                or other.fingerprint_state != "ready"
                or mine.current_fingerprint_id is None
                or mine.current_fingerprint_id != other.current_fingerprint_id
            ):
                raise CopyStaysError("weak_proof", "The two songs no longer sound the same.")
            print_ = session.get(FingerprintModel, mine.current_fingerprint_id)
            if print_ is None:
                raise CopyStaysError("weak_proof", "The two songs no longer sound the same.")
            return ChosenGroup(
                print_.fingerprint_digest,
                print_.duration_ms,
                (ChosenFile(Path(mine.path), mine.size_bytes, mine.modified_time_ns),),
                (ChosenFile(Path(other.path), copy.size_bytes, copy.modified_time_ns),),
            )

    # -- the same name: the library copy first --------------------------------------------------

    def _same_name(
        self,
        plan: FilenameRenamePlan,
        copy: InboxCopy,
        destination: Path,
        grant: InboxGrant,
        intent: str,
    ) -> CopyReceipt:
        (member,) = plan.members
        facts = member.source
        song = facts.path
        record = {
            "song": str(song),
            "size_bytes": facts.size_bytes,
            "modified_time_ns": facts.modified_time_ns,
            "digest": facts.sha256_hex,
            "library_digest": copy.digest,
            "plan_id": plan.plan_id,
            "folder": str(grant.folder),
            "destination": str(destination),
            "rules": copy.rules,
        }
        try:
            self._group(song, copy)
            self._require_same_stars(song, copy.path, "old_stars")
            # The path stays, so every playlist and media server keeps what it has.
            removal = self._to_recovery(
                copy.path,
                stays=None,
                details={INBOX_COPY: record, "inbox_intent": intent},
                name_stays=True,
                pair=plan,
            )
        except CopyStaysError as why:
            self._require(grant)
            return CopyReceipt("ask", song, copy.path, why.reason, str(why))
        return self._take_name(song, copy, destination, grant, removal, plan.plan_id)

    def _require_same_stars(self, stays: Path, goes: Path, reason: CopyReason) -> None:
        if self.leaves_stars(stays, goes):
            raise CopyStaysError(reason, RATED)

    def leaves_stars(self, stays: Path, goes: Path, *, wanted_or_not: bool = False) -> bool:
        """A rating and plays that a player wrote into a file go with the file. Duplicates would
        write them into the song that stays. An Inbox folder has no permission for that write, so a
        person decides, unless the settings say that they don't matter. ``wanted_or_not``: what is
        in the files, whatever the settings say."""

        with self._sessions() as session:
            settings = UserSettingsRepository(session).load()
        frames = settings.duplicate_copies_user_data_file_frames
        if not {stays.suffix.casefold(), goes.suffix.casefold()} <= USER_FRAME_SUFFIXES:
            return False
        if wanted_or_not:
            frames = "same_or_fmps"
        elif frames == "off" or settings.duplicate_copies_carry_user_data != "carry_or_refuse":
            return False
        kept, gone = read_user_frames(stays), read_user_frames(goes)
        return (
            kept is None
            or gone is None
            or plan_user_frames(
                kept,
                [(str(goes), gone)],
                rating_policy=settings.duplicate_copies_user_data_rating,
                play_count_policy=settings.duplicate_copies_user_data_play_counts,
                file_frame_policy=frames,
            ).plan
            is not None
        )

    def _take_name(
        self,
        song: Path,
        copy: InboxCopy,
        destination: Path,
        grant: InboxGrant,
        removal: str,
        plan_id: str,
    ) -> CopyReceipt:
        """The song gets the free name, or the library copy comes back to it."""

        name = copy.path
        try:
            # One record for both: the move names the removal.
            self._require_kept(removal)
            found = self._move.preview(
                [song],
                destination=destination,
                grant=grant,
                replaces=replace(copy, removal=removal),
            )
            # The removal number is the only thing that was not known at preview.
            if (
                not found.plan.inbox
                or found.playlist_problems
                or found.skipped
                or found.numbered_names
                or [path_key(m.target_path) for m in found.plan.members] != [path_key(name)]
                or _with_own_id(
                    replace(found.plan, inbox=replace(found.plan.inbox, replaces=copy))
                ).plan_id
                != plan_id
            ):
                raise FilenameRenameError(CHANGED)
            moved = self._move.execute(found.plan, confirmation_id=found.plan.plan_id, grant=grant)
        except (ValueError, RuntimeError, OSError) as error:
            if _unfinished(error):  # the next start ends the move first, and then this
                raise
            try:
                self._restore(removal)
            except (ValueError, RuntimeError, OSError) as why:  # name taken or drive gone
                return CopyReceipt("ask", song, name, "", str(why), removal=removal)
            if isinstance(error, PermissionRefusedError):
                raise
            return CopyReceipt("ask", song, name, "", str(error))
        return CopyReceipt(
            "replace",
            moved.plan.members[0].target_path,
            name,
            move=moved.operation_id,
            removal=removal,
        )

    # -- the parts of both ----------------------------------------------------------------------

    def _file(self, plan: FilenameRenamePlan, grant: InboxGrant) -> FilenameRenameReceipt | str:
        """The finished move, or why the song is still where it was."""

        try:
            return self._move.execute(plan, confirmation_id=plan.plan_id, grant=grant)
        except FilenameRenameError as error:
            if _unfinished(error) or is_away(error):
                raise
            return str(error)

    def _require(self, grant: InboxGrant) -> None:
        """Refuse before anything is copied. Each write asks once more in its own record."""

        with self._sessions() as session:
            if not inbox_rules.holds(grant, session):
                raise PermissionRefusedError(ENDED)

    def _compared(self, path: Path, grant: InboxGrant, *, replacing: bool = False) -> InboxCopy:
        """The library copy, if it is still the file that was compared."""

        with self._sessions() as session:
            row = session.execute(
                select(
                    InventoryRecordModel.path,
                    InventoryRecordModel.size_bytes,
                    InventoryRecordModel.modified_time_ns,
                ).where(
                    InventoryRecordModel.normalized_path == normalize_path(path),
                    InventoryRecordModel.status != "unavailable",
                )
            ).one_or_none()
            rules = inbox_rules.rules_now(grant.folder, session)
        copy = None
        if row is not None:
            copy = InboxCopy(Path(row.path), row.size_bytes, row[2], rules=rules)
        if copy is None or not _is_there(copy):
            raise CopyStaysError("copy_changed", CHANGED)
        if replacing:
            copy = replace(copy, digest=capture_source_identity(copy.path).sha256_hex)
        return copy

    def _to_recovery(
        self,
        path: Path,
        *,
        stays: InboxCopy | None,
        details: Mapping[str, object],
        successor: Path | None = None,
        name_stays: bool = False,
        pair: FilenameRenamePlan | None = None,
    ) -> str:
        """Send one file to the recovery folder. ``stays``: the copy that has to be there still.
        ``successor``: the song that gets its places in playlists. ``name_stays``: a song gets the
        name right after, so what belongs to the name stays."""

        def refusal(_path: Path) -> str | None:
            if pair is not None:
                (member,) = pair.members
                copy = pair.inbox.replaces if pair.inbox else None
                if (
                    not copy
                    or not _is_there(copy)
                    or capture_source_identity(_path).sha256_hex != copy.digest
                    or capture_source_identity(member.source.path) != member.source
                ):
                    return CHANGED
            return CHANGED if stays is not None and not _is_there(stays) else None

        along = not name_stays
        try:
            lists = None if successor is None else self._playlists(path, successor)
            plan = self._plan_removal(path, along=along, lists=lists)
            result = self._library.execute_library_delete(
                [path],
                confirmation_id=str(plan["confirmation_id"]),
                successor_paths=None if successor is None else {path: successor},
                event_details={path: details},
                rescan_plex=along,
                include_companions=along,
                include_playlist_files=False,
                _approved_playlists=lists,
                _refusal=refusal,
                _name_stays=name_stays,
            )
        except CopyStaysError:
            raise
        except ValueError as error:
            raise CopyStaysError("cannot_go_along", str(error)) from error
        if not result["completed"]:
            raise CopyStaysError("cannot_go_along", _said(result))
        return str(result["completed"][0]["operation_id"])

    def _plan_removal(
        self, path: Path, *, along: bool, lists: RemovalPlaylistBatch | None = None
    ) -> dict[str, Any]:
        with self._sessions() as session:
            settings = UserSettingsRepository(session).load()
        if removal_destination(path, settings.local_removal_destination) != "managed_recovery":
            raise CopyStaysError("recycle_bin", RECYCLE_BIN)
        try:
            plan = self._library.preview_library_delete(
                [path],
                include_companions=along,
                include_playlist_files=False,
                _approved_playlists=lists,
            )
        except ValueError as error:
            raise CopyStaysError("cannot_go_along", str(error)) from error
        _require_recovery(plan)
        return plan

    def _playlists(self, song: Path, stays: Path) -> RemovalPlaylistBatch:
        """The playlist files that name the song. They get the copy that stays."""

        with self._sessions() as session:
            follow = UserSettingsRepository(session).load().playlist_files_follow_changes
        plan = preview_playlist_removal(
            self._sessions,
            {str(song): "managed_recovery"},
            enabled=follow,
            choice=None,
            successors={str(song): stays},
        )
        if plan.problems:
            raise CopyStaysError("cannot_go_along", plan.problems[0].reason)
        return RemovalPlaylistBatch(plan)

    def _restore(self, removal: str) -> list[dict[str, Any]]:
        """Bring one file back from the recovery folder, into its folder made again. Returns the
        playlists that don't get its lines back."""

        self._require_kept(removal)
        place = DuplicateRecoveryEventStore(self._sessions).restorable_library_removals([removal])
        made = [] if removal not in place else self._folders_again(Path(place[removal]).parent)
        # Also one that failed before: its drive was away, or something had the place.
        plan = self._library.preview_recovery_restore(operation_ids=[removal], retry_refused=True)
        left: list[dict[str, Any]] = []
        if plan["confirmation_id"]:
            result = self._library.execute_recovery_restore(
                operation_ids=[removal],
                confirmation_id=str(plan["confirmation_id"]),
                retry_refused=True,
            )
            left = [each for song in result["restored"] for each in song.get("playlists_left", ())]
        if not self._restored(removal):
            for folder in made:
                with suppress(OSError):
                    folder.rmdir()
            raise CopyStaysError("", NOT_BACK)
        return left

    def _restore_along(self, removal: str) -> None:
        """The lyrics and the cover that went with the file come back too. A place that another
        file has by now stays as it is, and the recovery folder keeps what was there."""

        details = "$.details."
        event = DuplicateRecoveryEventModel
        with self._sessions() as session:
            run = session.scalar(
                select(
                    func.coalesce(
                        payload_path(f"{details}duplicate_run_id"),
                        payload_path(f"{details}library_delete_run_id"),
                    )
                ).where(event.operation_id == removal, event.event_type == "COMPLETED")
            )
        if run is None:
            return
        try:  # each run of a removal here is about one song
            plan = self._library.preview_recovery_restore(run_ids=[str(run)], retry_refused=True)
            if plan["confirmation_id"]:
                self._library.execute_recovery_restore(
                    run_ids=[str(run)],
                    confirmation_id=str(plan["confirmation_id"]),
                    retry_refused=True,
                )
        except (ValueError, RuntimeError, OSError) as error:
            diagnostic_event("inbox_companions_not_back", error=type(error).__name__)

    def _folders_again(self, folder: Path) -> list[Path]:
        """Make a folder again that went with its last song, inside a music folder or an Inbox
        folder that is there. Returns what was made, the innermost first."""

        with self._sessions() as session:
            roots = [root.path for root in RootRepository(session).list_roots() if root.available]
            roots += [
                Path(inbox) for inbox in UserSettingsRepository(session).load().intake_folders
            ]
        if not any(_inside(root, folder) for root in roots):
            return []
        return MoveFolders.now(self._sessions, [folder]).make(folder)

    def _restored(self, removal: str) -> bool:
        store = DuplicateRecoveryEventStore(self._sessions)
        return not store.restorable_library_removals([removal])

    def _require_kept(self, removal: str) -> None:
        if not self._is_kept(removal):
            raise CopyStaysError("", NO_LONGER_THERE)

    def _is_kept(self, removal: str) -> bool:
        event = DuplicateRecoveryEventModel
        with self._sessions() as session:
            saved = session.execute(
                select(
                    payload_path("$.details.recovery_path"),
                    payload_path(f"$.details.{INBOX_COPY}.library_digest"),
                    payload_path("$.details.size_bytes"),
                ).where(event.operation_id == removal, event.event_type == "COMPLETED")
            ).one_or_none()
        if not saved or not saved[0]:
            return False
        place, digest, size = saved
        if not digest:
            return path_present(Path(place))
        # Undo must not free the shared name if its previous owner cannot come back.
        try:
            identity = capture_file_identity(managed_path(Path(place)))
        except (OSError, ValueError, RuntimeError):
            return False
        return (identity.size_bytes, identity.sha256_hex) == (size, digest)

    def _undo_move(self, move: str | None) -> None:
        if move is not None and not self.undone(move):
            self._move.undo(move)

    def undone(self, move: str) -> bool:
        """Whether the song of this move is back where it came from."""

        event = FilenameRenameEventModel
        with self._sessions() as session:
            return bool(
                session.scalar(
                    select(
                        exists().where(
                            event.parent_operation_id == move, event.event_type == "COMMITTED"
                        )
                    )
                )
            )

    # -- after a stop -----------------------------------------------------------------------------

    def _recover_moves(self) -> list[CopyReceipt]:
        """Songs that were filed while their library copy, under another name, hadn't gone yet."""

        done: list[CopyReceipt] = []
        for operation in self._moves_without_removal():
            moved = self._read(operation)
            if moved is None:
                continue
            origin, (member,) = moved.plan.inbox, moved.plan.members
            copy = None if origin is None else origin.replaces
            if (
                origin is None
                or copy is None
                or not _is_there(copy)
                or not path_present(member.target_path)
            ):
                continue
            with self._one_by_one(done, member.source.path, copy.path):
                grant = self._may_replace(origin.folder, copy.rules)
                if grant is None:
                    self._move.undo(operation)
                    done.append(CopyReceipt("ask", member.source.path, copy.path))
                    continue
                with inbox_rules.running(grant):
                    done.append(self._after_move(moved, copy))
        return done

    def _moves_without_removal(self) -> Sequence[str]:
        """The finished moves whose library copy has not gone. Only the journal is read."""

        move, end, back = (aliased(FilenameRenameEventModel) for _ in range(3))
        place = _of_copy(move, "path")
        with self._sessions() as session:
            first = _first_since(session, FilenameRenameEventModel)
            undone = select(back.parent_operation_id).where(
                back.sequence >= first,
                back.event_type == "COMMITTED",
                back.transaction_kind == "filename_undo",
                back.parent_operation_id.is_not(None),
            )
            return session.scalars(
                select(move.operation_id)
                .join(end, end.operation_id == move.operation_id)
                .where(
                    move.sequence >= first,
                    move.event_type == "INTENT_RECORDED",
                    move.transaction_kind == "filename_apply",
                    _names_a_copy(move),
                    place.is_not(None),
                    _of_copy(move, "removal").is_(None),
                    end.event_type == "COMMITTED",
                    move.operation_id.not_in(undone),
                    _removal_between(place, end.occurred_at).is_(None),
                )
                .order_by(move.sequence)
            ).all()

    def _recover_undone(self) -> list[CopyReceipt]:
        """Library copies that are still away although their song went back to the Inbox folder:
        Activity undid the move alone, or the program ended between the two."""

        done: list[CopyReceipt] = []
        for operation, removal, at in self._undone_without_copy():
            moved = self._read(operation)
            if moved is None:
                continue
            origin, (member,) = moved.plan.inbox, moved.plan.members
            copy = None if origin is None else origin.replaces
            song = member.source.path
            if (
                copy is None
                or path_present(copy.path)
                or not self._is_kept(removal)
                or self._filed_since(song, at)
            ):
                continue
            with self._one_by_one(done, song, copy.path):
                self._restore(removal)
                self._restore_along(removal)
                done.append(CopyReceipt("ask", song, copy.path))
        return done

    def _undone_without_copy(self) -> list[tuple[str, str, datetime]]:
        """The moves that were undone since, each with the removal of its library copy that
        nothing has reversed, and when the song came back. Only the journal is read."""

        back, end = aliased(FilenameRenameEventModel), aliased(FilenameRenameEventModel)
        # A copy that went after the song was back is a decision of its own.
        removal = func.coalesce(
            _of_copy(back, "removal"),
            _removal_between(_of_copy(back, "path"), end.occurred_at, back.occurred_at),
        )
        with self._sessions() as session:
            rows = [
                row.tuple()
                for row in session.execute(
                    select(back.parent_operation_id, removal, back.occurred_at)
                    .join(end, end.operation_id == back.parent_operation_id)
                    .where(
                        back.sequence >= _first_since(session, FilenameRenameEventModel),
                        back.event_type == "COMMITTED",
                        back.transaction_kind == "filename_undo",
                        _names_a_copy(back),
                        end.event_type == "COMMITTED",
                        removal.is_not(None),
                    )
                    .order_by(back.sequence)
                )
            ]
        away = self._away([removal for _operation, removal, _at in rows])
        return [(str(operation), gone, at) for operation, gone, at in rows if gone in away]

    def _recover_same_names(self, intent: str | None = None) -> list[CopyReceipt]:
        """Library copies that went while the song hadn't got their name yet. ``intent``: only the
        one of this."""

        done: list[CopyReceipt] = []
        for removal, document, at, unsure in self._names_without_song(intent):
            pair = _pair_of(document)
            if pair is None:  # nobody can tell which song it was for
                diagnostic_event("inbox_copy_record_unreadable", operation_id=removal)
                continue
            copy, song, record = pair
            name = copy.path
            there = _is_there(song)
            if path_present(name) or (unsure and not there) or self._filed_since(song.path, at):
                continue
            with self._one_by_one(done, song.path, name):
                # Never borrow a folder's permission to complete a person's answer. Restore
                # the pair first so the Inbox run can recheck that exact answer on both files.
                grant = (
                    None
                    if record.get("inbox_answer") is not None
                    else self._may_replace(Path(record["folder"]), copy.rules)
                )
                if grant is None or not there or not record.get("plan_id"):
                    self._restore(removal)
                    done.append(CopyReceipt("ask", song.path, name))
                    continue
                with inbox_rules.running(grant):
                    done.append(
                        self._take_name(
                            song.path,
                            copy,
                            Path(record["destination"]),
                            grant,
                            removal,
                            record["plan_id"],
                        )
                    )
        return done

    def _moves_of(self, intent: str) -> list[str]:
        """The plans that were to give the song of this intent its name."""

        event, move = DuplicateRecoveryEventModel, FilenameRenameEventModel
        with self._sessions() as session:
            removals = select(event.operation_id).where(
                event.sequence >= _first_since(session, event),
                event.event_type == "STARTED",
                event.transaction_kind == "library_delete",
                payload_path("$.details.inbox_intent") == intent,
            )
            return list(
                session.scalars(
                    select(func.json_extract(move.payload_document, "$.plan_id")).where(
                        move.sequence >= _first_since(session, move),
                        move.event_type == "INTENT_RECORDED",
                        _names_a_copy(move),
                        _of_copy(move, "removal").in_(removals),
                    )
                )
            )

    def _names_without_song(
        self, intent: str | None = None
    ) -> list[tuple[str, str, datetime, bool]]:
        """The removals that freed a name no song has taken, and that nothing has reversed. The
        last value: a person has to look at the song's move, so it may be anywhere. Only the
        journals are read."""

        event = DuplicateRecoveryEventModel
        move, end = aliased(FilenameRenameEventModel), aliased(FilenameRenameEventModel)
        with self._sessions() as session:
            first = _first_since(session, FilenameRenameEventModel)
            # Lists that are made once. Asked for each song, they would read the whole journal.
            tried = (
                select(move.operation_id, _of_copy(move, "removal").label("removal"))
                .where(
                    move.sequence >= first,
                    move.event_type == "INTENT_RECORDED",
                    _names_a_copy(move),
                )
                .cte("tried")
                .prefix_with("MATERIALIZED", dialect="sqlite")
            )

            def ended(*ways: str) -> Any:
                return tried.c.operation_id.in_(
                    select(end.operation_id).where(end.sequence >= first, end.event_type.in_(ways))
                )

            # Also a move that is still open: the next start ends that one first.
            taken = select(tried.c.removal).where(
                tried.c.removal.is_not(None),
                or_(ended("COMMITTED"), ~ended("ROLLED_BACK", "RECOVERY_REQUIRED")),
            )
            unsure = event.operation_id.in_(
                select(tried.c.removal).where(
                    tried.c.removal.is_not(None), ended("RECOVERY_REQUIRED")
                )
            )
            rows = [
                row.tuple()
                for row in session.execute(
                    select(event.operation_id, event.payload_document, event.occurred_at, unsure)
                    .where(
                        event.sequence >= _first_since(session, DuplicateRecoveryEventModel),
                        event.event_type == "STARTED",
                        event.transaction_kind == "library_delete",
                        func.instr(event.payload_document, f'"{INBOX_COPY}":') > 0,
                        event.operation_id.not_in(taken),
                        true()
                        if intent is None
                        else payload_path("$.details.inbox_intent") == intent,
                    )
                    .order_by(event.sequence)
                )
            ]
        away = self._away([row[0] for row in rows])
        return [row for row in rows if row[0] in away]

    def _away(self, removals: Sequence[str]) -> Collection[str]:
        """Those of these removals that nothing has reversed."""

        return DuplicateRecoveryEventStore(self._sessions).restorable_library_removals(removals)

    def _filed_since(self, song: Path, since: datetime) -> bool:
        """Whether the song that lay here has another place in the library by now."""

        since = since if since.tzinfo else since.replace(tzinfo=UTC)
        with self._sessions() as session:
            places = places_since(session, song, since)
        return any(path_key(place) != path_key(song) and path_present(place) for place in places)

    @contextmanager
    def _one_by_one(self, done: list[CopyReceipt], song: Path, copy: Path) -> Iterator[None]:
        """A song that can't be settled now says why, and the others go on."""

        try:
            yield
        except (ValueError, RuntimeError, OSError) as error:
            done.append(CopyReceipt("ask", song, copy, "", str(error)))

    def _read(self, operation: str) -> FilenameRenameReceipt | None:
        """The record of a move. One that can't be read stops no other song and no folder."""

        try:
            return self._move.receipt(operation)
        except (ValueError, RuntimeError, OSError) as error:
            diagnostic_event("inbox_move_not_read", error=type(error).__name__)
            return None

    def _may_replace(self, folder: Path, rules: str) -> InboxGrant | None:
        """The permission, if it and everything it rests on is as it was when the copy was decided.
        Else the song goes back to its Inbox folder, and the next check decides again."""

        try:
            grant = inbox_rules.InboxRules(self._sessions).grant(folder)
        except ValueError:  # it isn't an Inbox folder any more
            return None
        if grant is None or grant.choices.copies not in ("better", "new"):
            return None
        with self._sessions() as session:
            return grant if rules == inbox_rules.rules_now(folder, session) else None


def _decided(decision: CopyDecision, result: CopyResult) -> Path:
    if decision.result != result or decision.library_path is None:
        raise ValueError("This isn't what was decided for the song.")
    return decision.library_path


def _of_copy(event: Any, name: str) -> Any:
    """What the record of a move says about the library copy. Empty for any other move."""

    plan = func.json_extract(event.payload_document, "$.plan_document")
    return func.json_extract(plan, f"$.inbox.{INBOX_COPY}.{name}")


def _names_a_copy(event: Any) -> Any:
    """Leaves out most of the other moves before their plan is read."""

    return func.instr(event.payload_document, INBOX_COPY) > 0


def _removal_between(place: Any, since: Any, until: Any = None) -> Any:
    """The first removal of the file at ``place`` that ended in this time. An index finds it."""

    event = DuplicateRecoveryEventModel
    found = select(event.operation_id).where(
        event.transaction_kind == "library_delete",
        event.event_type == "COMPLETED",
        payload_path("$.source_path") == place,
        event.occurred_at >= since,
    )
    if until is not None:
        found = found.where(or_(until.is_(None), event.occurred_at <= until))
    return found.order_by(event.sequence).limit(1).scalar_subquery()


def _first_since(session: Session, journal: Any) -> int:
    """The number of the first record of the last weeks. A few looks find it, so a start doesn't
    read what a journal of many years has before that."""

    since = datetime.now(UTC) - _LOOK_BACK
    low, high = 1, (session.scalar(select(func.max(journal.sequence))) or 0) + 1
    while low < high:
        middle = (low + high) // 2
        at = session.scalar(
            select(journal.occurred_at)
            .where(journal.sequence >= middle)
            .order_by(journal.sequence)
            .limit(1)
        )
        if at is not None and (at if at.tzinfo else at.replace(tzinfo=UTC)) < since:
            low = middle + 1
        else:
            high = middle
    return low


def _pair_of(document: str) -> tuple[InboxCopy, InboxCopy, Mapping[str, Any]] | None:
    """The library copy that went for a song with its name, that song, and what was written down
    about the two. None: the record makes no sense, so nothing is done because of it."""

    try:
        payload = json.loads(document)
        details = payload["details"]
        # The answer of a person, for a pair that they confirmed themselves.
        record = {**details[INBOX_COPY], "inbox_answer": details.get("inbox_answer")}
        # Everything that a start needs is there, as text.
        for name in ("song", "folder", "destination"):
            Path(record[name])
        return (
            InboxCopy(
                Path(payload["source_path"]),
                details["size_bytes"],
                details["modified_time_ns"],
                rules=str(record.get("rules", "")),
                digest=record.get("library_digest", ""),
            ),
            InboxCopy(Path(record["song"]), record["size_bytes"], record["modified_time_ns"]),
            record,
        )
    except (KeyError, TypeError, AttributeError, ValueError):
        return None


def _untouched_pair(document: str, answer: str | None) -> tuple[Path, Any, Path, Any] | None:
    """The library copy and the song, each with its bytes, of a removal that failed before it had
    a proven copy. Its first entry knows only the pair. None: it is another entry, or one of
    which a part is missing."""

    try:
        payload = json.loads(document)
        details = payload["details"]
        if _PROVEN_COPY & details.keys() or details.get("inbox_answer") not in {None, answer}:
            return None
        record = details[INBOX_COPY]
        return (
            Path(payload["source_path"]),
            record["library_digest"],
            Path(record["song"]),
            record["digest"],
        )
    except (KeyError, TypeError, AttributeError, ValueError):
        return None


def _unfinished(error: Exception) -> bool:
    return getattr(error, "code", "") == "filename_rename_recovery_required"


def _is_there(copy: InboxCopy) -> bool:
    try:
        facts = copy.path.lstat()
    except OSError:
        return False
    return (facts.st_size, facts.st_mtime_ns) == (copy.size_bytes, copy.modified_time_ns)


def _inside(folder: Path, path: Path) -> bool:
    return Path(path_key(path)).is_relative_to(path_key(folder)) and path != folder


def _remove_empty(folder: Path, inbox: Path) -> None:
    """Remove the album folder the last song left, and CD1 above it. Only an empty one goes, and
    never the Inbox folder."""

    top = album_folder(folder / "song")
    while _inside(inbox, folder) and (folder == top or _inside(top, folder)):
        try:
            folder.rmdir()
        except OSError:
            return
        folder = folder.parent


def _require_recovery(plan: Mapping[str, Any]) -> None:
    """Refuse a planned removal that can't be done as it is, or that promises no Undo."""

    if any(place != "managed_recovery" for place in plan["removal_destinations"].values()):
        raise CopyStaysError("recycle_bin", RECYCLE_BIN)
    room = plan.get("recovery_capacity") or {}
    if room.get("allowed") is False:
        raise CopyStaysError("recovery_full", str(room.get("message") or FULL))
    if not plan["confirmation_id"]:
        raise CopyStaysError("cannot_go_along", _said(plan))


def _said(document: Mapping[str, Any]) -> str:
    """The first reason a preview or a result gives, in the program's own words."""

    failed = [*(document.get("failed") or ())]
    for name in ("failed", "refused"):
        for group in (*(document.get("groups") or ()), *(document.get("refused") or ())):
            failed += group.get(name) or ()
    for entry in (*failed, *(document.get("refused_files") or ())):
        if text := entry.get("message"):
            return str(text)
    return "The other copy can't go now."


__all__ = [
    "CopyDecision",
    "CopyReason",
    "CopyReceipt",
    "CopyResult",
    "CopyStaysError",
    "InboxCopies",
    "LibraryCopy",
    "decide",
    "merged",
]
