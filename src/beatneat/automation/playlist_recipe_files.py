"""Apply the saved playlist rules to a confirmed local file destination."""

from __future__ import annotations

import hashlib
import os
from collections.abc import Callable
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from beatneat.application.companion_files import CompanionFileError
from beatneat.application.media_server_settings import _longest_mapping
from beatneat.application.path_readiness import settings_backup_root, settings_max_path
from beatneat.application.playlist_file_transactions import fenced
from beatneat.application.playlist_recipe_files import (
    PlaylistFilePlan,
    PlaylistFileTransactions,
    playlist_file_bytes,
)
from beatneat.application.plex_nfo_planning import read_sidecar_file
from beatneat.application.plex_playlist_selection import select_playlist_tracks
from beatneat.automation.writer_permit import WriterPermit
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.plex_playlist_recipe_repository import (
    PlaylistRecipeRepository,
    SavedPlaylistRecipe,
)
from beatneat.domain.playlist_arrange import order_stays
from beatneat.domain.playlist_source_filters import PlaylistLibraryScope
from beatneat.ui.messages_tools_plex import PLEX_PLAYLISTS_RECIPE_LIMIT

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

type BeginWrite = Callable[[str], bool]


def _confirmation(identifier: str, plan: PlaylistFilePlan) -> str:
    digest = hashlib.sha256(plan.serialize().encode("utf-8")).hexdigest()
    return f"{identifier}.{digest}"


def playlist_file_permit(service: AutomationService) -> Callable[[], None]:
    """A check that raises once another program has the right to write."""

    permit = WriterPermit.admit(service)
    if permit is None:
        raise ValueError("The database writer cannot change the playlist file now.")

    def require_current_writer() -> None:
        if not permit():
            raise CompanionFileError("The database writer changed. Preview the playlist again.")

    return require_current_writer


def queue_playlist_scan(service: AutomationService, operation_id: str) -> dict[str, Any]:
    """Ask Navidrome to scan the folder of a written playlist file, when it is set up."""

    operations = service.media_server_operations
    try:
        if operations.navidrome is None or not operations.navidrome.enabled():
            return {}
        follow_up = operations.refresh_receipts((operation_id,), automatic=True)
    except Exception:
        follow_up = {"status": "unavailable", "servers": {}}
    return {"media_server_refresh": follow_up}


