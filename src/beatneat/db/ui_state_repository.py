"""Validated persistence for non-secret workspace presentation state.

Documents in ``app_settings``: the table layouts (``ui-table-layouts-v1``), since 0.8.4 the
guided tour's progress (``ui-guided-tour-v1``), with the Assistant the provider and privacy
level whose privacy choice the user confirmed (``ui-assistant-privacy-v1``) and since 0.8.9 the
last audit of each tool run from Tools (``ui-tool-audits-v1``: when, how many findings, the
one-line summary its badge shows), and with the Albums view its remembered choices
(``ui-albums-view-v1``: Tracks or Albums, grid or list, tile size, filter, sort, one-track albums,
the details panel), and Review's divider between the queue and the proposal once the user dragged
it (``ui-review-split-v1``: the queue's share of their width). Since 0.8.58 they also hold the
columns Review's Columns menu hides (``ui-review-columns-v1``) and Settings' divider between the
names and descriptions and the controls (``ui-settings-columns-v1``: the names column's share).
Since 0.8.59 Activity's "Always show the journal" (``ui-activity-journal-v1``), Help's width
once the user dragged its edge (``ui-help-panel-v1``) and Home's remembered choices
(``ui-home-v1``: Library quality's Show N fold and the paused runs dismissed from Running and
next) are kept too.
Since 0.9.9 the tools opened last from Tools (``ui-tools-recent-v1``: their keys, newest first)
are kept for its Recently used filter.
Individually remembered lists use one versioned row per ID (``ui-list:<id>``). Call
``ListLayoutRepository.load(id, columns)`` with stable column IDs in default visual order,
and save the resulting ``ListLayoutState`` when the user changes an order, width, sort, or page
size. An incompatible column set resets the column preferences and keeps a valid page size.

Since 0.8.67 a new library remembers that the first start's guide is still to come
(``ui-first-start-v1``: waiting, then finished); an older library has no such row.

Since 0.9.10 the Mood tool remembers which of its two views the person uses
(``ui-mood-view-v1``: the list or the map, and whether the map is shown as its table).

Since 0.9.11 Review's list on the left remembers its folded groups and which entries it showed
(``ui-review-rail-v1``), and whether it shows all filters, so it opens as it was left.

All are per-user interface state, not settings: settings profiles do not carry them and no
operation reads them.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final, Literal
from uuid import uuid4

from sqlalchemy import case, func, select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session

from beatneat.db.models import AppSettingModel

TABLE_LAYOUTS_KEY = "ui-table-layouts-v1"
TOUR_PROGRESS_KEY = "ui-guided-tour-v1"
ASSISTANT_PRIVACY_KEY = "ui-assistant-privacy-v1"
TOOL_AUDITS_KEY = "ui-tool-audits-v1"
FIRST_START_KEY = "ui-first-start-v1"
_MAX_TOOLS = 64  # 0.9.9: the tasks of one tool have a check each
_MAX_SUMMARY = 200
TourStatus = Literal["not_started", "stopped", "finished"]
_TOUR_STATUSES: frozenset[str] = frozenset({"not_started", "stopped", "finished"})
_MIN_COLUMN_WIDTH = 56
_MAX_COLUMN_WIDTH = 2000
_MAX_TABLES = 32
_MAX_COLUMNS = 32


@dataclass(frozen=True, slots=True)
class TableLayoutState:
    """One table's safe, versioned presentation preferences."""

    widths: tuple[int, ...]
    sort_column: int
    descending: bool
    # 0.8.15: the columns the user resized (a fitted table keeps their widths and fits the rest);
    # None for a layout saved before (the table infers them from its defaults).
    user_columns: tuple[int, ...] | None = None

    def __post_init__(self) -> None:
        if not self.widths or len(self.widths) > _MAX_COLUMNS:
            raise ValueError("Table layouts require between 1 and 32 column widths.")
        if any(
            isinstance(width, bool)
            or not isinstance(width, int)
            or not _MIN_COLUMN_WIDTH <= width <= _MAX_COLUMN_WIDTH
            for width in self.widths
        ):
            raise ValueError("Table column widths must be integers between 56 and 2000.")
        if (
            isinstance(self.sort_column, bool)
            or not isinstance(self.sort_column, int)
            or not 0 <= self.sort_column < len(self.widths)
        ):
            raise ValueError("Table sort column must identify a persisted column.")
        if not isinstance(self.descending, bool):
            raise ValueError("Table sort direction must be boolean.")
        if self.user_columns is not None and any(
            isinstance(column, bool)
            or not isinstance(column, int)
            or not 0 <= column < len(self.widths)
            for column in self.user_columns
        ):
            raise ValueError("User-resized columns must identify persisted columns.")


