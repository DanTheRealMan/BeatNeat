"""Stage optional Whisper assets and report model bytes from the isolated bridge."""

from __future__ import annotations

import importlib
import io
import json
import math
import re
import shutil
import time
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from typing import Any, Final

from beatneat.domain.byte_sizes import size_text
from beatneat.installer.layout import atomic_write_text

STAGE_PREFIX: Final = ".mp3c-speech-"
PROGRESS_FILE: Final = "progress.json"
VERIFIED_FOLDER: Final = "verified"
_EXACT_FILES: Final = ("config.json", "preprocessor_config.json", "model.bin", "tokenizer.json")
_PATTERNS: Final = (*_EXACT_FILES, "vocabulary.*")
_REQUIRED: Final = {"config.json", "model.bin"}
_REPOSITORY: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}/[A-Za-z0-9][A-Za-z0-9_.-]{0,95}")
_REVISION: Final = re.compile(r"[a-f0-9]{40}")


def checked_stage(cache: Path, stage: Path) -> Path:
    """Refuse any path except a real, direct installer staging folder under this cache."""
    if (
        not stage.is_absolute()
        or stage.parent != cache
        or not re.fullmatch(re.escape(STAGE_PREFIX) + r"[a-f0-9]{32}", stage.name)
        or stage.is_symlink()
        or stage.is_junction()
    ):
        raise ValueError("The speech model staging folder is invalid.")
    return stage


def _reporter(path: Path, total: int) -> tuple[type[Any], Callable[..., None]]:
    started = time.monotonic()
    last_report: float | None = None
    base = importlib.import_module("tqdm").tqdm

    def report(done: int, *, force: bool = False) -> None:
        nonlocal last_report
        now = time.monotonic()
        if not force and last_report is not None and now - last_report < 0.5:
            return
        last_report = now
        # On Windows the installer can briefly hold the previous sample open.
        with suppress(OSError):
            atomic_write_text(
                path,
                json.dumps({"done": min(total, done), "total": total, "elapsed": now - started}),
            )

    class ModelProgress(base):  # type: ignore[misc, valid-type]
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            # The locked Hub exposes separate network-transfer and model-reconstruction bars.
            # The latter counts the model's actual bytes and has a model-size denominator.
            self._model_bytes = kwargs.get("unit") == "B" and str(
                kwargs.get("desc", "")
            ).startswith("Reconstructing")
            super().__init__(*args, **{**kwargs, "file": io.StringIO(), "disable": False})

        def display(self, *_args: Any, **_kwargs: Any) -> None:
            if self._model_bytes:
                report(int(self.n))

    report(0, force=True)
    return ModelProgress, report


