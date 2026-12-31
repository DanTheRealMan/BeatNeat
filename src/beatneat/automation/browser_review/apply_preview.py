"""Resolve explicit browser selections and project the same manifests desktop Apply uses."""

from __future__ import annotations

import json
import os
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath
from typing import TYPE_CHECKING, Any, Final

from beatneat.application.home_overview import plural
from beatneat.application.library_boundaries import available_mutation_roots
from beatneat.application.metadata_mutation import capture_source_identity
from beatneat.application.mutation_plan import (
    MutationManifest,
    deserialize_mutation_manifest,
    mutation_path_change_kind,
)
from beatneat.application.playlist_file_updates import (
    playlist_documents_need_choice,
    playlist_folder_line,
    search_stopped_early,
)
from beatneat.audio.media import inspect_media
from beatneat.config import UserSettings
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.repositories import RootRepository
from beatneat.db.review_repository import IdentificationReviewRepository, ReviewDecisionTarget
from beatneat.domain.pipeline import ReviewState
from beatneat.domain.release_identity import FIELD_LABELS
from beatneat.domain.review_dates import LEGACY_YEAR_REAPPROVAL

from ..lanes import LaneScope, lane_key
from .apply_authority import ApplyRefused
from .projection import ReviewReadModel

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService
    from beatneat.domain.identification import ReviewQueueItem

MAX_TRACKS: Final = 256
_CHANGED = "One or more selected tracks changed or are held. Refresh Review and select them again."
_DESKTOP = "Open this selection in BeatNeat's desktop to review and apply it."
_FIELDS: Final = {
    "title": "Title",
    "artist": "Artist",
    "album_artist": "Album artist",
    "album": "Album",
    "track_number": "Track number",
    "track_total": "Track total",
    "disc_number": "Disc number",
    "disc_total": "Disc total",
    "date": "Album date",
    "genre": "Genre",
    "composer": "Composer",
    "producer": "Producer",
    "publisher": "Publisher",
}


@dataclass(frozen=True, slots=True)
class BrowserApplyPlan:
    records: tuple[int, ...]
    selections: tuple[ReviewDecisionTarget, ...] = field(repr=False)
    manifests: tuple[MutationManifest, ...] = field(repr=False)
    confirmation: str = field(repr=False)
    source_removal: str | None = field(repr=False)
    # 0.8.65 review: the saved covers the preview showed; the Apply writes only those.
    saved_cover_decisions: tuple[str, ...] = field(default=(), repr=False)

    @property
    def operation(self) -> str:
        return "review.apply.bulk_execute" if len(self.selections) > 1 else "review.apply.execute"

    def scope(self) -> LaneScope:
        paths: set[str] = set()
        for manifest in self.manifests:
            paths.update((str(manifest.source.path), str(manifest.target_path)))
            for move in manifest.companions:
                paths.update((str(move.source.path), str(move.target_path)))
            paths.update(str(edit.path) for edit in manifest.playlist_edits)
        return LaneScope(paths=frozenset(map(lane_key, paths)))

    def arguments(self) -> dict[str, Any]:
        selected = _selection_arguments(self.selections)
        arguments = {**selected, "confirmation_id": self.confirmation}
        if self.source_removal is not None:
            arguments["source_removal_confirmation_id"] = self.source_removal
        arguments["saved_cover_decisions"] = list(self.saved_cover_decisions)
        return arguments


class PreviewPaths:
    """Unambiguous root-relative names for confirmation, or explicitly enabled full paths."""

    def __init__(self, roots: tuple[Path, ...], *, full_paths: bool) -> None:
        self._roots = sorted(roots, key=lambda root: len(root.parts), reverse=True)
        self._counts = Counter(self._key(root.name) for root in roots)
        self._full_paths = full_paths

    @staticmethod
    def _key(name: str) -> str:
        return unicodedata.normalize("NFKC", name).casefold().strip()

    def name(self, path: Path) -> str:
        if self._full_paths:
            return str(path)
        root = next((root for root in self._roots if path.is_relative_to(root)), None)
        if root is None or not self._key(root.name) or self._counts[self._key(root.name)] != 1:
            raise ApplyRefused(f"These locations cannot be told apart in the browser. {_DESKTOP}")
        relative = path.relative_to(root)
        return " / ".join((root.name, *relative.parts))

    def playlist_entry(self, playlist: Path, value: str | None) -> str | None:
        if value is None:
            return None
        if self._full_paths:
            return value
        path = Path(value)
        if not path.is_absolute() and (PureWindowsPath(value).drive or "://" in value):
            raise ApplyRefused(
                f"These playlist locations cannot be shown in the browser. {_DESKTOP}"
            )
        return self.name(Path(os.path.abspath(playlist.parent / path)))


