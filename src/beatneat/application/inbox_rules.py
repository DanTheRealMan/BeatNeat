"""The choices of each Inbox folder, and what it may do by itself (0.9.13).

A folder has its own value for a choice, or it uses the general one from Settings > Inbox. It
writes only under a standing permission (``application/standing_permission``), and only while
nothing allows more than the person allowed (``application/inbox_wider``).

**When something allows more:**

* A choice in the window (``in_window=True``) waits for the person's answer. Until then the folder
  goes on as before.
* Anything else (Settings, a profile, an import, the API, an AI app) counts at once, so the folder
  prepares only until the person answered. It must not write under a rule nobody allowed.
* Another playlist, chosen in the window, needs no question: no file changes, and Undo takes the
  songs out again.

A change that allows less keeps the permission. A click in the window that allows less also makes
the permission itself smaller, so only another click can allow it again.

The permission is for the folder that lay in this place at the click. Another one there, after a
drive or a share was changed, prepares only until the person allowed it too.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, fields, replace
from functools import cached_property
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final

from sqlalchemy.orm import Session

from beatneat.application import standing_permission
from beatneat.application.inbox_wider import (
    FOLLOWED,
    UNREADABLE,
    Terms,
    wider,
    wider_choices,
)
from beatneat.application.intake_inbox import is_manual_lane
from beatneat.application.standing_permission import (
    CHANGED,
    NO_PLACE,
    Given,
    Owner,
    PermissionLine,
    PermissionPreview,
    PermissionRefusedError,
    running,
    running_grant,
)
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.db.inbox_repository import FolderRow, InboxFolderRepository
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.repositories import RootRepository
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.db.standing_permission_repository import file_number
from beatneat.domain.inbox import (
    FOLDER_CHOICES,
    ChoiceChange,
    InboxChoices,
    InboxFolder,
    InboxGrant,
    PermissionState,
    Wider,
    checked_choice,
    choices_document,
    choices_of,
    stored_choice,
)
from beatneat.filesystem.path_identity import library_key

# The general choices are ordinary settings named "intake_…". What a library without a saved
# setting starts with; a folder that isn't allowed anything yet still prepares only.
_GENERAL: Final[Mapping[str, object]] = MappingProxyType(
    {
        item.name: getattr(InboxChoices(mode="clean_and_file"), item.name)
        for item in fields(InboxChoices)
        if item.name != "destination"
    }
)
NOT_A_FOLDER: Final = "This isn't one of your Inbox folders."
PREPARES_ONLY: Final = (
    'This folder prepares only. Choose "Clean and file" or "My choice" first, then give the '
    "permission."
)
NO_DESTINATION: Final = (
    "Choose where finished songs go. It has to be one of your music folders, outside every Inbox "
    "folder and outside the recovery folder."
)
CANT_READ: Final = (
    "BeatNeat can't read a choice of this folder, so the folder prepares only. Set its choices "
    "again."
)
CANT_READ_GENERAL: Final = (
    "BeatNeat can't read an Inbox choice that counts for all folders, so every folder prepares "
    "only. Set it again in Settings."
)
UNKNOWN_CHOICE: Final = (
    "This version of BeatNeat doesn't know a choice of this folder ({}), so the folder prepares "
    "only. Install the newest version to use it."
)
NOTHING_ON: Final = "Every step is off, so there is nothing to allow."
AROUND_MUSIC: Final = (
    "One of your music folders is this folder or lies in it, so all its songs would count as new. "
    "The folder prepares only. Choose another Inbox folder."
)
WITH_RECOVERY: Final = (
    "This folder and the recovery folder lie in one another, so the files that Undo needs would "
    "count as new songs. The folder prepares only. Choose another place for one of them."
)
NOT_REACHED: Final = (
    "BeatNeat can't reach this folder now, or its drive can't tell which folder it is. Connect the "
    "drive and try again, or choose another folder."
)
ANOTHER_FOLDER: Final = (
    "Another folder lies in the place of the one you allowed, so it prepares only. Look at the "
    "permission again."
)
_PROGRAM_NAMES: Final = {
    "plex": "Plex",
    "kodi": "Kodi",
    "jellyfin": "Jellyfin",
    "emby": "Emby",
    "navidrome": "Navidrome",
    "jriver": "JRiver",
    "playlist_file": "a playlist file",
}


@dataclass(frozen=True, slots=True)
class _Now:
    """The settings as one transaction sees them."""

    settings: UserSettings
    # Settings this version couldn't read. They never count as allowed.
    unread: frozenset[str]
    music: tuple[Path, ...]

    @classmethod
    def read(cls, session: Session) -> _Now:
        repository = UserSettingsRepository(session)
        settings, unread = repository.read(), repository.unread()
        names = frozenset(() if unread is None else unread.names)
        if unread is not None and unread.document:
            names = frozenset(UserSettings.model_fields)
        return cls(
            settings,
            names,
            tuple(root.path for root in RootRepository(session).list_roots()),
        )

    def followed(self) -> dict[str, object]:
        return {
            key: UNREADABLE if key in self.unread else getattr(self.settings, key, UNREADABLE)
            for key in FOLLOWED
        }

    def general(self) -> dict[str, Any]:
        """The choices for all folders, without those that can't be read (``unread_general``)."""

        values = dict(_GENERAL)
        for name in _GENERAL:
            key = f"intake_{name}"
            if key not in self.unread and hasattr(self.settings, key):
                value = getattr(self.settings, key)
                if name == "playlist_folder" and not value:
                    continue
                values[name] = checked_choice(name, value)
        return values

    def unread_general(self) -> bool:
        return any(f"intake_{name}" in self.unread for name in _GENERAL)

    def inboxes(self) -> tuple[Path, ...]:
        return tuple(Path(folder) for folder in self.settings.intake_folders)

    def recovery(self) -> tuple[Path, ...]:
        folders = (self.settings.backup_directory, self.settings.secondary_recovery_directory)
        return tuple(Path(folder) for folder in folders if folder)

    def takes_songs(self, place: Path) -> bool:
        """Whether finished songs may go there: a saved music folder, outside every Inbox."""

        if normalize_path(place) not in {normalize_path(root) for root in self.music}:
            return False
        return not is_manual_lane(place, (*self.inboxes(), *self.recovery()))

    def misplaced(self, folder: Path) -> str | None:
        """Why more than new songs would lie in this Inbox folder, or None."""

        music = [*self.music]
        if self.settings.plex_enabled and self.settings.plex_windows_root:
            music.append(Path(self.settings.plex_windows_root))
        if any(is_manual_lane(root, (folder,)) for root in music):
            return AROUND_MUSIC
        if any(
            is_manual_lane(place, (folder,)) or is_manual_lane(folder, (place,))
            for place in self.recovery()
        ):
            return WITH_RECOVERY
        return None

    def first_music_folder(self) -> Path | None:
        return next((root for root in self.music if self.takes_songs(root)), None)