class TableLayoutRepository:
    """Read and write table layouts inside one bounded app-settings document."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def load(self, table_id: str, *, column_count: int) -> TableLayoutState | None:
        """Return a valid layout matching the current table shape, else no layout."""

        _validate_table_id(table_id)
        if not 1 <= column_count <= _MAX_COLUMNS:
            raise ValueError("Table column count must be between 1 and 32.")
        document = self._load_document()
        raw = document.get(table_id)
        if not isinstance(raw, dict):
            return None
        try:
            widths = tuple(raw["widths"])
            user = raw.get("user_columns")
            state = TableLayoutState(
                widths=widths,
                sort_column=raw["sort_column"],
                descending=raw["descending"],
                user_columns=None if user is None else tuple(user),
            )
        except (KeyError, TypeError, ValueError):
            return None
        return state if len(state.widths) == column_count else None

    def save(self, table_id: str, state: TableLayoutState) -> None:
        """Upsert one validated layout without disturbing other workspaces."""

        _validate_table_id(table_id)
        document = self._load_document()
        if table_id not in document and len(document) >= _MAX_TABLES:
            raise ValueError("At most 32 table layouts may be persisted.")
        entry: dict[str, object] = {
            "widths": list(state.widths),
            "sort_column": state.sort_column,
            "descending": state.descending,
        }
        if state.user_columns is not None:
            entry["user_columns"] = sorted(set(state.user_columns))
        document[table_id] = entry
        model = self._session.scalar(
            select(AppSettingModel).where(AppSettingModel.key == TABLE_LAYOUTS_KEY)
        )
        if model is None:
            model = AppSettingModel(key=TABLE_LAYOUTS_KEY)
            self._session.add(model)
        model.value = json.dumps(document, separators=(",", ":"), sort_keys=True)
        model.updated_at = datetime.now(UTC)

    def _load_document(self) -> dict[str, object]:
        model = self._session.scalar(
            select(AppSettingModel).where(AppSettingModel.key == TABLE_LAYOUTS_KEY)
        )
        if model is None:
            return {}
        try:
            document = json.loads(model.value)
        except (TypeError, json.JSONDecodeError):
            return {}
        return document if isinstance(document, dict) else {}


def _validate_table_id(table_id: str) -> None:
    if not _is_short_identifier(table_id):
        raise ValueError("Table layout IDs must be short alphanumeric identifiers.")


LIST_PAGE_SIZES = (25, 50, 100, 250)
_LIST_LAYOUT_PREFIX = "ui-list:"
_LIST_LAYOUT_SCHEMA = 1
_MAX_LIST_COLUMNS = 400


def _valid_list_columns(columns: tuple[str, ...]) -> bool:
    return (
        0 < len(columns) <= _MAX_LIST_COLUMNS
        and all(isinstance(column, str) and 0 < len(column) <= 160 for column in columns)
        and len(set(columns)) == len(columns)
    )


@dataclass(frozen=True, slots=True)
class ListLayoutState:
    """Columns in visual order, width overrides by ID, sort and optional page size."""

    columns: tuple[str, ...]
    widths: dict[str, int]
    sort_column: str | None
    descending: bool
    page_size: int | None

    def __post_init__(self) -> None:
        if not _valid_list_columns(self.columns):
            raise ValueError("List order must contain distinct column IDs.")
        if any(
            column not in self.columns
            or isinstance(width, bool)
            or not isinstance(width, int)
            or not 24 <= width <= _MAX_COLUMN_WIDTH
            for column, width in self.widths.items()
        ):
            raise ValueError("List widths must identify columns and be between 24 and 2000.")
        if self.sort_column is not None and self.sort_column not in self.columns:
            raise ValueError("The list sort column must identify a column.")
        if not isinstance(self.descending, bool):
            raise ValueError("The list sort direction must be boolean.")
        if self.page_size is not None and (
            not isinstance(self.page_size, int) or self.page_size not in LIST_PAGE_SIZES
        ):
            raise ValueError("List page size must be one of the rows-per-page choices.")


class ListLayoutRepository:
    """Read legacy list preferences and keep their format available for existing records."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def load(self, list_id: str, columns: tuple[str, ...]) -> ListLayoutState | None:
        _validate_table_id(list_id)
        model = self._session.get(AppSettingModel, _LIST_LAYOUT_PREFIX + list_id)
        return (
            None
            if model is None
            else decode_list_layout(parse_layout_document(model.value), columns)
        )

    def save(self, list_id: str, state: ListLayoutState) -> None:
        """Store a legacy record. Desktop layout changes use the per-user file."""
        _validate_table_id(list_id)
        now = datetime.now(UTC)
        value = json.dumps(encode_list_layout(state), separators=(",", ":"), sort_keys=True)
        query = insert(AppSettingModel).values(
            key=_LIST_LAYOUT_PREFIX + list_id, value=value, updated_at=now
        )
        self._session.execute(
            query.on_conflict_do_update(
                index_elements=[AppSettingModel.key],
                set_={"value": query.excluded.value, "updated_at": now},
            )
        )


def parse_layout_document(value: str) -> dict[str, object] | None:
    """Read one layout document while treating corrupt text as missing."""
    try:
        document = json.loads(value)
    except (RecursionError, TypeError, ValueError):
        return None
    return document if isinstance(document, dict) else None


def decode_list_layout(document: object, columns: tuple[str, ...]) -> ListLayoutState | None:
    """Restore a valid order, widths and sort for the current column set."""
    if not _valid_list_columns(columns) or not isinstance(document, dict):
        return None
    raw_size = document.get("page_size")
    page_size = raw_size if isinstance(raw_size, int) and raw_size in LIST_PAGE_SIZES else None
    default = ListLayoutState(columns, {}, None, False, page_size)
    schema = document.get("schema")
    raw_columns = document.get("columns")
    widths = document.get("widths")
    sort = document.get("sort")
    if (
        isinstance(schema, bool)
        or not isinstance(schema, int)
        or schema != _LIST_LAYOUT_SCHEMA
        or not isinstance(raw_columns, list)
        or not isinstance(widths, dict)
        or not isinstance(sort, dict)
    ):
        return default
    try:
        state = ListLayoutState(
            tuple(raw_columns), widths, sort["column"], sort["descending"], page_size
        )
    except (KeyError, TypeError, ValueError):
        return default
    return state if set(state.columns) == set(columns) else default


def encode_list_layout(state: ListLayoutState) -> dict[str, object]:
    return {
        "schema": _LIST_LAYOUT_SCHEMA,
        "columns": list(state.columns),
        "widths": state.widths,
        "sort": {"column": state.sort_column, "descending": state.descending},
        "page_size": state.page_size,
    }


@dataclass(frozen=True, slots=True)
class TourProgressState:
    """Where the guided tour stopped (0.8.4).

    ``status`` is ``not_started`` (never opened), ``stopped`` (closed or skipped at ``step``) or
    ``finished``. ``dont_show_again`` stops the offer to resume at start; the tour stays
    available from Help.
    """

    status: TourStatus = "not_started"
    step: str = ""
    dont_show_again: bool = False

    def __post_init__(self) -> None:
        if self.status not in _TOUR_STATUSES:
            raise ValueError("Tour status must be not_started, stopped or finished.")
        if self.step and not _is_short_identifier(self.step):
            raise ValueError("Tour steps are short alphanumeric identifiers.")
        flag: object = self.dont_show_again
        if not isinstance(flag, bool):
            raise ValueError("Tour 'don't show again' must be boolean.")


