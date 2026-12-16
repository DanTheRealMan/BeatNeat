"""Choose managed recovery folder names from already verified installation facts."""

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path


class RecoveryRootName(StrEnum):
    LEGACY = "MP3 Cleaner Recovery"
    BEATNEAT = "BeatNeat Recovery"


@dataclass(frozen=True, slots=True)
class RecoveryRootNames:
    write_name: RecoveryRootName
    search_names: tuple[RecoveryRootName, RecoveryRootName]


def resolve_recovery_roots(
    *,
    has_legacy_folder: bool,
    has_legacy_receipts: bool,
    has_beatneat_folder: bool,
    configured_name: RecoveryRootName,
) -> RecoveryRootNames:
    """Select the name for new removals and the search order for either generation.

    Callers supply facts about managed recovery roots and receipts from their own validated scope.
    Existing receipts still identify their original backup paths.
    """
    legacy, beatneat = RecoveryRootName.LEGACY, RecoveryRootName.BEATNEAT
    if has_legacy_folder and has_beatneat_folder:
        write_name = configured_name
    elif has_legacy_folder or has_legacy_receipts:
        write_name = legacy
    else:
        write_name = beatneat
    other = beatneat if write_name == legacy else legacy
    return RecoveryRootNames(write_name, (write_name, other))


def suggested_folder(volume: Path, *, retained: bool = False) -> Path:
    """Suggest a name only. A configured location or receipt always takes precedence."""
    legacy = volume / RecoveryRootName.LEGACY
    current = volume / RecoveryRootName.BEATNEAT
    choice = resolve_recovery_roots(
        has_legacy_folder=legacy.is_dir(),
        has_legacy_receipts=retained,
        has_beatneat_folder=current.is_dir(),
        configured_name=RecoveryRootName.LEGACY,
    )
    return volume / choice.write_name
