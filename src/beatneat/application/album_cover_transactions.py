"""One local album picture, with the shared reviewed-sidecar publication and recovery."""

from __future__ import annotations

from pathlib import Path

from beatneat.application.album_cover_plan import AlbumCoverPlan, plan_album_cover
from beatneat.application.companion_files import CompanionFileError
from beatneat.application.plex_nfo_transactions import ReviewedSidecarTransactions
from beatneat.application.reviewed_cover_store import reviewed_cover_store_for
from beatneat.db.engine import SessionFactory
from beatneat.db.models import AlbumCoverFileEventModel
from beatneat.db.plex_nfo_repository import PlexNfoEvent, PlexNfoEventStore, PlexNfoPhase
from beatneat.db.settings_repository import UserSettingsRepository

_PREVIEW_AGAIN = "The saved picture, mapping or album changed. Preview the album cover again."


def album_cover_store(factory: SessionFactory) -> PlexNfoEventStore:
    return PlexNfoEventStore(factory, model=AlbumCoverFileEventModel, label="album cover")


class AlbumCoverTransactions(ReviewedSidecarTransactions[AlbumCoverPlan]):
    """Startup needs only the journal. New writes must prove the current choice again."""

    def __init__(
        self,
        factory: SessionFactory,
        data_dir: Path | None = None,
        *,
        group_confirmation: str | None = None,
    ) -> None:
        super().__init__(
            album_cover_store(factory),
            deserialize=AlbumCoverPlan.deserialize,
            require_current=self._require_current_cover,
            preview_again=_PREVIEW_AGAIN,
            label="album cover",
        )
        self._factory = factory
        self._data_dir = data_dir
        self._group_confirmation = group_confirmation

    def _advance(
        self, event: PlexNfoEvent, phase: PlexNfoPhase, details: dict[str, object] | None = None
    ) -> PlexNfoEvent:
        if phase == "INTENT_RECORDED" and event.details.get("group_id") != self._group_confirmation:
            raise CompanionFileError("Use the reviewed album picture selection.")
        if phase in {"INTENT_RECORDED", "UNDO_INTENT"} and self._group_confirmation is not None:
            details = {"confirmation_id": self._group_confirmation}
        return super()._advance(event, phase, details)

    def reviewed_bytes(self, plan: AlbumCoverPlan) -> bytes:
        if self._data_dir is None:
            raise CompanionFileError(_PREVIEW_AGAIN)
        with self._factory() as session:
            settings = UserSettingsRepository(session).load()
        fresh, data = plan_album_cover(
            self._factory,
            settings,
            reviewed_cover_store_for(self._data_dir),
            plan.device,
            plan.owner.path,
        )
        # Exact spelling matters even on a case-insensitive host.
        if fresh.serialize() != plan.serialize():
            raise CompanionFileError(_PREVIEW_AGAIN)
        return data

    def _require_current_cover(self, plan: AlbumCoverPlan) -> None:
        self.reviewed_bytes(plan)
