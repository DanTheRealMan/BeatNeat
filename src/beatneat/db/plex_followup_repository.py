"""The unfinished Plex follow-up for one configured music library.

0.9.7: beside the follow-up (``plex-followup-<profile>``) a second document
(``plex-attention-<profile>``, ``PlexAttentionDocument``) keeps why each file the follow-up could
not finish still needs you (``PlexAttentionNote``: the sync's own words and the steps that can
work) and the files whose Plex artist you chose to keep (``PlexKeptArtist``). A separate key, so
a 0.9.6 program reading the follow-up is not refused by fields it does not know.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, date, datetime
from pathlib import Path, PureWindowsPath
from threading import Lock
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy.orm import Session, sessionmaker

from beatneat.db.models import AppSettingModel
from beatneat.logging import diagnostic_event

MAX_PENDING_PATHS = 100_000
# 0.9.7: at most this many kept Plex artists per configured library (the oldest go first).
MAX_KEPT_ARTISTS = 10_000
_UPDATE_LOCK = Lock()


def _absolute_path(path: Path) -> Path:
    text = str(path)
    if len(text) > 4096 or "\x00" in text:
        raise ValueError("The saved path is invalid.")
    if not path.is_absolute() and not PureWindowsPath(text).is_absolute():
        raise ValueError("The saved path must be absolute.")
    return path


type ScopePath = Annotated[Path, AfterValidator(_absolute_path)]
type RatingKey = Annotated[str, StringConstraints(pattern=r"^[0-9]{1,20}$")]


class PlexAwaitingProjection(BaseModel):
    """A kept file whose journal must prove that its verified bytes reached Library."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    path: ScopePath
    source: ScopePath
    operation_id: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{32}$")]


class PlexFollowUpScope(BaseModel):
    """Paths to compare fresh. This record carries no preview or confirmation authority."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    paths: tuple[ScopePath, ...] = Field(min_length=1, max_length=MAX_PENDING_PATHS)
    scan_required: bool
    former_paths: tuple[ScopePath, ...] = Field(default=(), max_length=MAX_PENDING_PATHS)
    discovery: tuple[ScopePath, ...] = Field(default=(), max_length=MAX_PENDING_PATHS)
    catalog_pending: tuple[ScopePath, ...] = Field(default=(), max_length=MAX_PENDING_PATHS)
    projections: tuple[PlexAwaitingProjection, ...] = Field(
        default=(), max_length=MAX_PENDING_PATHS
    )
    watermark: RatingKey | None = None


class PlexNightlyRetry(BaseModel):
    """The last failed overnight attempt for a path, scoped to a Plex configuration."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    path: ScopePath
    window: date
    attempts: int = Field(ge=1, le=3)
    reason: str = Field(min_length=1, max_length=300)


class PlexFollowUpCheckpoint(BaseModel):
    """The queued and running scopes restart pending. An explicit Pause stays held."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    version: Literal[1] = 1
    pending: tuple[PlexFollowUpScope, ...] = Field(default=(), max_length=2)
    paused: PlexFollowUpScope | None = None
    failed: PlexFollowUpScope | None = None
    overnight_window: date | None = None
    overnight_watermark: RatingKey | None = None
    nightly_retries: tuple[PlexNightlyRetry, ...] = Field(default=(), max_length=MAX_PENDING_PATHS)


class PlexFollowUpRepository:
    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    @staticmethod
    def _key(profile: str) -> str:
        return f"plex-followup-{profile[:48]}"

    def load(self, profile: str) -> PlexFollowUpCheckpoint | None:
        with self._session_factory() as session:
            row = session.get(AppSettingModel, self._key(profile))
            if row is None:
                return None
            return PlexFollowUpCheckpoint.model_validate_json(row.value, strict=True)

    def update(
        self, profile: str, change: Callable[[PlexFollowUpCheckpoint], PlexFollowUpCheckpoint]
    ) -> bool:
        """Serialize a writer process's scheduled retries and newly failed follow-up."""
        with _UPDATE_LOCK:
            current = self.load(profile) or PlexFollowUpCheckpoint()
            changed = change(current)
            if current == changed:
                return False
            self.save(profile, changed)
            return True

    def save(self, profile: str, state: PlexFollowUpCheckpoint) -> None:
        with self._session_factory.begin() as session:
            _write(session, self._key(profile), state if _has_work(state) else None)


def _has_work(state: PlexFollowUpCheckpoint) -> bool:
    return bool(
        state.pending
        or state.paused
        or state.failed
        or state.overnight_window
        or state.nightly_retries
    )


