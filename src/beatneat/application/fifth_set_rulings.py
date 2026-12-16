"""Rules (bz)-(cf) in Deep Research (0.7.94, part B), applied after rule (by)
(``DeepResearchService._with_fifth_set_rulings``).

Each ruling is the default of a setting (``AlbumChoicePolicy``) and only orders, builds and labels
research proposals; a reviewer or a proven Full Auto route writes them:

* (bz) ``album_choice_demo_album``: an act's own demo album counts as its album unless a later
  regular album of the act carries the same songs (Full Blown Rose "Demos 2004");
* (ca) ``album_choice_score_cue_soundtrack``: a score cue first on a Various Artists song
  soundtrack keeps it over the composer's later score album of the same film;
* (cb) ``album_choice_bbc_session_soundtrack``: an archival BBC recording first on a Various
  Artists soundtrack takes the act's BBC album when it came out within a year, else the
  soundtrack;
* (cc) ``album_choice_remix_album``: a remix first released on the act's single takes the act's
  later remix album as "the later album", confirmed by a library copy's fingerprint when one is
  on the remix album (example: MusicBrainz merged the Hot Rod Herman remix with the remix
  album's mix, whose copies fingerprint 0.26 apart);
* (cd) ``album_choice_radio_edit_collection``: a single's radio edit of a track the act's own
  collection added only in a later edition takes the collection, dated by ruling ba (Baz Luhrmann
  "Everybody's Free (To Wear Sunscreen)");
* (ce) ``album_choice_foreign_edition_album``: a Various Artists original whose later artist album
  carries the song only on a foreign edition takes that edition (Jet "Hey Kids");
* (cf) ``album_choice_bonus_disc_b_side``: a B-side first sold on a special edition's bonus disc
  takes that edition over the act's later B-sides collection (Moby "Whispering Wind").

A proposal of a release research did not propose is built from MusicBrainz's release chronology
(``_proposal_from_release``) and marked RULING_0794_BUILT_PROPOSAL_MARKER (Review).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from beatneat.application.deep_research_service import (
    _ACT_COLLECTION_MARKERS,
    _date_parts,
    _edition_track_for,
    _is_official_dated,
    _is_same_song_by,
    _is_soundtrack_album_release,
    _local_duration,
    _padded_date_parts,
    _promoted_first,
    _proposal_from_release,
    _Recordings,
    _release_order,
    _research_identity_agrees,
    _with_marker,
    _without_marker,
    _year_prefix,
)
from beatneat.application.identification_service import _edition_label
from beatneat.application.library_copies import approved_copies
from beatneat.application.release_album_credit import (
    joint_album_artist,
    release_credit_album_artist,
)
from beatneat.application.release_policy import (
    BBC_SESSIONS_ALBUM_MARKER,
    BBC_SOUNDTRACK_KEPT_MARKER,
    BONUS_DISC_B_SIDE_EDITION_MARKER,
    BONUS_EDITION_TRACK_MARKER,
    BONUS_ONLY_ARTIST_ALBUM_MARKER,
    DEMO_ALBUM_COUNTS_MARKER,
    DEMO_ALBUM_REPLACED_MARKER,
    EDITION_OTHER_RECORDING_MARKER,
    FOREIGN_EDITION_ALBUM_MARKER,
    JOINT_ALBUM_CREDIT_MARKER,
    LATER_ALBUM_BONUS_TRACK_MARKER,
    RADIO_EDIT_COLLECTION_MARKER,
    RELEASE_CREDIT_ALBUM_ARTIST_MARKER,
    REMIX_ALBUM_LATER_ALBUM_MARKER,
    REMIX_ALBUM_UNCONFIRMED_MARKER,
    RULING_0794_BUILT_PROPOSAL_MARKER,
    SCORE_CUE_VA_SOUNDTRACK_MARKER,
    VA_ORIGINAL_MARKER,
    VARIOUS_ARTISTS,
    is_compilation_context,
    is_original_single_context,
    looks_like_compilation_title,
    looks_like_remix_album_title,
    original_album_display_title,
    recording_only_on_late_editions,
    release_belongs_to_recording_artist,
    release_date_order,
    various_artists_release_credit,
)
from beatneat.application.rule_conflicts import RULE_CONFLICT_MARKER, rule_conflict_evidence
from beatneat.domain.album_title import album_title_key, base_album_title
from beatneat.domain.artist_names import artist_spelling_key
from beatneat.domain.curation_rule_names import rule_name
from beatneat.domain.curation_rules_0794 import (
    is_b_sides_title,
    is_bbc_title,
    is_demo_release,
    names_radio_edit,
    names_score,
    replaces_songs,
    same_film,
    within_one_year,
)
from beatneat.domain.identification import CandidateProposal, EvidenceItem
from beatneat.providers.http import ProviderHttpError, ProviderResponseError
from beatneat.providers.musicbrainz import (
    MusicBrainzEdition,
    MusicBrainzEditionTrack,
    MusicBrainzRecording,
    MusicBrainzRelease,
)

if TYPE_CHECKING:
    from beatneat.application.deep_research_service import DeepResearchService
    from beatneat.db.repositories import InventoryRecord

_Proposals = tuple[CandidateProposal, ...]
_Outcome = tuple[_Proposals, str | None]


def with_fifth_set_rulings(
    service: DeepResearchService,
    inventory: InventoryRecord,
    proposals: _Proposals,
    recordings: _Recordings,
) -> tuple[_Proposals, tuple[str, ...]]:
    """The rulings (bz)-(cf) in turn on research's proposals; the run notes they add."""

    rules: tuple[
        Callable[[DeepResearchService, InventoryRecord, _Proposals, _Recordings], _Outcome], ...
    ] = (
        _score_cue_soundtrack,
        _bbc_session,
        _demo_album,
        _remix_album,
        _radio_edit_collection,
        _foreign_edition,
        _bonus_disc_b_side,
    )
    notes: list[str] = []
    for rule in rules:
        if not proposals:
            break
        proposals, note = rule(service, inventory, proposals, recordings)
        if note:
            notes.append(note)
    return proposals, tuple(notes)


