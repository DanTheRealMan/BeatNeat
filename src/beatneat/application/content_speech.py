"""Local speech recognition of untitled speech clips: an optional add-on (0.7.96 hook, 0.7.97).

Transcribing untitled clips with a local faster-whisper large-v3 on the CPU names the sources and
titles of untitled sound bites, station carts and mislabelled commercials.
faster-whisper needs native packages (CTranslate2, ONNX Runtime, PyAV, tokenizers) and a
multi-gigabyte model, so it is an **optional add-on**: the pyproject extra
``speech`` installs it (``uv sync --frozen --extra speech``); without the extra everything works
and the content audit reports the transcriber unavailable. Recognition is a hook
(:class:`SpeechTranscriber`) with one backend, :class:`LocalWhisperTranscriber`, that runs only
when

* ``content_speech_recognition`` is ``local_whisper`` (machine-local; off by default);
* the ``faster_whisper`` package is importable in this Python (the extra is installed); and
* the model (``content_speech_model``: a size such as ``large-v3`` or ``medium.en``, a Hugging
  Face repository id, or a local model folder) is a local folder or already in the Hugging Face
  cache (``HF_HUB_CACHE``, else ``HF_HOME/hub``, else ``~/.cache/huggingface/hub``). The model is
  opened with ``local_files_only``, so nothing is downloaded, unless the machine-local
  ``content_speech_model_download`` is ``allow`` (then faster-whisper may fetch a missing model
  into that cache once).

0.7.97 part B: the model runs where ``content_speech_device`` says (``cpu``, the
default; ``cuda``; ``auto``) with ``content_speech_compute_type`` (``int8`` by default: 8-bit
weights, which suits the CPU) and ``content_speech_cpu_threads`` (0: the library's
default); all four are machine-local (:class:`SpeechSettings`). A loaded model is kept for the
process (one load per model and settings). :func:`speech_status` describes the add-on for
``library.content_speech.status``.

Only untitled clips the content audit classified as speech are transcribed, never a personal
recording (ruling ct), the first ``max_seconds`` only, with voice-activity filtering on and a
token cap (without them the model hallucinates on music and is slow). A transcript is evidence
for a reviewer; it never becomes a tag by itself. Tests pass a fake engine (``loader``); no model
is needed in CI.
"""

from __future__ import annotations

import importlib
import importlib.metadata
import importlib.util
import os
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Protocol

MAX_SECONDS: Final = 40.0
MAX_NEW_TOKENS: Final = 160
MAX_TRANSCRIPT_CHARACTERS: Final = 600
_REPOSITORIES: Final = ("Systran/faster-whisper-{name}", "guillaumekln/faster-whisper-{name}")
# The pyproject extra that installs the add-on, and the command that installs it.
EXTRA: Final = "speech"
INSTALL_COMMAND: Final = "uv sync --frozen --extra speech"
# The distributions the extra installs whose versions the status reports.
_DISTRIBUTIONS: Final = ("faster-whisper", "ctranslate2", "onnxruntime", "av", "tokenizers")
# One loaded model per (model, device, compute type, threads) for the process: loading large-v3
# takes seconds and about 1.5 GB of memory with int8 weights.
_ENGINES: dict[tuple[str, str, str, int], Any] = {}
_ENGINES_LOCK = threading.Lock()


@dataclass(frozen=True, slots=True)
class SpeechSettings:
    """The machine-local settings of the speech add-on (0.7.97, part B)."""

    model: str = "large-v3"
    device: str = "cpu"
    compute_type: str = "int8"
    cpu_threads: int = 0
    allow_download: bool = False

    @classmethod
    def of(cls, settings: Any) -> SpeechSettings:
        """The add-on's settings from ``UserSettings`` (defaults for a stand-in without them)."""

        return cls(
            model=str(getattr(settings, "content_speech_model", "large-v3") or "large-v3"),
            device=str(getattr(settings, "content_speech_device", "cpu")),
            compute_type=str(getattr(settings, "content_speech_compute_type", "int8")),
            cpu_threads=int(getattr(settings, "content_speech_cpu_threads", 0)),
            allow_download=getattr(settings, "content_speech_model_download", "never") == "allow",
        )

    def document(self) -> dict[str, Any]:
        return {
            "content_speech_model": self.model,
            "content_speech_device": self.device,
            "content_speech_compute_type": self.compute_type,
            "content_speech_cpu_threads": self.cpu_threads,
            "content_speech_model_download": "allow" if self.allow_download else "never",
        }


@dataclass(frozen=True, slots=True)
class SpeechAvailability:
    available: bool
    backend: str
    reason: str
    model: str | None = None

    def document(self) -> dict[str, Any]:
        return {
            "available": self.available,
            "backend": self.backend,
            "reason": self.reason,
            "model": self.model,
        }


