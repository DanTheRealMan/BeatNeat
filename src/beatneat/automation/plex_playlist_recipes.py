"""Exact previews and explicit Undo for static Plex playlist recipes."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, cast
from uuid import uuid4

from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from beatneat.application.batch_planning import plan_digest
from beatneat.application.playlist_recipe_query import order_stays
from beatneat.application.playlist_review_scope import playlist_review_inputs
from beatneat.application.plex_integration import (
    PlexClient,
    PlexIntegrationError,
    PlexPathMapper,
    PlexPlaylist,
    PlexPlaylistItem,
    plex_path_match_key,
)
from beatneat.application.plex_playlist_selection import (
    PlaylistSelection,
    select_playlist_tracks,
    selected_review_playlist_basis,
)
from beatneat.application.static_plex_playlist import (
    MAX_STATIC_PLAYLIST_ITEMS,
    PlaylistEdit,
    edit_static_playlist,
    validate_playlist_order,
)
from beatneat.automation.playlist_recipe_files import FilePlaylistRecipes
from beatneat.automation.playlist_recovery import (
    close_missing,
    keep_playlist,
    recovery_options,
    remove_verified_playlist,
)
from beatneat.automation.plex_playlist_operations import _APPLY_LOCK, playlist_writer
from beatneat.db.m3u_previews import M3uPreviews
from beatneat.db.models import InventoryRecordModel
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
from beatneat.domain.playlist_source_filters import PlaylistLibraryScope, PlaylistReviewScope
from beatneat.domain.plex_playlist_recipe import (
    AXIS_RANGE_INFORMATIONAL,
    PlaylistRecipeInput,
    PlexTrackKeys,
)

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


def _identity(items: tuple[PlexPlaylistItem | str, ...], *, new_tail: bool = False) -> str:
    pairs = [
        (row, None, None, ())
        if isinstance(row, str)
        else (row.rating_key, row.playlist_item_id, row.guid, row.file_paths)
        for row in items
    ]
    if new_tail and pairs:
        pairs[-1] = (pairs[-1][0], None, None, ())
    return plan_digest(pairs)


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
            self.journal.list_recent(limit=change_limit)
            if recipe_id is None
            else self.journal.entries(self._changes_of(recipe_id, change_limit))
        )
        changes = [
            *({**entry.document(), "recovery": recovery_options(entry)} for entry in entries),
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
            settings = self.service._settings()
            mappings = settings.media_server_navidrome.mappings
            result["file_destination_available"] = bool(mappings)
            if len(mappings) == 1:
                result["default_file_folder"] = mappings[0].local_root
            with self.service.session_factory() as session:
                years = session.scalars(
                    select(InventoryRecordModel.year)
                    .where(
                        InventoryRecordModel.year.between(1000, 9999),
                        InventoryRecordModel.status.in_(("ok", "no_id3")),
                    )
                    .distinct()
                )
                result["decades"] = sorted({year // 10 * 10 for year in years if year is not None})
            result["targets"] = []
            if settings.plex_enabled or not mappings:
                try:
                    settings, client, _ = self.service._configured_plex()
                    _, scope = self._server(client)
                    result["targets"] = [
                        asdict(playlist)
                        for playlist in client.list_static_audio_playlists()
                        if settings.plex_playlist_refresh_existing or self._owned(scope, playlist)
                    ]
                except (PlexIntegrationError, ValueError, OSError):
                    if not mappings:
                        raise
                    result["plex_targets_unavailable"] = True
        return result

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
        with self._locked_plan(recipe_id) as plan:
            if plan.report["status"] != "ready" or confirmation_id != self._confirmation(
                plan, nonce
            ):
                raise ValueError("The playlist preview is stale. Make a fresh preview.")
            if not begin_write("Writing the confirmed playlist."):
                return _cancelled()
            if not self.recipes.consume_preview(plan.recipe, confirmation_id):
                raise ValueError("The issued playlist preview was replaced, consumed or expired.")
            change_id = nonce
            target = plan.playlist
            self._record(
                change_id,
                plan.scope,
                "STARTED",
                {
                    "recipe_id": recipe_id,
                    "playlist_key": target.rating_key if target else None,
                    "title": target.title if target else plan.recipe.data.name,
                    "before_order": _order(plan.before),
                    "before_digest": _identity(plan.before),
                    "after_order": plan.after,
                    "created": target is None,
                    "plan_digest": supplied,
                },
            )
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

    def undo(
        self,
        change_id: str,
        *,
        mode: str = "undo",
        confirmation_id: str | None = None,
        progress: Callable[[str], None] = _ignore_progress,
        begin_write: Callable[[str], bool] = _write_directly,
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
            current = client.list_playlist_items(playlist_key)
            if not _recorded_order(entry, current):
                raise ValueError(
                    "The playlist has since changed. Undo left the current playlist alone."
                )
            before = tuple(cast("list[str]", entry.started["before_order"]))
            self._require_available(client, before)
            if not begin_write("Writing the playlist Undo."):
                return _cancelled()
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
            if created:
                self._require_target(client, playlist_key, title)
                if _identity(client.list_playlist_items(playlist_key)) != _identity(current):
                    raise ValueError("The playlist changed. Undo left the current playlist alone.")
                remove_verified_playlist(client, playlist_key, scope, self._server)
            else:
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
                )
                self._require_target(client, playlist_key, title)
            self._record(change_id, scope, "UNDONE", {"playlist_key": playlist_key})
            if created:
                self._unbind_created(entry, playlist_key)
        return {"status": "undone", "change_id": change_id}

    @contextmanager
    def _locked_plan(self, recipe_id: str) -> Iterator[_Plan]:
        """Rebuild Review outside the Plex lock, then recheck only the selected basis."""
        recipe = self.recipes.get(recipe_id)
        rule = recipe.data.rule
        if rule is None or not isinstance(rule.source_filter, PlaylistReviewScope):
            with _APPLY_LOCK:
                yield self._plan(recipe_id, recipe=recipe)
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
            plan = self._plan(recipe_id, recipe=recipe, selection=selection)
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
                else "The recipe matches more than 500 tracks."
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
            playlist = next(
                (candidate for candidate in playlists if candidate.rating_key == key), None
            )
            if playlist is None:
                raise ValueError("Choose an exact static audio playlist on this Plex server.")
            if not settings.plex_playlist_refresh_existing and not self._owned(scope, playlist):
                raise ValueError("Refreshing playlists created in Plex is off in Settings.")
        elif any(
            candidate.title.casefold() == recipe.data.name.casefold() for candidate in playlists
        ):
            raise ValueError("A Plex playlist already has that name. Choose it by its exact ID.")
        if playlist is not None and (playlist.leaf_count or 0) > MAX_STATIC_PLAYLIST_ITEMS:
            raise ValueError("The current playlist has more than 500 tracks.")
        before = client.list_playlist_items(playlist.rating_key) if playlist else ()
        if playlist is not None and playlist.leaf_count not in {None, len(before)}:
            raise PlexIntegrationError("Plex returned an incomplete or changing playlist order.")
        validate_playlist_order(_order(before))
        lookups.go_on()
        after = self._resolve(
            client, mapper, cast("str", settings.plex_library_key), selection, scope, lookups
        )
        validate_playlist_order(after)
        status = "unchanged" if playlist is not None and after == _order(before) else "ready"
        if status == "ready":
            self._require_available(
                client, tuple(key for key in _order(before) if key not in after)
            )
        proposed = [
            {"rating_key": key, **asdict(row)}
            for key, row in zip(after, selection.tracks, strict=True)
        ]
        ordering: dict[str, Any] = {}
        if selection.order_summary is not None:
            for row, facts in zip(proposed, selection.order_facts, strict=True):
                row.update(facts.document())
            ordering = {
                "order_summary": asdict(selection.order_summary),
                "omitted_tracks": selection.omitted_tracks,
                "missing_order_tags": selection.missing_order_tags,
                # 0.8.64: tracks ordered by a BPM or key measured from the audio (no such tag).
                "measured_order_facts": selection.measured_order_facts,
                "read_tags_operation": PLAYLIST_TAG_JOB if selection.missing_order_tags else None,
            }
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
                "match_count": selection.match_count,
                "kept_count": len(after),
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
    ) -> tuple[PlexPlaylistItem, ...]:
        edit_number = 0

        def intent(edit: PlaylistEdit) -> None:
            nonlocal edit_number
            edit_number += 1
            progress(f"Checking and writing playlist edit {edit_number}.")
            self._require_target(client, playlist.rating_key, playlist.title)
            self._record(
                change_id,
                scope,
                "UNDO_STEP" if undo else "EDIT_STEP",
                {
                    "playlist_key": playlist.rating_key,
                    "before_digest": _identity(edit.before),
                    "after_digest": _identity(edit.expected),
                    "new_tail": edit.kind == "add",
                },
            )

        return edit_static_playlist(client, playlist.rating_key, machine, before, after, intent)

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
    ) -> tuple[str, ...]:
        paths = {mapper.to_plex(row.path): row.title for row in selection.tracks}
        if not paths:
            return ()
        kept, position = lookups.kept or PlexTrackKeys(), lookups.position
        note = "Finding the songs in Plex."
        found = {path: kept.get((scope, library, *plex_path_match_key(path))) for path in paths}
        asked = {path: title for path, title in paths.items() if found[path] is None}
        if asked:
            if lookups.before is not None:
                # One request asks for a whole folder, so an album's songs count once.
                lookups.before(len({PurePosixPath(path).parent for path in asked}))
            candidates: dict[tuple[str, ...], set[str]] = defaultdict(set)
            for row in client.list_tracks_for_paths(
                library,
                path_titles=asked,
                allow_catalog_fallback=False,
                is_cancelled=lookups.is_cancelled,
                progress=None
                if position is None
                else lambda *at: position(at[0], at[1] or 0, note),
            ):
                for path in row.file_paths or (row.file_path,):
                    candidates[plex_path_match_key(path)].add(row.rating_key)
            stopped = lookups.is_cancelled()
            for path in asked:
                key = plex_path_match_key(path)
                found[path] = answer = frozenset(candidates.get(key, ()))
                if answer or not stopped:
                    # A stopped lookup says nothing about the files it did not find.
                    kept.keep((scope, library, *key), answer)
            if stopped:
                raise _Stopped
        chosen: list[str] = []
        for path in paths:
            matches = found[path] or frozenset()
            if len(matches) != 1:
                raise ValueError(
                    "A playlist track has no single exact Plex path match. Sync and preview again."
                )
            chosen.append(next(iter(matches)))
        if len(chosen) != len(selection.tracks):
            raise ValueError("Two Library tracks map to the same Plex path.")
        return tuple(chosen)

    @staticmethod
    def _require_available(client: PlexClient, keys: tuple[str, ...]) -> None:
        if keys and {row.rating_key for row in client.list_tracks_by_rating_keys(keys)} != set(
            keys
        ):
            raise ValueError("An existing playlist track cannot be read for verified Undo.")


def _recorded_order(entry: JournalEntry, current: tuple[PlexPlaylistItem, ...]) -> bool:
    before = _identity(current)
    if entry.state == "CREATED":
        return not current
    expected = entry.outcome.get("after_digest")
    if entry.state == "EDITED":
        return isinstance(expected, str) and before == expected
    if before == entry.outcome.get("before_digest"):
        return True
    return (
        isinstance(expected, str)
        and _identity(current, new_tail=entry.outcome.get("new_tail") is True) == expected
    )
