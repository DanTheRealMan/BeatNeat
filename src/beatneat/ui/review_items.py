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
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Literal

from beatneat.application.artwork_mutation import ArtworkProvenance
from beatneat.application.artwork_service import ArtworkCandidate
from beatneat.application.backup_policy import requires_review_backup
from beatneat.application.home_overview import plural
from beatneat.application.mutation_plan import MutationManifest, mutation_path_change_kind
from beatneat.application.recovery_limit import format_bytes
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
from beatneat.application.why_builder import WhyContext
from beatneat.audio.id3_reader import ID3Metadata
from beatneat.config import UserSettings
from beatneat.domain.duration import DURATION_KIND_LABELS
from beatneat.domain.identification import (
    CandidateRecord,
    ReviewQueueItem,
)
from beatneat.domain.release_identity import FIELD_LABELS
from beatneat.domain.scope import ScanRoot
from beatneat.domain.sort_names import SortNamePlan
from beatneat.providers.artwork import ArtworkImageBytes
from beatneat.providers.artwork_policy import REVIEWER_FILE_PROVIDER
from beatneat.providers.reviewer_artwork import file_url_path, read_reviewer_image_file
from beatneat.ui import messages_activity
from beatneat.ui import messages_review as run_words
from beatneat.ui import review_messages as words
from beatneat.ui.classical_credits import credit_label, credit_note
from beatneat.ui.conductor import conductor_note
from beatneat.ui.disc_titles import disc_title_note
from beatneat.ui.review_confidence import review_confidence
from beatneat.ui.review_removals import removed as removal_label
from beatneat.ui.song_artists import (
    artist_list,
    song_artist_note,
    tag_version_count,
    tag_version_warning,
)

if TYPE_CHECKING:
    from beatneat.ui.write_confirmation import ChangeRow

