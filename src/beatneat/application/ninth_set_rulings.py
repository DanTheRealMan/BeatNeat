"""Rules (da), (dc) and (de) in Deep Research (0.7.96, part A), applied after rules (bz)-(cf)
(``DeepResearchService._with_ninth_set_rulings``).

Each ruling is the default of a setting (``AlbumChoicePolicy``) and only orders, dates, titles and
labels research proposals; a reviewer or a proven Full Auto route writes them:

* (da) ``album_choice_independent_debut``: an act's independent debut album later replaced by a
  (major-label) album of the act carrying the same recordings counts as the original album
  (Vanilla Ice "Ice Ice Baby": Hooked, 1989, not To the Extreme, 1990; Ludacris: Incognegro, not
  Back for the First Time); ``major_label_album`` lets the album that replaced it lead;
* (dc) ``album_choice_remaster_outtake_date``: an outtake first released on an album's remaster
  or deluxe edition takes the original album's date (Robin Trower "Day of the Eagle (outtake 2)"
  on the 2007 Bridge of Sighs, dated 1974) and is no bonus track ruling a demotes;
  ``edition_date`` keeps the edition's own date (ruling p);
* (de) ``album_title_original_edition``: the album title as printed on the decided original
  edition: look-alike characters normalized, a stylization in another script read through the
  release group's title (Ministry "Psalm 69" for "ΚΕΦΑΛΗΞΘ"), a regional retitle of the same
  year following the original country's edition (T'Pau "Bridge of Spies", not the US "T'Pau");
  rulings ad, ae and aw keep their titles. ``chosen_release`` keeps the chosen release's title.

Rulings (cv), (cw), (cx), (db), (df) and (dg) act inside the passes they refine
(``deep_research_service``: the identity check and bb's file-name check, the long version, the
near-match mix, the VA album edition, the date's source order, the single and soundtrack order).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import replace
from typing import TYPE_CHECKING, Final

from beatneat.application.deep_research_service import (
    _is_official_dated,
    _Recordings,
    _research_identity_agrees,
    _with_marker,
    _without_marker,
)
from beatneat.application.fifth_set_rulings import (
    _act_release,
    _editions,
    _first_order,
    _is_album,
    _release_of,
    _track_titles,
    _with_ruling_lead,
)
from beatneat.application.release_policy import (
    BEST_KNOWN_TITLE_MARKER,
    BONUS_EDITION_TRACK_MARKER,
    INDEPENDENT_DEBUT_ALBUM_MARKER,
    LATER_ALBUM_BONUS_TRACK_MARKER,
    MAJOR_LABEL_ALBUM_MARKER,
    ORIGINAL_TITLE_MARKER,
    PRINTED_TITLE_MARKER,
    REGIONAL_TITLE_KEPT_MARKER,
    REGIONAL_TWIN_TITLE_MARKER,
    REMASTER_OUTTAKE_DATE_MARKER,
    is_compilation_context,
    original_album_display_title,
    release_date_order,
)
from beatneat.domain.album_title import album_title_key, base_album_title
from beatneat.domain.curation_rules_0794 import is_demo_release
from beatneat.domain.curation_rules_0796 import (
    is_other_script_stylization,
    names_remaster,
    printed_title,
    same_recordings,
)
from beatneat.domain.identification import CandidateProposal
from beatneat.providers.musicbrainz import MusicBrainzRecording, MusicBrainzRelease

if TYPE_CHECKING:
    from beatneat.application.deep_research_service import DeepResearchService
    from beatneat.db.repositories import InventoryRecord

_Proposals = tuple[CandidateProposal, ...]
_Outcome = tuple[_Proposals, str | None]
# Ruling dc: a take a title names as an outtake or an alternate take ("(outtake 2)", "(alternate
# take)", "(take 3)", "(previously unreleased)").
_OUTTAKE: Final = re.compile(
    r"\b(?:out-?takes?|alternate\s+(?:take|version|mix)|alt\.?\s+take|take\s+\d+|"
    r"previously\s+unreleased|unreleased\s+(?:take|version))\b",
    re.IGNORECASE,
)
# Ruling dc: an edition of an album that is a remaster, deluxe or expanded reissue.
_REISSUE_EDITION: Final = re.compile(
    r"\b(?:deluxe|expanded|anniversary|legacy|special\s+edition|collector'?s\s+edition|"
    r"bonus\s+tracks?)\b",
    re.IGNORECASE,
)
# Ruling de: a regional retitle came out within this many years of the original edition (a later
# retitled reissue is ruling ae's).
_REGIONAL_YEARS: Final = 1
# Ruling de: research marks that already decided a title by another ruling (ad, ae, aw).
_TITLE_RULING_MARKERS: Final = (
    REGIONAL_TITLE_KEPT_MARKER,
    BEST_KNOWN_TITLE_MARKER,
    ORIGINAL_TITLE_MARKER,
    REGIONAL_TWIN_TITLE_MARKER,
)


def with_ninth_set_rulings(
    service: DeepResearchService,
    inventory: InventoryRecord,
    proposals: _Proposals,
    recordings: _Recordings,
) -> tuple[_Proposals, tuple[str, ...]]:
    """The rulings (da), (dc) and (de) in turn on research's proposals; the run notes they add."""

    rules: tuple[
        Callable[[DeepResearchService, InventoryRecord, _Proposals, _Recordings], _Outcome], ...
    ] = (_independent_debut, _remaster_outtake_date, _printed_titles)
    notes: list[str] = []
    for rule in rules:
        if not proposals:
            break
        proposals, note = rule(service, inventory, proposals, recordings)
        if note:
            notes.append(note)
    return proposals, tuple(notes)