def missing_choice(choices: InboxChoices) -> str:
    """A run needs these choices before it can change even the first song."""
    if choices.move and choices.destination is None:
        return "destination"
    if choices.playlist or choices.playlist_ids:
        if not choices.playlist_programs:
            return "playlist_program"
        if "playlist_file" in choices.playlist_programs and (
            not choices.playlist_folder or not choices.playlist_folder.is_absolute()
        ):
            return "playlist_folder"
    return ""


def choice_problem(choices: InboxChoices) -> str | None:
    return {
        "destination": NO_DESTINATION,
        "playlist_program": "Choose a program for the playlist.",
        "playlist_folder": "Choose a folder for the playlist file.",
    }.get(missing_choice(choices))


class InboxRules:
    """The one place that knows the choices and the permission of each folder."""

    def __init__(self, session_factory: SessionFactory) -> None:
        self._sessions = session_factory

    def folders(self) -> tuple[InboxFolder, ...]:
        """Every Inbox folder in the order of the settings, with its choices as they count now."""

        with self._sessions() as session:
            now = _Now.read(session)
            return tuple(_Folder(session, now, path).record() for path in now.inboxes())

    def choices(self, folder: Path) -> InboxChoices:
        """The folder's own value for each choice, else the general one."""

        with self._sessions() as session:
            return _Folder(session, _Now.read(session), folder).choices()

    def change(
        self,
        folder: Path,
        values: Mapping[str, Any],
        *,
        in_window: bool = False,
        save_before_asking: bool = False,
    ) -> ChoiceChange:
        """Save choices of one folder. None as a value goes back to the general choice.

        The playlist "" means no playlist. Allows a change more than the permission does, the old
        choice goes on until the person answered (``in_window``), or the folder prepares only until
        then (everybody else). To answer No in the window, send the old value again.

        ``in_window=True`` is only for a click in the window. No operation may pass it on.
        Settings saves before asking. A wider choice then stops the old permission immediately.
        """

        wanted = _checked(values)
        place = wanted.get("destination")
        if place is not None and not Path(place).is_dir():
            raise ValueError("BeatNeat can't reach the folder for finished songs.")
        with self._sessions.begin() as session:
            UserSettingsRepository(session).lock_for_update()
            now = _Now.read(session)
            if place is not None and not now.takes_songs(Path(place)):
                raise ValueError(NO_DESTINATION)
            one = _Folder(session, now, folder)
            saved = one.change(wanted, in_window=in_window, save_before_asking=save_before_asking)
            record = one.record()
            return ChoiceChange(record, saved, record.asks)

    def preview_permission(self, folder: Path) -> PermissionPreview:
        """What the dialog shows, with an id that works once."""

        with self._sessions() as session:
            return _Folder(session, _Now.read(session), folder).preview()

    def give_permission(self, folder: Path, confirmation_id: str) -> InboxFolder:
        """Only for the click in the window. Raises ``PermissionRefusedError`` with the reason.

        There is no operation, HTTP, MCP or command line call for it, and there must not be one.
        """

        with self._sessions.begin() as session:
            UserSettingsRepository(session).lock_for_update()
            one = _Folder(session, _Now.read(session), folder)
            one.give(confirmation_id)
            return one.record()

    def withdraw_permission(self, folder: Path) -> InboxFolder:
        """Take the permission back. Everybody may, and it counts for the next write."""

        with self._sessions.begin() as session:
            UserSettingsRepository(session).lock_for_update()
            one = _Folder(session, _Now.read(session), folder)
            one.withdraw()
            return one.record()

    def grant(self, folder: Path) -> InboxGrant | None:
        """What a run of this folder may do now. None: it prepares only."""

        with self._sessions() as session:
            return _Folder(session, _Now.read(session), folder).grant()


