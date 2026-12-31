"""0.7.96 part A: the follow-up f findings 1, 2, 4 and 5.

1. Ruling (cg) in the audits: billing forms of one act (a surname either way, a band billing, an
   initialism) are no spelling split and count as synchronized in the Plex check: Nilsson /
   Harry Nilsson, Smokey Robinson & The Miracles / The Miracles, Lisa Loeb & Nine Stories / Lisa
   Loeb, Emergency Broadcast Network / EBN.
2. Look-alike characters in album titles are written in their plain form in the spelling audit
   (Your Hit Parade with a U+2236 ratio sign), and the basis says so.
4. A candidate approval whose release is the act's own album writes the release's credit as album
   artist instead of the compilation rip's raw "Various Artists" (Louisiana Red's Hot Sauce).
5. ``library.track_totals.audit`` lists compilation track numbers left on an album write (Nilsson
   Schmilsson's 19/23 for an album of 10 tracks), with the tranche decisions that fix them.

The UAT sandbox with synthetic inventory rows, candidates, payloads and stored Plex checks only.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from tests.unit.automation.test_v0794b_spelling_splits import _stored

from beatneat.application.plex_check import misfile_verdict
from beatneat.application.release_identity import candidate_artist_album_release
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.automation.spelling_split_operations import SPLIT_BASES
from beatneat.db.models import (
    FingerprintModel,
    IdentificationCandidateModel,
    IdentificationRunModel,
    InventoryRecordModel,
    ProviderResultModel,
)
from beatneat.db.repositories import normalize_path
from beatneat.domain.spelling_splits import classify_split, is_act_billing

pytestmark = pytest.mark.allow_loopback

_NOW = datetime(2026, 11, 1, tzinfo=UTC)


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0796a-followup-f")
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


# ---- finding 1: billing forms of one act --------------------------------------------------------


@pytest.mark.parametrize(
    ("file_value", "plex_value", "expected"),
    [
        ("Nilsson", "Harry Nilsson", True),
        ("Harry Nilsson", "Nilsson", True),  # either direction
        ("Smokey Robinson & The Miracles", "The Miracles", True),
        ("The Miracles", "Smokey Robinson & The Miracles", True),
        ("Lisa Loeb & Nine Stories", "Lisa Loeb", True),
        ("Diana Ross & The Supremes", "The Supremes", True),
        ("EBN", "Emergency Broadcast Network", True),
        ("Emergency Broadcast Network", "EBN", True),
        ("Queen & David Bowie", "Queen", False),  # a duet is no billing form
        ("Simon & Garfunkel", "Simon", False),
        ("AC", "Alice Cooper", False),  # two letters name too many acts
        ("Nilsson", "Nilsson", False),
    ],
)
def test_billing_forms_of_one_act(file_value: str, plex_value: str, expected: bool) -> None:
    assert is_act_billing(file_value, plex_value) is expected


def test_an_initialism_billing_is_no_misfile() -> None:
    def verdict(billing: bool) -> Any:
        return misfile_verdict(
            artist="EBN",
            album_artist="EBN",
            plex_artist="Emergency Broadcast Network",
            various_original=False,
            similarity=60,
            release_billing=billing,
        )

    assert (verdict(True).misfiled, verdict(True).reason) == (False, "release_billing")
    assert (verdict(False).misfiled, verdict(False).reason) == (True, "unrelated_artist")


def _file(service: AutomationService, tmp_path: Path, name: str, **tags: Any) -> str:
    path = tmp_path / "library" / f"{name}.mp3"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"ID3 synthetic " + name.encode())
    with service.session_factory.begin() as session:
        session.add(
            InventoryRecordModel(
                path=str(path),
                normalized_path=normalize_path(path),
                filename=path.name,
                size_bytes=path.stat().st_size,
                modified_time_ns=path.stat().st_mtime_ns,
                status="ok",
                discovered_at=_NOW,
                artwork_count=0,
                **{"title": f"Song {name}", **tags},
            )
        )
    return str(path)


def test_the_spelling_audit_keeps_the_longer_billing_too(
    service: AutomationService, tmp_path: Path
) -> None:
    """A release credited "Harry Nilsson" (Collections) where Plex's agent says "Nilsson": the
    file's billing stays; Plex's shorter name is not proposed."""

    assert classify_split("artist", "Harry Nilsson", "Nilsson") == "name_form"
    path = _file(
        service, tmp_path, "collections", artist="Harry Nilsson", album="Collections",
        album_artist="Harry Nilsson",
    )  # fmt: skip
    _stored(service, path, {"artist": {"file": "Harry Nilsson", "plex": "Nilsson"}})

    result = service.invoke("library.spelling_splits.audit", {})

    (item,) = result["items"]
    assert item["proposed"] is None
    assert item["fields"]["artist"]["basis"] == "release_billing_kept"


# ---- finding 2: look-alikes in album titles ------------------------------------------------------


def test_a_lookalike_album_title_is_never_proposed(
    service: AutomationService, tmp_path: Path
) -> None:
    """Plex spells "Your Hit Parade" with a U+2236 ratio sign: the file's plain colon is kept; a
    file carrying the ratio sign gets the plain colon."""

    lookalike = "Your Hit Parade\N{RATIO} The Early '60s"
    plain = "Your Hit Parade: The Early '60s"
    kept = _file(
        service, tmp_path, "hit-parade", artist="Various Artists", album=plain,
        album_artist="Various Artists",
    )  # fmt: skip
    fixed = _file(
        service, tmp_path, "hit-parade-2", artist="Various Artists", album=lookalike,
        album_artist="Various Artists",
    )  # fmt: skip
    _stored(service, kept, {"album": {"file": plain, "plex": lookalike}})
    _stored(service, fixed, {"album": {"file": lookalike, "plex": plain}})

    result = service.invoke("library.spelling_splits.audit", {})

    items = {item["path"]: item for item in result["items"]}
    assert items[kept]["proposed"] is None
    assert items[fixed]["proposed"] == {"album": plain}
    proposals = [value for item in items.values() for value in (item["proposed"] or {}).values()]
    assert all("\N{RATIO}" not in value for value in proposals)
    assert "lookalike_repair" in SPLIT_BASES


# ---- finding 4: a candidate approval of the act's own album --------------------------------------


def _payload_candidate(
    service: AutomationService,
    *,
    primary: str,
    secondary: list[str],
    credit: str,
    title: str = "Hot Sauce",
) -> str:
    """An applied candidate of the sandbox's file whose stored release entry is described."""

    release = str(uuid.uuid4())
    recording = str(uuid.uuid4())
    with service.session_factory.begin() as session:
        record = session.scalar(select(InventoryRecordModel))
        assert record is not None
        fingerprint = FingerprintModel(
            algorithm="chromaprint", algorithm_version="2", duration_ms=1,
            fingerprint_payload="x", fingerprint_digest=uuid.uuid4().hex,
            generated_at=_NOW,
        )  # fmt: skip
        session.add(fingerprint)
        session.flush()
        run = str(uuid.uuid4())
        session.add(
            IdentificationRunModel(
                id=run, inventory_record_id=record.id, fingerprint_id=fingerprint.id,
                source_size_bytes=1, source_modified_time_ns=1, resolver_version="40",
                scoring_policy_version="test", status="completed", created_at=_NOW,
            )
        )  # fmt: skip
        session.flush()
        session.add(
            ProviderResultModel(
                id=str(uuid.uuid4()), identification_run_id=run, provider_lookup_job_id=None,
                provider="musicbrainz", result_kind="recording", external_id=recording,
                payload=json.dumps({"recording_id": recording, "releases": [{
                    "release_id": release, "title": title, "date": "1987",
                    "release_group_id": str(uuid.uuid4()), "release_group_title": title,
                    "primary_type": primary, "secondary_types": secondary,
                    "artist_credit": credit,
                }]}),
                from_cache=False, retrieved_at=_NOW,
            )
        )  # fmt: skip
        candidate = str(uuid.uuid4())
        session.add(
            IdentificationCandidateModel(
                id=candidate, inventory_record_id=record.id, identification_run_id=run,
                provider="musicbrainz-deep-research", provider_recording_id=recording,
                provider_release_id=release, title="Song", artist="Louisiana Red", album=title,
                confidence_score=0.9, rank=1, status="proposed",
                query_summary="Deep Research.", retrieved_at=_NOW,
            )
        )  # fmt: skip
    return candidate


