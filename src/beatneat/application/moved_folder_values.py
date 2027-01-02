"""Saved values that name a moved music folder: settings, saved folders and other saved rows.

A song's own path becomes the exact path it was found at. Anything else at or below the old
folder becomes the same place below the new one. The path of a song that is left out stays, and
so does what another program calls the same folder (``db/path_decisions.py``: ``elsewhere``).
"""

from __future__ import annotations

import json
import os
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, NamedTuple

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from beatneat.config import UserSettings
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import AppSettingModel, ScanRootModel
from beatneat.db.moved_folders import FolderMove, inside
from beatneat.db.path_decisions import SAVED_ROW_PATHS, SETTING_PATHS
from beatneat.db.settings_repository import USER_SETTINGS_KEY, UserSettingsRepository
from beatneat.domain.genre_restore import parse_mirror_root
from beatneat.domain.inbox import inbox_key

# The last part of the names that hold what another program calls a folder.
_ELSEWHERE: Final = frozenset(
    name.rpartition(".")[2] for name, decision in SETTING_PATHS.items() if decision == "elsewhere"
)
# Each line names a library folder and the folder with its backup.
_MIRRORS: Final = frozenset({"backup_compare_mirror_roots", "genre_restore_mirror_roots"})
_ROOT: Final = "id,path,normalized_path,recursive,available,last_scan_started_at,"
_ROOT_COLUMNS: Final = (_ROOT + "last_scan_finished_at,last_error").split(",")


@dataclass(frozen=True, slots=True)
class Rewriter:
    """The new text for every path at or below one folder."""

    old_root: str
    new_root: str
    # A song's Library key: its new path, or None for a song that stays.
    songs: Mapping[str, str | None] = field(default_factory=dict)

    @classmethod
    def of(cls, move: FolderMove, songs: Mapping[str, str | None], *, back: bool) -> Rewriter:
        roots = (move.new_root, move.old_root) if back else (move.old_root, move.new_root)
        return cls(*roots, songs)

    def path(self, value: str, name: str = "") -> str | None:
        """None: this text is no path at or below the folder, or it stays as it is. ``name``: the
        field that holds it."""

        # Not ``os.path.isabs``: it also takes "/music", a folder of a server, for one of the
        # drive that this program was started on.
        if len(value) < 3 or "\0" in value or not Path(value).is_absolute():
            return None
        key, old = normalize_path(value), normalize_path(self.old_root)
        below = old.rstrip(os.sep) + os.sep
        if key != old and not key.startswith(below):
            return None
        if key in self.songs:
            found = self.songs[key]
        else:
            above = len(Path(os.path.abspath(self.old_root)).parts)
            rest = Path(os.path.abspath(value)).parts[above:]
            found = str(Path(self.new_root).joinpath(*rest))
        if found is None:
            return None
        # Library keys stay keys. A folder can be spelled like its key: then the name decides.
        spelled = value.startswith(os.path.abspath(self.old_root))
        is_key = value == key and (not spelled or "normalized" in name or name.endswith("key"))
        return normalize_path(found) if is_key else found

    def _mirror(self, line: str) -> str:
        """``<library folder>=<backup folder>``: either can be the folder that moved."""

        library, sign, backup = (part.strip() for part in line.partition("="))
        moved = self.path(library), self.path(backup)
        if not sign or moved == (None, None):
            return line
        after = f"{moved[0] or library}={moved[1] or backup}"
        try:
            parse_mirror_root(after)
        except ValueError:
            return line  # the backup is the library now: it has no backup any more
        return after

    def walk(self, node: Any, name: str = "") -> Any:
        """A saved document with every such path rewritten, names of entries too."""

        if name in _ELSEWHERE:
            return node
        if isinstance(node, str):
            if name in _MIRRORS:
                return self._mirror(node)
            return self.path(node, name) or node
        if isinstance(node, dict):
            return {self.path(key) or key: self.walk(value, key) for key, value in node.items()}
        if isinstance(node, list):
            return [self.walk(value, name) for value in node]
        return node


class SettingChange(NamedTuple):
    """One setting that names the folder."""

    field: str
    before: Any
    after: Any


def setting_changes(settings: UserSettings, rewriter: Rewriter) -> tuple[SettingChange, ...]:
    """The settings that name the folder on this computer, and what they become."""

    fields = {name.partition(".")[0] for name, what in SETTING_PATHS.items() if what == "moves"}
    values = settings.model_dump(mode="json", include=fields)
    return tuple(
        SettingChange(name, before, after)
        for name, before in values.items()
        if (after := rewriter.walk(before, name)) != before
    )


