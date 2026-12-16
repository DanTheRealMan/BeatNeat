"""What Review decides about a row, and the words it shows for it.

Predicates over ``ReviewQueueItem`` (does a row need the reviewer, change its metadata or its
path, need an album or identity recheck; which kind of path change it makes), the state word a
row shows, the duration and damage texts, the candidate choice presentations, the artwork
candidate list text, and the before/after rows, summary and steps of the structured write
confirmation for an Apply. Pure functions over the application's records: no widgets, no
database.
"""

from __future__ import annotations

import hashlib
import os
import re
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Final, Literal

from beatneat.application.artwork_mutation import ArtworkProvenance
from beatneat.application.artwork_service import ArtworkCandidate
from beatneat.application.mutation_plan import MutationManifest, mutation_path_change_kind
from beatneat.application.review_queue_paths import (
    KEEP_CURRENT_PATH_MODE as KEEP_CURRENT_PATH_MODE,
)
from beatneat.application.review_queue_paths import (
    review_item_path_change_kind as review_item_path_change_kind,
)
from beatneat.application.review_rows import (
    review_damage_badge as review_damage_badge,
)
from beatneat.application.review_rows import (
    review_damage_lines as review_damage_lines,
)
from beatneat.application.review_rows import (
    review_item_has_metadata_changes as review_item_has_metadata_changes,
)
from beatneat.application.review_rows import (
    review_item_requires_album_recheck as review_item_requires_album_recheck,
)
from beatneat.application.review_rows import (
    review_item_requires_identity_recheck as review_item_requires_identity_recheck,
)
from beatneat.application.review_rows import (
    review_item_requires_user_action as review_item_requires_user_action,
)
from beatneat.application.review_rows import (
    review_state_word_pair as review_state_word_pair,
)
from beatneat.application.review_rows import (
    review_values_differ as review_values_differ,
)
from beatneat.audio.id3_reader import ID3Metadata
from beatneat.config import UserSettings
from beatneat.domain.duration import DURATION_KIND_LABELS
from beatneat.domain.identification import (
    CandidateRecord,
    ReviewQueueItem,
)
from beatneat.domain.release_identity import FIELD_LABELS
from beatneat.domain.scope import ScanRoot
from beatneat.providers.artwork import ArtworkImageBytes
from beatneat.providers.artwork_policy import REVIEWER_FILE_PROVIDER
from beatneat.providers.reviewer_artwork import file_url_path, read_reviewer_image_file
from beatneat.ui.review_confidence import review_confidence
from beatneat.ui.write_confirmation import ChangeRow

# 0.7.74: the settings a Review queue row is read with (IdentificationReviewRepository reads
# them when it opens): a change reads the queue again after a settings save.
REVIEW_QUEUE_SETTINGS: Final = frozenset(
    {"featured_artist_policy", "featured_artist_join_style", "reviewer_decisions_close_research"}
)


# ... and the settings a loaded row is drawn with (its path change, its duration): a change
# redraws the loaded rows. No other setting changes what Review shows.
REVIEW_ROW_SETTINGS: Final = frozenset(
    {
        "path_update_mode",
        "naming_template",
        "include_disc_when_single",
        "filename_max_characters",
        "filename_max_utf8_bytes",
        "path_length_limit",
        "duration_display",
        # 0.8.37 part AC2: the confidence the rows show.
        "research_confidence_routing",
        "research_confidence_threshold_percent",
    }
)


def review_duration_text(item: ReviewQueueItem) -> str:
    """The Review Duration cell: a named anomaly kind first (0.7.20), then the evidence."""

    summary = item.duration_integrity or "No material anomaly / unknown"
    if item.duration_kind is None:
        return summary
    label = DURATION_KIND_LABELS[item.duration_kind].capitalize()
    if item.duration_delta_percent is not None:
        label += f" {item.duration_delta_percent:+.0f}%"
    if item.duration_header_seconds is not None and item.duration_local_seconds is not None:
        label += (
            f" (header {item.duration_header_seconds:.1f} s, decoded "
            f"{item.duration_local_seconds:.1f} s)"
        )
    return f"{label} · {summary}"


def require_reviewer_artwork_file_unchanged(
    provenance: ArtworkProvenance, payload: ArtworkImageBytes
) -> None:
    """Refuse a reviewer image file whose bytes are no longer the confirmed ones (0.7.52).

    The confirmed payload is the file's content read when it was chosen (or fetched for
    Embed); a photo edited or replaced since is never embedded under that confirmation.
    """

    if provenance.provider_key != REVIEWER_FILE_PROVIDER:
        return
    read_reviewer_image_file(
        file_url_path(provenance.expected_url),
        expected_sha256=hashlib.sha256(payload.data).hexdigest(),
    )


