"""0.7.94 part B: ``library.spelling_splits.audit`` follows the release's title and
the name authority (the contradictions audit's follow-up e).

0.7.93 always proposed Plex's spelling: for High School Musical the file already carried the
release's colon form (Plex had followed six unreviewed copies), and where Plex had split Miss E
...So Addictive into two albums each half was proposed the other's spelling. Under
``spelling_splits_authority`` = ``release_title`` a file already in the release's title is kept
(``release_title_kept``), one album gets at most one spelling, and artists follow the name
authority order; ``plex_spelling`` reproduces 0.7.93.

The UAT sandbox with synthetic inventory rows, candidates and stored Plex check documents only.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.automation.spelling_split_operations import SPLIT_BASES
from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel
from beatneat.db.repositories import normalize_path
from beatneat.db.tranche_repository import TrancheJobRepository

pytestmark = pytest.mark.allow_loopback

_NOW = datetime(2026, 11, 1, tzinfo=UTC)
ELLIPSIS = "\N{HORIZONTAL ELLIPSIS}"
RELEASE_MISS_E = f"Miss E{ELLIPSIS} So Addictive"
PLEX_MISS_E = "Miss E ...So Addictive"
HSM_RELEASE = "High School Musical 3: Senior Year"
HSM_PLEX = "High School Musical 3 Senior Year"


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0794b-spelling-splits")
    opened = AutomationService.open(seeded.app_paths)
    try:
        opened.update_settings(
            {
                "online_lookup_enabled": False,
                "embed_artwork": False,
                "backup_directory": str(seeded.backup_directory),
                "plex_enabled": False,
            }
        )
        yield opened
    finally:
        opened.close()


def _file(
    service: AutomationService,
    tmp_path: Path,
    name: str,
    *,
    album: str,
    album_artist: str,
    artist: str | None = None,
    release_album: str | None = None,
) -> str:
    """A written file of the Library (``release_album``: its applied MusicBrainz candidate's
    album, the release's own title)."""

    # The Library is what lies in its folders (0.9.10).
    library = tmp_path / "mp3-cleaner-uat-v0794b-spelling-splits" / "media" / "library"
    path = library / f"{name}.mp3"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"ID3 synthetic " + name.encode())
    with service.session_factory.begin() as session:
        record = InventoryRecordModel(
            path=str(path),
            normalized_path=normalize_path(path),
            filename=path.name,
            size_bytes=path.stat().st_size,
            modified_time_ns=path.stat().st_mtime_ns,
            status="ok",
            discovered_at=_NOW,
            title=f"Song {name}",
            artist=artist or album_artist,
            album=album,
            album_artist=album_artist,
            artwork_count=0,
        )
        session.add(record)
        session.flush()
        if release_album is not None:
            session.add(
                IdentificationCandidateModel(
                    id=str(uuid.uuid4()),
                    inventory_record_id=record.id,
                    provider="musicbrainz-deep-research",
                    provider_recording_id=str(uuid.uuid4()),
                    provider_release_id=str(uuid.uuid4()),
                    title=f"Song {name}",
                    artist=artist or album_artist,
                    album=release_album,
                    album_artist=album_artist,
                    confidence_score=0.95,
                    rank=1,
                    status="applied",
                    query_summary="Deep Research.",
                    retrieved_at=_NOW,
                )
            )
    return str(path)


def _stored(service: AutomationService, path: str, differences: dict[str, Any]) -> None:
    """A tranche job whose written item kept a Plex check with these differences."""

    tranche_id = uuid.uuid4().hex
    with service.session_factory.begin() as session:
        repository = TrancheJobRepository(session)
        repository.insert(
            tranche_id=tranche_id,
            name="group-39",
            document_sha256="0" * 64,
            settings={},
            steps={"receipt": {"status": "completed"}},
            items=[{"index": 0, "path": path, "current_path": path, "decision": "automatic"}],
        )
        repository.update_item(
            tranche_id,
            0,
            state="written",
            outcome="applied",
            detail={"plex": {"status": "different", "differences": differences}},
        )


def _audit(service: AutomationService, **settings: str) -> dict[str, Any]:
    if settings:
        service.update_settings(settings)
    return service.invoke("library.spelling_splits.audit", {})


