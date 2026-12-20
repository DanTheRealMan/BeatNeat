"""v0.7.19: ``plex.misfiled.list`` finds verified real-artist tracks Plex files under VA.

Example: 69 untouched tracks whose current tags research had confirmed, with a real Album
Artist tag and no compilation flag, were listed by Plex under "Various Artists" (grouped into
unrelated VA albums such as "Away From the Sun"). A Plex-only ``plex.sync`` refiled 66 of them.
Tracks tagged "Various Artists" or flagged as compilations stay under VA by design (the "Four
Aces" rule: synchronizing a kept compilation would create a one-track album).
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from mutagen.id3 import ID3, TCMP, TPE2, TXXX
from sqlalchemy import select

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.media import read_media_compilation_flag
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import normalize_path
from beatneat.db.review_repository import (
    PROVIDER_MATCHES_CURRENT_TAGS_REASON,
    IdentificationReviewRepository,
)

_FRAME = bytes.fromhex("fffb9000") + bytes(413)


def _mp3(path: Path, *, album_artist: str, compilation: str | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_FRAME * 4)
    tags = ID3()
    tags.add(TPE2(encoding=3, text=[album_artist]))
    if compilation == "tcmp":
        tags.add(TCMP(encoding=3, text=["1"]))
    elif compilation == "txxx":
        tags.add(TXXX(encoding=3, desc="COMPILATION", text=["1"]))
    tags.save(path)
    return path


def _record(path: Path, **changes: object) -> SimpleNamespace:
    values: dict[str, object] = {
        "path": path,
        "status": "ok",
        "metadata_state": "read",
        "identification_state": "identified",
        "review_state": "not_ready",
        "unresolved_reason": PROVIDER_MATCHES_CURRENT_TAGS_REASON,
        "title": path.stem,
        "artist": "Theory of a Deadman",
        "album_artist": "Theory of a Deadman",
        "album": "Gasoline",
    }
    values.update(changes)
    return SimpleNamespace(**values)


def _plex_row(path: Path, status: str, plex_album_artist: str | None) -> dict[str, Any]:
    differences: dict[str, Any] = {}
    if plex_album_artist is not None:
        differences["album_artist"] = ["Theory of a Deadman", plex_album_artist]
        differences["album"] = ["Gasoline", "Away From the Sun"]
    return {
        "source_path": str(path),
        "status": status,
        "rating_key": None if status == "not_in_plex" else f"rk-{path.stem}",
        "artist_rating_key": None if status == "not_in_plex" else "21",
        "differences": differences,
    }


def test_only_verified_real_artist_tracks_that_plex_files_under_va_are_listed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    music = tmp_path / "music"
    listed = _mp3(music / "listed.mp3", album_artist="Theory of a Deadman")
    va_tagged = _mp3(music / "va-tagged.mp3", album_artist="Various Artists")
    tcmp = _mp3(music / "tcmp.mp3", album_artist="Theory of a Deadman", compilation="tcmp")
    txxx = _mp3(music / "txxx.mp3", album_artist="Theory of a Deadman", compilation="txxx")
    unverified = _mp3(music / "unverified.mp3", album_artist="Theory of a Deadman")
    no_album_artist = _mp3(music / "no-album-artist.mp3", album_artist="")
    correct = _mp3(music / "correct.mp3", album_artist="Theory of a Deadman")
    elsewhere = _mp3(music / "elsewhere.mp3", album_artist="Theory of a Deadman")
    missing = _mp3(music / "missing.mp3", album_artist="Theory of a Deadman")
    original = _mp3(music / "soundtrack-original.mp3", album_artist="Theory of a Deadman")
    records = [
        _record(listed),
        _record(va_tagged, album_artist="Various Artists"),
        _record(tcmp),
        _record(txxx),
        _record(unverified, unresolved_reason="Needs review."),
        _record(no_album_artist, album_artist=None),
        _record(correct),
        _record(elsewhere),
        _record(missing),
        _record(original),
    ]
    plex_rows = {
        listed: ("different", "Various Artists"),
        tcmp: ("different", "Various Artists"),
        txxx: ("different", "Various Artists"),
        correct: ("synchronized", None),
        elsewhere: ("different", "Frou Frou"),
        missing: ("not_in_plex", None),
    }
    compared: list[list[Path]] = []
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        monkeypatch.setattr(service, "_inventory_records", lambda *_a, **_k: records)
        monkeypatch.setattr(
            IdentificationReviewRepository,
            "paths_with_applied_marker",
            lambda _self, _paths, _marker: {normalize_path(original)},
        )

        def compare(paths: list[Path], **kwargs: object) -> dict[str, Any]:
            compared.append(list(paths))
            assert kwargs["verify_artwork_content"] is False
            return {
                "cancelled": False,
                "items": [_plex_row(path, *plex_rows[path]) for path in paths],
                "lookup_performance": {"track_count": len(paths)},
            }

        monkeypatch.setattr(service, "compare_plex", compare)
        result = service.invoke("plex.misfiled.list", {"paths": [str(r.path) for r in records]})
    finally:
        service.close()

    # Only locally eligible tracks reach Plex; VA-tagged, unverified and VA-original never do.
    assert compared == [[listed, tcmp, txxx, correct, elsewhere, missing]]
    assert result["scope"] == "paths"
    assert result["read_only"] is True
    assert result["paths"] == [str(listed)]
    (item,) = result["items"]
    assert item["plex_album_artist"] == "Various Artists"
    assert item["plex_album"] == "Away From the Sun"
    assert item["plex_rating_key"] == "rk-listed"
    assert item["album_artist"] == "Theory of a Deadman"
    assert result["skipped_counts"] == {
        "compilation_flag": 2,
        "not_in_plex": 1,
        "plex_album_artist_matches": 1,
        "plex_other_album_artist": 1,
        "tags_not_verified": 1,
        "various_artists_original": 1,
        "various_artists_tags": 2,
    }
    assert result["truncated"] is False


def test_the_listed_paths_are_plex_sync_input_and_the_limit_truncates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tracks = [_mp3(tmp_path / f"t{index}.mp3", album_artist="Band") for index in range(3)]
    records = [_record(path, artist="Band", album_artist="Band") for path in tracks]
    previewed: list[list[Path]] = []
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        monkeypatch.setattr(service, "_inventory_records", lambda *_a, **_k: records)
        monkeypatch.setattr(
            service,
            "compare_plex",
            lambda paths, **_k: {
                "cancelled": False,
                "items": [_plex_row(path, "different", "Various Artists") for path in paths],
            },
        )
        monkeypatch.setattr(
            service,
            "preview_plex_sync",
            lambda paths, **_k: previewed.append(list(paths)) or {"preview_id": "p"},
        )
        result = service.invoke(
            "plex.misfiled.list", {"paths": [str(path) for path in tracks], "limit": 2}
        )
        service.invoke("plex.sync.preview", {"paths": result["paths"]})
        with pytest.raises(ValueError, match="either exact paths or saved roots"):
            service.list_plex_misfiled(tracks, roots=[tmp_path])
        with pytest.raises(ValueError, match="between 1 and 100,000"):
            service.list_plex_misfiled(tracks, limit=0)
        # An empty list is never read as "the whole library".
        for empty in ({"paths": []}, {"roots": []}):
            with pytest.raises(ValueError, match="never pass them empty"):
                service.invoke("plex.misfiled.list", empty)
    finally:
        service.close()

    assert result["count"] == 2
    assert result["misfiled_count"] == 3
    assert result["truncated"] is True
    assert previewed == [tracks[:2]]


def test_the_whole_library_scope_reads_only_verified_inventory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-misfiled")
    service = AutomationService.open(seeded.app_paths)
    compared: list[list[Path]] = []
    try:
        empty = service.list_plex_misfiled()
        assert empty["scope_count"] == 0
        assert empty["items"] == []
        with service.session_factory.begin() as session:
            model = session.scalar(select(InventoryRecordModel))
            assert model is not None
            model.identification_state = "identified"
            model.review_state = "not_ready"
            model.unresolved_reason = PROVIDER_MATCHES_CURRENT_TAGS_REASON
            model.artist = "Theory of a Deadman"
            model.album_artist = "Theory of a Deadman"
            model.album = "Gasoline"

        def compare(paths: list[Path], **_kwargs: object) -> dict[str, Any]:
            compared.append(list(paths))
            return {
                "cancelled": False,
                "items": [_plex_row(path, "different", "Various Artists") for path in paths],
            }

        monkeypatch.setattr(service, "compare_plex", compare)
        result = service.list_plex_misfiled()
    finally:
        service.close()

    assert result["scope"] == "library"
    assert compared == [[seeded.source_path.absolute()]]
    assert result["paths"] == [str(seeded.source_path.absolute())]


def test_the_compilation_flag_reader_is_read_only_and_fails_closed(tmp_path: Path) -> None:
    flagged = _mp3(tmp_path / "flagged.mp3", album_artist="Band", compilation="tcmp")
    plain = _mp3(tmp_path / "plain.mp3", album_artist="Band")
    untagged = tmp_path / "untagged.mp3"
    untagged.write_bytes(_FRAME * 4)
    before = flagged.read_bytes()

    assert read_media_compilation_flag(flagged) is True
    assert read_media_compilation_flag(plain) is False
    assert read_media_compilation_flag(untagged) is False
    assert read_media_compilation_flag(tmp_path / "missing.mp3") is None
    assert flagged.read_bytes() == before


def test_the_mp4_compilation_flag_is_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import beatneat.audio.mp4_reader as mp4_reader

    monkeypatch.setattr(
        mp4_reader,
        "_load_mp4",
        lambda path: SimpleNamespace(tags={"cpil": [Path(path).name == "flag.m4a"]}),
    )
    assert read_media_compilation_flag(tmp_path / "flag.m4a") is True
    assert read_media_compilation_flag(tmp_path / "plain.m4a") is False