class _Folder:
    """One folder inside one transaction."""

    def __init__(self, session: Session, now: _Now, folder: Path) -> None:
        key = normalize_path(folder)
        path = next((item for item in now.inboxes() if normalize_path(item) == key), None)
        if path is None:
            raise ValueError(NOT_A_FOLDER)
        self._session = session
        self._now = now
        self._path = path
        self._rows = InboxFolderRepository(session)
        self._row: FolderRow | None = self._rows.row(path)

    # -- what counts now --------------------------------------------------------------------

    @property
    def _own(self) -> Mapping[str, Any]:
        """The folder's own values. Without a permission nothing waits for an answer."""

        if self._row is None or not self._row.asked:
            return {} if self._row is None else self._row.own
        if self._counting() is None:
            return _merged(self._row.own, self._row.asked)
        return self._row.own

    @property
    def _asked(self) -> Mapping[str, Any]:
        return {} if self._row is None else self._row.asked

    @property
    def _owner(self) -> Owner:
        # A folder without a row never had a permission. Its path tells its preview from the one
        # of another new folder.
        new = f"new:{normalize_path(self._path)}"
        return Owner("inbox folder", new if self._row is None else str(self._row.id))

    @cached_property
    def _number(self) -> list[int] | None:
        """Which folder lies here now. None: none does, or the drive doesn't tell."""

        try:
            return file_number(self._path)
        except (OSError, ValueError):
            return None

    def _counting(self) -> Given | None:
        """The permission that counts for the folder that lies here now.

        A folder that isn't there keeps its permission: there is nothing in it to work on.
        """

        given = standing_permission.counting(self._session, self._owner)
        if given is None or self._number is None or _folder_of(given) == self._number:
            return given
        return None

    def choices(self, own: Mapping[str, Any] | None = None) -> InboxChoices:
        """The choices with these own values. With a ``trouble`` the folder prepares only."""

        own = self._own if own is None else own
        choices = self._chosen(own)
        return replace(choices, mode="prepare_only") if self.trouble(own) else choices

    def _chosen(self, own: Mapping[str, Any]) -> InboxChoices:
        values = self._now.general()
        for name, value in own.items():
            with suppress(ValueError):
                values[name] = checked_choice(name, value)
        place = values.pop("destination", None)
        if place is None:
            place = self._now.first_music_folder()
        elif not self._now.takes_songs(place):
            place = None  # the music folder was removed, or an Inbox folder is around it now
        return InboxChoices(destination=place, **values)

    def trouble(self, own: Mapping[str, Any] | None = None) -> str | None:
        """Why no permission can count: a choice that this version doesn't know or can't read, so
        it can't tell what that would allow, or a place where more than new songs lie."""

        own = self._own if own is None else own
        unknown = sorted(name for name in own if name not in FOLDER_CHOICES)
        if unknown:
            return UNKNOWN_CHOICE.format(", ".join(unknown))
        if self._now.unread_general():
            return CANT_READ_GENERAL
        if self._row is not None and not self._row.readable:
            return CANT_READ
        for name, value in own.items():
            try:
                checked_choice(name, value)
            except ValueError:
                return CANT_READ
        return self._now.misplaced(self._path)

    def _terms(self, own: Mapping[str, Any] | None = None) -> Terms:
        return Terms(self.choices(own), self._now.followed())

    def _with_asked(self) -> dict[str, Any]:
        return _merged(self._own, self._asked)

    def _allowed(self) -> tuple[Given, Terms | None] | None:
        """The permission that wasn't taken back, and what it was given for (None: unreadable)."""

        given = self._counting()
        return None if given is None else (given, _terms_of(given))

    def record(self) -> InboxFolder:
        choices, problem = self.choices(), self.trouble()
        state: PermissionState = standing_permission.state(self._session, self._owner)
        asks: tuple[Wider, ...] = ()
        if state == "given":
            allowed = self._allowed()
            if allowed is None:
                state, problem = "ended", problem or ANOTHER_FOLDER
            else:
                if _more(allowed[1], self._terms()):
                    state = "asks"
                asks = _more(allowed[1], self._terms(self._with_asked()))
        last = standing_permission.last_given(self._session, self._owner)
        return InboxFolder(
            self._path,
            choices,
            own=frozenset(self._own),
            permission=state,
            asks=asks,
            given_at=None if last is None else last.at,
            problem=problem,
        )

    def grant(self) -> InboxGrant | None:
        allowed = self._allowed()
        terms = self._terms()
        if allowed is None or terms.choices.mode == "prepare_only" or _more(allowed[1], terms):
            return None
        if self._number is None:  # nothing to work on, or no way to tell which folder it is
            return None
        return InboxGrant(
            allowed[0].id, self._path, terms.choices, MappingProxyType(dict(terms.followed))
        )

    def holds(self, grant: InboxGrant) -> bool:
        now = self.grant()
        if now is None or now.id != grant.id:
            return False
        # What allows less now counts at once, so the run asks for a new grant.
        return not wider(Terms(now.choices, now.followed), Terms(grant.choices, grant.followed))

    # -- changes ----------------------------------------------------------------------------

    def _save(self, own: Mapping[str, Any], asked: Mapping[str, Any]) -> None:
        if self._row is None:
            self._row = self._rows.ensure(self._path)
        self._rows.save(self._row.id, own, asked)
        self._row = replace(self._row, own=dict(own), asked=dict(asked), readable=True)

    def change(
        self, wanted: Mapping[str, Any], *, in_window: bool, save_before_asking: bool = False
    ) -> frozenset[str]:
        given = self._allowed()
        own, asked = dict(self._own), dict(self._asked if given and not save_before_asking else {})
        if (
            "playlist" in wanted
            and "playlist_ids" not in wanted
            and (self._chosen(own).playlist_ids or asked.get("playlist_ids"))
            and checked_choice("playlist", wanted["playlist"]) != self._chosen(own).playlist
        ):
            # The IDs belong to the playlist that was named before.
            wanted = {**wanted, "playlist_ids": []}
        if self._row is not None and not self._row.readable:
            # The saved choices are damaged. What the person chooses now is all that is known.
            own.setdefault("mode", "prepare_only")
        allowed = given if in_window else None
        saved = set()
        for name, value in wanted.items():
            trial = _merged(own, {name: value})
            if allowed is not None and not save_before_asking:
                before = _more(allowed[1], self._terms(own))
                new = {row.name for row in _more(allowed[1], self._terms(trial))} - {
                    row.name for row in before
                }
                if new and new <= {"playlist", "playlist_ids"} and allowed[1] is not None:
                    allowed = self._same_with_playlist(allowed[0], allowed[1], trial)
                elif new:
                    asked[name] = value
                    continue
            own = trial
            asked.pop(name, None)
            saved.add(name)
        if allowed is not None and allowed[1] is not None:
            self._allow_less(allowed[0], allowed[1], self._chosen(own), saved)
        self._save(own, asked)
        return frozenset(saved)

    def _same_with_playlist(
        self, given: Given, allowed: Terms, trial: Mapping[str, Any]
    ) -> tuple[Given, Terms | None]:
        """The same permission with the playlist the person just chose in the window."""

        chosen = self._chosen(trial)
        terms = replace(
            allowed,
            choices=replace(
                allowed.choices, playlist=chosen.playlist, playlist_ids=chosen.playlist_ids
            ),
        )
        self._give(terms, _folder_of(given))
        newer = standing_permission.counting(self._session, self._owner)
        if newer is None:
            raise PermissionRefusedError(NO_PLACE)
        return newer, terms

    def _allow_less(
        self, given: Given, allowed: Terms, now: InboxChoices, clicked: Iterable[str]
    ) -> None:
        """Make the permission as small as the choices the person just clicked.

        Otherwise a program, a profile or an old backup could switch on again what the person
        switched off. Only what allows less is taken over; more needs its own yes.
        """

        less = allowed.choices
        for name in sorted(clicked):
            one = replace(less, **{name: getattr(now, name)})
            if not _choices_allow_more(less, one):
                less = one
        if not _choices_allow_more(less, allowed.choices):
            return
        # The smaller permission can't be saved: then none counts, and BeatNeat asks.
        with suppress(PermissionRefusedError):
            self._give(replace(allowed, choices=less), _folder_of(given))

    def _give(self, terms: Terms, folder: object) -> None:
        """The permission again for the same folder, after a click that needs no dialog."""

        document = _document(terms, folder)
        shown = standing_permission.confirmation_id(self._session, self._owner, document)
        standing_permission.give(self._session, self._owner, document, shown)

    def _problem(self, terms: Terms) -> str | None:
        trouble = self.trouble(self._with_asked())
        if trouble:
            return trouble
        if self._number is None:
            return NOT_REACHED
        choices = terms.choices
        if problem := choice_problem(choices):
            return problem
        if choices.mode == "prepare_only":
            return PREPARES_ONLY
        steps = (choices.repair, choices.tempo_key, choices.mood, choices.tags, choices.move)
        if not any(steps) and choices.loudness == "off" and choices.copies in ("ask", "both"):
            return NOTHING_ON if not _playlist_of(choices) else None
        return None

    def preview(self) -> PermissionPreview:
        terms = self._terms(self._with_asked())
        problem = self._problem(terms)
        last = standing_permission.last_given(self._session, self._owner)
        may, asks, never = _lines(terms, self._now.settings)
        return PermissionPreview(
            "" if problem else self._confirmation(terms),
            may,
            asks,
            never,
            new=() if last is None else _more(_terms_of(last), terms),
            problem=problem,
        )

    def _confirmation(self, terms: Terms) -> str:
        return standing_permission.confirmation_id(
            self._session, self._owner, _document(terms, self._number), self._sentences(terms)
        )

    def _sentences(self, terms: Terms) -> list[str]:
        """Every sentence of the dialog, so that its id works for exactly what it said."""

        return [line.text for part in _lines(terms, self._now.settings) for line in part]

    def give(self, shown_id: str) -> None:
        terms = self._terms(self._with_asked())
        problem = self._problem(terms)
        if problem:
            raise PermissionRefusedError(problem)
        if self._row is None:
            # The preview was made before the folder had a row and a number.
            if shown_id != self._confirmation(terms):
                raise PermissionRefusedError(CHANGED)
            self._save({}, {})
            shown_id = self._confirmation(terms)
        standing_permission.give(
            self._session,
            self._owner,
            _document(terms, self._number),
            shown_id,
            self._sentences(terms),
        )
        own = self._with_asked()
        if terms.choices.move:
            # So that a new music folder doesn't move the place the person just allowed.
            own["destination"] = str(terms.choices.destination)
        self._save(own, {})

    def withdraw(self) -> None:
        if standing_permission.withdraw(self._session, self._owner) or self._asked:
            # Without a permission nothing has to wait for an answer.
            self._save(self._with_asked(), {})


