"""0.7.68: the duplicate removal's metadata carry never copies a compilation album to the kept copy.

Example: when "Simon & Garfunkel - Mrs Robinson (Columbia).mp3" was kept, the removal carried
the removed copy's reviewed tags onto it: album "Movie Romance" (2002), a compilation. An
audit of 335 carries found 9 compilation-like albums carried, among them "Promo Only: Mainstream
Radio, September 2001" for Enrique Iglesias' "Hero". With
``duplicate_copies_carry_skip_compilations`` (default on) such a carry is held back
(``carry_held_compilation``) when the album artist is Various Artists, the release type is a
compilation the tool knows, or the album is a recognized DJ/promo/compilation series; carried as
before when the kept copy's own tags are a compilation and a reviewer explicitly approved the
values. Synthetic MP3 libraries through the service; a UAT seed for a reviewed write.
"""

from __future__ import annotations

import json
import shutil
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3, TALB, TDRC, TPE2, TRCK
from sqlalchemy import select
from tests.unit.automation.test_v0761_duplicate_copies import (  # noqa: F401
    _audit,
    _copies,
    _mp3,
    _network,
    _record_id,
    _scan,
    library,
)

from beatneat.application import uat_seed
from beatneat.application.release_policy import VERIFIED_AS_IS_REASON
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.media import inspect_media
from beatneat.audio.synthetic_media import mpeg_frames
from beatneat.automation.service import AutomationService
from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore
from beatneat.db.models import (
    IdentificationCandidateModel,
    InventoryRecordModel,
    ProviderResultModel,
    ReviewDecisionModel,
)
from beatneat.domain.duplicate_copies import (
    COMPILATION_SERIES,
    compilation_reasons,
    compilation_series,
    is_various_artists,
)

TITLE = "Mrs. Robinson"
ARTIST = "Simon & Garfunkel"


def _tag(
    path: Path, *, album: str, album_artist: str | None = None, date: str | None = None
) -> None:
    tags = ID3(path)
    tags.delall("TALB")
    tags.add(TALB(encoding=3, text=[album]))
    if album_artist is not None:
        tags.add(TPE2(encoding=3, text=[album_artist]))
    if date is not None:
        tags.add(TDRC(encoding=3, text=[date]))
    tags.add(TRCK(encoding=3, text=["7/18"]))
    tags.save(path, v2_version=3)


def _verified(service: AutomationService, path: Path, *, origin: str = "manual") -> None:
    """The removed copy's tags were verified correct as is (by a reviewer, or Full Auto)."""

    record_id = _record_id(service, path)
    with service.session_factory.begin() as session:
        model = session.get(InventoryRecordModel, record_id)
        assert model is not None
        model.review_state = "rejected"
        session.add(
            ReviewDecisionModel(
                id=str(uuid.uuid4()),
                batch_id=str(uuid.uuid4()),
                inventory_record_id=record_id,
                candidate_id="verified",
                path=str(path),
                decision="kept_unresolved",
                reason=VERIFIED_AS_IS_REASON + ": the folder names the album.",
                provider="musicbrainz-deep-research",
                proposed_title=TITLE,
                proposed_artist=ARTIST,
                confidence_score=1.0,
                decided_at=datetime.now(UTC),
                origin=origin,
            )
        )


def _pair(
    service: AutomationService,
    music: Path,
    *,
    album: str,
    album_artist: str | None,
    kept_album: str | None = None,
    kept_album_artist: str | None = None,
    origin: str = "manual",
) -> tuple[Path, Path]:
    """An unreviewed kept copy and a verified copy with ``album`` in Device Copies."""

    kept = _mp3(
        music / "Main Library" / "Simon & Garfunkel" / "Mrs Robinson (Columbia).mp3",
        title=TITLE,
        artist=ARTIST,
        album=kept_album or album,
    )
    if kept_album_artist is not None:
        _tag(kept, album=kept_album or album, album_artist=kept_album_artist)
    removed = _mp3(
        music / "Device Copies" / "F12" / "ABCD.mp3", title=TITLE, artist=ARTIST, album=album
    )
    _tag(removed, album=album, album_artist=album_artist, date="2002")
    _scan(service, music)
    _verified(service, removed, origin=origin)
    return kept, removed


def _group(service: AutomationService, kept: Path) -> dict[str, Any]:
    return next(group for group in _copies(_audit(service)) if group["kept_path"] == str(kept))


