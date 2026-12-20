"""Reapply captured Library and Review filters before a playlist preview."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from beatneat.application.confidence_calibration import displayed_confidence
from beatneat.application.gui_yield import pause_for_gui
from beatneat.application.review_facets import (
    ReviewDynamic,
    ReviewQuery,
    bits_at,
    facets_of,
    query_bits,
    row_facet_mask,
    sources_of,
)
from beatneat.application.review_lists import read_kept_tracks, read_review_list_facts
from beatneat.application.review_queue_paths import path_change_kinds
from beatneat.application.review_rows import (
    review_item_has_metadata_changes,
    review_item_requires_album_recheck,
    review_item_requires_identity_recheck,
    review_search_text,
)
from beatneat.db.repositories import RootRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.domain.pipeline import ReviewState

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from beatneat.domain.playlist_source_filters import PlaylistReviewScope


def playlist_review_inputs(session: Session) -> tuple[dict[str, Any], tuple[Path, ...]]:
    """The entire saved settings document and available roots in the caller's snapshot."""
    settings = UserSettingsRepository(session).read()
    roots = tuple(
        sorted(root.path for root in RootRepository(session).list_roots() if root.available)
    )
    return settings.model_dump(), roots


def playlist_review_track_ids(session: Session, scope: PlaylistReviewScope) -> set[int]:
    """Use Review's facet grammar and current proposals independently of desktop widgets."""
    if scope.state == "kept":
        if "issue:letters" in scope.facets:
            return set()
        return {
            item.inventory_record_id
            for item in read_kept_tracks(session)
            if all(
                term
                in " ".join(
                    str(value or "")
                    for value in (item.path, item.title, item.artist, item.album, item.reason)
                ).casefold()
                for term in scope.terms
            )
        }
    settings = UserSettingsRepository(session).load()
    items = IdentificationReviewRepository(session, settings=settings).list_full_queue(processes=1)
    if not items:
        return set()
    roots = tuple(root.path for root in RootRepository(session).list_roots() if root.available)
    path_kinds = (
        path_change_kinds(items, settings=settings, roots=roots)
        if scope.facets or scope.state == "approved"
        else ("none",) * len(items)
    )
    flags, folders, decide, awaiting, applied = [], [], [], [], []
    searched, held, skipped = [], [], []
    held_ids = read_review_list_facts(session).held
    for index, (item, kind) in enumerate(zip(items, path_kinds, strict=True)):
        pause_for_gui()
        changes = review_item_has_metadata_changes(item)
        needs_attention = review_item_requires_album_recheck(
            item
        ) or review_item_requires_identity_recheck(item)
        shown = displayed_confidence(
            item.confidence_score,
            item.evidence_confidence,
            settings.research_confidence_routing,
            threshold=scope.threshold,
            evidence_json=item.evidence_confidence_json,
        )
        flags.append(
            row_facet_mask(
                item, path_kind=kind, attention=needs_attention, shown=shown, has_changes=changes
            )
        )
        folders.append(str(Path(item.path).parent).casefold())
        written = item.candidate_status == "applied"
        decide.append(item.review_state == ReviewState.REQUIRED.value and not written)
        awaiting.append(
            item.review_state == ReviewState.APPROVED.value
            and not written
            and item.effective_change_state != "no_changes"
            and (changes or kind != "none")
        )
        applied.append(written)
        searchable = review_search_text(item) if scope.terms else ""
        if scope.terms and all(term in searchable for term in scope.terms):
            searched.append(index)
        if item.inventory_record_id in held_ids:
            held.append(index)
        if item.inventory_record_id in scope.skipped_ids:
            skipped.append(index)
    facets = facets_of(
        flags, items, folders=folders, decide=decide, awaits_apply=awaiting, applied=applied
    )
    if "issue:letters" in scope.facets:
        from beatneat.application.letter_filter import letter_bits

        facets.bits["issue:letters"] = letter_bits(session, settings, items)
    dynamic = ReviewDynamic(
        threshold_percent=scope.threshold,
        held=bits_at(held, len(items)),
        skipped=bits_at(skipped, len(items)),
        search=bits_at(searched, len(items)) if scope.terms else None,
    )
    query = ReviewQuery(scope.state, frozenset(scope.facets), scope.terms)
    return {
        items[index].inventory_record_id for index in sources_of(query_bits(facets, query, dynamic))
    }