@dataclass(frozen=True, slots=True)
class Transcript:
    text: str
    language: str | None
    backend: str

    def document(self) -> dict[str, Any]:
        return {"text": self.text, "language": self.language, "backend": self.backend}


class SpeechTranscriber(Protocol):
    """A local speech recogniser the content audit may ask for untitled speech clips."""

    def availability(self) -> SpeechAvailability: ...

    def transcribe(self, path: Path, *, max_seconds: float = MAX_SECONDS) -> Transcript: ...


def huggingface_cache() -> Path:
    """The Hugging Face hub cache folder (read only)."""

    explicit = os.environ.get("HF_HUB_CACHE") or os.environ.get("HUGGINGFACE_HUB_CACHE")
    if explicit:
        return Path(explicit)
    home = os.environ.get("HF_HOME")
    if home:
        return Path(home) / "hub"
    return Path.home() / ".cache" / "huggingface" / "hub"


def _repositories(model: str) -> tuple[str, ...]:
    """The hub repositories a model name may be cached under (a size, or ``owner/name``)."""

    if model.count("/") == 1 and not Path(model).expanduser().is_absolute():
        return (model,)
    return tuple(template.format(name=model) for template in _REPOSITORIES)


def cached_model_folder(model: str, *, cache: Path | None = None) -> Path | None:
    """A local model folder, or the cached snapshot of the model's repository
    (``Systran/faster-whisper-<size>`` or ``owner/name``); None when the model is not on this
    computer."""

    candidate = Path(model).expanduser()
    if candidate.is_dir() and (candidate / "model.bin").is_file():
        return candidate
    root = cache or huggingface_cache()
    for repository in _repositories(model):
        folder = root / ("models--" + repository.replace("/", "--")) / "snapshots"
        if not folder.is_dir():
            continue
        for snapshot in sorted(folder.iterdir(), reverse=True):
            if (snapshot / "model.bin").is_file():
                return snapshot
    return None


def downloadable_name(model: str) -> str | None:
    """A model faster-whisper can fetch by name (a size such as ``large-v3`` or an
    ``owner/repository`` id); None for a local path."""

    text = model.strip()
    if not text or "\\" in text or ":" in text or text.startswith((".", "/", "~")):
        return None
    if text.count("/") > 1:
        return None
    return text


class LocalWhisperTranscriber:
    """faster-whisper (the ``speech`` extra) with a cached model; downloads only when allowed."""

    backend = "local_whisper"

    def __init__(
        self,
        model: str | SpeechSettings,
        *,
        cache: Path | None = None,
        find_spec: Callable[[str], object | None] = importlib.util.find_spec,
        loader: Callable[..., Any] | None = None,
    ) -> None:
        self._settings = model if isinstance(model, SpeechSettings) else SpeechSettings(model)
        self._model = self._settings.model
        self._cache = cache
        self._find_spec = find_spec
        # Tests pass a fake engine factory (no model in CI); else faster_whisper.WhisperModel.
        self._loader = loader
        self._loaded: Any = None

    @property
    def settings(self) -> SpeechSettings:
        return self._settings

    def availability(self) -> SpeechAvailability:
        if self._loader is None and self._find_spec("faster_whisper") is None:
            return SpeechAvailability(
                False,
                self.backend,
                "Speech recognition needs the optional speech add-on. Open Add or remove add-ons "
                "in Settings to use the guided uv installer. For a manual source install, "
                f"run `{INSTALL_COMMAND}`.",
                self._model,
            )
        folder = cached_model_folder(self._model, cache=self._cache)
        if folder is None:
            name = downloadable_name(self._model)
            if self._settings.allow_download and name is not None:
                return SpeechAvailability(
                    True,
                    self.backend,
                    (
                        f"The model {self._model!r} is not cached yet. Allow the speech model "
                        f"download to let faster-whisper download it into its Hugging Face "
                        f"cache once."
                    ),
                    name,
                )
            return SpeechAvailability(
                False,
                self.backend,
                (
                    f"The model {self._model!r} is not in the local cache. With Speech model "
                    "download off, nothing is downloaded."
                ),
                self._model,
            )
        return SpeechAvailability(True, self.backend, "ready", str(folder))

    def _engine(self, model: str) -> Any:
        if self._loaded is not None:
            return self._loaded
        settings = self._settings
        key = (model, settings.device, settings.compute_type, settings.cpu_threads)
        with _ENGINES_LOCK:
            engine = _ENGINES.get(key) if self._loader is None else None
            if engine is None:
                factory = self._loader
                if factory is None:
                    factory = importlib.import_module("faster_whisper").WhisperModel
                options: dict[str, Any] = {
                    "device": settings.device,
                    "compute_type": settings.compute_type,
                    "cpu_threads": settings.cpu_threads,
                    "local_files_only": not settings.allow_download,
                }
                if settings.allow_download and self._cache is not None:
                    options["download_root"] = str(self._cache)
                engine = factory(model, **options)
                if self._loader is None:
                    _ENGINES[key] = engine
            self._loaded = engine
        return engine

    def transcribe(self, path: Path, *, max_seconds: float = MAX_SECONDS) -> Transcript:
        availability = self.availability()
        if not availability.available or availability.model is None:
            raise RuntimeError(availability.reason)
        engine = self._engine(availability.model)
        segments, info = engine.transcribe(
            str(path),
            vad_filter=True,
            condition_on_previous_text=False,
            without_timestamps=True,
            max_new_tokens=MAX_NEW_TOKENS,
            clip_timestamps=[0.0, float(max_seconds)],
        )
        parts: list[str] = []
        for segment in segments:
            text = str(getattr(segment, "text", "")).strip()
            if text:
                parts.append(text)
            if sum(len(part) for part in parts) >= MAX_TRANSCRIPT_CHARACTERS:
                break
        language = getattr(info, "language", None)
        return Transcript(
            text=" ".join(parts)[:MAX_TRANSCRIPT_CHARACTERS],
            language=str(language) if language else None,
            backend=self.backend,
        )


