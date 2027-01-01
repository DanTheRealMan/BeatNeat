"""What the Sound workshop's operations answer, as the page reads it (0.9.11).

The only place of the page that knows the names inside ``library.sound``'s documents. Everything
is read here once and checked: a missing count is never read as "none".
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import PureWindowsPath
from typing import Any, Final

from beatneat.application.sound_choice import SILENT_SONG
from beatneat.domain.sound_chain import (
    SoundChain,
    SoundChainError,
    SoundMark,
    StepKind,
    from_document,
    to_document,
)
from beatneat.domain.sound_plan import LOST_MIX
from beatneat.ui import messages_tools_audio as labels
from beatneat.ui.sound_words import said_by_service
from beatneat.ui.tool_server_service import ToolService

PLAN: Final = "library.sound.plan"
CHECK: Final = "library.sound.check"
ROWS: Final = "library.sound.rows"
PREVIEW: Final = "library.sound.preview"
EXECUTE: Final = "library.sound.execute"
UNDO: Final = "library.sound.undo"
RECIPES: Final = "library.sound.recipes"
SAVE_RECIPE: Final = "library.sound.recipes.save"
DELETE_RECIPE: Final = "library.sound.recipes.delete"

# The states of a song: a new file, a copy as it is, nothing to do, waits for something, can't.
READY: Final = "ready"
COPY: Final = "copy"
UNNEEDED: Final = "unneeded"
HELD: Final = "held"
REFUSED: Final = "refused"
STATES: Final = (READY, COPY, UNNEEDED, HELD, REFUSED)
_STEPS: Final = "steps"
# How many songs one answer lists at most.
PAGE: Final = 1_000

type Document = Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class SoundFacts:
    """What is known of a song before or after. None: not known."""

    format: str = ""
    lossless: bool | None = None
    bitrate_kbps: int | None = None
    sample_rate_hz: int | None = None
    bits: int | None = None
    channels: int | None = None
    seconds: float | None = None
    size_bytes: int | None = None
    loudness_lufs: float | None = None
    true_peak_dbtp: float | None = None
    range_lu: float | None = None
    estimated: bool = False


@dataclass(frozen=True, slots=True)
class DoneStep:
    kind: str
    name: str
    detail: str = ""


@dataclass(frozen=True, slots=True)
class LeftStep:
    kind: str
    reason: str


@dataclass(frozen=True, slots=True)
class SoundRow:
    """One song and what the chain does to it."""

    path: str
    status: str
    change: Any = None
    target: str = ""
    reason: str = ""
    tick: bool = False
    can_undo: bool = False
    mark: SoundMark = SoundMark.CHANGES
    made_from_lossy: bool = False
    gain_db: float | None = None
    peak_limited: bool = False
    steps: tuple[DoneStep, ...] = ()
    left_out: tuple[LeftStep, ...] = ()
    notes: tuple[str, ...] = ()
    # What the write said of this song, such as chapter marks that went with the cut.
    written_notes: tuple[str, ...] = ()
    before: SoundFacts = field(default_factory=SoundFacts)
    after: SoundFacts = field(default_factory=SoundFacts)
    attenuation_db: float = 0

    @property
    def name(self) -> str:
        return PureWindowsPath(self.path).name

    @property
    def writes(self) -> bool:
        return self.status in {READY, COPY}


@dataclass(frozen=True, slots=True)
class SoundRows:
    """One answer of ``rows``."""

    items: tuple[SoundRow, ...]
    total: int
    counts: Mapping[str, int]
    # The place behind the last of them. It stays right when songs leave their state meanwhile.
    next_after: int = 0


@dataclass(frozen=True, slots=True)
class SoundEstimate:
    """How much a chain writes and how long it takes. None: not known."""

    check_seconds: float | None = None
    write_seconds: float | None = None
    new_bytes: int | None = None
    backup_bytes: int | None = None
    free_bytes: int | None = None


@dataclass(frozen=True, slots=True)
class SoundScope:
    """What ``plan`` says of the chosen songs, before any of them is read."""

    total: int
    possible: int
    away: int
    gone: int
    missing: frozenset[StepKind] = frozenset()
    blocked: str = ""
    # Another tool's operations check and write this chain (Audio leveling, Trim).
    elsewhere: bool = False
    notice: str = ""
    estimate: SoundEstimate = field(default_factory=SoundEstimate)
    # How many songs there are of each extension, also of those that were not chosen.
    kinds: Mapping[str, int] = field(default_factory=dict)
    # Songs that a step may not be possible for: this FFmpeg needs to know where more than two
    # channels belong.
    too_many_channels: int = 0


@dataclass(frozen=True, slots=True)
class SoundReview:
    """What exactly will be written, after the chosen songs were looked at again."""

    confirmation: str
    left_out: Mapping[str, str]
    undo: str
    estimate: SoundEstimate
    # The document itself, for what it says of playlists.
    playlists: Document = field(default_factory=dict, compare=False)


def request(scope: Mapping[str, Any], chain: SoundChain, recipe_id: str = "") -> dict[str, Any]:
    """The arguments of ``plan`` and ``check``."""

    asked: dict[str, Any] = {"scope": dict(scope), "chain": to_document(chain)}
    if recipe_id:
        asked["recipe_id"] = recipe_id
    return {"request": asked}


def read_scope(found: Document) -> SoundScope:
    missing = {str(kind) for kind in found.get("missing_steps") or ()}
    blocked = found.get("blocked")
    return SoundScope(
        int(found["total"]),
        int(found["potential_count"]),
        int(found["out_of_reach_count"]),
        int(found["gone_count"]),
        frozenset(kind for kind in StepKind if kind.value in missing),
        blocked if isinstance(blocked, str) else "",
        str(found.get("page") or _STEPS) != _STEPS,
        str(found.get("notice") or ""),
        read_estimate(found.get("estimate")),
        {str(suffix): int(count) for suffix, count in (found.get("kinds") or {}).items()},
        int(found.get("too_many_channels_count") or 0),
    )


def read_estimate(found: Any) -> SoundEstimate:
    known = found if isinstance(found, Mapping) else {}
    return SoundEstimate(
        _number(known, "check_seconds"),
        _number(known, "write_seconds"),
        _whole(known, "new_bytes"),
        _whole(known, "backup_bytes"),
        _whole(known, "free_bytes"),
    )


def read_page(
    service: ToolService,
    run_id: str,
    *,
    status: str = "",
    after: int = 0,
    offset: int = 0,
    limit: int = PAGE,
) -> SoundRows:
    asked = {"check_run_id": run_id, "after": after, "offset": offset, "limit": min(limit, PAGE)}
    found = service.invoke(ROWS, asked | ({"status": status} if status else {}))
    return SoundRows(
        tuple(read_row(item) for item in found["items"]),
        int(found["total"]),
        {state: int(found["counts"].get(state) or 0) for state in STATES},
        int(found["next_after"]),
    )


def read_row(item: Document) -> SoundRow:
    status = str(item["status"])
    if status not in STATES:
        raise ValueError(f"unknown state of a song: {status}")
    can_undo = bool(item.get("can_undo"))
    notes = [said_by_service(str(note)) for note in item.get("notes") or ()]
    missed = _number(item, "missed_target_lufs")
    if missed is not None and notes:
        notes[-1] = labels.SOUND_MISSED(level=f"{missed:.1f}")
    return SoundRow(
        path=str(item["path"]),
        status=status,
        change=item.get("change"),
        target=str(item.get("target") or ""),
        reason=labels.SOUND_LOST_MIX()
        if item.get("reason") == LOST_MIX
        else said_by_service(str(item.get("reason") or "")),
        # Nothing without a full Undo starts ticked, whatever the answer says.
        tick=bool(item.get("tick")) and can_undo,
        can_undo=can_undo,
        mark=_mark(item.get("mark")),
        made_from_lossy=bool(item.get("made_from_lossy")),
        gain_db=_number(item, "gain_db"),
        peak_limited=bool(item.get("peak_limited")),
        steps=tuple(
            DoneStep(str(step["step"]), str(step.get("name") or ""), str(step.get("detail") or ""))
            for step in item.get("steps") or ()
        ),
        left_out=tuple(
            LeftStep(
                str(step["step"]),
                labels.SOUND_SILENT_SONG()
                if step.get("reason") == SILENT_SONG
                else said_by_service(str(step.get("reason") or "")),
            )
            for step in item.get("left_out") or ()
        ),
        notes=tuple(notes),
        before=_facts(item.get("before")),
        after=_facts(item.get("after")),
    )


def read_review(found: Document) -> SoundReview:
    undo = str(found.get("undo") or "none")
    return SoundReview(
        str(found.get("confirmation_id") or ""),
        {
            str(path): said_by_service(str(why))
            for path, why in (found.get("left_out") or {}).items()
        },
        undo if undo in {"all", "some"} else "none",
        read_estimate(found.get("estimate")),
        found,
    )


@dataclass(frozen=True, slots=True)
class Recipe:
    """The steps that a person saved under a name."""

    recipe_id: str
    name: str
    # None: it can't be read here, for example because a newer BeatNeat saved it.
    chain: SoundChain | None
    version: int = 1


def read_recipes(service: ToolService) -> tuple[Recipe, ...]:
    """The saved recipes. One that this version can't read is listed without its steps."""

    return tuple(_recipe(item) for item in service.invoke(RECIPES, {})["recipes"])


