"""The catalogue and choice validation shared by setup and runtime capability reports."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from importlib.util import find_spec
from typing import Final

ADDON_SETUP_GUIDE: Final = (
    "https://github.com/DanTheRealMan/beatneat/blob/master/docs/user-guide.md"
    "#install-with-the-guided-installer"
)


ESSENTIA_MODEL_PAGE: Final = "https://essentia.upf.edu/models.html"
ESSENTIA_LICENSE: Final = "https://essentia.upf.edu/models/LICENSE"
ESSENTIA_NOTICE: Final = (
    "Essentia models: Creative Commons Attribution-NonCommercial "
    "(the model page says BY-NC-SA 4.0; the licence file names BY-NC-ND 4.0). "
    "Downloaded unmodified from upstream; not redistributed by BeatNeat."
)


@dataclass(frozen=True, slots=True)
class OptionalAddon:
    key: str
    title: str
    purpose: str
    download: str
    disk: str
    licenses: str
    compute: str
    modules: tuple[str, ...]

    @property
    def setup_text(self) -> str:
        return (
            f"{self.purpose} About {self.download} to download and {self.disk} on disk. "
            f"{self.licenses}. {self.compute}. Can be added or removed later."
        )


ADDONS: Final = (
    OptionalAddon(
        "audio-analysis",
        "Tempo and key analysis",
        "Measures beats per minute and opening musical key locally.",
        "12 MiB",
        "40 MiB",
        "NumPy BSD-3-Clause",
        "Uses the CPU and requires FFmpeg",
        ("numpy",),
    ),
    OptionalAddon(
        "speech",
        "Speech recognition",
        "Finds spoken words in untitled clips using local Whisper.",
        "81 MiB",
        "236 MiB plus your chosen model",
        "faster-whisper MIT and PyAV BSD-3-Clause",
        "Runs on CPU, with optional GPU acceleration where configured",
        ("faster_whisper", "av"),
    ),
    OptionalAddon(
        "mood",
        "Mood analysis",
        "Measures Energy, Valence and mood locally and suggests tags for empty mood fields.",
        "790 MiB",
        "1.3 GiB",
        (
            "CLAP and Transformers Apache-2.0, PyTorch BSD-3-Clause, ONNX Runtime MIT. "
            f"Models from the Music Technology Group, Universitat Pompeu Fabra. {ESSENTIA_NOTICE} "
            f"Model page {ESSENTIA_MODEL_PAGE} and licence file {ESSENTIA_LICENSE}"
        ),
        "Uses CPU-only wheels and requires FFmpeg",
        ("numpy", "torch", "transformers", "onnxruntime"),
    ),
    # 0.8.62: plugins that propose. Each plugin runs sealed in WebAssembly (wasmtime); without
    # the add-on plugins can be installed and removed, and none starts.
    OptionalAddon(
        "plugins",
        "Plugins",
        "Runs plugins that propose tag fixes for your review, each sealed in WebAssembly.",
        "8 MiB",
        "21 MiB",
        "wasmtime Apache-2.0 with the LLVM exception",
        "Uses the CPU within each plugin's memory and time limits",
        ("wasmtime",),
    ),
)
ADDONS_BY_KEY: Final = {addon.key: addon for addon in ADDONS}


def addon_keys(values: Iterable[str]) -> list[str]:
    names = set(values)
    unknown = names - ADDONS_BY_KEY.keys()
    if unknown:
        raise ValueError(f"Unknown optional add-on: {', '.join(sorted(unknown))}.")
    return [addon.key for addon in ADDONS if addon.key in names]


def addon_available(key: str) -> bool:
    """Check import availability without loading package code."""
    try:
        return all(find_spec(module) is not None for module in ADDONS_BY_KEY[key].modules)
    except (ImportError, ValueError):
        return False


def addon_status() -> list[dict[str, object]]:
    """Describe optional packages without loading any of the analysis libraries."""
    result: list[dict[str, object]] = []
    for addon in ADDONS:
        installed = addon_available(addon.key)
        row: dict[str, object] = {
            "extra": addon.key,
            "title": addon.title,
            "installed": installed,
            "manage": ADDON_SETUP_GUIDE,
        }
        if not installed:
            row["reason"] = (
                f"{addon.title} needs the {addon.key} add-on. "
                "Use Add or remove add-ons in the guided uv installer."
            )
        result.append(row)
    return result
