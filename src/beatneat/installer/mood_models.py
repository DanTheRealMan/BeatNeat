"""Stage and verify local add-on assets from their official HTTPS sources.

0.8.59: :func:`install_models` reports its progress from the download stream itself: the bytes
of every pinned file together, so the installer shows bytes, a percentage and the time left. The
pinned files, their sizes and their SHA-256 checks are unchanged. Everything is staged in a
``.mood-setup-`` folder beside the model folder and moved into place in one rename only once
every file verified (:func:`remove_staging` clears a staging folder an ended setup left behind).
0.8.60: a download in setup is resumable. Its verified bytes stay in the installer's download
store (``pinned_download``), so Stop or an interruption keeps them for Continue, and the
progress also counts the bytes this attempt sent: ``progress(done, total, sent, seconds)``.
"""

from __future__ import annotations

import hashlib
import shutil
import time
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from tempfile import TemporaryDirectory

from beatneat.audio.essentia_signal import ESSENTIA_ASSETS, ModelAsset
from beatneat.audio.mood_signal import CLAP_CHECKPOINT, MODEL_REVISION
from beatneat.installer import DEFAULT_DOWNLOAD_RETENTION_DAYS
from beatneat.installer.layout import MOOD_STAGING_PREFIX, move_without_replace
from beatneat.installer.pinned_download import acquire_asset, discard_plan, download_store
from beatneat.providers.http import (
    ProviderHttpError,
    RedirectPolicy,
    RedirectRule,
    UrllibTransport,
)

_CLAP_REPOSITORY = "/laion/clap-htsat-unfused"
_CLAP_SOURCE = f"{_CLAP_REPOSITORY}/resolve/{MODEL_REVISION}/"
_CLAP_CACHE = f"/api/resolve-cache/models{_CLAP_REPOSITORY}/{MODEL_REVISION}/"
_CLAP_CDN_HOST = "us.aws.cdn.hf.co"
_CLAP_CDN_PATH = (
    "/xet-bridge-us/63ee964c049599a8df94e360/"
    "5b55204f95293d43da7a163e2aada7924afe0fe8bd5367ccc04662572be0169b"
)
CLAP_CDN = f"https://{_CLAP_CDN_HOST}{_CLAP_CDN_PATH}"
_HUB = frozenset({"huggingface.co"})
CLAP_REDIRECTS = RedirectPolicy(
    allowed_hosts=frozenset(),
    # The pinned CDN can return more than eight public addresses in one DNS answer.
    maximum_resolved_addresses=32,
    rules=(
        RedirectRule(hosts=_HUB, path_prefixes=(_CLAP_SOURCE,)),
        RedirectRule(hosts=_HUB, path_prefixes=(_CLAP_CACHE,), allow_query=True),
        RedirectRule(
            hosts=frozenset({_CLAP_CDN_HOST}),
            path_prefixes=(_CLAP_CDN_PATH,),
            allow_query=True,
        ),
    ),
)
CLAP_ASSETS = tuple(
    ModelAsset(name, size, digest, f"https://huggingface.co{_CLAP_SOURCE}{name}")
    for name, (size, digest) in CLAP_CHECKPOINT.items()
)
# The staging folder's name prefix (beside the model folder).
STAGING_PREFIX = MOOD_STAGING_PREFIX


def total_bytes() -> int:
    """The size of every pinned model file together (what the progress counts to)."""

    return sum(asset.size for asset in (*CLAP_ASSETS, *ESSENTIA_ASSETS))


def remove_staging(parent: Path) -> list[Path]:
    """Remove the staging folders a stopped or ended setup left in ``parent`` (only folders
    this module names; never the model folder itself, nor the download store's saved bytes)."""

    removed: list[Path] = []
    with suppress(OSError):
        for entry in parent.iterdir():
            if (
                entry.name.startswith(STAGING_PREFIX)
                and entry.is_dir()
                and not entry.is_symlink()
                and not entry.is_junction()
            ):
                shutil.rmtree(entry, ignore_errors=True)
                removed.append(entry)
    return removed


def _verify(path: Path, asset: ModelAsset) -> None:
    with suppress(OSError):
        if path.is_file() and not path.is_symlink() and path.stat().st_size == asset.size:
            with path.open("rb") as data:
                if hashlib.file_digest(data, "sha256").hexdigest() == asset.sha256:
                    return
    raise ValueError(f"The model {asset.name} has the wrong size or SHA-256.")