def test_the_release_of_an_artist_album_is_recognised(service: AutomationService) -> None:
    album = _payload_candidate(service, primary="Album", secondary=[], credit="Louisiana Red")
    compilation = _payload_candidate(
        service, primary="Album", secondary=["Compilation"], credit="Various Artists"
    )
    soundtrack = _payload_candidate(
        service, primary="Album", secondary=["Soundtrack"], credit="Louisiana Red"
    )
    with service.session_factory() as session:
        assert candidate_artist_album_release(session, album) == ("Louisiana Red", "Hot Sauce")
        assert candidate_artist_album_release(session, compilation) is None
        assert candidate_artist_album_release(session, soundtrack) is None


def test_a_candidate_approval_takes_the_release_credit_over_various_artists(
    service: AutomationService,
) -> None:
    candidate = _payload_candidate(service, primary="Album", secondary=[], credit="Louisiana Red")

    album_artist, _locked = service._decision_album_artist(
        current_artist="Louisiana Red",
        current_album_artist="Various Artists",
        decision_album="Hot Sauce",
        researched=None,
        artist="Louisiana Red",
        lock_album=True,
        candidate_id=candidate,
        finish=False,
    )
    assert album_artist == "Louisiana Red"

    service.update_settings({"album_artist_various_on_artist_album": "keep_current"})
    kept, _locked = service._decision_album_artist(
        current_artist="Louisiana Red",
        current_album_artist="Various Artists",
        decision_album="Hot Sauce",
        researched=None,
        artist="Louisiana Red",
        lock_album=True,
        candidate_id=candidate,
        finish=False,
    )
    assert kept == "Various Artists"