# ---- shared helpers ----------------------------------------------------------------------------


def _release_of(
    recordings: _Recordings, release_id: str | None
) -> tuple[MusicBrainzRelease, MusicBrainzRecording] | None:
    """The release ``release_id`` names and the opened recording that carries it."""

    if not release_id:
        return None
    for recording, _cue, _hit, _score in recordings:
        for release in recording.releases:
            if release.release_id == release_id:
                return release, recording
    return None


def _first_order(release: MusicBrainzRelease) -> tuple[tuple[int, ...], str]:
    """A release's group by its first release date (the date its album first came out)."""

    return (
        release_date_order(release.release_group_first_release_date or release.date),
        release.release_id,
    )


def _edition_order(edition: MusicBrainzEdition) -> tuple[tuple[int, int, int], str]:
    return (_padded_date_parts(_date_parts(edition.date) or (9999,)), edition.release_id)


def _editions(service: DeepResearchService, group_id: str | None) -> tuple[MusicBrainzEdition, ...]:
    """A release group's official editions (one cached browse), or nothing."""

    reader = getattr(service._musicbrainz, "release_group_editions", None)
    if reader is None or not group_id:
        return ()
    try:
        return tuple(service._musicbrainz_call(reader, group_id))
    except (ProviderHttpError, ProviderResponseError, TypeError, ValueError):
        return ()


def _marked(proposals: _Proposals, marker: str) -> _Proposals:
    lead = proposals[0]
    return (replace(lead, query_summary=_with_marker(lead.query_summary, marker)), *proposals[1:])


def _with_ruling_lead(
    proposals: _Proposals,
    release: MusicBrainzRelease,
    owner: MusicBrainzRecording,
    marker: str,
    note: str,
    *,
    dated: str | None = None,
) -> _Proposals:
    """``release`` leads, marked ``marker``: research's own proposal of it (the release or its
    group), else one built on the lead from MusicBrainz's release chronology, marked
    RULING_0794_BUILT_PROPOSAL_MARKER too (Review). ``dated`` overrides the proposal's dates."""

    group = release.release_group_id
    for index, proposal in enumerate(proposals):
        if proposal.provider_release_id == release.release_id or (
            group and proposal.release_group_id == group
        ):
            taken = replace(proposal, query_summary=_with_marker(proposal.query_summary, marker))
            if dated:
                taken = replace(taken, release_date=dated, original_release_date=dated)
            return _promoted_first(taken, (*proposals[:index], *proposals[index + 1 :]))
    built = _proposal_from_release(proposals[0], owner, release, marker, note)
    built = replace(
        built, query_summary=_with_marker(built.query_summary, RULING_0794_BUILT_PROPOSAL_MARKER)
    )
    if dated:
        built = replace(built, release_date=dated, original_release_date=dated)
    return _promoted_first(built, proposals)


def _act_release(release: MusicBrainzRelease, recording: MusicBrainzRecording) -> bool:
    """An official, dated release credited to the recording's own act (no Various Artists)."""

    return bool(
        _is_official_dated(release)
        and not various_artists_release_credit(release)
        and release_belongs_to_recording_artist(release, recording.artist_credit)
    )


def _is_album(release: MusicBrainzRelease) -> bool:
    return (release.primary_type or "").casefold() == "album"


# ---- ruling ca: a score cue on a song soundtrack -------------------------------------------------


def _score_cue_soundtrack(
    service: DeepResearchService,
    inventory: InventoryRecord,
    proposals: _Proposals,
    recordings: _Recordings,
) -> _Outcome:
    """Ruling ca (``album_choice_score_cue_soundtrack = va_soundtrack``): research's lead is the
    composer's own score album (a soundtrack credited to the recording's act alone, typically by
    ruling e), and the same recording came out earlier on a Various Artists soundtrack of the same
    film (or the lead's title names a score): that song soundtrack leads, album artist Various
    Artists."""

    if service._policy.score_cue_soundtrack != "va_soundtrack":
        return proposals, None
    found = _release_of(recordings, proposals[0].provider_release_id)
    if found is None:
        return proposals, None
    release, owner = found
    if not (_is_soundtrack_album_release(release) and _act_release(release, owner)):
        return proposals, None
    score_title = names_score(release.title) or names_score(release.release_group_title)
    earlier = [
        item
        for item in owner.releases
        if item.release_group_id != release.release_group_id
        and _is_soundtrack_album_release(item)
        and various_artists_release_credit(item)
        and _is_official_dated(item)
        and _first_order(item) < _first_order(release)
        and (
            score_title
            or same_film(item.title, release.title)
            or same_film(item.release_group_title, release.release_group_title)
        )
    ]
    if not earlier:
        return proposals, None
    target = min(earlier, key=_first_order)
    return (
        _with_ruling_lead(
            proposals,
            target,
            owner,
            SCORE_CUE_VA_SOUNDTRACK_MARKER,
            "the score cue first came out on this Various Artists song soundtrack; the "
            "composer's later score album does not replace it (Score cue on a song soundtrack)",
        ),
        f'The score cue first came out on "{target.title}", a Various Artists song soundtrack; '
        f'the composer\'s later score album "{release.title}" does not replace it (Score cue '
        "on a song soundtrack).",
    )


# ---- ruling cb: an archival BBC recording ------------------------------------------------------