def test_the_movie_romance_carry_is_held_and_the_copy_removed_without_it(
    library: tuple[AutomationService, Path],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, music = library
    kept, removed = _pair(service, music, album="Movie Romance", album_artist="Various Artists")
    before = kept.read_bytes()

    group = _group(service, kept)
    carry = group["carry"]
    assert carry["held"] == "carry_held_compilation" and carry["held_reason"] == "various_artists"
    assert carry["held_reasons"] == ["various_artists"] and carry["held_series"] is None
    assert "'Movie Romance' is a compilation" in carry["held_message"]
    assert group["removable"] is True and group["not_removable"] == []
    summary = service.audit_duplicate_copies(statuses=["copies"])["summary"]
    assert summary["carry_held_compilation"] == 1 and summary["carry_planned"] == 0
    assert summary["carry_held_reasons"] == {"various_artists": 1}

    _network(monkeypatch)
    plan = service.preview_duplicate_copies_removal(paths=[kept, removed])
    assert plan["group_count"] == 1 and plan["carry_count"] == 0
    assert plan["carries_held_compilation_count"] == 1
    (held,) = plan["carries_held_compilation"]
    assert held["kept_path"] == str(kept) and held["album"] == "Movie Romance"
    assert held["reasons"] == ["various_artists"]
    assert plan["groups"][0]["carry_held"]["code"] == "carry_held_compilation"
    assert plan["settings"]["carry_skip_compilations"] is True

    result = service.execute_duplicate_copies_removal(
        paths=[kept, removed], confirmation_id=str(plan["confirmation_id"])
    )

    assert result["status"] == "completed" and result["files_removed"] == 1
    assert result["metadata_carry"] is None
    assert result["carries_held_compilation_count"] == 1
    assert result["groups"][0]["carry_held"]["reason"] == "various_artists"
    assert not removed.exists()
    # The kept copy keeps its own tags, byte for byte.
    assert kept.read_bytes() == before
    (entry,) = result["groups"][0]["removed"]
    events = DuplicateRecoveryEventStore(service.session_factory).load_operation(
        str(entry["operation_id"])
    )
    details = events[-1].payload["details"]
    assert isinstance(details, dict)
    assert details["duplicate_carry_held"] == "carry_held_compilation"
    assert details["duplicate_carry_held_reasons"] == ["various_artists"]


def test_a_promo_series_is_held_and_a_held_carry_is_not_the_kept_copys_album(
    library: tuple[AutomationService, Path],  # noqa: F811
) -> None:
    service, music = library
    promo = "Promo Only: Mainstream Radio, September 2001"
    kept, _removed = _pair(
        service, music, album=promo, album_artist="Enrique Iglesias", kept_album="Escape"
    )

    # Without the carry the copies are on two albums: the default album scope keeps both, and
    # since 0.8.0 the audit says so with its own status (duplicates_audit_album_scope).
    (group,) = [
        item
        for item in service.audit_duplicate_copies(statuses=["kept_by_album_scope"])["items"]
        if item["kept_path"] == str(kept)
    ]
    assert group["carry"]["held_reason"] == "compilation_series"
    assert group["carry"]["held_series"] == "Promo Only"
    assert group["album_relation"] == "different_albums"
    assert group["not_removable"] == ["different_albums"]
    assert group["remove_paths"] == [] and group["album_scope_paths"] == [str(_removed)]
    service.update_settings({"duplicate_copies_album_scope": "any_album"})
    assert _group(service, kept)["removable"] is True


def test_the_setting_off_carries_as_before(
    library: tuple[AutomationService, Path],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, music = library
    service.update_settings({"duplicate_copies_carry_skip_compilations": False})
    kept, removed = _pair(service, music, album="Movie Romance", album_artist="Various Artists")

    group = _group(service, kept)
    assert "held" not in group["carry"] and group["carry"]["enabled"] is True
    _network(monkeypatch)
    plan = service.preview_duplicate_copies_removal(paths=[kept, removed])
    assert plan["carry_count"] == 1 and plan["carries_held_compilation_count"] == 0
    assert plan["settings"]["carry_skip_compilations"] is False
    result = service.execute_duplicate_copies_removal(
        paths=[kept, removed], confirmation_id=str(plan["confirmation_id"])
    )
    assert result["metadata_carry"]["file_count"] == 1
    assert inspect_media(kept).metadata.album_artist == "Various Artists"


def test_a_kept_compilation_copy_still_gets_a_reviewers_explicit_approval(
    library: tuple[AutomationService, Path],  # noqa: F811
) -> None:
    service, music = library
    kept, _removed = _pair(
        service,
        music,
        album="Movie Romance",
        album_artist="Various Artists",
        kept_album_artist="Various Artists",
    )

    carry = _group(service, kept)["carry"]
    assert "held" not in carry
    exception = carry["compilation_exception"]
    assert exception["because"] == "kept_copy_compilation_reviewer_approved"
    assert exception["explicit_approval"] is True
    assert exception["kept_copy_compilation"] == ["various_artists"]


def test_a_full_auto_verification_is_no_explicit_approval(
    library: tuple[AutomationService, Path],  # noqa: F811
) -> None:
    service, music = library
    kept, _removed = _pair(
        service,
        music,
        album="Movie Romance",
        album_artist="Various Artists",
        kept_album_artist="Various Artists",
        origin="full_auto",
    )

    carry = _group(service, kept)["carry"]
    assert carry["held"] == "carry_held_compilation"
    assert carry["held_detail"]["explicit_approval"] is False
    assert carry["held_detail"]["kept_copy_compilation"] == ["various_artists"]


def test_an_original_album_is_carried(
    library: tuple[AutomationService, Path],  # noqa: F811
) -> None:
    service, music = library
    kept, _removed = _pair(service, music, album="Bookends", album_artist=ARTIST)

    carry = _group(service, kept)["carry"]
    assert "held" not in carry and "compilation_exception" not in carry
    assert carry["enabled"] is True


def test_a_reviewed_write_of_a_musicbrainz_compilation_release_is_held(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Review write whose approved MusicBrainz release is a compilation (its stored
    secondary type): the carry is held as compilation_release, with no network call."""

    original_writer = uat_seed._SYNTHETIC_WRITERS["mp3"]

    def write(path: Path) -> None:
        original_writer(path)
        tags = ID3(path)
        path.unlink()
        tags.save(path, v2_version=3)
        with path.open("ab") as stream:
            stream.write(mpeg_frames(layer=3, frames=400, kbps=128))

    monkeypatch.setitem(uat_seed._SYNTHETIC_WRITERS, "mp3", write)
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-carry")
    service = AutomationService.open(seeded.app_paths)
    try:
        filed = seeded.media_directory / "Main Library" / seeded.source_path.name
        filed.parent.mkdir()
        shutil.copy2(seeded.source_path, filed)
        service.update_settings(
            {
                "backup_strategy": "full_file",
                "duplicate_copies_album_scope": "any_album",
                "duplicate_copies_location_priority": [
                    str(seeded.media_directory / "Main Library"),
                    "*",
                ],
            }
        )
        service.approve(seeded.source_path, seeded.candidate_id)
        preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
        written = service.execute_review_apply(
            seeded.source_path,
            seeded.candidate_id,
            confirmation_id=str(preview["confirmation_id"]),
            source_removal_confirmation_id=preview.get("source_removal_confirmation_id"),
        )
        reviewed = Path(str(written.get("target_path") or seeded.source_path))
        service.scan(selected_files=[filed, reviewed])
        (group,) = _copies(_audit(service))
        assert group["carry"]["kind"] == "written" and "held" not in group["carry"]

        # The approved release is a compilation in the stored MusicBrainz result.
        with service.session_factory.begin() as session:
            candidate = session.get(IdentificationCandidateModel, seeded.candidate_id)
            assert candidate is not None and candidate.provider_release_id
            results = session.scalars(
                select(ProviderResultModel).where(
                    ProviderResultModel.identification_run_id == candidate.identification_run_id,
                    ProviderResultModel.result_kind == "recording",
                )
            ).all()
            assert results
            for row in results:
                payload = json.loads(row.payload)
                for release in payload.get("releases") or []:
                    if release.get("release_id") == candidate.provider_release_id:
                        release["secondary_types"] = ["Compilation"]
                row.payload = json.dumps(payload)

        (group,) = _copies(_audit(service))
        carry = group["carry"]
        assert carry["held"] == "carry_held_compilation"
        assert "compilation_release" in carry["held_reasons"]
        assert "Compilation" in carry["held_detail"]["release_types"]
        assert carry["held_detail"]["explicit_approval"] is True
        assert group["removable"] is True
    finally:
        service.close()


def test_the_compilation_rules() -> None:
    assert is_various_artists("Various Artists") and is_various_artists(" VA ")
    assert is_various_artists("various") and not is_various_artists("Various Positions")
    assert compilation_series("Promo Only: Mainstream Radio, September 2001") == (
        "promo_only",
        "Promo Only",
    )
    assert compilation_series("Now That\N{RIGHT SINGLE QUOTATION MARK}s What I Call Music! 5")
    assert compilation_series("Billboard Top Rock'n'Roll Hits: 1957") is not None
    assert compilation_series("Hits of the 80's") is not None
    assert compilation_series("Big Hits of 1966") is not None
    for album in ("Greatest Hits", "Bookends", "Movie Romance", "The Graduate", "Hits"):
        assert compilation_series(album) is None, album
    assert compilation_reasons(album="Bookends", album_artist=ARTIST) == ()
    assert compilation_reasons(
        album="Now That's What I Call Music! 12",
        album_artist="Various Artists",
        release_types=["Album", "Compilation"],
    ) == ("various_artists", "compilation_release", "compilation_series")
    assert compilation_reasons(album="x", album_artist="y", release_types=["dj-mix"]) == (
        "compilation_release",
    )
    assert len(COMPILATION_SERIES) <= 12  # a small documented list


def test_the_interfaces_document_the_hold(
    library: tuple[AutomationService, Path],  # noqa: F811
) -> None:
    from beatneat.automation import api, mcp_server

    service, _music = library
    assert service.get_settings()["duplicate_copies_carry_skip_compilations"] is True
    catalog = {item["name"]: item for item in service.capabilities()["operations"]}
    for name in ("library.duplicates.remove.preview", "library.duplicates.remove.execute"):
        assert "carry_held_compilation" in catalog[name]["summary"], name
    for module in (api, mcp_server):
        source = Path(module.__file__).read_text(encoding="utf-8")
        assert "carries_held_compilation_count" in source, module.__name__
