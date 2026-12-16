"""0.7.37: a Full Auto-approved written twin is followed only when its values pass today's checks.

Example (v0.7.36): an earlier Full Auto wrote the barcode "884501289993" as the
album of Run With Bulls "Jealousy"; v0.7.36 would have written it to the byte-identical copy as
well, because the research-policy stamp only names the album and credit policies. Synthetic UAT
fixtures and the real transaction services only; no provider is contacted.
"""

from __future__ import annotations

import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import update

from beatneat.application import uat_seed
from beatneat.application.fingerprint_service import FingerprintService
from beatneat.application.identification_service import IdentificationService
from beatneat.application.proposal_quality import doubtful_written_value
from beatneat.application.release_policy import title_is_number_code
from beatneat.application.uat_seed import UatSeedResult, seed_synthetic_uat
from beatneat.application.written_twin import WrittenTwinValues, written_value_doubts
from beatneat.audio.fingerprint import FingerprintAvailability, FingerprintResult
from beatneat.audio.id3_reader import inspect_mp3
from beatneat.automation.service import AutomationService
from beatneat.db.models import IdentificationCandidateModel
from beatneat.domain.identification import WRITTEN_TWIN_PROVIDER

_BARCODE = "884501289993"


class _Fingerprints:
    @staticmethod
    def availability() -> FingerprintAvailability:
        return FingerprintAvailability(True, "test-adapter", "Test adapter")

    def fingerprint(self, path: Path) -> FingerprintResult:
        del path
        return FingerprintResult(uat_seed._FINGERPRINT, 3.0)


def _seed(tmp_path: Path, name: str) -> tuple[UatSeedResult, AutomationService]:
    seeded = seed_synthetic_uat(tmp_path / f"mp3-cleaner-uat-{name}")
    return seeded, AutomationService.open(seeded.app_paths)


def _copy(service: AutomationService, seeded: UatSeedResult) -> Path:
    copy = seeded.media_directory / "copy" / "Synthetic Source.mp3"
    copy.parent.mkdir()
    shutil.copyfile(seeded.source_path, copy)
    service.scan(selected_files=[copy])
    FingerprintService(service.session_factory, _Fingerprints()).fingerprint_file(copy)
    return copy


def _research(service: AutomationService, path: Path) -> None:
    IdentificationService(
        session_factory=service.session_factory,
        acoustid=uat_seed._SyntheticAcoustId(),
        musicbrainz=uat_seed._SyntheticMusicBrainz(),
        now=lambda: datetime.now(UTC),
    ).identify(path)


def _write_twin(
    service: AutomationService,
    seeded: UatSeedResult,
    *,
    album: str | None = None,
    decision_origin: str = "manual",
) -> None:
    """Approve the seed's research proposal (its album replaced first) and write it."""

    if album is not None:
        with service.session_factory.begin() as session:
            session.execute(
                update(IdentificationCandidateModel)
                .where(IdentificationCandidateModel.id == seeded.candidate_id)
                .values(album=album)
            )
    service.approve(seeded.source_path, seeded.candidate_id, decision_origin=decision_origin)  # type: ignore[arg-type]
    preview = service.preview_review_apply(seeded.source_path, seeded.candidate_id)
    service.execute_review_apply(
        seeded.source_path,
        seeded.candidate_id,
        confirmation_id=str(preview["confirmation_id"]),
        source_removal_confirmation_id=preview.get("source_removal_confirmation_id"),
    )


def _full_auto(
    service: AutomationService, seeded: UatSeedResult, path: Path, monkeypatch: pytest.MonkeyPatch
) -> dict[str, Any]:
    service.update_settings(
        {
            "full_auto_processing_enabled": True,
            "online_lookup_enabled": True,
            "embed_artwork": True,
            "backup_directory": str(seeded.backup_directory),
        }
    )
    monkeypatch.setattr(service, "process_library", lambda _paths, **_kwargs: {})
    monkeypatch.setattr(
        service,
        "discover_artwork",
        lambda *_a, **_k: {"recommended_candidate": None, "candidates": []},
    )
    monkeypatch.setattr(service, "_automatic_plex_repair_first", lambda *_a, **_k: None)
    monkeypatch.setattr(service, "_automatic_plex_after_apply", lambda *_a, **_k: None)
    preview = service.preview_full_auto([path])
    result = service.execute_full_auto([path], confirmation_id=str(preview["confirmation_id"]))
    assert result["failed_count"] == 0, result["items"]
    return dict(result["items"][0])


