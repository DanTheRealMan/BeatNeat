"""0.7.97 part A: a tranche ``frames_only`` row changes only the (cl) frames, and its
write is undoable by its metadata operation id.

Example (a pilot of 32 ``frames_only`` rows from
``library.stale_frames.rewrite.preview``): two files changed their album artist on write (The
Go-Go's -> Go-Go's, the Library's majority spelling of "Beauty and the Beat"; The Velvet
Underground -> The Velvet Underground & Nico) with only an attention note, and ``review.undo`` of
the Go-Go's write was refused ("The latest committed backup is no longer safely undoable": under
``backup_strategy = database_history`` the write released its backup). Synthetic seed only.
"""

from __future__ import annotations

import hashlib
import shutil
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pytest
from mutagen.id3 import ID3, TALB, TCMP, TDOR, TDRC, TIT2, TPE1, TPE2, TSO2, TXXX

from beatneat.application import uat_seed
from beatneat.application.fingerprint_service import FingerprintService
from beatneat.application.identification_service import IdentificationService
from beatneat.application.uat_seed import UatSeedResult, seed_synthetic_uat
from beatneat.audio.album_frames import read_album_frames, stale_kinds
from beatneat.audio.fingerprint import FingerprintAvailability, FingerprintResult
from beatneat.audio.media import inspect_media
from beatneat.automation.service import AutomationService

GO_GOS = f"The Go{chr(0x2010)}Go{chr(0x2019)}s"
LIBRARY_GO_GOS = f"Go{chr(0x2010)}Go{chr(0x2019)}s"


class _Fingerprints:
    @staticmethod
    def availability() -> FingerprintAvailability:
        return FingerprintAvailability(True, "test-adapter", "Test adapter")

    def fingerprint(self, path: Path) -> FingerprintResult:
        del path
        return FingerprintResult(uat_seed._FINGERPRINT, 3.0)


def tagged_copy(
    service: AutomationService,
    seeded: UatSeedResult,
    folder: str,
    *,
    title: str,
    artist: str,
    album: str,
    album_artist: str | None,
    date: str = "1981",
    stale: bool = True,
    identify: bool = True,
) -> Path:
    """A copy of the seed file with these tags; ``stale`` adds a compilation rip's (cl) frames
    (an original date of another year, TCMP, a Various Artists album-artist sort)."""

    copy = seeded.media_directory / folder / f"{title}.mp3"
    copy.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(seeded.source_path, copy)
    tags = ID3(copy)
    tags.setall("TIT2", [cast(Any, TIT2)(encoding=3, text=[title])])
    tags.setall("TPE1", [cast(Any, TPE1)(encoding=3, text=[artist])])
    tags.setall("TALB", [cast(Any, TALB)(encoding=3, text=[album])])
    tags.setall("TDRC", [cast(Any, TDRC)(encoding=3, text=[date])])
    tags.delall("TPE2")
    if album_artist is not None:
        tags.setall("TPE2", [cast(Any, TPE2)(encoding=3, text=[album_artist])])
    if stale:
        tags.add(cast(Any, TDOR)(encoding=1, text=["1990-03"]))
        tags.add(cast(Any, TXXX)(encoding=1, desc="originalyear", text=["1990"]))
        tags.add(cast(Any, TCMP)(encoding=1, text=["1"]))
        tags.add(cast(Any, TSO2)(encoding=1, text=["Various Artists"]))
    tags.save(copy, v2_version=3)
    service.scan(selected_files=[copy])
    if identify:
        # An unrelated research title requires an individual decision before a tranche.
        class MatchingRecording(uat_seed._SyntheticMusicBrainz):
            def recording(self, *args: Any, **kwargs: Any) -> Any:
                return replace(super().recording(*args, **kwargs), title=title)

        FingerprintService(service.session_factory, _Fingerprints()).fingerprint_file(copy)
        IdentificationService(
            session_factory=service.session_factory,
            acoustid=uat_seed._SyntheticAcoustId(),
            musicbrainz=MatchingRecording(),
            now=lambda: datetime.now(UTC),
        ).identify(copy)
    return copy


def _library_peers(
    service: AutomationService, seeded: UatSeedResult, *, album: str, album_artist: str, n: int
) -> None:
    for index in range(n):
        tagged_copy(
            service,
            seeded,
            f"Peers {album} {index}",
            title=f"Peer Track {index}",
            artist=album_artist,
            album=album,
            album_artist=album_artist,
            stale=False,
            identify=False,
        )


def _run_tranche(service: AutomationService, paths: list[Path]) -> dict[str, Any]:
    items = [{"path": str(path), "decision": "frames_only"} for path in paths]
    preview = service.preview_tranche(items, name="frames")
    assert preview["problems"] == [], preview["problems"]
    return service.execute_tranche(
        items, confirmation_id=preview["confirmation_id"], name=preview["name"]
    )


def _open(tmp_path: Path, name: str, monkeypatch: pytest.MonkeyPatch) -> tuple[Any, Any]:
    from tests.unit.automation.test_v0782_full_auto_plan import enable

    seeded = seed_synthetic_uat(tmp_path / f"mp3-cleaner-uat-{name}")
    service = AutomationService.open(seeded.app_paths)
    enable(service, seeded, monkeypatch)
    service.update_settings({"tranche_pilot_size": 1, "backup_strategy": "database_history"})
    return seeded, service