def save_recipe(service: ToolService, name: str, chain: SoundChain, recipe_id: str = "") -> Recipe:
    asked: dict[str, Any] = {"name": name, "chain": to_document(chain)}
    if recipe_id:
        asked["id"] = recipe_id
    found = service.invoke(SAVE_RECIPE, {"recipe": asked})
    return _recipe(found.get("recipe") or found)


def delete_recipe(service: ToolService, recipe_id: str) -> None:
    service.invoke(DELETE_RECIPE, {"recipe_id": recipe_id})


def _recipe(item: Document) -> Recipe:
    try:
        chain = None if item.get("chain") is None else from_document(item["chain"])
    except SoundChainError:
        chain = None
    return Recipe(str(item["id"]), str(item["name"]), chain, int(item.get("version") or 1))


def in_parts[T](items: Sequence[T], size: int) -> Iterable[Sequence[T]]:
    """The items in parts of ``size``: between two of them Cancel is heard."""

    return (items[at : at + size] for at in range(0, len(items), size))


def _facts(found: Any) -> SoundFacts:
    known = found if isinstance(found, Mapping) else {}
    lossless = known.get("lossless")
    return SoundFacts(
        str(known.get("format") or ""),
        None if lossless is None else bool(lossless),
        _whole(known, "bitrate_kbps"),
        _whole(known, "sample_rate_hz"),
        _whole(known, "bits"),
        _whole(known, "channels"),
        _number(known, "seconds"),
        _whole(known, "size_bytes"),
        _number(known, "loudness_lufs"),
        _number(known, "true_peak_dbtp"),
        _number(known, "range_lu"),
        bool(known.get("estimated")),
    )


def _mark(value: Any) -> SoundMark:
    """A mark that this version doesn't know is never read as a weaker one."""

    try:
        return SoundMark(str(value))
    except ValueError:
        return SoundMark.ADDS


def _number(known: Mapping[str, Any], name: str) -> float | None:
    value = known.get(name)
    return None if value is None else float(value)


def _whole(known: Mapping[str, Any], name: str) -> int | None:
    value = known.get(name)
    return None if value is None else round(float(value))


__all__ = [
    "CHECK",
    "COPY",
    "EXECUTE",
    "HELD",
    "PAGE",
    "PLAN",
    "PREVIEW",
    "READY",
    "REFUSED",
    "STATES",
    "UNDO",
    "UNNEEDED",
    "DoneStep",
    "LeftStep",
    "Recipe",
    "SoundEstimate",
    "SoundFacts",
    "SoundReview",
    "SoundRow",
    "SoundRows",
    "SoundScope",
    "delete_recipe",
    "in_parts",
    "read_estimate",
    "read_page",
    "read_recipes",
    "read_review",
    "read_row",
    "read_scope",
    "request",
    "save_recipe",
]
