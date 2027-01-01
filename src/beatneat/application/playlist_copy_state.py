"""Which copies of playlists the person wants renewed every night, and how that went (0.9.12).

One row in the settings table. It holds no secret and no list of songs. The renewal itself is
``application/playlist_nightly_copies``.

What can't be read counts as not ticked, so nothing is ever renewed by mistake. That isn't silent:
``lost`` stays until the person makes a choice again, and the page and Activity say it.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime
from threading import Lock
from typing import Any, Final, Literal, get_args

from sqlalchemy.orm import Session

from beatneat.db.engine import SessionFactory
from beatneat.db.models import AppSettingModel

type CopyEnd = Literal["renewed", "current", "left", "kept", "failed", "stopped"]
COPY_ENDS: Final[tuple[CopyEnd, ...]] = get_args(CopyEnd.__value__)
type Lost = Literal["", "new", "told"]

# How many songs a result names.
SONGS_NAMED: Final = 5

_STATE_KEY: Final = "playlist-copies"
_STATE_LOCK: Final = Lock()


@dataclass(frozen=True, slots=True)
class CopyResult:
    """How the last renewal of one copy ended. ``change_id``: its change, for the Undo.
    ``left_out`` counts the songs that aren't in the copy, and ``songs`` names the first of them.
    ``wrote`` and ``digest``: the last one that wrote something, and the playlist it was made
    from."""

    status: CopyEnd
    at: str
    code: str = ""
    message: str = ""
    help: str = ""
    change_id: str | None = None
    written: int = 0
    left_out: int = 0
    songs: tuple[str, ...] = ()
    wrote: str | None = None
    digest: str | None = None

    def document(self) -> dict[str, Any]:
        shown = asdict(self)
        del shown["wrote"], shown["digest"]
        return {**shown, "songs": list(self.songs)}


@dataclass(frozen=True, slots=True)
class Tick:
    """The person's choice to renew a copy. ``by_app``: an AI app made it, with the person's
    permission, and it ends with that. ``copy``: what BeatNeat last knew of the copy, for the page
    when the other program is switched off."""

    since: str
    copy: Mapping[str, Any]
    by_app: bool = False


@dataclass(frozen=True, slots=True)
class Night:
    """The tries of one night. ``window``: when it began."""

    window: str
    tries: int = 0
    run_id: str | None = None
    next_at: str | None = None
    done: bool = False


@dataclass(frozen=True, slots=True)
class CopiesState:
    """What is ticked, by the copy's ID, how each copy fared last, when BeatNeat last renewed
    copies and since when that round counts, and the night's tries. ``lost``: choices were there
    that could not be read (``told``: Activity has it)."""

    ticked: Mapping[str, Tick] = field(default_factory=dict)
    last: Mapping[str, CopyResult] = field(default_factory=dict)
    ran_at: str | None = None
    ran_since: str | None = None
    night: Night | None = None
    lost: Lost = ""


class CopiesStore:
    def __init__(self, sessions: SessionFactory) -> None:
        self.sessions = sessions

    def load(self) -> CopiesState:
        with self.sessions() as session:
            row = session.get(AppSettingModel, _STATE_KEY)
            return _state(None if row is None else row.value)

    def change(self, step: Callable[[CopiesState], CopiesState], now: datetime) -> CopiesState:
        """One step at a time: the page can tick a copy while the others are being renewed."""

        with _STATE_LOCK, self.sessions.begin() as session:
            row = session.get(AppSettingModel, _STATE_KEY)
            state = step(_state(None if row is None else row.value))
            if row is None:
                row = AppSettingModel(key=_STATE_KEY)
                session.add(row)
            row.value, row.updated_at = json.dumps(asdict(state), ensure_ascii=False), now
        return state


def end_app_ticks(session: Session) -> None:
    """The person took back what AI apps may do, so what they ticked ends too, in the same
    transaction. Allowed again, an app has to tick it again."""

    row = session.get(AppSettingModel, _STATE_KEY)
    state = _state(None if row is None else row.value)
    ticked = {name: tick for name, tick in state.ticked.items() if not tick.by_app}
    if row is not None and len(ticked) < len(state.ticked):
        row.value = json.dumps(asdict(replace(state, ticked=ticked)), ensure_ascii=False)
        row.updated_at = datetime.now(UTC)


def _state(value: str | None) -> CopiesState:
    """One choice that can't be read takes no other one with it."""

    try:
        found = {} if value is None else json.loads(value)
        ticks, ends = dict(found.get("ticked") or {}), dict(found.get("last") or {})
        ran = [found.get(name) and _moment(found[name]) for name in ("ran_at", "ran_since")]
        night = _night(found.get("night"))
        lost: Lost = found.get("lost") or ""
    except (AttributeError, TypeError, ValueError):
        return CopiesState(lost="new")
    ticked, last = {}, {}
    for name, end in ends.items():
        try:
            last[name] = _result(end)
        except (AttributeError, TypeError, ValueError):
            # It may say that the person undid the renewal, so without it nothing is renewed.
            if ticks.pop(name, None) is not None:
                lost = "new"
    for name, tick in ticks.items():
        try:
            ticked[name] = _tick(tick)
        except (TypeError, ValueError):
            lost = "new"
    return CopiesState(ticked, last, ran[0], ran[1], night, lost)


def _moment(value: str) -> str:
    """The same text, or an error when it is no moment."""

    datetime.fromisoformat(value)
    return value


def _night(value: Mapping[str, Any] | None) -> Night | None:
    if value is None:
        return None
    night = Night(**value)
    _moment(night.window)
    return night


def _tick(value: Mapping[str, Any]) -> Tick:
    tick = Tick(**value)
    _moment(tick.since)
    if not isinstance(tick.copy, dict):
        raise ValueError("Not a choice.")
    return tick


def _result(value: Mapping[str, Any]) -> CopyResult:
    result = CopyResult(**{**value, "songs": tuple(value.get("songs") or ())})
    _moment(result.at)
    if result.status not in COPY_ENDS:
        raise ValueError("Not a result.")
    return result


__all__ = [
    "COPY_ENDS",
    "SONGS_NAMED",
    "CopiesState",
    "CopiesStore",
    "CopyEnd",
    "CopyResult",
    "Lost",
    "Night",
    "Tick",
    "end_app_ticks",
]