class FilePlaylistRecipes:
    def __init__(self, service: AutomationService, recipes: PlaylistRecipeRepository) -> None:
        self.service = service
        self.recipes = recipes
        self.files = PlaylistFileTransactions(service.session_factory)

    def _plan(
        self, recipe: SavedPlaylistRecipe
    ) -> tuple[PlaylistFilePlan | None, bytes, dict[str, Any]]:
        if recipe.data.file_path is None:
            raise ValueError("Choose a playlist file destination.")
        target = Path(recipe.data.file_path)
        settings = self.service._settings()
        mappings = settings.media_server_navidrome.mappings
        target_mapping = _longest_mapping(str(target), mappings)
        if target_mapping is None or not target_mapping[1]:
            raise ValueError("Choose a playlist file inside a mapped Navidrome library folder.")
        mapping = target_mapping[0]
        root = Path(mapping.local_root)
        backup = settings_backup_root(settings)
        if backup is None:
            raise ValueError("Set a recovery folder for playlist file changes.")
        rule = recipe.data.rule
        plex_source = None
        if (
            rule is not None
            and isinstance(rule.source_filter, PlaylistLibraryScope)
            and rule.source_filter.filter.browse.plex != "any"
        ):
            from beatneat.automation.duplicate_plex_refresh import library_plex_source

            plex_source = library_plex_source(settings, self.service.paths.data_dir)
        with self.service.session_factory() as session:
            session.connection().exec_driver_sql("BEGIN")
            selection = select_playlist_tracks(
                session,
                recipe.data,
                root,
                include_low_confidence=settings.mood_playlist_include_low_confidence,
                plex_source=plex_source,
            )
        report: dict[str, Any] = {
            "recipe_id": recipe.recipe_id,
            "name": recipe.data.name,
            "file_path": str(target),
            "match_count": selection.match_count,
            "kept_count": len(selection.tracks),
            "unindexed": selection.unindexed,
            **selection.tempo_offer(),
        }
        if recipe.data.track_ids and len(selection.tracks) != len(recipe.data.track_ids):
            raise ValueError("Every selected track must be ready and inside the mapped library.")
        if selection.unindexed or selection.too_many:
            reason = (
                "Read BPM, key and mood tags to confirm every match."
                if selection.unindexed
                else PLEX_PLAYLISTS_RECIPE_LIMIT.text
            )
            return None, b"", {**report, "status": "blocked", "reason": reason}

        tracks = [Path(row.path) for row in selection.tracks]
        for track in tracks:
            track_mapping = _longest_mapping(str(track), mappings)
            if track_mapping is None or track_mapping[0] != mapping:
                raise ValueError("Every playlist track must be inside the same mapped library.")
        try:
            data = playlist_file_bytes(target, root, tracks)
            plan = self.files.plan(
                recipe.recipe_id,
                hashlib.sha256(recipe.stored_document.encode("utf-8")).hexdigest(),
                target,
                root,
                backup,
                data,
            )
            before = []
            if plan.existing is not None:
                snapshot, existing = read_sidecar_file(target, maximum_bytes=8 * 1024 * 1024)
                if snapshot != plan.existing:
                    raise CompanionFileError(
                        "The playlist file changed while preparing the preview."
                    )
                before = [
                    {
                        "title": Path(line).stem,
                        "path": os.path.normpath(target.parent / line),
                    }
                    for line in existing.decode("utf-8").splitlines()[1:]
                ]
        except (CompanionFileError, OSError, UnicodeError) as error:
            raise ValueError(str(error)) from error
        unchanged = plan.existing is not None and plan.existing.identity.sha256_hex == plan.sha256
        after = [asdict(track) for track in selection.tracks]
        ordering: dict[str, Any] = {}
        if selection.order_summary is not None:
            for row, facts in zip(after, selection.order_facts, strict=True):
                row.update(facts.document())
            ordering = {
                "order_summary": asdict(selection.order_summary),
                "omitted_tracks": selection.omitted_tracks,
                "missing_order_tags": selection.missing_order_tags,
                "measured_order_facts": selection.measured_order_facts,
            }
        selection.show_tempos(after, ordering)
        sort = recipe.data.sort
        if before and sort is not None and sort.field == "random":
            ordering["new_random_order"] = not order_stays(
                (normalize_path(row["path"]) for row in before), map(normalize_path, tracks)
            )
        return (
            plan,
            data,
            {
                **report,
                **ordering,
                "status": "unchanged" if unchanged else "ready",
                "mode": "refresh" if plan.existing is not None else "create",
                "before": before,
                "after": after,
                "note": "Navidrome picks up the playlist file at its next scan.",
            },
        )

    def look(self, recipe: SavedPlaylistRecipe) -> dict[str, Any]:
        """0.9.7: the preview of unsaved rules: the same report, nothing stored."""

        return self._plan(recipe)[2]

    def preview(self, recipe: SavedPlaylistRecipe, begin_write: BeginWrite) -> dict[str, Any]:
        plan, _data, report = self._plan(recipe)
        if plan is None or report["status"] != "ready":
            return {**report, "confirmation_id": None}
        if not begin_write("Saving the exact playlist file preview."):
            return {"status": "cancelled"}
        try:
            event = self.files.preview(
                plan,
                replace_existing=plan.existing is not None,
                max_path=settings_max_path(self.service._settings()),
            )
        except (CompanionFileError, OSError) as error:
            raise ValueError(str(error)) from error
        confirmation = _confirmation(event.operation_id, plan)
        self.recipes.issue_preview(recipe.recipe_id, confirmation)
        return {**report, "confirmation_id": confirmation}

    def execute(
        self, recipe: SavedPlaylistRecipe, confirmation: str, begin_write: BeginWrite
    ) -> dict[str, Any]:
        permit = self._write_permit()
        nonce = confirmation.partition(".")[0]
        plan, _data, report = self._plan(recipe)
        if (
            plan is None
            or report["status"] != "ready"
            or confirmation != _confirmation(nonce, plan)
        ):
            raise ValueError("The playlist file preview is stale. Make a fresh preview.")
        if not begin_write("Writing the confirmed playlist file."):
            return {"status": "cancelled"}
        fresh_plan, data, report = self._plan(recipe)
        if fresh_plan != plan or report["status"] != "ready":
            raise ValueError("The playlist file preview is stale. Make a fresh preview.")
        try:
            permit()
            if not self.recipes.consume_preview(recipe, confirmation):
                raise ValueError(
                    "The issued playlist file preview was replaced, consumed or expired."
                )
            with fenced(permit):
                event = self.files.execute(
                    plan, nonce, data=data, max_path=settings_max_path(self.service._settings())
                )
        except (CompanionFileError, OSError) as error:
            raise ValueError(str(error)) from error
        return {
            "status": "applied",
            "change_id": event.operation_id,
            "file_path": str(plan.target),
            "tracks": report["kept_count"],
            "recipe_bound": True,
            **self._queue_scan(event.operation_id),
        }

    def undo(self, change_id: str, begin_write: BeginWrite) -> dict[str, Any]:
        permit = self._write_permit()
        try:
            plan = self.files.committed_plan(change_id)
            if not begin_write("Restoring the exact playlist file."):
                return {"status": "cancelled"}
            with fenced(permit):
                event = self.files.undo(
                    change_id, max_path=settings_max_path(self.service._settings())
                )
        except (CompanionFileError, OSError) as error:
            raise ValueError(str(error)) from error
        return {
            "status": "undone",
            "change_id": event.operation_id,
            "file_path": str(plan.target),
            **self._queue_scan(event.operation_id),
        }

    def _queue_scan(self, operation_id: str) -> dict[str, Any]:
        return queue_playlist_scan(self.service, operation_id)

    def _write_permit(self) -> Callable[[], None]:
        return playlist_file_permit(self.service)

    def changes(self, limit: int, recipe_id: str | None = None) -> list[dict[str, Any]]:
        """The newest file changes, or (0.9.9) those of one recipe among the last 1,000."""

        changes: list[dict[str, Any]] = []
        for event in self.files.store.recent_receipts(limit=1_000, include_interrupted=True):
            plan = PlaylistFilePlan.deserialize(event.plan_document)
            if len(changes) >= limit:
                break
            if plan.purpose != "recipe" or recipe_id not in {None, plan.recipe_id}:
                continue
            changes.append(
                {
                    "id": event.operation_id,
                    "state": {
                        "COMMITTED": "EDITED",
                        "UNDO_ABORTED": "EDITED",
                        "ABORTED": "ABANDONED",
                    }.get(event.phase, event.phase),
                    "updated_at": datetime.fromtimestamp(event.occurred_at, UTC).isoformat(),
                    "started": {
                        "recipe_id": plan.recipe_id,
                        "title": plan.target.name,
                        "file_path": str(plan.target),
                    },
                }
            )
        return changes