def _bbc_session(
    service: DeepResearchService,
    inventory: InventoryRecord,
    proposals: _Proposals,
    recordings: _Recordings,
) -> _Outcome:
    """Ruling cb (``album_choice_bbc_session_soundtrack``): research's lead is a Various Artists
    soundtrack and the same recording is on the act's own BBC album ("BBC Sessions", "Live at
    the BBC", "The Peel Sessions"): ``bbc_album_within_year`` lets the BBC album lead when it came
    out within a year of the soundtrack, else marks the soundtrack as kept; ``bbc_album`` lets it
    lead however late; ``soundtrack`` changes nothing."""

    choice = service._policy.bbc_session_soundtrack
    if choice == "soundtrack":
        return proposals, None
    found = _release_of(recordings, proposals[0].provider_release_id)
    if found is None:
        return proposals, None
    release, owner = found
    if not (_is_soundtrack_album_release(release) and various_artists_release_credit(release)):
        return proposals, None
    bbc = [
        item
        for item in owner.releases
        if item.release_group_id != release.release_group_id
        and (is_bbc_title(item.title) or is_bbc_title(item.release_group_title))
        and _act_release(item, owner)
    ]
    if not bbc:
        return proposals, None
    target = min(bbc, key=_first_order)
    soundtrack_date = release.release_group_first_release_date or release.date
    bbc_date = target.release_group_first_release_date or target.date
    within = within_one_year(soundtrack_date, bbc_date)
    if choice == "bbc_album" or within:
        return (
            _with_ruling_lead(
                proposals,
                target,
                owner,
                BBC_SESSIONS_ALBUM_MARKER,
                "the act's own BBC album of this archival BBC recording"
                + (" came out within a year of the soundtrack" if within else "")
                + " (BBC recording first on a soundtrack)",
            ),
            f'The archival BBC recording takes the act\'s BBC album "{target.title}" '
            f'({bbc_date or "undated"}) over the soundtrack "{release.title}" '
            f"({soundtrack_date or 'undated'}) (BBC recording first on a soundtrack).",
        )
    return _marked(proposals, BBC_SOUNDTRACK_KEPT_MARKER), (
        f'The act\'s BBC album "{target.title}" ({bbc_date or "undated"}) came more than a year '
        f'after the soundtrack "{release.title}", which stays (BBC recording first on a '
        "soundtrack)."
    )


# ---- ruling bz: an act's own demo album ----------------------------------------------------------


def _track_titles(editions: Sequence[MusicBrainzEdition]) -> tuple[str, ...]:
    """The tracklist of a group's earliest dated edition with tracks (its first edition)."""

    listed = [edition for edition in editions if edition.tracks]
    if not listed:
        return ()
    first = min(listed, key=_edition_order)
    return tuple(track.title for track in first.tracks)


def _demo_album(
    service: DeepResearchService,
    inventory: InventoryRecord,
    proposals: _Proposals,
    recordings: _Recordings,
) -> _Outcome:
    """Ruling bz (``album_choice_demo_album``): research's lead is the act's own demo album
    (``is_demo_release``). ``album_unless_replaced``: a later regular album of the act (an Album,
    no demo, no compilation) that carries the song and at least half of the demo's songs (both
    tracklists read) leads, marked DEMO_ALBUM_REPLACED_MARKER; otherwise the demo keeps the lead,
    marked DEMO_ALBUM_COUNTS_MARKER. ``not_album``: the earliest regular album of the song, else
    research's next proposal that is no demo, leads. ``always_album`` changes nothing."""

    choice = service._policy.demo_album
    if choice == "always_album":
        return proposals, None
    lead = proposals[0]
    found = _release_of(recordings, lead.provider_release_id)
    if found is None:
        return proposals, None
    release, owner = found
    if not is_demo_release(release) or various_artists_release_credit(release):
        return proposals, None
    albums = [
        (item, recording)
        for recording, _cue, _hit, _score in recordings
        if _research_identity_agrees(
            inventory, title=recording.title, artist=recording.artist_credit
        )
        for item in recording.releases
        if item.release_group_id != release.release_group_id
        and _is_album(item)
        and not is_demo_release(item)
        and not is_compilation_context(item, recording_artist=recording.artist_credit)
        and _act_release(item, owner)
    ]
    if choice == "not_album":
        if albums:
            target, carrier = min(albums, key=lambda pair: _first_order(pair[0]))
            return (
                _with_ruling_lead(
                    proposals,
                    target,
                    carrier,
                    DEMO_ALBUM_REPLACED_MARKER,
                    "your Act's own demo album setting excludes the demo",
                ),
                f'The demo album "{release.title}" does not count; "{target.title}" leads.',
            )
        for index, other in enumerate(proposals[1:], start=1):
            other_release = _release_of(recordings, other.provider_release_id)
            if (
                other.album
                and _is_same_song_by(
                    other.title, other.artist, song=lead.title, song_artist=lead.artist
                )
                and not (other_release is not None and is_demo_release(other_release[0]))
            ):
                promoted = replace(
                    other,
                    query_summary=_with_marker(other.query_summary, DEMO_ALBUM_REPLACED_MARKER),
                )
                return _promoted_first(promoted, (*proposals[:index], *proposals[index + 1 :])), (
                    f'The demo album "{release.title}" does not count; "{other.album}" leads.'
                )
        return proposals, None
    later = [pair for pair in albums if _first_order(pair[0]) > _first_order(release)]
    if not later:
        return _marked(proposals, DEMO_ALBUM_COUNTS_MARKER), (
            f'"{release.title}" is the act\'s own demo album and no later album of the act carries '
            "its songs: it counts as the album (Act's own demo album)."
        )
    target, carrier = min(later, key=lambda pair: _first_order(pair[0]))
    demo_titles = _track_titles(_editions(service, release.release_group_id))
    album_titles = _track_titles(_editions(service, target.release_group_id))
    if not (demo_titles and album_titles and replaces_songs(demo_titles, album_titles)):
        return _marked(proposals, DEMO_ALBUM_COUNTS_MARKER), (
            f'"{release.title}" is the act\'s own demo album; the later "{target.title}" does not '
            "carry its songs, so the demo counts as the album (Act's own demo album)."
        )
    return (
        _with_ruling_lead(
            proposals,
            target,
            carrier,
            DEMO_ALBUM_REPLACED_MARKER,
            "the act's later album carries the demo album's songs and replaces it (Act's own "
            "demo album)",
        ),
        f'The act\'s later album "{target.title}" carries the songs of its demo album '
        f'"{release.title}" and replaces it (Act\'s own demo album).',
    )