class TourProgressRepository:
    """Read and write the guided tour's progress, one small versioned document."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def load(self) -> TourProgressState:
        """The stored progress; a missing or malformed document reads as never started."""

        model = self._session.scalar(
            select(AppSettingModel).where(AppSettingModel.key == TOUR_PROGRESS_KEY)
        )
        if model is None:
            return TourProgressState()
        try:
            document = json.loads(model.value)
            return TourProgressState(
                status=document["status"],
                step=document["step"],
                dont_show_again=document["dont_show_again"],
            )
        except (KeyError, TypeError, ValueError):
            return TourProgressState()

    def save(self, state: TourProgressState) -> None:
        """Upsert the progress document (the caller commits)."""

        model = self._session.scalar(
            select(AppSettingModel).where(AppSettingModel.key == TOUR_PROGRESS_KEY)
        )
        if model is None:
            model = AppSettingModel(key=TOUR_PROGRESS_KEY)
            self._session.add(model)
        model.value = json.dumps(
            {
                "status": state.status,
                "step": state.step,
                "dont_show_again": state.dont_show_again,
            },
            separators=(",", ":"),
            sort_keys=True,
        )
        model.updated_at = datetime.now(UTC)


class FirstStartRepository:
    """Whether the first start's guide is still to come (the caller commits)."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def _row(self) -> AppSettingModel | None:
        return self._session.scalar(
            select(AppSettingModel).where(AppSettingModel.key == FIRST_START_KEY)
        )

    def waiting(self) -> bool:
        row = self._row()
        return row is not None and row.value == "waiting"

    def expect(self) -> None:
        """A new library: the guide opens at the next start of the window."""

        if self._row() is None:
            self._session.add(
                AppSettingModel(key=FIRST_START_KEY, value="waiting", updated_at=datetime.now(UTC))
            )

    def finish(self) -> bool:
        """The guide was finished or closed. False: there was nothing to change."""

        row = self._row()
        if row is None or row.value != "waiting":
            return False
        row.value = "finished"
        row.updated_at = datetime.now(UTC)
        return True


@dataclass(frozen=True, slots=True)
class AssistantPrivacyConsent:
    """The provider and privacy level whose privacy choice the user confirmed, when, and for which
    address (0.9.10; empty in one kept before)."""

    provider: str
    privacy: str
    confirmed_at: str = ""
    address: str = ""

    def __post_init__(self) -> None:
        if not _is_short_identifier(self.provider) or not _is_short_identifier(self.privacy):
            raise ValueError("The Assistant's provider and privacy level are short identifiers.")


class AssistantPrivacyRepository:
    """Read and write the Assistant's confirmed privacy choice (one small document)."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def load(self) -> AssistantPrivacyConsent | None:
        """The confirmed choice; a missing or malformed document reads as none."""

        model = self._session.scalar(
            select(AppSettingModel).where(AppSettingModel.key == ASSISTANT_PRIVACY_KEY)
        )
        if model is None:
            return None
        try:
            document = json.loads(model.value)
            return AssistantPrivacyConsent(
                provider=document["provider"],
                privacy=document["privacy"],
                confirmed_at=str(document.get("confirmed_at", "")),
                address=str(document.get("address", "")),
            )
        except (KeyError, TypeError, ValueError, AttributeError):
            return None

    def save(self, consent: AssistantPrivacyConsent) -> None:
        """Upsert the confirmed choice (the caller commits)."""

        model = self._session.scalar(
            select(AppSettingModel).where(AppSettingModel.key == ASSISTANT_PRIVACY_KEY)
        )
        if model is None:
            model = AppSettingModel(key=ASSISTANT_PRIVACY_KEY)
            self._session.add(model)
        now = datetime.now(UTC)
        model.value = json.dumps(
            {
                "provider": consent.provider,
                "privacy": consent.privacy,
                "confirmed_at": consent.confirmed_at or now.isoformat(),
                "address": consent.address,
            },
            separators=(",", ":"),
            sort_keys=True,
        )
        model.updated_at = now


@dataclass(frozen=True, slots=True)
class ToolAuditRecord:
    """A tool's last audit from Tools (0.8.9): when, its findings and its summary line."""

    at: datetime
    found: int
    summary: str
    # Every save has its own identity, even if the time, count and summary all repeat.
    revision: str = ""
    # 0.9.9: how many items of the scope got no answer, and how many are not right but can't be put
    # right with this tool. With any of them a result is not "all clear".
    unread: int = 0
    unsolved: int = 0
    # How many items no check has looked at yet: nothing is known of them, good or bad.
    never: int = 0
    # The check covered everything the tool can check. An earlier version did not save that, and
    # its result can come from one folder: it is never "all clear".
    whole: bool = True
    # BeatNeat itself changed files after the check and read them again: the result held then too.
    holds: datetime | None = None

    @property
    def attention(self) -> bool:
        """Something was found, or the check left something open."""

        return bool(self.found or self.unread or self.unsolved)

    @property
    def not_checked(self) -> int:
        """How many items there is no answer for, with those that wait for their first check."""

        return self.unread + self.never

    @property
    def clear(self) -> bool:
        """Everything was checked, and nothing is wrong."""

        return self.whole and not (self.attention or self.never)

    def older_than(self, moment: datetime | None) -> bool:
        """Whether files changed (last at ``moment``) after the result was known to hold."""

        held = self.at if self.holds is None else max(self.at, self.holds)
        return moment is not None and held < moment


def audit_revision(value: object) -> str:
    """Older audit documents have no revision until the next save of that tool."""

    return value if isinstance(value, str) and re.fullmatch("[0-9a-f]{32}", value) else ""


class ToolAuditRepository:
    """Read and write the last audit of each tool, one small bounded document."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def load_all(self) -> dict[str, ToolAuditRecord]:
        """Every valid record; a malformed document or entry reads as none."""

        model = self._session.scalar(
            select(AppSettingModel).where(AppSettingModel.key == TOOL_AUDITS_KEY)
        )
        if model is None:
            return {}
        try:
            document = json.loads(model.value)
        except (TypeError, json.JSONDecodeError):
            return {}
        records: dict[str, ToolAuditRecord] = {}
        if not isinstance(document, dict):
            return records
        for key, raw in document.items():
            try:
                at = datetime.fromisoformat(raw["at"])
                found = raw["found"]
                summary = raw["summary"]
            except (KeyError, TypeError, ValueError):
                continue
            unread, unsolved = raw.get("unread", 0), raw.get("unsolved", 0)
            never = raw.get("never", 0)
            if (
                _is_short_identifier(key)
                and all(map(_is_count, (found, unread, unsolved, never)))
                and isinstance(summary, str)
            ):
                aware = at if at.tzinfo is not None else at.replace(tzinfo=UTC)
                records[key] = ToolAuditRecord(
                    aware,
                    found,
                    summary[:_MAX_SUMMARY],
                    audit_revision(raw.get("revision")),
                    unread,
                    unsolved,
                    never,
                    raw.get("whole") is True,
                    _moment(raw.get("holds")),
                )
        return records

    def save(self, tool: str, record: ToolAuditRecord) -> None:
        """Upsert one tool's record (the caller commits)."""

        if not _is_short_identifier(tool):
            raise ValueError("Tool keys are short alphanumeric identifiers.")
        if min(record.found, record.unread, record.unsolved, record.never) < 0:
            raise ValueError("A tool audit's findings cannot be negative.")
        records = self.load_all()
        if tool not in records and len(records) >= _MAX_TOOLS:
            raise ValueError(f"At most {_MAX_TOOLS} tool audits may be persisted.")
        records[tool] = record
        model = self._session.scalar(
            select(AppSettingModel).where(AppSettingModel.key == TOOL_AUDITS_KEY)
        )
        if model is None:
            model = AppSettingModel(key=TOOL_AUDITS_KEY)
            self._session.add(model)
        model.value = json.dumps(
            {
                key: {
                    "at": value.at.astimezone(UTC).isoformat(),
                    "found": value.found,
                    "summary": value.summary[:_MAX_SUMMARY],
                    "revision": uuid4().hex if key == tool else value.revision,
                    **({"unread": value.unread} if value.unread else {}),
                    **({"unsolved": value.unsolved} if value.unsolved else {}),
                    **({"never": value.never} if value.never else {}),
                    **({"whole": True} if value.whole else {}),
                    **({"holds": value.holds.astimezone(UTC).isoformat()} if value.holds else {}),
                }
                for key, value in records.items()
            },
            separators=(",", ":"),
            sort_keys=True,
        )
        model.updated_at = datetime.now(UTC)


