"""Estimate a broad mood from a short, local audio window."""

from __future__ import annotations

import hashlib
import math
import sys
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from importlib import import_module
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from threading import Lock
from typing import Any, Final, cast

from beatneat.audio.lossless_codec import (
    LOCAL_AUDIO_INPUT_OPTIONS,
    LosslessCodecError,
    run_streaming,
)
from beatneat.audio.measurement_windows import (
    DecodeCancelled,
    DecoderWindow,
    WindowSource,
    read_window,
)
from beatneat.audio.quality_analysis import (
    MEASUREMENT_DECODER_UNAVAILABLE,
)
from beatneat.domain.musical_tag_values import MOODS, Mood

ADDON_REQUIRED: Final = (
    "Mood analysis needs the optional mood add-on. "
    "Open Add or remove add-ons in Settings to use the guided uv installer."
)
_RUNTIME: Final = {"torch": "2.15.0", "transformers": "5.27.1", "onnxruntime": "1.32.0"}
_INFERENCE_LOCK = Lock()


def mood_addon_available() -> bool:
    """Check the optional runtime without importing ML libraries or touching the model."""
    if getattr(sys, "frozen", False):
        return False
    try:
        return all(
            version(name).split("+", 1)[0] == expected for name, expected in _RUNTIME.items()
        )
    except PackageNotFoundError:
        return False


SAMPLE_RATE: Final = 48_000
WINDOW_SECONDS: Final = 10
_WINDOW_BYTES: Final = SAMPLE_RATE * WINDOW_SECONDS * 4
MODEL_REVISION: Final = "79b58ed25fc00386262a2bea4b19fd21dc4310a0"
CLAP_CHECKPOINT: Final = {
    "config.json": (5_390, "9efb9557bc804f2ca6e394486af2e45dfed0b18554909735a99c6220b84e4288"),
    "merges.txt": (456_356, "fe36cab26d4f4421ed725e10a2e9ddb7f799449c603a96e7f29b5a3c82a95862"),
    "model.safetensors": (
        614_431_440,
        "abba8294f0c63d00eb3f8d998dacd16177cc5860cad3a11618e7f361a75587fe",
    ),
    "preprocessor_config.json": (
        541,
        "9739f58296aa6f9ac18008fd0150fb2649bc554985fbde86d0a4041c882ac753",
    ),
    "special_tokens_map.json": (
        280,
        "06e405a36dfe4b9604f484f6a1e619af1a7f7d09e34a8555eb0b77b66318067f",
    ),
    "tokenizer.json": (
        2_108_746,
        "77ef92283d67f0d97e1454909a964afcbfa2019f0fb9f18f8e88d5c25c3ba729",
    ),
    "tokenizer_config.json": (
        384,
        "377f91458f7729a4574a84c77bdce67dbc3c58c1a345a29bbf8c4eb1307948a3",
    ),
    "vocab.json": (798_293, "ed19656ea1707df69134c4af35c8ceda2cc9860bf2c3495026153a133670ab5e"),
}

# Contrast energy and valence separately. Average the cosine scores of three
# phrases per pole before subtracting the opposing pole.
_PROMPTS: Final = (
    ("high energy music", "this music sounds intense", "a vigorous and driving piece of music"),
    ("low energy music", "this music sounds relaxed", "a quiet and gentle piece of music"),
    ("positive mood music", "this music sounds happy", "a cheerful and uplifting piece of music"),
    ("negative mood music", "this music sounds sad", "a gloomy and somber piece of music"),
)


_EXTRA_PROMPTS: Final = (
    ("music with a vigorous pulse", "energetic high arousal music"),
    ("music with a tranquil pace", "quiet low arousal music"),
    ("music with a bright cheerful mood", "pleasant optimistic music"),
    ("music with an unhappy dark mood", "uneasy or sorrowful music"),
)


@dataclass(frozen=True, slots=True)
class MoodEstimate:
    mood: Mood | None
    margin: float | None


def classify_mood(energy: float, valence: float, *, cutoff: float) -> MoodEstimate:
    """Abstain when the weaker of the two calibrated scores falls below the cutoff."""
    if not all(math.isfinite(value) for value in (energy, valence, cutoff)) or cutoff < 0:
        return MoodEstimate(None, None)
    margin = min(abs(energy), abs(valence))
    if margin == 0 or margin < cutoff:
        return MoodEstimate(None, margin)
    index = (0 if energy > 0 else 2) + (0 if valence > 0 else 1)
    return MoodEstimate(MOODS[index], margin)


def verify_checkpoint(folder: Path) -> None:
    """Accept the pinned CLAP assets before an optional model runtime parses them."""
    if not folder.is_dir() or folder.is_symlink() or folder.is_junction():
        raise ValueError("Choose a local folder with the pinned mood checkpoint.")
    if any(path.name not in {*CLAP_CHECKPOINT, "manifest.json"} for path in folder.iterdir()):
        raise ValueError("The mood checkpoint folder contains unexpected files.")
    for name, (size, digest) in CLAP_CHECKPOINT.items():
        path = folder / name
        try:
            if not path.is_symlink() and path.is_file() and path.stat().st_size == size:
                with path.open("rb") as stream:
                    if hashlib.file_digest(stream, "sha256").hexdigest() == digest:
                        continue
        except OSError:
            pass
        raise ValueError(f"The local mood model has a missing or unverified {name}.")


class MoodDecoderUnavailable(RuntimeError):
    """FFmpeg could not supply a decoder process."""


