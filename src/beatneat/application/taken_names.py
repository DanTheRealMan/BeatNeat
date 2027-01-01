"""Choose an alternative while planning, never when publishing or undoing a move."""

from __future__ import annotations

import hashlib
import os
import stat
from collections.abc import Iterable, Iterator, Mapping, Set
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath
from typing import Any

from beatneat.application.path_readiness import filename_limits
from beatneat.audio.id3_writer import (
    ID3WriteError,
    mp3_audio_payload_digest,
    mp3_audio_payload_length,
)
from beatneat.audio.media import media_audio_payload_digest, media_format_for_path
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.naming import NamingError, numbered_fitting_name
from beatneat.media_reads import read_slot

_UNATTENDED = ContextVar("unattended_names", default=False)
_APPROVED = ContextVar[frozenset[tuple[str, str, str]] | None]("approved_numbers", default=None)
FILENAME_PREVIEW_CHANGED = "The filename preview changed; review the current plan again."


@contextmanager
def unattended_names() -> Iterator[None]:
    """A run that decides names after confirmation cannot answer Ask."""
    token = _UNATTENDED.set(True)
    approved = _APPROVED.set(None)
    try:
        yield
    finally:
        _APPROVED.reset(approved)
        _UNATTENDED.reset(token)


def bind_numbered_names(changes: Iterable[Mapping[str, str]]) -> None:
    """Limit any post-research numbering to the exact Full Auto preview."""
    if _UNATTENDED.get():
        _APPROVED.set(
            frozenset((row["path"], row["occupied"], row["target_path"]) for row in changes)
        )


@read_slot()
def _sha256_file(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def collision_report(
    factory: SessionFactory, path: Path, occupant: Path, *, fingerprint: str | None = None
) -> dict[str, Any]:
    """Compare the two recordings without treating absent evidence as a difference."""
    report: dict[str, Any] = {
        "path": str(occupant),
        "compared_with": str(path),
        "in_library": False,
        "size_bytes": None,
        "same_size": None,
        "byte_identical": None,
        "audio_identical": None,
        "fingerprint_identical": None,
    }
    try:
        own_size = path.stat().st_size
        occupant_size = occupant.stat().st_size
    except OSError:
        return report
    report["size_bytes"] = occupant_size
    report["same_size"] = own_size == occupant_size
    with suppress(OSError):
        report["byte_identical"] = own_size == occupant_size and _sha256_file(path) == _sha256_file(
            occupant
        )
    if report["byte_identical"]:
        report["audio_identical"] = True
    elif path.suffix.casefold() == ".mp3" and occupant.suffix.casefold() == ".mp3":
        with suppress(ID3WriteError, OSError, ValueError):
            report["audio_identical"] = mp3_audio_payload_length(path) == mp3_audio_payload_length(
                occupant
            ) and mp3_audio_payload_digest(path) == mp3_audio_payload_digest(occupant)
    elif media_format_for_path(path) is not None and media_format_for_path(
        path
    ) == media_format_for_path(occupant):
        # 0.7.41: two files of one other format compare their audio digests, tags excluded.
        with suppress(ID3WriteError, OSError, ValueError):
            report["audio_identical"] = media_audio_payload_digest(
                path
            ) == media_audio_payload_digest(occupant)
    with factory() as session:
        repository = InventoryRepository(session)
        own = repository.get_by_path(path)
        other = repository.get_by_path(occupant)
    report["in_library"] = other is not None
    own_fingerprint = (own.fingerprint if own is not None else None) or fingerprint
    if own_fingerprint and other is not None and other.fingerprint:
        report["fingerprint_identical"] = own_fingerprint == other.fingerprint
    return report


@dataclass(frozen=True, slots=True)
class TakenNames:
    factory: SessionFactory
    settings: UserSettings
    # One preview only, never shared across workers or carried over to a rebuild.
    claims: dict[Path, Path] = field(default_factory=dict)
    numbered: dict[Path, Path] = field(default_factory=dict)

    def reserve(self, source: Path, target: Path, occupied: Path | None) -> None:
        if self.explicit:
            self.claims[target] = source
            if occupied is not None:
                self.numbered[source] = occupied

    @property
    def explicit(self) -> bool:
        # The two original profile values keep their workflow-specific behaviour.
        return self.settings.tranche_filename_collisions not in (
            "report_duplicates",
            "attention_only",
        )

    def alternative(
        self,
        source: Path,
        requested: Path,
        root: Path,
        *,
        reserved: Set[Path] = frozenset(),
        claimed_by: Path | None = None,
    ) -> Path | None:
        """Resolve a taken song name inside its folder. Unknown comparisons stay put.

        For two planned moves to the same path, compare against the other source.
        A missing song still in Inventory, a link or an unreadable folder isn't authority
        to move anything. A replacement is never offered for a companion or backup.
        """
        mode = self.settings.tranche_filename_collisions
        if mode not in ("number", "compare", "ask") or (mode == "ask" and _UNATTENDED.get()):
            return None
        other = claimed_by or requested
        try:
            info = other.lstat()
            if (
                not stat.S_ISREG(info.st_mode)
                or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            ):
                return None
            if mode == "compare":
                report = collision_report(self.factory, source, other)
                if report["audio_identical"] is not False or report["fingerprint_identical"]:
                    return None
            relative = PureWindowsPath(*requested.relative_to(root).parts)
            limits = filename_limits(self.settings, root)
            with self.factory() as session:
                inventory = InventoryRepository(session)
                for number in range(2, 100):
                    name = numbered_fitting_name(relative, number, limits, fit_filename=True)
                    candidate = requested.with_name(name.name)
                    if candidate == source:
                        return None
                    if (
                        candidate in reserved
                        or candidate in self.claims
                        or os.path.lexists(candidate)
                    ):
                        continue
                    if inventory.get_by_path(candidate) is None:
                        approved = _APPROVED.get()
                        if (
                            approved is not None
                            and (str(source), str(requested), str(candidate)) not in approved
                        ):
                            return None
                        return candidate
        except (OSError, NamingError, ValueError):
            return None
        return None
