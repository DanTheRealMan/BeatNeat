"""Local Kodi cover checks reuse the scan, while previews bind the entire source file."""

from __future__ import annotations

import os
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from shutil import copyfile

import pytest
from tests.unit.application.test_album_cover_plan import _IMAGE, saved_album
from tests.unit.automation.test_v0861_repair_on_apply import _candidate, _rewrite

from beatneat.application.album_cover_plan import check_album_cover, plan_album_cover
from beatneat.application.folder_art import FolderArtAuditService
from beatneat.application.reviewed_cover_store import reviewed_cover_store_for
from beatneat.application.saved_covers import save_approved_cover
from beatneat.audio.synthetic_media import mpeg_frames
from beatneat.automation.runs import RUN_SPECS
from beatneat.providers.artwork import validate_artwork_bytes

_PREFIX = "media_servers.kodi.album_covers."


def test_check_uses_scan_but_confirmed_preview_still_binds_every_audio_byte(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, track, device, _ = saved_album(tmp_path)
    with closing(service):
        _rewrite(service, track, track.read_bytes() + mpeg_frames(layer=3, frames=20_000))
        original = track.stat()
        assert original.st_size >= 8_000_000
        # Measure only the synthetic track, excluding the saved JPEG and database.
        reads: list[int] = []
        fdopen = os.fdopen

        def measure(fd, *args, **kwargs):
            stream = fdopen(fd, *args, **kwargs)
            if os.path.samestat(original, os.fstat(fd)):
                read = stream.read

                def counted(*args, **kwargs):
                    data = read(*args, **kwargs)
                    reads.append(len(data))
                    return data

                stream.read = counted
            return stream

        monkeypatch.setattr(os, "fdopen", measure)
        (row,) = service.invoke(_PREFIX + "check", {"device": device})["items"]
        assert row["state"] == "new" and "confirmation_id" not in row
        assert sum(reads) == 0
        preview = service.invoke(_PREFIX + "preview", {"device": device, "path": str(track)})
        assert sum(reads) >= original.st_size > 0
        # Keeping both the byte count and the timestamp cannot fool the confirmation.
        with track.open("r+b") as stream:
            stream.seek(-1, os.SEEK_END)
            last = stream.read(1)
            stream.seek(-1, os.SEEK_END)
            stream.write(bytes([last[0] ^ 1]))
        os.utime(track, ns=(original.st_atime_ns, original.st_mtime_ns))
        assert track.stat().st_mtime_ns == original.st_mtime_ns
        with pytest.raises(ValueError):
            service.invoke(_PREFIX + "execute", {"confirmation_id": preview["confirmation_id"]})
        assert not Path(row["target"]).exists()


def test_check_cannot_supply_a_preview_identity(tmp_path: Path) -> None:
    service, track, device, _ = saved_album(tmp_path)
    with closing(service):
        store = reviewed_cover_store_for(service.paths.data_dir)
        args = service.session_factory, service._settings(), store, device, track
        checked, _ = check_album_cover(*args)
        assert not hasattr(checked, "serialize")
        planned, _ = plan_album_cover(*args)
        with pytest.raises(ValueError, match="exact source"):
            replace(planned, owner=checked.owner)


@pytest.mark.parametrize("change", ["size", "time"])
def test_stale_scan_requires_a_rescan_without_reading_audio(
    tmp_path: Path, change: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, track, device, _ = saved_album(tmp_path)
    with closing(service):
        before = track.stat()
        if change == "size":
            with track.open("ab") as stream:
                stream.write(b"changed")
        delta = 2_000_000_000 if change == "time" else 0
        os.utime(track, ns=(before.st_atime_ns, before.st_mtime_ns + delta))
        monkeypatch.setattr(
            FolderArtAuditService,
            "_file_tags",
            lambda *_: pytest.fail("A stale scan cannot be replaced with a fresh song read."),
        )
        (row,) = service.invoke(_PREFIX + "check", {"device": device})["items"]
        assert row["state"] == "held" and "scan" in row["reason"].lower()
        assert "confirmation_id" not in row
        with pytest.raises(ValueError):
            service.invoke(_PREFIX + "preview", {"device": device, "path": str(track)})


def test_run_stops_after_the_first_mapped_folder_and_reports_partial_counts(tmp_path: Path) -> None:
    service, track, device, data = saved_album(tmp_path)
    with closing(service):
        other = track.parent / "Other" / track.name
        other.parent.mkdir()
        copyfile(track, other)
        service.scan(selected_files=[other])
        candidate = _candidate(service, other, "Other song")
        payload = validate_artwork_bytes(url=_IMAGE.image_url, content_type="image/jpeg", data=data)
        with service.session_factory.begin() as session:
            save_approved_cover(
                session, path=other, candidate_id=candidate, image=_IMAGE, payload=payload
            )
        counts: list[tuple[int, int]] = []

        class Controls:
            def hooks(self, kind):
                assert kind == "items"
                return {
                    "progress": lambda done, total, text: counts.append((done, total)),
                    "is_cancelled": lambda: (1, 2) in counts,
                }

        operation = _PREFIX + "check"
        result = service.invoke(operation, {"device": device}, controls=Controls())
        assert counts[-2:] == [(0, 2), (1, 2)]
        assert result["cancelled"] and result["count"] == len(result["items"]) == 1
        assert result["total"] == 2 and not service.history()["album_cover_file_transactions"]
        assert RUN_SPECS[operation].stop == "between_items"
        complete = service.invoke(operation, {"device": device})
        assert not complete["cancelled"] and complete["count"] == complete["total"] == 2


def test_cancel_while_finding_choices_never_checks_an_album(tmp_path: Path) -> None:
    service, _, device, _ = saved_album(tmp_path)
    with closing(service):
        result = service.check_kodi_album_covers(device, is_cancelled=lambda: True)
        assert result["cancelled"] and not result["items"]
        assert not service.history()["album_cover_file_transactions"]