def test_full_auto_holds_a_copy_whose_full_auto_twin_wrote_a_barcode_album(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seed(tmp_path, "twin-barcode")
    try:
        copy = _copy(service, seeded)
        _write_twin(service, seeded, album=_BARCODE, decision_origin="full_auto")
        _research(service, copy)
        lookup = service.invoke("library.written_twins.lookup", {"paths": [str(copy)]})
        original = copy.read_bytes()

        item = _full_auto(service, seeded, copy, monkeypatch)
        review = {row["path"]: row for row in service.list_review()["items"]}[str(copy)]
    finally:
        service.close()

    assert item["outcome"] == "manual_release_review"
    assert item["requires_attention"] is True
    assert item["recovery_classification"] == {
        "reason": "written_twin_values_doubtful",
        "written_twin_path": str(seeded.source_path),
        "doubtful_values": [
            {
                "field": "album",
                "value": _BARCODE,
                "why": "is a barcode-like catalog identifier (a GTIN with a valid check digit)",
            }
        ],
    }
    assert any(
        f'album "{_BARCODE}" is a barcode-like catalog identifier' in warning
        and "stays in Review" in warning
        for warning in item["warnings"]
    )
    assert copy.read_bytes() == original  # nothing written
    # The copy keeps the written-twin proposal for a reviewer.
    assert review["provider"] == WRITTEN_TWIN_PROVIDER
    assert review["proposed_album"] == _BARCODE
    [entry] = lookup["items"]
    assert entry["held_for_value_doubts"] is True
    assert [doubt["field"] for doubt in entry["value_doubts"]] == ["album"]


def test_full_auto_follows_a_full_auto_twin_with_sound_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seed(tmp_path, "twin-sound")
    try:
        copy = _copy(service, seeded)
        _write_twin(service, seeded, decision_origin="full_auto")
        _research(service, copy)
        lookup = service.invoke("library.written_twins.lookup", {"paths": [str(copy)]})

        item = _full_auto(service, seeded, copy, monkeypatch)
    finally:
        service.close()

    assert item["outcome"] == "applied", item
    assert item["written_twin"]["decision_origin"] == "full_auto"
    tags = inspect_mp3(Path(item.get("target_path") or copy)).metadata
    assert tags.album == "Synthetic Verified Album"
    [entry] = lookup["items"]
    assert entry["value_doubts"] == []
    assert entry["held_for_value_doubts"] is False


def test_a_reviewers_twin_with_an_odd_looking_value_is_still_followed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seed(tmp_path, "twin-reviewer-odd")
    try:
        copy = _copy(service, seeded)
        # A reviewer approved and wrote the number as the album: their answer stands.
        _write_twin(service, seeded, album="8 84501 28999 3")
        _research(service, copy)
        lookup = service.invoke("library.written_twins.lookup", {"paths": [str(copy)]})

        item = _full_auto(service, seeded, copy, monkeypatch)
    finally:
        service.close()

    [entry] = lookup["items"]
    assert [doubt["field"] for doubt in entry["value_doubts"]] == ["album"]
    assert entry["held_for_value_doubts"] is False
    assert item["outcome"] == "applied", item
    assert item["written_twin"]["decision_origin"] == "manual"
    tags = inspect_mp3(Path(item.get("target_path") or copy)).metadata
    assert tags.album == "8 84501 28999 3"


@pytest.mark.parametrize(
    ("field", "value", "why"),
    [
        ("album", _BARCODE, "barcode-like catalog identifier"),
        ("album", "8 84501 28999 3", "only a number code"),
        ("album", "5099-9024-1652", "only a number code"),
        ("title", "0884501289993", "barcode-like catalog identifier"),
        ("album", "Unknown Album", "placeholder, not an album"),
        ("album", "[Unknown Album]", "placeholder, not an album"),
        ("artist", "Unknown Artist", "placeholder, not an act"),
        ("artist", "Various Artists", "placeholder, not an act"),
        ("title", "Track 05", "placeholder, not a song title"),
        ("album", r"M:\Music\Run With Bulls", "file path or file name"),
        ("album", "Run With Bulls - Jealousy.mp3", "file path or file name"),
    ],
)
def test_doubtful_values(field: Any, value: str, why: str) -> None:
    reason = doubtful_written_value(field, value)
    assert reason is not None and why in reason


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("album", "90125"),  # Yes
        ("album", "3"),
        ("album", "1999"),
        ("album", "20100304"),  # an eight-digit date
        ("title", "1985"),  # Bowling for Soup
        ("title", "1-800-273-8255"),  # Logic
        ("artist", "311"),
        ("artist", "707"),
        ("artist", "AC/DC"),
        ("album", "Either/Or"),
        ("album_artist", "Various Artists"),  # a compilation's album artist
        ("title", "Music"),
        ("album", "The Singles"),
        ("album", None),
    ],
)
def test_real_values_are_not_doubted(field: Any, value: str | None) -> None:
    assert doubtful_written_value(field, value) is None