# ---- ruling da: an independent debut later replaced ----------------------------------------------


def _act_album(release: MusicBrainzRelease, recording: MusicBrainzRecording) -> bool:
    return bool(
        _is_album(release)
        and not is_demo_release(release)
        and not is_compilation_context(release, recording_artist=recording.artist_credit)
        and _act_release(release, recording)
    )


def _independent_debut(
    service: DeepResearchService,
    inventory: InventoryRecord,
    proposals: _Proposals,
    recordings: _Recordings,
) -> _Outcome:
    """Ruling da (``album_choice_independent_debut``): two regular albums of the act (no demo, no
    compilation) carry the song, and the later one carries at least half of the earlier one's
    songs (both first tracklists read): it replaced the act's independent debut with the same
    recordings. ``original_album`` lets the earlier album lead (INDEPENDENT_DEBUT_ALBUM_MARKER);
    ``major_label_album`` lets the album that replaced it lead (MAJOR_LABEL_ALBUM_MARKER)."""

    choice = service._policy.independent_debut
    lead = proposals[0]
    found = _release_of(recordings, lead.provider_release_id)
    if found is None:
        return proposals, None
    release, owner = found
    if not _act_album(release, owner):
        return proposals, None
    albums = [
        (item, recording)
        for recording, _cue, _hit, _score in recordings
        if _research_identity_agrees(
            inventory, title=recording.title, artist=recording.artist_credit
        )
        for item in recording.releases
        if item.release_group_id
        and item.release_group_id != release.release_group_id
        and _act_album(item, recording)
    ]
    if choice == "original_album":
        earlier = [pair for pair in albums if _first_order(pair[0]) < _first_order(release)]
        if not earlier:
            return proposals, None
        debut, carrier = min(earlier, key=lambda pair: _first_order(pair[0]))
        later = release
    else:
        replacing = [pair for pair in albums if _first_order(pair[0]) > _first_order(release)]
        if not replacing:
            return proposals, None
        later, carrier = min(replacing, key=lambda pair: _first_order(pair[0]))
        debut = release
    debut_titles = _track_titles(_editions(service, debut.release_group_id))
    later_titles = _track_titles(_editions(service, later.release_group_id))
    if not (debut_titles and later_titles and same_recordings(debut_titles, later_titles)):
        return proposals, None
    if choice == "original_album":
        return (
            _with_ruling_lead(
                proposals,
                debut,
                carrier,
                INDEPENDENT_DEBUT_ALBUM_MARKER,
                f'the act\'s debut "{debut.title}" counts as the original album over '
                f'"{later.title}", which replaced it with the same recordings (Independent '
                "debut replaced later)",
            ),
            f'The act\'s independent debut "{debut.title}" counts as the original album; '
            f'"{later.title}" replaced it with the same recordings (Independent debut replaced '
            "later).",
        )
    return (
        _with_ruling_lead(
            proposals,
            later,
            carrier,
            MAJOR_LABEL_ALBUM_MARKER,
            (
                f'"{later.title}" replaced the act\'s debut "{debut.title}" with the same '
                f"recordings. Your Independent debut replaced later setting chooses the "
                f"replacement."
            ),
        ),
        f'"{later.title}" replaced the act\'s debut "{debut.title}" and leads '
        "under your Independent debut replaced later setting.",
    )


# ---- ruling dc: an outtake on a remaster ---------------------------------------------------------


def names_outtake(*texts: str | None) -> bool:
    """A title naming an outtake or an alternate take (ruling dc)."""

    return any(_OUTTAKE.search(text or "") for text in texts)


def _is_reissue_edition(release: MusicBrainzRelease) -> bool:
    """A remaster, deluxe or expanded edition: named so, or dated after its group's first year."""

    texts = (release.title, release.disambiguation, release.release_group_title)
    if names_remaster(*texts) or any(_REISSUE_EDITION.search(text or "") for text in texts):
        return True
    first = release_date_order(release.release_group_first_release_date)
    own = release_date_order(release.date)
    return first[0] < 9999 and own[0] < 9999 and own[0] > first[0]