class _Off:
    def availability(self) -> SpeechAvailability:
        return SpeechAvailability(False, "off", ("Speech recognition of untitled clips is off."))

    def transcribe(self, path: Path, *, max_seconds: float = MAX_SECONDS) -> Transcript:
        raise RuntimeError("Speech recognition of untitled clips is off.")


def transcriber_for(choice: str, model: str | SpeechSettings) -> SpeechTranscriber:
    """The backend ``content_speech_recognition`` names (``model``: the model name, or every
    machine-local speech setting)."""

    if choice == "local_whisper":
        return LocalWhisperTranscriber(model)
    return _Off()


def _version(distribution: str) -> str | None:
    try:
        return importlib.metadata.version(distribution)
    except importlib.metadata.PackageNotFoundError:
        return None


def speech_status(
    choice: str,
    settings: SpeechSettings,
    *,
    cache: Path | None = None,
    find_spec: Callable[[str], object | None] = importlib.util.find_spec,
) -> dict[str, Any]:
    """``library.content_speech.status`` (read-only): whether the add-on is installed (and its
    packages' versions), where the model would come from, the machine-local settings and the
    next step on this computer. Nothing is loaded or downloaded."""

    installed = find_spec("faster_whisper") is not None
    root = cache or huggingface_cache()
    folder = cached_model_folder(settings.model, cache=root)
    availability = LocalWhisperTranscriber(settings, cache=root, find_spec=find_spec).availability()
    enabled = choice == "local_whisper"
    if not installed:
        next_step = (
            "Open Add or remove add-ons in Settings to use the guided uv installer. "
            f"For a manual source install, run `{INSTALL_COMMAND}`, then restart BeatNeat."
        )
    elif folder is None and not settings.allow_download:
        next_step = (
            f"Put the model {settings.model!r} into the Hugging Face cache ({root}), "
            f"choose a local speech model folder, or allow the model download."
        )
    elif not enabled:
        next_step = (
            "Turn on Speech recognition of untitled clips on this computer in Settings > "
            "Identification and research > Non-music content."
        )
    else:
        next_step = (
            "Ready. Run the non-music content check with transcription enabled to "
            "transcribe untitled speech clips."
        )
    return {
        "read_only": True,
        "content_speech_recognition": choice,
        "enabled": enabled,
        "installed": installed,
        "ready": enabled and availability.available,
        "extra": EXTRA,
        "install_command": INSTALL_COMMAND,
        "versions": {name: _version(name) for name in _DISTRIBUTIONS} if installed else {},
        "model": {
            "name": settings.model,
            "cached_folder": None if folder is None else str(folder),
            "cache": str(root),
            "download_allowed": settings.allow_download,
        },
        "availability": availability.document(),
        "settings": settings.document(),
        "machine_local": True,
        "next_step": next_step,
    }


__all__ = [
    "EXTRA",
    "INSTALL_COMMAND",
    "MAX_SECONDS",
    "LocalWhisperTranscriber",
    "SpeechAvailability",
    "SpeechSettings",
    "SpeechTranscriber",
    "Transcript",
    "cached_model_folder",
    "downloadable_name",
    "huggingface_cache",
    "speech_status",
    "transcriber_for",
]
