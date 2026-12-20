"""Atomic, per-user desktop list preferences with a one-time legacy import."""

from __future__ import annotations

import json
import logging
import os
from contextlib import suppress
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from shutil import copyfileobj
from tempfile import NamedTemporaryFile
from threading import RLock
from time import sleep
from typing import Final
from weakref import WeakKeyDictionary

from filelock import FileLock
from sqlalchemy import or_, select
from sqlalchemy.exc import SQLAlchemyError

from beatneat.db.engine import SessionFactory, database_path_of
from beatneat.db.models import AppSettingModel
from beatneat.db.ui_state_repository import (
    _LIST_LAYOUT_PREFIX,
    DUPLICATES_VIEW_KEY,
    TABLE_LAYOUTS_KEY,
    DuplicatesViewState,
    DuplicatesViewStateRepository,
    ListLayoutState,
    TableLayoutState,
    _validate_table_id,
    decode_duplicates_view,
    decode_list_layout,
    encode_duplicates_view,
    encode_list_layout,
    parse_layout_document,
)
from beatneat.logging import diagnostic_event, diagnostics_active
from beatneat.ui import review_messages as words

_LOG = logging.getLogger(__name__)
_LAYOUT_FILE: Final = "list-layouts.json"
_DUPLICATES_LAYOUT_ID: Final = "duplicates-workspace"
_MAX_LAYOUT_BYTES: Final = 16 * 1024 * 1024
_LOCK_TIMEOUT_SECONDS: Final = 2.0
LAYOUT_READ_NOTICE: Final = words.ACTIVITY_STRIP_LAYOUT_READ.text

_STORE_LOCK = RLock()
_CONFIGURED: WeakKeyDictionary[SessionFactory, Path] = WeakKeyDictionary()
_STORES: WeakKeyDictionary[SessionFactory, LocalLayoutStore] = WeakKeyDictionary()


def configure_layout_store(factory: SessionFactory, data_dir: Path) -> None:
    """Bind the desktop to its local application data folder."""
    with _STORE_LOCK:
        _CONFIGURED[factory] = data_dir / _LAYOUT_FILE
        _STORES.pop(factory, None)


def layout_store(factory: SessionFactory) -> LocalLayoutStore:
    with _STORE_LOCK:
        store = _STORES.get(factory)
        if store is not None:
            return store
        path = _CONFIGURED.get(factory)
        if path is None and (database := _database_path(factory)) is not None:
            path = database.parent / _LAYOUT_FILE
        store = LocalLayoutStore(path)
        _STORES[factory] = store
        return store


def _database_path(factory: SessionFactory) -> Path | None:
    if hasattr(factory, "kw"):
        return database_path_of(factory)
    # Some embedders expose a callable session factory rather than a sessionmaker.
    with factory() as session:
        url = getattr(session.get_bind(), "url", None)
        database = getattr(url, "database", None)
    return (
        Path(database).resolve()
        if isinstance(database, str) and database not in {"", ":memory:"}
        else None
    )