# ---- ruling cc: a remix album as the later album -------------------------------------------------


def _remix_fingerprint_verdict(
    service: DeepResearchService,
    inventory: InventoryRecord,
    owner: MusicBrainzRecording,
    album: MusicBrainzRelease,
) -> str:
    """``match``, ``mismatch`` or ``unknown``: whether a Library copy on the remix album confirms
    by its stored fingerprint that the file is the album's mix."""

    fingerprint = getattr(inventory, "fingerprint", None)
    if not fingerprint:
        return "unknown"
    copies = approved_copies(
        service._session_factory,
        inventory_id=inventory.id,
        title=inventory.title,
        duration_seconds=_local_duration(inventory),
        fingerprint=fingerprint,
        titles=(owner.title,),
        include_library=True,
        alignment_seconds=service._policy.fingerprint_alignment_seconds,
        containment=service._policy.short_clip_containment,
    )
    key = album_title_key(base_album_title(original_album_display_title(album)))
    on_album = [
        copy
        for copy in copies
        if copy.album
        and album_title_key(base_album_title(copy.album)) == key
        and copy.bit_error_rate is not None
    ]
    if not on_album:
        return "unknown"
    return "match" if any(copy.fingerprint_matches for copy in on_album) else "mismatch"


def _is_remix_file(inventory: InventoryRecord, owner: MusicBrainzRecording) -> bool:
    from beatneat.application.accuracy_engine import recording_version_kind, title_version_kind

    stem = Path(str(inventory.path)).stem
    return (
        title_version_kind(inventory.title) == "remix"
        or title_version_kind(f"({stem.rsplit(' - ', 1)[-1]})") == "remix"
        or recording_version_kind(owner) == "remix"
    )


def _remix_album(
    service: DeepResearchService,
    inventory: InventoryRecord,
    proposals: _Proposals,
    recordings: _Recordings,
) -> _Outcome:
    """Ruling cc (``album_choice_remix_album = later_album``): the file is a remix, research's
    lead is the act's single, and the same recording is on the act's remix album (Album with the
    Remix type or a remix-album title) released after the single: the remix album leads as the
    single's later album (REMIX_ALBUM_LATER_ALBUM_MARKER), under the singles settings
    (``album_choice_single_later_album``, ``album_choice_single_much_later_album``). A Library copy
    on the remix album whose stored fingerprint does not match the file's keeps the single (a
    distinct mix MusicBrainz merged into one recording); without such a copy the remix album is
    marked REMIX_ALBUM_UNCONFIRMED_MARKER (Review)."""

    policy = service._policy
    if policy.remix_album != "later_album" or policy.single_later_album != "later_album":
        return proposals, None
    found = _release_of(recordings, proposals[0].provider_release_id)
    if found is None:
        return proposals, None
    single, owner = found
    if not is_original_single_context(single, recording_artist=owner.artist_credit):
        return proposals, None
    if not _is_remix_file(inventory, owner):
        return proposals, None
    albums = [
        item
        for item in owner.releases
        if _is_album(item)
        and (
            "remix" in {kind.casefold() for kind in item.secondary_types}
            or looks_like_remix_album_title(item.title)
        )
        and _act_release(item, owner)
        and _first_order(item) > _first_order(single)
    ]
    if not albums:
        return proposals, None
    target = min(albums, key=_first_order)
    single_year = _year_prefix(single.release_group_first_release_date or single.date)
    album_year = _year_prefix(target.release_group_first_release_date or target.date)
    if (
        single_year is not None
        and album_year is not None
        and album_year - single_year > policy.much_later_album_years
        and policy.single_much_later_album == "keep_single"
    ):
        return proposals, None
    verdict = _remix_fingerprint_verdict(service, inventory, owner, target)
    if verdict == "mismatch":
        return proposals, (
            f'The remix album "{target.title}" carries this MusicBrainz recording, but its Library '
            "copies do not match the file's fingerprint: another mix, so the single stays "
            "(Remix album after a remix single)."
        )
    led = _with_ruling_lead(
        proposals,
        target,
        owner,
        REMIX_ALBUM_LATER_ALBUM_MARKER,
        "the act's later remix album counts as the remix single's later album (Remix album "
        "after a remix single)",
    )
    if verdict == "unknown":
        led = _marked(led, REMIX_ALBUM_UNCONFIRMED_MARKER)
    return led, (
        f'The remix first released on the single "{single.title}" takes the act\'s later remix '
        f'album "{target.title}" (Remix album after a remix single)'
        + (
            "; a Library copy's fingerprint confirms the mix."
            if verdict == "match"
            else "; no Library copy confirms the mix, so Review confirms it."
        )
    )


# ---- ruling cd: a radio edit of a collection's later track --------------------------------------


