"""Look at every repair that a stop left unfinished, at the next start (0.9.1).

The program that writes runs :func:`recover_repairs` once it holds the writing role, before any
other write. What it does with each entry is ``media_repairs.MediaRepairs.recover``, the same for
the trim, the other lossless repairs, the MPEG Layer II conversion, the RIFF-wrapped MP3 remux,
and for an Undo of any of them that had begun.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.db.settings_repository import UserSettingsRepository

if TYPE_CHECKING:
    from beatneat.automation.audio_repair_operations import AudioRepairOperations
    from beatneat.automation.service import AutomationService


@dataclass
class _Start:
    """What the repairs need of the automation service, before the service exists."""

    session_factory: SessionFactory

    @cached_property
    def _loaded(self) -> UserSettings:
        with self.session_factory() as session:
            return UserSettingsRepository(session).load()

    def _settings(self) -> UserSettings:
        return self._loaded

    def _audio_repairs(self) -> AudioRepairOperations:
        from beatneat.automation.audio_repair_operations import AudioRepairOperations

        return AudioRepairOperations(cast("AutomationService", self))

    def scan(self, *, selected_files: Sequence[Path], after_write: bool = False) -> None:
        from beatneat.application.scan_service import ScanService
        from beatneat.audio.media import inspect_media
        from beatneat.domain.scope import OperationScope

        ScanService.for_settings(
            self.session_factory, self._settings(), inspector=inspect_media
        ).scan(
            OperationScope(roots=(), selected_files=tuple(selected_files)), after_write=after_write
        )

    def integrity_audit(self, paths: Sequence[Path]) -> None:
        from beatneat.application.audio_integrity import AudioIntegrityAuditService

        AudioIntegrityAuditService(self.session_factory).audit(self._records(paths), _Never())

    def fingerprint(self, paths: Sequence[Path]) -> None:
        from beatneat.application.fingerprint_service import FingerprintService
        from beatneat.audio.fingerprint import ChromaprintAdapter

        adapter = ChromaprintAdapter(executable=self._settings().fingerprint_executable)
        for path in paths:
            FingerprintService(self.session_factory, adapter).fingerprint_file(path)

    def _records(self, paths: Sequence[Path]) -> list[Any]:
        from beatneat.db.repositories import InventoryRepository

        with self.session_factory() as session:
            found = [InventoryRepository(session).get_by_path(path) for path in paths]
        return [record for record in found if record is not None]


class _Never:
    def is_cancelled(self) -> bool:
        return False


def recover_repairs(session_factory: SessionFactory) -> int:
    """Settle what can be settled; returns how many unfinished entries were looked at."""

    from beatneat.automation.audio_repair_operations import AudioRepairOperations
    from beatneat.automation.mp2_in_mp3_operations import Mp2InMp3Operations
    from beatneat.automation.riff_wrapped_mp3_operations import RiffWrappedMp3Operations

    service = cast("AutomationService", _Start(session_factory))
    return sum(
        kind(service).recover()
        for kind in (AudioRepairOperations, Mp2InMp3Operations, RiffWrappedMp3Operations)
    )


__all__ = ["recover_repairs"]