# 0.8.58: where the proposal's cover search stands (the proposed cover's caption while no cover is
# chosen): nothing searched yet, searching, searched, or a search that stopped or failed.
type CoverSearchState = Literal["none", "searching", "searched", "stopped"]
NO_COVER_PROPOSED_TEXT: Final = (
    "No other cover proposed. Find cover art, under Covers in the evidence (E), looks for one."
)


def proposed_cover_status_text(
    state: CoverSearchState, found: int, *, online_lookups: bool = True
) -> str:
    """The proposed cover's caption while no cover is chosen (0.8.58): it said "Choose an artwork
    candidate below" whether or not any cover had been found, and none was below (the covers
    moved to the evidence drawer in 0.8.5)."""

    if found == 1:
        return "Choose the cover found below to propose it."
    if found > 1:
        return f"Choose one of the {found:,} covers found below."
    if state == "searching":
        return "Looking for other covers…"
    if state == "searched":
        return (
            "No other covers were found. Under Covers in the evidence (E) you can choose an "
            "image file or an image URL instead."
        )
    if state == "stopped":
        return (
            "The cover search did not finish. Find cover art, under Covers in the evidence (E), "
            "tries again."
        )
    if not online_lookups:
        return (
            "No other cover proposed. Online lookups are off; under Covers in the evidence (E) "
            "you can choose an image file instead."
        )
    return NO_COVER_PROPOSED_TEXT


def artwork_candidate_list_text(
    candidate: ArtworkCandidate, payload: ArtworkImageBytes | None = None
) -> str:
    """Return one honest candidate label for preview and available source dimensions."""

    image = candidate.image
    label = "/".join(image.types) or f"Image {image.image_id}"
    measured = payload or candidate.thumbnail
    available = _artwork_available_dimensions(image.image_url)
    if (
        measured is not None
        and available is not None
        and available != (measured.width, measured.height)
    ):
        dimensions = (
            f"{available[0]} x {available[1]} px available · "
            f"{measured.width} x {measured.height} px preview"
        )
    elif measured is not None:
        dimensions = f"{measured.width} x {measured.height} px"
    elif available is not None:
        dimensions = f"{available[0]} x {available[1]} px available"
    else:
        dimensions = "dimension unavailable"
    # 0.7.24: another act's album of the same title is offered but never recommended.
    source = (
        f"{image.provider_name} · another act's album"
        if candidate.another_act
        else image.provider_name
    )
    return f"{label} · {source}\n{dimensions}"


def _artwork_available_dimensions(url: str) -> tuple[int, int] | None:
    """Read a bounded provider-declared rendition size without fetching image bytes."""

    match = re.search(r"/(\d{2,5})x(\d{2,5})[a-z]*\.(?:jpe?g|png|webp)(?:$|[?#])", url, re.I)
    if match is None:
        return None
    width, height = (int(value) for value in match.groups())
    if not (1 <= width <= 16_384 and 1 <= height <= 16_384):
        return None
    return width, height


def candidate_choice_presentations(
    candidates: Sequence[CandidateRecord],
    settings: UserSettings | None = None,
) -> tuple[tuple[str, str], ...]:
    """Describe only release fields that distinguish otherwise similar candidates."""

    if not candidates:
        return ()
    comparisons: tuple[tuple[str, Callable[[CandidateRecord], object]], ...] = (
        ("Album", lambda value: value.album or "—"),
        (
            "Date",
            lambda value: value.original_release_date or value.release_date or "—",
        ),
        ("Edition", lambda value: value.edition or "—"),
        ("Provider", lambda value: value.provider or "—"),
        ("Recording", lambda value: value.provider_recording_id or "—"),
        ("Release", lambda value: value.provider_release_id or value.release_group_id or "—"),
    )
    varying_labels = tuple(
        label
        for label, accessor in comparisons
        if len({str(accessor(candidate)).casefold() for candidate in candidates}) > 1
    )
    presentations: list[tuple[str, str]] = []
    settings = settings or UserSettings()
    for index, candidate in enumerate(candidates):
        meter, mode = review_confidence(candidate, settings)
        rank_label = (
            f"Recommended · provider rank {candidate.rank}"
            if index == 0 and candidate.rank != 1
            else f"Rank {candidate.rank}"
        )
        discriminators: list[str] = []
        tooltip_rows: list[str] = []
        for label, accessor in comparisons:
            value = str(accessor(candidate))
            tooltip_rows.append(f"{label}: {value}")
            if label not in varying_labels or label == "Album":
                continue
            compact_value = value
            if label in {"Recording", "Release"} and value != "—":
                compact_value = value[:12]
            discriminators.append(f"{label}: {compact_value}")
        if not discriminators:
            recording_id = candidate.provider_recording_id or candidate.id
            discriminators.append(f"Alternate recording: {recording_id[:12]}")
        label = " · ".join(
            (candidate.album or candidate.title, meter.value, rank_label, *discriminators)
        )
        tooltip = "\n".join(
            (
                f"Rank {candidate.rank} · {meter.value} · {meter.word}",
                mode,
                f"Title: {candidate.title}",
                f"Artist: {candidate.artist}",
                *tooltip_rows,
                "Only fields that differ between choices are appended to the menu label.",
            )
        )
        presentations.append((label, tooltip))
    return tuple(presentations)