def test_a_value_that_is_the_files_composite_name_is_doubted() -> None:
    # Forward slashes: the same Windows path, and one this host splits into its folders too.
    copy = Path("M:/Music/Main Library/My Music/_Rock & Roll/Run With Bulls - Jealousy.mp3")
    twin = Path("M:/Music/Shared Archive/_Rock & Roll/Run With Bulls - Jealousy-Copy(1).mp3")
    values = WrittenTwinValues(
        title="Jealousy",
        artist="Run With Bulls",
        album="Run With Bulls - Jealousy",
        album_artist=None,
        date=None,
        genre=None,
        composer=None,
        producer=None,
        publisher=None,
        track_number=None,
        track_total=None,
        disc_number=None,
        disc_total=None,
    )
    doubts = written_value_doubts(values, paths=(copy, twin))
    assert [(doubt.field, doubt.why) for doubt in doubts] == [
        ("album", 'is the file name "Run With Bulls - Jealousy.mp3"'),
    ]
    assert doubtful_written_value("title", "Run With Bulls - Jealousy", paths=(copy,)) == (
        'is the file name "Run With Bulls - Jealousy.mp3"'
    )
    assert doubts[0].sentence == (
        'album "Run With Bulls - Jealousy" is the file name "Run With Bulls - Jealousy.mp3"'
    )
    # A title track and a file named after its act alone are no file-name values.
    assert (
        doubtful_written_value(
            "album",
            "Aqualung",
            title="Aqualung",
            paths=(Path("M:/Music/Jethro Tull/Aqualung/Aqualung.mp3"),),
        )
        is None
    )
    assert (
        doubtful_written_value(
            "artist",
            "Aerosmith",
            title="Dream On",
            paths=(Path("M:/Music/DJkidMusic/aerosmith.mp3"),),
        )
        is None
    )
    assert (
        doubtful_written_value(
            "album",
            "05. Aqualung",
            title="Aqualung",
            paths=(Path("M:/Music/Jethro Tull/05. Aqualung.mp3"),),
        )
        == 'is the file name "05. Aqualung.mp3"'
    )


def test_number_codes() -> None:
    assert title_is_number_code(_BARCODE)
    assert title_is_number_code("8 84501 28999 3")
    assert title_is_number_code("12345678")
    assert not title_is_number_code("19991231")  # a date
    assert not title_is_number_code("1234567")
    assert not title_is_number_code("1-800-273-8255", minimum_digits=12)
    assert not title_is_number_code("5099 99")
    assert not title_is_number_code("CDP 7 46208 2")
    assert not title_is_number_code(None)