def _radio_edit_collection(
    service: DeepResearchService,
    inventory: InventoryRecord,
    proposals: _Proposals,
    recordings: _Recordings,
) -> _Outcome:
    """Ruling cd (``album_choice_radio_edit_collection = collection``): the file is a radio edit,
    research's lead is the act's single, and the act's own collection (an Album typed Compilation
    or titled as one) carries the song only on editions after its first release: the collection
    leads (RADIO_EDIT_COLLECTION_MARKER), dated by ``album_choice_later_main_edition_date`` (its
    original date by default, ruling ba)."""

    policy = service._policy
    if policy.radio_edit_collection != "collection":
        return proposals, None
    lead = proposals[0]
    stem = Path(str(inventory.path)).stem
    found = _release_of(recordings, lead.provider_release_id)
    if found is None:
        return proposals, None
    single, owner = found
    if not any(names_radio_edit(text) for text in (inventory.title, stem, lead.title, owner.title)):
        return proposals, None
    if not is_original_single_context(single, recording_artist=owner.artist_credit):
        return proposals, None
    collections: list[tuple[MusicBrainzRelease, MusicBrainzRecording]] = []
    for recording, _cue, _hit, _score in recordings:
        if not _is_same_song_by(
            recording.title, recording.artist_credit, song=lead.title, song_artist=lead.artist
        ):
            continue
        for item in recording.releases:
            if not item.release_group_id or not _is_album(item) or not _act_release(item, owner):
                continue
            secondary = {kind.casefold() for kind in item.secondary_types}
            titled = looks_like_compilation_title(item.title) or looks_like_compilation_title(
                item.release_group_title or ""
            )
            if "compilation" not in secondary and not titled:
                continue
            if not recording_only_on_late_editions(
                item, releases=recording.releases, maximum_years=0
            ):
                continue
            collections.append((item, recording))
    if not collections:
        return proposals, None
    refused = ""
    if policy.radio_edit_recording == "edit_first_release":
        # 0.7.95 (ruling cm): a radio edit is a recording of its own (ruling ch): the
        # collection takes it only when the collection's edition carries that same edit (the
        # fingerprint names it, or its length fits the file's); otherwise the edit keeps its own
        # first release (the single research leads with).
        own, how = file_recordings(
            service, inventory, recordings, song=lead.title, artist=lead.artist
        )
        own_ids = {recording.recording_id for recording in own}
        same = [pair for pair in collections if pair[1].recording_id in own_ids]
        if not same:
            first = min(collections, key=lambda pair: (_first_order(pair[0]), pair[0].date or ""))
            refused = (
                f'the collection "{first[0].title}" of the act carries another recording '
                f"({first[1].recording_id}) than the file's radio edit "
                f"({how or 'no fingerprint or length to tell'}), so Radio edit of a "
                "collection's later track does not take it: the edit keeps its own first release "
                "(Radio edit on a collection and Ruled edition with another recording)"
            )
            return (
                with_rule_conflict(
                    service,
                    proposals,
                    rules=("(cd)", "(cm)", "(ch)"),
                    winner="(cm)",
                    summary=refused,
                ),
                refused,
            )
        collections = same
    target, carrier = min(collections, key=lambda pair: (_first_order(pair[0]), pair[0].date or ""))
    original = target.release_group_first_release_date or target.date
    dated = original if policy.later_main_edition_date == "original_album_date" else target.date
    return (
        _with_ruling_lead(
            proposals,
            target,
            carrier,
            RADIO_EDIT_COLLECTION_MARKER,
            "the act's collection added the track in a later edition; the radio edit takes the "
            "collection (Radio edit of a collection's later track)",
            dated=dated,
        ),
        f'The radio edit takes the act\'s collection "{target.title}", which added the track in '
        f"a later edition, dated {dated or 'undated'} (Radio edit of a collection's later track).",
    )


# ---- ruling ch: a ruled edition that carries another recording (0.7.95) -------------

# A length within this share (or these seconds) of a recording is that recording's (ruling by's
# take rule, deep_research_service._which_take).
_TAKE_SHARE = 0.03
_TAKE_SECONDS = 4.0


def _fits(local: float, duration_ms: int | None) -> bool:
    if not duration_ms:
        return False
    seconds = duration_ms / 1000
    return abs(local - seconds) <= max(_TAKE_SECONDS, seconds * _TAKE_SHARE)


def file_recordings(
    service: DeepResearchService,
    inventory: InventoryRecord,
    recordings: _Recordings,
    *,
    song: str | None,
    artist: str | None,
) -> tuple[list[MusicBrainzRecording], str]:
    """The opened recordings that are the file's own and how that was told: the ones the file's
    fingerprint names (``fingerprint``: AcoustID leads), else the song's recordings by the act
    whose length the file's fits (``length``); nothing when neither tells."""

    leads = frozenset(getattr(service._track_state, "fingerprint_leads", frozenset()) or ())
    if leads:
        named = [recording for recording, *_rest in recordings if recording.recording_id in leads]
        if named:
            return named, "fingerprint"
    local = _local_duration(inventory)
    if local is None or not song:
        return [], ""
    fitting = [
        recording
        for recording, *_rest in recordings
        if _fits(local, recording.duration_ms)
        and _is_same_song_by(
            recording.title, recording.artist_credit, song=song, song_artist=artist or ""
        )
    ]
    return fitting, ("length" if fitting else "")


def edition_carries_another_recording(
    service: DeepResearchService,
    inventory: InventoryRecord,
    recordings: _Recordings,
    track_recording_id: str | None,
    *,
    song: str | None,
    artist: str | None,
) -> tuple[bool, list[MusicBrainzRecording], str]:
    """Ruling ch: whether the edition's track (``track_recording_id``) is another recording than
    the file's, the file's own recordings and how they were told. Only evidence counts: the
    fingerprint naming other recordings, or (without one) the edition's recording opened with a
    length the file's does not fit while another recording of the song fits it."""

    own, how = file_recordings(service, inventory, recordings, song=song, artist=artist)
    if not own or not track_recording_id:
        return False, own, how
    if track_recording_id in {recording.recording_id for recording in own}:
        return False, own, how
    if how == "length":
        local = _local_duration(inventory)
        other = next(
            (
                recording
                for recording, *_rest in recordings
                if recording.recording_id == track_recording_id
            ),
            None,
        )
        if local is None or other is None or not other.duration_ms:
            return False, own, how
        if _fits(local, other.duration_ms):
            return False, own, how
    return True, own, how