def _verify_installation(folder: Path) -> None:
    if not folder.is_dir() or folder.is_symlink() or folder.is_junction():
        raise ValueError("The Mood add-on needs a local model folder.")
    for family, assets in (("clap", CLAP_ASSETS), ("essentia", ESSENTIA_ASSETS)):
        target = folder / family
        if not target.is_dir() or target.is_symlink() or target.is_junction():
            raise ValueError(f"The local Mood add-on is missing its {family} folder.")
        if {item.name for item in target.iterdir()} != {asset.name for asset in assets}:
            raise ValueError(f"The local Mood add-on has incomplete or unexpected {family} files.")
        for asset in assets:
            _verify(target / asset.name, asset)


def publish_directory(staged: Path, destination: Path) -> None:
    """Atomically publish the verified directory if the destination is still vacant."""
    move_without_replace(staged, destination)


def mood_assets() -> tuple[ModelAsset, ...]:
    return CLAP_ASSETS + ESSENTIA_ASSETS


type MoodProgress = Callable[[int, int, int, float], None]


def install_models(
    folder: Path,
    *,
    offline: bool = False,
    reuse: Path | None = None,
    download_root: Path | None = None,
    is_cancelled: Callable[[], bool] | None = None,
    progress: MoodProgress | None = None,
    retention_days: int | None = DEFAULT_DOWNLOAD_RETENTION_DAYS,
) -> str:
    """Make the complete verified asset directory visible in one final rename.

    ``progress`` hears the bytes received (or copied from ``reuse``) of every pinned file
    together, as they arrive: ``(done, total, sent this attempt, seconds)``."""
    if folder.exists() or folder.is_symlink() or folder.is_junction():
        _verify_installation(folder)
        return "verified"
    if reuse is not None:
        try:
            _verify_installation(reuse)
        except (OSError, ValueError):
            reuse = None
    if offline and reuse is None:
        raise ValueError("Set up Mood online once to download and verify the pinned models.")
    # What an ended setup left behind is never reused or kept.
    remove_staging(folder.parent)
    with TemporaryDirectory(prefix=STAGING_PREFIX, dir=folder.parent) as scratch:
        staged = Path(scratch) / "models"
        staged.mkdir()
        if reuse is not None:
            total = total_bytes()
            copied = 0
            started = time.monotonic()

            def copy_counted(source: str, target: str) -> object:
                nonlocal copied
                copied_to = shutil.copy2(source, target)
                copied += Path(source).stat().st_size
                if progress is not None:
                    done = min(copied, total)
                    progress(done, total, done, time.monotonic() - started)
                return copied_to

            for name in ("clap", "essentia"):
                destination = staged / name
                shutil.copytree(
                    reuse / name, destination, symlinks=True, copy_function=copy_counted
                )
            _verify_installation(staged)
            publish_directory(staged, folder)
            return "reused"
        root = download_root if download_root is not None else Path(scratch) / "downloads"
        return _acquire_models(root, staged, folder, is_cancelled, progress, retention_days)


def _acquire_models(
    root: Path,
    staged: Path,
    target: Path,
    is_cancelled: Callable[[], bool] | None,
    progress: MoodProgress | None,
    retention_days: int | None,
) -> str:
    completed = attempt_bytes = 0
    total = sum(asset.size for asset in mood_assets())
    started = time.monotonic()

    with download_store(root, mood_assets(), retention_days=retention_days) as store:
        for name, assets, redirects in (
            ("clap", CLAP_ASSETS, CLAP_REDIRECTS),
            ("essentia", ESSENTIA_ASSETS, None),
        ):
            destination = staged / name
            destination.mkdir()
            transport = UrllibTransport(
                maximum_body_bytes=max((asset.size for asset in assets), default=1),
                redirect_policy=redirects,
            )
            for asset in assets:
                sent = 0

                def asset_progress(
                    saved: int,
                    downloaded: int,
                    _elapsed: float,
                    *,
                    ready_before: int = completed,
                    sent_before: int = attempt_bytes,
                ) -> None:
                    nonlocal sent
                    sent = downloaded
                    if progress is not None:
                        progress(
                            ready_before + saved,
                            total,
                            sent_before + downloaded,
                            time.monotonic() - started,
                        )

                source = acquire_asset(
                    store, asset, transport, is_cancelled=is_cancelled, progress=asset_progress
                )
                if shutil.disk_usage(staged).free < asset.size:
                    raise ValueError("There is not enough space to install the verified models.")
                shutil.copyfile(source, destination / asset.name)
                completed += asset.size
                attempt_bytes += sent
        _verify_installation(staged)
        if is_cancelled is not None and is_cancelled():
            raise ProviderHttpError(
                "Model acquisition was interrupted.",
                status=None,
                retryable=False,
                failure_kind="cancelled",
            )
        publish_directory(staged, target)
        # The installed copy is already verified. A busy staging file can be reclaimed later.
        with suppress(OSError, ValueError):
            discard_plan(store)
    return "continued" if completed > attempt_bytes else "downloaded"