def stage_model(model: str, cache: Path, stage: Path) -> dict[str, str]:
    """Use the installed Hub's aggregate progress on an exact revision in private staging."""
    checked_stage(cache, stage)
    if not stage.is_dir():
        raise ValueError("The installer did not prepare the speech download stage.")
    repository = model
    if "/" not in model:
        names = importlib.import_module("faster_whisper.utils")._MODELS
        repository = str(names.get(model, ""))
    if _REPOSITORY.fullmatch(repository) is None:
        raise ValueError("Choose a supported Whisper model or a valid Hugging Face repository.")

    snapshot = importlib.import_module("huggingface_hub").snapshot_download
    local = stage / "model"
    options = {
        "cache_dir": str(stage / "hub"),
        "local_dir": str(local),
        "allow_patterns": list(_PATTERNS),
    }
    try:
        manifest = snapshot(repository, dry_run=True, **options)
    except Exception:
        raise ValueError("Could not list the files for the speech model.") from None
    sizes: dict[str, int] = {}
    normalized: set[str] = set()
    revisions: set[str] = set()
    for item in manifest:
        name, size = item.filename, item.file_size
        if (
            not isinstance(name, str)
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", name)
            or (
                name not in _EXACT_FILES
                and re.fullmatch(r"vocabulary\.[A-Za-z0-9]+(?:[._-][A-Za-z0-9]+)*", name) is None
            )
            or type(size) is not int
            or size < 1
            or name.casefold() in normalized
        ):
            raise ValueError("The speech model file list has an unknown name or size.")
        sizes[name] = size
        normalized.add(name.casefold())
        if not isinstance(item.commit_hash, str):
            raise ValueError("The speech model has an invalid revision.")
        revisions.add(item.commit_hash)
    if not _REQUIRED.issubset(sizes) or len(revisions) != 1:
        raise ValueError("The speech model lacks required files or an exact revision.")
    (revision,) = revisions
    if _REVISION.fullmatch(revision) is None:
        raise ValueError("The speech model has an invalid revision.")
    total = sum(sizes.values())
    if shutil.disk_usage(stage).free < total:
        raise ValueError("There is not enough free space for the speech model.")

    progress_class, report = _reporter(stage / PROGRESS_FILE, total)
    try:
        snapshot(repository, revision=revision, tqdm_class=progress_class, **options)
    except Exception:
        raise ValueError("Could not download the files for the speech model.") from None
    if local.is_symlink() or local.is_junction():
        raise ValueError("The staged speech model folder changed.")
    verified = stage / VERIFIED_FOLDER
    verified.mkdir()
    for name, expected_size in sizes.items():
        file = local / name
        if (
            file.is_symlink()
            or file.is_junction()
            or not file.is_file()
            or file.stat().st_size != expected_size
        ):
            raise ValueError("The downloaded speech model is incomplete.")
        file.rename(verified / name)
    report(total, force=True)
    return {"model": model, "repository": repository, "revision": revision}


def publish_model(cache: Path, stage: Path, repository: str, revision: str) -> bool:
    """Make the complete model available to the runtime's ordinary local cache lookup."""
    checked_stage(cache, stage)
    if not _REPOSITORY.fullmatch(repository) or not _REVISION.fullmatch(revision):
        raise ValueError("The downloaded speech model has invalid cache coordinates.")
    verified = stage / VERIFIED_FOLDER
    if (
        not verified.is_dir()
        or verified.is_junction()
        or verified.is_symlink()
        or not _REQUIRED.issubset(file.name for file in verified.iterdir())
    ):
        raise ValueError("The verified speech model is missing.")
    destination = cache
    for component in ("models--" + repository.replace("/", "--"), "snapshots"):
        destination = destination / component
        destination.mkdir(exist_ok=True)
        if destination.is_symlink() or destination.is_junction():
            raise ValueError("The speech model cache contains an unexpected link.")
    target = destination / revision
    if target.is_symlink() or target.is_junction():
        raise ValueError("The speech model snapshot contains an unexpected link.")
    if target.exists():
        return False
    verified.rename(target)
    return True


def read_progress(stage: Path) -> tuple[int, int, float] | None:
    """Read the next bounded bridge progress sample, if it has published one."""
    try:
        with (stage / PROGRESS_FILE).open(encoding="utf-8") as stream:
            raw = stream.read(513)
        if len(raw) > 512:
            return None
        value = json.loads(raw)
        done, total, elapsed = value["done"], value["total"], value["elapsed"]
    except (OSError, UnicodeError, ValueError, TypeError, KeyError):
        return None
    if (
        type(done) is not int
        or type(total) is not int
        or not 0 <= done <= total <= 2**63 - 1
        or total == 0
        or type(elapsed) not in (int, float)
        or not 0 <= elapsed <= 7200
    ):
        return None
    return done, total, float(elapsed)


def describe_progress(model: str, done: int, total: int, seconds: float) -> str:
    """Report model bytes and an ETA based on this download's throughput."""
    completed = f"{size_text(done)} of {size_text(total)} ({done / total:.0%})"
    if done == total:
        return f"{model} model: {completed}. Verifying download."
    if done == 0 or seconds < 1.0:
        return f"{model} model: {completed}. Estimating time remaining."
    remaining = min(7200, math.ceil((total - done) * seconds / done))
    eta = f"{remaining // 60} min {remaining % 60} s" if remaining >= 60 else f"{remaining} s"
    return f"{model} model: {completed}. About {eta} remaining."