def holds(grant: InboxGrant, session: Session) -> bool:
    """Whether this permission still counts. Ask inside every transaction that writes.

    False means: stop before this write and call ``InboxRules.grant`` again. It gives a new grant
    when a choice or a followed setting only allows less, and None when the folder prepares only.
    """

    try:
        return _Folder(session, _Now.read(session), grant.folder).holds(grant)
    except ValueError:  # the folder isn't an Inbox folder any more
        return False


def rules_now(folder: Path, session: Session) -> str:
    """A short mark of everything that decides what this folder may do now.

    A plan is good only while the mark stays the same: also a rule that allows less counts at once.
    """

    try:
        terms = _Folder(session, _Now.read(session), folder)._terms()
    except ValueError:  # the folder isn't an Inbox folder any more
        return ""
    document = _document(terms, None)
    return hashlib.sha256(json.dumps(document, sort_keys=True, default=str).encode()).hexdigest()[
        :32
    ]


def inner_folders(folder: Path, session: Session) -> tuple[Path, ...]:
    """The other Inbox folders that lie inside this one. Their songs are theirs."""

    mine = Path(library_key(folder))
    return tuple(
        Path(other)
        for other in UserSettingsRepository(session).read().intake_folders
        if (key := Path(library_key(other))) != mine and key.is_relative_to(mine)
    )