def _write(session: Session, key: str, document: BaseModel | None) -> None:
    """Store one document under ``key``, or remove the row for ``None``."""
    row = session.get(AppSettingModel, key)
    if document is None:
        if row is not None:
            session.delete(row)
        return
    if row is None:
        row = AppSettingModel(key=key)
        session.add(row)
    row.value = document.model_dump_json()
    row.updated_at = datetime.now(UTC)


# 0.9.7: what a person can do about a file the follow-up could not finish, in the order to
# offer it. ``review_tags``: fix the song's tags in Review; ``keep_plex_artist``: keep the artist
# Plex lists it under; ``synchronize``: compare it with Plex again and update Plex;
# ``check_now``: look for it in the whole Plex music library; ``plex_settings``: check the Plex
# library and folder mapping in Settings.
type FollowUpStep = Literal[
    "review_tags", "keep_plex_artist", "synchronize", "check_now", "plex_settings"
]
FOLLOW_UP_STEPS: tuple[FollowUpStep, ...] = (
    "review_tags",
    "keep_plex_artist",
    "synchronize",
    "check_now",
    "plex_settings",
)
type NoteKind = Annotated[str, StringConstraints(pattern=r"^[a-z_]{1,40}$")]
type ArtistName = Annotated[str, StringConstraints(min_length=1, max_length=500)]
type FieldName = Annotated[str, StringConstraints(min_length=1, max_length=40)]
# At most this many other differing fields are named beside an artist difference.
MAX_OTHER_FIELDS = 12


class PlexAttentionNote(BaseModel):
    """Why a file of the follow-up still needs you, in its sync's own words, and the steps that
    can work. Words only: it grants no preview, confirmation or write authority."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    path: ScopePath
    kind: NoteKind
    message: str = Field(min_length=1, max_length=2000)
    steps: tuple[FollowUpStep, ...] = Field(default=(), max_length=len(FOLLOW_UP_STEPS))
    # An artist difference: the artist Plex lists the file under and the one its tags name, and
    # what else Plex still differs in (a kept artist answers only the artist).
    plex_artist: ArtistName | None = None
    expected_album_artist: ArtistName | None = None
    other_fields: tuple[FieldName, ...] = Field(default=(), max_length=MAX_OTHER_FIELDS)


class PlexKeptArtist(BaseModel):
    """You kept the artist Plex lists this file under: the follow-up stops asking about it while
    Plex and the tags still differ the same way (another artist on either side asks again)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    path: ScopePath
    plex_artist: ArtistName
    expected_album_artist: ArtistName
    # The note it answered, so a reopen shows the same words again.
    message: str = Field(min_length=1, max_length=2000)
    kept_at: datetime


