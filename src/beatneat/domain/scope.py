"""Immutable operation-scope value objects.

A scope is captured before a job starts so later UI selection changes cannot broaden the set
of files being processed.
"""

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class ScanRoot:
    """A selected directory and whether its descendants are included."""

    path: Path
    recursive: bool = True


@dataclass(frozen=True, slots=True)
class OperationScope:
    """The exact roots included in one operation."""

    roots: tuple[ScanRoot, ...]
    selected_files: tuple[Path, ...] = ()

    def __post_init__(self) -> None:
        """Reject an accidental empty operation."""
        if not self.roots and not self.selected_files:
            raise ValueError("An operation scope requires at least one root or selected file.")
