"""Database preferences and the narrow, allowlisted track projection for saved views."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final
from uuid import uuid4

from sqlalchemy import and_, case, delete, func, literal_column, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.sql import ColumnElement, Select

from beatneat.db.analytics_expressions import extension
from beatneat.db.audit_currency_sql import effective_state_expression
from beatneat.db.custom_tag_values import CUSTOM_TAG_VALUES, custom_tag_identity_match
from beatneat.db.models import AppSettingModel, InventoryRecordModel
from beatneat.db.repositories import _inventory_filter_expression, _inventory_sort_expression
from beatneat.db.track_measurements import measured_tempo_key
from beatneat.domain.library import InventoryFilter
from beatneat.domain.saved_views import (
    NATIVE_TAG_COLUMNS,
    PLEX_COLUMNS,
    SavedViewInput,
    TrackViewLayout,
    ViewSource,
)
from beatneat.domain.tag_editor import custom_tag_name

_PREFIX: Final = "saved-view-v1:"
_MAX_VIEWS: Final = 128
_VIEW_ID: Final = re.compile(r"(?:tracks|albums|review):[0-9a-f]{32}")
_REVISION: Final = re.compile(r"[0-9a-f]{32}")


@dataclass(frozen=True, slots=True)
class StoredView:
    view_id: str
    revision: str
    view: SavedViewInput

    def document(self) -> dict[str, Any]:
        return {
            "view_id": self.view_id,
            "revision": self.revision,
            **self.view.model_dump(mode="json"),
        }


def _view_identifier(data: SavedViewInput) -> str:
    folded = unicodedata.normalize("NFKC", data.name).casefold()
    return f"{data.layout.source}:{hashlib.sha256(folded.encode()).hexdigest()[:32]}"


def _stored(key: str, value: str) -> StoredView:
    if len(value) > 16_384:
        raise ValueError("The saved view cannot be read.")
    _separator, revision, payload = value.split("\n", 2)
    if _separator != "1" or _REVISION.fullmatch(revision) is None:
        raise ValueError("The saved view revision cannot be read.")
    view = SavedViewInput.model_validate_json(payload)
    identifier = _view_identifier(view)
    if _PREFIX + identifier != key:
        raise ValueError("The saved view name does not match its stored identity.")
    return StoredView(identifier, revision, view)


class SavedViewRepository:
    """Store non-secret view preferences. A stale editor cannot replace or remove a view."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def listing(self, source: ViewSource) -> tuple[StoredView, ...]:
        if source not in ("tracks", "albums", "review"):
            raise ValueError("Choose Tracks, Albums or Review.")
        records = self._session.scalars(
            select(AppSettingModel)
            .where(AppSettingModel.key.startswith(f"{_PREFIX}{source}:", autoescape=True))
            .limit(_MAX_VIEWS + 1)
        )
        views = (_stored(record.key, record.value) for record in records)
        return tuple(sorted(views, key=lambda item: item.view.name.casefold()))

    def _find(self, view_id: str) -> AppSettingModel:
        if _VIEW_ID.fullmatch(view_id) is None:
            raise ValueError("Choose a valid saved view ID.")
        record = self._session.get(AppSettingModel, _PREFIX + view_id)
        if record is None:
            raise ValueError("The saved view could not be found.")
        return record

    def get(self, view_id: str) -> StoredView:
        record = self._find(view_id)
        return _stored(record.key, record.value)

    def save(
        self,
        view: SavedViewInput,
        *,
        view_id: str | None,
        expected_revision: str | None,
    ) -> StoredView:
        if (view_id is None) != (expected_revision is None):
            raise ValueError("An update needs the saved view ID and revision.")
        identifier = _view_identifier(view)
        key = _PREFIX + identifier
        revision = uuid4().hex
        value = f"1\n{revision}\n{view.model_dump_json()}"
        now = datetime.now(UTC)
        model = AppSettingModel
        try:
            if view_id is None:
                if len(self.listing(view.layout.source)) >= _MAX_VIEWS:
                    raise ValueError("The saved views list is full.")
                self._session.add(model(key=key, value=value, updated_at=now))
                self._session.flush()
            else:
                record = self._find(view_id)
                previous = _stored(record.key, record.value)
                if previous.view.layout.source != view.layout.source:
                    raise ValueError("A saved view keeps its original source.")
                if previous.revision != expected_revision:
                    raise ValueError("The saved view changed. Reload it before saving.")
                updated = self._session.scalar(
                    update(model)
                    .where(model.key == record.key, model.value == record.value)
                    .values(key=key, value=value, updated_at=now)
                    .returning(model.key)
                )
                if updated is None:
                    raise ValueError("The saved view changed. Reload it before saving.")
        except IntegrityError as exc:
            raise ValueError("A saved view already uses that name.") from exc
        return StoredView(identifier, revision, view)

    def delete(self, view_id: str, expected_revision: str) -> bool:
        record = self._find(view_id)
        previous = _stored(record.key, record.value)
        if previous.revision != expected_revision:
            raise ValueError("The saved view changed. Reload it before removing it.")
        removed = self._session.scalar(
            delete(AppSettingModel)
            .where(AppSettingModel.key == record.key, AppSettingModel.value == record.value)
            .returning(AppSettingModel.key)
        )
        if removed is None:
            raise ValueError("The saved view changed. Reload it before removing it.")
        return True


