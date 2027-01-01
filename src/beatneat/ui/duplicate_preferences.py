"""Desktop keeper preferences. Only current group members can supply a path to a plan."""

from collections.abc import Mapping
from hashlib import sha256
from pathlib import Path
from typing import Any

from PySide6.QtCore import QSettings

from beatneat.ui.duplicate_why import copy_key


def keeper_key(path: str) -> str:
    return sha256(copy_key(path).encode("utf-8", errors="surrogatepass")).hexdigest()


class KeeperPreferences:
    """Library-specific path digests, independent of a comparison or a removal receipt."""

    def __init__(self, database: Path | None = None) -> None:
        self._file = database.with_suffix(database.suffix + ".keepers.ini") if database else None
        self._memory: set[str] = set()

    def _settings(self) -> QSettings:
        return QSettings(str(self._file), QSettings.Format.IniFormat)

    def keys(self) -> set[str]:
        if self._file is None:
            return self._memory.copy()
        store = self._settings()
        store.sync()
        keys = set(store.childKeys())
        if store.status() != QSettings.Status.NoError:
            raise OSError
        return keys

    def replace(self, previous: str, chosen: str) -> bool:
        if self._file is None:
            self._memory.discard(keeper_key(previous))
            if chosen:
                self._memory.add(keeper_key(chosen))
            return True
        store = self._settings()
        if previous:
            store.remove(keeper_key(previous))
        if chosen:
            store.setValue(keeper_key(chosen), True)
        store.sync()
        return store.status() == QSettings.Status.NoError

    def choices(self, items: list[dict[str, Any]]) -> dict[str, str]:
        keys = self.keys()
        if not keys:
            return {}
        return {
            str(item["group_id"]): path
            for item in items
            for member in item.get("members", ())
            if (path := member.get("path")) and keeper_key(path) in keys
        }

    def conflicts(self, preview: Mapping[str, Any]) -> bool:
        try:
            keys = self.keys()
        except OSError:
            return True
        return bool(keys) and any(
            keeper_key(str(path)) in keys
            for group in preview.get("groups", ())
            for path in group.get("remove_paths", ())
        )
