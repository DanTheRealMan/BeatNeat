"""Exact previews and explicit Undo for static Plex playlist recipes."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, cast
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from beatneat.application.batch_planning import plan_digest
from beatneat.application.playlist_pages import PlaylistStopped, recorded_page, refill
from beatneat.application.playlist_review_scope import playlist_review_inputs
from beatneat.application.plex_integration import (
    PlexClient,
    PlexIntegrationError,
    PlexPathMapper,
    PlexPlaylist,
    PlexPlaylistItem,
    plex_path_match_key,
)
from beatneat.application.plex_playlist_refill import SINGLE_LIMIT
from beatneat.application.plex_playlist_selection import (
    PlaylistSelection,
    rule_counts,
    select_playlist_tracks,
    selected_review_playlist_basis,
)
from beatneat.application.plex_playlist_writer import Items, identities
from beatneat.application.static_plex_playlist import (
    MAX_STATIC_PLAYLIST_ITEMS,
    PlaylistEdit,
    RepeatedPlaylistTracks,
    edit_static_playlist,
    playlist_steps,
    validate_playlist_order,
)
from beatneat.automation.playlist_recipe_files import FilePlaylistRecipes
from beatneat.automation.playlist_recovery import (
    close_missing,
    keep_playlist,
    other_entries,
    recovery_options,
    uncertain,
    undo_created,
)
from beatneat.automation.playlist_settlements import PlaylistSettlements
from beatneat.automation.plex_playlist_hold import require_free
from beatneat.automation.plex_playlist_operations import _APPLY_LOCK, playlist_writer
from beatneat.db.m3u_previews import M3uPreviews
from beatneat.db.plex_arrange_journal import ARRANGE_SOURCE
from beatneat.db.plex_playlist_recipe_repository import (
    PlaylistRecipeRepository,
    SavedPlaylistRecipe,
)
from beatneat.db.plex_repair_journal import (
    PLAYLIST_RECIPE_SPEC,
    JournalEntry,
    NewJournalEvent,
    RepairJournal,
    validate_hex_id,
)
from beatneat.domain.playlist_arrange import order_stays
from beatneat.domain.playlist_source_filters import PlaylistLibraryScope, PlaylistReviewScope
from beatneat.domain.plex_playlist_recipe import (
    AXIS_RANGE_INFORMATIONAL,
    PlaylistRecipeInput,
    PlexTrackKeys,
)
from beatneat.ui.messages_tools_plex import PLAYLIST_ADD_UNCONFIRMED

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService


PLAYLIST_TAG_JOB = "plex.playlists.tags.read"
# 0.9.7: the ID a preview of unsaved rules plans with (never stored, never returned).
_UNSAVED_RECIPE_ID = "0" * 32


def _ignore_progress(_message: str) -> None:
    pass


def _write_directly(_message: str) -> bool:
    return True


def _never() -> bool:
    return False


class _Stopped(Exception):
    """The caller no longer wants this plan; nothing was written."""


@dataclass(frozen=True, slots=True)
class _Lookups:
    """How a plan asks Plex for its tracks. Every folder costs Plex a pass over all its files."""

    is_cancelled: Callable[[], bool] = _never
    position: Callable[[int, int, str], None] | None = None
    # Called with the number of requests before the first one is sent (the page waits then).
    before: Callable[[int], None] | None = None
    kept: PlexTrackKeys | None = None

    def go_on(self) -> None:
        if self.is_cancelled():
            raise _Stopped


def _cancelled() -> dict[str, str]:
    return {"status": "cancelled", "message": "Cancelled before writing any playlist change."}


@dataclass(frozen=True, slots=True)
class _Plan:
    recipe: SavedPlaylistRecipe
    client: PlexClient
    machine: str
    scope: str
    playlist: PlexPlaylist | None
    before: tuple[PlexPlaylistItem, ...]
    after: tuple[str, ...]
    report: dict[str, Any]


def _order(items: tuple[PlexPlaylistItem, ...]) -> tuple[str, ...]:
    return tuple(item.rating_key for item in items)


def _identity(items: Items) -> str:
    return plan_digest(
        [(row.rating_key, row.playlist_item_id, row.guid, row.file_paths) for row in items]
    )


class PlexPlaylistRecipes:
    def __init__(self, service: AutomationService) -> None:
        self.service = service
        self.recipes = PlaylistRecipeRepository(service.session_factory)
        self.journal = RepairJournal(service.session_factory, PLAYLIST_RECIPE_SPEC)
        self.file_recipes = FilePlaylistRecipes(service, self.recipes)

    def listing(
        self, limit: int = 100, include_targets: bool = False, recipe_id: str | None = None
    ) -> dict[str, Any]:
        """The recipes and the newest changes, or (0.9.9) the newest changes of one recipe."""

        change_limit = min(limit, 50)
        entries = (
            self.journal.entries(self._newest_changes(change_limit))
            if recipe_id is None
            else self.journal.entries(self._changes_of(recipe_id, change_limit))
        )
        changes = [
            *(
                {
                    **entry.document(),
                    "recovery": recovery_options(entry),
                    "unconfirmed_add": uncertain(entry),
                }
                for entry in entries
                if entry.started.get("source") not in {"recovery", "repair_backup"}
            ),
            *self.file_recipes.changes(change_limit, recipe_id),
        ]
        changes.sort(key=lambda item: item["updated_at"], reverse=True)
        result: dict[str, Any] = {
            "recipes": [
                {"recipe_id": recipe.recipe_id, **recipe.data.model_dump(mode="json")}
                for recipe in self.recipes.listing(limit)
            ],
            "changes": changes[:change_limit],
        }
        if include_targets:
            result["recoveries"] = self.service._plex_playlists().recovery_rows()
            settings = self.service._settings()
            mappings = settings.media_server_navidrome.mappings
            result["music_folder"] = settings.plex_windows_root or ""
            result["file_destination_available"] = bool(mappings)
            if len(mappings) == 1:
                result["default_file_folder"] = mappings[0].local_root
            with self.service.session_factory() as session:
                root = settings.plex_windows_root
                counts = rule_counts(session, Path(root) if root else None)
                result["rule_counts"] = counts
                result["decades"] = sorted(int(year) for year in counts["decade"])
            result["targets"] = []
            if settings.plex_enabled or not mappings:
                try:
                    settings, client, _ = self.service._configured_plex()
                    self._server(client)
                    result["targets"] = [
                        asdict(playlist) for playlist in client.list_static_audio_playlists()
                    ]
                    if hasattr(client, "list_playlists"):
                        result["targets"].extend(
                            asdict(item) for item in client.list_playlists() if item.smart
                        )
                except (PlexIntegrationError, ValueError, OSError):
                    if not mappings and not result["recoveries"]:
                        raise
                    result["plex_targets_unavailable"] = True
        return result

    def _newest_changes(self, limit: int) -> list[str]:
        """0.9.11: without those of the Playlists page, which has its own list of them."""

        with self.service.session_factory() as session:
            return [
                str(edit_id)
                for edit_id in session.scalars(
                    text("""
                SELECT event.edit_id FROM plex_playlist_recipe_events event
                JOIN plex_playlist_recipe_events start
                  ON start.edit_id = event.edit_id AND start.event_index = 1
                WHERE COALESCE(json_extract(start.payload_document, '$.details.source'), '')
                      NOT IN ('arrange', 'arrange_look')
                GROUP BY event.edit_id ORDER BY MAX(event.sequence) DESC LIMIT :limit
            """),
                    {"limit": limit},
                )
            ]

    def _changes_of(self, recipe_id: str, limit: int) -> list[str]:
        """The newest changes a recipe made in Plex, however many others came after them."""

        validate_hex_id(recipe_id, "The playlist recipe ID")
        with self.service.session_factory() as session:
            return [
                str(edit_id)
                for edit_id in session.scalars(
                    text("""
                SELECT edit_id FROM plex_playlist_recipe_events
                WHERE event_type = 'STARTED'
                  AND json_extract(payload_document, '$.details.recipe_id') = :recipe
                ORDER BY sequence DESC LIMIT :limit
            """),
                    {"recipe": recipe_id, "limit": limit},
                )
            ]

    def save(self, recipe: dict[str, Any], recipe_id: str | None = None) -> dict[str, Any]:
        value = self.recipes.save(PlaylistRecipeInput.model_validate(recipe), recipe_id)
        return {"recipe_id": value.recipe_id, **value.data.model_dump(mode="json")}

    def preview_delete(
        self,
        recipe_id: str,
        *,
        progress: Callable[[str], None] = _ignore_progress,
        begin_write: Callable[[str], bool] = _write_directly,
    ) -> dict[str, Any]:
        progress("Reading the playlist recipe.")
        recipe = self.recipes.get(recipe_id)
        confirmation_id = self._delete_confirmation(recipe, uuid4().hex)
        if not begin_write("Saving the deletion preview."):
            return _cancelled()
        self.recipes.issue_preview(recipe_id, confirmation_id)
        return {
            "recipe_id": recipe_id,
            **recipe.data.model_dump(mode="json"),
            "confirmation_id": confirmation_id,
        }

    def delete(
        self,
        recipe_id: str,
        confirmation_id: str,
        *,
        progress: Callable[[str], None] = _ignore_progress,
        begin_write: Callable[[str], bool] = _write_directly,
    ) -> dict[str, Any]:
        progress("Checking the recipe deletion confirmation.")
        with _APPLY_LOCK:
            recipe = self.recipes.get(recipe_id)
            nonce = confirmation_id.partition(".")[0]
            validate_hex_id(nonce, "The recipe deletion confirmation nonce")
            if confirmation_id != self._delete_confirmation(recipe, nonce):
                raise ValueError("The recipe deletion preview is stale. Preview it again.")
            if not begin_write("Deleting the playlist recipe."):
                return _cancelled()
            if not self.recipes.delete_confirmed(recipe, confirmation_id):
                raise ValueError("The issued recipe deletion preview was replaced or expired.")
        return {"recipe_id": recipe_id, "status": "deleted"}

    @staticmethod
    def _delete_confirmation(recipe: SavedPlaylistRecipe, nonce: str) -> str:
        digest = plan_digest(
            ("delete recipe", recipe.recipe_id, recipe.data.model_dump(mode="json"))
        )
        return f"{nonce}.{digest}"

    def preview(
        self,
        recipe_id: str | None = None,
        *,
        recipe: dict[str, Any] | None = None,
        progress: Callable[[str], None] = _ignore_progress,
        begin_write: Callable[[str], bool] = _write_directly,
        is_cancelled: Callable[[], bool] = _never,
        position: Callable[[int, int, str], None] | None = None,
        before_lookups: Callable[[int], None] | None = None,
        track_keys: PlexTrackKeys | None = None,
    ) -> dict[str, Any]:
        """The saved recipe's preview with its one-use confirmation, or (0.9.7) a look at the
        editor's unsaved ``recipe``: the same orders and counts, with nothing saved and no
        confirmation (Apply needs the saved recipe's own preview). With both, ``recipe`` holds
        unsaved edits of the saved recipe ``recipe_id``, planned as that recipe (its playlist
        file is its own last verified output).

        0.9.9: ``is_cancelled`` ends it before the next request to Plex. ``before_lookups`` and
        ``track_keys`` (``_Lookups``) serve only the look at unsaved rules."""

        progress("Preparing the playlist preview.")
        try:
            if recipe is not None:
                return self._preview_unsaved(
                    PlaylistRecipeInput.model_validate(recipe),
                    recipe_id,
                    _Lookups(is_cancelled, position, before_lookups, track_keys),
                )
            if recipe_id is None:
                raise ValueError("Preview a saved recipe ID, unsaved rules, or both.")
            return self._preview_saved(recipe_id, begin_write, _Lookups(is_cancelled, position))
        except _Stopped:
            return _cancelled()

    def _preview_unsaved(
        self, data: PlaylistRecipeInput, recipe_id: str | None, lookups: _Lookups
    ) -> dict[str, Any]:
        """0.9.7: read only. Nothing is stored, so nothing can be confirmed from it."""

        if recipe_id is not None:
            self.recipes.get(recipe_id)  # the saved recipe being edited
        # Without a saved recipe, a placeholder ID the file plan accepts; no recipe or preview
        # row is written for either.
        draft = SavedPlaylistRecipe(recipe_id or _UNSAVED_RECIPE_ID, data, data.model_dump_json())
        if data.file_path is not None:
            report = self.file_recipes.look(draft)
        else:
            report = self._plan(draft.recipe_id, recipe=draft, lookups=lookups).report
        return {**report, "recipe_id": recipe_id, "unsaved": True, "confirmation_id": None}

    def _preview_saved(
        self, recipe_id: str, begin_write: Callable[[str], bool], lookups: _Lookups
    ) -> dict[str, Any]:
        recipe = self.recipes.get(recipe_id)
        if recipe.data.file_path is not None:
            return self.file_recipes.preview(recipe, begin_write)
        plan = self._plan(recipe_id, recipe=recipe, lookups=lookups)
        nonce = uuid4().hex
        confirmation = None
        if plan.report["status"] == "ready":
            confirmation = self._confirmation(plan, nonce)
            if not begin_write("Saving the playlist preview."):
                return _cancelled()
            self.recipes.issue_preview(recipe_id, confirmation)
        return {**plan.report, "confirmation_id": confirmation}

    def execute(
        self,
        recipe_id: str,
        confirmation_id: str,
        *,
        progress: Callable[[str], None] = _ignore_progress,
        begin_write: Callable[[str], bool] = _write_directly,
        position: Callable[[int, int, str], None] | None = None,
        is_cancelled: Callable[[], bool] = _never,
        allow_stop: Callable[[], None] | None = None,
    ) -> dict[str, Any]:
        progress("Checking the confirmed playlist.")
        nonce, separator, supplied = confirmation_id.partition(".")
        validate_hex_id(nonce, "The playlist confirmation nonce")
        if not separator or len(supplied) != 64:
            raise ValueError("Preview the playlist before confirming its exact contents.")
        recipe = self.recipes.get(recipe_id)
        if recipe.data.file_path is not None:
            with _APPLY_LOCK:
                return self.file_recipes.execute(recipe, confirmation_id, begin_write)
        try:
            with self._locked_plan(recipe_id, _Lookups(is_cancelled, position)) as plan:
                return self._execute_plan(
                    plan,
                    confirmation_id,
                    nonce,
                    supplied,
                    progress,
                    begin_write,
                    position,
                    is_cancelled,
                    allow_stop,
                )
        except _Stopped:
            return _cancelled()

    def _execute_plan(
        self,
        plan: _Plan,
        confirmation_id: str,
        nonce: str,
        supplied: str,
        progress: Callable[[str], None],
        begin_write: Callable[[str], bool],
        position: Callable[[int, int, str], None] | None,
        is_cancelled: Callable[[], bool],
        allow_stop: Callable[[], None] | None,
    ) -> dict[str, Any]:
        recipe_id = plan.recipe.recipe_id
        if plan.report["status"] != "ready" or confirmation_id != self._confirmation(plan, nonce):
            raise ValueError("The playlist preview is stale. Make a fresh preview.")
        if not begin_write("Writing the confirmed playlist."):
            return _cancelled()
        if not self.recipes.consume_preview(plan.recipe, confirmation_id):
            raise ValueError("The issued playlist preview was replaced, consumed or expired.")
        change_id = nonce
        target = plan.playlist
        before = _order(plan.before)
        paged = max(len(before), len(plan.after)) > MAX_STATIC_PLAYLIST_ITEMS
        if paged and allow_stop:
            allow_stop()
        started: dict[str, Any] = {
            "recipe_id": recipe_id,
            "playlist_key": target.rating_key if target else None,
            "title": target.title if target else plan.recipe.data.name,
            "entry_receipts": True,
            "before_ids": [row.playlist_item_id for row in plan.before] if not paged else (),
            "before_order": before if not paged else (),
            "before_count": len(before),
            "before_digest": _identity(plan.before),
            "after_count": len(plan.after),
            "after_order": plan.after if not paged else (),
            "paged": paged,
            "backup_digest": plan_digest(before),
            "backup_ids_digest": plan_digest([row.playlist_item_id for row in plan.before]),
            "created": target is None,
            "plan_digest": supplied,
        }
        if paged and before:
            events = [
                NewJournalEvent(
                    change_id, "STARTED", change_id, plan.scope, "Plex playlist started", started
                )
            ]
            events.extend(
                NewJournalEvent(
                    change_id,
                    "EDIT_STEP",
                    change_id,
                    plan.scope,
                    "Saving the old playlist order",
                    {
                        "playlist_key": started["playlist_key"],
                        "before_digest": started["before_digest"],
                        "backup": before[start : start + 1000],
                        "before_ids": [
                            row.playlist_item_id for row in plan.before[start : start + 1000]
                        ],
                    },
                )
                for start in range(0, len(before), 1000)
            )
            try:
                self.journal.append_many(events)
            except IntegrityError as exc:
                raise ValueError("Another playlist change needs attention first.") from exc
            if self._backup(change_id, started) != before:
                raise ValueError("The saved playlist order could not be checked.")
        else:
            self._record(change_id, plan.scope, "STARTED", started)
        try:
            if target is None:
                target = plan.client.create_static_audio_playlist(plan.recipe.data.name)
                self._record(
                    change_id,
                    plan.scope,
                    "CREATED",
                    {
                        "playlist_key": target.rating_key,
                        "title": target.title,
                    },
                )
                self._require_target(plan.client, target.rating_key, target.title)
            applied = self._write(
                plan.client,
                plan.machine,
                plan.scope,
                change_id,
                target,
                plan.before,
                plan.after,
                undo=False,
                progress=progress,
                position=position,
                is_cancelled=is_cancelled,
            )
            self._require_target(plan.client, target.rating_key, target.title)
            self._record(
                change_id,
                plan.scope,
                "EDITED",
                {
                    "playlist_key": target.rating_key,
                    "title": target.title,
                    "after_digest": _identity(applied),
                },
            )
        except PlaylistStopped:
            return {
                "status": "stopped",
                "change_id": change_id,
                "playlist_key": target.rating_key if target else None,
            }
        except PlexIntegrationError as exc:
            raise ValueError(
                f"Plex playlist change {change_id} was interrupted. Open its change history."
            ) from exc
        bound = self.recipes.bind_if_current(plan.recipe, target.rating_key)
        return {
            "status": "applied",
            "change_id": change_id,
            "playlist_key": target.rating_key,
            "tracks": len(applied),
            "recipe_bound": bound,
        }

    def _backup(self, change_id: str, started: dict[str, Any]) -> tuple[str, ...]:
        if not started.get("paged"):
            return tuple(started["before_order"])
        parts = [
            event.details for event in self.journal.events(change_id) if "backup" in event.details
        ]
        order = tuple(key for part in parts for key in part["backup"])
        ids = [value for part in parts for value in part.get("before_ids", ())]
        if (
            len(order) != started["before_count"]
            or plan_digest(order) != started["backup_digest"]
            or (
                "backup_ids_digest" in started
                and (len(ids) != len(order) or plan_digest(ids) != started["backup_ids_digest"])
            )
        ):
            raise ValueError("The saved playlist order is incomplete. Nothing was changed.")
        return order

    def undo(
        self,
        change_id: str,
        *,
        mode: str = "undo",
        confirmation_id: str | None = None,
        progress: Callable[[str], None] = _ignore_progress,
        begin_write: Callable[[str], bool] = _write_directly,
        position: Callable[[int, int, str], None] | None = None,
        is_cancelled: Callable[[], bool] = _never,
        allow_stop: Callable[[], None] | None = None,
    ) -> dict[str, Any]:
        progress("Checking the playlist for Undo.")
        with _APPLY_LOCK:
            if self.file_recipes.files.store.transaction(change_id):
                if mode != "undo" or confirmation_id is not None:
                    raise ValueError("Use Undo for a playlist file.")
                return self.file_recipes.undo(change_id, begin_write)
            entry = self.journal.entry(change_id)
            if entry is None or entry.state in {"UNDONE", "ABANDONED"}:
                raise ValueError("This Plex playlist change has no available Undo.")
            if entry.started.get("source") == ARRANGE_SOURCE:
                raise ValueError("Undo or finish this change on the Playlists page.")
            if entry.started.get("source") in {"recovery", "repair_backup"}:
                raise ValueError(PLAYLIST_ADD_UNCONFIRMED.text)
            if entry.started.get("source") == "m3u":
                raise ValueError("Use the M3U playlist Undo to check this playlist's details.")
            _, client, _ = self.service._configured_plex()
            machine, scope = self._server(client)
            if entry.scope != scope:
                raise ValueError("This playlist change belongs to another Plex connection.")
            if mode != "undo" or confirmation_id is not None:
                with playlist_writer(
                    self.service, "plex.playlists.recipes.undo", "Playlist recovery"
                ):
                    return keep_playlist(
                        self.journal,
                        entry,
                        M3uPreviews(self.service.session_factory),
                        mode,
                        confirmation_id,
                        begin_write,
                    )
            if entry.state == "STARTED":
                if not begin_write("Closing the interrupted playlist change."):
                    return _cancelled()
                self._record(
                    change_id,
                    scope,
                    "ABANDONED",
                    {
                        "check_new_playlist_in_plex": bool(entry.started["created"]),
                    },
                )
                return {
                    "status": "abandoned",
                    "change_id": change_id,
                    "check_new_playlist_in_plex": bool(entry.started["created"]),
                }

            playlist_key = str(entry.outcome.get("playlist_key") or entry.started["playlist_key"])
            title = str(entry.started["title"])
            created = bool(entry.started["created"])
            playlist = self._find(client, playlist_key)
            if playlist is None:
                result = close_missing(
                    self.journal, entry, client, playlist_key, self._server, begin_write
                )
                if created and result["status"] in {"gone", "undone"}:
                    self._unbind_created(entry, playlist_key)
                return result
            if playlist.title != title:
                raise ValueError(
                    "The playlist identity changed. Undo left the current playlist alone."
                )
            require_free(self.service.session_factory, client, playlist_key)
            current = client.list_playlist_items(playlist_key)
            keep = created and other_entries(self.journal, entry, current)
            if not created and uncertain(entry):
                raise ValueError(PLAYLIST_ADD_UNCONFIRMED.text)
            if not keep and not _recorded_order(entry, current):
                raise ValueError(
                    "The playlist has since changed. Undo left the current playlist alone."
                )
            before = self._backup(change_id, dict(entry.started))
            self._require_available(client, before)
            if not begin_write("Writing the playlist Undo."):
                return _cancelled()
            if created:
                result = undo_created(
                    self.journal,
                    entry,
                    client,
                    playlist_key,
                    current,
                    keep=keep,
                    check=lambda: self._require_target(client, playlist_key, title),
                    server=self._server,
                    details={"before_digest": _identity(current)},
                )
                self._unbind_created(entry, playlist_key)
                return result
            self._record(
                change_id,
                scope,
                "UNDO_STARTED",
                {
                    "playlist_key": playlist_key,
                    "before_digest": _identity(current),
                    "delete_started": created,
                },
            )
            if entry.started.get("paged") and allow_stop:
                allow_stop()
            try:
                self._write(
                    client,
                    machine,
                    scope,
                    change_id,
                    playlist,
                    current,
                    before,
                    undo=True,
                    progress=progress,
                    position=position,
                    is_cancelled=is_cancelled,
                )
            except PlaylistStopped:
                return {"status": "stopped", "change_id": change_id}
            self._require_target(client, playlist_key, title)
            self._record(change_id, scope, "UNDONE", {"playlist_key": playlist_key})
        return {"status": "undone", "change_id": change_id}

    @contextmanager
    def _locked_plan(self, recipe_id: str, lookups: _Lookups) -> Iterator[_Plan]:
        """Rebuild Review outside the Plex lock, then recheck only the selected basis."""
        recipe = self.recipes.get(recipe_id)
        rule = recipe.data.rule
        if rule is None or not isinstance(rule.source_filter, PlaylistReviewScope):
            with _APPLY_LOCK:
                yield self._plan(recipe_id, recipe=recipe, lookups=lookups)
            return

        settings, _client, _mapper = self.service._configured_plex()
        root = Path(cast("str", settings.plex_windows_root))
        include_low_confidence = settings.mood_playlist_include_low_confidence
        # Explicit BEGIN keeps all SELECTs on the same SQLite snapshot. Commits can
        # continue in WAL mode, and the snapshot is released before acquiring the Plex lock.
        with self.service.session_factory() as session:
            session.connection().exec_driver_sql("BEGIN")
            inputs = playlist_review_inputs(session)
            selection = select_playlist_tracks(
                session, recipe.data, root, include_low_confidence=include_low_confidence
            )
            basis = selected_review_playlist_basis(
                session, recipe.data, selection, include_low_confidence=include_low_confidence
            )

        with _APPLY_LOCK:
            plan = self._plan(recipe_id, recipe=recipe, selection=selection, lookups=lookups)
            with self.service.session_factory() as session:
                session.connection().exec_driver_sql("BEGIN")
                current_inputs = playlist_review_inputs(session)
                current_basis = selected_review_playlist_basis(
                    session, recipe.data, selection, include_low_confidence=include_low_confidence
                )
            if current_inputs != inputs or current_basis != basis:
                raise ValueError("The playlist preview is stale. Make a fresh preview.")
            yield plan

    def _plan(
        self,
        recipe_id: str,
        *,
        recipe: SavedPlaylistRecipe | None = None,
        selection: PlaylistSelection | None = None,
        lookups: _Lookups | None = None,
    ) -> _Plan:
        lookups = lookups or _Lookups()
        recipe = self.recipes.get(recipe_id) if recipe is None else recipe
        settings, client, mapper = self.service._configured_plex()
        root = Path(cast("str", settings.plex_windows_root))
        rule = recipe.data.rule
        has_range = rule is not None and (
            rule.energy_range is not None or rule.valence_range is not None
        )
        include_low_confidence = settings.mood_playlist_include_low_confidence
        library_source = rule.source_filter if rule is not None else None
        plex_source = None
        if (
            isinstance(library_source, PlaylistLibraryScope)
            and library_source.filter.browse.plex != "any"
        ):
            from beatneat.automation.duplicate_plex_refresh import library_plex_source

            plex_source = library_plex_source(self.service._settings(), self.service.paths.data_dir)
        if selection is None:
            with self.service.session_factory() as session:
                selection = select_playlist_tracks(
                    session,
                    recipe.data,
                    root,
                    include_low_confidence=include_low_confidence,
                    plex_source=plex_source,
                )
        axis_coverage: dict[str, int | bool | str] = {}
        if rule is not None:
            if rule.energy not in (None, "Unknown"):
                axis_coverage["unknown_energy"] = selection.unknown_energy
            if rule.valence not in (None, "Unknown"):
                axis_coverage["unknown_valence"] = selection.unknown_valence
            if rule.energy_range is not None:
                axis_coverage["unmeasured_energy"] = selection.unknown_energy
            if rule.valence_range is not None:
                axis_coverage["unmeasured_valence"] = selection.unknown_valence
            if has_range:
                axis_coverage["axis_range_note"] = AXIS_RANGE_INFORMATIONAL
            if has_range or rule.order == "key_and_energy":
                axis_coverage["include_low_confidence_scores"] = include_low_confidence
        if selection.unindexed or selection.too_many:
            reason = (
                "Read BPM, key and mood tags before this recipe can confirm every match."
                if selection.unindexed
                else "The recipe matches more songs than Plex can check in one list."
            )
            return _Plan(
                recipe,
                client,
                "",
                "",
                None,
                (),
                (),
                {
                    "status": "blocked",
                    "reason": reason,
                    "match_count": selection.match_count,
                    "kept_count": 0,
                    "unindexed": selection.unindexed,
                    **axis_coverage,
                    "read_tags_operation": PLAYLIST_TAG_JOB if selection.unindexed else None,
                },
            )
        lookups.go_on()
        machine, scope = self._server(client)
        playlist = None
        playlists = client.list_static_audio_playlists()
        if key := recipe.data.playlist_key:
            if key in PlaylistSettlements(self.service).blocked(machine, client.server_url):
                raise ValueError(PLAYLIST_ADD_UNCONFIRMED.text)
            playlist = next(
                (candidate for candidate in playlists if candidate.rating_key == key), None
            )
            if playlist is None:
                raise ValueError(
                    f"{recipe.data.name} is no longer available in Plex. "
                    "Choose another playlist or make a new one."
                )
            if (
                not recipe.data.review_existing
                and not settings.plex_playlist_refresh_existing
                and not self._owned(scope, playlist)
            ):
                raise ValueError("Refreshing playlists created in Plex is off in Settings.")
            require_free(self.service.session_factory, client, key)
        elif any(
            candidate.title.casefold() == recipe.data.name.casefold() for candidate in playlists
        ):
            raise ValueError("A Plex playlist already has that name. Choose it by its exact ID.")
        before = client.list_playlist_items(playlist.rating_key) if playlist else ()
        if playlist is not None and playlist.leaf_count not in {None, len(before)}:
            raise PlexIntegrationError("Plex returned an incomplete or changing playlist order.")
        try:
            validate_playlist_order(_order(before), recipe=True)
        except RepeatedPlaylistTracks as error:
            # Only repeats already in the destination can be fixed by Playlist repeats.
            # An invalid proposed order is still refused separately below.
            if playlist is None:
                raise
            return _Plan(
                recipe,
                client,
                machine,
                scope,
                playlist,
                before,
                (),
                {
                    "status": "blocked",
                    "reason": "Take the repeats out of this playlist first.",
                    "playlist_key": playlist.rating_key,
                    "name": playlist.title,
                    "mode": "refresh",
                    "repeated_songs": error.songs,
                    "extra_entries": error.extras,
                    "match_count": selection.match_count,
                    "kept_count": 0,
                    "unindexed": 0,
                    **axis_coverage,
                },
            )
        lookups.go_on()
        resolved = self._resolve(
            client, mapper, cast("str", settings.plex_library_key), selection, scope, lookups
        )
        proposed, skipped = [], []
        after_keys = []
        for index, (matches, row) in enumerate(zip(resolved, selection.tracks, strict=True)):
            document: dict[str, Any] = {
                "id": row.id,
                "path": row.path,
                "title": row.title,
                "artist": row.artist,
                "album": row.album,
            }
            if len(matches) != 1:
                skipped.append({**document, "reason": "ambiguous" if matches else "missing"})
                continue
            key = next(iter(matches))
            after_keys.append(key)
            if selection.order_summary is not None:
                document.update(selection.order_facts[index].document())
            if selection.tempos:
                document["bpm"] = selection.tempos[index]
            proposed.append({"rating_key": key, **document})
        after = tuple(after_keys)
        validate_playlist_order(after, recipe=True)
        status = "unchanged" if playlist is not None and after == _order(before) else "ready"
        if skipped and not after:
            status = "blocked"
        if status == "ready":
            wanted = set(after)
            self._require_available(
                client, tuple(key for key in _order(before) if key not in wanted)
            )
        ordering: dict[str, Any] = {}
        if selection.order_summary is not None:
            ordering = {
                "order_summary": asdict(selection.order_summary),
                "omitted_tracks": selection.omitted_tracks,
                "missing_order_tags": selection.missing_order_tags,
                # 0.8.64: tracks ordered by a BPM or key measured from the audio (no such tag).
                "measured_order_facts": selection.measured_order_facts,
                "read_tags_operation": PLAYLIST_TAG_JOB if selection.missing_order_tags else None,
            }
        if selection.tempos:
            ordering["missing_bpm"] = sum(row["bpm"] is None for row in proposed)
        if skipped:
            ordering["unmatched"] = skipped
        sort = recipe.data.sort
        if playlist is not None and sort is not None and sort.field == "random":
            # Drawn anew, or (once) drawn before 0.9.9: songs that stay change places as well.
            ordering["new_random_order"] = not order_stays(_order(before), after)
        return _Plan(
            recipe,
            client,
            machine,
            scope,
            playlist,
            before,
            after,
            {
                "status": status,
                "recipe_id": recipe_id,
                "playlist_key": playlist.rating_key if playlist else None,
                "name": playlist.title if playlist else recipe.data.name,
                "mode": "refresh" if playlist else "create",
                "unindexed": 0,
                **axis_coverage,
                "before": [
                    {"rating_key": row.rating_key, "title": row.title, "artist": row.artist}
                    for row in before
                ],
                "after": proposed,
                "skipped": skipped,
                "match_count": selection.match_count,
                "kept_count": len(after),
                **selection.tempo_offer(),
                **ordering,
            },
        )

    def _write(
        self,
        client: PlexClient,
        machine: str,
        scope: str,
        change_id: str,
        playlist: PlexPlaylist,
        before: tuple[PlexPlaylistItem, ...],
        after: tuple[str, ...],
        *,
        undo: bool,
        progress: Callable[[str], None],
        position: Callable[[int, int, str], None] | None,
        is_cancelled: Callable[[], bool],
    ) -> tuple[PlexPlaylistItem, ...]:
        paged = max(len(before), len(after)) > MAX_STATIC_PLAYLIST_ITEMS
        steps = playlist_steps(before, after) if paged and before else None
        if paged and (steps is None or steps.total > SINGLE_LIMIT):

            def count(expected: int) -> None:
                target = self._find(client, playlist.rating_key)
                if (
                    target is None
                    or target.title != playlist.title
                    or target.leaf_count != expected
                ):
                    raise PlexIntegrationError(
                        "Plex did not confirm the playlist name and song count."
                    )

            def save(part: dict[str, Any]) -> None:
                self._record(
                    change_id,
                    scope,
                    "UNDO_STEP" if undo else "EDIT_STEP",
                    {"playlist_key": playlist.rating_key, **part},
                )

            return refill(
                client,
                playlist.rating_key,
                machine,
                before,
                after,
                record=save,
                check_count=count,
                position=position,
                cancelled=is_cancelled,
            )
        edit_number = 0

        def intent(edit: PlaylistEdit) -> None:
            nonlocal edit_number
            if steps is not None:
                if position:
                    position(edit_number, steps.total, "")
                if is_cancelled():
                    raise PlaylistStopped
            edit_number += 1
            if edit.page:
                edit_number += len(edit.page) - 1
            progress(f"Checking and writing playlist edit {edit_number}.")
            self._require_target(client, playlist.rating_key, playlist.title)
            self._record(
                change_id,
                scope,
                "UNDO_STEP" if undo else "EDIT_STEP",
                {
                    "playlist_key": playlist.rating_key,
                    "before_digest": _identity(edit.before),
                    **(
                        {"adding": edit.page or [edit.rating_key]}
                        if edit.kind == "add"
                        else {
                            "after_digest": _identity(
                                tuple(row for row in edit.expected if not isinstance(row, str))
                            )
                        }
                    ),
                },
            )

        def received(edit: PlaylistEdit, items: Items) -> None:
            self._record(
                change_id,
                scope,
                "UNDO_STEP" if undo else "EDIT_STEP",
                {
                    "playlist_key": playlist.rating_key,
                    "after_digest": _identity(items),
                    "added": identities(items[len(edit.before) :]),
                },
            )

        result = edit_static_playlist(
            client,
            playlist.rating_key,
            machine,
            before,
            after,
            intent,
            observed=received,
            steps=steps,
        )
        if steps is not None and position:
            position(steps.total, steps.total, "Checked the complete playlist.")
        return result

    def _record(self, identifier: str, scope: str, state: str, details: dict[str, Any]) -> None:
        try:
            self.journal.append(
                NewJournalEvent(
                    identifier, state, identifier, scope, f"Plex playlist {state.lower()}", details
                )
            )
        except IntegrityError as exc:
            raise ValueError(
                "Another unresolved or consumed playlist change blocks this write."
            ) from exc

    @staticmethod
    def _confirmation(plan: _Plan, nonce: str) -> str:
        digest = plan_digest(
            [
                nonce,
                plan.scope,
                plan.recipe.data.model_dump(mode="json"),
                _identity(plan.before),
                plan.report,
            ]
        )
        return f"{nonce}.{digest}"

    @staticmethod
    def _server(client: PlexClient) -> tuple[str, str]:
        identity = client.status().machine_identifier
        if not identity or identity == "unknown":
            raise ValueError("Plex did not report the server identity.")
        return identity, plan_digest([identity, client.server_url])

    @staticmethod
    def _find(client: PlexClient, key: str) -> PlexPlaylist | None:
        return next(
            (row for row in client.list_static_audio_playlists() if row.rating_key == key), None
        )

    def _require_target(self, client: PlexClient, key: str, title: str) -> None:
        target = self._find(client, key)
        if target is None or target.title != title:
            raise PlexIntegrationError("The exact static audio playlist is no longer visible.")

    def _owned(self, scope: str, playlist: PlexPlaylist) -> bool:
        with self.service.session_factory() as session:
            return bool(
                session.execute(
                    text("""
                SELECT 1 FROM plex_playlist_recipe_events created
                WHERE created.server_scope = :scope AND created.event_type = 'CREATED'
                  AND json_extract(created.payload_document, '$.details.playlist_key') = :key
                  AND json_extract(created.payload_document, '$.details.title') = :title
                  AND NOT EXISTS (
                      SELECT 1 FROM plex_playlist_recipe_events undone
                      WHERE undone.edit_id = created.edit_id AND undone.event_type = 'UNDONE'
                  )
                LIMIT 1
            """),
                    {"scope": scope, "key": playlist.rating_key, "title": playlist.title},
                ).scalar()
            )

    def _unbind_created(self, entry: JournalEntry, playlist_key: str) -> None:
        recipe = self.recipes.find(str(entry.started["recipe_id"]))
        if recipe is not None and recipe.data.playlist_key == playlist_key:
            self.recipes.bind_if_current(recipe, None)

    @staticmethod
    def _resolve(
        client: PlexClient,
        mapper: PlexPathMapper,
        library: str,
        selection: PlaylistSelection,
        scope: str,
        lookups: _Lookups,
    ) -> tuple[frozenset[str], ...]:
        mapped: list[str | None] = []
        paths: dict[str, str] = {}
        duplicate_paths: set[str] = set()
        for index, row in enumerate(selection.tracks):
            if index % 250 == 0:
                lookups.go_on()
            try:
                path = mapper.to_plex(row.path)
            except (PlexIntegrationError, ValueError):
                mapped.append(None)
                continue
            mapped.append(path)
            if path in paths:
                duplicate_paths.add(path)
            paths[path] = row.title
        kept, position = lookups.kept or PlexTrackKeys(), lookups.position
        note = "Finding the songs in Plex."
        found = {path: kept.get((scope, library, *plex_path_match_key(path))) for path in paths}
        asked = {path: title for path, title in paths.items() if found[path] is None}
        if asked:
            whole = len(asked) > 500 and hasattr(client, "iter_track_plays")
            if not whole and lookups.before is not None:
                # One request asks for a whole folder, so an album's songs count once.
                lookups.before(len({PurePosixPath(path).parent for path in asked}))
            candidates: dict[tuple[str, ...], set[str]] = defaultdict(set)
            ambiguous: set[str] = set()
            if whole:
                for page in client.iter_track_plays(
                    library,
                    verify_paths=True,
                    is_cancelled=lookups.is_cancelled,
                    page_progress=None
                    if position is None
                    else lambda done, total: position(done, total, note),
                ):
                    for song in page:
                        for path in song.file_paths:
                            candidates[plex_path_match_key(path)].add(song.rating_key)
            else:
                for track in client.list_tracks_for_paths(
                    library,
                    path_titles=asked,
                    allow_catalog_fallback=False,
                    ambiguous=ambiguous,
                    is_cancelled=lookups.is_cancelled,
                    progress=None
                    if position is None
                    else lambda *at: position(at[0], at[1] or 0, note),
                ):
                    for path in track.file_paths or (track.file_path,):
                        candidates[plex_path_match_key(path)].add(track.rating_key)
            stopped = lookups.is_cancelled()
            for path in asked:
                key = plex_path_match_key(path)
                found[path] = answer = frozenset(
                    {"ambiguous", "multiple"} if path in ambiguous else candidates.get(key, ())
                )
                if answer or not stopped:
                    # A stopped lookup says nothing about the files it did not find.
                    kept.keep((scope, library, *key), answer)
            if stopped:
                raise _Stopped
        return tuple(
            frozenset({"ambiguous", "multiple"})
            if path in duplicate_paths
            else (found[path] or frozenset())
            if path is not None
            else frozenset()
            for path in mapped
        )

    @staticmethod
    def _require_available(client: PlexClient, keys: tuple[str, ...]) -> None:
        for start in range(0, len(keys), 1000):
            part = keys[start : start + 1000]
            if {row.rating_key for row in client.list_tracks_by_rating_keys(part)} != set(part):
                raise ValueError("An existing playlist track cannot be read for verified Undo.")


def _recorded_order(entry: JournalEntry, current: tuple[PlexPlaylistItem, ...]) -> bool:
    if "offset" in entry.outcome:
        return recorded_page(entry.outcome, current)
    before = _identity(current)
    if entry.state == "CREATED":
        return not current
    expected = entry.outcome.get("after_digest")
    if entry.state == "EDITED":
        return isinstance(expected, str) and before == expected
    if before == entry.outcome.get("before_digest"):
        return True
    return isinstance(expected, str) and before == expected
