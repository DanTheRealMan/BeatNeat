"""What one Review queue row proposes and needs, UI-free (0.8.62, T0913).

Moved here from ``ui/review_items.py`` and ``ui/review_queue_index.py`` (which re-export them),
so the desktop's Review and Review in a browser read a row the same way: whether it changes
tags, whether it still needs a decision, whether it needs a recheck, and the folded text the
search box matches. 0.8.64: and the Integrity column's badge (a damaged source, or a finding of
an older audit version).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from pathlib import Path
from typing import Final

from beatneat.application.metadata_comparison import metadata_values_differ
from beatneat.application.metadata_comparison import review_values_differ as review_values_differ
from beatneat.application.proposal_quality import (
    RESEARCH_FOUND_SAME_SONG,
    proposal_has_filename_identity_conflict,
)
from beatneat.application.release_policy import proposal_requires_original_album_recheck
from beatneat.application.review_warnings import approval_warnings
from beatneat.domain.curation_rules import is_charity_ensemble, name_list
from beatneat.domain.genre_values import split_genre_values
from beatneat.domain.identification import MANUAL_VALUES_PROVIDER, ReviewQueueItem
from beatneat.domain.library import metadata_inspection_current
from beatneat.domain.metadata import normalize_position
from beatneat.domain.pipeline import LOOKING_UP, ReviewState
from beatneat.domain.source_damage import DAMAGED_SOURCE_BADGE, OUTDATED_LABEL

REVIEW_FIELD_LABELS: Final = {
    "title": "Title",
    "artist": "Artist",
    "album": "Album",
    "album_artist": "Album artist",
    "date": "Date",
    "genre": "Genre",
    "composer": "Composer",
    "producer": "Producer",
    "publisher": "Publisher",
    "track": "Track",
    "disc": "Disc",
}


def album_artist_kept_with_artist(
    *,
    artist_kept: bool,
    album_kept: bool,
    artist: str | None,
    current_album_artist: str | None,
    proposed_album_artist: str | None,
) -> bool:
    """Keep the file's exact album artist when it follows the artist the reviewer kept."""
    return artist_kept and (
        album_kept
        or (
            bool(current_album_artist)
            and not metadata_values_differ(current_album_artist, artist)
            and not metadata_values_differ(proposed_album_artist or artist, artist)
        )
    )


def charity_ensemble_uses_various_artists(
    artist: str | None, *, policy: str, additional_names: str
) -> bool:
    return policy == "various_artists" and is_charity_ensemble(
        artist, name_list(additional_names, label="charity ensemble name")
    )


def _position_text(number: int | None, total: int | None) -> str:
    if number is None:
        return ""
    return f"{number}/{total}" if total else str(number)


def review_field_pairs(item: ReviewQueueItem) -> tuple[tuple[str, str | None, str | None], ...]:
    """Carry omitted values forward. An explicit removal has no proposed value."""
    track = normalize_position(item.current_track_number, item.current_track_total)
    disc = normalize_position(item.current_disc_number, item.current_disc_total)
    positions = item.proposed_positions
    before_genre = "; ".join(split_genre_values((item.current_genre,)))
    after_genre = (
        None
        if item.proposed_genre is None
        else "; ".join(split_genre_values((item.proposed_genre,)))
    )
    pairs = (
        ("title", item.current_title, item.proposed_title),
        ("artist", item.current_artist, item.proposed_artist),
        ("album", item.current_album, item.proposed_album),
        ("album_artist", item.current_album_artist, item.proposed_album_artist),
        ("date", item.current_date, item.proposed_date),
        ("genre", before_genre, after_genre),
        ("composer", item.current_composer, item.proposed_composer),
        ("producer", item.current_producer, item.proposed_producer),
        ("publisher", item.current_publisher, item.proposed_publisher),
        (
            "track",
            _position_text(*track),
            None if positions is None else _position_text(*positions[:2]),
        ),
        (
            "disc",
            _position_text(*disc),
            None if positions is None else _position_text(*positions[2:]),
        ),
    )
    return tuple(
        (name, before, None if name in item.cleared_fields else before if after is None else after)
        for name, before, after in pairs
    )