# 0.8.5: the Review state chips (and the ribbon's Applied stage). 0.8.58 (option D): the state
# segment adds Kept and Skipped; "all" is no state chosen.
ReviewStateFilter = Literal["all", "decide", "approved", "applied", "kept", "skipped"]


REVIEW_REFRESH_HOLD_TEXT = (
    "Review is refreshing after the last change · try again when the refreshed proposals "
    "are shown; nothing was changed"
)

# 0.8.62: Skip on an approved proposal not written yet (it stays in the next Apply; Undo the
# decision takes it out).
# 0.8.65: a tooltip names its key first ("Skip (S): …"; ui/review_keys.with_key).
SKIP_TOOLTIP: Final = (
    "Skip (S): leave this proposal for later (it waits under Skipped) and go to the next one "
    "that needs a decision."
)
SKIP_APPROVED_TOOLTIP: Final = (
    "Skip (S): already approved, so use Undo the decision (U) to take it out of the next "
    "Apply. Skip asks whether to do that."
)
SKIP_APPROVED_QUESTION: Final = (
    "Take this approval out of the next Apply?\n\n"
    "This proposal is already approved, so Skip alone leaves it in the next Apply. Undo the "
    "decision takes it out: the proposal waits for a decision again. No file is changed."
)
SKIP_APPROVED_KEPT_TEXT: Final = (
    "Still approved · it stays in the next Apply; Undo the decision (U) takes it out"
)


def skipped_with_approved_text(skipped: int, approved: int) -> str:
    """What Skip N says when ``approved`` of the selected proposals are approved and not
    written yet (they are not skipped: Undo the decision takes them out of the next Apply)."""

    them = "it" if approved == 1 else "them"
    kept = (
        f"{approved:,} approved {'stays' if approved == 1 else 'stay'} in the next Apply and "
        f"{'is' if approved == 1 else 'are'} still selected: Undo the decision (U) takes "
        f"{them} out"
    )
    if not skipped:
        return f"Nothing skipped · {kept}"
    return f"Skipped {skipped:,} · {kept}"


def review_flag_inputs(settings: UserSettings) -> tuple[object, ...]:
    """The settings a Review row's change flags depend on (``_review_item_has_path_change``)."""

    return tuple(getattr(settings, name) for name in sorted(REVIEW_ROW_SETTINGS))


def managed_field_pairs(
    current: ID3Metadata, manifest: MutationManifest
) -> tuple[tuple[str, str | None, str | None], ...]:
    """Each managed tag an Apply writes: its label, the file's value and the written value."""

    values = manifest.managed_values
    pairs = (
        ("Title", current.title, values.title),
        ("Artist", "; ".join(current.artists) or None, values.artist),
        ("Album artist", current.album_artist, values.album_artist),
        ("Album", current.album, values.album),
        ("Album date", current.date, values.date),
        ("Genre", current.genre, values.genre),
    )
    classical = values.classical_tags
    if classical is None:
        return pairs
    return (
        *pairs,
        ("Work", current.work, classical.work),
        ("Movement name", current.movement_name, classical.movement_name),
        ("Movement number", current.movement_number, str(classical.movement_number)),
    )