def with_rule_conflict(
    service: DeepResearchService,
    proposals: _Proposals,
    *,
    rules: tuple[str, ...],
    winner: str,
    summary: str,
    source_url: str | None = None,
) -> _Proposals:
    """The lead carries ``rule_conflict`` evidence (both rules, the winner) and the
    informational mark when ``rule_conflict_evidence`` is ``record`` (0.7.95)."""

    if not proposals or getattr(service._policy, "rule_conflict_evidence", "record") != "record":
        return proposals
    lead = proposals[0]
    item = rule_conflict_evidence(
        rules=rules,
        winner=winner,
        summary=summary,
        retrieved_at=lead.retrieved_at,
        source_url=source_url,
    )
    marked = replace(
        lead,
        query_summary=_with_marker(lead.query_summary, RULE_CONFLICT_MARKER),
        evidence=(*lead.evidence, item),
    )
    return (marked, *proposals[1:])


def _recording_first_release(
    service: DeepResearchService,
    proposals: _Proposals,
    own: Sequence[MusicBrainzRecording],
    *,
    ruling: str,
    conflict: str,
) -> _Outcome:
    """Ruling ch: the file recording's own earliest official release leads (research's proposal
    of it, else one built from MusicBrainz's chronology); the lead records the conflict."""

    dated = [
        (release, recording)
        for recording in own
        for release in recording.releases
        if _is_official_dated(release)
    ]
    rules = (ruling, "(v)", "(ch)")
    if not dated:
        note = (
            f"{conflict}; the file recording's own first release is unknown, so "
            f"{rule_name(ruling)} is not applied (Ruled edition with another recording)"
        )
        return with_rule_conflict(
            service, proposals, rules=rules, winner="(ch)", summary=note
        ), note
    release, recording = min(dated, key=lambda pair: _release_order(pair[0]))
    note = (
        f'{conflict}: the file recording\'s own first release "{release.title}" '
        f"({release.date or release.release_group_first_release_date or 'undated'}) leads "
        "(Ruled edition with another recording: the recording rule Longer take wins over the "
        "edition)"
    )
    led = _with_ruling_lead(proposals, release, recording, EDITION_OTHER_RECORDING_MARKER, note)
    return (
        with_rule_conflict(
            service,
            led,
            rules=rules,
            winner="(ch)",
            summary=note,
            source_url=f"https://musicbrainz.org/release/{release.release_id}",
        ),
        note,
    )


# ---- ruling ce: a song only on a foreign edition -------------------------------------------------


def foreign_only_edition(
    editions: Sequence[MusicBrainzEdition], recording_id: str | None, title: str | None
) -> tuple[MusicBrainzEdition, MusicBrainzEditionTrack] | None:
    """The earliest edition carrying the song when every edition that does is of another country
    than the album's earliest editions, which lack it (ruling ce); else None."""

    dated = [edition for edition in editions if _date_parts(edition.date) and edition.country]
    if not dated:
        return None
    first = min(_edition_order(edition)[0] for edition in dated)
    original = {edition.country for edition in dated if _edition_order(edition)[0] == first}
    carriers = [
        (edition, track)
        for edition in dated
        if (track := _edition_track_for(edition, recording_id, title)) is not None
    ]
    if not carriers or any(edition.country in original for edition, _track in carriers):
        return None
    if any(
        _edition_track_for(edition, recording_id, title) is not None
        for edition in editions
        if edition not in dated
    ):
        return None  # an undated or countryless edition carries it too: no proof
    return min(carriers, key=lambda pair: _edition_order(pair[0]))