class LocalLayoutStore:
    """One record per list, with process-safe read, merge and replace on writes."""

    def __init__(self, path: Path | None) -> None:
        self._path = path
        self._records: dict[str, object] | None = None
        self._pending: dict[str, object] = {}
        self._initialize_file = False
        self._read_failed = False
        self._save_failed = False
        self._lock = RLock()
        self._read_lock = RLock()
        self._writer_lock = RLock()

    @property
    def read_failed(self) -> bool:
        with self._lock:
            return self._read_failed

    @property
    def save_failed(self) -> bool:
        with self._lock:
            return self._save_failed

    def list_layout(
        self, factory: SessionFactory, list_id: str, columns: tuple[str, ...]
    ) -> ListLayoutState | None:
        return decode_list_layout(self._record(factory, list_id, "list"), columns)

    def table_layout(
        self, factory: SessionFactory, list_id: str, *, column_count: int
    ) -> TableLayoutState | None:
        value = self._record(factory, list_id, "table")
        if not isinstance(value, dict):
            return None
        try:
            user_columns = value.get("user_columns")
            state = TableLayoutState(
                widths=tuple(value["widths"]),
                sort_column=value["sort_column"],
                descending=value["descending"],
                user_columns=None if user_columns is None else tuple(user_columns),
            )
        except (KeyError, TypeError, ValueError):
            return None
        return state if len(state.widths) == column_count else None

    def _record(self, factory: SessionFactory, list_id: str, kind: str) -> object:
        self.load(factory)
        with self._lock:
            record = self._pending.get(list_id, (self._records or {}).get(list_id))
        if isinstance(record, dict) and record.get("kind") == kind:
            return record.get("value")
        return None

    def stage_list(self, list_id: str, state: ListLayoutState) -> None:
        self._stage(list_id, "list", encode_list_layout(state))

    def stage_table(self, list_id: str, state: TableLayoutState) -> None:
        self._stage(list_id, "table", asdict(state))

    def _stage(self, list_id: str, kind: str, value: dict[str, object]) -> None:
        _validate_table_id(list_id)
        with self._lock:
            self._pending[list_id] = {"kind": kind, "value": value}

    def save_list(self, factory: SessionFactory, list_id: str, state: ListLayoutState) -> None:
        self.stage_list(list_id, state)
        self.flush(factory)

    def save_table(self, factory: SessionFactory, list_id: str, state: TableLayoutState) -> None:
        self.stage_table(list_id, state)
        self.flush(factory)

    def duplicates_view(self, factory: SessionFactory, *, column_count: int) -> DuplicatesViewState:
        record = self._record(factory, _DUPLICATES_LAYOUT_ID, "duplicates")
        if record is not None:
            return decode_duplicates_view(record, column_count=column_count)
        # A layout file saved before Duplicates joined it may still have a legacy row.
        try:
            with factory() as session:
                return DuplicatesViewStateRepository(session).load(column_count=column_count)
        except SQLAlchemyError:
            _LOG.warning("Previous Duplicates layouts could not be loaded.", exc_info=True)
            return DuplicatesViewState()

    def stage_duplicates_view(self, state: DuplicatesViewState) -> None:
        self._stage(_DUPLICATES_LAYOUT_ID, "duplicates", encode_duplicates_view(state))

    def load(self, factory: SessionFactory) -> None:
        """Read preferences once. Setting up or repairing the file is a writer's job."""
        with self._read_lock:
            with self._lock:
                if self._records is not None:
                    return
            saved = None
            if self._path is not None:
                try:
                    saved = _read_layouts(self._path)
                except _DamagedLayout:
                    # A corrupt file can be copied aside before recovering the legacy layouts.
                    pass
                except OSError as error:
                    with self._lock:
                        self._records = {}
                        self._read_failed = True
                    _layout_warning(
                        "list_layout_read_failed",
                        f"Could not read list layouts ({type(error).__name__}).",
                    )
                    return
            if saved is None:
                try:
                    saved = _legacy_layouts(factory)
                except SQLAlchemyError:
                    _LOG.warning("Previous list layouts could not be loaded.", exc_info=True)
                    saved = {}
                initialize = self._path is not None
            else:
                initialize = False
            with self._lock:
                self._records = saved
                self._initialize_file = initialize

    def flush(self, factory: SessionFactory) -> None:
        """Write one snapshot of all staged choices, keeping them staged on failure."""
        self.load(factory)
        with self._writer_lock:
            with self._lock:
                previous = dict(self._records or {})
                staged = dict(self._pending)
                initialize = self._initialize_file
                protect = self._read_failed
            if not staged and not initialize and not protect:
                return
            try:
                saved = self._merged_records(previous, staged, protect=protect)
            except OSError as error:
                with self._lock:
                    first_failure = not self._save_failed
                    self._save_failed = True
                if first_failure:
                    reason = type(error).__name__
                    _layout_warning(
                        "list_layout_save_failed", f"Could not save list layouts ({reason})."
                    )
                raise
            if saved is None:
                return
            with self._lock:
                self._records = saved
                self._initialize_file = False
                self._read_failed = False
                self._save_failed = False
                for list_id, record in staged.items():
                    if self._pending.get(list_id) is record:
                        del self._pending[list_id]

    def _merged_records(
        self, previous: dict[str, object], staged: dict[str, object], *, protect: bool
    ) -> dict[str, object] | None:
        path = self._path
        if path is None:
            return {**previous, **staged}
        path.parent.mkdir(parents=True, exist_ok=True)
        with _layout_lock(path):
            try:
                saved = _read_layouts(path)
            except OSError as error:
                if protect:
                    return None
                if not isinstance(error, _DamagedLayout):
                    raise
                _preserve_damaged_file(path)
                saved = None
            if protect and saved is None:
                return None
            if saved is None or staged:
                saved = {**(previous if saved is None else saved), **staged}
                _write_layouts(path, saved)
        return saved