# 0.7.74: the settings a Review queue row is read with (IdentificationReviewRepository reads
# them when it opens): a change reads the queue again after a settings save.
REVIEW_QUEUE_SETTINGS: Final = frozenset(
    {
        "featured_artist_policy",
        "featured_artist_join_style",
        "reviewer_decisions_close_research",
        "trusted_tag_folders",
    }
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
NO_COVER_PROPOSED_TEXT: Final = words.DETAIL_NO_ART.text


def proposed_cover_status_text(
    state: CoverSearchState, found: int, *, online_lookups: bool = True
) -> str:
    """The proposed cover's caption while no cover is chosen (0.8.58): it said "Choose an artwork
    candidate below" whether or not any cover had been found, and none was below (the covers
    moved to the evidence drawer in 0.8.5)."""

    if found == 1:
        return words.DETAIL_CHOOSE_COVER()
    if found > 1:
        return words.DETAIL_CHOOSE_COVERS(count=found)
    if state == "searching":
        return words.DETAIL_LOOKING()
    if state == "searched":
        return words.DETAIL_NO_MORE()
    if state == "stopped":
        return words.DETAIL_STOPPED()
    if not online_lookups:
        return words.NO_ONLINE()
    return words.DETAIL_NO_ART()


def artwork_candidate_list_text(
    candidate: ArtworkCandidate, payload: ArtworkImageBytes | None = None
) -> str:
    """Return one honest candidate label for preview and available source dimensions."""

    image = candidate.image
    label = "/".join(image.types) or words.DETAIL_IMG_ID(code=str(image.image_id))
    measured = payload or candidate.thumbnail
    available = _artwork_available_dimensions(image.image_url)
    if (
        measured is not None
        and available is not None
        and available != (measured.width, measured.height)
    ):
        dimensions = words.DETAIL_DIMS(
            available=f"{available[0]} x {available[1]}",
            preview=f"{measured.width} x {measured.height}",
        )
    elif measured is not None:
        dimensions = f"{measured.width} x {measured.height} px"
    elif available is not None:
        dimensions = words.DETAIL_PIXELS(available=f"{available[0]} x {available[1]}")
    else:
        dimensions = words.DETAIL_UNAVAILABLE()
    # 0.7.24: another act's album of the same title is offered but never recommended.
    source = (
        words.DETAIL_ANOTHER(provider=image.provider_name)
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


def applied_summary(item: ReviewQueueItem, matched: WhyContext | None) -> str:
    """Compare recorded values without presenting a match snapshot as the original file."""
    if matched is None:
        return words.STATE_APPLIED()
    lines = [
        f"{field()} · {old or '—'} → {new or '—'}"
        for field, old, new in (
            (words.FIELD_TITLE, matched.title, item.proposed_title),
            (words.FIELD_ARTIST, matched.artist, item.proposed_artist),
            (words.FIELD_ALBUM, matched.album, item.proposed_album),
            (words.FIELD_DATE, matched.date, item.proposed_date),
            (words.FIELD_GENRE, matched.genre, item.proposed_genre),
        )
        if old != new and new is not None
    ]
    return "\n".join([words.MATCH_APPROVED(), *lines]) if lines else words.STATE_APPLIED()


def candidate_choice_presentations(
    candidates: Sequence[CandidateRecord],
    settings: UserSettings | None = None,
    *,
    current_title: str | None = None,
    show_score: bool = True,
) -> tuple[tuple[str, str], ...]:
    """Describe only release fields that distinguish otherwise similar candidates."""

    if not candidates:
        return ()
    # Compare stable field keys. Translated fields may share a caption.
    captions = {
        "Album": words.FIELD_ALBUM,
        "Date": words.WHY_DATE,
        "Edition": words.DETAIL_EDITION,
        "Provider": words.DETAIL_PROVIDER,
        "Recording": words.DETAIL_RECORDING,
        "Release": words.RELEASE_PICKER,
    }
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
        meter, mode = review_confidence(candidate, settings, current_title=current_title)
        rank_label = (
            words.DETAIL_RECOMMENDED(number=candidate.rank)
            if index == 0 and candidate.rank != 1
            else words.RANK(rank=candidate.rank)
        )
        discriminators: list[str] = []
        tooltip_rows: list[str] = []
        for label, accessor in comparisons:
            value = str(accessor(candidate))
            caption = captions[label]()
            tooltip_rows.append(f"{caption}: {value}")
            if label not in varying_labels or label == "Album":
                continue
            compact_value = value
            if label in {"Recording", "Release"} and value != "—":
                compact_value = value[:12]
            discriminators.append(f"{caption}: {compact_value}")
        if not discriminators:
            recording_id = candidate.provider_recording_id or candidate.id
            discriminators.append(words.RECORDING(code=recording_id[:12]))
        label = " · ".join(
            (candidate.album or candidate.title, meter.value, rank_label, *discriminators)
        )
        if len(candidates) == 1:
            release = candidate.album or candidate.title
            date = candidate.original_release_date or candidate.release_date
            if date and date[:4].isdigit():
                release = f"{release} ({date[:4]})"
            label = f"{release} · {meter.value}" if show_score else release

        tooltip = "\n".join(
            (
                f"{words.RANK(rank=candidate.rank)} · {meter.value} · {meter.word}",
                mode,
                f"{words.FIELD_TITLE()}: {candidate.title}",
                f"{words.FIELD_ARTIST()}: {candidate.artist}",
                *tooltip_rows,
                words.DETAIL_TIP(),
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


def _managed_fields(
    current: ID3Metadata, manifest: MutationManifest
) -> tuple[tuple[str, str, str | None, str | None], ...]:
    """Keep field identity and real tag values separate from the translated labels."""

    values = manifest.managed_values
    pairs: list[tuple[str, str, str | None, str | None]] = [
        ("title", words.FIELD_TITLE(), current.title, values.title),
        ("artist", words.FIELD_ARTIST(), "; ".join(current.artists) or None, values.artist),
        ("album_artist", words.FIELD_ALBUM_ARTIST(), current.album_artist, values.album_artist),
        ("album", words.FIELD_ALBUM(), current.album, values.album),
        ("date", words.FIELD_DATE(), current.date, values.date),
        ("genre", words.FIELD_GENRE(), current.genre, values.genre),
    ]

    def position(number: int | None, total: int | None) -> str | None:
        if total is not None:
            return f"{number or ''}/{total}"
        return str(number) if number is not None else None

    if "track" in values.cleared:
        track = position(current.track_number, current.track_total)
        pairs.append(("track", words.FIELD_TRACK(), track, None))
    if "disc" in values.cleared:
        disc = position(current.disc_number, current.disc_total)
        pairs.append(("disc", words.FIELD_DISC(), disc, None))
    if values.disc_title is not None and values.disc_title.changes:
        pairs.append(
            (
                "disc_title",
                words.FIELD_DISC_TITLE(disc=values.disc_number)
                if values.disc_number is not None
                else words.FIELD_WRITTEN_DISC_TITLE(),
                values.disc_title.previous,
                values.disc_title.title,
            )
        )
    if (artists := values.song_artists) is not None and artists.changes():
        pairs.append(
            (
                "song_artists",
                words.FIELD_SONG_ARTISTS(),
                artist_list(artists.previous) or None,
                artist_list(artists.values) or None,
            )
        )
        if (version := artists.changes().get("tag_version")) is not None:
            pairs.append(
                (
                    "tag_version",
                    words.FIELD_TAG_VERSION(),
                    "".join(version["current"] or ()) or None,
                    "".join(version["planned"] or ()),
                )
            )
    if (conductor := values.conductor) is not None and conductor.value:
        pairs.append(("conductor", words.FIELD_CONDUCTOR(), None, conductor.value))
    for credit in (values.orchestra, values.soloists):
        if credit is not None and credit.values:
            pairs.append((credit.role, credit_label(credit.role), None, "; ".join(credit.values)))
    classical = values.classical_tags
    if values.sort_names is not None:
        for key, change in values.sort_names.changes().items():
            label = (
                words.FIELD_ARTIST_SORT()
                if key == "artist_sort"
                else words.FIELD_ALBUM_ARTIST_SORT()
            )
            pairs.append((key, label, change["current"], change["planned"]))
    if classical is None:
        return tuple(pairs)
    return (
        *pairs,
        ("work", "Work", current.work, classical.work),
        ("movement_name", "Movement name", current.movement_name, classical.movement_name),
        (
            "movement_number",
            "Movement number",
            current.movement_number,
            str(classical.movement_number),
        ),
    )


def _sort_skip(plan: SortNamePlan) -> str:
    labels = {
        words.SORT_ROLE_EXISTING.text: words.SORT_ROLE_EXISTING,
        words.SORT_ROLE_PROTECTED.text: words.SORT_ROLE_PROTECTED,
        words.SORT_ROLE_JOINT.text: words.SORT_ROLE_JOINT,
        words.SORT_ROLE_CREDIT.text: words.SORT_ROLE_CREDIT,
        words.SORT_ROLE_ALIAS.text: words.SORT_ROLE_ALIAS,
        words.SORT_ROLE_IDS.text: words.SORT_ROLE_IDS,
        words.SORT_ROLE_NO_ID.text: words.SORT_ROLE_NO_ID,
        words.SORT_ROLE_MISSING_ID.text: words.SORT_ROLE_MISSING_ID,
        words.SORT_ROLE_MAIN.text: words.SORT_ROLE_MAIN,
        words.SORT_ROLE_OFFLINE.text: words.SORT_ROLE_OFFLINE,
        words.SORT_ROLE_UNUSABLE.text: words.SORT_ROLE_UNUSABLE,
    }
    skipped = []
    for name, reason in (
        (words.FIELD_ARTIST_SORT, plan.artist_reason),
        (words.FIELD_ALBUM_ARTIST_SORT, plan.album_artist_reason),
    ):
        if reason:
            explanation = labels.get(reason, words.SORT_NAMES_MISMATCH)()
            skipped.append(f"{name()} · {explanation}")
    if not skipped and plan.values is None:
        summary = {
            "present": words.SORT_NAMES_PRESENT,
            "unsupported": words.SORT_NAMES_UNSUPPORTED,
            "needs_research": words.SORT_NAMES_NEED_RESEARCH,
            "mismatch": words.SORT_NAMES_MISMATCH,
            "no_release": words.SORT_ROLE_ABSENT,
        }[plan.status]()
        skipped.append(words.SORT_NAMES_SKIP(reason=summary))
    if plan.cleared_album_artist_sort and not (plan.values and plan.values.album_artist_sort):
        skipped.append(words.SORT_ROLE_CLEAR())
    return " ".join(skipped)


def sort_name_summary(manifests: Sequence[MutationManifest]) -> str:
    plans = [plan for m in manifests if (plan := m.managed_values.sort_names) is not None]
    skipped = [line for plan in plans if (line := _sort_skip(plan))]
    result = " " + words.SORT_NAMES_SOURCE() if any(p.values for p in plans) else ""
    if len(plans) == 1 and skipped:
        result += " " + skipped[0]
    elif skipped:
        result += " " + words.SORT_NAMES_SKIPPED_COUNT(count=len(skipped))
    return result


def sort_name_details(manifests: Sequence[MutationManifest]) -> tuple[str, ...]:
    return tuple(
        f"{manifest.source.path.name} · {skipped}"
        for manifest in manifests
        if (plan := manifest.managed_values.sort_names) is not None
        and (skipped := _sort_skip(plan))
    )


def managed_field_pairs(
    current: ID3Metadata, manifest: MutationManifest
) -> tuple[tuple[str, str | None, str | None], ...]:
    """Pairs for the unchanged list. Explicit removals always belong in the change table."""

    return tuple(
        (label, before, after)
        for name, label, before, after in _managed_fields(current, manifest)
        if name not in manifest.managed_values.cleared
        and not (
            name in {"artist_sort", "album_artist_sort", "disc_title", "song_artists"}
            and after is None
        )
    )


def folder_rest_rows(folders: Iterable[Mapping[str, Any]]) -> tuple[ChangeRow, ...]:
    """0.9.2: one row for each album whose other files move along (a preview's documents)."""
    from beatneat.ui.write_confirmation import ChangeRow

    return tuple(
        ChangeRow(
            Path(str(folder["folder"])).name,
            plural(int(folder["count"]), "other file") if folder["count"] else "Old folder",
            str(folder["folder"]),
            str(folder["target"]) if folder["count"] else "Removed once it is empty",
            tooltip=str(folder["message"]),
            kind="companions",
        )
        for folder in folders
    )


def other_files_text(
    moving: Iterable[Mapping[str, Any]], staying: Iterable[Mapping[str, Any]]
) -> str:
    """0.9.2: every file that moves along with an album or stays, by its folder."""

    def part(title: str, folder: Mapping[str, Any]) -> str:
        names = [str(name) for name in folder["names"]]
        more = int(folder["count"]) - len(names)
        return "\n".join((title, *names, *((f"and {more:,} more",) if more > 0 else ())))

    return "\n\n".join(
        (
            *(
                part(f"Move along from {folder['folder']} to {folder['target']}:", folder)
                for folder in moving
                if folder["count"]
            ),
            *(
                part(" ".join((f"Stay in {folder['folder']}:", str(folder["reason"]))), folder)
                for folder in staying
            ),
        )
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
    from beatneat.ui.write_confirmation import ChangeRow

    values = manifest.managed_values
    album = values.album or current.album or ""
    artist = values.album_artist or current.album_artist or values.artist or ""
    group = {"file": str(manifest.source.path), "album": album, "artist": artist}
    rows = [
        ChangeRow(
            track,
            label,
            before,
            removal_label()
            if name in values.cleared
            or (
                name in {"artist_sort", "album_artist_sort", "disc_title", "song_artists"}
                and after is None
            )
            else after,
            tooltip=(
                song_artist_note(values.song_artists)
                if name == "song_artists" and values.song_artists is not None
                else conductor_note(values.conductor)
                if name == "conductor" and values.conductor is not None
                else credit_note(values.orchestra)
                if name == "orchestra" and values.orchestra is not None
                else credit_note(values.soloists)
                if name == "soloists" and values.soloists is not None
                else disc_title_note(values.disc_title)
                if name == "disc_title" and values.disc_title is not None
                else words.TAG_VERSION_NOTE()
                if name == "tag_version"
                else words.SORT_NAMES_SOURCE()
                if name in {"artist_sort", "album_artist_sort"} and after is not None
                else ""
            ),
            kind="genres" if name == "genre" else "tags",
            **group,
        )
        for name, label, before, after in _managed_fields(current, manifest)
        if name in values.cleared
        or name in {"artist_sort", "album_artist_sort", "disc_title", "song_artists"}
        or review_values_differ(before, after)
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
                "Current cover" if current.artwork_count else None,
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
        details.append(f"{byte_count / 1000:,.2f} KB")
    details.append(provider or "Saved cover")
    return " · ".join(details)


def saved_cover_backup_words(kept: int, count: int) -> str:
    """The promise made for a saved cover in Review or Activity."""
    if kept == count:
        return words.ACTIVITY_COVERS_WITH_BACKUP()
    history = run_words.RUN_HISTORY_UNDO()
    if kept:
        return f"{messages_activity.RETAINED_COPIES(kept=kept, count=count)} {history}"
    return history


def apply_backup_count(manifests: Sequence[MutationManifest], retain_backup: bool) -> int:
    """How many members will have a verified original after Apply."""
    return len(manifests) if retain_backup else sum(map(requires_review_backup, manifests))


def undo_promise(kept: int, count: int) -> str:
    """How an Apply that keeps the originals of ``kept`` of its ``count`` songs is undone."""
    return run_words.RUN_HISTORY_UNDO() if kept else words.APPLY_HISTORY_UNDO()


def tag_version_warnings(manifests: Sequence[MutationManifest]) -> tuple[str, ...]:
    """Flag a new tag version where the person sees problems, before the change table."""
    return tuple(filter(None, (tag_version_warning(tag_version_count(manifests)),)))


def apply_summary(
    manifests: Sequence[MutationManifest],
    *,
    renames: int,
    moves: int,
    retain_backup: bool,
    cover_paths: Collection[Path] = (),
    show_backup_size: bool = False,
) -> str:
    """The write summary of an Apply confirmation: what changes, and how it is kept safe."""

    count = len(manifests)
    kept = apply_backup_count(manifests, retain_backup)
    covers = len(cover_paths)
    cleared = {name for manifest in manifests for name in manifest.managed_values.cleared}
    if (
        count == 1
        and not (renames or moves or covers or cleared or show_backup_size)
        and retain_backup
    ):
        return words.APPLY_SUMMARY()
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
    if cleared:
        fields = (
            ("date", words.FIELD_DATE()),
            ("genre", words.FIELD_GENRE()),
            ("track", words.APPLY_REMOVE_TRACK()),
            ("disc", words.APPLY_REMOVE_DISC()),
        )
        what += ". " + words.APPLY_REMOVE_FIELDS(
            fields=", ".join(label for name, label in fields if name in cleared)
        )
    safety = (
        (words.APPLY_RETAINED_ONE() if count == 1 else words.APPLY_RETAINED_ALL())
        if kept == count
        else undo_promise(kept, count)
    )
    if show_backup_size and count and kept == count:
        root = manifests[0].backup_path
        safety = words.APPLY_BACKUP_ESTIMATE(
            size=format_bytes(sum(m.backup_bytes for m in manifests)),
            drive=root.drive or root.anchor,
        )
    artwork = ""
    if covers:
        originals = [
            m for m in manifests if retain_backup or requires_review_backup(m, cover_paths)
        ]
        copies = sum(m.backup_count for m in originals) + covers
        size = sum(m.backup_bytes for m in originals) + sum(
            m.source.size_bytes for m in manifests if m.source.path in cover_paths
        )
        artwork = (
            f" {covers:,} cover{'s' if covers != 1 else ''} to embed. "
            + saved_cover_backup_words(covers, covers)
        )
        safety = run_words.RUN_KEEP(count=f"{copies:,}", size=format_bytes(size))
        if len(originals) < count:
            safety += " " + run_words.RUN_HISTORY_UNDO()
    return f"{what}.{artwork} {safety}".rstrip()


def apply_steps(
    backup_root: Path,
    *,
    retain_backup: bool,
    batch: bool,
    mixed: bool = False,
) -> tuple[str, ...]:
    """The transaction steps of an Apply, folded under "How this is done"."""

    return (
        "Check each file is exactly as it was when you approved it."
        if batch
        else words.CHECK_FIRST(),
        f"Back up each file under {backup_root} and verify the copy."
        if batch
        else words.BACK_UP(folder=str(backup_root)),
        words.STAGE(),
        words.PROMOTE(),
        *(
            ("If any file fails, restore every file already written, in reverse order.",)
            if batch
            else ()
        ),
        run_words.RUN_HISTORY_UNDO()
        if mixed
        else words.KEEP_BACKUP()
        if retain_backup
        else words.APPLY_HISTORY_STEP(),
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
