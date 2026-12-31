"""Freeze the selected songs' release evidence before Full Auto works through an album."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from itertools import batched
from pathlib import Path
from typing import Any

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

from beatneat.application.intake_inbox import is_manual_lane
from beatneat.application.library_boundaries import available_mutation_roots
from beatneat.application.release_folder_evidence import (
    ApprovedRelease,
    displayed_release,
    read_approved_releases,
)
from beatneat.config import UserSettings
from beatneat.db.repositories import RootRepository, normalize_path
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.db.undone_applies import undone_candidates
from beatneat.domain.album_extras import excludes_album_title
from beatneat.domain.naming import DISC_FOLDER, name_key, sanitize_windows_segment
from beatneat.domain.naming_parts import RELEASE_PARTS, AlbumParts, album_year

# One row even for a song with no proposal. An old run cannot break a tie or
# replace a missing choice. A waiting approval uses what was actually approved.
# Legacy proposals have no run ID, so a reset must also check the candidate count.
_SELECTED = text("""
    SELECT i.id, i.path, i.album, coalesce(nullif(i.album_artist, ''), i.artist),
           c.id, c.status, c.album_artist, c.album, c.original_release_date, c.release_date,
           d.proposed_album, d.proposed_date, i.date, i.year,
           (i.review_state = 'not_ready' AND i.identification_state = 'identified'
            AND i.candidate_count = 0) AS carried
      FROM inventory_records i
      LEFT JOIN identification_candidates c ON c.inventory_record_id = i.id
        AND c.identification_run_id IS i.current_identification_run_id
        AND ((i.review_state = 'approved' AND c.status = 'selected')
          OR (i.review_state != 'approved' AND c.status = 'proposed'
              AND (i.current_identification_run_id IS NOT NULL OR i.candidate_count > 0)
              AND NOT (i.review_state = 'not_ready' AND i.identification_state = 'identified'
                       AND i.candidate_count = 0)))
      LEFT JOIN review_decisions d ON c.status = 'selected' AND d.sequence = (
          SELECT max(r.sequence) FROM review_decisions r
           WHERE r.candidate_id = c.id AND r.inventory_record_id = i.id AND r.decision = 'approved')
     WHERE i.normalized_path IN :paths AND i.status != 'unavailable'
""").bindparams(bindparam("paths", expanding=True))


# A write uses its proposals up. Since 0.9.10 the song keeps its research run after a checked tag
# write; an older write or another one cleared it. For such a song only, find the decision the
# journal actually committed, even if there is no release page.
_APPLIED = text("""
    SELECT d.inventory_record_id, d.candidate_id, d.id, d.proposed_album
      FROM review_decisions d
      JOIN identification_candidates c ON c.id = d.candidate_id
        AND c.inventory_record_id = d.inventory_record_id AND c.status = 'applied'
      CROSS JOIN file_transaction_events e INDEXED BY ix_file_event_apply_decision_id
        ON e.manifest_decision_id = d.id
     WHERE d.inventory_record_id IN :ids AND d.decision = 'approved'
       AND e.transaction_kind = 'file_apply'
       AND e.event_type IN ('COMMITTED', 'RECOVERED_COMMITTED')
     ORDER BY e.sequence DESC
