"""Where the channels of a song belong, and how they come to one or two loudspeakers.

A file names its layout ("5.1") or lists the places ("2 channels (BL+BR)"). The number of channels
alone doesn't say it: four are front and back, or left, right, middle and one behind, or left,
right, middle and the low effects. So a layout that isn't known here is refused, never guessed.
"""

from __future__ import annotations

import re
from typing import Final

from beatneat.domain.sound_plan import SoundEngineError

# FFmpeg's names, with the channels in the order in which it decodes them.
_LAYOUTS: Final = {
    name: tuple(places.split())
    for name, places in {
        "mono": "FC",
        "stereo": "FL FR",
        "downmix": "DL DR",
        "2.1": "FL FR LFE",
        "3.0": "FL FR FC",
        "3.0(back)": "FL FR BC",
        "3.1": "FL FR FC LFE",
        "4.0": "FL FR FC BC",
        "quad": "FL FR BL BR",
        "quad(side)": "FL FR SL SR",
        "4.1": "FL FR FC LFE BC",
        "5.0": "FL FR FC BL BR",
        "5.0(side)": "FL FR FC SL SR",
        "5.1": "FL FR FC LFE BL BR",
        "5.1(side)": "FL FR FC LFE SL SR",
        "6.0": "FL FR FC BC SL SR",
        "6.0(front)": "FL FR FLC FRC SL SR",
        "hexagonal": "FL FR FC BL BR BC",
        "6.1": "FL FR FC LFE BC SL SR",
        "6.1(back)": "FL FR FC LFE BL BR BC",
        "6.1(front)": "FL FR LFE FLC FRC SL SR",
        "7.0": "FL FR FC BL BR SL SR",
        "7.0(front)": "FL FR FC FLC FRC SL SR",
        "7.1": "FL FR FC LFE BL BR SL SR",
        "7.1(wide)": "FL FR FC LFE BL BR FLC FRC",
        "7.1(wide-side)": "FL FR FC LFE FLC FRC SL SR",
        "octagonal": "FL FR FC BL BR BC SL SR",
    }.items()
}
_LISTED: Final = re.compile(r"[0-9]+ channels \(([A-Z0-9]+(?:\+[A-Z0-9]+)*)\)")
# How much of each place goes to the left and to the right, as FFmpeg and every player do it: the
# middle to both, and it and the back 3 dB quieter; what is behind in the middle 6 dB quieter to
# each side. The channel for the low effects is left out.
_LESS: Final = 0.5**0.5
_SIDES: Final[dict[str, tuple[float, float]]] = {
    "FL": (1, 0),
    "FR": (0, 1),
    "DL": (1, 0),
    "DR": (0, 1),
    "FLC": (1, 0),
    "FRC": (0, 1),
    "FC": (_LESS, _LESS),
    "BL": (_LESS, 0),
    "BR": (0, _LESS),
    "SL": (_LESS, 0),
    "SR": (0, _LESS),
    "BC": (0.5, 0.5),
    "LFE": (0, 0),
}
# What a file means that has one or two channels and says nothing about them.
_USUAL: Final = {1: ("FC",), 2: ("FL", "FR")}


def speakers(layout: str | None, channels: int) -> tuple[str, ...]:
    """The places of the channels of a file, in their order.

    Empty for ordinary mono and stereo, and for a file that doesn't say it."""

    listed = _LISTED.fullmatch(layout or "")
    found = tuple(listed[1].split("+")) if listed else _LAYOUTS.get(layout or "", ())
    return found if len(found) == channels and found != _USUAL.get(channels) else ()


def elsewhere(song: tuple[str, ...], new: tuple[str, ...]) -> bool:
    """Whether a new file gives the channels to other loudspeakers than its song.

    Some formats know only one order for a number of channels, and write that. Two loudspeakers
    may be called behind or at the side, as long as there aren't both."""

    return bool(song and new) and _behind(song) != _behind(new)


def _behind(places: tuple[str, ...]) -> tuple[str, ...]:
    if "BL" in places:
        return places
    return tuple({"SL": "BL", "SR": "BR"}.get(place, place) for place in places)


def some_layout(channels: int) -> str:
    """The name of any layout with so many channels. Never for what a person will hear."""

    return next((name for name, found in _LAYOUTS.items() if len(found) == channels), "")


def named(places: tuple[str, ...]) -> str:
    """A layout as a filter takes it."""

    return "+".join(places)


def shares(places: tuple[str, ...], channels: int, down: int) -> list[list[float]]:
    """How much of each channel of a song goes to each of fewer channels: as loud as the loudest
    sum of them can be without clipping. ``places`` are the :func:`speakers` of the song."""

    known = places or _USUAL.get(channels, ())
    sides = [_SIDES[place] for place in known if place in _SIDES]
    left, right = ([share[side] for share in sides] for side in (0, 1))
    both = [one + other for one, other in zip(left, right, strict=True)]
    outputs = [both] if down == 1 else [left, right]
    if len(sides) != channels or not all(map(sum, outputs)):
        raise SoundEngineError(
            f"This song has {channels} channels, and its file doesn't say which loudspeakers "
            "they belong to. So they can't be mixed to mono or stereo."
        )
    return [[share / sum(output) for share in output] for output in outputs]


def mixed_down(places: tuple[str, ...], channels: int, down: int) -> str:
    """The filter that makes fewer channels, by :func:`shares`."""

    outputs = shares(places, channels, down)
    parts = "|".join(f"c{out}={_mix(output)}" for out, output in enumerate(outputs))
    return f"pan={'mono' if down == 1 else 'stereo'}|{parts}"


def _mix(output: list[float]) -> str:
    return "+".join(f"{share:.17g}*c{place}" for place, share in enumerate(output) if share)
