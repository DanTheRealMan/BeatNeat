"""0.7.96 part A: a Discogs cover pinned to a self-titled album must be of its edition.

The contradiction review: an earlier lane pinned the 1993 album's front (Discogs
R-486950, also titled "Duran Duran") for Duran Duran's 1981 debut "Duran Duran". A Full Auto write
of such a reviewed cover is refused with the check named; a pin of the album's own year (or a
later country's first pressing, or the decided remaster's year) is kept.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from beatneat.application.self_titled_cover import (
    discogs_pin,
    is_self_titled,
    self_titled_cover_check,
    self_titled_cover_refusal,
)
from beatneat.automation.service import AutomationService
from beatneat.domain.identification import CandidateRecord
from beatneat.providers.http import ProviderHttpError


@dataclass(frozen=True)
class _Facts:
    year: int | None


class _Gateway:
    def __init__(
        self, releases: Mapping[int, int | None], masters: Mapping[int, int | None]
    ) -> None:
        self.releases = releases
        self.masters = masters
        self.calls: list[tuple[str, int]] = []

    def release(self, release_id: int) -> _Facts | None:
        self.calls.append(("release", release_id))
        if release_id not in self.releases:
            return None
        return _Facts(self.releases[release_id])

    def master(self, master_id: int) -> _Facts | None:
        self.calls.append(("master", master_id))
        if master_id not in self.masters:
            return None
        return _Facts(self.masters[master_id])


class _Failing(_Gateway):
    def release(self, release_id: int) -> _Facts | None:
        raise ProviderHttpError("Discogs is unavailable.", status=503, retryable=True)


_WEDDING_ALBUM = 486950  # Discogs release of the 1993 "Duran Duran" (The Wedding Album).
_DEBUT_UK = 1014286  # a 1981 UK pressing of the debut (illustrative id).
_DEBUT_US = 1500001  # a 1982 US pressing of the debut (illustrative id).
_GATEWAY_YEARS = {_WEDDING_ALBUM: 1993, _DEBUT_UK: 1981, _DEBUT_US: 1982}


def _check(image_id: int, *, album: str = "Duran Duran", dates: tuple[str | None, ...] = ()) -> Any:
    gateway = _Gateway(_GATEWAY_YEARS, {12345: 1993})
    return self_titled_cover_check(
        album=album,
        acts=("Duran Duran", "Duran Duran"),
        dates=dates or ("1981-06-15", "1981-06-15"),
        provider_key="discogs",
        image_id=image_id,
        gateway=gateway,
    )


def test_self_titled_albums_ignore_case_articles_and_punctuation() -> None:
    assert is_self_titled("Duran Duran", ("Duran Duran",))
    assert is_self_titled("Cars", ("The Cars",))
    assert is_self_titled("The Go-Go's", (None, "Go-Gos"))
    assert not is_self_titled("Rio", ("Duran Duran",))
    assert not is_self_titled("", ("",))


def test_a_discogs_image_id_names_its_release_or_master() -> None:
    assert discogs_pin("discogs", _WEDDING_ALBUM * 100) is not None
    assert discogs_pin("discogs", _WEDDING_ALBUM * 100).identity == _WEDDING_ALBUM  # type: ignore[union-attr]
    master = discogs_pin("discogs", 12345 * 100 + 99)
    assert master is not None and (master.kind, master.identity) == ("master", 12345)
    single = discogs_pin("discogs", _DEBUT_UK * 100 + 98)
    assert single is not None and (single.kind, single.identity) == ("release", _DEBUT_UK)
    assert discogs_pin("coverartarchive", 33390286058) is None
    assert discogs_pin("discogs", True) is None
    assert discogs_pin("discogs", 42) is None


def test_the_wedding_album_front_is_refused_for_the_1981_debut() -> None:
    check = _check(_WEDDING_ALBUM * 100)
    assert check == {
        "discovery": "self_titled_edition",
        "result": "year_mismatch",
        "discogs": f"release/{_WEDDING_ALBUM}",
        "discogs_year": 1993,
        "album_years": [1981],
    }
    message = self_titled_cover_refusal("Duran Duran", check)
    assert "1993" in message and "1981" in message and "no cover was embedded" in message
    # The 1993 master's image too.
    assert _check(12345 * 100 + 99) is not None


def test_the_albums_own_edition_is_kept() -> None:
    assert _check(_DEBUT_UK * 100) is None
    # A later country's first pressing, a year later.
    assert _check(_DEBUT_US * 100 + 1) is None
    # The decided release is a 1993 reissue that reprints the 1993 front: its own year counts.
    assert _check(_WEDDING_ALBUM * 100, dates=("1981-06-15", "1993-02-11")) is None


def test_nothing_is_refused_without_a_self_titled_album_or_a_known_year() -> None:
    assert _check(_WEDDING_ALBUM * 100, album="Rio") is None
    assert _check(_WEDDING_ALBUM * 100, dates=(None, None)) is None
    assert _check(999 * 100) is None  # the release is unknown
    failing = _Failing({}, {})
    assert (
        self_titled_cover_check(
            album="Duran Duran",
            acts=("Duran Duran",),
            dates=("1981",),
            provider_key="discogs",
            image_id=_WEDDING_ALBUM * 100,
            gateway=failing,
        )
        is None
    )
    assert (
        self_titled_cover_check(
            album="Duran Duran",
            acts=("Duran Duran",),
            dates=("1981",),
            provider_key="discogs",
            image_id=_WEDDING_ALBUM * 100,
            gateway=None,
        )
        is None
    )


def _candidate(album: str, release_date: str) -> CandidateRecord:
    return CandidateRecord(
        id="candidate-1",
        inventory_record_id=1,
        provider="musicbrainz",
        provider_recording_id=None,
        provider_release_id=None,
        title="Girls on Film",
        artist="Duran Duran",
        album=album,
        release_group_id=None,
        release_date=release_date,
        original_release_date=release_date,
        edition=None,
        source_url=None,
        confidence_score=0.9,
        recording_confidence_score=None,
        release_confidence_score=None,
        rank=1,
        status="pending",
        query_summary="",
        retrieved_at=datetime(2026, 11, 1, tzinfo=UTC),
        album_artist="Duran Duran",
    )


def test_a_reviewed_cover_resolution_refuses_the_wrong_edition(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    service = AutomationService.__new__(AutomationService)
    gateway = _Gateway(_GATEWAY_YEARS, {})
    monkeypatch.setattr(
        service,
        "_artwork_candidate_context",
        lambda _path, _candidate_id: (_candidate("Duran Duran", "1981-06-15"), ()),
        raising=False,
    )
    monkeypatch.setattr(service, "_discogs_years", lambda: gateway, raising=False)
    source = tmp_path / "Girls on Film.mp3"

    resolution = service._resolve_reviewed_artwork(
        source,
        "candidate-1",
        {"provider_key": "discogs", "image_id": _WEDDING_ALBUM * 100},
    )

    assert resolution.image is None
    assert resolution.checks[0]["discovery"] == "self_titled_edition"
    assert resolution.refusal is not None and "self-titled" in resolution.refusal
    assert gateway.calls == [("release", _WEDDING_ALBUM)]
    # Not a Discogs pin: no lookup at all.
    assert service._self_titled_cover_edition(source, "candidate-1", "coverartarchive", 1) is None
    assert gateway.calls == [("release", _WEDDING_ALBUM)]
    # The album's own edition passes the check (resolution then looks for the offer as before).
    assert (
        service._self_titled_cover_edition(source, "candidate-1", "discogs", _DEBUT_UK * 100)
        is None
    )