def may_work_on(paths: Sequence[Path], session: Session) -> bool:
    """Whether the present work runs under a permission for exactly these songs.

    True only inside ``running(grant)``, for songs of that grant's folder, while it holds. A song
    in an Inbox folder that lies inside another one belongs to the inner folder.
    """

    grant = running_grant()
    if not paths or not isinstance(grant, InboxGrant):
        return False
    folders = [
        Path(library_key(folder))
        for folder in UserSettingsRepository(session).read().intake_folders
    ]
    mine = Path(library_key(grant.folder))
    for path in paths:
        song = Path(library_key(path))
        around = [folder for folder in folders if song != folder and song.is_relative_to(folder)]
        if not around or max(around, key=lambda folder: len(folder.parts)) != mine:
            return False
    return holds(grant, session)


def _more(allowed: Terms | None, now: Terms) -> tuple[Wider, ...]:
    if allowed is None:  # the saved permission can't be read, so nothing is known to be allowed
        return () if now.choices.mode == "prepare_only" else (Wider("permission", "", ""),)
    return wider(allowed, now)


def _choices_allow_more(allowed: InboxChoices, now: InboxChoices) -> bool:
    """Compares the steps also while one of them prepares only."""

    begins = allowed.mode == "prepare_only" and now.mode != "prepare_only"
    return begins or bool(wider_choices(allowed, now))