def review_item_has_metadata_changes(item: ReviewQueueItem) -> bool:
    """Return whether the queue summary contains at least one actual tag proposal."""
    kept = dict(item.own_edits)
    return (bool(item.date_choices) and "date" not in kept) or any(
        name not in kept and review_values_differ(before, after)
        for name, before, after in review_field_pairs(item)
    )


def review_item_requires_user_action(
    item: ReviewQueueItem, *, has_path_change: bool = False
) -> bool:
    """Return whether a current queue row still needs a human Review decision."""

    return item.apply_undone or bool(
        item.review_state == ReviewState.REQUIRED.value
        and (
            review_item_has_metadata_changes(item)
            or item.current_artwork_count == 0
            or item.trusted_tag_folder is not None
            or has_path_change
        )
    )


def review_item_requires_album_recheck(item: ReviewQueueItem) -> bool:
    """Return whether current or historical evidence fails original-album policy."""

    if item.provider == MANUAL_VALUES_PROVIDER:
        # Reviewer-supplied values (0.7.17) are the reviewer's answer, not unproven provider
        # evidence; research cannot re-derive them, so no recheck is recommended.
        return False
    if item.review_state == ReviewState.APPROVED.value and item.candidate_status != "applied":
        # A fresh explicit approval is authoritative for the current proposal. Historical
        # applied evidence remains eligible so old collection choices can enter the newer
        # original-album pipeline without blocking a user's present approval decision.
        return False
    if item.effective_change_state == "no_changes" and item.candidate_status == "selected":
        # An explicit current-session Keep Current decision is durable user intent. Historical
        # applied evidence remains eligible below because old collection proposals must be able
        # to enter the new original-album pipeline.
        return False
    return proposal_requires_original_album_recheck(
        item.proposed_album,
        item.reason,
        provider=item.provider,
    )


def review_item_requires_identity_recheck(item: ReviewQueueItem) -> bool:
    """Return whether current proposed identity conflicts with an explicit filename cue."""

    return bool(
        item.effective_change_state == "metadata_changes"
        and item.candidate_status == "proposed"
        and proposal_has_filename_identity_conflict(item)
    )


def review_item_waits_for_date_choice(item: ReviewQueueItem) -> bool:
    """Whether conflicting dates are the only managed tag choice on a pending row."""
    return (
        item.review_state == ReviewState.REQUIRED.value
        and item.automatic_date_conflict
        and "date" not in dict(item.own_edits)
        and all(
            name == "date" or not review_values_differ(before, after)
            for name, before, after in review_field_pairs(item)
        )
    )


def review_item_can_approve_in_bulk(item: ReviewQueueItem) -> bool:
    """An undecided row whose managed changes have no album or filename recheck."""
    return (
        item.review_state == ReviewState.REQUIRED.value
        and review_item_has_metadata_changes(item)
        and not review_item_requires_album_recheck(item)
        and not review_item_requires_identity_recheck(item)
        and not approval_warnings(item)
        and not item.apply_undone
    )


def review_item_has_date_change(item: ReviewQueueItem) -> bool:
    """Whether this pending proposal offers a different date for approval."""
    return (
        "date" not in item.field_policy_kept
        and "date" not in dict(item.own_edits)
        and item.proposed_date is not None
        and review_values_differ(item.current_date, item.proposed_date)
    )


def respelled_artist(items: Iterable[ReviewQueueItem]) -> tuple[str, int] | None:
    """0.9.10: the artist most of these tracks get in another spelling than research's own (your
    own pick, a preferred spelling, the Library's), and how many: the question's one example."""

    found = Counter(
        item.proposed_artist
        for item in items
        if item.researched_artist is not None and item.proposed_artist != item.current_artist
    )
    return max(found.items(), key=lambda one: one[1]) if found else None


def filename_artist_alias_guidance(item: ReviewQueueItem) -> str | None:
    if item.filename_artist_alias is None:
        return None
    return (
        f'The file name\'s artist, "{item.filename_artist_alias}", '
        f'is another name of "{item.proposed_artist}".'
    )