class BrowserApplyPreview:
    """Read-only preview from current, ordered approvals and the canonical shared planner."""

    def __init__(self, service: AutomationService, model: ReviewReadModel) -> None:
        self._service = service
        self._model = model

    def _selection(self, records: tuple[int, ...]) -> tuple[ReviewDecisionTarget, ...]:
        found = self._model.rows_for(records)
        selected = []
        for record in records:
            item = found.get(record)
            if item is not None and item.needs_date_reapproval:
                raise ApplyRefused(LEGACY_YEAR_REAPPROVAL)
            if item is None or not _can_apply(item):
                raise ApplyRefused(_CHANGED)
            selected.append(ReviewDecisionTarget(Path(item.path), item.top_candidate_id))
        if len({entry.path for entry in selected}) != len(selected):
            raise ApplyRefused(_CHANGED)
        return tuple(selected)

    def _decisions(self, selections: tuple[ReviewDecisionTarget, ...]) -> tuple[str, ...]:
        with self._model.reads() as db:
            approvals = IdentificationReviewRepository(db).get_approved_decisions(selections)
        if len(approvals) != len(selections):
            raise ApplyRefused(_CHANGED)
        return tuple(approvals[item.candidate_id].id for item in selections)

    def recheck(self, plan: BrowserApplyPlan) -> None:
        if self._selection(plan.records) != plan.selections or self._decisions(
            plan.selections
        ) != tuple(manifest.decision_id for manifest in plan.manifests):
            raise ApplyRefused(_CHANGED)

    def rebuild(self, records: tuple[int, ...], settings: UserSettings) -> BrowserApplyPlan:
        plan, _ = self.prepare([self._model.refs.row(record) for record in records], settings)
        return plan

    def prepare(
        self, refs: object, settings: UserSettings
    ) -> tuple[BrowserApplyPlan, dict[str, Any]]:
        if (
            not isinstance(refs, list)
            or not 1 <= len(refs) <= MAX_TRACKS
            or not all(isinstance(ref, str) for ref in refs)
            or len(set(refs)) != len(refs)
        ):
            raise ApplyRefused(f"Select 1 to {MAX_TRACKS} different approved tracks.")
        records = tuple(self._model.refs.row_id(ref) for ref in refs)
        if len(set(records)) != len(records):
            raise ApplyRefused("Select different approved tracks.")
        selected = self._selection(records)
        decisions = self._decisions(selected)
        single = len(selected) == 1
        operation = "review.apply.preview" if single else "review.apply.bulk_preview"
        try:
            preview = self._service.invoke(operation, _selection_arguments(selected))
        except (OSError, ValueError) as error:
            raise ApplyRefused(f"These files could not be previewed. {_DESKTOP}") from error
        refusal = preview.get("write_refusal")
        if isinstance(refusal, dict) and refusal.get("reason") == "review_date_reapproval":
            raise ApplyRefused(LEGACY_YEAR_REAPPROVAL)
        # 0.9.10: an approval that holds another spelling than your own pick says so.
        for refused in (refusal, *(preview.get("refused") or ())):
            if isinstance(refused, dict) and refused.get("reason") == "artist_pick_reapproval":
                raise ApplyRefused(str(refused["message"]))
        if preview.get("writable") is False or preview.get("refused"):
            raise ApplyRefused(_CHANGED)
        problems = preview.get("playlist_problems") or ()
        # 0.8.64: a library folder the search could not look in asks for no choice; the Apply
        # goes on and the preview says so (``playlist_notice``).
        if playlist_documents_need_choice(problems) or preview.get(
            "playlist_exception_confirmation_id"
        ):
            raise ApplyRefused(f"A playlist needs a separate choice. {_DESKTOP}")
        if preview.get("path_change_hold") or preview.get("path_change_holds"):
            raise ApplyRefused(f"A planned move needs attention. {_DESKTOP}")
        capacity = preview.get("recovery_capacity")
        if not isinstance(capacity, dict) or capacity.get("allowed") is not True:
            raise ApplyRefused("BeatNeat could not verify enough backup space for this Apply.")

        serial = preview.get("confirmation_manifests")
        confirmation = preview.get("confirmation_id")
        if not isinstance(serial, list) or len(serial) != len(selected) or not confirmation:
            raise ApplyRefused(_CHANGED)
        manifests = tuple(
            deserialize_mutation_manifest(
                json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            )
            for manifest in serial
        )
        if tuple((manifest.source.path, manifest.decision_id) for manifest in manifests) != tuple(
            (entry.path, decision) for entry, decision in zip(selected, decisions, strict=True)
        ):
            raise ApplyRefused(_CHANGED)
        removal = preview.get("source_removal_confirmation_id")
        if (
            any(manifest.requires_source_removal for manifest in manifests)
            and removal != confirmation
        ):
            raise ApplyRefused(f"The planned moves need a separate confirmation. {_DESKTOP}")
        covers = {
            Path(str(cover.get("path"))): cover
            for cover in preview.get("saved_covers") or ()
            if isinstance(cover, dict) and cover.get("decision_id")
        }
        repairs = _repair_lines(preview.get("repairs"))
        if not repairs.keys() <= {normalize_path(manifest.source.path) for manifest in manifests}:
            raise ApplyRefused(f"A planned repair cannot be shown in the browser. {_DESKTOP}")
        plan = BrowserApplyPlan(
            records,
            selected,
            manifests,
            confirmation,
            removal,
            tuple(str(cover["decision_id"]) for cover in covers.values()),
        )
        with self._model.reads() as db:
            roots = available_mutation_roots(RootRepository(db).list_roots(), settings)
        paths = PreviewPaths(roots, full_paths=settings.browser_review_full_paths)
        omitted = (
            [preview["skipped_occupied_destination"]]
            if preview.get("skipped_occupied_destination")
            else preview.get("skipped_occupied_destinations", [])
        )
        places = {
            Path(path): Path(place)
            for path, place in (preview.get("moves_after_navidrome") or {}).items()
        }
        # 0.9.2: what else is in an album's folder follows its last song.
        moving = preview.get("moving_along") or ()
        rests = iter(moving)
        projection = {
            "count": len(manifests),
            "rows": [
                {
                    **_project(
                        manifest,
                        paths,
                        ref,
                        places.get(manifest.source.path),
                        next(rests) if manifest.folder_rest is not None else None,
                    ),
                    "cover": _cover_line(covers.get(manifest.source.path)),
                    "repairs": repairs.get(normalize_path(manifest.source.path), []),
                }
                for ref, manifest in zip(refs, manifests, strict=True)
            ],
            # 0.9.2: every one of these files, and every one that stays.
            "other_files": [
                *(
                    _file_list(folder, paths, f"Move to {paths.name(Path(str(folder['target'])))}")
                    for folder in moving
                    if folder["count"]
                ),
                *(
                    _file_list(folder, paths, " ".join(("Stay.", str(folder["reason"]))).strip())
                    for folder in preview.get("staying_files") or ()
                ),
            ],
            "covers_note": str(preview.get("saved_covers_note") or ""),
            # 0.9.2: each new folder whose year not all songs of its album carry.
            "album_years": [str(album["message"]) for album in preview.get("album_years") or ()],
            # 0.9.9: how many files move to ID3v2.4 for their list, and who may not read them.
            **(
                {"tag_version_note": str(note)} if (note := preview.get("tag_version_note")) else {}
            ),
            **(
                {
                    "media_server_warning": preview["media_server_warning"],
                    "media_server_risks": preview["media_server_risks"],
                }
                if preview.get("media_server_warning")
                else {}
            ),
            "navidrome_warning": str(
                preview.get("navidrome_warning") or preview.get("navidrome_note") or ""
            ),
            "occupied_locations": [paths.name(Path(path)) for path in omitted],
            "retire_originals": removal is not None,
            "backup_bytes": capacity.get("planned_bytes"),
            "backup_files": capacity.get("planned_file_count"),
            "low_backup_space": capacity.get("low_disk_warning") is True,
            "playlist_notice": _playlist_notice(problems),
            "undo": "Desktop Activity can restore the original files and their tags.",
        }
        self.recheck(plan)
        return plan, projection