def _moment(value: object) -> datetime | None:
    try:
        moment = datetime.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None
    if moment is None:
        return None
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def _is_count(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _is_short_identifier(value: object) -> bool:
    return (
        isinstance(value, str)
        and 1 <= len(value) <= 64
        and value.replace("-", "").replace("_", "").isalnum()
    )


ALBUMS_VIEW_KEY = "ui-albums-view-v1"
_ALBUMS_VIEW_CHOICES: dict[str, tuple[str, ...]] = {
    "view": ("tracks", "albums"),
    "layout": ("grid", "list"),
    "tile_size": ("small", "medium", "large"),
    "filter": (
        "needs_attention",
        "no_cover",
        "some_missing",
        "check_cover",
        "small_cover",
        "mixed_covers",
        "not_identified",
        "incomplete",
        "all",
    ),
    "sort": (
        "album_artist",
        "album",
        "year",
        "tracks",
        "genre",
        "cover_state",
        "missing_covers",
        "recently_added",
        "in_review",
    ),
    "one_track": ("show", "hide", "singles"),
}


@dataclass(frozen=True, slots=True)
class AlbumsViewState:
    """The Albums view's remembered choices (0.8.14, the Albums view): interface state, not
    settings. Grid, Needs attention, album artist A to Z by default."""

    view: str = "tracks"
    layout: str = "grid"
    tile_size: str = "medium"
    filter: str = "needs_attention"
    sort: str = "album_artist"
    descending: bool = False
    one_track: str = "show"
    details: bool = False
    # The once-only offer to read the cover facts was dismissed.
    facts_offer_dismissed: bool = False

    def __post_init__(self) -> None:
        for name, choices in _ALBUMS_VIEW_CHOICES.items():
            if getattr(self, name) not in choices:
                raise ValueError(f"The Albums view's {name} is not one of its choices.")
        for name in ("descending", "details", "facts_offer_dismissed"):
            if not isinstance(getattr(self, name), bool):
                raise ValueError(f"The Albums view's {name} must be true or false.")


class AlbumsViewStateRepository:
    """Read and write the Albums view's remembered choices (one small document)."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def load(self, *, include_sort: bool = True) -> AlbumsViewState:
        """The remembered choices; a missing or malformed document (or field) reads as default."""

        model = self._session.scalar(
            select(AppSettingModel).where(AppSettingModel.key == ALBUMS_VIEW_KEY)
        )
        if model is None:
            return AlbumsViewState()
        try:
            document = json.loads(model.value)
        except (TypeError, json.JSONDecodeError):
            return AlbumsViewState()
        if not isinstance(document, dict):
            return AlbumsViewState()
        default = AlbumsViewState()
        values: dict[str, object] = {}
        for name in AlbumsViewState.__dataclass_fields__:
            if not include_sort and name in {"sort", "descending"}:
                continue
            value = document.get(name, getattr(default, name))
            choices = _ALBUMS_VIEW_CHOICES.get(name)
            valid = value in choices if choices is not None else isinstance(value, bool)
            values[name] = value if valid else getattr(default, name)
        return AlbumsViewState(**values)  # type: ignore[arg-type]

    def save(self, state: AlbumsViewState, *, include_sort: bool = True) -> None:
        """Upsert the choices (the caller commits)."""

        model = self._session.scalar(
            select(AppSettingModel).where(AppSettingModel.key == ALBUMS_VIEW_KEY)
        )
        if model is None:
            model = AppSettingModel(key=ALBUMS_VIEW_KEY)
            self._session.add(model)
        values = {name: getattr(state, name) for name in AlbumsViewState.__dataclass_fields__}
        if not include_sort:
            try:
                legacy = json.loads(model.value)
            except (TypeError, json.JSONDecodeError):
                legacy = None
            for name in ("sort", "descending"):
                values.pop(name)
                if isinstance(legacy, dict) and name in legacy:
                    values[name] = legacy[name]
        model.value = json.dumps(values, separators=(",", ":"), sort_keys=True)
        model.updated_at = datetime.now(UTC)


REVIEW_SPLIT_KEY = "ui-review-split-v1"
# A remembered share outside these bounds reads as unset: the queue or the proposal would vanish.
REVIEW_SPLIT_MIN_SHARE: Final = 0.05
REVIEW_SPLIT_MAX_SHARE: Final = 0.95


def valid_review_split_share(value: object) -> float | None:
    """The share as a float when it is a number within the bounds, else None (unset)."""

    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    share = float(value)
    return share if REVIEW_SPLIT_MIN_SHARE <= share <= REVIEW_SPLIT_MAX_SHARE else None


DUPLICATES_VIEW_KEY = "ui-duplicates-view-v1"


@dataclass(frozen=True, slots=True)
class DuplicatesViewState:
    """Remembered sizes and visible columns for the Duplicates page."""

    horizontal: tuple[int, ...] = ()
    vertical: tuple[int, ...] = ()
    hidden_columns: frozenset[int] | None = None
    # 0.9.10: every step of the comparison shows under "Why this copy is kept".
    steps_open: bool = False


def decode_duplicates_view(document: object, *, column_count: int) -> DuplicatesViewState:
    if not isinstance(document, dict):
        return DuplicatesViewState()
    hidden = document.get("hidden_columns")
    return DuplicatesViewState(
        horizontal=_divider_sizes(document.get("horizontal"), 3),
        vertical=_divider_sizes(document.get("vertical"), 2),
        hidden_columns=(
            frozenset(
                column for column in hidden if type(column) is int and 0 < column < column_count
            )
            if isinstance(hidden, list)
            else None
        ),
        steps_open=document.get("steps_open") is True,
    )


def _divider_sizes(value: object, count: int) -> tuple[int, ...]:
    if (
        isinstance(value, list)
        and len(value) == count
        and all(type(size) is int and 0 < size <= 100_000 for size in value)
    ):
        return tuple(value)
    return ()


def encode_duplicates_view(state: DuplicatesViewState) -> dict[str, object]:
    return {
        "horizontal": list(state.horizontal),
        "vertical": list(state.vertical),
        "hidden_columns": sorted(state.hidden_columns)
        if state.hidden_columns is not None
        else None,
        "steps_open": state.steps_open,
    }


class DuplicatesViewStateRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def load(self, *, column_count: int) -> DuplicatesViewState:
        model = self._session.get(AppSettingModel, DUPLICATES_VIEW_KEY)
        if model is None:
            return DuplicatesViewState()
        return decode_duplicates_view(parse_layout_document(model.value), column_count=column_count)

    def save(self, state: DuplicatesViewState) -> None:
        document = encode_duplicates_view(state)
        now = datetime.now(UTC)
        statement = insert(AppSettingModel).values(
            key=DUPLICATES_VIEW_KEY,
            value=json.dumps(document, separators=(",", ":")),
            updated_at=now,
        )
        self._session.execute(
            statement.on_conflict_do_update(
                index_elements=[AppSettingModel.key],
                set_={"value": statement.excluded.value, "updated_at": now},
            )
        )


@dataclass(frozen=True, slots=True)
class ReviewSplitState:
    """Review's divider between the queue and the proposal (0.8.14): the queue's share of their
    width after the user dragged it. None (never dragged) is the default, three quarters.

    Nothing was remembered before 0.8.14, so every earlier window starts at the default; there is
    no older saved position to read as unset. 0.8.26 adds ``ribbon_folded``: the user folded the
    pipeline ribbon away (a document without it reads as shown, the default).
    """

    queue_share: float | None = None
    ribbon_folded: bool = False

    def __post_init__(self) -> None:
        if self.queue_share is not None and valid_review_split_share(self.queue_share) is None:
            raise ValueError("Review's queue share must be a number between 0.05 and 0.95.")


class ReviewSplitStateRepository:
    """Read and write Review's remembered divider position and folded ribbon (one small
    document)."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def load(self) -> ReviewSplitState:
        """The remembered position; a missing or malformed document reads as never dragged."""

        model = self._session.scalar(
            select(AppSettingModel).where(AppSettingModel.key == REVIEW_SPLIT_KEY)
        )
        if model is None:
            return ReviewSplitState()
        try:
            document = json.loads(model.value)
        except (TypeError, json.JSONDecodeError):
            return ReviewSplitState()
        if not isinstance(document, dict):
            return ReviewSplitState()
        folded = document.get("ribbon_folded")
        return ReviewSplitState(
            queue_share=valid_review_split_share(document.get("queue_share")),
            ribbon_folded=folded if isinstance(folded, bool) else False,
        )

    def save(self, state: ReviewSplitState) -> None:
        """Upsert the position (the caller commits)."""

        model = self._session.scalar(
            select(AppSettingModel).where(AppSettingModel.key == REVIEW_SPLIT_KEY)
        )
        if model is None:
            model = AppSettingModel(key=REVIEW_SPLIT_KEY)
            self._session.add(model)
        model.value = json.dumps(
            {"queue_share": state.queue_share, "ribbon_folded": state.ribbon_folded},
            separators=(",", ":"),
        )
        model.updated_at = datetime.now(UTC)


