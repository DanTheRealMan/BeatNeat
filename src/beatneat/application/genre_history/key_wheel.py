"""Shape the already counted fact grid into the 24 musical keys."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Final

from beatneat.application.genre_history.models import (
    TEMPO_FIELDS,
    TEMPO_FROM,
    TEMPO_STEP,
    FactCell,
    KeyWheel,
    KeyWheelCell,
    KeyWheelKey,
    KeyWheelMatch,
    MixShare,
)
from beatneat.db.genre_history_expressions import TEMPO_BANDS, UNKNOWN_GROUP
from beatneat.domain.genre_marks import MAX_MARK_KEYS, GenreMark
from beatneat.domain.playlist_order import CamelotKey, Side

_SIDES: Final[tuple[Side, ...]] = ("A", "B")


# Display the circle's standard spellings without changing which tag aliases are read.
_MINOR: Final = ("G♯", "E♭", "B♭", "F", "C", "G", "D", "A", "E", "B", "F♯", "C♯")
_MAJOR: Final = ("B", "F♯", "D♭", "A♭", "E♭", "B♭", "F", "C", "G", "D", "A", "E")


def key_name(key: CamelotKey) -> str:
    if key.side == "A":
        return f"{_MINOR[key.number - 1]} minor"
    return f"{_MAJOR[key.number - 1]} major"


def wheel_marks(marks: Sequence[GenreMark]) -> tuple[GenreMark, ...]:
    """Combine only counted spellings of the same pitch, band, family and time range."""
    result: list[GenreMark] = []
    positions: dict[GenreMark, int] = {}
    for mark in marks:
        if (
            mark.kind != "group"
            or mark.grouping != "key"
            or mark.by != "tempo"
            or not mark.group
            or (key := CamelotKey.parse(mark.group)) is None
        ):
            result.append(mark)
            continue
        scope = replace(mark, group=key.label, keys=())
        position = positions.get(scope)
        if position is not None:
            old = result[position]
            aliases = tuple(dict.fromkeys((*old.keys, mark.group, *mark.keys)))
            if len(aliases) <= MAX_MARK_KEYS:
                result[position] = replace(old, keys=aliases)
                continue
        positions[scope] = len(result)
        result.append(mark)
    return tuple(result)


def _key(number: int, side: Side) -> KeyWheelKey:
    key = CamelotKey(number, side)
    relative: Side = "B" if side == "A" else "A"
    matches = (
        KeyWheelMatch(CamelotKey(number % 12 + 1, side).label, "One step clockwise"),
        KeyWheelMatch(CamelotKey((number + 10) % 12 + 1, side).label, "One step counterclockwise"),
        KeyWheelMatch(
            CamelotKey(number, relative).label,
            "Relative major" if relative == "B" else "Relative minor",
        ),
    )
    return KeyWheelKey(key.label, key_name(key), side, matches)


def _combine(key: str, band: str, cells: Sequence[FactCell]) -> KeyWheelCell:
    weights: dict[str, float] = defaultdict(float)
    counts: Counter[str] = Counter()
    labels: dict[str, str] = {}
    for cell in cells:
        for share in cell.families:
            weights[share.key] += share.value
            counts[share.key] += share.tracks
            labels[share.key] = share.label
    total_weight = sum(weights.values())
    families = tuple(
        MixShare(
            family,
            labels[family],
            weight,
            weight / total_weight if total_weight else 0,
            counts[family],
        )
        for family, weight in sorted(weights.items(), key=lambda item: (-item[1], item[0]))
    )
    return KeyWheelCell(
        key, band, sum(cell.tracks for cell in cells), families, tuple(cell.mark for cell in cells)
    )


def tempo_field(bpm: float) -> int:
    """The field of a key's tempo histogram that ``bpm`` falls in."""

    return min(TEMPO_FIELDS - 1, max(0, int((bpm - TEMPO_FROM) // TEMPO_STEP)))


def build_key_wheel(
    cells: Sequence[FactCell],
    total: int,
    tempos: Mapping[str, Counter[int]] | None = None,
) -> KeyWheel:
    """Combine tag aliases using only the aggregated cells, retaining each counted mark.
    ``tempos``: each stored key's tracks by ``tempo_field``."""

    fields: dict[str, Counter[int]] = defaultdict(Counter)
    for stored, counted in (tempos or {}).items():
        if (spelled := CamelotKey.parse(stored)) is not None:
            fields[spelled.label].update(counted)
    bands = tuple((key, label) for key, label, _below in TEMPO_BANDS)
    band_keys = {key for key, _label in bands}
    groups: dict[tuple[str, str], list[FactCell]] = defaultdict(list)
    no_tempo = no_key = unreadable = 0
    for cell in cells:
        key = CamelotKey.parse(cell.row)
        if cell.column not in band_keys:
            no_tempo += cell.tracks
        if cell.row == UNKNOWN_GROUP:
            no_key += cell.tracks
        elif key is None:
            unreadable += cell.tracks
        if cell.column in band_keys and key is not None:
            groups[(key.label, cell.column)].append(cell)
    keys = tuple(
        replace(key, tempos=tuple(fields[key.key][field] for field in range(TEMPO_FIELDS)))
        for key in (
            _key(number, side) for side in _SIDES for number in (*range(8, 13), *range(1, 8))
        )
    )
    projected = tuple(
        _combine(key.key, band, selected)
        for key in keys
        for band, _label in bands
        if (selected := groups.get((key.key, band)))
    )
    known = sum(cell.tracks for cell in projected)
    return KeyWheel(keys, bands, projected, known, total - known, no_tempo, no_key, unreadable)
