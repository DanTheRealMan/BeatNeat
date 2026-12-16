"""0.8.58: matching Discogs styles as normal genre proposals in Review (off by default).

Only an explicit choice offers matching styles by default. A setting can offer them as normal
genre proposals in Review. Everything here is synthetic: invented
releases and styles, a fake Discogs gateway and an environment-variable token.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from beatneat.application import provider_runtime, settings_profile
from beatneat.application.discogs_style_genres import (
    DISCOGS_STYLE_GENRE,
    DiscogsStyleGenres,
    proven_release_id,
    with_discogs_style_genres,
)
from beatneat.application.exact_edition import DISCOGS_SOURCE_NAME, EXACT_SOURCE_EDITION
from beatneat.application.provider_runtime import create_deep_research_service
from beatneat.application.settings_profile import SettingsProfileService
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.domain.genre_hierarchy import GenreHierarchy
from beatneat.domain.genre_policy import GenrePolicy
from beatneat.domain.identification import CandidateProposal, EvidenceItem
from beatneat.providers.discogs_release import DiscogsReleaseFacts, DiscogsTrack

NOW = datetime(2026, 11, 26, tzinfo=UTC)
GRAPH = GenreHierarchy({"synth-pop": "synth-pop", "pop": "pop", "shoegaze": "shoegaze"}, ())


def _proof(release_id: int) -> EvidenceItem:
    return EvidenceItem(
        source=DISCOGS_SOURCE_NAME,
        kind=EXACT_SOURCE_EDITION,
        supports=True,
        weight=0.0,
        summary=f"Discogs release ID {release_id} matches Synthetic Edition, track A1.",
        source_url=f"https://www.discogs.com/release/{release_id}",
        retrieved_at=NOW,
    )


def _proposal(*, genre: str | None, proofs: tuple[int, ...] = (12345,)) -> CandidateProposal:
    return CandidateProposal(
        provider="MusicBrainz",
        provider_recording_id="00000000-0000-4000-8000-000000000001",
        provider_release_id=None,
        title="Lantern Song",
        artist="Sample Quartet",
        album="First Record",
        release_group_id=None,
        release_date=None,
        original_release_date=None,
        edition=None,
        source_url=None,
        confidence_score=0.9,
        rank=1,
        query_summary="Synthetic research.",
        retrieved_at=NOW,
        evidence=tuple(_proof(release_id) for release_id in proofs),
        genre=genre,
    )


def _release(*, styles: tuple[str, ...], release_id: int = 12345) -> DiscogsReleaseFacts:
    return DiscogsReleaseFacts(
        release_id=release_id,
        master_id=None,
        title="Synthetic Edition",
        artists=("Sample Quartet",),
        year=2024,
        released=None,
        country=None,
        formats=(),
        labels=(),
        tracklist=(DiscogsTrack("A1", "Lantern Song", 30000),),
        image_url=None,
        thumbnail_url=None,
        retrieved_at=NOW,
        from_cache=False,
        source_edition_tracklist_verified=True,
        styles=styles,
    )


def _added(
    proposal: CandidateProposal,
    *,
    styles: tuple[str, ...] = ("Synth-pop",),
    file_genres: tuple[str, ...] | None = (),
    policy: GenrePolicy | None = None,
) -> CandidateProposal:
    (updated,) = with_discogs_style_genres(
        (proposal,),
        release=_release(styles=styles),
        file_genres=file_genres,
        duration_seconds=30.0,
        hierarchy=GRAPH,
        policy=policy or GenrePolicy(),
    )
    return updated


def test_a_matching_style_joins_the_proposals_genres_under_its_musicbrainz_name() -> None:
    updated = _added(_proposal(genre="Pop"), styles=("Synth-pop", "Unknown Style", "Pop"))
    assert GenrePolicy().parts(updated.genre) == ("Pop", "synth-pop")
    (item,) = (item for item in updated.evidence if item.kind == DISCOGS_STYLE_GENRE)
    assert item.supports and item.weight == 0.0
    assert item.source_url == "https://www.discogs.com/release/12345"
    assert item.summary == (
        'A style on Discogs release 12345 matches the MusicBrainz genre "synth-pop". '
        "Data provided by Discogs."
    )


def test_a_proposal_without_a_genre_adds_to_the_files_genres_and_drops_none() -> None:
    updated = _added(_proposal(genre=None), file_genres=("Rock", "Pop"))
    assert GenrePolicy().parts(updated.genre) == ("Rock", "Pop", "synth-pop")
    # Unread file genres: adding one could drop the others, so nothing is added.
    unread = _proposal(genre=None)
    assert _added(unread, file_genres=None) == unread


def test_the_genre_rules_and_the_proof_decide_which_proposals_change() -> None:
    # One genre per track: a proposal that has one keeps it alone.
    single = _proposal(genre="Pop")
    assert _added(single, policy=GenrePolicy(values="single")) == single
    assert _added(_proposal(genre=None), policy=GenrePolicy(values="single")).genre == "synth-pop"
    # No style that matches the genre tree, or a proposal without this release's proof.
    unmatched = _proposal(genre="Pop")
    assert _added(unmatched, styles=("Not A Genre",)) == unmatched
    other = _proposal(genre="Pop", proofs=(999,))
    assert _added(other) == other


class _Gateway:
    def __init__(self, release: DiscogsReleaseFacts | None) -> None:
        self.release = release
        self.calls: list[int] = []

    def release_with_styles(
        self, release_id: int, *, is_cancelled: Callable[[], bool] | None = None
    ) -> DiscogsReleaseFacts | None:
        self.calls.append(release_id)
        return self.release


def test_research_asks_discogs_once_and_only_for_one_proven_release(tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    inventory = SimpleNamespace(genres_document='["Pop"]', fingerprint_duration_seconds=30.0)
    settings = UserSettings(genre_discogs_style_proposals=True)
    gateway = _Gateway(_release(styles=("Synth-pop",)))
    hook = DiscogsStyleGenres(gateway=gateway, session_factory=factory, settings=settings)

    (updated,) = hook(inventory, (_proposal(genre=None),))
    assert gateway.calls == [12345]
    assert GenrePolicy().parts(updated.genre) == ("Pop", "synth-pop")

    # Proofs that disagree, or none at all: Discogs is not asked.
    disagreeing = (_proposal(genre=None, proofs=(1, 2)),)
    assert proven_release_id(disagreeing) is None
    assert hook(inventory, disagreeing) == disagreeing
    assert hook(inventory, (_proposal(genre=None, proofs=()),))[0].genre is None
    assert gateway.calls == [12345]

    # A release Discogs did not confirm afresh changes nothing.
    for answer in (None, _release(styles=("Synth-pop",), release_id=777)):
        refused = DiscogsStyleGenres(
            gateway=_Gateway(answer), session_factory=factory, settings=settings
        )
        original = (_proposal(genre=None),)
        assert refused(inventory, original) == original


@pytest.mark.parametrize("enabled", [False, True], ids=["off", "on"])
def test_research_builds_the_style_proposals_only_when_the_setting_is_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, enabled: bool
) -> None:
    # A synthetic token instead of the credential store.
    monkeypatch.setattr(provider_runtime, "_discogs_token", lambda _settings: "synthetic")
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    settings = UserSettings(
        online_lookup_enabled=True,
        musicbrainz_enabled=True,
        discogs_search_enabled=True,
        discogs_credential_ref="keyring:mp3-cleaner/discogs",
        genre_discogs_style_proposals=enabled,
    )
    service = create_deep_research_service(factory, settings)
    hook = service._discogs_style_genres
    assert (hook is not None) is enabled
    if enabled:
        assert isinstance(hook, DiscogsStyleGenres)


def test_the_setting_is_off_by_default_and_travels_in_profiles() -> None:
    assert UserSettings().genre_discogs_style_proposals is False
    assert "genre_discogs_style_proposals" in settings_profile.V0858_PROFILE_FIELDS
    service = SettingsProfileService()
    document = service.portable_document(UserSettings(genre_discogs_style_proposals=True))
    assert document["schema"] == "mp3-cleaner-settings-profile-v108"
    assert document["settings"]["genre_discogs_style_proposals"] is True
    preview = service.preview_document(document, UserSettings())
    assert preview.settings.genre_discogs_style_proposals is True