REVIEW_WHY_KEY = "ui-review-why-v1"
# The Why area's sections that fold (0.8.25, part W): "How it was decided" opens by default (the
# owner), "Evidence used" and "Rules checked" are folded.
REVIEW_WHY_SECTIONS: Final = ("steps", "evidence", "rules")
REVIEW_WHY_SECTION_DEFAULTS: Final = {"steps": True, "evidence": False, "rules": False}
# A remembered grip share outside these bounds reads as unset. 0.8.65: Why this proposal is in
# the top card and has no grip; a share saved by an earlier version is read and kept, unused.
REVIEW_WHY_MIN_SHARE: Final = 0.1
REVIEW_WHY_MAX_SHARE: Final = 0.9


def valid_review_why_share(value: object) -> float | None:
    """The Why area's share as a float when it is a number within the bounds, else None."""

    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    share = float(value)
    return share if REVIEW_WHY_MIN_SHARE <= share <= REVIEW_WHY_MAX_SHARE else None


@dataclass(frozen=True, slots=True)
class ReviewWhyState:
    """Review's Why fold, its open sections, and the expanded pane's saved height share."""

    steps_open: bool = True
    evidence_open: bool = False
    rules_open: bool = False
    share: float | None = None
    expanded: bool = False

    def __post_init__(self) -> None:
        if self.share is not None and valid_review_why_share(self.share) is None:
            raise ValueError("The Why area's share must be a number between 0.1 and 0.9.")

    @property
    def open_sections(self) -> dict[str, bool]:
        return {
            "steps": self.steps_open,
            "evidence": self.evidence_open,
            "rules": self.rules_open,
        }


