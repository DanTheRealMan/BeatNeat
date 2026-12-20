"""Give pytest and its children a private process temp root and report leaked folders."""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

import pytest

_SESSION_ROOT = "MP3_CLEANER_PYTEST_TEMP_ROOT"
_ABSOLUTE = os.path.abspath


class TempDirectoryGuard:
    def __init__(self) -> None:
        inherited_root = os.environ.get(_SESSION_ROOT)
        self._storage: tempfile.TemporaryDirectory[str] | None = None
        self._patch = pytest.MonkeyPatch()
        if inherited_root is None:
            system_temp = tempfile.gettempdir()
            self._storage = tempfile.TemporaryDirectory(prefix="mp3-cleaner-test-run-")
            inherited_root = str(Path(self._storage.name).resolve())
            self._patch.setenv(_SESSION_ROOT, inherited_root)
            for name in ("TMPDIR", "TEMP", "TMP"):
                self._patch.setenv(name, inherited_root)
            # Preserve pytest's normal tmp_path retention and any explicit --basetemp.
            if "PYTEST_DEBUG_TEMPROOT" not in os.environ:
                self._patch.setenv("PYTEST_DEBUG_TEMPROOT", system_temp)
        self._patch.setattr(tempfile, "tempdir", inherited_root)
        self.root = Path(inherited_root)
        self._root_key = os.path.normcase(inherited_root)
        self._inherited_test = os.environ.get("PYTEST_CURRENT_TEST")
        self._journal = self.root / f".directory-owners-{os.getpid()}.jsonl"
        self._active = True
        sys.addaudithook(self._audit)

    def _audit(self, event: str, arguments: tuple[object, ...]) -> None:
        if not self._active or event != "os.mkdir":
            return
        path = arguments[0]
        if not isinstance(path, (str, bytes)):
            return
        if arguments[2] != -1 and not os.path.isabs(path):
            return
        parent, name = os.path.split(os.path.normcase(_ABSOLUTE(os.fsdecode(path))))
        if parent != self._root_key:
            return
        owner = os.environ.get("PYTEST_CURRENT_TEST") or self._inherited_test or "pytest setup"
        with self._journal.open("a", encoding="utf-8") as journal:
            journal.write(json.dumps((name, owner)) + "\n")

    def survivors(self) -> list[str]:
        # The process that created the root checks it after local xdist workers have finished.
        if self._storage is None:
            return []
        with os.scandir(self.root) as entries:
            names = sorted(
                entry.name
                for entry in entries
                if entry.is_dir(follow_symlinks=False) or entry.is_symlink()
            )
        if not names:
            return []
        owners = {}
        for journal in self.root.glob(".directory-owners-*.jsonl"):
            for line in journal.read_text(encoding="utf-8").splitlines():
                try:
                    name, owner = json.loads(line)
                except (ValueError, TypeError):
                    # A killed child can leave a short write. The directory still counts.
                    continue
                owners[name] = owner
        return [
            f"{name} ({owners.get(os.path.normcase(name), 'subprocess or pytest setup')})"
            for name in names
        ]

    def close(self) -> None:
        if not self._active:
            return
        self._active = False
        self._patch.undo()
        if self._storage is not None:
            self._storage.cleanup()