def _merged(own: Mapping[str, Any], more: Mapping[str, Any]) -> dict[str, Any]:
    """``own`` with these values. None goes back to the general choice."""

    values = {**own, **more}
    return {name: value for name, value in values.items() if value is not None}


def _checked(values: Mapping[str, Any]) -> dict[str, Any]:
    """The values as they are saved, in a fixed order. A playlist "" stays "": no playlist."""

    checked: dict[str, Any] = {}
    for name in sorted(values):
        if name not in FOLDER_CHOICES:
            raise ValueError(f"An Inbox folder can't have its own choice for {name}.")
        value = values[name]
        if value is None:
            checked[name] = None
        elif name == "playlist":
            checked[name] = checked_choice(name, value) or ""
        else:
            checked[name] = stored_choice(checked_choice(name, value))
    return checked


def _document(terms: Terms, folder: object) -> dict[str, Any]:
    return {
        "folder": folder,
        "choices": choices_document(terms.choices),
        "followed": dict(terms.followed),
        "steps_do": terms.steps_do,
    }


def _terms_of(given: Given) -> Terms | None:
    """What a permission was given for, or None when it can't be read."""

    saved = given.choices or {}
    choices, followed, steps = (saved.get(key) for key in ("choices", "followed", "steps_do"))
    if not isinstance(choices, dict) or not isinstance(followed, dict) or type(steps) is not int:
        return None
    try:
        return Terms(choices_of(choices), followed, steps)
    except ValueError:
        return None