def save_settings(session: Session, changes: Collection[SettingChange]) -> tuple[str, ...]:
    """Save the changes to settings that still have the value ``before``. Returns the names of
    those that a person changed in the meantime: these stay."""

    if not changes:
        return ()
    saved = UserSettingsRepository(session)
    now = saved.read()
    values = now.model_dump(mode="json")
    kept = tuple(change.field for change in changes if values[change.field] != change.before)
    fresh = {change.field: change.after for change in changes if change.field not in kept}
    if fresh:
        checked = UserSettings.model_validate({**values, **fresh})
        saved.save(now.model_copy(update={name: getattr(checked, name) for name in fresh}))
    return kept


def rewrite_rows(session: Session, rewriter: Rewriter) -> None:
    """The other rows of ``app_settings`` that hold paths of songs or folders."""

    _carry_inbox(session, rewriter)
    starts = [
        name
        for name, what in SAVED_ROW_PATHS.items()
        if what == "moves" and not name.startswith("inbox.")
    ]
    model = AppSettingModel
    for row in session.scalars(select(model).where(model.key != USER_SETTINGS_KEY)):
        if not row.key.startswith(tuple(starts)):
            continue
        try:
            before = json.loads(row.value)
        except ValueError:
            continue
        after = rewriter.walk(before)
        if after != before:
            row.value = json.dumps(after, ensure_ascii=False, separators=(",", ":"))
            row.updated_at = datetime.now(UTC)
    session.flush()


def _carry_inbox(session: Session, rewriter: Rewriter) -> None:
    """Follow live places, including those in a folder outside the move.

    A grant never travels with a new path. Settings end removed grants first. The
    journal, operation IDs, original receipts and recovery copies are never rewritten.
    """

    def rekey(row: AppSettingModel, key: str) -> None:
        if row.key != key:
            if session.get(AppSettingModel, key) is not None:
                raise ValueError("Another Inbox record already uses the new place.")
            row.key = key

    for folder in session.execute(text("SELECT id,path,own,asked FROM inbox_folders")).all():
        path = rewriter.path(folder.path) or folder.path
        choices = {}
        for column in ("own", "asked"):
            raw = getattr(folder, column)
            before = json.loads(raw)
            after = rewriter.walk(before)
            choices[column] = raw if after == before else json.dumps(after, ensure_ascii=False)
        if path != folder.path or choices != {"own": folder.own, "asked": folder.asked}:
            session.execute(
                text(
                    "UPDATE inbox_folders SET path=:path,path_key=:key,own=:own,asked=:asked "
                    "WHERE id=:id"
                ),
                dict(choices, path=path, key=normalize_path(path), id=folder.id),
            )
            clock = session.get(AppSettingModel, inbox_key("clock", folder.path))
            if clock is not None:
                rekey(clock, inbox_key("clock", path))

    arrivals = session.execute(text("SELECT id,path,library_path FROM inbox_arrivals ORDER BY id"))
    for part in arrivals.partitions(500):
        updates = []
        for arrival in part:
            path = rewriter.path(arrival.path) or arrival.path
            filed = rewriter.path(arrival.library_path) or arrival.library_path
            if (path, filed) != (arrival.path, arrival.library_path):
                updates.append(
                    dict(id=arrival.id, path=path, key=normalize_path(path), filed=filed)
                )
        if updates:
            session.execute(
                text(
                    "UPDATE inbox_arrivals SET path=:path,path_key=:key,library_path=:filed "
                    "WHERE id=:id"
                ),
                updates,
            )

    # Also keep earlier runs for a name that arrived more than once. Never use a
    # translated question, a tag or a transaction snapshot as a path to change.
    rows = session.scalars(
        select(AppSettingModel).where(AppSettingModel.key.startswith("inbox.song."))
    )
    for row in rows:
        song = json.loads(row.value)
        original = song["original"]
        if row.key != inbox_key("song", original, song["run_id"]):
            raise ValueError("The saved Inbox song does not match its place.")
        places = {name: song[name] for name in ("original", "current")}
        changed = False
        for name in ("original", "current", "compare_path"):
            if moved := rewriter.path(song.get(name, "")):
                song[name] = moved
                changed = True
        if changed:
            # The receipts of its finished steps name these places, and so does their Undo.
            if any(song["done"].get(step) for step in ("write", "file", "repair")):
                made = song.get("made_at") or places
                song["made_at"] = {} if made == {name: song[name] for name in places} else made
            rekey(row, inbox_key("song", song["original"], song["run_id"]))
            row.value = json.dumps(song)
    session.flush()


