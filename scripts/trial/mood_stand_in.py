"""A made-up mood measurer for the trial. The real one needs an add-on of several gigabytes.

BeatNeat still finds the song's middle, decodes it, turns the scores into Energy, Feel and a mood
and writes the tag. Only the scores are made up here, from the tempo and the key that BeatNeat's
own BPM and key measuring hears: fast is high energy, a major key is a positive feel. A tempo
between the two, or no beat, stays unclear. This says nothing about how good the real one is.

:func:`watch_for_imports` puts it in place in every process of the trial, the workers' too.
"""

from __future__ import annotations

import importlib.util
import math
import sys
from collections.abc import Callable
from importlib.abc import Loader, MetaPathFinder
from importlib.machinery import ModuleSpec
from pathlib import Path
from types import ModuleType
from typing import Any, Final

_MIDDLE_BPM: Final = 108.0
_STEP_BPM: Final = 16.0
_LEAST_FEEL: Final = 0.7
_KEYS: Final = ("C", "G", "D", "A", "E", "B", "F#", "C#", "G#", "D#", "A#", "F")


def _tempo_and_key(pcm: bytes) -> tuple[float, float]:
    """From -1 to 1 each: how fast, and how major."""

    import numpy as np

    from beatneat.audio import mood_signal, tempo_signal

    sound = np.frombuffer(pcm, dtype="<f4")
    if not len(sound):
        return 0.0, 0.0
    # Taken down to the rate the BPM and key measuring works at.
    smooth = np.convolve(sound, np.ones(4) / 4, "same")
    step = mood_signal.SAMPLE_RATE / tempo_signal.SAMPLE_RATE
    places = np.arange(int(len(sound) / step)) * step
    samples = np.interp(places, np.arange(len(sound)), smooth).astype(np.float32)
    bpm, key = tempo_signal.pulse_and_key(samples)
    energy = 0.0 if bpm is None else math.tanh((bpm - _MIDDLE_BPM) / _STEP_BPM)
    return energy, _feel_of(key)


def _feel_of(key: str | None) -> float:
    """Positive for a major key. How much depends on the key too, so that songs lie apart."""

    pitch, _space, mode = (key or "").partition(" ")
    if pitch not in _KEYS:
        return 0.0
    much = _LEAST_FEEL + (1.0 - _LEAST_FEEL) * (_KEYS.index(pitch) * 5 % 12) / 11
    return much if mode == "major" else -much


def _placed(calibration: Any, energy: float, feel: float) -> tuple[float, float]:
    """Scores that the app's own calibration reads as this much energy and feel."""

    def raw(index: int, value: float) -> float:
        far = calibration.centers[index] + 3.0 * calibration.scales[index]
        return float(calibration.offsets[index] + value * far)

    return raw(0, energy), raw(1, feel)


class _Energy:
    def scores(self, pcm: bytes, *, expanded: bool = False) -> tuple[float, float]:
        from beatneat.audio.mood_profile import CALIBRATION

        return _placed(CALIBRATION.energy, *_tempo_and_key(pcm))


class _Feel:
    def scores(self, pcm: bytes) -> Any:
        from beatneat.audio.essentia_signal import EssentiaScores
        from beatneat.audio.mood_profile import CALIBRATION

        heard = _tempo_and_key(pcm)
        return EssentiaScores(
            emomusic=_placed(CALIBRATION.valence, *heard),
            jamendo=_placed(CALIBRATION.jamendo, *heard),
            binary=_placed(CALIBRATION.binary, *heard),
        )


def _no_add_on_needed(module: Any) -> None:
    module._RUNTIME = {}


def _made_up_models(module: Any) -> None:
    def energy(_folder: Path) -> Any:
        return _Energy()

    def feel(_folder: Path) -> Any:
        return _Feel()

    module.load_mood_detector = energy
    module.load_essentia_detector = feel


_CHANGES: Final[dict[str, Callable[[Any], None]]] = {
    "beatneat.audio.mood_signal": _no_add_on_needed,
    "beatneat.audio.mood_detector": _made_up_models,
}


class _After(Loader):
    """Loads a module as usual, then changes it."""

    def __init__(self, loader: Any, change: Callable[[Any], None]) -> None:
        self._loader = loader
        self._change = change

    def create_module(self, spec: ModuleSpec) -> ModuleType | None:
        made: ModuleType | None = self._loader.create_module(spec)
        return made

    def exec_module(self, module: ModuleType) -> None:
        self._loader.exec_module(module)
        self._change(module)


class _Finder(MetaPathFinder):
    def __init__(self) -> None:
        self._waiting = dict(_CHANGES)

    def find_spec(self, name: str, path: Any = None, target: Any = None) -> ModuleSpec | None:
        change = self._waiting.pop(name, None)
        if change is None:
            return None
        spec = importlib.util.find_spec(name)
        if spec is not None and spec.loader is not None:
            spec.loader = _After(spec.loader, change)
        return spec


def watch_for_imports() -> None:
    """Change the two modules as soon as something imports them."""

    if not any(isinstance(finder, _Finder) for finder in sys.meta_path):
        sys.meta_path.insert(0, _Finder())