def _foreign_edition(
    service: DeepResearchService,
    inventory: InventoryRecord,
    proposals: _Proposals,
    recordings: _Recordings,
) -> _Outcome:
    """Ruling ce (``album_choice_foreign_edition_album = foreign_edition``): research's lead is a
    Various Artists original kept because the act's album carries the song only on some editions
    (ruling a), and every edition of that album carrying it is a foreign one (another country than
    the album's earliest editions): the earliest such edition leads with its own release, date and
    position (FOREIGN_EDITION_ALBUM_MARKER)."""

    if service._policy.foreign_edition_album != "foreign_edition":
        return proposals, None
    if service._policy.va_original_later_album != "first_artist_album":
        # 0.7.95: ruling ce refines the VA-originals policy's later-album path;
        # with keep_va_original no later artist album (and so no foreign edition) replaces the
        # VA original (application/rule_conflicts: an inert setting).
        return proposals, None
    lead = proposals[0]
    summary = lead.query_summary or ""
    if BONUS_ONLY_ARTIST_ALBUM_MARKER not in summary and VA_ORIGINAL_MARKER not in summary:
        return proposals, None
    for index, candidate in enumerate(proposals[1:], start=1):
        if (
            BONUS_EDITION_TRACK_MARKER not in (candidate.query_summary or "")
            or not candidate.release_group_id
            or not candidate.album
            or (candidate.album_artist or "").casefold() == VARIOUS_ARTISTS.casefold()
            or not _is_same_song_by(
                candidate.title, candidate.artist, song=lead.title, song_artist=lead.artist
            )
        ):
            continue
        editions = _editions(service, candidate.release_group_id)
        found = foreign_only_edition(editions, candidate.provider_recording_id, candidate.title)
        if found is None:
            continue
        edition, track = found
        # 0.7.95, ruling ch: the foreign edition must carry the file's recording.
        other, own, how = edition_carries_another_recording(
            service,
            inventory,
            recordings,
            track.recording_id,
            song=lead.title,
            artist=lead.artist,
        )
        conflict = (
            f'the {edition.country} edition of "{candidate.album}" that Song only on a foreign '
            f"edition names carries another recording ({track.recording_id}) than the file (told "
            f"by {how})"
        )
        if other and service._policy.edition_recording == "recording_first_release":
            return _recording_first_release(
                service, proposals, own, ruling="(ce)", conflict=conflict
            )
        located = _release_of(recordings, edition.release_id)
        release = None if located is None else located[0]
        cleaned = _without_marker(
            _without_marker(candidate.query_summary, BONUS_EDITION_TRACK_MARKER),
            LATER_ALBUM_BONUS_TRACK_MARKER,
        )
        taken = replace(
            candidate,
            provider_release_id=edition.release_id,
            album=candidate.album if release is None else original_album_display_title(release),
            release_date=edition.date or candidate.release_date,
            original_release_date=edition.date or candidate.original_release_date,
            edition=(
                " · ".join(part for part in (edition.country, "Official") if part)
                if release is None
                else _edition_label(release)
            ),
            release_track_number=track.position,
            release_track_total=track.disc_track_count,
            release_disc_number=track.disc,
            release_disc_total=edition.disc_count,
            confidence_score=max(candidate.confidence_score, lead.confidence_score),
            query_summary=_with_marker(cleaned, FOREIGN_EDITION_ALBUM_MARKER),
            evidence=(
                *candidate.evidence,
                EvidenceItem(
                    source="MusicBrainz",
                    kind="release_chronology",
                    supports=True,
                    weight=0.5,
                    summary=(
                        f"The album carries the song only on its {edition.country} edition "
                        f"({edition.date or 'undated'}), not on its original edition: a foreign "
                        "edition, which is the song's first artist album (Song only on a "
                        "foreign edition)."
                    )[:500],
                    source_url=f"https://musicbrainz.org/release/{edition.release_id}",
                    retrieved_at=candidate.retrieved_at,
                ),
            ),
        )
        ordered = _promoted_first(taken, (*proposals[:index], *proposals[index + 1 :]))
        if other:
            # album_choice_edition_recording = ruled_edition: the edition wins, recorded.
            ordered = with_rule_conflict(
                service,
                ordered,
                rules=("(ce)", "(v)", "(ch)"),
                winner="(ce)",
                summary=f"{conflict}. Your Ruled edition with another recording setting chooses it",
            )
        return ordered, (
            f'The act\'s album "{taken.album}" carries the song only on its {edition.country} '
            "edition: that foreign edition is the song's album over the Various Artists original "
            "(Song only on a foreign edition)."
        )
    return proposals, None


# ---- ruling cf: a B-side first on a special edition's bonus disc --------------------------------


def _bonus_disc_b_side(
    service: DeepResearchService,
    inventory: InventoryRecord,
    proposals: _Proposals,
    recordings: _Recordings,
) -> _Outcome:
    """Ruling cf (``album_choice_bonus_disc_b_side = special_edition``): research's lead is the
    act's collection (a B-sides, rarities or other collection title, or a collection marker), and
    the same recording was sold earlier on a disc after the first of an edition of another album
    of the act (a special edition's bonus disc): that edition leads with its title, date, disc
    and track (BONUS_DISC_B_SIDE_EDITION_MARKER)."""

    if service._policy.bonus_disc_b_side != "special_edition":
        return proposals, None
    lead = proposals[0]
    summary = lead.query_summary or ""
    if (
        not lead.album
        or not lead.release_group_id
        or (lead.album_artist or "").casefold() == VARIOUS_ARTISTS.casefold()
        or not (
            is_b_sides_title(lead.album)
            or looks_like_compilation_title(lead.album)
            or any(marker in summary for marker in _ACT_COLLECTION_MARKERS)
        )
    ):
        return proposals, None
    lead_order = release_date_order(lead.original_release_date or lead.release_date)
    owners = [
        recording
        for recording, _cue, _hit, _score in recordings
        if recording.recording_id == lead.provider_recording_id
    ]
    groups: dict[str, tuple[MusicBrainzRelease, MusicBrainzRecording]] = {}
    for recording in owners:
        for item in recording.releases:
            if (
                item.release_group_id
                and item.release_group_id != lead.release_group_id
                and _is_album(item)
                and _act_release(item, recording)
                and release_date_order(item.date or item.release_group_first_release_date)
                < lead_order
            ):
                groups.setdefault(item.release_group_id, (item, recording))
    refused: list[str] = []
    for group_id, (item, recording) in sorted(
        groups.items(), key=lambda entry: _first_order(entry[1][0])
    ):
        carriers = [
            (edition, track)
            for edition in _editions(service, group_id)
            if (track := _edition_track_for(edition, recording.recording_id, recording.title))
            is not None
            and track.disc >= 2
            and edition.disc_count >= 2
            and release_date_order(edition.date) < lead_order
        ]
        # 0.7.95, ruling ch: a bonus disc whose track is another recording (a
        # remix, a re-recording matched by its title) than the file's is not taken.
        kept_carriers = []
        for edition, track in carriers:
            other, _own, how = edition_carries_another_recording(
                service,
                inventory,
                recordings,
                track.recording_id,
                song=lead.title,
                artist=lead.artist,
            )
            if other and service._policy.edition_recording == "recording_first_release":
                refused.append(
                    f'the bonus disc of "{item.release_group_title or item.title}" '
                    f"({edition.date or 'undated'}) that B-side first on a bonus disc names "
                    f"carries another recording ({track.recording_id}) than the file (told by "
                    f"{how})"
                )
                continue
            kept_carriers.append((edition, track))
        carriers = kept_carriers
        if not carriers:
            continue
        edition, track = min(carriers, key=lambda pair: _edition_order(pair[0]))
        release = next(
            (entry for entry in recording.releases if entry.release_id == edition.release_id), item
        )
        note = (
            f"the B-side was first sold on disc {track.disc} of this special edition "
            f"({edition.country or 'no country'}, {edition.date or 'undated'}) before the act's "
            "B-sides collection (B-side first on a bonus disc)"
        )
        existing = next(
            (
                index
                for index, proposal in enumerate(proposals)
                if proposal.release_group_id == group_id
            ),
            None,
        )
        rest = (
            proposals if existing is None else (*proposals[:existing], *proposals[existing + 1 :])
        )
        base = (
            _proposal_from_release(lead, recording, release, BONUS_DISC_B_SIDE_EDITION_MARKER, note)
            if existing is None
            else replace(
                proposals[existing],
                query_summary=_with_marker(
                    _without_marker(proposals[existing].query_summary, BONUS_EDITION_TRACK_MARKER),
                    BONUS_DISC_B_SIDE_EDITION_MARKER,
                ),
            )
        )
        if existing is None:
            base = replace(
                base,
                query_summary=_with_marker(base.query_summary, RULING_0794_BUILT_PROPOSAL_MARKER),
            )
        taken = replace(
            base,
            provider_release_id=edition.release_id,
            album=original_album_display_title(release),
            release_date=edition.date or base.release_date,
            original_release_date=edition.date or base.original_release_date,
            edition=_edition_label(release),
            release_track_number=track.position,
            release_track_total=track.disc_track_count,
            release_disc_number=track.disc,
            release_disc_total=edition.disc_count,
        )
        return _promoted_first(taken, rest), (
            f'The B-side was first sold on the bonus disc of "{taken.album}" '
            f"({edition.date or 'undated'}); that special edition leads over the B-sides "
            f'collection "{lead.album}" (B-side first on a bonus disc).'
        )
    if refused:
        note = (
            "; ".join(refused)
            + ": the lead keeps the file's own recording (Ruled edition with another recording)"
        )
        return (
            with_rule_conflict(
                service, proposals, rules=("(cf)", "(v)", "(ch)"), winner="(ch)", summary=note
            ),
            note,
        )
    return proposals, None