class _DamagedLayout(OSError):
    pass


def _preserve_damaged_file(path: Path) -> None:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    backup = path.with_name(f"{path.name}.damaged-{stamp}")
    with path.open("rb") as source, backup.open("xb") as target:
        try:
            copyfileobj(source, target)
            target.flush()
            os.fsync(target.fileno())
        except OSError:
            target.close()
            with suppress(OSError):
                backup.unlink()
            raise
    _layout_warning("list_layout_damaged", f"Kept the unreadable list layouts in {backup.name}.")


def _layout_warning(event: str, message: str) -> None:
    if diagnostics_active():
        diagnostic_event(event, message=message)
    else:
        _LOG.warning("%s", message)


def _legacy_layouts(factory: SessionFactory) -> dict[str, object]:
    """Read all legacy list and table rows in one read-only query."""
    with factory() as session:
        rows = session.execute(
            select(AppSettingModel.key, AppSettingModel.value).where(
                or_(
                    AppSettingModel.key == TABLE_LAYOUTS_KEY,
                    AppSettingModel.key == DUPLICATES_VIEW_KEY,
                    AppSettingModel.key.startswith(_LIST_LAYOUT_PREFIX),
                )
            )
        ).all()
    tables: dict[str, object] = {}
    lists: dict[str, object] = {}
    for key, text in rows:
        value = parse_layout_document(text)
        if value is None:
            continue
        if key == TABLE_LAYOUTS_KEY:
            tables.update(
                (list_id, {"kind": "table", "value": state})
                for list_id, state in value.items()
                if isinstance(state, dict)
            )
        elif key == DUPLICATES_VIEW_KEY:
            lists[_DUPLICATES_LAYOUT_ID] = {"kind": "duplicates", "value": value}
        else:
            lists[key.removeprefix(_LIST_LAYOUT_PREFIX)] = {"kind": "list", "value": value}
    return {**tables, **lists}


def _read_layouts(path: Path) -> dict[str, object] | None:
    try:
        with path.open("rb") as handle:
            raw = handle.read(_MAX_LAYOUT_BYTES + 1)
    except FileNotFoundError:
        return None
    if len(raw) > _MAX_LAYOUT_BYTES:
        raise _DamagedLayout("List layouts exceed the size limit.")
    try:
        document = parse_layout_document(raw.decode("utf-8"))
    except UnicodeError as error:
        raise _DamagedLayout("List layouts are not UTF-8.") from error
    if document is None or type(document.get("schema")) is not int or document["schema"] != 1:
        raise _DamagedLayout("List layouts have an unsupported schema or invalid JSON.")
    records = document.get("layouts")
    if not isinstance(records, dict):
        raise _DamagedLayout("List layout records are missing.")
    return records


def _layout_lock(path: Path) -> FileLock:
    return FileLock(path.with_suffix(".lock"), timeout=_LOCK_TIMEOUT_SECONDS)


def _write_layouts(path: Path, records: dict[str, object]) -> None:
    data = json.dumps({"schema": 1, "layouts": records}, ensure_ascii=True, separators=(",", ":"))
    if len(data) > _MAX_LAYOUT_BYTES:
        raise OSError("The saved list layouts exceed their size limit.")
    temporary: Path | None = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False
        ) as handle:
            temporary = Path(handle.name)
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        # On Windows a reader can briefly hold the destination open without delete sharing.
        for delay in (0.01, 0.02, 0.04, 0.08, 0.16):
            try:
                temporary.replace(path)
                return
            except PermissionError:
                sleep(delay)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