def _moves_along(rest: dict[str, Any], paths: PreviewPaths) -> dict[str, str]:
    count = int(rest["count"])
    return {
        "source": paths.name(Path(str(rest["folder"]))),
        "target": paths.name(Path(str(rest["target"]))) if count else "Nowhere: it is empty",
        "action": f"Move {plural(count, 'other file')} from" if count else "Remove the old folder",
    }


def _file_list(folder: dict[str, Any], paths: PreviewPaths, what: str) -> dict[str, object]:
    return {
        "folder": paths.name(Path(str(folder["folder"]))),
        "what": what,
        "names": [str(name) for name in folder["names"]],
        "count": int(folder["count"]),
    }


def _cover_line(cover: dict[str, Any] | None) -> str:
    """0.8.65 review: the line naming the cover chosen in Review that this Apply embeds."""

    if cover is None:
        return ""
    size = (
        f" ({cover['width']} x {cover['height']} px)"
        if cover.get("width") and cover.get("height")
        else ""
    )
    return f"Embed the cover chosen in Review{size}, with its own Undo."


def _repair_lines(repairs: object) -> dict[str, list[str]]:
    """What Apply changes in a damaged file before it writes the tags, by its path. The same
    sentences as in the desktop's question: one document for one track, a list for several."""

    documents = [repairs] if isinstance(repairs, dict) else repairs or ()
    if not isinstance(documents, (list, tuple)):
        raise ApplyRefused(f"A planned repair cannot be shown in the browser. {_DESKTOP}")
    lines: dict[str, list[str]] = {}
    for document in documents:
        if not isinstance(document, dict) or not document.get("steps"):
            continue
        texts = [
            str(step.get("text") or "").strip() if isinstance(step, dict) else ""
            for step in document["steps"]
        ]
        if not document.get("path") or not all(texts):
            raise ApplyRefused(f"A planned repair cannot be shown in the browser. {_DESKTOP}")
        lines[normalize_path(Path(str(document["path"])))] = [
            f"{text}. This happens before the tags are written and has its own Undo."
            for text in texts
        ]
    return lines