class PlexAttentionDocument(BaseModel):
    """The follow-up's notes and kept Plex artists for one configured music library."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    version: Literal[1] = 1
    notes: tuple[PlexAttentionNote, ...] = Field(default=(), max_length=MAX_PENDING_PATHS)
    kept: tuple[PlexKeptArtist, ...] = Field(default=(), max_length=MAX_KEPT_ARTISTS)


NEWER_NOTES_REFUSAL = (
    "A later BeatNeat version saved the Plex follow-up's notes; this version leaves them as "
    "they are. Use that version to keep or reopen Plex artists."
)
# How a stored notes document was read: ``valid``; ``rescued`` (a version 1 document with
# unknown fields or invalid entries: the valid entries were kept); ``newer`` (written by a later
# version: read as far as it can be, never overwritten); ``damaged`` (not a document at all: it
# may be replaced); ``none`` (no document).
type _ReadStatus = Literal["none", "valid", "rescued", "newer", "damaged"]


def _rescued_entries[Entry: BaseModel](values: object, model: type[Entry]) -> tuple[Entry, ...]:
    """The entries of a stored list that are valid on their own, without unknown fields."""
    if not isinstance(values, list):
        return ()
    fields = model.model_fields
    found: list[Entry] = []
    for value in values:
        if not isinstance(value, dict):
            continue
        try:
            found.append(
                model.model_validate({name: item for name, item in value.items() if name in fields})
            )
        except ValueError:
            continue
    return tuple(found)


def _read_document(value: str) -> tuple[PlexAttentionDocument, _ReadStatus]:
    """A stored notes document, rescued entry by entry when it is not valid as a whole, so
    one bad note, an unknown field or a later version never loses the kept artists."""
    try:
        return PlexAttentionDocument.model_validate_json(value, strict=True), "valid"
    except ValueError:
        pass
    try:
        stored = json.loads(value)
    except ValueError:
        stored = None
    version = stored.get("version", 1) if isinstance(stored, dict) else None
    if not isinstance(stored, dict) or type(version) is not int or version < 1:
        return PlexAttentionDocument(), "damaged"
    document = PlexAttentionDocument.model_construct(
        version=1,
        notes=_rescued_entries(stored.get("notes"), PlexAttentionNote)[-MAX_PENDING_PATHS:],
        kept=_rescued_entries(stored.get("kept"), PlexKeptArtist)[-MAX_KEPT_ARTISTS:],
    )
    return document, ("newer" if version > 1 else "rescued")


class PlexAttentionRepository:
    """``plex-attention-<profile>``: read, replace or change the notes and kept artists."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    @staticmethod
    def _key(profile: str) -> str:
        return f"plex-attention-{profile[:49]}"

    def load(self, profile: str) -> PlexAttentionDocument | None:
        """The stored document as far as it can be read (``_read_document``; none for no
        document or a damaged one)."""
        document, status = self._current(profile)
        return None if status in {"none", "damaged"} else document

    def _current(self, profile: str) -> tuple[PlexAttentionDocument, _ReadStatus]:
        with self._session_factory() as session:
            row = session.get(AppSettingModel, self._key(profile))
            return self._read_row(row)

    @staticmethod
    def _read_row(row: AppSettingModel | None) -> tuple[PlexAttentionDocument, _ReadStatus]:
        if row is None:
            return PlexAttentionDocument(), "none"
        document, status = _read_document(row.value)
        if status != "valid":
            diagnostic_event("plex_automatic_sync", stage=f"attention_{status}")
        return document, status

    @staticmethod
    def _skipped_newer() -> None:
        # A later version's document is never overwritten: its notes and kept artists wait for
        # that version (the follow-up itself is saved as usual).
        diagnostic_event("plex_automatic_sync", stage="attention_write_skipped_newer")

    def update(
        self, profile: str, change: Callable[[PlexAttentionDocument], PlexAttentionDocument]
    ) -> bool:
        """Change the stored document under the follow-up's own lock (one writer process). A
        damaged one is replaced, a rescued one keeps its valid entries, and a later version's
        is left as it is."""
        with _UPDATE_LOCK:
            current, status = self._current(profile)
            changed = change(current)
            if status == "newer":
                if changed != current:
                    self._skipped_newer()
                return False
            if current == changed and status != "damaged":
                return False
            self.save(profile, changed)
            return True

    def save(self, profile: str, document: PlexAttentionDocument) -> None:
        with self._session_factory.begin() as session:
            _write(
                session, self._key(profile), document if document.notes or document.kept else None
            )

    def save_followup_notes(
        self,
        profile: str,
        state: PlexFollowUpCheckpoint,
        notes: tuple[PlexAttentionNote, ...],
    ) -> None:
        """Save the follow-up and replace the notes in one transaction (the desktop's
        checkpoint, whose notes changed). The stored kept artists stay, rescued entry by entry;
        a later version's document is left as it is (the follow-up is saved all the same)."""
        followup = PlexFollowUpRepository(self._session_factory)
        with _UPDATE_LOCK, self._session_factory.begin() as session:
            _write(session, followup._key(profile), state if _has_work(state) else None)
            stored, status = self._read_row(session.get(AppSettingModel, self._key(profile)))
            if status == "newer":
                self._skipped_newer()
                return
            document = PlexAttentionDocument.model_construct(
                version=1, notes=notes[-MAX_PENDING_PATHS:], kept=stored.kept
            )
            _write(session, self._key(profile), document if notes or stored.kept else None)

    def update_with_followup(
        self,
        profile: str,
        change: Callable[
            [PlexFollowUpCheckpoint, PlexAttentionDocument],
            tuple[PlexFollowUpCheckpoint, PlexAttentionDocument],
        ],
    ) -> tuple[PlexFollowUpCheckpoint, PlexAttentionDocument]:
        """Change the follow-up and this document together, in one transaction, under the
        follow-up's lock (Keep Plex's artist and its Undo). Returns what is stored now. A
        change to a later version's document is refused (``ValueError``), nothing written."""
        followup = PlexFollowUpRepository(self._session_factory)
        with _UPDATE_LOCK:
            state = followup.load(profile) or PlexFollowUpCheckpoint()
            document, status = self._current(profile)
            new_state, new_document = change(state, document)
            if status == "newer" and new_document != document:
                # Not half done: the follow-up would forget a file whose Keep is not stored.
                self._skipped_newer()
                raise ValueError(NEWER_NOTES_REFUSAL)
            # A later version's document is left as it is; a damaged one is replaced.
            write_document = status != "newer" and (new_document != document or status == "damaged")
            if new_state != state or write_document:
                with self._session_factory.begin() as session:
                    if new_state != state:
                        _write(
                            session,
                            followup._key(profile),
                            new_state if _has_work(new_state) else None,
                        )
                    if write_document:
                        _write(
                            session,
                            self._key(profile),
                            new_document if new_document.notes or new_document.kept else None,
                        )
            return new_state, new_document
