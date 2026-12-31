"""0.7.77: Full Auto's release rules (a review's fixes a, e, f and g) and every
interface's settings.

Full Auto never approves on its own a proposal without an album, an album without its date, a
proposal of another act's, song's or performance's recording, an album artist that names a related
act otherwise than the file's Plex artist, or a byte-identical twin's values today's rules refuse
(also a reviewer's twin); a featured credit is never the album artist. Each is a setting. Synthetic
data and the UAT sandbox only.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from sqlalchemy import select

import beatneat.automation.service as automation_module
from beatneat.application.release_policy import (
    ARTIST_SOUNDTRACK_MARKER,
    COLLECTION_NEW_RECORDING_MARKER,
    FINGERPRINT_DISAGREES_MARKER,
    FLAGGED_RELEASE_ALTERNATIVE_MARKER,
    HITS_COLLECTION_MARKER,
    ONLY_LATER_ALBUMS_MARKER,
    ORIGINAL_ALBUM_VERIFICATION_MARKER,
    OTHER_ACT_RECORDING_MARKER,
    OTHER_SONG_RECORDING_MARKER,
    PRECISION_GUARDS_POLICY_MARKER,
    RELEASE_RULES_POLICY_MARKER,
    SOUNDTRACK_STAGE_UNVERIFIED_MARKER,
    VA_ORIGINAL_MARKER,
)
from beatneat.application.settings_profile import V0777_PROFILE_FIELDS
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.application.written_twin import (
    WrittenTwin,
    WrittenTwinValues,
    written_twin_rule_conflicts,
)
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import (
    AutomationService,
    _approved_album_artist,
    _full_auto_candidate_has_canonical_original_release,
    _numbered_filename_names_another_act,
    _other_performance_version,
    _researched_album_artist,
    album_artist_names_related_act,
)
from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel
from beatneat.db.written_twin_repository import CandidateFacts

pytestmark = pytest.mark.allow_loopback

_PROVEN = (
    "Deep Research used canonical recording data and original-release chronology "
    f"({ORIGINAL_ALBUM_VERIFICATION_MARKER}), canonical primary Album release context. Human "
    f"review remains required. {PRECISION_GUARDS_POLICY_MARKER}."
)
_CONTEXT = {
    "current_album": "Movie Hits of 1999",
    "current_album_artist": "Various Artists",
    "current_date": "2001",
}


def _marked(marker: str) -> str:
    return _PROVEN.replace(". Human review", f"; {marker}. Human review")


def _candidate(summary: str = _PROVEN, **changes: object) -> Any:
    values: dict[str, object] = {
        "id": "candidate",
        "provider": "musicbrainz-deep-research",
        "provider_recording_id": "recording",
        "provider_release_id": "release",
        "release_group_id": "group",
        "title": "Save Me",
        "artist": "Aimee Mann",
        "album": "Magnolia",
        "release_date": "1999-12-07",
        "original_release_date": "1999",
        "edition": "Official",
        "confidence_score": 0.97,
        "recording_confidence_score": 0.97,
        "release_confidence_score": 0.49,
        "query_summary": summary,
    }
    values.update(changes)
    return SimpleNamespace(**values)


# ---- the markers that hold a proposal ----------------------------------------------------------


@pytest.mark.parametrize(
    "marker",
    [
        COLLECTION_NEW_RECORDING_MARKER,
        SOUNDTRACK_STAGE_UNVERIFIED_MARKER,
        ONLY_LATER_ALBUMS_MARKER,
        OTHER_ACT_RECORDING_MARKER,
        OTHER_SONG_RECORDING_MARKER,
        FLAGGED_RELEASE_ALTERNATIVE_MARKER,
    ],
)
def test_the_release_rules_review_markers_hold_the_proposal(marker: str) -> None:
    assert _full_auto_candidate_has_canonical_original_release(_candidate(), **_CONTEXT)
    assert not _full_auto_candidate_has_canonical_original_release(
        _candidate(_marked(marker)), **_CONTEXT
    )


# ---- pure rules ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("proposed", "current", "filename", "version"),
    [
        ("Wrapped Around Your Finger (instrumental)", "Wrapped Around Your Finger", None,
         "instrumental"),
        ("Hello, It's Me (live)", "Hello It's Me", None, "live"),
        ("Hello, It's Me (live)", "Hello It's Me (Live)", None, None),
        ("Hello, It's Me (live)", "Hello It's Me", "Hello It's Me (live)", None),
        ("Hello, It's Me (2004 remaster)", "Hello It's Me", None, None),
        ("Hello, It's Me", "Hello It's Me", None, None),
    ],
)  # fmt: skip
def test_a_proposal_titled_as_another_performance(
    proposed: str, current: str, filename: str | None, version: str | None
) -> None:
    assert _other_performance_version(proposed, current, filename) == version


@pytest.mark.parametrize(
    ("filename", "title", "artist", "conflict"),
    [
        ("08 The Clovers - Love Potion Number Nine.mp3", "Love Potion No. 9", "Jewel Akens", True),
        ("08 Love Potion Number Nine - The Clovers.mp3", "Love Potion No. 9", "Jewel Akens", True),
        ("08 The Clovers - Love Potion Number Nine.mp3", "Love Potion No. 9", "The Clovers", False),
        # Another song: the 0.7.26 rule's, not this one.
        ("04 Jack Ely - Louie, Louie.mp3", "Please Stay", "The Drifters", False),
        ("The Clovers - Love Potion Number Nine.mp3", "Love Potion No. 9", "Jewel Akens", False),
    ],
)  # fmt: skip
def test_a_numbered_filename_naming_another_act_for_the_song(
    filename: str, title: str, artist: str, conflict: bool
) -> None:
    path = Path("C:/Library") / filename
    assert _numbered_filename_names_another_act(path, title, artist) is conflict


@pytest.mark.parametrize(
    ("current", "planned", "artist", "related"),
    [
        ("Jimi Hendrix", "The Jimi Hendrix Experience", "The Jimi Hendrix Experience", True),
        ("Bob Marley & The Wailers", "Bob Marley", "Bob Marley", True),
        ("Jimi Hendrix", "Jimi Hendrix", "The Jimi Hendrix Experience", False),
        # A spelling of the same name converges elsewhere (Library > Artist Names).
        ("Beatles", "The Beatles", "The Beatles", False),
        ("Various Artists", "Elton John", "Elton John", False),
        (None, "Elton John", "Elton John", False),
        ("Queen", "David Bowie", "David Bowie", False),
    ],
)
def test_an_album_artist_that_names_a_related_act(
    current: str | None, planned: str, artist: str, related: bool
) -> None:
    assert album_artist_names_related_act(current, planned, artist=artist) is related


def test_a_featured_credit_is_never_the_album_artist() -> None:
    artist = "Louis Armstrong Feat. The Commanders"
    assert _approved_album_artist(
        current_artist=artist, current_album_artist=None, artist=artist, album_locked=False
    ) == ("Louis Armstrong")
    assert (
        _approved_album_artist(
            current_artist=artist,
            current_album_artist=None,
            artist=artist,
            album_locked=False,
            featured_credit="as_credited",
        )
        == artist
    )
    assert (
        _researched_album_artist(current_album_artist=None, artist="x", researched=artist)
        == "Louis Armstrong"
    )
    # A joint credit names one act and stays.
    assert (
        _approved_album_artist(
            current_artist="Hall & Oates",
            current_album_artist=None,
            artist="Hall & Oates",
            album_locked=False,
        )
        == "Hall & Oates"
    )


def _twin(
    *,
    album: str | None = "\N{RIGHT SINGLE QUOTATION MARK}Zat You, Santa Claus? / Cool Yule",
    album_artist: str | None = "Louis Armstrong",
    date: str | None = "1953",
    release: CandidateFacts | None = None,
    origin: str = "manual",
) -> WrittenTwin:
    return WrittenTwin(
        path="C:/Library/twin.mp3",
        inventory_record_id=1,
        operation_id="operation",
        written_at=datetime(2026, 10, 5, tzinfo=UTC),
        decision_id="decision",
        decision_origin=origin,
        source_sha256="a" * 64,
        values=WrittenTwinValues(
            title="\N{RIGHT SINGLE QUOTATION MARK}Zat You, Santa Claus?",
            artist="Louis Armstrong",
            album=album,
            album_artist=album_artist,
            date=date,
            genre=None,
            composer=None,
            producer=None,
            publisher=None,
            track_number=None,
            track_total=None,
            disc_number=None,
            disc_total=None,
        ),
        research_policy=None,
        release=release,
        cover_replaced=False,
        cover=None,
        cover_note=None,
    )


def _facts(summary: str, album: str = "The Genius Sings the Blues") -> CandidateFacts:
    return CandidateFacts(
        id="candidate",
        inventory_record_id=1,
        provider="musicbrainz-deep-research",
        provider_recording_id="recording",
        provider_release_id="release",
        release_group_id="group",
        album=album,
        edition=None,
        source_url=None,
        scoring_policy_version=None,
        query_summary=summary,
    )


def test_todays_rules_refuse_a_twins_values_without_a_release_or_from_a_compilation() -> None:
    assert written_twin_rule_conflicts(_twin()) == ()
    # No album (an identity-only approval of the twin).
    (missing,) = written_twin_rule_conflicts(_twin(album=None, date=None))
    assert (missing.rule, missing.field) == ("release_missing", "album")
    # A new album without its date; the copy's own album without a date is kept.
    (undated,) = written_twin_rule_conflicts(_twin(date=None), current_album="Christmas Hits")
    assert (undated.rule, undated.field) == ("release_missing", "date")
    assert not written_twin_rule_conflicts(
        _twin(date=None),
        current_album="\N{RIGHT SINGLE QUOTATION MARK}Zat You, Santa Claus? / Cool Yule",
    )
    # Ultimate Santana: a hits collection's title.
    (compilation,) = written_twin_rule_conflicts(_twin(album="Ultimate Santana"))
    assert compilation.rule == "compilation_album"
    # Sounds of the Big Screen: a Various Artists set research did not find original.
    (various,) = written_twin_rule_conflicts(
        _twin(album="Sounds of the Big Screen", album_artist="Various Artists")
    )
    assert various.rule == "unproven_various_artists_album"
    # ... unless research found it the song's original.
    assert not written_twin_rule_conflicts(
        _twin(
            album="Sounds of the Big Screen",
            album_artist="Various Artists",
            release=_facts(f"x; {VA_ORIGINAL_MARKER}.", album="Sounds of the Big Screen"),
        )
    )
    # The Genius Sings the Blues: research's own evidence holds it today.
    (held,) = written_twin_rule_conflicts(
        _twin(
            album="The Genius Sings the Blues",
            release=_facts(f"x; {FINGERPRINT_DISAGREES_MARKER}; {HITS_COLLECTION_MARKER}."),
        )
    )
    assert held.rule == "release_marker"
    # 'Zat You, Santa Claus? (#481): a featured guest in the album artist, under Full Auto's
    # album_artist_featured_credit = primary_artist only.
    featured = _twin(album_artist="Louis Armstrong Feat. The Commanders")
    (guest,) = written_twin_rule_conflicts(featured, featured_credit="primary_artist")
    assert (guest.rule, guest.field) == ("featured_album_artist", "album_artist")
    assert not written_twin_rule_conflicts(featured)
    assert not written_twin_rule_conflicts(featured, featured_credit="as_credited")
    # A disagreeing fingerprint alone holds a reviewer's twin too (#666 The Genius Sings the
    # Blues was wrong; #521, Cliff Richard's single with the same evidence, was right).
    disagrees = _facts(f"x; {FINGERPRINT_DISAGREES_MARKER}.")
    for origin in ("manual", "full_auto"):
        (held_alone,) = written_twin_rule_conflicts(_twin(release=disagrees, origin=origin))
        assert held_alone.rule == "release_marker"


# ---- the UAT sandbox ---------------------------------------------------------------------------


@pytest.fixture
def seeded(tmp_path: Path) -> Any:
    return seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0777-release-rules")


@pytest.fixture
def service(seeded: Any) -> Iterator[AutomationService]:
    opened = AutomationService.open(seeded.app_paths)
    try:
        opened.update_settings(
            {
                "full_auto_processing_enabled": True,
                "online_lookup_enabled": True,
                "embed_artwork": True,
                "backup_directory": str(seeded.backup_directory),
            }
        )
        yield opened
    finally:
        opened.close()


def _path(service: AutomationService) -> Path:
    with service.session_factory() as session:
        record = session.scalar(select(InventoryRecordModel))
        assert record is not None
        return Path(record.path)


def _set(service: AutomationService, **candidate: object) -> str:
    with service.session_factory.begin() as session:
        model = session.scalar(select(IdentificationCandidateModel))
        assert model is not None
        for field, value in candidate.items():
            setattr(model, field, value)
        return str(model.id)


def _refused(service: AutomationService, candidate_id: str) -> dict[str, Any]:
    with pytest.raises(automation_module._FullAutoExpectedOutcome) as held:
        service.approve(_path(service), candidate_id, decision_origin="full_auto")
    return dict(held.value.classification or {})


def test_full_auto_approves_no_proposal_without_an_album(service: AutomationService) -> None:
    candidate_id = _set(service, album=None)

    assert _refused(service, candidate_id) == {
        "reason": "proposal_without_release",
        "missing": "album",
    }
    service.update_settings({"full_auto_proposal_without_release": "identity_fields"})
    assert service.approve(_path(service), candidate_id, decision_origin="full_auto")["approved"]


def test_full_auto_writes_no_album_without_its_date(service: AutomationService) -> None:
    candidate_id = _set(service, release_date=None, original_release_date=None)

    assert _refused(service, candidate_id)["missing"] == "date"
    # Keeping the file's album writes no release field: allowed.
    approved = service.approve(
        _path(service), candidate_id, decision_origin="full_auto", lock_album=True
    )
    assert approved["approved"]
    # A reviewer's approval is never refused.
    assert service.approve(_path(service), candidate_id)["approved"]


def test_full_auto_keeps_no_empty_album(service: AutomationService) -> None:
    """Example: the identity route kept a file's empty album and wrote only its album
    artist ("Elton John" where the song's original is The Lion King soundtrack)."""

    with service.session_factory.begin() as session:
        record = session.scalar(select(InventoryRecordModel))
        assert record is not None
        record.album = None
    candidate_id = _set(service)

    with pytest.raises(automation_module._FullAutoExpectedOutcome) as held:
        service.approve(_path(service), candidate_id, decision_origin="full_auto", lock_album=True)
    assert held.value.classification == {"reason": "proposal_without_release", "missing": "album"}
    # Writing the proposal's album is allowed.
    assert service.approve(_path(service), candidate_id, decision_origin="full_auto")["approved"]


@pytest.mark.parametrize("other", [True, False])
def test_artist_identity_drives_api_bulk_and_full_auto(
    service: AutomationService, other: bool
) -> None:
    from tests.unit.application.test_v0777_release_rules import (
        _inventory,
        _opened,
        _proposal,
        _recording,
    )

    from beatneat.application.deep_research_service import _with_other_act_recordings
    from beatneat.application.release_policy import AlbumChoicePolicy
    from beatneat.db.identification_repository import IdentificationWorkRepository

    artist = "Silver Arch"
    title = "Ripples"
    with service.session_factory.begin() as session:
        record = session.scalar(select(InventoryRecordModel))
        assert record is not None
        record.artist = "Moon Bridge"
        record.title = title
    recording = _recording(1, title, artist)
    proposal = _proposal(
        "On the Shore",
        "2012",
        summary=_PROVEN,
        title=title,
        artist=artist,
        recording=recording.recording_id,
    )
    identity = recording.artist_identities[0]
    with service.session_factory.begin() as session:
        repository = IdentificationWorkRepository(session)
        repository.store_artist_alias_names(
            provider="musicbrainz",
            artist_id="other" if other else identity.artist_id,
            names=["Moon Bridge"],
            retrieved_at=datetime.now(UTC),
        )
        [(_, _, judged)] = _with_other_act_recordings(
            _inventory("Moon Bridge", title),
            [(1.0, 0, proposal)],
            frozenset(),
            AlbumChoicePolicy(),
            recordings=[_opened(recording)],
            artist_id=lambda name: repository.provider_artist_id_for_name(
                provider="musicbrainz", alias=name
            ),
        )
    candidate_id = _set(
        service, artist=artist, title=title, query_summary=judged.query_summary, why_json=None
    )
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        response = client.get("/v1/review", headers=HEADERS)
        assert response.status_code == 200
        [item] = response.json()["items"]
        assert bool(item["approval_warnings"]) is other
    preview = service.invoke("review.approve_all.preview", {})
    assert preview["proposal_count"] == int(not other)
    if other:
        assert _refused(service, candidate_id)["approval_warnings"] == item["approval_warnings"]
    else:
        assert service.approve(_path(service), candidate_id, decision_origin="full_auto")[
            "approved"
        ]


def test_full_auto_approves_no_other_acts_or_versions_recording(service: AutomationService) -> None:
    candidate_id = _set(service, query_summary=_marked(OTHER_SONG_RECORDING_MARKER))
    assert _refused(service, candidate_id) == {"reason": "proposal_names_another_act"}

    candidate_id = _set(service, query_summary=_marked(OTHER_ACT_RECORDING_MARKER))
    assert _refused(service, candidate_id) == {"reason": "proposal_names_another_act"}

    candidate_id = _set(service, query_summary=_PROVEN, title="Synthetic Source (instrumental)")
    assert _refused(service, candidate_id) == {
        "reason": "proposal_names_another_version",
        "version": "instrumental",
    }
    service.update_settings({"full_auto_identity_mismatch": "write_confident_fields"})
    assert service.approve(_path(service), candidate_id, decision_origin="full_auto")["approved"]


def test_full_auto_holds_a_proposal_researched_before_the_release_rules(
    service: AutomationService,
) -> None:
    """Example: a 0.7.74 proposal of the 1958 LP "Bo Diddley" for the 1955 single "Bo
    Diddley", which research marks as a hits collection today. A Deep Research proposal saved
    before the release rules that they may change (an album titled as the song, a soundtrack
    credited to the act ...) waits until it is researched again."""

    with service.session_factory() as session:
        model = session.scalar(select(IdentificationCandidateModel))
        assert model is not None
        title = model.title
    candidate_id = _set(
        service, provider="musicbrainz-deep-research", album=title, query_summary=_PROVEN
    )

    assert _refused(service, candidate_id) == {"reason": "research_predates_release_rules"}
    # Keeping the file's album (the identity route) writes no release the rules choose ...
    assert service.approve(
        _path(service), candidate_id, decision_origin="full_auto", lock_album=True
    )["approved"]
    # ... but a soundtrack credited to the act may name another act under them (#317: the
    # Hercules soundtrack credited to "Alan Menken & David Zippel", a several-name credit today).
    _set(service, query_summary=_marked(ARTIST_SOUNDTRACK_MARKER))
    with pytest.raises(automation_module._FullAutoExpectedOutcome) as held:
        service.approve(_path(service), candidate_id, decision_origin="full_auto", lock_album=True)
    assert held.value.classification == {"reason": "research_predates_release_rules"}
    # Researched under the release rules, the proposal is judged as it stands.
    _set(service, query_summary=_PROVEN + f" {RELEASE_RULES_POLICY_MARKER}.")
    assert service.approve(_path(service), candidate_id, decision_origin="full_auto")["approved"]


def test_full_auto_leaves_a_related_acts_album_artist_for_review(
    service: AutomationService,
) -> None:
    with service.session_factory.begin() as session:
        record = session.scalar(select(InventoryRecordModel))
        assert record is not None
        record.artist = "The Jimi Hendrix Experience"
        record.album_artist = "Jimi Hendrix"
    candidate_id = _set(
        service, artist="The Jimi Hendrix Experience", album_artist="The Jimi Hendrix Experience"
    )

    refused = _refused(service, candidate_id)
    assert refused == {
        "reason": "album_artist_variant",
        "album_artist": "The Jimi Hendrix Experience",
        "current_album_artist": "Jimi Hendrix",
    }
    service.update_settings({"full_auto_album_artist_variant": "write"})
    assert service.approve(_path(service), candidate_id, decision_origin="full_auto")["approved"]


def test_full_autos_release_rule_settings_are_bound_into_the_preview_only_when_changed(
    service: AutomationService,
) -> None:
    path = _path(service)
    changed = {
        "full_auto_proposal_without_release": "identity_fields",
        "written_twin_checks": "as_written",
        "album_artist_featured_credit": "as_credited",
        "full_auto_album_artist_variant": "write",
        "full_auto_identity_mismatch": "write_confident_fields",
    }
    default = service.preview_full_auto([path])["preview"]["settings"]
    assert not set(changed) & set(default)
    service.update_settings(changed)
    bound = service.preview_full_auto([path])["preview"]["settings"]
    assert {field: bound[field] for field in changed} == changed
    # Research's own settings are part of its stamp, not of the preview.
    service.update_settings({"album_choice_ep_later_album": "full_albums_only"})
    assert (
        "album_choice_ep_later_album"
        not in service.preview_full_auto([path])["preview"]["settings"]
    )


# ---- every interface ----------------------------------------------------------------------------

TOKEN = "release-rules-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}


def _mcp(server: Any, name: str, arguments: dict[str, Any]) -> Any:
    async def call() -> Any:
        async with Client(server) as client:
            return await client.call_tool(name, arguments)

    return asyncio.run(call())


def test_every_interface_reads_and_writes_the_release_rule_settings(
    service: AutomationService,
) -> None:
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        current = client.get("/v1/settings", headers=HEADERS)
        assert current.status_code == 200
        assert set(current.json()) >= V0777_PROFILE_FIELDS
        assert current.json()["album_choice_single_before_hits_collection"] == "single"
        patched = client.patch(
            "/v1/settings",
            json={"changes": {"album_choice_film_composer_soundtrack_artist": "various_artists"}},
            headers=HEADERS,
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["album_choice_film_composer_soundtrack_artist"] == "various_artists"
        invalid = client.patch(
            "/v1/settings",
            json={"changes": {"written_twin_checks": "sometimes"}},
            headers=HEADERS,
        )
        assert invalid.status_code == 400

    server = create_mcp_server(service)
    updated = _mcp(
        server, "settings_update", {"changes": {"album_choice_single_title_clash": "exact_title"}}
    )
    assert not updated.is_error, updated
    refused = _mcp(server, "settings_update", {"changes": {"album_choice_ep_later_album": "any"}})
    assert refused.is_error

    generic = service.invoke(
        "settings.update", {"changes": {"album_artist_featured_credit": "as_credited"}}
    )
    assert generic["album_artist_featured_credit"] == "as_credited"
    with pytest.raises(ValueError):
        service.invoke("settings.update", {"changes": {"full_auto_identity_mismatch": "maybe"}})
    settings = service.invoke("settings.get", {})
    assert (
        settings["album_choice_film_composer_soundtrack_artist"],
        settings["album_choice_single_title_clash"],
        settings["album_artist_featured_credit"],
    ) == ("various_artists", "exact_title", "as_credited")
    capabilities = {
        item["name"]: item for item in service.invoke("system.capabilities", {})["operations"]
    }
    assert "written_twin_checks" in capabilities["settings.get"]["summary"]