def test_another_album_than_the_release_keeps_its_album_artist(
    service: AutomationService,
) -> None:
    candidate = _payload_candidate(service, primary="Album", secondary=[], credit="Louisiana Red")

    album_artist, _locked = service._decision_album_artist(
        current_artist="Louisiana Red",
        current_album_artist="Various Artists",
        decision_album="Blues Masters Volume 3",
        researched=None,
        artist="Louisiana Red",
        lock_album=True,
        candidate_id=candidate,
        finish=False,
    )
    assert album_artist == "Various Artists"


# ---- finding 5: track numbers larger than the album ----------------------------------------------


def _numbered(
    service: AutomationService,
    tmp_path: Path,
    name: str,
    *,
    album: str,
    number: int,
    total: int,
    release_number: int | None,
    release_total: int | None,
    candidate_album: str | None = None,
) -> str:
    path = tmp_path / "mp3-cleaner-uat-v0796a-followup-f" / "media" / f"{name}.mp3"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"ID3 synthetic " + name.encode())
    with service.session_factory.begin() as session:
        record = InventoryRecordModel(
            path=str(path), normalized_path=normalize_path(path), filename=path.name,
            size_bytes=1, modified_time_ns=1, status="ok", discovered_at=_NOW,
            title=f"Song {name}", artist="Nilsson", album=album, album_artist="Nilsson",
            track_number=number, track_total=total, artwork_count=0,
        )  # fmt: skip
        session.add(record)
        session.flush()
        if release_total is not None:
            session.add(
                IdentificationCandidateModel(
                    id=str(uuid.uuid4()), inventory_record_id=record.id,
                    provider="musicbrainz-deep-research", provider_recording_id=None,
                    title=f"Song {name}", artist="Nilsson", album=candidate_album or album,
                    album_artist="Nilsson", release_track_number=release_number,
                    release_track_total=release_total, confidence_score=0.9, rank=1,
                    status="applied", query_summary="Deep Research.", retrieved_at=_NOW,
                )
            )  # fmt: skip
    return str(path)


def test_compilation_track_numbers_on_an_album_are_listed(
    service: AutomationService, tmp_path: Path
) -> None:
    without = _numbered(
        service, tmp_path, "without-you", album="Nilsson Schmilsson", number=19, total=23,
        release_number=6, release_total=10,
    )  # fmt: skip
    fitting = _numbered(
        service, tmp_path, "coconut", album="Nilsson Schmilsson", number=9, total=10,
        release_number=9, release_total=10,
    )  # fmt: skip
    # No candidate of its own: the album's other copies give the count; the number is unknown.
    jump = _numbered(
        service, tmp_path, "jump", album="Nilsson Schmilsson", number=14, total=20,
        release_number=None, release_total=None,
    )  # fmt: skip

    result = service.invoke("library.track_totals.audit", {})

    items = {item["path"]: item for item in result["items"]}
    assert fitting not in items
    assert items[without]["proposed"] == {"track_number": 6, "track_total": 10}
    assert items[without]["source"] == "own_release"
    assert set(items[without]["reasons"]) == {
        "track_total_exceeds_album",
        "track_number_exceeds_album",
    }
    assert items[jump]["source"] == "album_release"
    assert items[jump]["needs_review"] is True and items[jump]["proposed"] is None
    assert result["tranche_items"] == [
        {
            "path": without,
            "decision": "values",
            "values": {"track_number": 6, "track_total": 10},
            "note": result["tranche_items"][0]["note"],
        }
    ]
    assert result["next_step"]["operation"] == "library.tranche.preview"
    assert result["read_only"] is True
    assert result["summary"]["needs_review"] == 1

    service.update_settings({"album_change_track_numbers": "keep"})
    kept = service.invoke("library.track_totals.audit", {})
    assert kept["next_step"] is None and "keep" in kept["next_action"]


def test_the_track_totals_audit_is_on_every_interface(service: AutomationService) -> None:
    capabilities = {item["name"] for item in service.capabilities()["operations"]}
    assert "library.track_totals.audit" in capabilities
    with pytest.raises(ValueError, match="1-1000"):
        service.invoke("library.track_totals.audit", {"limit": 0})