def carry_unsupported(session: Session, rewriter: Rewriter) -> None:
    """The audio files that a scan found and BeatNeat doesn't read are only listed. They went
    with the folder, and the next scan looks again."""

    start, end = inside(normalize_path(rewriter.old_root))
    rows = session.execute(
        text(
            "SELECT id,path FROM unsupported_media_files "
            "WHERE normalized_path>=:start AND normalized_path<:end"
        ),
        {"start": start, "end": end},
    )
    moved = [
        {"id": number, "path": place, "key": normalize_path(place)}
        for number, path in rows
        if (place := rewriter.path(path)) is not None
    ]
    if moved:
        session.execute(
            text(
                "UPDATE OR REPLACE unsupported_media_files "
                "SET path=:path,normalized_path=:key WHERE id=:id"
            ),
            moved,
        )


class RootChange(NamedTuple):
    """A saved library folder: what it was (None: it is new) and what it becomes (None: another
    saved folder has these songs already)."""

    before: dict[str, Any] | None
    after: str | None


def root_changes(session: Session, move: FolderMove) -> list[RootChange]:
    """What happens to the saved library folders when ``move`` is taken over."""

    rows = [
        dict(zip(_ROOT_COLUMNS, row, strict=True))
        for row in session.execute(
            text(f"SELECT {','.join(_ROOT_COLUMNS)} FROM scan_roots ORDER BY id")  # nosec B608
        )
    ]
    rewriter = Rewriter(move.old_root, move.new_root)
    moved = [row for row in rows if _holds(move.old_key, row["normalized_path"], True)]
    staying = [row for row in rows if row not in moved]
    changes: list[RootChange] = []
    for row in moved:
        after = str(rewriter.path(row["path"]))
        covered = _covered(after, staying)
        changes.append(RootChange(row, None if covered else after))
    there = [
        *staying,
        *(
            {**change.before, "normalized_path": normalize_path(change.after)}
            for change in changes
            if change.before is not None and change.after is not None
        ),
    ]
    above = any(_holds(row["normalized_path"], move.old_key, row["recursive"]) for row in staying)
    if above and not _covered(move.new_root, there):
        # The songs were in a folder of a saved folder. Their new place needs its own.
        changes.append(RootChange(None, move.new_root))
    return changes


def _holds(folder: str, key: str, recursive: bool) -> bool:
    start = folder.rstrip(os.sep) + os.sep
    return key == folder or (bool(recursive) and key.startswith(start))


def _covered(path: str, rows: Collection[Mapping[str, Any]]) -> bool:
    key = normalize_path(path)
    return any(_holds(row["normalized_path"], key, row["recursive"]) for row in rows)


def save_roots(session: Session, changes: Collection[RootChange]) -> None:
    """Carry out ``root_changes``. A folder that moved keeps when it was last scanned."""

    for before, after in changes:
        if before is None and after is not None:
            session.add(
                ScanRootModel(
                    path=after,
                    normalized_path=normalize_path(after),
                    recursive=True,
                    available=True,
                )
            )
            continue
        model = session.get(ScanRootModel, before["id"]) if before is not None else None
        if model is None:
            continue
        if after is None:
            session.delete(model)
            continue
        model.path, model.normalized_path = after, normalize_path(after)
        model.available, model.last_error = True, None
    session.flush()


def give_roots_back(session: Session, changes: Collection[RootChange]) -> None:
    """The Undo of ``save_roots``. A folder that the person removed meanwhile stays removed."""

    for before, after in changes:
        current = None
        if after is not None:
            current = session.scalar(
                select(ScanRootModel).where(ScanRootModel.normalized_path == normalize_path(after))
            )
            if current is None:
                continue
            session.delete(current)
            session.flush()
        if before is None:
            continue
        # Its number may belong to another folder now.
        names = _ROOT_COLUMNS[1:]
        session.execute(
            text(
                f"INSERT OR IGNORE INTO scan_roots ({','.join(names)}) "  # nosec B608
                f"VALUES ({','.join(f':{name}' for name in names)})"
            ),
            {name: before[name] for name in names},
        )


__all__ = [
    "Rewriter",
    "RootChange",
    "SettingChange",
    "carry_unsupported",
    "give_roots_back",
    "rewrite_rows",
    "root_changes",
    "save_roots",
    "save_settings",
    "setting_changes",
]