def _playlist_notice(problems: object) -> str:
    """0.8.64: the line naming how many library folders the playlist search could not look in
    (empty when none); their paths stay in the desktop."""

    entries = (
        [entry for entry in problems if isinstance(entry, dict)]
        if isinstance(problems, (list, tuple))
        else []
    )
    folders = len({entry.get("path") for entry in entries if entry.get("path")})
    more = any(not entry.get("path") for entry in entries)
    stopped = search_stopped_early(entries)
    return (
        playlist_folder_line(folders, more=more, stopped_early=stopped) if folders or more else ""
    )


def _selection_arguments(selections: tuple[ReviewDecisionTarget, ...]) -> dict[str, Any]:
    arguments = [{"path": str(row.path), "candidate_id": row.candidate_id} for row in selections]
    return arguments[0] if len(arguments) == 1 else {"selections": arguments}


def _can_apply(row: ReviewQueueItem) -> bool:
    return (
        row.review_state == ReviewState.APPROVED.value
        and row.candidate_status == "selected"
        and not row.damaged_source
        and not row.field_policy_hold
    )


def _changes(manifest: MutationManifest) -> list[dict[str, Any]]:
    values = manifest.managed_values
    if (
        manifest.artwork is not None
        or values.tag_patch is not None
        or values.musical_tags is not None
        or values.loudness_tags is not None
        or values.user_frames is not None
        or values.genres is not None
        or values.involved_people is not None
        or values.exact_credits is not None
        or values.remove_copied_v1_comment is not None
    ):
        raise ApplyRefused(
            f"This plan includes tag or cover choices the browser cannot show. {_DESKTOP}"
        )

    inspected = inspect_media(manifest.source.path)
    if (
        inspected.status == "error"
        or capture_source_identity(manifest.source.path) != manifest.source
    ):
        raise ApplyRefused(_CHANGED)
    metadata = inspected.metadata
    current_artist = "; ".join(metadata.artists) or None
    rows: list[dict[str, Any]] = []
    if values.lyrics is not None:
        return [{"field": "Lyrics", "after": values.lyrics}]
    for key, label in _FIELDS.items():
        before = current_artist if key == "artist" else getattr(metadata, key)
        after = getattr(values, key)
        if before != after:
            rows.append({"field": label, "before": before, "after": after})
    if values.musicbrainz is not None:
        rows.extend(
            {"field": FIELD_LABELS[key], "after": ids or None}
            for key, ids in values.musicbrainz.document().items()
        )
    if values.disc_title is not None and values.disc_title.changes:
        rows.append(
            {
                "field": f"Disc {values.disc_number} title"
                if values.disc_number is not None
                else "Disc title",
                "before": values.disc_title.previous,
                "after": values.disc_title.title,
            }
        )
    if values.classical_tags is not None:
        classical = values.classical_tags
        rows.extend(
            (
                {"field": "Work", "before": metadata.work, "after": classical.work},
                {
                    "field": "Movement name",
                    "before": metadata.movement_name,
                    "after": classical.movement_name,
                },
                {
                    "field": "Movement number",
                    "before": metadata.movement_number,
                    "after": classical.movement_number,
                },
            )
        )
    if values.conductor and values.conductor.value:
        rows.append({"field": "Conductor", "before": None, "after": values.conductor.value})
    for credit in (values.orchestra, values.soloists):
        if credit is not None and credit.values:
            rows.append({"field": credit.label, "before": None, "after": "; ".join(credit.values)})
    if values.song_artists is not None and (artist_changes := values.song_artists.changes()):
        artists = artist_changes["song_artists"]
        rows.append(
            {"field": "Separate artists", "before": artists["current"], "after": artists["planned"]}
        )
        if (version := artist_changes.get("tag_version")) is not None:
            rows.append(
                {"field": "Tag version", "before": version["current"], "after": version["planned"]}
            )
    if values.sort_names is not None:
        for key, change in values.sort_names.changes().items():
            label = "Artist sort" if key == "artist_sort" else "Album artist sort"
            rows.append({"field": label, "before": change["current"], "after": change["planned"]})
    if values.album_frames is not None:
        frames = values.album_frames
        if frames.align_original_date:
            rows.append({"field": "Original album date", "after": frames.original_date})
        if frames.clear_compilation:
            rows.append({"field": "Compilation flag", "after": None})
        if frames.clear_various_artists_sort and (
            values.sort_names is None or "album_artist_sort" not in values.sort_names.changes()
        ):
            rows.append({"field": "Various Artists sort name", "after": None})
    return rows