def filename_disagreement_guidance(item: ReviewQueueItem, *, file_name: str | None = None) -> str:
    current = Path(item.path).name if file_name is None else file_name
    researched = f"{item.researched_artist or item.proposed_artist} - {item.proposed_title}"
    choice = "Approve the proposed choices or use Keep on the File name row."
    if RESEARCH_FOUND_SAME_SONG in item.reason:
        return (
            f'File name disagrees. The file is named "{current}". '
            f'Research again found the same song, "{researched}". {choice}'
        )
    return (
        f'File name disagrees. The file is named "{current}" and research found "{researched}". '
        f"{choice} You can choose Research again."
    )


def review_search_text(item: ReviewQueueItem) -> str:
    """The folded text Review's filter box matches its terms in (``all(term in text)``)."""

    return " ".join(
        str(value or "")
        for value in (
            Path(item.path).name,
            item.path,
            item.current_artist,
            item.proposed_artist,
            item.current_title,
            item.proposed_title,
            item.current_album,
            item.proposed_album,
            item.provider,
            item.review_state,
            item.candidate_status,
            item.duration_integrity,
            item.duration_kind,
            item.reason,
            undone_label(item) if item.apply_undone else None,
            *approval_warnings(item),
            "damaged source" if item.damaged_source else None,
            item.damage_summary,
        )
    ).casefold()


def undone_label(item: ReviewQueueItem) -> str:
    at = "" if item.undone_at is None else f" at {item.undone_at.astimezone():%H:%M}"
    # The cover the approval saved stays; nothing writes it until a new approval.
    return f"Undone{at}{' · Cover kept' if item.undone_cover_kept else ''}"


def review_state_word_pair(
    item: ReviewQueueItem,
    *,
    has_metadata_changes: bool,
    artwork_updated: bool,
    comparison_complete: bool = False,
    rechecks: tuple[bool, bool] | None = None,
) -> tuple[str, str]:
    """``review_state_word`` without and with a path change (0.8.36, part RA).

    Only the path change depends on the naming settings; the checks before it (the identity and
    album rechecks, the inspection version: the costly part) do not. Review's queue index keeps
    both words of every row, so a saved naming setting picks one per row instead of checking
    every row again (98 s for 200,000 rows on the GUI thread before 0.8.36). ``rechecks``: the
    row's ``(review_item_requires_identity_recheck, review_item_requires_album_recheck)``, when
    the caller has them already."""

    if item.recording_check_pending and item.reason.startswith(LOOKING_UP):
        return (LOOKING_UP,) * 2
    if (
        item.review_state == ReviewState.NOT_READY.value
        and item.candidate_status == "proposed"
        and item.effective_change_state == "no_changes"
        and not has_metadata_changes
    ):
        return ("Already so", "Ready · Filename/Path Change")
    if rechecks is None:
        identity_recheck = review_item_requires_identity_recheck(item)
        album_recheck: bool | None = None
    else:
        identity_recheck, album_recheck = rechecks
    if identity_recheck:
        word = "File name disagrees"
    elif item.candidate_status == "applied":
        if item.apply_undone:
            word = undone_label(item)
            return word, word
        if item.saved_cover:
            return "Applied · Cover waiting", "Applied · Cover waiting"
        if album_recheck is None:
            album_recheck = review_item_requires_album_recheck(item)
        applied = "Applied · Undo available"
        word = "Album Recheck Needed" if album_recheck else applied
    elif artwork_updated:
        word = "Artwork updated · Undo available"
    elif item.review_state == ReviewState.APPROVED.value:
        if item.saved_cover:
            # 0.8.65: the approval saved a cover that Apply embeds (it read "No Changes", shown
            # as Up to date, when no tag changed, and the cover was easy to lose sight of).
            return (
                "Approved · Cover" if has_metadata_changes else "Approved · Cover only",
                "Approved · Cover",
            )
        return ("Approved" if has_metadata_changes else "No Changes", "Approved")
    elif album_recheck if album_recheck is not None else review_item_requires_album_recheck(item):
        word = "Album Recheck Needed"
    elif not comparison_complete and not metadata_inspection_current(
        item.metadata_inspection_version, item.path
    ):
        word = "Rescan Needed"
    elif has_metadata_changes:
        word = "Ready · Metadata Changes"
    else:
        return (
            "Artwork Needed" if item.current_artwork_count == 0 else "No Changes",
            "Ready · Filename/Path Change",
        )
    return (word, word)


