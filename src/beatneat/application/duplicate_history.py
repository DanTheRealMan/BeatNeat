"""Check recovery candidates away from the window. Execution still needs a fresh preview."""

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from beatneat.application.metadata_mutation import MetadataMutationError, capture_file_identity
from beatneat.db.duplicate_removal_history import Removal, RemovedFile, removal_page
from beatneat.db.engine import SessionFactory
from beatneat.platform_paths import managed_path


def _intact(file: RemovedFile) -> bool:
    path = Path(file.recovery_path)
    if not path.is_absolute() or ".." in path.parts or file.size is None or len(file.digest) != 64:
        return False
    try:
        proof = capture_file_identity(managed_path(path))
        return proof.size_bytes == file.size and proof.sha256_hex == file.digest
    except (MetadataMutationError, OSError, ValueError):
        return False


def verified_page(
    factory: SessionFactory,
    offset: int,
    *,
    cancelled: Callable[[], bool],
    progress: Callable[[int, int], None],
) -> tuple[list[Removal], bool] | None:
    """Return a complete page or discard it when cancelled between files."""
    rows, more = removal_page(factory, offset)
    total = sum(len(row.available) for row in rows)
    done = 0
    progress(done, total)
    checked = []
    for row in rows:
        available = {}
        for file in row.files:
            if cancelled():
                return None
            if file.operation in row.available:
                if _intact(file):
                    available[file.operation] = file.path
                done += 1
                progress(done, total)
        checked.append(replace(row, available=available))
    return None if cancelled() else (checked, more)
