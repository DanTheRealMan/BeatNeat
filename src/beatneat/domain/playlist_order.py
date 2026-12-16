"""Order measured tracks by Camelot compatibility, energy and tempo."""

from __future__ import annotations

import math
import re
from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
from itertools import islice
from typing import TYPE_CHECKING, Final, Literal, cast

from beatneat.domain.measurement_notes import RETAINED_NOTE

if TYPE_CHECKING:
    from collections.abc import Sequence

CAMELOT_KEYS: Final = (
    ("G#m Abm", "B"),
    ("D#m Ebm", "F# Gb"),
    ("A#m Bbm", "C# Db"),
    ("Fm", "G# Ab"),
    ("Cm", "D# Eb"),
    ("Gm", "A# Bb"),
    ("Dm", "F"),
    ("Am", "C"),
    ("Em", "G"),
    ("Bm", "D"),
    ("F#m Gbm", "A"),
    ("C#m Dbm", "E"),
)
_ENHARMONICS: Final = {"b#": "c", "e#": "f", "cb": "b", "fb": "e"}
_WHEEL_KEY: Final = re.compile(r"(1[0-2]|[1-9])([ab])")
_NOTE_KEY: Final = re.compile(r"([a-g][#b]?)\s*(m(?:in(?:or)?)?|maj(?:or)?)?")
type Side = Literal["A", "B"]
_SIDES: Final[tuple[Side, Side]] = ("A", "B")


@dataclass(frozen=True, slots=True)
class CamelotKey:
    number: int
    side: Side

    @property
    def label(self) -> str:
        return f"{self.number}{self.side}"

    @classmethod
    @lru_cache(maxsize=128)
    def parse(cls, value: str) -> CamelotKey | None:
        text = value.strip().casefold().replace("♯", "#").replace("♭", "b")
        if match := _WHEEL_KEY.fullmatch(text):
            return cls(int(match[1]), cast("Side", match[2].upper()))
        if match := _NOTE_KEY.fullmatch(text):
            note = _ENHARMONICS.get(match[1], match[1])
            return _WHEEL_BY_NOTE[note + ("m" if match[2] in {"m", "min", "minor"} else "")]
        return None

    def compatible(self, other: CamelotKey) -> bool:
        return self.number == other.number or (
            self.side == other.side and abs(self.number - other.number) in {1, 11}
        )


_WHEEL_BY_NOTE: Final = {
    note.casefold(): CamelotKey(number, side)
    for number, pair in enumerate(CAMELOT_KEYS, 1)
    for side, spellings in zip(_SIDES, pair, strict=True)
    for note in spellings.split()
}


@dataclass(frozen=True, slots=True)
class PlaylistOrderFacts:
    musical_key: str | None
    camelot_key: CamelotKey | None
    bpm: float | None
    energy: float | None
    # 0.8.64: which of the BPM ("bpm") and key ("key") are measured from the audio because the
    # file has no such tag.
    measured: tuple[str, ...] = ()
    retained: tuple[str, ...] = ()

    @classmethod
    def from_measurements(
        cls,
        key: str | None,
        bpm: float | None,
        energy: float | None,
        *,
        measured: str | None = None,
    ) -> PlaylistOrderFacts:
        bpm = bpm if bpm is not None and 0 < bpm <= 999 else None
        flags = measured or ""
        return cls(
            key,
            CamelotKey.parse(key) if key else None,
            bpm,
            energy if energy is not None and math.isfinite(energy) else None,
            tuple(
                name
                for name, flag, value in (("bpm", "t", bpm), ("key", "k", key))
                if flag in flags and value is not None
            ),
            tuple(
                name
                for name, flag, value in (("bpm", "T", bpm), ("key", "K", key))
                if flag in flags and value is not None
            ),
        )

    def document(self) -> dict[str, str | float | list[str] | None]:
        return {
            "musical_key": self.musical_key,
            "camelot_key": self.camelot_key.label if self.camelot_key else None,
            "bpm": self.bpm,
            "energy": self.energy,
            "measured": list(self.measured),
            **(
                {"retained": list(self.retained), "retained_note": RETAINED_NOTE}
                if self.retained
                else {}
            ),
        }