_RECORD = InventoryRecordModel
# 0.8.64: BPM and Musical key show the tempo and key measured from the audio when the file has no
# such tag (the tag always wins); ``_bpm_measured`` and ``_key_measured`` say which, so the
# preview and the export can mark the value as measured. Nothing is written to the files.
_MEASURED_BPM, _MEASURED_KEY = measured_tempo_key(_RECORD)
_RETAINED_BPM, _RETAINED_KEY = measured_tempo_key(_RECORD, retained_only=True)
BPM_MEASURED: Final = and_(
    or_(_RECORD.playlist_bpm.is_(None), _RECORD.playlist_bpm <= 0), _MEASURED_BPM.is_not(None)
)
KEY_MEASURED: Final = and_(
    func.coalesce(func.trim(_RECORD.playlist_musical_key), "") == "", _MEASURED_KEY.is_not(None)
)
# The measured key in the form the tags are kept in (``playlist_audio_facts.tag_key``).
_SHOWN_BPM: Final = case((BPM_MEASURED, _MEASURED_BPM), else_=_RECORD.playlist_bpm)
_SHOWN_KEY: Final = case(
    (KEY_MEASURED, func.lower(_MEASURED_KEY)), else_=_RECORD.playlist_musical_key
)
# The columns that can show a measured value, and the hidden flag each one reads.
MEASURED_FLAGS: Final = {"bpm": "_bpm_measured", "initial_key": "_key_measured"}
RETAINED_FLAGS: Final = {"bpm": "_bpm_retained", "initial_key": "_key_retained"}
_DIRECT: Final = {
    "title": _RECORD.title,
    "artist": _RECORD.artist,
    "album": _RECORD.album,
    "album_artist": _RECORD.album_artist,
    "date": _RECORD.date,
    "year": _RECORD.year,
    "track_number": _RECORD.track_number,
    "track_total": _RECORD.track_total,
    "disc_number": _RECORD.disc_number,
    "disc_total": _RECORD.disc_total,
    "genre": func.coalesce(_RECORD.genres, _RECORD.genre),
    "composer": _RECORD.composer,
    "producer": _RECORD.producer,
    "publisher": _RECORD.publisher,
    "bpm": _SHOWN_BPM,
    "initial_key": _SHOWN_KEY,
    "mood": _RECORD.playlist_moods,
    "filename": _RECORD.filename,
    "track_id": _RECORD.id,
    "format": extension(_RECORD),
    "size_bytes": _RECORD.size_bytes,
    "duration_seconds": _RECORD.duration_seconds,
    "bitrate": _RECORD.bitrate,
    "sample_rate": _RECORD.sample_rate,
    "channels": _RECORD.channels,
    "artwork_count": _RECORD.artwork_count,
    # 0.8.63: outdated when today's audit does not stand behind the saved verdict.
    "audio_integrity": effective_state_expression(_RECORD),
    "audio_summary": _RECORD.audio_integrity_summary,
    "fingerprint_state": _RECORD.fingerprint_state,
    "identification_state": _RECORD.identification_state,
    "metadata_state": _RECORD.metadata_state,
    "review_state": _RECORD.review_state,
    "confidence_score": _RECORD.confidence_score,
}
_SAVED_VIEW_TAG_SORTS: Final = {
    "title": _RECORD.title,
    "artist": _RECORD.artist,
    "album": _RECORD.album,
}


def track_projection(
    layout: TrackViewLayout, inventory_filter: InventoryFilter
) -> tuple[Select[Any], Select[Any]]:
    """Build the count and sorted read with only the columns these callers asked for."""
    selected = set(layout.columns)
    fields: list[ColumnElement[Any]] = [
        _DIRECT[key].label(key) for key in layout.columns if key in _DIRECT
    ]
    fields.append(_RECORD.id.label("_inventory_id"))
    if "bpm" in selected:
        fields.append(and_(BPM_MEASURED, _RETAINED_BPM.is_(None)).label(MEASURED_FLAGS["bpm"]))
        fields.append(and_(BPM_MEASURED, _RETAINED_BPM.is_not(None)).label(RETAINED_FLAGS["bpm"]))
    if "initial_key" in selected:
        fields.append(
            and_(KEY_MEASURED, _RETAINED_KEY.is_(None)).label(MEASURED_FLAGS["initial_key"])
        )
        fields.append(
            and_(KEY_MEASURED, _RETAINED_KEY.is_not(None)).label(RETAINED_FLAGS["initial_key"])
        )
    if selected & NATIVE_TAG_COLUMNS:
        fields.append(_RECORD.path.label("_path"))
    if selected & (NATIVE_TAG_COLUMNS | PLEX_COLUMNS):
        fields.extend(
            (
                _RECORD.size_bytes.label("_size"),
                _RECORD.modified_time_ns.label("_mtime"),
            )
        )
    if selected & PLEX_COLUMNS:
        fields.append(_RECORD.normalized_path.label("_normalized_path"))
    with_custom = any(custom_tag_name(key) is not None for key in layout.columns)
    if with_custom:
        fields.append(CUSTOM_TAG_VALUES.c.document.label("_custom_text"))
    predicate = _inventory_filter_expression(inventory_filter)
    query = select(*fields).select_from(_RECORD)
    if with_custom:
        query = query.outerjoin(CUSTOM_TAG_VALUES, custom_tag_identity_match())
    count = select(func.count()).select_from(_RECORD)
    if predicate is not None:
        query = query.where(predicate)
        count = count.where(predicate)
    tag = _SAVED_VIEW_TAG_SORTS.get(layout.sort_key)
    # An expression index matches the SQL literal, not coalesce(tag, ?).
    sort = (
        _inventory_sort_expression(layout.sort_column, inventory_filter)
        if tag is None
        else func.coalesce(tag, literal_column("''"))
    )
    ordering = (sort.desc(), _RECORD.id.desc()) if layout.descending else (sort, _RECORD.id)
    return count, query.order_by(*ordering)
