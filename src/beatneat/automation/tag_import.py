"""Input contract for a transient, bounded CSV import preview."""

from __future__ import annotations

from base64 import b64decode
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Final

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from beatneat.application.tag_import import (
    TAG_IMPORT_MAX_BYTES,
    TagImportColumns,
    TagImportEncoding,
    TagImportError,
    TagImportIdentity,
    TagImportRefusal,
    match_tag_import,
    read_tag_import_csv,
)
from beatneat.application.tag_import_summary import (
    ImportProblem,
    build_summary,
    finish_summary,
    log_problem,
    record_import_activity,
)
from beatneat.automation.tag_editor import MAX_TAG_BATCH, TagEditorOperations, TagEditTrack
from beatneat.db.repositories import ProviderCacheRepository
from beatneat.domain.tag_editor import TAG_FIELDS, SetTag, custom_tag_name, validate_tag_field

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService
    from beatneat.db.engine import SessionFactory

TAG_IMPORT_PREVIEW: Final = "library.tags.import.preview"
_MAX_BASE64_CHARS: Final = ((TAG_IMPORT_MAX_BYTES + 2) // 3) * 4
# 0.8.58: the preview's import summary, kept beside its confirmation until Apply finishes it.
_SUMMARIES: Final = "tag-import-summaries"
_SUMMARY_LIFETIME: Final = timedelta(minutes=30)


class TagImportPreviewRequest(BaseModel):
    """Map exact CSV header names to editable tags for one preview."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    csv_base64: str = Field(
        min_length=1,
        max_length=_MAX_BASE64_CHARS,
        repr=False,
        description="The CSV bytes in standard base64 (a CSV up to 4 MiB).",
    )
    encoding: TagImportEncoding
    identity_column: str = Field(min_length=1)
    identity_kind: TagImportIdentity
    field_columns: dict[str, str] = Field(min_length=1, max_length=256)
    navidrome_write_now: bool = Field(default=False, strict=True)

    def data(self) -> bytes:
        """Decode only the caller's bounded bytes, never a path on the server."""
        try:
            data = b64decode(self.csv_base64, validate=True)
        except ValueError as exc:
            raise TagImportError("Supply the CSV as valid standard base64.") from exc
        if len(data) > TAG_IMPORT_MAX_BYTES:
            raise TagImportError("This CSV is too large. Use a CSV no larger than 4 MiB.")
        return data

    def columns(self) -> TagImportColumns:
        return TagImportColumns(self.identity_column, self.identity_kind, self.field_columns)


def preview_tag_import(
    service: AutomationService, request: TagImportPreviewRequest
) -> dict[str, Any]:
    """Send only the exactly matched, explicitly mapped rows to the shared tag preview."""
    table = read_tag_import_csv(request.data(), encoding=request.encoding, max_rows=MAX_TAG_BATCH)
    settings = service._settings()
    custom = {
        validate_tag_field(field)
        for field in request.field_columns.values()
        if custom_tag_name(field) is not None
    }
    matched = match_tag_import(
        service.session_factory,
        table,
        request.columns(),
        allowed_fields=TAG_FIELDS | custom,
        blank_cells=settings.tag_import_blank_cells,
    )
    columns_of = {field.casefold(): column for column, field in request.field_columns.items()}
    refusals = list(matched.refusals)
    problems = [_problem(item) for item in refusals]
    for problem in problems:
        log_problem(problem)
    tracks: list[TagEditTrack] = []
    lines: dict[int, int] = {}
    for row in matched.matches:
        try:
            track = TagEditTrack(
                inventory_id=row.inventory_id,
                path=str(row.path),
                actions=tuple(_set_tag(field, value) for field, value in row.values.items()),
            )
        except _InvalidValue as exc:
            refusal = TagImportRefusal(
                row.line,
                "A mapped value is too long for this tag.",
                problem="invalid_value",
                column=columns_of.get(exc.field.casefold()),
                outcome="refused",
            )
            refusals.append(refusal)
            problems.append(_problem(refusal))
            log_problem(problems[-1])
            continue
        tracks.append(track)
        lines[track.inventory_id] = row.line
    if tracks:
        preview = TagEditorOperations(service).preview_tracks(
            tracks, source="import", navidrome_write_now=request.navidrome_write_now
        )
        for group in ("items", "refusals", "unchanged"):
            for item in preview[group]:
                item["line"] = lines[item["inventory_id"]]
        for item in preview["refusals"]:
            fields = [str(field) for field in item.get("fields", ())]
            named = [
                columns_of[field.casefold()] for field in fields if field.casefold() in columns_of
            ]
            problem = ImportProblem(
                row=int(item["line"]),
                column=", ".join(named) or None,
                problem="refused",
                outcome="refused",
                reason=str(item["reason"]),
            )
            log_problem(problem)
            problems.append(problem)
    else:
        preview = {
            "status": "refused" if refusals else "no_changes",
            "selection_count": 0,
            "write_count": 0,
            "items": [],
            "refusals": [],
            "unchanged": [],
        }
    summary = build_summary(
        rows=len(table.rows) + len(table.refusals),
        ready=[int(item["line"]) for item in preview["items"]]
        if preview["status"] == "ready"
        else (),
        unchanged=[*matched.unchanged_lines, *(int(item["line"]) for item in preview["unchanged"])],
        problems=problems,
    )
    document: dict[str, Any] = {
        **preview,
        "csv_row_count": len(table.rows) + len(table.refusals),
        "csv_refusals": [
            {"line": item.line, "reason": item.reason}
            for item in sorted(refusals, key=lambda item: item.line)
        ],
        "csv_unchanged_lines": list(matched.unchanged_lines),
        "import_summary": summary,
    }
    if preview["status"] == "ready":
        _keep_summary(service.session_factory, str(preview["confirmation_id"]), summary)
    else:
        # Nothing to confirm: the import ends here, so Activity records it now.
        document["activity_operation_id"] = record_import_activity(service.session_factory, summary)
    return document


def finish_import(
    sessions: SessionFactory,
    confirmation_id: str,
    *,
    written: bool,
    reason: str | None = None,
) -> dict[str, Any] | None:
    """Apply's end of an import: its final summary, recorded in Activity (None: no summary)."""

    with sessions.begin() as session:
        cache = ProviderCacheRepository(session)
        record = cache.get(provider=_SUMMARIES, key=confirmation_id)
        if record is None:
            return None
        cache.upsert(
            provider=_SUMMARIES,
            key=confirmation_id,
            payload=dict(record.payload),
            expires_at=datetime.now(UTC),
        )
    summary = finish_summary(record.payload, written=written, reason=reason)
    summary["activity_operation_id"] = record_import_activity(sessions, summary)
    return summary


class _InvalidValue(ValueError):
    def __init__(self, field: str) -> None:
        super().__init__(field)
        self.field = field


def _set_tag(field: str, value: str | None) -> SetTag:
    try:
        return SetTag.model_validate({"field": field, "value": value})
    except ValidationError as exc:
        raise _InvalidValue(field) from exc


def _problem(refusal: TagImportRefusal) -> ImportProblem:
    return ImportProblem(
        row=refusal.line,
        column=refusal.column,
        problem=refusal.problem,
        outcome=refusal.outcome,
        reason=refusal.reason,
    )


def _keep_summary(
    sessions: SessionFactory, confirmation_id: str, summary: Mapping[str, Any]
) -> None:
    now = datetime.now(UTC)
    with sessions.begin() as session:
        ProviderCacheRepository(session).upsert(
            provider=_SUMMARIES,
            key=confirmation_id,
            payload=dict(summary),
            retrieved_at=now,
            expires_at=now + _SUMMARY_LIFETIME,
        )