@dataclass(frozen=True, slots=True)
class PlaylistOrderSummary:
    compatible_transitions: int
    measured_transitions: int
    max_bpm_change: float | None
    max_energy_change: float | None
    missing_tracks: int


@dataclass(frozen=True, slots=True)
class PlaylistOrder:
    indices: tuple[int, ...]
    summary: PlaylistOrderSummary


type _Rank = tuple[float, float, int]


def _nearby(entries: list[_Rank], target: _Rank) -> list[int]:
    index = bisect_left(entries, target)
    candidates = [entries[index][2]] if index < len(entries) else []
    if index:
        first, second, _ = entries[index - 1]
        # The earlier original position wins when tracks have the same measurements.
        previous = bisect_left(entries, (first, second, -1), hi=index)
        candidates.append(entries[previous][2])
    return candidates


def order_playlist(
    facts: Sequence[PlaylistOrderFacts], *, limit: int | None = None
) -> PlaylistOrder:
    """Take a deterministic prefix of a compatible-first path through the measured tracks."""
    tempo_ranks: dict[CamelotKey, list[_Rank]] = defaultdict(list)
    energy_ranks: dict[CamelotKey, list[_Rank]] = defaultdict(list)
    incomplete: list[int] = []
    measured: dict[int, tuple[CamelotKey, float, float]] = {}
    for index, fact in enumerate(facts):
        key, bpm, energy = fact.camelot_key, fact.bpm, fact.energy
        if key is None or bpm is None or energy is None:
            incomplete.append(index)
            continue
        measured[index] = (key, bpm, energy)
        tempo_ranks[key].append((bpm, energy, index))
        energy_ranks[key].append((energy, bpm, index))
    for bank in (tempo_ranks, energy_ranks):
        for ranks in bank.values():
            ranks.sort()

    size = len(facts) if limit is None else min(limit, len(facts))
    order: list[int] = []
    compatible_steps = 0
    bpm_change = energy_change = 0.0
    if measured:
        index = next(iter(measured))
        for _ in range(min(size, len(measured))):
            key, current_bpm, current_energy = measured[index]
            if order:
                prior_key, prior_bpm, prior_energy = measured[order[-1]]
                compatible_steps += key.compatible(prior_key)
                bpm_change = max(bpm_change, abs(current_bpm - prior_bpm))
                energy_change = max(energy_change, abs(current_energy - prior_energy))
            order.append(index)
            if len(order) == size:
                break
            tempo_ranks[key].pop(
                bisect_left(tempo_ranks[key], (current_bpm, current_energy, index))
            )
            energy_ranks[key].pop(
                bisect_left(energy_ranks[key], (current_energy, current_bpm, index))
            )
            available = [key for key, ranks in tempo_ranks.items() if ranks]
            if not available:
                break
            compatible = [other for other in available if key.compatible(other)]
            candidates = [
                index
                for candidate in compatible or available
                for index in (
                    *_nearby(tempo_ranks[candidate], (current_bpm, current_energy, -1)),
                    *_nearby(energy_ranks[candidate], (current_energy, current_bpm, -1)),
                )
            ]

            def distance(
                candidate: int, bpm: float = current_bpm, energy: float = current_energy
            ) -> tuple[float, float, int]:
                _, next_bpm, next_energy = measured[candidate]
                tempo_step = abs(bpm - next_bpm) / max(bpm, next_bpm)
                energy_step = abs(energy - next_energy)
                return max(tempo_step, energy_step), min(tempo_step, energy_step), candidate

            index = min(candidates, key=distance)

    steps = max(0, len(order) - 1)
    missing = min(len(incomplete), size - len(order))
    order.extend(islice(incomplete, missing))
    return PlaylistOrder(
        tuple(order),
        PlaylistOrderSummary(
            compatible_steps,
            steps,
            bpm_change if steps else None,
            energy_change if steps and math.isfinite(energy_change) else None,
            missing,
        ),
    )