class ReviewWhyStateRepository:
    """Read and write the Why area's remembered sections and fold (one small document; the grip
    share of 0.8.25 to 0.8.64 is kept but no longer used)."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def load(self) -> ReviewWhyState:
        """The remembered state; a missing or malformed document reads as the defaults."""

        model = self._session.scalar(
            select(AppSettingModel).where(AppSettingModel.key == REVIEW_WHY_KEY)
        )
        if model is None:
            return ReviewWhyState()
        try:
            document = json.loads(model.value)
        except (TypeError, json.JSONDecodeError):
            return ReviewWhyState()
        if not isinstance(document, dict):
            return ReviewWhyState()
        sections = document.get("sections")
        sections = sections if isinstance(sections, dict) else {}

        def opened(key: str) -> bool:
            value = sections.get(key)
            return value if isinstance(value, bool) else REVIEW_WHY_SECTION_DEFAULTS[key]

        return ReviewWhyState(
            steps_open=opened("steps"),
            evidence_open=opened("evidence"),
            rules_open=opened("rules"),
            share=valid_review_why_share(document.get("share")),
            expanded=document.get("expanded") is True,
        )

    def save(self, state: ReviewWhyState) -> None:
        """Upsert the state (the caller commits)."""

        model = self._session.scalar(
            select(AppSettingModel).where(AppSettingModel.key == REVIEW_WHY_KEY)
        )
        if model is None:
            model = AppSettingModel(key=REVIEW_WHY_KEY)
            self._session.add(model)
        model.value = json.dumps(
            {"sections": state.open_sections, "share": state.share, "expanded": state.expanded},
            separators=(",", ":"),
            sort_keys=True,
        )
        model.updated_at = datetime.now(UTC)

    def save_expanded(self, expanded: bool) -> None:
        """Remember the fold with one upsert, preserving the sections and the divider."""

        now = datetime.now(UTC)
        current = AppSettingModel.value
        valid = case((func.json_valid(current), current), else_="{}")
        query = insert(AppSettingModel).values(
            key=REVIEW_WHY_KEY, value=json.dumps({"expanded": expanded}), updated_at=now
        )
        self._session.execute(
            query.on_conflict_do_update(
                index_elements=[AppSettingModel.key],
                set_={
                    "value": func.json_patch(valid, query.excluded.value),
                    "updated_at": now,
                },
            )
        )


REVIEW_KEYS_HINT_KEY = "ui-review-keys-hint-v1"


class ReviewKeysHintRepository:
    """0.8.65: whether Review's one-time hint "Press ? for keyboard shortcuts" was shown (the
    first time Review opens after the update that took the activity strip's line of keys away)."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def _model(self) -> AppSettingModel | None:
        return self._session.scalar(
            select(AppSettingModel).where(AppSettingModel.key == REVIEW_KEYS_HINT_KEY)
        )

    def seen(self) -> bool:
        """Whether the hint was shown; a missing or malformed document reads as not yet."""

        model = self._model()
        if model is None:
            return False
        try:
            document = json.loads(model.value)
        except (TypeError, json.JSONDecodeError):
            return False
        return isinstance(document, dict) and document.get("seen") is True

    def mark_seen(self) -> None:
        """Remember that the hint was shown (the caller commits)."""

        model = self._model()
        if model is None:
            model = AppSettingModel(key=REVIEW_KEYS_HINT_KEY)
            self._session.add(model)
        model.value = json.dumps({"seen": True}, separators=(",", ":"))
        model.updated_at = datetime.now(UTC)


REVIEW_COLUMNS_KEY = "ui-review-columns-v1"


class ReviewColumnsStateRepository:
    """Review's list columns the user hid or showed with the Columns menu (0.8.58, option D):
    the hidden columns' model indices (``ui-review-columns-v1``). None until the user chooses,
    when the list hides its default ones (Evidence, State, File, Provider)."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def load(self, *, column_count: int) -> frozenset[int] | None:
        """The hidden columns; None when never chosen, malformed, or saved for another number
        of columns."""

        model = self._session.scalar(
            select(AppSettingModel).where(AppSettingModel.key == REVIEW_COLUMNS_KEY)
        )
        if model is None:
            return None
        try:
            document = json.loads(model.value)
        except (TypeError, json.JSONDecodeError):
            return None
        if not isinstance(document, dict) or document.get("columns") != column_count:
            return None
        hidden = document.get("hidden")
        if not isinstance(hidden, list) or not all(
            isinstance(column, int) and not isinstance(column, bool) and 0 <= column < column_count
            for column in hidden
        ):
            return None
        return frozenset(hidden)

    def save(self, hidden: frozenset[int], *, column_count: int) -> None:
        """Upsert the hidden columns (the caller commits)."""

        model = self._session.scalar(
            select(AppSettingModel).where(AppSettingModel.key == REVIEW_COLUMNS_KEY)
        )
        if model is None:
            model = AppSettingModel(key=REVIEW_COLUMNS_KEY)
            self._session.add(model)
        model.value = json.dumps(
            {"columns": column_count, "hidden": sorted(hidden)}, separators=(",", ":")
        )
        model.updated_at = datetime.now(UTC)


REVIEW_RAIL_KEY = "ui-review-rail-v1"


class ReviewRailStateRepository:
    """Review's list on the left (0.9.11): the keys of its folded groups, the entries it showed
    with the characters of their highest number, and its tick Show all filters
    (``ui-review-rail-v1``)."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def load(self) -> tuple[frozenset[str], dict[str, int], bool]:
        """What was folded, shown and ticked; a missing or malformed document reads as nothing."""

        value = self._session.scalar(
            select(AppSettingModel.value).where(AppSettingModel.key == REVIEW_RAIL_KEY)
        )
        try:
            document = json.loads(value or "{}")
        except (ValueError, RecursionError):
            document = None
        document = document if isinstance(document, dict) else {}
        folded, shown = document.get("folded"), document.get("shown")
        return (
            frozenset(key for key in folded if isinstance(key, str))
            if isinstance(folded, list)
            else frozenset(),
            {key: room for key, room in shown.items() if type(room) is int and 0 <= room <= 15}
            if isinstance(shown, dict)
            else {},
            document.get("all") is True,
        )

    def save(self, folded: frozenset[str], shown: dict[str, int], everything: bool) -> None:
        """Upsert all three (the caller commits)."""

        document = {"folded": sorted(folded), "shown": shown, "all": everything}
        values = {
            "value": json.dumps(document, separators=(",", ":")),
            "updated_at": datetime.now(UTC),
        }
        statement = insert(AppSettingModel).values(key=REVIEW_RAIL_KEY, **values)
        self._session.execute(statement.on_conflict_do_update(index_elements=["key"], set_=values))


SETTINGS_PINS_KEY = "ui-settings-pins-v1"


class SettingsPinsRepository:
    """Store only the keys of settings with a visible editor, never their values."""

    def __init__(self, session: Session, allowed: frozenset[str]) -> None:
        self._session = session
        self._allowed = allowed

    def load(self) -> tuple[str, ...]:
        value = self._session.scalar(
            select(AppSettingModel.value).where(AppSettingModel.key == SETTINGS_PINS_KEY)
        )
        if not value or len(value) > 128_000:
            return ()
        try:
            keys = json.loads(value)
        except (ValueError, RecursionError):
            return ()
        if not isinstance(keys, list):
            return ()
        return tuple(dict.fromkeys(k for k in keys if isinstance(k, str) and k in self._allowed))

    def save(self, keys: tuple[str, ...]) -> None:
        if not self._allowed.issuperset(keys) or len(set(keys)) != len(keys):
            raise ValueError("Invalid pinned settings")
        values = {"value": json.dumps(keys), "updated_at": datetime.now(UTC)}
        statement = insert(AppSettingModel).values(key=SETTINGS_PINS_KEY, **values)
        self._session.execute(statement.on_conflict_do_update(index_elements=["key"], set_=values))


