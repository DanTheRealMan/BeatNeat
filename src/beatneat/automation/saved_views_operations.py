"""The named view contract shared by automation transports and the desktop."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any, Final
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from beatneat.application.album_index import AlbumRules
from beatneat.application.parallel_work import file_read_processes
from beatneat.application.path_readiness import settings_backup_root
from beatneat.application.saved_views import MAXIMUM_PAGE, SavedViews
from beatneat.db.writer_lease import WriterLeaseUnavailableError, live_other_holder
from beatneat.domain.measurement_notes import RETAINED_NOTE
from beatneat.domain.saved_views import SavedViewInput, ViewLayout, ViewSource

from .serialization import document, jsonable

if TYPE_CHECKING:
    from .service import AutomationService


type ViewId = Annotated[str, Field(strict=True, min_length=1, max_length=40)]
type ViewRevision = Annotated[str, Field(strict=True, pattern=r"^[0-9a-f]{32}$")]
SAVED_VIEW_EXPORT: Final = "library.saved_views.export"


class ListSavedViewsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: ViewSource


class SaveSavedViewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    view: SavedViewInput
    view_id: ViewId | None = None
    expected_revision: ViewRevision | None = None


class DeleteSavedViewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    view_id: ViewId
    expected_revision: ViewRevision


class SavedViewSelectionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    view_id: ViewId | None = None
    layout: ViewLayout | None = None


class ReadSavedViewRequest(SavedViewSelectionRequest):
    limit: Annotated[int, Field(strict=True, ge=1, le=MAXIMUM_PAGE)] = 100
    offset: Annotated[int, Field(strict=True, ge=0, le=2**63 - 1)] = 0


class ExportSavedViewRequest(SavedViewSelectionRequest):
    target: Annotated[str, Field(strict=True, min_length=1, max_length=32_767)]


class SavedViewOperations:
    def __init__(self, service: AutomationService) -> None:
        self._service = service

    def _views(self) -> SavedViews:
        settings = self._service._settings()
        return SavedViews(
            self._service.session_factory,
            rules=AlbumRules.from_settings(settings),
            mirror_url=settings.musicbrainz_mirror_url,
            file_workers=partial(file_read_processes, settings),
        )

    def _admit_write(self, operation: str) -> None:
        service = self._service
        if service.writer_readiness is not None:
            service.writer_readiness.admit_operation(operation)
        if not service.derived_writes_allowed() or (
            service.writer_readiness is None and live_other_holder(service.paths.database_path)
        ):
            raise WriterLeaseUnavailableError(
                "Saving view preferences or export progress requires the active database writer."
            )

    def listing(self, source: object) -> dict[str, Any]:
        request = ListSavedViewsRequest.model_validate({"source": source})
        views = self._views()
        items = views.listing(request.source)
        return {
            "source": request.source,
            "items": [item.document() for item in items],
            "count": len(items),
            "columns": jsonable(views.columns(request.source)),
            "columns_message": views.columns_message(request.source),
        }

    def save(self, view: object, view_id: object, expected_revision: object) -> dict[str, Any]:
        request = SaveSavedViewRequest.model_validate(
            {"view": view, "view_id": view_id, "expected_revision": expected_revision}
        )
        self._admit_write("library.saved_views.save")
        return (
            self._views()
            .save(
                request.view,
                view_id=request.view_id,
                expected_revision=request.expected_revision,
            )
            .document()
        )

    def delete(self, view_id: str, expected_revision: str) -> dict[str, Any]:
        request = DeleteSavedViewRequest.model_validate(
            {"view_id": view_id, "expected_revision": expected_revision}
        )
        self._admit_write("library.saved_views.delete")
        self._views().delete(request.view_id, request.expected_revision)
        return {"view_id": request.view_id, "status": "deleted"}

    def read(
        self, view_id: object, layout: object, limit: object, offset: object
    ) -> dict[str, Any]:
        request = ReadSavedViewRequest.model_validate(
            {"view_id": view_id, "layout": layout, "limit": limit, "offset": offset}
        )
        page = document(
            self._views().read(
                view_id=request.view_id,
                layout=request.layout,
                limit=request.limit,
                offset=request.offset,
            )
        )
        if page.get("retained"):
            page["retained_note"] = RETAINED_NOTE
        return page

    def _protected_directories(self) -> list[Path]:
        paths = self._service.paths
        protected = [paths.data_dir, paths.cache_dir, paths.log_dir, paths.database_path.parent]
        if backup := settings_backup_root(self._service._settings()):
            protected.append(backup)
        return protected

    def export_run_arguments(self, arguments: Mapping[str, object]) -> dict[str, object]:
        request = ExportSavedViewRequest.model_validate(arguments)
        self._admit_write(SAVED_VIEW_EXPORT)
        layout, target, parent = self._views().prepare_export(
            target=Path(request.target),
            view_id=request.view_id,
            layout=request.layout,
            protected_dirs=self._protected_directories(),
        )
        return {
            "target": str(target),
            "layout": layout.model_dump(mode="json"),
            "_csv_checkpoint_id": uuid4().hex,
            "_csv_destination_parent": list(parent),
        }

    def export(
        self,
        target: object,
        view_id: object,
        layout: object,
        *,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int], None] | None = None,
        checkpoint_id: str | None = None,
        target_parent: tuple[int, int] | None = None,
    ) -> dict[str, Any]:
        request = ExportSavedViewRequest.model_validate(
            {"target": target, "view_id": view_id, "layout": layout}
        )
        checkpoint_root = (
            self._service.paths.cache_dir / "saved-view-exports"
            if checkpoint_id is not None
            else None
        )
        destination = Path(request.target).expanduser().absolute()
        try:
            count = self._views().export(
                target=destination,
                view_id=request.view_id,
                layout=request.layout,
                protected_dirs=self._protected_directories(),
                is_cancelled=is_cancelled,
                progress=progress,
                checkpoint_root=checkpoint_root,
                run_id=checkpoint_id,
                target_parent=target_parent,
            )
        except OSError as exc:
            raise ValueError(
                "The destination filesystem could not publish the CSV safely."
            ) from exc
        return {"target": str(destination), "record_count": count}