def _by_path(result: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {item["path"]: item for item in result["items"]}


def test_a_file_in_the_releases_title_is_kept(service: AutomationService, tmp_path: Path) -> None:
    """High School Musical: the file has the release's colon form, Plex the six unreviewed
    copies' spelling."""

    path = _file(
        service, tmp_path, "hsm", album=HSM_RELEASE, album_artist="High School Musical Cast",
        release_album=HSM_RELEASE,
    )  # fmt: skip
    for index in range(6):
        _file(
            service, tmp_path, f"unreviewed-{index}", album=HSM_PLEX,
            album_artist="High School Musical Cast",
        )  # fmt: skip
    _stored(service, path, {"album": {"file": HSM_RELEASE, "plex": HSM_PLEX}})

    result = _audit(service)

    (item,) = result["items"]
    assert item["path"] == path
    assert item["fields"]["album"]["kind"] == "spelling"
    assert item["fields"]["album"]["basis"] == "release_title_kept"
    assert item["fields"]["album"]["authoritative"] == HSM_RELEASE
    assert item["proposed"] is None and item["kept"] == ["album"]
    assert result["rewritable_count"] == 0 and result["next_step"] is None
    assert result["counts_by_basis"] == {"release_title_kept": 1}
    assert result["authority"] == "release_title"
    preview = service.invoke("library.spelling_splits.rewrite.preview", {"paths": [path]})
    assert preview["items"] == [] and preview["confirmation_id"] is None

    # 0.7.93: Plex's spelling.
    (old,) = _audit(service, spelling_splits_authority="plex_spelling")["items"]
    assert old["proposed"] == {"album": HSM_PLEX}
    assert old["fields"]["album"]["basis"] == "plex_spelling"


def _miss_e(service: AutomationService, tmp_path: Path, *, release: bool) -> tuple[str, str]:
    """Plex split the album in two: each half's container carries the other half's spelling."""

    first = _file(
        service, tmp_path, "miss-e-one", album=RELEASE_MISS_E, album_artist="Missy Elliott",
        release_album=RELEASE_MISS_E if release else None,
    )  # fmt: skip
    second = _file(
        service, tmp_path, "miss-e-two", album=PLEX_MISS_E, album_artist="Missy Elliott",
    )  # fmt: skip
    _stored(service, first, {"album": {"file": RELEASE_MISS_E, "plex": PLEX_MISS_E}})
    _stored(service, second, {"album": {"file": PLEX_MISS_E, "plex": RELEASE_MISS_E}})
    return first, second


def test_a_split_album_gets_the_releases_spelling_only(
    service: AutomationService, tmp_path: Path
) -> None:
    first, second = _miss_e(service, tmp_path, release=True)

    result = _audit(service)

    by_path = _by_path(result)
    assert by_path[first]["proposed"] is None
    assert by_path[first]["fields"]["album"]["basis"] == "release_title_kept"
    assert by_path[second]["proposed"] == {"album": RELEASE_MISS_E}
    assert by_path[second]["fields"]["album"]["basis"] == "release_title"
    spellings = {
        (item["proposed"] or {}).get("album") or item["fields"]["album"]["file"]
        for item in result["items"]
    }
    assert spellings == {RELEASE_MISS_E}  # one spelling for the album
    # The preview binds only the proposed file.
    preview = service.invoke("library.spelling_splits.rewrite.preview", {"paths": [first, second]})
    assert [item["path"] for item in preview["items"]] == [second]
    assert preview["confirmation_id"]

    # 0.7.93 proposed each half the other half's spelling.
    old = _by_path(_audit(service, spelling_splits_authority="plex_spelling"))
    assert old[first]["proposed"] == {"album": PLEX_MISS_E}
    assert old[second]["proposed"] == {"album": RELEASE_MISS_E}


def test_without_a_release_title_one_plex_spelling_or_none(
    service: AutomationService, tmp_path: Path
) -> None:
    first, second = _miss_e(service, tmp_path, release=False)

    # Plex's two spellings tie in the Library: neither is proposed.
    undecided = _by_path(_audit(service))
    for path in (first, second):
        assert undecided[path]["proposed"] is None
        assert undecided[path]["fields"]["album"]["basis"] == "split_undecided"

    # One more Library copy in Plex's dotted spelling breaks the tie.
    _file(service, tmp_path, "miss-e-three", album=PLEX_MISS_E, album_artist="Missy Elliott")
    decided = _by_path(_audit(service))
    assert decided[first]["proposed"] == {"album": PLEX_MISS_E}
    assert decided[first]["fields"]["album"]["basis"] == "library_majority_tie_break"
    assert decided[second]["proposed"] is None
    assert decided[second]["fields"]["album"]["basis"] == "library_majority_tie_break_kept"


def test_artists_follow_the_name_authority_order(
    service: AutomationService, tmp_path: Path
) -> None:
    with service.session_factory.begin() as session:
        session.execute(
            text(
                "INSERT INTO artist_name_authority (spelling_key, canonical_name, source, "
                "updated_at) VALUES ('gogos', 'The Go-Go''s', 'plex', :now)"
            ),
            {"now": _NOW.isoformat()},
        )
    raw = _file(service, tmp_path, "raw", album="Beauty and the Beat", album_artist="Go-Go's")
    plex_raw = _file(
        service, tmp_path, "plex-raw", album="Vacation", album_artist="The Go-Go's"
    )  # fmt: skip
    degrees = _file(
        service, tmp_path, "degrees", album="98 Degrees and Rising", album_artist="98 Degrees",
        artist="98 Degrees",
    )  # fmt: skip
    _stored(service, raw, {"album_artist": {"file": "Go-Go's", "plex": "The Go-Go's"}})
    _stored(service, plex_raw, {"album_artist": {"file": "The Go-Go's", "plex": "Go-Go's"}})
    _stored(service, degrees, {"artist": {"file": "98 Degrees", "plex": "98 degrees"}})

    by_path = _by_path(_audit(service))

    assert by_path[raw]["proposed"] == {"album_artist": "The Go-Go's"}
    assert by_path[raw]["fields"]["album_artist"]["basis"] == "name_authority"
    assert by_path[plex_raw]["proposed"] is None
    assert by_path[plex_raw]["fields"]["album_artist"]["basis"] == "name_authority_kept"
    # The preferred spelling (98 Degrees = 98°), neither the file's nor Plex's.
    assert by_path[degrees]["proposed"] == {"artist": "98\N{DEGREE SIGN}"}
    assert by_path[degrees]["fields"]["artist"]["basis"] == "preferred_spelling"

    old = _by_path(_audit(service, spelling_splits_authority="plex_spelling"))
    assert old[raw]["proposed"] == {"album_artist": "The Go-Go's"}
    assert old[plex_raw]["proposed"] == {"album_artist": "Go-Go's"}
    assert old[degrees]["proposed"] == {"artist": "98 degrees"}


def test_the_bases_are_declared() -> None:
    assert {
        "release_title",
        "release_title_kept",
        "library_majority_tie_break",
        "library_majority_tie_break_kept",
        "name_authority_kept",
        "plex_spelling",
        "split_undecided",
    } <= set(SPLIT_BASES)