MOOD_DECODER_UNAVAILABLE = MEASUREMENT_DECODER_UNAVAILABLE


class MoodNoAudioStream(RuntimeError):
    """FFmpeg explicitly found no audio stream for the requested map."""


def decode_window(
    path: Path,
    *,
    ffmpeg: str,
    start: float,
    is_cancelled: Callable[[], bool] | None = None,
    raise_for_no_audio: bool = False,
    duration: float | None = None,
    evidence: list[DecoderWindow] | None = None,
) -> bytes | None:
    """Read one ten-second mono window, optionally distinguishing an absent audio stream."""
    if duration is not None and duration < WINDOW_SECONDS:
        return None
    # Decode up to half a second extra at the same midpoint, without shifting the model input.
    length = float(WINDOW_SECONDS)
    if duration is not None:
        length = max(length, min(length + 0.5, duration - start))
    command = [
        ffmpeg,
        "-nostdin",
        "-hide_banner",
        "-v",
        "error",
        "-threads",
        "1",
        "-filter_threads",
        "1",
        *LOCAL_AUDIO_INPUT_OPTIONS,
        "-ss",
        str(start),
        "-i",
        str(path.absolute()),
        "-map",
        "0:a:0",
        "-vn",
        "-sn",
        "-dn",
        "-t",
        f"{length:g}",
        "-ac",
        "1",
        "-ar",
        str(SAMPLE_RATE),
        "-f",
        "f32le",
        "-c:a",
        "pcm_f32le",
        "pipe:1",
    ]
    try:
        with _INFERENCE_LOCK:
            pcm, place = read_window(
                WindowSource(path),
                command,
                runner=run_streaming,
                timeout=30,
                is_cancelled=is_cancelled,
                start=start,
                requested=SAMPLE_RATE * WINDOW_SECONDS,
                width=4,
                max_samples=round(SAMPLE_RATE * length),
            )
    except DecodeCancelled:
        return None
    except (OSError, LosslessCodecError) as error:
        raise MoodDecoderUnavailable(MOOD_DECODER_UNAVAILABLE) from error
    if evidence is not None:
        evidence.append(place)
    if raise_for_no_audio and place.no_audio:
        raise MoodNoAudioStream
    if not place.accepted:
        return None
    return bytes(pcm[:_WINDOW_BYTES]).ljust(_WINDOW_BYTES, b"\x00")


@dataclass(frozen=True, slots=True)
class MoodDetector:
    _torch: Any
    _numpy: Any
    _model: Any
    _extractor: Any
    _text: Any
    _extra_text: Any

    def scores(self, pcm: bytes, *, expanded: bool = False) -> tuple[float, float] | None:
        """Return high-minus-low energy and positive-minus-negative valence."""
        if len(pcm) != _WINDOW_BYTES:
            return None
        samples = self._numpy.frombuffer(pcm, dtype="<f4")
        if not self._numpy.isfinite(samples).all() or self._numpy.mean(samples**2) < 1e-6:
            return None
        with _INFERENCE_LOCK, self._torch.inference_mode():
            features = self._extractor(
                samples, sampling_rate=SAMPLE_RATE, truncation="rand_trunc", return_tensors="pt"
            )
            audio = self._model.get_audio_features(**features).pooler_output
            pooled = (audio @ self._text.T).reshape(4, 3).mean(dim=1)
            if expanded:
                additional = (audio @ self._extra_text.T).reshape(4, 2).mean(dim=1)
                values = (pooled * 3 + additional * 2) / 5
                return float(values[0] - values[1]), float(values[2] - values[3])
            high, low, positive, negative = cast(list[float], pooled.tolist())
        return high - low, positive - negative


def load_mood_detector(folder: Path) -> MoodDetector:
    """Verify and load the optional CPU-only analysis model once per process."""
    with _INFERENCE_LOCK:
        return _load_mood_detector(folder)


@lru_cache(maxsize=1)
def _load_mood_detector(folder: Path) -> MoodDetector:
    if not mood_addon_available():
        raise ValueError(ADDON_REQUIRED)
    verify_checkpoint(folder)
    try:
        torch = import_module("torch")
        numpy = import_module("numpy")
        transformers = import_module("transformers")
    except (ImportError, OSError) as error:
        raise ValueError(ADDON_REQUIRED) from error
    if torch.version.cuda is not None or torch.version.hip is not None:
        raise ValueError("Use the CPU-only PyTorch runtime from the optional mood add-on.")
    torch.set_num_threads(1)
    # False disables implicit Hugging Face authentication for every local file load.
    local = {"local_files_only": True, "token": False}  # nosec B105
    with torch.device("cpu"):
        model = transformers.ClapModel.from_pretrained(folder, use_safetensors=True, **local).eval()
    extractor = transformers.ClapFeatureExtractor.from_pretrained(folder, **local)
    tokenizer = transformers.RobertaTokenizerFast.from_pretrained(folder, **local)
    tokens = tokenizer(
        [phrase for group in _PROMPTS for phrase in group], padding=True, return_tensors="pt"
    )
    extra_tokens = tokenizer(
        [phrase for group in _EXTRA_PROMPTS for phrase in group],
        padding=True,
        return_tensors="pt",
    )
    with torch.inference_mode():
        text = model.get_text_features(**tokens).pooler_output
        extra_text = model.get_text_features(**extra_tokens).pooler_output
    return MoodDetector(torch, numpy, model, extractor, text, extra_text)