def apply_change_rows(
    track: str,
    current: ID3Metadata,
    manifest: MutationManifest,
    *,
    cover_changes: bool = False,
    cover_detail: str | None = None,
    place: Path | None = None,
) -> tuple[ChangeRow, ...]:
    """One track's rows of the write confirmation (0.8.5): its changed tags, its release
    identifiers, its file name or folder, and its cover, in that order.

    0.8.65: each row names its file, its kind and the album and artist it counts under in the
    Apply Changes window's Most changes (the album and album artist after the write).
    0.8.67: ``place``: where the file goes once Navidrome has read its new tags."""

    values = manifest.managed_values
    album = values.album or current.album or ""
    artist = values.album_artist or current.album_artist or values.artist or ""
    group = {"file": str(manifest.source.path), "album": album, "artist": artist}
    rows = [
        ChangeRow(
            track,
            label,
            before,
            after,
            kind="genres" if label == "Genre" else "tags",
            **group,
        )
        for label, before, after in managed_field_pairs(current, manifest)
        if review_values_differ(before, after)
    ]
    musicbrainz = manifest.managed_values.musicbrainz
    if musicbrainz is not None:
        # 0.7.50: the MusicBrainz release identifiers this write sets or removes (the row
        # counts them; its tooltip and the plain text name each one).
        document = musicbrainz.document()
        written = [FIELD_LABELS[name] for name, values in document.items() if values]
        removed = [FIELD_LABELS[name] for name, values in document.items() if not values]
        if written:
            rows.append(
                ChangeRow(
                    track,
                    "MusicBrainz identifiers",
                    None,
                    f"{len(written)} identifiers set",
                    tooltip="MusicBrainz identifiers set: " + ", ".join(written),
                    kind="tags",
                    **group,
                )
            )
        if removed:
            rows.append(
                ChangeRow(
                    track,
                    "MusicBrainz identifiers",
                    f"{len(removed)} identifiers removed",
                    None,
                    tooltip="MusicBrainz identifiers removed: " + ", ".join(removed),
                    kind="tags",
                    **group,
                )
            )
    path_change_kind = mutation_path_change_kind(manifest)
    source, target = manifest.source.path, place or manifest.target_path
    if place is not None:
        path_change_kind = "rename" if place.parent == source.parent else "move"
    if path_change_kind == "rename":
        rows.append(
            ChangeRow(
                track,
                "File name",
                source.name,
                target.name,
                tooltip=f"File name: {source.name} → {target.name} (in {source.parent})",
                kind="names",
                **group,
            )
        )
    elif path_change_kind == "move":
        # The table shows the part of each path that changes; the tooltip the whole path.
        before, after = _changed_path_parts(source, target)
        rows.append(
            ChangeRow(
                track,
                "Location",
                before,
                after,
                tooltip=f"Location: {source} → {target}",
                kind="names",
                **group,
            )
        )
    for move in manifest.companions:
        rows.append(
            ChangeRow(
                track,
                "Copy album image" if move.copy else "Companion file",
                str(move.source.path),
                str(move.target_path),
                kind="companions",
                **group,
            )
        )
    for edit in manifest.playlist_edits:
        for entry in edit.entries:
            rows.append(
                ChangeRow(
                    track,
                    f"Playlist {edit.path.name}, line {entry.line}",
                    entry.before,
                    entry.after,
                    tooltip=str(edit.path),
                    kind="playlists",
                    **group,
                )
            )
    if cover_detail is not None or cover_changes:
        rows.append(
            ChangeRow(
                track,
                "Cover",
                "Current cover",
                cover_detail or "Selected cover",
                kind="covers",
                **group,
            )
        )
    return tuple(rows)


def track_label(title: str | None, artist: str | None, path: Path) -> str:
    """'Afterglow · Neon Atlas', or the file name when the tags name neither."""

    named = " · ".join(value for value in (title, artist) if value)
    return named or path.name


def _changed_path_parts(source: Path, target: Path) -> tuple[str, str]:
    """The two paths below their common folder ("Various Artists\\Hits\\01.mp3" and
    "Neon Atlas\\Afterglow\\01.mp3"); the whole paths when they share nothing."""

    try:
        common = Path(os.path.commonpath([source, target]))
        return str(source.relative_to(common)), str(target.relative_to(common))
    except ValueError:
        return str(source), str(target)


def cover_size_provider(
    width: object, height: object, byte_count: int | None, provider: str
) -> str:
    details = []
    if type(width) is int and type(height) is int and width > 0 and height > 0:
        details.append(f"{width:,} x {height:,} px")
    if byte_count is not None and byte_count > 0:
        details.append(f"{byte_count / 1000:,.2f} kB")
    details.append(provider or "Saved cover")
    return " · ".join(details)