def _folder_of(given: Given) -> object:
    """Which folder the permission was given for, as ``file_number`` told it."""

    return (given.choices or {}).get("folder")


def _playlist_of(choices: InboxChoices) -> bool:
    return bool(choices.playlist and choices.playlist_programs)


def _lines(
    terms: Terms, settings: UserSettings
) -> tuple[tuple[PermissionLine, ...], tuple[PermissionLine, ...], tuple[PermissionLine, ...]]:
    """The dialog: what the folder may do without asking, when it asks, and what never happens."""

    choices, followed = terms.choices, terms.followed
    may: list[PermissionLine] = []
    if choices.tags and followed.get("embed_artwork") is not False:
        may.append(PermissionLine("tags_and_cover", "write tags and a cover"))
    elif choices.tags:
        may.append(PermissionLine("tags", "write tags (covers are off)"))
    if choices.tempo_key:
        may.append(PermissionLine("tempo_key", "add tempo and key"))
    if choices.mood:
        may.append(PermissionLine("mood", "add the mood"))
    if choices.loudness != "off" and followed.get("loudness_tags_enabled") is not False:
        may.append(
            PermissionLine(
                "loudness", "write playback loudness tags, so that all songs play equally loud"
            )
        )
    if choices.repair:
        may.append(PermissionLine("repair", "repair files when nothing gets lost"))
    if choices.move:
        place = {"destination": str(choices.destination)}
        if followed.get("path_update_mode") == "keep_current":
            may.append(
                PermissionLine(
                    "move", f"move songs to {choices.destination} and keep their names", place
                )
            )
        else:
            may.append(
                PermissionLine(
                    "rename_and_move", f"rename songs and move them to {choices.destination}", place
                )
            )
        if choices.remove_empty:
            may.append(
                PermissionLine(
                    "remove_empty", "remove an album folder of the Inbox after its last song"
                )
            )
    may += _copy_lines(choices)
    if _playlist_of(choices):
        names = [_PROGRAM_NAMES[program] for program in choices.playlist_programs]
        values: dict[str, object] = {
            "playlist": choices.playlist,
            "programs": choices.playlist_programs,
        }
        text = f"add them to {choices.playlist} in {_listed(names)}"
        if "playlist_file" in choices.playlist_programs and choices.playlist_folder:
            values["folder"] = str(choices.playlist_folder)
            text += f" (the file lies in {choices.playlist_folder})"
        may.append(PermissionLine("playlist", text, values))
    return tuple(may), _asks(choices, followed, settings), _never(choices)