SETTINGS_COLUMNS_KEY = "ui-settings-columns-v1"
# A remembered share outside these bounds reads as unset (the default, which fits the widest
# description): the names or the controls would be squeezed out (ui/settings_columns.py keeps the
# same bounds).
SETTINGS_COLUMNS_MIN_SHARE: Final = 0.2
SETTINGS_COLUMNS_MAX_SHARE: Final = 0.8


def valid_settings_columns_share(value: object) -> float | None:
    """The names column's share as a float when it is a number within the bounds, else None."""

    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    share = float(value)
    return share if SETTINGS_COLUMNS_MIN_SHARE <= share <= SETTINGS_COLUMNS_MAX_SHARE else None


@dataclass(frozen=True, slots=True)
class SettingsColumnsState:
    """Settings' divider between the names and descriptions and the controls (0.8.58): the
    names column's share of the width after the user dragged it. None (never dragged, or Reset
    column widths) is the default: since 0.8.59 each group's names column fits its widest name or
    description line."""

    description_share: float | None = None

    def __post_init__(self) -> None:
        if (
            self.description_share is not None
            and valid_settings_columns_share(self.description_share) is None
        ):
            raise ValueError("The Settings names column's share must be between 0.2 and 0.8.")


class SettingsColumnsStateRepository:
    """Read and write Settings' remembered column divider (one small document)."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def load(self) -> SettingsColumnsState:
        """The remembered position; a missing or malformed document reads as the default."""

        model = self._session.scalar(
            select(AppSettingModel).where(AppSettingModel.key == SETTINGS_COLUMNS_KEY)
        )
        if model is None:
            return SettingsColumnsState()
        try:
            document = json.loads(model.value)
        except (TypeError, json.JSONDecodeError):
            return SettingsColumnsState()
        if not isinstance(document, dict):
            return SettingsColumnsState()
        return SettingsColumnsState(
            description_share=valid_settings_columns_share(document.get("description_share"))
        )

    def save(self, state: SettingsColumnsState) -> None:
        """Upsert the position (the caller commits)."""

        model = self._session.scalar(
            select(AppSettingModel).where(AppSettingModel.key == SETTINGS_COLUMNS_KEY)
        )
        if model is None:
            model = AppSettingModel(key=SETTINGS_COLUMNS_KEY)
            self._session.add(model)
        model.value = json.dumps(
            {"description_share": state.description_share}, separators=(",", ":")
        )
        model.updated_at = datetime.now(UTC)


ACTIVITY_JOURNAL_KEY = "ui-activity-journal-v1"


@dataclass(frozen=True, slots=True)
class ActivityJournalState:
    """Activity's "Always show the journal" (0.8.59): an opened row shows its verified journal
    steps at once instead of behind its Journal fold. Off (the fold stays closed) by default."""

    always_show: bool = False


class ActivityJournalStateRepository:
    """Read and write Activity's sticky journal choice (one small document)."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def load(self) -> ActivityJournalState:
        """The remembered choice; a missing or malformed document reads as off."""

        model = self._session.scalar(
            select(AppSettingModel).where(AppSettingModel.key == ACTIVITY_JOURNAL_KEY)
        )
        if model is None:
            return ActivityJournalState()
        try:
            document = json.loads(model.value)
        except (TypeError, json.JSONDecodeError):
            return ActivityJournalState()
        if not isinstance(document, dict) or not isinstance(document.get("always_show"), bool):
            return ActivityJournalState()
        return ActivityJournalState(always_show=document["always_show"])

    def save(self, state: ActivityJournalState) -> None:
        """Upsert the choice (the caller commits)."""

        model = self._session.scalar(
            select(AppSettingModel).where(AppSettingModel.key == ACTIVITY_JOURNAL_KEY)
        )
        if model is None:
            model = AppSettingModel(key=ACTIVITY_JOURNAL_KEY)
            self._session.add(model)
        model.value = json.dumps({"always_show": bool(state.always_show)}, separators=(",", ":"))
        model.updated_at = datetime.now(UTC)


HELP_PANEL_KEY = "ui-help-panel-v1"
# Help's width in pixels (0.8.59): a remembered width outside these bounds reads as unset (the
# default 400); ui/help_panel.py keeps the same bounds for its drag edge.
HELP_PANEL_MIN_WIDTH: Final = 360
HELP_PANEL_MAX_WIDTH: Final = 560


def valid_help_panel_width(value: object) -> int | None:
    """The width as an int when it is a whole number within the bounds, else None."""

    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if HELP_PANEL_MIN_WIDTH <= value <= HELP_PANEL_MAX_WIDTH else None


@dataclass(frozen=True, slots=True)
class HelpPanelState:
    """Help's width after the user dragged its edge (0.8.59). None (never dragged) is the
    default width."""

    width: int | None = None

    def __post_init__(self) -> None:
        if self.width is not None and valid_help_panel_width(self.width) is None:
            raise ValueError("Help's width must be a whole number from 360 to 560 pixels.")