def test_a_reviewers_album_artist_is_written_as_given_and_the_write_is_undoable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The example's shape: the file's own values (album artist "The Go-Go's") approved by a
    frames_only row while nine Library copies of "Beauty and the Beat" spell the act "Go-Go's".
    Under the defaults the album artist stays, only the frames change, the backup is kept and
    review.undo of the item's metadata operation id restores the exact bytes."""

    seeded, service = _open(tmp_path, "gogos-as-given", monkeypatch)
    try:
        _library_peers(
            service, seeded, album="Beauty and the Beat", album_artist=LIBRARY_GO_GOS, n=3
        )
        path = tagged_copy(
            service,
            seeded,
            "Alterno-Daze",
            title="Our Lips Are Sealed",
            artist=GO_GOS,
            album="Beauty and the Beat",
            album_artist=GO_GOS,
        )
        before = hashlib.sha256(path.read_bytes()).hexdigest()
        result = _run_tranche(service, [path])
        after = inspect_media(path).to_record()
        frames = read_album_frames(path) or {}
        (item,) = result["items"]
        full_auto = item["detail"]["full_auto"]
        undone = service.invoke("review.undo", {"operation_id": full_auto["metadata_operation_id"]})
        restored = hashlib.sha256(path.read_bytes()).hexdigest()
    finally:
        service.close()

    assert item["state"] == "written", item
    assert after["album_artist"] == GO_GOS
    assert after["artist"] == GO_GOS
    assert stale_kinds(frames, date=str(after["date"]), album_artist=GO_GOS) == {}
    assert full_auto["backup_retained"] is True
    assert full_auto["undo"] == {
        "operation": "review.undo",
        "arguments": {"operation_id": full_auto["metadata_operation_id"]},
    }
    assert result["receipt"]["undo"]["operation_ids"] == [full_auto["metadata_operation_id"]]
    assert not any(
        cause.get("code") == "reviewer_values_not_written"
        for cause in full_auto.get("attention") or []
    )
    assert undone["operation_id"]
    assert restored == before


def test_a_frames_only_row_whose_write_would_change_a_value_is_skipped_with_that_value(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With the 0.7.96 convergence (the reviewer's value converged to the Library majority) the
    frames_only row is not written: the tranche skips it with the value Apply would write, as
    library.stale_frames.rewrite.execute does (other_change), and the file is untouched."""

    seeded, service = _open(tmp_path, "gogos-guard", monkeypatch)
    try:
        service.update_settings(
            {
                "manual_value_convergence": "record_substitution",
                "album_artist_convergence_spelling": "library_majority",
            }
        )
        _library_peers(
            service, seeded, album="Beauty and the Beat", album_artist=LIBRARY_GO_GOS, n=3
        )
        path = tagged_copy(
            service,
            seeded,
            "Alterno-Daze",
            title="Our Lips Are Sealed",
            artist=GO_GOS,
            album="Beauty and the Beat",
            album_artist=GO_GOS,
        )
        before = hashlib.sha256(path.read_bytes()).hexdigest()
        result = _run_tranche(service, [path])
        unchanged = hashlib.sha256(path.read_bytes()).hexdigest()
    finally:
        service.close()

    (item,) = result["items"]
    assert item["state"] == "not_written", item
    assert item["outcome"] == "frames_only_other_change"
    change = item["detail"]["other_change"]
    assert change["field"] == "album_artist"
    assert change["current"] == GO_GOS
    assert change["written"] == LIBRARY_GO_GOS
    assert "credit_spelling" in change["rule"] or "album_spelling" in change["rule"]
    assert LIBRARY_GO_GOS in change["reason"]
    assert result["receipt"]["frames_only_skipped"] == 1
    (entry,) = result["receipt"]["attention"]
    assert "frames_only_other_change" in entry["reasons"]
    assert result["receipt"]["pilot"]["gate"]["result"] == "passed"
    assert entry["other_change"]["written"] == LIBRARY_GO_GOS
    assert unchanged == before


def test_another_acts_album_title_is_no_convergence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The Velvet Underground's file on "The Velvet Underground & Nico", whose other copies
    credit the joint act: a related name alone is not one act, so the album artist stays even
    for a candidate-style convergence (record_substitution); the row is written."""

    seeded, service = _open(tmp_path, "velvet", monkeypatch)
    try:
        service.update_settings({"manual_value_convergence": "record_substitution"})
        _library_peers(
            service,
            seeded,
            album="The Velvet Underground & Nico",
            album_artist="The Velvet Underground & Nico",
            n=3,
        )
        path = tagged_copy(
            service,
            seeded,
            "Origin of the Species",
            title=f"I{chr(0x2019)}m Waiting for the Man",
            artist="The Velvet Underground",
            album="The Velvet Underground & Nico",
            album_artist="The Velvet Underground",
            date="1967",
        )
        result = _run_tranche(service, [path])
        after = inspect_media(path).to_record()
    finally:
        service.close()

    (item,) = result["items"]
    assert item["state"] == "written", item
    assert after["album_artist"] == "The Velvet Underground"