def _copy_lines(choices: InboxChoices) -> list[PermissionLine]:
    if choices.copies == "ask":
        return []
    if choices.copies == "both":
        return [PermissionLine("copies_both", "file a new copy beside the song you have")]
    lines = [
        PermissionLine(
            "copies_better",
            "keep the better one when you already have a song, and put the other one in the "
            "recovery folder",
        )
        if choices.copies == "better"
        else PermissionLine(
            "copies_new",
            "put a new copy in the place of the song you have, and put the old file in the "
            "recovery folder",
        )
    ]
    texts = {
        "old": "give the new file the tags and the cover of your old song",
        "new": "keep the tags and the cover of the new file",
        "new_fill_gaps": "keep the tags and the cover of the new file, and fill gaps from your "
        "old song",
    }
    return [*lines, PermissionLine(f"copy_tags_{choices.copy_tags}", texts[choices.copy_tags])]


def _asks(
    choices: InboxChoices, followed: Mapping[str, object], settings: UserSettings
) -> tuple[PermissionLine, ...]:
    lines = [
        PermissionLine("not_sure", "when it is not sure (the sure songs of that album go ahead)")
        if choices.unsure_album == "sure_songs"
        else PermissionLine("not_sure_album", "when it is not sure (the whole album waits)")
    ]
    if choices.copies == "ask":
        lines.append(PermissionLine("have_it", "when you already have a song"))
    elif choices.copies != "both":
        lines.append(
            PermissionLine(
                "copy_would_lose",
                "when a lossless song would go for a lossy one, when the new song is shorter or "
                "damaged, and before a whole album is replaced",
            )
        )
        if followed.get("local_removal_destination") != "managed_recovery":
            lines.append(
                PermissionLine("recycle_bin", "before a file goes to the Windows recycle bin")
            )
    errors = settings.batch_failure_limit
    lines.append(
        PermissionLine("errors", f"after {errors} file errors in a row", {"errors": errors})
    )
    lines.append(
        PermissionLine(
            "many_songs",
            f"when more than {choices.daily_limit:,} songs arrive in one day",
            {"songs": choices.daily_limit},
        )
    )
    return tuple(lines)


def _never(choices: InboxChoices) -> tuple[PermissionLine, ...]:
    return (
        PermissionLine("delete", "deletes a song for good"),
        PermissionLine("lossless", "swaps a lossless copy for a smaller one"),
        PermissionLine("sound", "changes or cuts the sound"),
        PermissionLine("other_songs", "touches any other song you already have")
        if choices.copies in ("better", "new")
        else PermissionLine("your_songs", "touches the songs you already have"),
    )


def _listed(names: Sequence[str]) -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def check_running_permission(session: Session, songs: Sequence[Path] = ()) -> None:
    """Check an Inbox write inside its journal transaction. Manual tools have no grant.

    ``songs``: the files that are about to change. They have to lie in the folder of the grant.
    """
    grant = running_grant()
    if isinstance(grant, InboxGrant) and not (
        may_work_on(songs, session) if songs else holds(grant, session)
    ):
        from beatneat.ui.messages_inbox_run import INBOX_RUN_PERMISSION

        raise PermissionRefusedError(INBOX_RUN_PERMISSION())


__all__ = [
    "ANOTHER_FOLDER",
    "AROUND_MUSIC",
    "CANT_READ",
    "CANT_READ_GENERAL",
    "CHANGED",
    "NOT_A_FOLDER",
    "NOT_REACHED",
    "NO_DESTINATION",
    "NO_PLACE",
    "PREPARES_ONLY",
    "UNKNOWN_CHOICE",
    "WITH_RECOVERY",
    "InboxChoices",
    "InboxFolder",
    "InboxGrant",
    "InboxRules",
    "PermissionPreview",
    "PermissionRefusedError",
    "Terms",
    "Wider",
    "check_running_permission",
    "holds",
    "inner_folders",
    "may_work_on",
    "running",
    "wider",
]