def _remaster_outtake_date(
    service: DeepResearchService,
    inventory: InventoryRecord,
    proposals: _Proposals,
    recordings: _Recordings,
) -> _Outcome:
    """Ruling dc (``album_choice_remaster_outtake_date``): a proposal of an album's remaster or
    deluxe edition for a file (or recording) titled as an outtake: the album keeps its own title
    (the edition qualifier dropped), loses research's bonus-track marks (it is the outtake's only
    release, ruling p) and, under ``original_album_date``, takes the original album's date;
    ``edition_date`` keeps the edition's date. Marked REMASTER_OUTTAKE_DATE_MARKER."""

    choice = service._policy.remaster_outtake_date
    changed: list[CandidateProposal] = []
    touched = False
    for proposal in proposals:
        found = _release_of(recordings, proposal.provider_release_id)
        if (
            found is None
            or not names_outtake(inventory.title, proposal.title, found[1].title)
            or not _is_reissue_edition(found[0])
            or not _is_album(found[0])
        ):
            changed.append(proposal)
            continue
        release = found[0]
        summary = proposal.query_summary
        for marker in (BONUS_EDITION_TRACK_MARKER, LATER_ALBUM_BONUS_TRACK_MARKER):
            summary = _without_marker(summary, marker)
        summary = _with_marker(summary, REMASTER_OUTTAKE_DATE_MARKER)
        updated = replace(
            proposal,
            album=original_album_display_title(release, source="release_title"),
            query_summary=summary,
        )
        if choice == "original_album_date" and release.release_group_first_release_date:
            updated = replace(
                updated, original_release_date=release.release_group_first_release_date
            )
        changed.append(updated)
        touched = True
    if not touched:
        return proposals, None
    return tuple(changed), (
        "An outtake first released on the album's remaster or deluxe edition keeps the album's "
        + (
            "original date (Outtake on a remaster)."
            if choice == "original_album_date"
            else ("title with the edition's own date under your Outtake on a remaster setting.")
        )
    )


# ---- ruling de: the title printed on the original edition ----------------------------------------


def _original_edition(
    release: MusicBrainzRelease, recording: MusicBrainzRecording
) -> MusicBrainzRelease | None:
    """The group's earliest official dated release among the recording's (its original
    edition, so its country is the original country)."""

    group = [
        item
        for item in recording.releases
        if item.release_group_id
        and item.release_group_id == release.release_group_id
        and _is_official_dated(item)
    ]
    if not group:
        return None
    return min(group, key=lambda item: (release_date_order(item.date), item.release_id))


def _editions_titled(
    recording: MusicBrainzRecording, release: MusicBrainzRelease, title: str
) -> int:
    """How many official editions of ``release``'s group carry ``title`` (ruling ae's best-known
    title, the one most editions carry, is never renamed by ruling de)."""

    key = album_title_key(base_album_title(title))
    return sum(
        1
        for item in recording.releases
        if item.release_group_id == release.release_group_id
        and _is_official_dated(item)
        and album_title_key(
            base_album_title(original_album_display_title(item, source="release_title"))
        )
        == key
    )


def _printed_titles(
    service: DeepResearchService,
    inventory: InventoryRecord,
    proposals: _Proposals,
    recordings: _Recordings,
) -> _Outcome:
    """Ruling de (``album_title_original_edition = printed_original_edition``, with
    ``album_title_source = release_title``): every proposal's album title as printed on the
    decided original edition: look-alikes written as the real characters; a stylization in
    another script read through the release group's title; and a regional retitle (another
    country's edition within a year of the original) the original edition's title, unless ruling
    ad, ae or aw already decided the title. Changed titles are marked PRINTED_TITLE_MARKER."""

    policy = service._policy
    if (
        policy.album_title_original_edition != "printed_original_edition"
        or policy.album_title_source != "release_title"
    ):
        return proposals, None
    changed: list[CandidateProposal] = []
    notes: list[str] = []
    for proposal in proposals:
        album = proposal.album
        if not album:
            changed.append(proposal)
            continue
        title = printed_title(album) or album
        found = _release_of(recordings, proposal.provider_release_id)
        if found is not None:
            release, owner = found
            group_title = release.release_group_title
            if group_title and is_other_script_stylization(album, group_title):
                title = printed_title(group_title) or title
            elif not any(marker in proposal.query_summary for marker in _TITLE_RULING_MARKERS):
                original = _original_edition(release, owner)
                if original is not None and original.release_id != release.release_id:
                    shown = original_album_display_title(original, source="release_title")
                    first = release_date_order(original.date)[0]
                    own = release_date_order(release.date)[0]
                    if (
                        album_title_key(base_album_title(shown))
                        != album_title_key(base_album_title(album))
                        and (original.country or "") != (release.country or "")
                        and own - first <= _REGIONAL_YEARS
                        and _editions_titled(owner, release, album)
                        <= _editions_titled(owner, release, shown)
                    ):
                        title = printed_title(shown, group_title=group_title) or title
        if title == album:
            changed.append(proposal)
            continue
        notes.append(f'"{album}" is written "{title}"')
        changed.append(
            replace(
                proposal,
                album=title,
                query_summary=_with_marker(proposal.query_summary, PRINTED_TITLE_MARKER),
            )
        )
    if not notes:
        return proposals, None
    return tuple(changed), (
        "The album title as printed on the decided original edition (Album title from the "
        "original edition): " + "; ".join(dict.fromkeys(notes)) + "."
    )


__all__ = ["names_outtake", "with_ninth_set_rulings"]
