"""Adversarial validation coverage for persisted evidence and trusted boundaries."""

from __future__ import annotations

import sys
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from beatneat.application.duplicate_service import (
    DuplicateCandidateGroup,
    DuplicateCandidateMember,
    _assess_keep_candidates,
    _validate_page,
)
from beatneat.application.exact_duplicate_service import (
    ExactDuplicateAnalysis,
    ExactDuplicateGroup,
    _validated_digest,
)
from beatneat.domain.external_links import build_review_links
from beatneat.domain.identification import CandidateProposal, EvidenceItem
from beatneat.domain.library import InventoryFilter
from beatneat.providers.credentials import (
    CredentialResolutionError,
    CredentialStorageError,
    SecureCredentialResolver,
    keyring_target,
    store_keyring_secret,
)

_DIGEST = "a" * 64
_NOW = datetime(2026, 8, 1, tzinfo=UTC)


def _test_path(name: str) -> Path:
    return (Path.cwd() / "synthetic-music" / name).resolve()


def _member(index: int = 1) -> DuplicateCandidateMember:
    return DuplicateCandidateMember(
        inventory_record_id=index,
        path=_test_path(f"song-{index}.mp3"),
        size_bytes=100,
        modified_time_ns=200,
    )


def _group() -> DuplicateCandidateGroup:
    members = (_member(1), _member(2))
    return DuplicateCandidateGroup(
        fingerprint_digest=_DIGEST,
        algorithm="chromaprint",
        algorithm_version="2",
        duration_ms=1_000,
        total_members=2,
        members=members,
        members_truncated=False,
        keep_assessments=_assess_keep_candidates(members, reference_duration_ms=1_000),
    )


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"inventory_record_id": 0}, "positive integer"),
        ({"inventory_record_id": True}, "positive integer"),
        ({"path": Path("relative.mp3")}, "absolute"),
        ({"path": "C:/music/song.mp3"}, "absolute"),
        ({"size_bytes": -1}, "non-negative"),
        ({"size_bytes": True}, "non-negative"),
        ({"modified_time_ns": -1}, "non-negative"),
        ({"modified_time_ns": True}, "non-negative"),
    ],
)
def test_duplicate_member_rejects_invalid_persisted_identity(
    changes: dict[str, object], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        replace(_member(), **changes)


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"fingerprint_digest": "A" * 64}, "lowercase SHA-256"),
        ({"fingerprint_digest": "a" * 63}, "lowercase SHA-256"),
        ({"algorithm": "other"}, "Chromaprint algorithm 2"),
        ({"algorithm_version": "1"}, "Chromaprint algorithm 2"),
        ({"duration_ms": 0}, "positive integer"),
        ({"duration_ms": True}, "positive integer"),
        ({"total_members": 1}, "at least two"),
        ({"members": [_member(), _member(2)]}, "bounded"),
        ({"members": (_member(),)}, "bounded"),
        ({"total_members": 3}, "truncation"),
        ({"evidence_kind": "guess"}, "fixed"),
        ({"source_removal_authorized": True}, "cannot authorize"),
    ],
)
def test_duplicate_group_rejects_non_authoritative_evidence(
    changes: dict[str, object], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        replace(_group(), **changes)


@pytest.mark.parametrize(
    "arguments",
    [
        {"limit": 0, "offset": 0, "member_limit": 2},
        {"limit": True, "offset": 0, "member_limit": 2},
        {"limit": 1, "offset": -1, "member_limit": 2},
        {"limit": 1, "offset": True, "member_limit": 2},
        {"limit": 1, "offset": 0, "member_limit": 1},
        {"limit": 1, "offset": 0, "member_limit": True},
    ],
)
def test_duplicate_page_bounds_are_fail_closed(arguments: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        _validate_page(**arguments)


def _exact_group() -> ExactDuplicateGroup:
    return ExactDuplicateGroup(
        sha256_digest=_DIGEST,
        size_bytes=100,
        members=(_test_path("a.mp3"), _test_path("b.mp3")),
    )


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"sha256_digest": "z" * 64}, "lowercase SHA-256"),
        ({"size_bytes": -1}, "non-negative"),
        ({"size_bytes": True}, "non-negative"),
        ({"members": (_test_path("a.mp3"),)}, "at least two"),
        ({"members": [_test_path("a.mp3"), _test_path("b.mp3")]}, "at least two"),
        ({"members": (Path("relative.mp3"), _test_path("b.mp3"))}, "absolute"),
        ({"evidence_kind": "probable"}, "fixed"),
        ({"source_removal_authorized": True}, "cannot authorize"),
    ],
)
def test_exact_group_rejects_invalid_or_executable_evidence(
    changes: dict[str, object], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        replace(_exact_group(), **changes)


@pytest.mark.parametrize("value", [None, 1, "A" * 64, "a" * 63, "a" * 65])
def test_exact_digest_validation_rejects_noncanonical_values(value: object) -> None:
    with pytest.raises(ValueError, match="lowercase SHA-256"):
        _validated_digest(value)


def test_exact_analysis_rejects_inconsistent_counts_and_authorization() -> None:
    valid = ExactDuplicateAnalysis(
        fingerprint_digest=_DIGEST,
        total_candidates=2,
        hashed_members=2,
        exact_groups=(_exact_group(),),
        stale_paths=(),
        unavailable_paths=(),
        cancelled=False,
    )
    with pytest.raises(ValueError, match="counts"):
        replace(valid, hashed_members=3)
    with pytest.raises(ValueError, match="counts"):
        replace(valid, total_candidates=True)
    with pytest.raises(ValueError, match="counts"):
        replace(valid, hashed_members=True)
    with pytest.raises(ValueError, match="cancellation"):
        replace(valid, cancelled="no")
    with pytest.raises(ValueError, match="lowercase SHA-256"):
        replace(valid, fingerprint_digest="bad")
    with pytest.raises(ValueError, match="cannot authorize"):
        replace(valid, source_removal_authorized=True)


def _evidence() -> EvidenceItem:
    return EvidenceItem(
        source="MusicBrainz",
        kind="recording",
        supports=True,
        weight=0.8,
        summary="Matched recording identity",
        source_url="https://musicbrainz.org/recording/abc",
        retrieved_at=_NOW,
    )


@pytest.mark.parametrize(
    "changes",
    [
        {"source": " "},
        {"kind": " "},
        {"summary": " "},
        {"weight": -0.1},
        {"weight": 1.1},
        {"retrieved_at": datetime(2026, 8, 1)},
    ],
)
def test_evidence_requires_bounded_confidence_and_aware_time(changes: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        replace(_evidence(), **changes)


def _proposal() -> CandidateProposal:
    return CandidateProposal(
        provider="MusicBrainz",
        provider_recording_id="recording",
        provider_release_id="release",
        title="Title",
        artist="Artist",
        album="Album",
        release_group_id="group",
        release_date="2020-01-01",
        original_release_date="2019-01-01",
        edition="Edition",
        source_url="https://musicbrainz.org/recording/recording",
        confidence_score=0.9,
        recording_confidence_score=0.9,
        release_confidence_score=0.8,
        rank=1,
        query_summary="fingerprint lookup",
        retrieved_at=_NOW,
        evidence=(_evidence(),),
    )


@pytest.mark.parametrize(
    "changes",
    [
        {"provider": " "},
        {"title": " "},
        {"artist": " "},
        {"confidence_score": -0.1},
        {"confidence_score": 1.1},
        {"recording_confidence_score": -0.1},
        {"recording_confidence_score": 1.1},
        {"release_confidence_score": -0.1},
        {"release_confidence_score": 1.1},
        {"rank": 0},
        {"query_summary": " "},
        {"retrieved_at": datetime(2026, 8, 1)},
    ],
)
def test_candidate_proposal_rejects_invalid_review_evidence(changes: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        replace(_proposal(), **changes)


@pytest.mark.parametrize(
    "source_url",
    [
        "http://musicbrainz.org/recording/abc",
        "https://attacker.invalid/recording/abc",
        "https://user@musicbrainz.org/recording/abc",
        "https://musicbrainz.org:444/recording/abc",
        "https://musicbrainz.org/recording/abc?secret=1",
        "https://musicbrainz.org/recording/abc#fragment",
        "https://musicbrainz.org:bad/recording/abc",
        "x" * 2049,
        42,
    ],
)
def test_review_links_drop_untrusted_source_urls(source_url: object) -> None:
    links = build_review_links(title="  A   Title ", artist="An Artist", source_url=source_url)  # type: ignore[arg-type]
    assert links.source_url is None
    assert links.musicbrainz_search_url.startswith("https://musicbrainz.org/search?")
    assert links.discogs_search_url.startswith("https://www.discogs.com/search/?")


def test_review_links_accept_trusted_subdomain_and_optional_source() -> None:
    trusted = "https://beta.musicbrainz.org/recording/abc"
    assert (
        build_review_links(title="Title", artist="Artist", source_url=trusted).source_url == trusted
    )
    assert build_review_links(title="Title", artist="Artist", source_url=None).source_url is None


@pytest.mark.parametrize(
    ("title", "artist", "error"),
    [
        (1, "Artist", TypeError),
        ("Title", 1, TypeError),
        (" ", "Artist", ValueError),
        ("Title", "x" * 501, ValueError),
        ("Title\x00", "Artist", ValueError),
    ],
)
def test_review_link_search_text_is_bounded(
    title: object, artist: object, error: type[Exception]
) -> None:
    with pytest.raises(error):
        build_review_links(title=title, artist=artist, source_url=None)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "changes",
    [
        {"text": 1},
        {"text": "x" * 201},
        {"text": "bad\x00text"},
        {"pipeline": "unknown"},
        {"pipeline": 1},
    ],
)
def test_inventory_filters_reject_unbounded_or_unknown_values(changes: dict[str, object]) -> None:
    with pytest.raises((TypeError, ValueError)):
        InventoryFilter(**changes)  # type: ignore[arg-type]


def test_inventory_filter_normalizes_search_text() -> None:
    assert (
        InventoryFilter(text="  Album   Artist ", pipeline="review_required").text == "Album Artist"
    )


def test_credential_resolver_handles_environment_and_invalid_references(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resolver = SecureCredentialResolver()
    monkeypatch.setenv("MP3_CLEANER_TEST_TOKEN", "token")
    assert resolver.resolve("env:MP3_CLEANER_TEST_TOKEN") == "token"
    assert resolver.resolve("env:   ") is None
    assert resolver.resolve("keyring:missing-separator") is None
    assert resolver.resolve("unknown:value") is None


def test_credential_resolver_sanitizes_keyring_results_and_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resolver = SecureCredentialResolver()
    monkeypatch.setitem(sys.modules, "keyring", SimpleNamespace(get_password=lambda *_: " secret "))
    assert resolver.resolve("keyring:service/user") == "secret"
    monkeypatch.setitem(sys.modules, "keyring", SimpleNamespace(get_password=lambda *_: "  "))
    assert resolver.resolve("keyring:service/user") is None

    def fail(*_args: object) -> str:
        raise RuntimeError("secret backend detail")

    monkeypatch.setitem(sys.modules, "keyring", SimpleNamespace(get_password=fail))
    with pytest.raises(
        CredentialResolutionError, match="Credential store is unavailable"
    ) as caught:
        resolver.resolve("keyring:service/user")
    assert "secret backend detail" not in str(caught.value)


def test_keyring_storage_validates_reference_and_never_returns_the_secret(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stored: list[tuple[str, str, str]] = []
    monkeypatch.setitem(
        sys.modules,
        "keyring",
        SimpleNamespace(
            get_password=lambda *_: None, set_password=lambda *values: stored.append(values)
        ),
    )

    assert keyring_target("keyring:beatneat/acoustid") == ("beatneat", "acoustid")
    assert store_keyring_secret("keyring:beatneat/acoustid", " client-key ") is None
    assert stored == [("beatneat", "acoustid", "client-key")]
    with pytest.raises(ValueError, match="keyring reference"):
        store_keyring_secret("env:KEY", "client-key")
    with pytest.raises(ValueError, match="cannot be empty"):
        store_keyring_secret("keyring:beatneat/acoustid", "  ")


def test_keyring_storage_sanitizes_backend_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*_args: object) -> None:
        raise RuntimeError("private backend detail")

    monkeypatch.setitem(sys.modules, "keyring", SimpleNamespace(set_password=fail))
    with pytest.raises(CredentialStorageError, match="Credential store is unavailable") as caught:
        store_keyring_secret("keyring:beatneat/acoustid", "client-key")
    assert "private backend detail" not in str(caught.value)
