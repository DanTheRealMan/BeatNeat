"""Settle a batch's shared images before Full Auto starts writing songs one by one."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Any

from beatneat.application.album_handover import folder_image_holds, handover_order, is_cover
from beatneat.application.apply_companions import plan_shared_album_companions
from beatneat.application.companion_files import (
    SHARED_FOLDER_HOLD,
    CompanionFileError,
    ImageConflict,
    folder_paths,
    is_album_companion,
    is_audio_name,
    occupied_image_message,
)
from beatneat.application.intake_inbox import is_manual_lane
from beatneat.application.mutation_plan import (
    CompanionFolderDeparture,
    CompanionMove,
    MatchingPicture,
    SourceIdentity,
)
from beatneat.audio.id3_writer import ManagedID3Values
from beatneat.db.engine import SessionFactory


def keep_path_for_tags(row: dict[str, Any], reason: str) -> None:
    """Apply can still write the planned tags at the original path."""
    row["filename"] = {"rename": False, "target_path": row["path"], "reason": reason}
    row["requires_attention"] = True
    row.setdefault("warnings", []).append(reason)


def completed_image_notes(items: Sequence[dict[str, Any]], preview: dict[str, Any]) -> list[str]:
    """Also show an existing cover when only the arriving songs were selected.

    A song without companions may have no known destination until the actual write.
    Exclude covers this batch brought along, already checked in the confirmation.
    """
    brought = {
        Path(move["target_path"]).parent
        for group in preview.get("companion_moves", ())
        for move in group.get("companions", ())
        if move.get("shared_folder") and is_cover(Path(move["target_path"]))
    }
    moved = {}
    for item in items:
        if item.get("applied") and item.get("target_path"):
            source, target = Path(item["path"]), Path(item["target_path"])
            if source.parent != target.parent and target.parent not in brought:
                moved[source] = target
    _, notes = folder_image_holds(moved, (), {}, completed=True)
    return list(dict.fromkeys((*preview.get("folder_image_notes", ()), *notes)))


@dataclass(slots=True)
class FullAutoFolders:
    """One expected destination per song. These predictions never authorize a move."""

    moves: dict[Path, Path] = field(default_factory=dict)
    owners: dict[Path, SourceIdentity] = field(default_factory=dict)
    values: dict[Path, ManagedID3Values] = field(default_factory=dict)
    images: list[CompanionMove] = field(default_factory=list)
    matching_pictures: dict[Path, tuple[MatchingPicture, ...]] = field(default_factory=dict)
    stopped: dict[Path, str] = field(default_factory=dict)
    blocked_roles: dict[Path, str] = field(default_factory=dict)
    tags_in_place: dict[Path, str] = field(default_factory=dict)
    notes: tuple[str, ...] = ()

    def propose(
        self,
        identity: SourceIdentity,
        target: Path,
        companions: Iterable[CompanionMove],
        values: ManagedID3Values | None = None,
        matching_pictures: tuple[MatchingPicture, ...] = (),
    ) -> None:
        if identity.path.parent == target.parent:
            return
        self.moves[identity.path] = target
        self.owners[identity.path] = identity
        self.images.extend(move for move in companions if move.shared_folder and not move.copy)
        if matching_pictures:
            self.matching_pictures[identity.path] = matching_pictures
        if values is not None:
            self.values[identity.path] = values

    def collision(
        self,
        songs: Iterable[Path],
        reason: str | None,
        conflict: ImageConflict | None,
        *,
        metadata: bool = False,
    ) -> None:
        """A proven album cannot leave because its own cover could not go with it."""
        if conflict is None or not reason:
            return
        paths = tuple(songs)
        role = conflict.role.casefold()
        try:
            files = folder_paths(paths[0].parent)
        except (CompanionFileError, OSError):
            return
        if any(path.stem.casefold() == role and is_cover(path) for path in files):
            self.stopped.update(dict.fromkeys(paths, reason))
            self.blocked_roles.update(dict.fromkeys(paths, role))
            if metadata and len(paths) == 1:
                self.tags_in_place[paths[0]] = reason

    def settle(self, list_folder: Callable[[Path], tuple[Path, ...]]) -> None:
        holds, self.notes = folder_image_holds(
            self.moves,
            self.images,
            self.stopped,
            values=self.values,
            list_folder=list_folder,
            blocked_roles=self.blocked_roles,
        )
        self.stopped.update(holds)
        # A single arrival whose own cover cannot follow gets Apply's ordinary path
        # warning. Keep the full stop when another album depends on its departure.
        destinations = {target.parent for target in self.moves.values()}
        for song in tuple(self.tags_in_place):
            if song.parent in destinations:
                del self.tags_in_place[song]
        self._planned_cover_collisions()
        # Withdraw companion permissions for these paths without blocking the tag write.
        if self.tags_in_place:
            self.stopped.update(self.tags_in_place)
            self.notes = tuple(dict.fromkeys((*self.notes, *self.tags_in_place.values())))
        self.notes += tuple(
            picture.note
            for song, pictures in self.matching_pictures.items()
            if song in self.moves and song not in self.stopped
            for picture in pictures
        )

    def order(self, sources: Sequence[SourceIdentity]) -> list[str]:
        if not self.images:
            return []
        destinations = {
            source.path: self.moves.get(source.path, source.path)
            if source.path not in self.stopped
            else source.path
            for source in sources
        }
        ordered = handover_order(destinations, self.images)
        return list(map(str, ordered)) if ordered != tuple(destinations) else []

    def holds(self) -> list[dict[str, str]]:
        return [
            {"path": str(path), "target_path": str(self.moves.get(path, path)), "reason": reason}
            for path, reason in self.stopped.items()
            if path not in self.tags_in_place
        ]

    def _planned_cover_collisions(self) -> None:
        """An earlier song can bring a cover to a destination still empty on disk."""
        covers: dict[Path, list[CompanionMove]] = defaultdict(list)
        for image in self.images:
            if is_cover(image.source.path):
                covers[image.source.path.parent].append(image)
        if len(covers) < 2:
            return
        moves = {path: target for path, target in self.moves.items() if path not in self.stopped}
        order = handover_order(moves, self.images)
        last = {path.parent: path for path in order}
        taken: set[tuple[Path, str]] = set()
        for song in order:
            if last[song.parent] != song:
                continue
            images = covers.get(song.parent, ())
            for image in images:
                role = image.target_path.stem
                if (image.target_path.parent, role.casefold()) in taken:
                    if song in self.values:
                        self.tags_in_place[song] = occupied_image_message(role)
                    break
            else:
                taken.update(
                    (image.target_path.parent, image.target_path.stem.casefold())
                    for image in images
                )

    def check_plan(
        self,
        items: list[dict[str, Any]],
        factory: SessionFactory,
        intake_folders: Sequence[str],
        *,
        intake_full_auto: bool = False,
    ) -> None:
        """Dry runs rehearse one song at a time. Also check their shared departure."""
        list_folder = cache(folder_paths)
        groups: dict[Path, list[CompanionFolderDeparture]] = defaultdict(list)
        for row in items:
            source = Path(row["path"])
            if not (row.get("filename") or {}).get("rename"):
                self.moves.pop(source, None)
            elif source in self.moves:
                groups[source.parent].append(
                    CompanionFolderDeparture(self.owners[source], self.moves[source])
                )
        for folder, group in groups.items():
            if len(group) < 2:
                continue
            intake = intake_full_auto and is_manual_lane(folder, intake_folders)
            siblings: tuple[Path, ...] = ()
            try:
                siblings = list_folder(folder)
                if any(is_album_companion(path) for path in siblings):
                    pictures: list[MatchingPicture] = []
                    self.images.extend(
                        plan_shared_album_companions(
                            group,
                            factory,
                            intake_folders=intake_folders,
                            allow_intake_album=intake,
                            matching_pictures=pictures,
                        )
                    )
                    if pictures:
                        self.matching_pictures[group[-1].source.path] = tuple(pictures)
            except (CompanionFileError, OSError, ValueError) as exc:
                if isinstance(exc, CompanionFileError):
                    self.collision((owner.source.path for owner in group), str(exc), exc.conflict)
                if (
                    intake
                    and isinstance(exc, CompanionFileError)
                    and not any(owner.source.path in self.stopped for owner in group)
                ):
                    # Earlier songs may move without the shared image. With no single
                    # proven album the final owner keeps the cover and its original path.
                    leaving = {owner.source.path for owner in group}
                    if leaving == {p for p in siblings if is_audio_name(p)}:
                        last = group[-1].source.path
                        row = next(item for item in items if Path(item["path"]) == last)
                        keep_path_for_tags(row, SHARED_FOLDER_HOLD)
                        self.moves.pop(last, None)
        self.settle(list_folder)
        for row in items:
            if reason := self.tags_in_place.get(Path(row["path"])):
                keep_path_for_tags(row, reason)
            elif reason := self.stopped.get(Path(row["path"])):
                row.update(
                    expected_outcome="companion_review_required",
                    requires_attention=True,
                    filename={"rename": False, "reason": reason},
                    hold={
                        "outcome": "companion_review_required",
                        "reason": "folder_image",
                        "message": reason,
                    },
                    cover={"action": "none", "reason": "track_held"},
                )
                if "fields" in row:
                    row["fields"]["write"] = {}
                row.setdefault("notes", []).append(reason)
