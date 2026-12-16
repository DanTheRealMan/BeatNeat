"""0.7.84: rules (x) and (z) in the Discogs release proof.

(x) A promotional pressing (a "Promo" format) never counts as the song's first release; (z) an
LP Discogs calls a compilation, or one on a budget reissue label of the LP era (Mercury's Wing,
RCA Camden ...), repackages earlier releases and is no album of the song. The fixtures are the
0.7.79 recorded Discogs answers (``data/discogs_release_proof_20261019.json``): Patti Page's 1950
"Tennessee Waltz" pairings and Jack Scott's 1958 single and LP; the main releases' formats and
labels are synthetic. No provider is contacted.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from beatneat.application.discogs_proof import (
    DISCOGS_ALBUM_PROOF_MARKER,
    DiscogsLookups,
    DiscogsProofPolicy,
    budget_label,
    choose_discogs_proof,
    discogs_song_entries,
)
from beatneat.application.provider_runtime import discogs_proof_policy
from beatneat.application.release_policy import (
    PROMO_RELEASE_SKIPPED_MARKER,
    REPACKAGE_COMPILATION_MARKER,
    AlbumChoicePolicy,
)
from beatneat.config import UserSettings
from beatneat.providers.catalog_search import _match_from_cache
from beatneat.providers.discogs_release import (
    DiscogsFormat,
    DiscogsLabel,
    DiscogsMasterFacts,
    DiscogsReleaseFacts,
    DiscogsTrack,
)
from beatneat.providers.wikidata import WikidataOriginalAlbumMatch

_NOW = datetime(2026, 10, 25, 12, tzinfo=UTC)
_FIXTURE = json.loads(
    (Path(__file__).parent / "data" / "discogs_release_proof_20261019.json").read_text(
        encoding="utf-8"
    )
)
_JACK_SCOTT_LP = 581464
_PATTI_PAGE_LONG_LONG_AGO = 410932


def _matches(name: str) -> tuple[WikidataOriginalAlbumMatch, ...]:
    entry = _FIXTURE["master_searches"][name]
    retrieved = datetime.fromisoformat(entry["retrieved_at"]).replace(tzinfo=UTC)
    return tuple(_match_from_cache(row, retrieved) for row in entry["matches"])


def _release(master_id: int, formats: tuple[DiscogsFormat, ...], label: str) -> DiscogsReleaseFacts:
    return DiscogsReleaseFacts(
        release_id=master_id * 10,
        master_id=master_id,
        title="x",
        artists=(),
        year=None,
        released=None,
        country="US",
        formats=formats,
        labels=(DiscogsLabel(label, "1"),),
        tracklist=(),
        image_url=None,
        thumbnail_url=None,
        retrieved_at=_NOW,
        from_cache=True,
    )


def _lookups(details: dict[int, DiscogsReleaseFacts]) -> DiscogsLookups:
    """The 0.7.11 tracklists, with complete master facts (and a main release) for ``details``."""

    def master(master_id: int, fetch: bool) -> DiscogsMasterFacts | None:
        del fetch
        tracks = _FIXTURE["master_tracklists"].get(str(master_id))
        if tracks is None:
            return None
        known = master_id in details
        return DiscogsMasterFacts(
            master_id=master_id,
            title=None,
            artists=(),
            year=None,
            main_release_id=master_id * 10 if known else None,
            tracklist=tuple(DiscogsTrack(*track) for track in tracks),
            image_url=None,
            thumbnail_url=None,
            retrieved_at=_NOW,
            from_cache=True,
            complete=False,
        )

    def release(release_id: int, fetch: bool) -> DiscogsReleaseFacts | None:
        del fetch
        return details.get(release_id // 10)

    return DiscogsLookups(master=master, release=release, requests_left=6)


def _proof(
    name: str,
    song: str,
    performer: str,
    seconds: float | None,
    details: dict[int, DiscogsReleaseFacts],
    policy: DiscogsProofPolicy,
) -> Any:
    entries = discogs_song_entries(
        _matches(name),
        song=song,
        performer=performer,
        local_seconds=seconds,
        policy=policy,
        lookups=_lookups(details),
    )
    albums = AlbumChoicePolicy()
    return entries, choose_discogs_proof(
        entries,
        policy=policy,
        much_later_album_years=albums.much_later_album_years,
        single_later_album=albums.single_later_album,
    )


def test_the_settings_reach_the_discogs_proof() -> None:
    defaults = discogs_proof_policy(UserSettings())
    assert (defaults.promo_releases, defaults.repackages_are_compilations) == (False, True)
    changed = discogs_proof_policy(
        UserSettings(
            album_choice_promo_release="any_official", album_choice_repackage_release="album"
        )
    )
    assert (changed.promo_releases, changed.repackages_are_compilations) == (True, False)
    # The album-choice stamp carries them, not the Discogs proof's own.
    assert changed.research_stamp() == defaults.research_stamp() == ""


def test_ruling_x_a_promotional_pressing_is_no_proof() -> None:
    promo = _release(
        _PATTI_PAGE_LONG_LONG_AGO,
        (DiscogsFormat("Vinyl", ('7"', "45 RPM", "Single", "Promo")),),
        "Mercury",
    )
    details = {_PATTI_PAGE_LONG_LONG_AGO: promo}

    entries, proof = _proof(
        "patti_page_tennessee_waltz", "Tennessee Waltz", "Patti Page", 181.0, details,
        DiscogsProofPolicy(),
    )  # fmt: skip
    flagged = next(e for e in entries if e.master_id == _PATTI_PAGE_LONG_LONG_AGO)
    assert "promo" in flagged.flags
    assert proof is not None and proof.entry.master_id != _PATTI_PAGE_LONG_LONG_AGO
    assert PROMO_RELEASE_SKIPPED_MARKER in proof.markers

    entries, counted = _proof(
        "patti_page_tennessee_waltz", "Tennessee Waltz", "Patti Page", 181.0, details,
        DiscogsProofPolicy(promo_releases=True),
    )  # fmt: skip
    assert "promo" not in next(e for e in entries if e.master_id == _PATTI_PAGE_LONG_LONG_AGO).flags
    assert counted is not None and counted.entry.master_id == _PATTI_PAGE_LONG_LONG_AGO
    assert PROMO_RELEASE_SKIPPED_MARKER not in counted.markers


def test_ruling_z_a_budget_label_lp_is_a_compilation() -> None:
    wing = _release(
        _JACK_SCOTT_LP, (DiscogsFormat("Vinyl", ("LP", "Album", "Mono")),), "Wing Records"
    )
    details = {_JACK_SCOTT_LP: wing}

    entries, proof = _proof(
        "jack_scott_my_true_love", "My True Love", "Jack Scott", None, details,
        DiscogsProofPolicy(),
    )  # fmt: skip
    lp = next(e for e in entries if e.master_id == _JACK_SCOTT_LP)
    assert {"compilation", "repackage"} <= set(lp.flags)
    assert proof is not None and proof.kind == "single"
    assert proof.entry.title == "Leroy / My True Love"
    assert REPACKAGE_COMPILATION_MARKER in proof.markers

    _entries, album = _proof(
        "jack_scott_my_true_love", "My True Love", "Jack Scott", None, details,
        DiscogsProofPolicy(repackages_are_compilations=False),
    )  # fmt: skip
    assert album is not None and album.kind == "album"
    assert DISCOGS_ALBUM_PROOF_MARKER in album.markers


def test_ruling_z_a_discogs_compilation_format_is_a_compilation_too() -> None:
    compilation = _release(
        _JACK_SCOTT_LP, (DiscogsFormat("Vinyl", ("LP", "Compilation")),), "Carlton"
    )

    _entries, proof = _proof(
        "jack_scott_my_true_love", "My True Love", "Jack Scott", None,
        {_JACK_SCOTT_LP: compilation}, DiscogsProofPolicy(),
    )  # fmt: skip
    assert proof is not None and proof.kind == "single"


def test_the_budget_labels() -> None:
    for name in ("Wing Records", "Wing", "RCA Camden", "Harmony", "Pickwick Records"):
        assert budget_label(name), name
    for name in ("Mercury", "Carlton", "Columbia", "Wingate", None, ""):
        assert not budget_label(name), name