""").bindparams(bindparam("ids", expanding=True))


def _applied(session: Session, ids: list[int]) -> dict[int, tuple[str, str | None]]:
    """Newest surviving Apply of each song in this batch. Never use an older album by name."""
    if not ids:
        return {}
    rows = session.execute(_APPLIED, {"ids": ids}).all()
    undone = undone_candidates(session, [row.candidate_id for row in rows])
    written: dict[int, tuple[str, str | None]] = {}
    for record, candidate, decision, album in rows:
        if candidate not in undone:
            written.setdefault(record, (decision, album))
    return written


def album_folder(source: Path) -> Path:
    parent = source.parent
    return parent.parent if DISC_FOLDER.match(parent.name) else parent


@dataclass(frozen=True, slots=True)
class _Evidence:
    source: Path
    title: str
    artist: str
    values: dict[str, str]
    resolved: bool
    unrelated_folder: bool = False

    @property
    def folder(self) -> Path:
        return album_folder(self.source)


@dataclass(slots=True)
class AlbumChoice:
    """Only the shared folder values. No permission to approve or write a song."""

    title: str
    artist: str
    values: dict[str, str] = field(default_factory=dict)
    unresearched: set[Path] = field(default_factory=set)
    residents: Counter[Path] = field(default_factory=Counter)
    unresolved: dict[Path, tuple[str, str]] = field(default_factory=dict)
    staying: set[Path] = field(default_factory=set)
    held: dict[Path, str] = field(default_factory=dict)
    notices: dict[str, str] = field(default_factory=dict)
    songs_outside_album_folder: set[Path] = field(default_factory=set)

    def may_be_settled(self, source: Path) -> bool:
        parent = album_folder(source)
        return parent in self.residents and name_key(
            sanitize_windows_segment(self.title)
        ) in name_key(parent.name)

    def parts(self, original: AlbumParts) -> AlbumParts:
        return replace(
            original,
            year=self.values.get("year", original.year),
            year_said=None if "year" in self.values else original.year_said,
            edition=self.values.get("edition", original.edition) or None,
            plain_edition=self.values.get("edition") == "",
            release_type=self.values.get("release_type", original.release_type),
            release_note=""
            if self.held and original.release_note == "disputed"
            else original.release_note,
        )

    def review(self, source: Path) -> dict[str, Any]:
        return {
            "outcome": "manual_release_review",
            "requires_attention": True,
            "message": self.held[source],
            "classification": {"reason": "album_release_disagreement"},
        }


def _vote(songs: list[_Evidence], fields: frozenset[str], settings: UserSettings) -> AlbumChoice:
    album = AlbumChoice(songs[0].title, songs[0].artist)
    album.songs_outside_album_folder = {song.source for song in songs if song.unrelated_folder}
    for part in sorted(fields):
        votes = Counter(song.values[part] for song in songs if part in song.values)
        if not votes:
            continue
        value, count = votes.most_common(1)[0]
        if 2 * count <= votes.total():
            message = f"Research names different releases of {album.title}. Review the album."
            album.notices["tie"] = message
            # Songs without a proposal still need their own research outcome.
            album.held = dict.fromkeys((song.source for song in songs if song.resolved), message)
            return album
        album.values[part] = value
    for song in songs:
        if not song.resolved:
            album.unresearched.add(song.source)
        if any(v != album.values[k] for k, v in song.values.items()):
            message = (
                f"Research for this song names another release than the rest of {album.title}."
            )
            album.notices["minority"] = message
            album.held[song.source] = message
    folders = Counter(song.folder for song in songs)
    album.residents = Counter(
        {
            path: count
            for path, count in folders.items()
            if not is_manual_lane(path, settings.intake_folders)
        }
    )
    unresolved = Counter(song.folder for song in songs if not song.resolved)
    for folder, count in unresolved.items():
        # The naming pattern still has to confirm that this is the album's own
        # folder. An Intake folder and a folder of unresolved songs alone never hold it.
        if count >= album.residents[folder]:
            continue
        if len(folders) == 1:
            who = (
                f"1 song of {album.title} is"
                if count == 1
                else f"{count} songs of {album.title} are"
            )
            album.unresolved[folder] = (
                "unresolved",
                f"{who} unresolved, so the album stays in its folder.",
            )
        else:
            album.unresolved[folder] = (
                "split",
                f"{album.title} is in several folders. "
                "Songs with an unresolved song stay together.",
            )
    return album


def _songs(session: Session, paths: Iterable[Path], fields: frozenset[str]) -> Iterable[_Evidence]:
    for batch in batched(map(normalize_path, paths), 900):
        rows: dict[int, list[Any]] = defaultdict(list)
        for result in session.execute(_SELECTED, {"paths": batch}):
            rows[result[0]].append(result)
        written = _applied(session, [key for key, group in rows.items() if group[0].carried])
        releases: dict[int, ApprovedRelease | None] = {}
        if fields & RELEASE_PARTS:
            read_approved_releases(session, rows, releases, rename=False)
        for record, candidates in rows.items():
            row = candidates[0]
            source = Path(row[1])
            if len(candidates) > 1:
                current = IdentificationReviewRepository(session).list_current_candidates(
                    source, limit=1
                )
                if not current:
                    continue
                row = next((r for r in candidates if r[4] == current[0].id), None)
                if row is None:
                    continue
            (
                _,
                _,
                title,
                artist,
                candidate,
                status,
                credit,
                proposed,
                original,
                date,
                approved,
                saved,
                file_date,
                file_year,
                _,
            ) = row
            waiting = status == "selected"
            unchanged_title = (
                len(candidates) == 1
                and title
                and (not proposed or proposed == title)
                and (not approved or approved == title)
            )
            title = (approved if waiting else proposed) or title
            if not title or title == "Unknown Album":
                continue
            applied_id, applied_album = written.get(record, (None, None))
            if candidate or not applied_album or applied_album.casefold() != title.casefold():
                applied_id = None
            values = {}
            if "year" in fields:
                if waiting:
                    year = album_year(saved)
                elif applied_id:
                    year = album_year(file_date, file_year)
                else:
                    year = album_year(original) or album_year(date)
                if year:
                    values["year"] = year
            if fields & RELEASE_PARTS and (candidate or applied_id):
                release = (
                    releases.get(record)
                    if waiting or applied_id
                    else displayed_release(session, record, candidate)
                )
                if (
                    release
                    and release.matches_album(title)
                    and (not applied_id or release.decision_id == applied_id)
                ):
                    labels = release.labels
                    if "edition" in fields and labels.release_id and not labels.too_long:
                        values["edition"] = labels.edition or ""
                    if "release_type" in fields and labels.release_type:
                        values["release_type"] = labels.release_type
            yield _Evidence(
                source,
                title,
                credit or artist or "",
                values,
                bool(candidate or applied_id),
                bool(unchanged_title) and excludes_album_title(source.parent.name, title),
            )


def album_choices(
    session: Session, paths: Iterable[Path], fields: frozenset[str], settings: UserSettings
) -> dict[Path, AlbumChoice]:
    """A strict majority for each requested part, counting only the songs that know it."""
    fields = fields & (RELEASE_PARTS | {"year"})
    roots = available_mutation_roots(RootRepository(session).list_roots(), settings)
    groups: dict[tuple[Path, str, str], list[_Evidence]] = defaultdict(list)
    for song in _songs(session, paths, fields):
        root = max(
            (r for r in roots if song.source.is_relative_to(r)),
            key=lambda r: len(r.parts),
            default=None,
        )
        if root:
            groups[root, name_key(song.title), name_key(song.artist)].append(song)
    choices = {}
    for group in groups.values():
        choice = _vote(sorted(group, key=lambda song: song.source), fields, settings)
        choices.update(dict.fromkeys((song.source for song in group), choice))
    return choices
