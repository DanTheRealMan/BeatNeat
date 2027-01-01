"""What goes into a new file with the sound, and what stays behind (0.9.11).

Tags, cover, chapters, timed lyrics, album pictures and cue sheets are planned in different
places. This names them together, so that a plan never drops something without saying so.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Final

from beatneat.application.cue_copies import CuePlan, cue_for_copies
from beatneat.application.format_conversion_preview import ConversionPreviewItem
from beatneat.application.mutation_plan import CompanionMove
from beatneat.domain.loudness import TAG_NAMES
from beatneat.domain.sound_chain import SoundMark
from beatneat.domain.sound_plan import SongPlan

_LOUDNESS: Final = "loudness values"
_LOUDNESS_NAMES: Final = frozenset({*TAG_NAMES, "R128_TRACK_GAIN", "R128_ALBUM_GAIN"})


@dataclass(frozen=True, slots=True)
class Followers:
    """In plain words, for a list. ``measured``: values that belong to the old sound, so the new
    file gets its own."""

    along: tuple[str, ...] = ()
    measured: tuple[str, ...] = ()
    stays: tuple[str, ...] = ()


def followers(
    item: ConversionPreviewItem,
    *,
    cues: CuePlan | None = None,
    album_copies: Sequence[CompanionMove] = (),
    new_sound: bool = False,
) -> Followers:
    """What goes along with one song of a plan. ``new_sound``: the new file sounds different."""

    tags = [name for name in item.tags_to_copy if name.upper() not in _LOUDNESS_NAMES]
    loudness = (_LOUDNESS,) if len(tags) != len(item.tags_to_copy) else ()
    along = [*tags, *(() if new_sound else loudness)]
    along += [move.source.path.name for move in (*item.lyrics_copies, *album_copies)]
    stays = [name for name in item.unmapped_fields if name.upper() not in _LOUDNESS_NAMES]
    if cues is not None:
        if (copy := cues.copy_for(item.source)) is not None:
            along.append(copy.target.name)
        if reason := cues.stays.get(item.source):
            stays.append(reason)
    return Followers(
        tuple(dict.fromkeys(along)),
        loudness if new_sound else (),
        tuple(dict.fromkeys(stays)),
    )


def cue_sheets_of(songs: Iterable[tuple[ConversionPreviewItem, SongPlan | None]]) -> CuePlan:
    """The cue sheets that the copies among ``songs`` take along. The sheet of a song that is
    replaced stays as it is."""

    targets, changed = {}, set()
    for item, plan in songs:
        if item.retire_source or item.target is None:
            continue
        targets[item.source] = item.target
        if plan is not None and plan.mark is not SoundMark.KEEPS:
            changed.add(item.source)
    return cue_for_copies(targets, changed=changed)


__all__ = ["Followers", "cue_sheets_of", "followers"]
