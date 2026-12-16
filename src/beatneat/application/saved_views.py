"""Read and export an ordered projection without modifying the library or Plex."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import os
import stat
from codecs import BOM_UTF8
from collections.abc import Callable, Generator, Iterator, Mapping, Sequence
from contextlib import suppress
from dataclasses import asdict, dataclass, replace
from functools import cached_property
from itertools import batched, islice, repeat
from pathlib import Path
from time import monotonic
from typing import Any, Final, TextIO, cast
from uuid import uuid4

from mutagen import MutagenError
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.engine import RowMapping
from sqlalchemy.orm import Session
from sqlalchemy.sql import Select

from beatneat.application.album_completeness import (
    INCOMPLETE_FILTER,
    AlbumCompleteness,
    read_album_completeness,
)
from beatneat.application.album_index import (
    ALBUM_CACHE,
    FACT_FILTERS,
    AlbumRules,
    album_document,
    library_scope,
    read_album_facts,
    read_album_index,
)
from beatneat.application.gui_yield import pause_for_gui
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    _assert_no_reparse_components,
)
from beatneat.application.parallel_work import ordered_map
from beatneat.application.saved_view_csv_stage import SavedViewCsvStage, require_link_publication
from beatneat.audio.id3_writer import ID3WriteError
from beatneat.audio.tag_editor import read_editable_tags
from beatneat.db.custom_tag_values import (
    TOO_LONG_CUSTOM_TAG,
    decode_custom_tag_document,
    saved_view_custom_generation,
)
from beatneat.db.data_generations import read_generations
from beatneat.db.engine import SessionFactory
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import RootRepository
from beatneat.db.saved_view_repository import (
    MEASURED_FLAGS,
    RETAINED_FLAGS,
    SavedViewRepository,
    StoredView,
    track_projection,
)
from beatneat.domain.library import InventoryFilter
from beatneat.domain.path_limits import bounded_operation_name
from beatneat.domain.saved_views import (
    NATIVE_TAG_COLUMNS,
    PLEX_COLUMNS,
    AlbumViewLayout,
    ReviewViewLayout,
    SavedViewInput,
    TrackViewLayout,
    ViewCell,
    ViewColumn,
    ViewLayout,
    ViewSource,
    available_columns,
)
from beatneat.domain.tag_editor import custom_tag_name

type ViewRow = tuple[ViewCell, ...]
type PlexFactReader = Callable[
    [tuple[SavedViewTrackIdentity, ...]], Mapping[int, SavedViewPlexFact]
]

MAXIMUM_PAGE: Final = 500
_BLOCK: Final = 200
_NATIVE_BLOCK: Final = 32
_MAX_CELL_CHARS: Final = 20_000
_EDITION_COLUMNS: Final = frozenset({"edition_status", "missing_tracks"})
_STATE_COLUMNS: Final = frozenset({"identification_state", "review_state", "confidence_score"})
_STATE_FILTERS: Final = frozenset(
    {"identified", "ready_to_identify", "review_required", "unresolved", "failures"}
)
_COVER_COLUMNS: Final = frozenset({"cover_state", "why"})
_COVER_SORTS: Final = frozenset({"cover_state", "missing_covers"})
_VERIFY_SECONDS: Final = 2.0
PLEX_COLUMNS_MESSAGE: Final = (
    "Plex facts, including ratings, plays and playlists, will appear in a later version."
)


@dataclass(frozen=True, slots=True)
class ViewPage:
    columns: tuple[ViewColumn, ...]
    rows: tuple[ViewRow, ...]
    total: int
    offset: int
    message: str = ""
    unindexed_custom_tags: int = 0
    # 0.8.64: for each row, the columns (BPM, Musical key) whose value was measured from the
    # audio because the file has no such tag; empty when no row has one.
    measured: tuple[tuple[str, ...], ...] = ()
    retained: tuple[tuple[str, ...], ...] = ()


class _FrozenViewPlan(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    keys: tuple[int | str, ...]
    pages: tuple[str, ...]
    page_size: int = Field(ge=1, le=MAXIMUM_PAGE)

    def verify_page(self, offset: int, proof: str) -> None:
        position = offset // self.page_size
        if offset % self.page_size or position >= len(self.pages) or self.pages[position] != proof:
            raise _ExportChanged("the values selected for the CSV changed")


class _ExportPaused(Exception):
    """Pause or Stop was requested before the next safe export boundary."""


class _ExportChanged(ValueError):
    """The already-staged prefix must be retained for a changed source."""


@dataclass(frozen=True, slots=True)
class SavedViewTrackIdentity:
    inventory_id: int
    normalized_path: str
    size_bytes: int
    modified_time_ns: int


@dataclass(frozen=True, slots=True)
class SavedViewPlexFact:
    identity: SavedViewTrackIdentity
    track_key: str
    album_key: str | None = None
    rating: float | None = None
    plays: int | None = None
    playlist_count: int | None = None


_PLEX_FIELD: Final = {
    "plex_track_key": "track_key",
    "plex_album_key": "album_key",
    "plex_rating": "rating",
    "plex_plays": "plays",
    "plex_playlist_count": "playlist_count",
}


def _number_or_text(value: object) -> ViewCell:
    if isinstance(value, str):
        return value.replace("\x00", "")[:_MAX_CELL_CHARS]
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, (int, bool)):
        return value
    return None


def _joined(value: object) -> ViewCell:
    if isinstance(value, (list, tuple)):
        return _number_or_text(" · ".join(str(item) for item in value)) if value else None
    if isinstance(value, str) and value.startswith("["):
        try:
            unpacked = json.loads(value)
        except ValueError:
            return _number_or_text(value)
        if isinstance(unpacked, list) and all(isinstance(entry, str) for entry in unpacked):
            return _joined(unpacked)
    return _number_or_text(value)


def _native_tags(identity: tuple[str, int, int]) -> Mapping[str, tuple[str, ...]]:
    """Read only a regular, current source identified by this inventory row."""
    name, size, modified_time = identity
    path = Path(name)
    try:
        _assert_no_reparse_components(path)
        before = path.lstat()
        if (
            not stat.S_ISREG(before.st_mode)
            or before.st_size != size
            or before.st_mtime_ns != modified_time
        ):
            return {}
        tags = read_editable_tags(path)
        after = path.lstat()
        if (
            not os.path.samestat(before, after)
            or before.st_size != after.st_size
            or before.st_mtime_ns != after.st_mtime_ns
        ):
            return {}
    except (OSError, ValueError, MutagenError, MetadataMutationError, ID3WriteError):
        return {}
    return tags


def _write_cell(value: ViewCell) -> ViewCell:
    if isinstance(value, str) and (
        value.startswith(("\t", "\r", "\n")) or value.lstrip().startswith(("=", "+", "-", "@"))
    ):
        return "'" + value
    return value


def write_view_csv(handle: TextIO, page: ViewPage, *, header: bool = True) -> int:
    writer = csv.writer(handle)
    if header:
        writer.writerow(_write_cell(column.label) for column in page.columns)
    keys = tuple(column.key for column in page.columns)
    rows = (
        tuple(
            _write_cell(
                f"{value} (unconfirmed)"
                if key in retained and value is not None
                else measured_cell(value)
                if key in marked
                else value
            )
            for key, value in zip(keys, row, strict=True)
        )
        for row, marked, retained in zip(
            page.rows,
            page.measured or repeat((), len(page.rows)),
            page.retained or repeat((), len(page.rows)),
            strict=True,
        )
    )
    writer.writerows(rows)
    return len(page.rows)


def measured_cell(value: ViewCell) -> ViewCell:
    """0.8.64: a value measured from the audio, as the export and the preview show it."""

    return value if value is None else f"{value} (measured)"


def measured_columns(
    records: Sequence[RowMapping], columns: Sequence[str], *, retained: bool = False
) -> tuple[tuple[str, ...], ...]:
    """0.8.64: per row, the shown columns whose value was measured (empty when none was)."""

    names = RETAINED_FLAGS if retained else MEASURED_FLAGS
    flags = [(key, names[key]) for key in columns if key in names]
    if not flags:
        return ()
    marked = tuple(tuple(key for key, flag in flags if record.get(flag)) for record in records)
    return marked if any(marked) else ()


def _proof(*parts: object) -> str:
    payload = json.dumps(parts, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


class SavedViews:
    def __init__(
        self,
        sessions: SessionFactory,
        *,
        rules: AlbumRules | None = None,
        mirror_url: str | None = None,
        plex_facts: PlexFactReader | None = None,
        file_workers: Callable[[], int] = lambda: 1,
    ) -> None:
        self._sessions = sessions
        self._rules = rules or AlbumRules()
        self._mirror_url = mirror_url
        self._plex_facts = plex_facts
        self._file_workers = file_workers

    @cached_property
    def _native_read_processes(self) -> int:
        return self._file_workers()

    def listing(self, source: ViewSource) -> tuple[StoredView, ...]:
        with self._sessions() as session:
            return SavedViewRepository(session).listing(source)

    def columns(self, source: ViewSource) -> tuple[ViewColumn, ...]:
        return tuple(
            column
            for column in available_columns(source)
            if self._plex_facts is not None or column.key not in PLEX_COLUMNS
        )

    def columns_message(self, source: ViewSource) -> str:
        return PLEX_COLUMNS_MESSAGE if self._plex_facts is None and source != "review" else ""

    def save(
        self,
        view: SavedViewInput,
        *,
        view_id: str | None = None,
        expected_revision: str | None = None,
    ) -> StoredView:
        with self._sessions.begin() as session:
            return SavedViewRepository(session).save(
                view, view_id=view_id, expected_revision=expected_revision
            )

    def delete(self, view_id: str, expected_revision: str) -> bool:
        with self._sessions.begin() as session:
            return SavedViewRepository(session).delete(view_id, expected_revision)

    def _layout(
        self, view_id: str | None, layout: ViewLayout | None
    ) -> TrackViewLayout | AlbumViewLayout:
        if layout is None:
            if view_id is None:
                raise ValueError("Choose a saved view ID or provide a draft layout.")
            with self._sessions() as session:
                layout = SavedViewRepository(session).get(view_id).view.layout
        elif view_id is not None:
            raise ValueError("Choose a saved view ID or provide a draft layout.")
        if isinstance(layout, ReviewViewLayout):
            raise ValueError("Review filter presets are reopened in Review.")
        if self._plex_facts is None and PLEX_COLUMNS.intersection(layout.columns):
            available = tuple(key for key in layout.columns if key not in PLEX_COLUMNS)
            if not available:
                raise ValueError(PLEX_COLUMNS_MESSAGE)
            return layout.model_copy(update={"columns": available})
        return layout

    def read(
        self,
        *,
        view_id: str | None = None,
        layout: ViewLayout | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> ViewPage:
        if (
            isinstance(limit, bool)
            or not 1 <= limit <= MAXIMUM_PAGE
            or isinstance(offset, bool)
            or not 0 <= offset <= 2**63 - 1
        ):
            raise ValueError("Choose 1 to 500 rows and a non-negative page offset.")
        chosen = self._layout(view_id, layout)
        return next(self._pages(chosen, limit=limit, offset=offset))

    def export(
        self,
        *,
        target: Path,
        view_id: str | None = None,
        layout: ViewLayout | None = None,
        protected_dirs: Sequence[Path] = (),
        progress: Callable[[int, int], None] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
        checkpoint_root: Path | None = None,
        run_id: str | None = None,
        target_parent: tuple[int, int] | None = None,
    ) -> int:
        """Write a new stand-alone CSV through bounded chunks and no-replace publication."""
        chosen = self._layout(view_id, layout)
        destination = self._destination(target, protected_dirs)
        parent = destination.parent.stat()
        if target_parent is not None and target_parent != (parent.st_dev, parent.st_ino):
            raise ValueError("The CSV destination folder changed.")
        if (checkpoint_root is None) != (run_id is None):
            raise ValueError("The CSV export needs its run and checkpoint directory.")
        if run_id is not None and checkpoint_root is not None:
            return self._export_run(
                chosen,
                destination,
                protected_dirs,
                parent=parent,
                checkpoint_root=checkpoint_root,
                run_id=run_id,
                progress=progress,
                is_cancelled=is_cancelled,
            )
        if os.path.lexists(destination):
            raise ValueError("Choose a new CSV file for this saved view.")

        snapshot = self._export_snapshot(chosen)
        temporary = destination.with_name(
            bounded_operation_name(
                stem=destination.name,
                token=uuid4().hex,
                marker="tmp",
                parent=destination.parent,
            )
        )
        done = 0
        temporary_identity: os.stat_result | None = None
        try:
            with temporary.open("x", encoding="utf-8-sig", newline="") as handle:
                temporary_identity = os.fstat(handle.fileno())
                header = True
                for page in self._pages(chosen):
                    self._check_snapshot(chosen, snapshot)
                    if page.message:
                        raise ValueError(page.message)
                    done += write_view_csv(handle, page, header=header)
                    header = False
                    if progress is not None:
                        progress(done, page.total)
                handle.flush()
                os.fsync(handle.fileno())
            self._check_snapshot(chosen, snapshot)
            self._destination(destination, protected_dirs)
            _assert_no_reparse_components(temporary)
            if not os.path.samestat(parent, destination.parent.stat()) or not os.path.samestat(
                temporary_identity, temporary.lstat()
            ):
                raise ValueError("The CSV destination folder changed.")
            os.link(temporary, destination)
        except FileExistsError as exc:
            raise ValueError("The CSV destination became occupied.") from exc
        finally:
            with suppress(OSError, MetadataMutationError):
                _assert_no_reparse_components(temporary)
                if temporary_identity is not None and os.path.samestat(
                    temporary_identity, temporary.lstat()
                ):
                    temporary.unlink()
        return done

    def prepare_export(
        self,
        *,
        target: Path,
        view_id: str | None,
        layout: ViewLayout | None,
        protected_dirs: Sequence[Path],
    ) -> tuple[TrackViewLayout | AlbumViewLayout, Path, tuple[int, int]]:
        """Freeze the selected layout and destination before queuing the job."""
        chosen = self._layout(view_id, layout)
        destination = self._destination(target, protected_dirs)
        if os.path.lexists(destination):
            raise ValueError("Choose a new CSV file for this saved view.")
        parent = destination.parent.stat()
        require_link_publication(destination, parent)
        return chosen, destination, (parent.st_dev, parent.st_ino)

    def _destination(self, target: Path, protected_dirs: Sequence[Path]) -> Path:
        destination = target.expanduser().absolute()
        if destination.suffix.casefold() != ".csv":
            raise ValueError("Choose a new CSV file for this saved view.")
        if not destination.parent.is_dir():
            raise ValueError("The CSV destination folder is unavailable.")
        try:
            _assert_no_reparse_components(destination.parent)
        except MetadataMutationError as exc:
            raise ValueError("Choose a CSV folder without symbolic links.") from exc
        with self._sessions() as session:
            roots = tuple(root.path for root in RootRepository(session).list_roots())
        canonical = destination.parent.resolve(strict=True)
        for protected in (*roots, *protected_dirs):
            if canonical.is_relative_to(protected.resolve()):
                raise ValueError("Choose a CSV destination outside the library and app folders.")
        return canonical / destination.name

    def _export_snapshot(self, layout: TrackViewLayout | AlbumViewLayout) -> str:
        names = ["inventory"]
        selected = set(layout.columns)
        if isinstance(layout, TrackViewLayout):
            if (
                selected & _STATE_COLUMNS
                or layout.sort_key in _STATE_COLUMNS
                or layout.pipeline in _STATE_FILTERS
            ):
                names.append("identification")
        else:
            if (
                selected & _COVER_COLUMNS
                or layout.album_filter not in {"all", "not_identified", INCOMPLETE_FILTER}
                or layout.sort in _COVER_SORTS
            ):
                names.extend(("cover_journal", "cover_facts"))
            if (
                selected & (_EDITION_COLUMNS | {"tracks_in_review", "not_identified_tracks"})
                or layout.album_filter in {"not_identified", INCOMPLETE_FILTER}
                or layout.sort == "in_review"
            ):
                names.append("identification")
        generation = read_generations(self._sessions, names)
        if generation is None:
            raise ValueError("The Library revision could not be read for export.")
        with self._sessions() as session:
            roots = library_scope(session).scope_roots
            custom = (
                saved_view_custom_generation(session)
                if isinstance(layout, TrackViewLayout)
                and any(custom_tag_name(key) is not None for key in layout.columns)
                else None
            )
        return _proof(
            generation,
            sorted((str(root.path), root.recursive) for root in roots),
            asdict(self._rules) if isinstance(layout, AlbumViewLayout) else None,
            custom,
        )

    def _check_snapshot(self, layout: TrackViewLayout | AlbumViewLayout, snapshot: str) -> None:
        if self._export_snapshot(layout) != snapshot:
            raise ValueError("The library changed during export. Export the view again.")

    def _export_run(
        self,
        layout: TrackViewLayout | AlbumViewLayout,
        destination: Path,
        protected_dirs: Sequence[Path],
        *,
        parent: os.stat_result,
        checkpoint_root: Path,
        run_id: str,
        progress: Callable[[int, int], None] | None,
        is_cancelled: Callable[[], bool] | None,
    ) -> int:
        if os.path.lexists(destination) and not (checkpoint_root / run_id).is_dir():
            raise ValueError("Choose a new CSV file for this saved view.")
        binding = _proof(str(destination), parent.st_dev, parent.st_ino, layout.model_dump_json())
        snapshot = self._export_snapshot(layout)
        stage = SavedViewCsvStage(checkpoint_root, run_id, destination, binding, snapshot)
        if stage.published():
            stage.discard_data()
            return stage.checkpoint.done

        def verify_control() -> None:
            if is_cancelled is not None and is_cancelled():
                raise _ExportPaused

        def verify_snapshot() -> None:
            current = self._export_snapshot(layout)
            if current == stage.checkpoint.snapshot:
                return
            refreshed = self._freeze_plan(layout, plan.page_size, verify_control)
            if refreshed.keys != plan.keys:
                raise _ExportChanged("the matching rows or their sort order changed")
            if refreshed.pages != plan.pages:
                raise _ExportChanged("the values selected for the CSV changed")
            stage.acknowledge_snapshot(current)

        def verify_destination() -> None:
            verify_control()
            verify_snapshot()
            self._destination(destination, protected_dirs)
            if not os.path.samestat(parent, destination.parent.stat()):
                raise ValueError("The CSV destination folder changed.")

        pages: Generator[ViewPage, None, None] | None = None
        try:
            original = stage.read_plan()
            if original is None:
                if stage.checkpoint.done:
                    raise _ExportChanged("the earlier export has no saved row plan")
                plan = self._freeze_plan(layout, self._export_block(layout), verify_control)
                stage.acknowledge_snapshot(snapshot)
                stage.save_plan(plan.model_dump_json().encode())
            else:
                plan = _FrozenViewPlan.model_validate_json(original)
                verify_snapshot()
            next_check = monotonic() + _VERIFY_SECONDS
            pages = self._pages(layout, offset=stage.checkpoint.done, plan=plan)
            while True:
                verify_control()
                now = monotonic()
                if now >= next_check:
                    verify_snapshot()
                    next_check = monotonic() + _VERIFY_SECONDS
                page = next(pages, None)
                if page is None:
                    stage.publish(verify_destination)
                    break
                if page.message:
                    raise ValueError(page.message)
                header = stage.checkpoint.size == 0
                with io.StringIO(newline="") as buffer:
                    done = stage.checkpoint.done + write_view_csv(buffer, page, header=header)
                    data = buffer.getvalue().encode()
                stage.append(BOM_UTF8 + data if header else data, done, page.total)
                if progress is not None:
                    progress(done, page.total)
        except _ExportPaused:
            stage.flush()
        except _ExportChanged as exc:
            stage.flush()
            done = stage.checkpoint.done
            retained_rows = (
                f"The working file keeps {done:,} finished rows at {stage.partial_path}."
                if done
                else "Start a new export for the current results."
            )
            raise ValueError(
                f"The library changed during export because {exc}. {retained_rows}"
            ) from exc
        except Exception:
            stage.abandon()
            raise
        finally:
            if pages is not None:
                pages.close()
        return stage.checkpoint.done

    def _pages(
        self,
        layout: TrackViewLayout | AlbumViewLayout,
        *,
        limit: int | None = None,
        offset: int = 0,
        plan: _FrozenViewPlan | None = None,
    ) -> Generator[ViewPage, None, None]:
        if isinstance(layout, TrackViewLayout):
            yield from self._track_pages(layout, limit=limit, offset=offset, plan=plan)
        else:
            yield from self._album_pages(layout, limit=limit, offset=offset, plan=plan)

    @staticmethod
    def _export_block(layout: TrackViewLayout | AlbumViewLayout) -> int:
        if isinstance(layout, TrackViewLayout) and NATIVE_TAG_COLUMNS.intersection(layout.columns):
            return min(_NATIVE_BLOCK, _BLOCK)
        return _BLOCK

    @staticmethod
    def _track_scope(session: Session, layout: TrackViewLayout) -> InventoryFilter:
        return replace(
            library_scope(session, text_filter=layout.text),
            pipeline=layout.pipeline,
            formats=layout.formats,
        )

    @staticmethod
    def _ordered_track_ids(
        session: Session, layout: TrackViewLayout, scope: InventoryFilter
    ) -> Sequence[int]:
        # A narrow initial read does not join custom documents or stay open during export.
        _, selection = track_projection(layout.model_copy(update={"columns": ("filename",)}), scope)
        return session.scalars(selection.with_only_columns(InventoryRecordModel.id)).all()

    def _track_records(self, query: Select[Any], group: tuple[int | str, ...]) -> list[RowMapping]:
        with self._sessions() as session:
            rows = session.execute(
                query.order_by(None).where(InventoryRecordModel.id.in_(group))
            ).mappings()
            by_id = {row["_inventory_id"]: row for row in rows}
        if len(by_id) != len(group):
            raise _ExportChanged("some of the matching tracks changed or were removed")
        return [by_id[key] for key in group]

    def _freeze_plan(
        self,
        layout: TrackViewLayout | AlbumViewLayout,
        page_size: int,
        verify_control: Callable[[], None],
    ) -> _FrozenViewPlan:
        verify_control()
        keys: list[int | str] = []
        hashes: list[str] = []
        if isinstance(layout, TrackViewLayout):
            with self._sessions() as session:
                session.connection().exec_driver_sql("BEGIN")
                scope = self._track_scope(session, layout)
                keys.extend(self._ordered_track_ids(session, layout, scope))
                _, query = track_projection(layout, scope)
            for group in batched(keys, page_size):
                verify_control()
                hashes.append(self._track_proof(self._track_records(query, group), layout))
        else:
            for page in self._album_pages(
                layout, limit=None, offset=0, capture_keys=keys, page_size=page_size
            ):
                verify_control()
                if page.message:
                    raise ValueError(page.message)
                if page.rows:
                    hashes.append(_proof(page.rows))
        verify_control()
        return _FrozenViewPlan(keys=tuple(keys), pages=tuple(hashes), page_size=page_size)

    @staticmethod
    def _track_proof(records: Sequence[RowMapping], layout: TrackViewLayout) -> str:
        custom = tuple(
            name.casefold() for key in layout.columns if (name := custom_tag_name(key)) is not None
        )
        if not custom:
            return _proof([tuple(row.values()) for row in records])
        signed: list[object] = []
        for row in records:
            tags = {
                name.casefold(): TOO_LONG_CUSTOM_TAG if entries is None else _joined(entries)
                for name, entries in decode_custom_tag_document(row["_custom_text"]).items()
            }
            signed.append(
                (
                    tuple(value for key, value in row.items() if key != "_custom_text"),
                    tuple(tags.get(key) for key in custom),
                )
            )
        return _proof(signed)

    def _track_pages(
        self,
        layout: TrackViewLayout,
        *,
        limit: int | None,
        offset: int,
        plan: _FrozenViewPlan | None = None,
    ) -> Iterator[ViewPage]:
        columns = layout.selected_columns()
        ids: Sequence[int | str]
        with self._sessions() as session:
            # Close the snapshot before reading any embedded-only fields from media.
            session.connection().exec_driver_sql("BEGIN")
            scope = self._track_scope(session, layout)
            count, query = track_projection(layout, scope)
            if limit is not None:
                total = int(session.scalar(count) or 0)
                records = session.execute(query.limit(limit).offset(offset)).mappings().all()
            elif plan is None:
                ids = self._ordered_track_ids(session, layout, scope)
            else:
                ids = plan.keys
        if limit is not None:
            pending = sum(
                "_custom_text" in record and record["_custom_text"] is None for record in records
            )
            yield ViewPage(
                columns,
                self._track_rows(records, layout),
                total,
                offset,
                unindexed_custom_tags=pending,
                measured=measured_columns(records, layout.columns),
                retained=measured_columns(records, layout.columns, retained=True),
            )
            return
        total = len(ids)
        yield ViewPage(columns, (), total, offset)
        block_size = plan.page_size if plan is not None else self._export_block(layout)
        for group in batched(islice(ids, offset, None), block_size):
            records = self._track_records(query, group)
            if plan is not None:
                plan.verify_page(offset, self._track_proof(records, layout))
            yield ViewPage(
                columns,
                self._track_rows(records, layout),
                total,
                offset,
                measured=measured_columns(records, layout.columns),
                retained=measured_columns(records, layout.columns, retained=True),
            )
            offset += len(group)

    def _track_rows(
        self, records: Sequence[RowMapping], layout: TrackViewLayout
    ) -> tuple[ViewRow, ...]:
        columns = layout.columns
        requested = set(columns)
        with_native = bool(requested & NATIVE_TAG_COLUMNS)
        with_custom = any(custom_tag_name(key) is not None for key in columns)
        identities = (
            tuple(
                SavedViewTrackIdentity(
                    row["_inventory_id"], row["_normalized_path"], row["_size"], row["_mtime"]
                )
                for row in records
            )
            if self._plex_facts is not None and requested & PLEX_COLUMNS
            else ()
        )
        plex = self._exact_plex_facts(identities)
        native_tags: Iterator[Mapping[str, tuple[str, ...]]]
        if with_native:
            processes = self._native_read_processes
            native_tags = ordered_map(
                _native_tags,
                [(row["_path"], row["_size"], row["_mtime"]) for row in records],
                processes=processes,
                window=processes,
                pause=pause_for_gui,
            )
        else:
            native_tags = repeat({}, len(records))
        rows: list[ViewRow] = []
        for index, (row, native) in enumerate(zip(records, native_tags, strict=True)):
            custom = (
                {
                    name.casefold(): TOO_LONG_CUSTOM_TAG if entries is None else _joined(entries)
                    for name, entries in decode_custom_tag_document(row["_custom_text"]).items()
                }
                if with_custom
                else {}
            )
            fact = plex.get(identities[index].inventory_id) if plex else None
            cells: list[ViewCell] = []
            for key in columns:
                if (name := custom_tag_name(key)) is not None:
                    value = custom.get(name.casefold())
                elif key in NATIVE_TAG_COLUMNS:
                    value = _joined(native.get(key))
                elif key in PLEX_COLUMNS:
                    value = _number_or_text(getattr(fact, _PLEX_FIELD[key], None))
                elif key in {"genre", "mood"}:
                    value = _joined(row[key])
                else:
                    value = _number_or_text(row[key])
                cells.append(value)
            rows.append(tuple(cells))
        return tuple(rows)

    def _album_pages(
        self,
        layout: AlbumViewLayout,
        *,
        limit: int | None,
        offset: int,
        plan: _FrozenViewPlan | None = None,
        capture_keys: list[int | str] | None = None,
        page_size: int | None = None,
    ) -> Iterator[ViewPage]:
        columns = layout.selected_columns()
        index = read_album_index(self._sessions)
        facts = read_album_facts(self._sessions, index)
        if layout.album_filter in FACT_FILTERS and not facts.facts_available:
            yield ViewPage(columns, (), 0, offset, "Read the album cover facts to open this view.")
            return
        incomplete = layout.album_filter == INCOMPLETE_FILTER
        editions: Mapping[str, AlbumCompleteness] = (
            read_album_completeness(self._sessions, index, mirror_url=self._mirror_url)
            if incomplete or set(layout.columns) & _EDITION_COLUMNS
            else {}
        )
        selection = ALBUM_CACHE.selection(index, facts, self._rules)
        entries = selection.select(
            album_filter="all" if incomplete else layout.album_filter,
            sort=layout.sort,
            descending=layout.descending,
            text_filter=layout.text,
            one_track=layout.one_track,
        )
        if incomplete:
            entries = [
                entry for entry in entries if entry.key in editions and editions[entry.key].missing
            ]
        if capture_keys is not None:
            capture_keys.extend(entry.key for entry in entries)
        if plan is not None:
            by_key = {entry.key: entry for entry in entries}
            try:
                entries = [by_key[cast(str, key)] for key in plan.keys]
            except KeyError as exc:
                raise _ExportChanged("some of the matching albums changed or were removed") from exc
        total = len(entries)
        entries = entries[offset : offset + limit] if limit is not None else entries[offset:]
        if not entries or limit is None:
            yield ViewPage(columns, (), total, offset)
        for group in batched(
            entries, limit or (plan.page_size if plan is not None else page_size or _BLOCK)
        ):
            plex_by_record = (
                self._album_plex(
                    tuple(record_id for entry in group for record_id in entry.record_ids)
                )
                if "plex_album_key" in layout.columns and self._plex_facts is not None
                else {}
            )
            rows = []
            for entry in group:
                values = album_document(entry, selection.states[entry.key], self._rules, facts)
                if (edition := editions.get(entry.key)) is not None:
                    values["edition_status"] = edition.status
                    values["missing_tracks"] = len(edition.missing)
                if plex_by_record:
                    values["plex_album_key"] = sorted(
                        {
                            plex_by_record[record]
                            for record in entry.record_ids
                            if record in plex_by_record
                        }
                    )
                rows.append(tuple(_joined(values.get(key)) for key in layout.columns))
            if plan is not None:
                plan.verify_page(offset, _proof(rows))
            yield ViewPage(columns, tuple(rows), total, offset)
            offset += len(rows)

    def _exact_plex_facts(
        self, identities: tuple[SavedViewTrackIdentity, ...]
    ) -> dict[int, SavedViewPlexFact]:
        if self._plex_facts is None or not identities:
            return {}
        facts = self._plex_facts(identities)
        return {
            identity.inventory_id: fact
            for identity in identities
            if (fact := facts.get(identity.inventory_id)) and fact.identity == identity
        }

    def _album_plex(self, record_ids: Sequence[int]) -> dict[int, str]:
        model = InventoryRecordModel
        resolved: dict[int, str] = {}
        with self._sessions() as session:
            for group in batched(record_ids, _BLOCK):
                rows = session.execute(
                    select(
                        model.id, model.normalized_path, model.size_bytes, model.modified_time_ns
                    ).where(model.id.in_(group))
                )
                facts = self._exact_plex_facts(
                    tuple(SavedViewTrackIdentity(*row) for row in rows.tuples())
                )
                resolved.update(
                    (key, fact.album_key)
                    for key, fact in facts.items()
                    if fact.album_key is not None
                )
        return resolved