def saved_cover_backup_words(retained: bool) -> str:
    """The promise made for a saved cover in Review or Activity."""
    return (
        "Each cover write has its own Undo in Activity."
        if retained
        else "The old picture is not kept. These cover writes cannot be undone."
    )


def apply_summary(
    count: int, *, renames: int, moves: int, retain_backup: bool, covers: int = 0
) -> str:
    """The write summary of an Apply confirmation: what changes, and how it is kept safe."""

    files = f"{count:,} file{'' if count == 1 else 's'}"
    parts = [f"Tags change in {files}"]
    if renames:
        parts.append(f"{renames:,} file{' is' if renames == 1 else 's are'} renamed")
    if moves:
        parts.append(
            "1 file moves to its album folder"
            if moves == 1
            else f"{moves:,} files move to their album folders"
        )
    what = ", ".join(parts[:-1]) + " and " + parts[-1] if len(parts) > 1 else parts[0]
    safety = (
        "Each file is backed up and verified first, and Activity can undo "
        + ("the change." if count == 1 else "the whole batch.")
        if retain_backup
        else "Each file is verified first; Activity keeps the record, but backups are not kept "
        "(Settings > Backups and recovery), so file Undo is unavailable."
    )
    artwork = (
        f" {covers:,} cover{'s' if covers != 1 else ''} to embed. "
        + saved_cover_backup_words(retain_backup)
        if covers
        else ""
    )
    return f"{what}.{artwork} {safety}"


def apply_steps(backup_root: Path, *, retain_backup: bool, batch: bool) -> tuple[str, ...]:
    """The transaction steps of an Apply, folded under "How this is done"."""

    return (
        "Check each file is exactly as it was when you approved it."
        if batch
        else "Check the file is exactly as it was when you approved it.",
        f"Back up each file under {backup_root} and verify the copy."
        if batch
        else f"Back up the file under {backup_root} and verify the copy.",
        "Write only the listed tag and path changes into a staged copy and verify it.",
        "Put the verified copy in place without replacing any other file; for a rename or a move, "
        "retire the old path only after the new one is verified.",
        *(
            ("If any file fails, restore every file already written, in reverse order.",)
            if batch
            else ()
        ),
        "Keep the verified backups and record the change in Activity so Undo can restore it."
        if retain_backup
        else "Record the change in Activity, then release the temporary backups.",
    )


def review_item_has_path_change(
    item: ReviewQueueItem,
    *,
    settings: UserSettings,
    available_roots: tuple[Path, ...],
) -> bool:
    """Project a queue row through the same safe naming policy used by Apply."""

    return (
        review_item_path_change_kind(item, settings=settings, available_roots=available_roots)
        != "none"
    )


def _path_is_in_operation_scope(
    path: Path,
    *,
    roots: tuple[ScanRoot, ...],
    files: tuple[Path, ...],
) -> bool:
    """Return whether a Review path belongs to the exact visible Library scope."""

    return operation_scope_matcher(roots=roots, files=files)(path)


def operation_scope_matcher(
    *,
    roots: tuple[ScanRoot, ...],
    files: tuple[Path, ...],
) -> Callable[[Path], bool]:
    """``_path_is_in_operation_scope`` for many paths: the scope made absolute once (0.7.80).

    The summary checked each of about 20,000 production Review rows, making every root and file
    absolute again per row (~2 s per summary).
    """

    if not roots and not files:
        return lambda _path: True
    selected = frozenset(file.absolute() for file in files)
    scope_roots = tuple((root.path.absolute(), root.recursive) for root in roots)

    def matches(path: Path) -> bool:
        source = path.absolute()
        if source in selected:
            return True
        return any(
            source == root or (source.is_relative_to(root) and (recursive or source.parent == root))
            for root, recursive in scope_roots
        )

    return matches


def review_state_word(
    item: ReviewQueueItem,
    *,
    has_metadata_changes: bool,
    artwork_updated: bool,
    has_path_change: bool = False,
    comparison_complete: bool = False,
) -> str:
    """Describe Review readiness only after a complete current-tag comparison."""

    return review_state_word_pair(
        item,
        has_metadata_changes=has_metadata_changes,
        artwork_updated=artwork_updated,
        comparison_complete=comparison_complete,
    )[has_path_change]