def _artist_note(manifest: MutationManifest) -> dict[str, str]:
    plan = manifest.managed_values.song_artists
    if plan is None:
        return {}
    lines = [
        plan.reason
        if plan.existing and plan.status in {"protected", "unsafe"}
        else f"Separate artists. {plan.reason}"
    ]
    if plan.display:
        lines.append(f"Artist — {plan.display}")
    if plan.existing and plan.status not in {"protected", "unsafe"}:
        names = " · ".join(f"{i}. {name}" for i, name in enumerate(plan.existing, 1))
        lines.append(f"Separate artists stay as they are: {names}")
    if plan.previous:
        lines.append("Previous MusicBrainz artist IDs — " + " · ".join(plan.previous_ids))
    if plan.artist_ids:
        lines.append("MusicBrainz artist IDs — " + " · ".join(plan.artist_ids))
    return {"song_artists_note": " · ".join(lines)}


def _project(
    manifest: MutationManifest,
    paths: PreviewPaths,
    ref: str,
    place: Path | None = None,
    rest: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """``place`` (0.8.67): where the file goes once Navidrome has read its new tags. ``rest``
    (0.9.2): the album folder it leaves last, whose other files move along."""

    before, after = manifest.source.path, place or manifest.target_path
    source, target = paths.name(before), paths.name(after)
    disc_title = manifest.managed_values.disc_title
    conductor = manifest.managed_values.conductor
    if (manifest.requires_source_removal or place is not None) and source == target:
        raise ApplyRefused(f"These locations cannot be told apart in the browser. {_DESKTOP}")
    return {
        "ref": ref,
        "source": source,
        "target": target,
        "location_change": (
            mutation_path_change_kind(manifest)
            if place is None
            else "rename"
            if before.parent == after.parent
            else "move"
        ),
        "tags": _changes(manifest),
        **_artist_note(manifest),
        **({"conductor_note": conductor.description} if conductor else {}),
        **{
            f"{credit.role}_note": credit.description
            for credit in (manifest.managed_values.orchestra, manifest.managed_values.soloists)
            if credit is not None
        },
        **(
            {
                "disc_title_note": (
                    f"Disc title from approved MusicBrainz release {disc_title.release_id}."
                    if disc_title.title is not None
                    else disc_title.skip_reason(manifest.managed_values.disc_number)
                )
            }
            if disc_title is not None
            else {}
        ),
        **(
            {
                "sort_names_note": " ".join(
                    [
                        f"Sort names. {plan.reason}",
                        *([f"Artist sort. {plan.artist_reason}"] if plan.artist_reason else []),
                        *(
                            [f"Album artist sort. {plan.album_artist_reason}"]
                            if plan.album_artist_reason
                            else []
                        ),
                    ]
                )
            }
            if (plan := manifest.managed_values.sort_names) is not None
            else {}
        ),
        "companions": [
            {
                "source": paths.name(move.source.path),
                "target": paths.name(move.target_path),
                "action": "Copy" if move.copy else "Move",
            }
            for move in manifest.companions
        ]
        + ([] if rest is None else [_moves_along(rest, paths)]),
        "keep_album_images": manifest.retains_album_companions,
        "playlists": [
            {
                "name": paths.name(edit.path),
                "entries": [
                    {
                        "line": entry.line,
                        "before": paths.playlist_entry(edit.path, entry.before),
                        "after": paths.playlist_entry(edit.path, entry.after),
                    }
                    for entry in edit.entries
                ],
            }
            for edit in manifest.playlist_edits
        ],
    }