# 0.8.62: one bit each, a queue row's facts (``review_row_facts``): what Review's decisions ask
# of every selected row, kept per row with the queue index.
FACT_IDENTITY_RECHECK: Final = 1
FACT_ALBUM_RECHECK: Final = 2
FACT_REQUIRED: Final = 4
FACT_APPROVED: Final = 8
FACT_DAMAGED: Final = 16
# Approved and not written yet: what the next Apply writes, and what Undo the decision undoes.
FACT_APPROVED_PENDING: Final = 32
# 0.8.65: the row's approval saved a cover that no write has embedded yet (``saved_cover``), so
# Review finds the few such rows among any number of approved ones without reading each row.
FACT_SAVED_COVER: Final = 64


def review_item_approved_not_written(item: ReviewQueueItem) -> bool:
    """Approved and not written yet: the next Apply writes it; Undo the decision (U) takes it
    out again (0.8.62: Skip does not)."""

    return item.review_state == ReviewState.APPROVED.value and item.candidate_status != "applied"


def review_row_facts(item: ReviewQueueItem, rechecks: tuple[bool, bool] | None = None) -> int:
    """One queue row's facts (0.8.62): whether it needs an identity or an album recheck
    (``rechecks``: ``(review_item_requires_identity_recheck, review_item_requires_album_recheck)``
    when the caller has them), whether it waits for a decision or is approved, and whether its
    file is a damaged source."""

    if rechecks is None:
        rechecks = (
            review_item_requires_identity_recheck(item),
            review_item_requires_album_recheck(item),
        )
    facts = (FACT_IDENTITY_RECHECK if rechecks[0] else 0) | (
        FACT_ALBUM_RECHECK if rechecks[1] else 0
    )
    if item.decision_state == ReviewState.REQUIRED.value:
        facts |= FACT_REQUIRED
    elif item.review_state == ReviewState.APPROVED.value:
        facts |= FACT_APPROVED
        if item.candidate_status != "applied":
            facts |= FACT_APPROVED_PENDING
    if item.damaged_source:
        facts |= FACT_DAMAGED
    if item.saved_cover:
        facts |= FACT_SAVED_COVER
    return facts


def review_damage_lines(item: ReviewQueueItem) -> tuple[str, ...]:
    """The plain-language damage of a Review row's file, one finding per line (0.7.40)."""

    return item.damage_findings if item.damaged_source else ()


def review_damage_badge(item: ReviewQueueItem) -> str | None:
    """The Integrity column's badge for a damaged source's proposal, or None. 0.8.63: a saved
    verdict from an older audit version says so ("Checked by an older version: check again"),
    never Damaged source. 0.8.64: moved here from ``ui/review_items.py`` (which re-exports it),
    so the desktop's Review and Review in a browser show the same badge."""

    if item.integrity_outdated:
        return OUTDATED_LABEL
    if not item.damaged_source:
        return None
    lines = review_damage_lines(item)
    return f"{DAMAGED_SOURCE_BADGE} · {lines[0]}" if lines else DAMAGED_SOURCE_BADGE


__all__ = [
    "FACT_ALBUM_RECHECK",
    "FACT_APPROVED",
    "FACT_APPROVED_PENDING",
    "FACT_DAMAGED",
    "FACT_IDENTITY_RECHECK",
    "FACT_REQUIRED",
    "FACT_SAVED_COVER",
    "REVIEW_FIELD_LABELS",
    "review_damage_badge",
    "review_damage_lines",
    "review_field_pairs",
    "review_item_approved_not_written",
    "review_item_can_approve_in_bulk",
    "review_item_has_metadata_changes",
    "review_item_requires_album_recheck",
    "review_item_requires_identity_recheck",
    "review_item_requires_user_action",
    "review_row_facts",
    "review_search_text",
    "review_state_word_pair",
    "review_values_differ",
]
