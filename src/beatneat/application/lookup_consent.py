"""What the saved settings allow right now (0.9.10).

A job is built with the settings of its start. Whether it may still ask a service is another
question, and ``providers/outgoing`` asks it before every request. The answer is the saved
document itself: one small read by its key, parsed again only when its text has changed. A job
that only wants to know whether to go on (many times a second) gets an answer that is at most
half a second old.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from threading import Lock
from typing import Final, Protocol
from weakref import WeakKeyDictionary

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.db.models import AppSettingModel
from beatneat.db.settings_repository import USER_SETTINGS_KEY, UserSettingsRepository
from beatneat.db.unread_settings import readable_settings
from beatneat.providers.http import ObservedCancellation, ProviderHttpError
from beatneat.providers.outgoing import Consent, NotSentError

RECENT_SECONDS: Final = 0.5
STOPPED: Final = "{what} off in Settings. What was found stays; the rest was not looked up."
LOOKUPS_OFF_NOW: Final = STOPPED.format(what="Online lookups are")
UNREADABLE: Final = "The saved settings could not be read, so nothing was sent."


class SettingsUnreadableError(NotSentError):
    """Nothing was sent, because nobody could tell whether it may be: asked again later."""

    def __init__(self) -> None:
        super().__init__(UNREADABLE, retryable=True)


def pause_reason(error: ProviderHttpError) -> str:
    """Why a run that was refused a request (``not_sent``) pauses itself (``runs``)."""

    unreadable = isinstance(error, SettingsUnreadableError)
    return "settings_unreadable" if unreadable else "lookups_off"


class _Saved:
    """One database's saved settings, and when they were last looked at."""

    __slots__ = ("lock", "read_at", "settings", "text")

    def __init__(self) -> None:
        self.lock = Lock()
        self.text: str | None = None
        self.settings: UserSettings | None = None
        self.read_at = float("-inf")


_SAVED: WeakKeyDictionary[SessionFactory, _Saved] = WeakKeyDictionary()
_SAVED_LOCK = Lock()


def saved_settings(
    session_factory: SessionFactory, *, at_most_old: float = 0.0
) -> UserSettings | None:
    """The settings as they are saved now (None: nothing is saved yet)."""

    with _SAVED_LOCK:
        saved = _SAVED.setdefault(session_factory, _Saved())
    with saved.lock:
        if at_most_old and time.monotonic() - saved.read_at < at_most_old:
            return saved.settings
        # Until this reading has succeeded, no answer is recent.
        saved.read_at = float("-inf")
        with session_factory() as session:
            text = session.scalar(
                select(AppSettingModel.value).where(AppSettingModel.key == USER_SETTINGS_KEY)
            )
            if text != saved.text:
                unread = readable_settings(text).problem
                if unread is not None and unread.document:
                    raise ValueError(UNREADABLE)  # nobody can tell what may be sent
                # Parsed from this very text: a save may come between two readings.
                saved.settings = (
                    None if text is None else UserSettingsRepository(session).parse(text)
                )
                saved.text = text
        saved.read_at = time.monotonic()
        return saved.settings


class _Now:
    """The saved settings, as far as ``settings`` (a job's, or a window's in Safe Mode) go:
    lookups that are off in those stay off. They answer alone while nothing is saved yet."""

    __slots__ = ("_factory", "_held", "_settings")

    def __init__(self, session_factory: SessionFactory, settings: UserSettings) -> None:
        self._factory = session_factory
        self._settings = settings
        # The saved settings last seen, and the same with the lookups off.
        self._held = (settings, settings)

    def __call__(self, *, at_most_old: float = 0.0) -> UserSettings:
        saved = saved_settings(self._factory, at_most_old=at_most_old)
        if saved is None:
            return self._settings
        if self._settings.online_lookup_enabled or not saved.online_lookup_enabled:
            return saved
        seen, held = self._held
        if saved is not seen:
            held = saved.model_copy(update={"online_lookup_enabled": False})
            self._held = (saved, held)
        return held


def saved_consent(session_factory: SessionFactory, settings: UserSettings) -> Consent:
    """``providers.outgoing``'s question (:class:`_Now`)."""

    now = _Now(session_factory, settings)

    def consent() -> UserSettings:
        try:
            return now()
        except (SQLAlchemyError, OSError, ValueError) as error:
            raise SettingsUnreadableError from error

    return consent


class LookupsOff(Protocol):
    """Why a job that looks songs up must stop now, or None. ``fresh``: read the settings now,
    not the answer of the last half second."""

    def __call__(self, *, fresh: bool = False) -> str | None: ...


def lookups_off(
    session_factory: SessionFactory,
    settings: UserSettings,
    *,
    musicbrainz: bool = False,
    acoustid: bool = False,
) -> LookupsOff:
    """For a job that is nothing without online lookups (and without MusicBrainz, AcoustID).
    Settings that can't be read stop it too, and it says so: nothing is sent then."""

    current = _Now(session_factory, settings)

    def reason(*, fresh: bool = False) -> str | None:
        try:
            now = current(at_most_old=0.0 if fresh else RECENT_SECONDS)
        except (SQLAlchemyError, OSError, ValueError):
            return UNREADABLE
        if not now.online_lookup_enabled:
            return LOOKUPS_OFF_NOW
        if musicbrainz and not now.musicbrainz_enabled:
            return STOPPED.format(what="MusicBrainz is")
        if acoustid and not now.acoustid_enabled:
            return STOPPED.format(what="AcoustID is")
        return None

    return reason


def until_off(
    is_cancelled: Callable[[], bool] | None, off: LookupsOff | None
) -> Callable[[], bool] | None:
    """A job's own Cancel, which the switch presses too."""

    if off is None:
        return is_cancelled
    return ObservedCancellation(
        lambda: (is_cancelled is not None and is_cancelled()) or off() is not None,
        getattr(is_cancelled, "observer", None),
        caller=getattr(is_cancelled, "limiter_caller", None),
    )


__all__ = [
    "LOOKUPS_OFF_NOW",
    "RECENT_SECONDS",
    "STOPPED",
    "UNREADABLE",
    "LookupsOff",
    "SettingsUnreadableError",
    "lookups_off",
    "pause_reason",
    "saved_consent",
    "saved_settings",
    "until_off",
]