class HelpPanelStateRepository:
    """Read and write Help's remembered width (one small document)."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def load(self) -> HelpPanelState:
        """The remembered width; a missing or malformed document reads as the default."""

        model = self._session.scalar(
            select(AppSettingModel).where(AppSettingModel.key == HELP_PANEL_KEY)
        )
        if model is None:
            return HelpPanelState()
        try:
            document = json.loads(model.value)
        except (TypeError, json.JSONDecodeError):
            return HelpPanelState()
        if not isinstance(document, dict):
            return HelpPanelState()
        return HelpPanelState(width=valid_help_panel_width(document.get("width")))

    def save(self, state: HelpPanelState) -> None:
        """Upsert the width (the caller commits)."""

        model = self._session.scalar(
            select(AppSettingModel).where(AppSettingModel.key == HELP_PANEL_KEY)
        )
        if model is None:
            model = AppSettingModel(key=HELP_PANEL_KEY)
            self._session.add(model)
        model.value = json.dumps({"width": state.width}, separators=(",", ":"))
        model.updated_at = datetime.now(UTC)


HOME_INTERFACE_KEY = "ui-home-v1"
# The paused runs Dismiss hid from Home that the document keeps (the newest; older ones have
# long left Home's window for interrupted runs), and what a run id may look like.
MAX_DISMISSED_RUNS: Final = 200
_RUN_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


@dataclass(frozen=True, slots=True)
class HomeInterfaceState:
    """Home's remembered choices (0.8.59): whether Library quality's healthy checks are
    unfolded into rows (Show N), and the paused runs Dismiss hid
    from Running and next (oldest first)."""

    quality_details_open: bool = False
    dismissed_runs: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if any(not _RUN_ID.match(run_id) for run_id in self.dismissed_runs):
            raise ValueError("A dismissed run must be a run id.")


def kept_dismissed_runs(run_ids: tuple[str, ...]) -> tuple[str, ...]:
    """The valid run ids, each once, the newest ``MAX_DISMISSED_RUNS``."""

    valid = tuple(
        dict.fromkeys(item for item in run_ids if isinstance(item, str) and _RUN_ID.match(item))
    )
    return valid[-MAX_DISMISSED_RUNS:]


class HomeInterfaceStateRepository:
    """Read and write Home's remembered choices (one small document)."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def load(self) -> HomeInterfaceState:
        """The remembered choices; a missing or malformed document (or field) reads as the
        default."""

        model = self._session.scalar(
            select(AppSettingModel).where(AppSettingModel.key == HOME_INTERFACE_KEY)
        )
        if model is None:
            return HomeInterfaceState()
        try:
            document = json.loads(model.value)
        except (TypeError, json.JSONDecodeError):
            return HomeInterfaceState()
        if not isinstance(document, dict):
            return HomeInterfaceState()
        details = document.get("quality_details_open")
        runs = document.get("dismissed_runs")
        return HomeInterfaceState(
            quality_details_open=details is True,
            dismissed_runs=kept_dismissed_runs(tuple(runs)) if isinstance(runs, list) else (),
        )

    def save(self, state: HomeInterfaceState) -> None:
        """Upsert the choices (the caller commits)."""

        model = self._session.scalar(
            select(AppSettingModel).where(AppSettingModel.key == HOME_INTERFACE_KEY)
        )
        if model is None:
            model = AppSettingModel(key=HOME_INTERFACE_KEY)
            self._session.add(model)
        model.value = json.dumps(
            {
                "quality_details_open": bool(state.quality_details_open),
                "dismissed_runs": list(kept_dismissed_runs(state.dismissed_runs)),
            },
            separators=(",", ":"),
        )
        model.updated_at = datetime.now(UTC)


MOOD_VIEW_KEY = "ui-mood-view-v1"


@dataclass(frozen=True, slots=True)
class MoodViewState:
    """How the person last looked at the Mood tool (0.9.10): the list or the map, and the map as a
    picture or as its table."""

    view: Literal["list", "map"] = "list"
    as_table: bool = False


class MoodViewRepository:
    """Read and write the remembered view of the Mood tool (one small document)."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def _row(self) -> AppSettingModel | None:
        return self._session.scalar(
            select(AppSettingModel).where(AppSettingModel.key == MOOD_VIEW_KEY)
        )

    def load(self) -> MoodViewState:
        """The remembered view; a missing or malformed document reads as the list."""

        model = self._row()
        try:
            document = json.loads(model.value) if model is not None else None
        except (TypeError, json.JSONDecodeError):
            document = None
        if not isinstance(document, dict):
            return MoodViewState()
        return MoodViewState(
            view="map" if document.get("view") == "map" else "list",
            as_table=document.get("as_table") is True,
        )

    def save(self, state: MoodViewState) -> None:
        """Upsert the view (the caller commits)."""

        model = self._row()
        if model is None:
            model = AppSettingModel(key=MOOD_VIEW_KEY)
            self._session.add(model)
        model.value = json.dumps(
            {"view": state.view, "as_table": state.as_table}, separators=(",", ":")
        )
        model.updated_at = datetime.now(UTC)


TOOLS_VIEW_KEY: Final = "ui-tools-view-v1"


@dataclass(frozen=True, slots=True)
class ToolsView:
    """The findings card and folded groups. Never store findings or search terms here."""

    open: bool = False
    folded: tuple[str, ...] = ()


def _folded(keys: Sequence[object]) -> tuple[str, ...]:
    return tuple(
        dict.fromkeys(key for key in keys if isinstance(key, str) and _is_short_identifier(key))
    )[:_MAX_TOOLS]


class ToolsViewRepository:
    """One preference document. The caller owns write access and the transaction."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def load(self) -> ToolsView:
        model = self._session.get(AppSettingModel, TOOLS_VIEW_KEY)
        if model is None:
            return ToolsView()
        try:
            document = json.loads(model.value)
        except (TypeError, ValueError, RecursionError):
            return ToolsView()
        if not isinstance(document, dict):
            return ToolsView()
        keys = document.get("folded")
        return ToolsView(
            document.get("open") is True, _folded(keys) if isinstance(keys, list) else ()
        )

    def save(self, view: ToolsView) -> None:
        model = self._session.get(AppSettingModel, TOOLS_VIEW_KEY)
        if model is None:
            model = AppSettingModel(key=TOOLS_VIEW_KEY)
            self._session.add(model)
        model.value = json.dumps(
            {"open": view.open, "folded": _folded(view.folded)}, separators=(",", ":")
        )
        model.updated_at = datetime.now(UTC)


RECENT_TOOLS_KEY = "ui-tools-recent-v1"
MAX_RECENT_TOOLS: Final = 8


def kept_recent_tools(keys: tuple[str, ...]) -> tuple[str, ...]:
    """The valid tool keys, each once, the newest ``MAX_RECENT_TOOLS`` (newest first)."""

    return tuple(dict.fromkeys(key for key in keys if _is_short_identifier(key)))[:MAX_RECENT_TOOLS]


class RecentToolsRepository:
    """Read and write the tools opened last, newest first (0.9.9: Tools > Recently used)."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def load(self) -> tuple[str, ...]:
        """The remembered keys; a missing or malformed document reads as none."""

        model = self._session.scalar(
            select(AppSettingModel).where(AppSettingModel.key == RECENT_TOOLS_KEY)
        )
        if model is None:
            return ()
        try:
            document = json.loads(model.value)
        except (TypeError, json.JSONDecodeError):
            return ()
        keys = document.get("tools") if isinstance(document, dict) else None
        return kept_recent_tools(tuple(keys)) if isinstance(keys, list) else ()

    def save(self, keys: tuple[str, ...]) -> None:
        """Upsert the keys (the caller commits)."""

        model = self._session.scalar(
            select(AppSettingModel).where(AppSettingModel.key == RECENT_TOOLS_KEY)
        )
        if model is None:
            model = AppSettingModel(key=RECENT_TOOLS_KEY)
            self._session.add(model)
        model.value = json.dumps({"tools": list(kept_recent_tools(keys))}, separators=(",", ":"))
        model.updated_at = datetime.now(UTC)