# ---- A7: the album artist from the release's own credit -----------------------------------------


def with_release_credit_album_artists(
    service: DeepResearchService, proposals: _Proposals, recordings: _Recordings
) -> _Proposals:
    """A7 (``album_artist_joint_track_credit = release_credit``): a proposal of an artist album
    whose track carries a joint credit takes the release's own credit as its album artist (Queen
    for Hot Space, "Under Pressure" by Queen & David Bowie), marked
    RELEASE_CREDIT_ALBUM_ARTIST_MARKER; the track's credit stays its artist. A release crediting
    every act of the track (a duet album), a soundtrack, a compilation and a split single keep
    their album artist (``release_album_credit.release_credit_album_artist``)."""

    if service._policy.joint_track_credit != "release_credit":
        return proposals
    changed: list[CandidateProposal] = []
    for proposal in proposals:
        found = (
            _release_of(recordings, proposal.provider_release_id)
            if proposal.provider == "musicbrainz-deep-research"
            else None
        )
        if found is None or (
            proposal.album_artist is not None
            and artist_spelling_key(proposal.album_artist) != artist_spelling_key(proposal.artist)
        ):
            changed.append(proposal)
            continue
        release, owner = found
        credit = release_credit_album_artist(
            release_credit=release.artist_credit,
            primary_type=release.primary_type,
            secondary_types=release.secondary_types,
            recording_credit=owner.artist_credit,
            release_names=release.artist_credit_names or (),
            recording_names=tuple(identity.credited_name for identity in owner.artist_identities),
        )
        if credit is None or release.split_single:
            changed.append(proposal)
            continue
        changed.append(
            replace(
                proposal,
                album_artist=credit,
                query_summary=_with_marker(
                    proposal.query_summary, RELEASE_CREDIT_ALBUM_ARTIST_MARKER
                ),
            )
        )
    return tuple(changed)


def with_joint_album_artists(
    service: DeepResearchService, proposals: _Proposals, recordings: _Recordings
) -> _Proposals:
    """Ruling cj (0.7.95; ``album_artist_joint_album = joint_credit``): a proposal
    of a joint album (a release MusicBrainz credits to two or more artists, the track by one of
    them or by all) takes the whole joint credit as its album artist ("Diana Ross & The Supremes
    and The Temptations"), marked JOINT_ALBUM_CREDIT_MARKER, which writes keep whole."""

    if getattr(service._policy, "joint_album", "joint_credit") != "joint_credit":
        return proposals
    changed: list[CandidateProposal] = []
    for proposal in proposals:
        found = (
            _release_of(recordings, proposal.provider_release_id)
            if proposal.provider == "musicbrainz-deep-research"
            else None
        )
        if found is None or JOINT_ALBUM_CREDIT_MARKER in (proposal.query_summary or ""):
            changed.append(proposal)
            continue
        release, owner = found
        credit = joint_album_artist(
            release_credit=release.artist_credit,
            primary_type=release.primary_type,
            secondary_types=release.secondary_types,
            release_names=release.artist_credit_names or (),
            recording_credit=owner.artist_credit,
            recording_names=tuple(identity.credited_name for identity in owner.artist_identities),
        )
        if credit is None or release.split_single:
            changed.append(proposal)
            continue
        changed.append(
            replace(
                proposal,
                album_artist=credit,
                query_summary=_with_marker(proposal.query_summary, JOINT_ALBUM_CREDIT_MARKER),
            )
        )
    return tuple(changed)


__all__ = [
    "foreign_only_edition",
    "with_fifth_set_rulings",
    "with_joint_album_artists",
    "with_release_credit_album_artists",
]
