"""Local inference with the exact published Essentia ONNX assets."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from functools import lru_cache
from importlib import import_module
from pathlib import Path
from threading import Lock
from typing import Any, Final

from beatneat.audio.mood_calibration import Contrasts
from beatneat.audio.mood_signal import SAMPLE_RATE, WINDOW_SECONDS

_THREADS = Lock()
_HEADS: Final = ("happy", "sad", "aggressive", "relaxed", "party")
_EFFNET: Final = "discogs-effnet-bsdynamic-1"
_MUSICNN: Final = "msd-musicnn-1"
_EMOMUSIC: Final = "emomusic-msd-musicnn-2"
_JAMENDO: Final = "mtg_jamendo_moodtheme-discogs-effnet-1"
_THEMES: Final = (
    ("energetic", "powerful", "upbeat"),
    ("calm", "relaxing", "soft"),
    ("happy", "positive", "upbeat"),
    ("sad", "melancholic", "dark"),
)


@dataclass(frozen=True, slots=True)
class ModelAsset:
    name: str
    size: int
    sha256: str
    url: str


def _official(path: str, size: int, sha256: str) -> ModelAsset:
    return ModelAsset(
        path.rsplit("/", 1)[-1], size, sha256, f"https://essentia.upf.edu/models/{path}"
    )


ESSENTIA_ASSETS: Final = (
    _official(
        "feature-extractors/discogs-effnet/discogs-effnet-bsdynamic-1.onnx",
        18027718,
        "a280825b334797cf677939db8cd5762c0392aedd0ca6415dbc1cd083f045e43c",
    ),
    _official(
        "feature-extractors/musicnn/msd-musicnn-1.onnx",
        3168334,
        "49668ffec47e52e94b96f45930bb46a28a1368d4bdfb5c05378fa834aca616e1",
    ),
    _official(
        "classification-heads/emomusic/emomusic-msd-musicnn-2.onnx",
        82012,
        "f9e6ac891f07c30d8b8d53b93a760f9bd0c7c45686241b5a4386ce34cda66407",
    ),
    _official(
        "classification-heads/emomusic/emomusic-msd-musicnn-2.json",
        2715,
        "fe393417b709080582201f15624460882702d596b534344d00f7a256db87c5a8",
    ),
    _official(
        "classification-heads/mtg_jamendo_moodtheme/mtg_jamendo_moodtheme-discogs-effnet-1.onnx",
        2739322,
        "7d6270acaa5f4bba4b115a0d6849aca05ed6bd153dcb6d9da4f6ab9f99ef10ff",
    ),
    _official(
        "classification-heads/mtg_jamendo_moodtheme/mtg_jamendo_moodtheme-discogs-effnet-1.json",
        3646,
        "d62cd90263e4d613fa7fcce7a831e339450394794af63685f96e065c1a896ab0",
    ),
    _official("LICENSE", 69392, "f0c076094cc08acb265ea3304ec522cf331917d19bdd271ed69f10ef174f3ea4"),
    _official(
        "classification-heads/mood_happy/mood_happy-discogs-effnet-1.onnx",
        514097,
        "0ca322819ef137b4b87e9866bffe7370a630e6f1165184ec106326cef6f81e06",
    ),
    _official(
        "classification-heads/mood_happy/mood_happy-discogs-effnet-1.json",
        2350,
        "ed4601bc396b23367d29cf45aa327366cdfdbd3e2baeb7a3f7893237f1ffd9e6",
    ),
    _official(
        "classification-heads/mood_sad/mood_sad-discogs-effnet-1.onnx",
        514093,
        "1a50d11c23181bdfdeabc7d6032a2dad829dfc19c3776d2ee57ef1724cb08805",
    ),
    _official(
        "classification-heads/mood_sad/mood_sad-discogs-effnet-1.json",
        2334,
        "7f2c00099ad8255af33e43ab77d1ac2c86a1dd9f46d3e5ea2a9a52246f5033d9",
    ),
    _official(
        "classification-heads/mood_aggressive/mood_aggressive-discogs-effnet-1.onnx",
        514107,
        "de36550b5d1660791ad732ed6de6ebfdc3e65dcf50b928b2578ddf103dbfb400",
    ),
    _official(
        "classification-heads/mood_aggressive/mood_aggressive-discogs-effnet-1.json",
        2386,
        "81773e95d78db1b93283d73b2d06344d1ff79685b57d9428a40d47fdfcf537b8",
    ),
    _official(
        "classification-heads/mood_relaxed/mood_relaxed-discogs-effnet-1.onnx",
        514101,
        "8ba6515a1e5943a72b3b475e3a25fc7a2ff04142c3eaa6aa0716fca371efdfff",
    ),
    _official(
        "classification-heads/mood_relaxed/mood_relaxed-discogs-effnet-1.json",
        2364,
        "86c0fe1c2c6d49bf08537bc2d3a602204feaede011ed119c1fc6c36270f60e6a",
    ),
    _official(
        "classification-heads/mood_party/mood_party-discogs-effnet-1.onnx",
        514097,
        "c50ac2106ec2f209dd04ad48756582df0e3f3512235310d1a4a3fcc453745f04",
    ),
    _official(
        "classification-heads/mood_party/mood_party-discogs-effnet-1.json",
        2350,
        "a7f15c6e05db7c3e9226646a87162ebb9cc00aea8bdbbc910aedafa7f4a8fdfb",
    ),
)


def read_model_asset(folder: Path, asset: ModelAsset) -> bytes:
    """Read exactly the pinned bytes before passing them to a native parser."""
    path = folder / asset.name
    try:
        if path.is_file() and not path.is_symlink() and path.stat().st_size == asset.size:
            with path.open("rb") as stream:
                data = stream.read(asset.size + 1)
            if len(data) == asset.size and hashlib.sha256(data).hexdigest() == asset.sha256:
                return data
    except OSError:
        pass
    raise ValueError(f"The local mood add-on has a missing or unverified {asset.name}.")


@dataclass(frozen=True, slots=True)
class EssentiaScores:
    emomusic: Contrasts
    jamendo: Contrasts
    binary: Contrasts


@dataclass(frozen=True, slots=True)
class EssentiaDetector:
    _numpy: Any
    _sessions: dict[str, Any]
    _head_columns: tuple[int, ...]
    _theme_columns: tuple[tuple[int, ...], ...]
    _fir: Any
    _window: Any
    _mel: Any

    def _infer(self, model: str, inputs: Any, output: str) -> Any:
        session = self._sessions[model]
        return session.run([output], {session.get_inputs()[0].name: inputs})[0]

    def _patches(self, spectrogram: Any, width: int, hop: int) -> Any:
        windows = self._numpy.lib.stride_tricks.sliding_window_view(spectrogram, width, axis=0)
        return self._numpy.ascontiguousarray(windows[::hop].swapaxes(1, 2))

    def _spectrogram(self, samples: Any) -> Any:
        np = self._numpy
        samples16 = np.convolve(samples, self._fir, mode="same")[::3]
        padded = np.pad(samples16, (256, 256))
        frames = np.lib.stride_tricks.sliding_window_view(padded, 512)[::256]
        power = np.abs(np.fft.rfft(frames * self._window, axis=-1)).astype("float32") ** 2
        return np.log10(1 + 1e4 * (power @ self._mel))

    def scores(self, pcm: bytes) -> EssentiaScores | None:
        if len(pcm) != SAMPLE_RATE * WINDOW_SECONDS * 4:
            return None
        np = self._numpy
        samples = np.frombuffer(pcm, dtype="<f4")
        if not np.isfinite(samples).all() or np.mean(samples**2) < 1e-6:
            return None
        with _THREADS:
            spectrogram = self._spectrogram(samples)
            eff = self._infer(_EFFNET, self._patches(spectrogram, 128, 62), "embeddings")
            happy, sad, aggressive, relaxed, party = (
                float(
                    self._infer(f"mood_{name}-discogs-effnet-1", eff, "activations").mean(axis=0)[
                        index
                    ]
                )
                for name, index in zip(_HEADS, self._head_columns, strict=True)
            )
            binary = ((aggressive + party) / 2 - relaxed, happy - sad)
            themes = self._infer(_JAMENDO, eff, "activations").mean(axis=0)
            high, low, positive, negative = (
                float(themes[list(indices)].mean()) for indices in self._theme_columns
            )
            jamendo = (high - low, positive - negative)
            msd = self._infer(_MUSICNN, self._patches(spectrogram, 187, 93), "embeddings")
            valence, energy = self._infer(_EMOMUSIC, msd, "activations").mean(axis=0)
            emomusic = ((float(energy) - 5) / 4, (float(valence) - 5) / 4)
        return EssentiaScores(emomusic, jamendo, binary)


def _mel_filters(np: Any) -> Any:
    # Slaney 96-bin filters on 512 samples at 16 kHz. The DEAM workflow
    # cross-checked the log-mel features against Essentia.js.
    linear_end = 1000.0 / (200.0 / 3.0)
    step = np.log(6.4) / 27.0
    spacing = np.linspace(0, linear_end + np.log(8.0) / step, 98)
    bounds = np.where(
        spacing < linear_end, (200 / 3) * spacing, 1000 * np.exp(step * (spacing - linear_end))
    )
    hz = np.arange(257) * 31.25
    below = (hz - bounds[:-2, None]) / (bounds[1:-1] - bounds[:-2])[:, None]
    above = (bounds[2:, None] - hz) / (bounds[2:] - bounds[1:-1])[:, None]
    return (
        (np.maximum(0, np.minimum(below, above)) * (2 / (bounds[2:] - bounds[:-2]))[:, None])
        .astype("float32")
        .T
    )


def load_essentia_detector(folder: Path) -> EssentiaDetector:
    """Load only the verified CPU models from the guided add-on installation."""
    with _THREADS:
        return _load_essentia_detector(folder)


@lru_cache(maxsize=1)
def _load_essentia_detector(folder: Path) -> EssentiaDetector:
    if not folder.is_dir() or folder.is_symlink() or folder.is_junction():
        raise ValueError("Install the local mood models using Add or remove add-ons.")
    if {file.name for file in folder.iterdir()} != {asset.name for asset in ESSENTIA_ASSETS}:
        raise ValueError("The local mood add-on is incomplete or contains unexpected files.")
    payloads = {asset.name: read_model_asset(folder, asset) for asset in ESSENTIA_ASSETS}
    try:
        np = import_module("numpy")
        ort = import_module("onnxruntime")
    except (ImportError, OSError) as error:
        raise ValueError(
            "Install the optional mood runtime using Add or remove add-ons."
        ) from error
    options = ort.SessionOptions()
    options.intra_op_num_threads = options.inter_op_num_threads = 1
    sessions = {
        name.removesuffix(".onnx"): ort.InferenceSession(
            data, sess_options=options, providers=["CPUExecutionProvider"]
        )
        for name, data in payloads.items()
        if name.endswith(".onnx")
    }
    classes = {
        name.removesuffix(".json"): json.loads(data)["classes"]
        for name, data in payloads.items()
        if name.endswith(".json")
    }
    fir = np.sinc(np.arange(-96, 97) / 3.3) * np.hanning(193)
    return EssentiaDetector(
        np,
        sessions,
        tuple(classes[f"mood_{name}-discogs-effnet-1"].index(name) for name in _HEADS),
        tuple(tuple(classes[_JAMENDO].index(name) for name in names) for names in _THEMES),
        (fir / fir.sum()).astype("float32"),
        np.hanning(512).astype("float32"),
        _mel_filters(np),
    )
