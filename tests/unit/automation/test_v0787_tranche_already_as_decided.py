"""0.7.87: a pilot item whose decision the file already carried out passes the gate.

Example: pilot item 2 "Nat King Cole - Mona Lisa.mp3" already had exactly the decided values and
the identical reviewed cover (the same SHA-256). Full Auto answered
``no_changes_plex_synchronized`` with ``artwork_choice_already_embedded``; ``pilot_verify``
failed it as ``decision_not_written`` and the gate stopped the job. Now the file is read back
(values and front cover): a decision already carried out passes as ``already_as_decided``; only
a real mismatch fails. Synthetic MP3 files.
"""

from __future__ import annotations

import hashlib
import io
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from mutagen.id3 import APIC, ID3, TDRC
from PIL import Image
from tests.unit.automation.test_v0766_duplicate_whole_albums import _track

from beatneat.automation.service import AutomationService
from beatneat.automation.tranche_operations import TrancheOperations
from beatneat.config import AppPaths
from beatneat.db.tranche_repository import TrancheItemRow

ALBUM = "Mona Lisa / The Greatest Inventor of Them All"


def _cover(color: tuple[int, int, int]) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (320, 320), color).save(buffer, format="JPEG")
    return buffer.getvalue()


def _mona_lisa(tmp_path: Path, cover: bytes) -> Path:
    path = _track(
        tmp_path / "Nat King Cole - Mona Lisa.mp3",
        title="Mona Lisa",
        number=1,
        total=2,
        album=ALBUM,
        artist="Nat King Cole",
        album_artist="Nat King Cole",
    )
    tags = ID3(path)
    tags.add(TDRC(encoding=3, text=["1950"]))
    tags.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="", data=cover))
    tags.save(path, v2_version=3)
    return path


def _item(
    *,
    outcome: str,
    values: dict[str, Any],
    cover_sha256: str,
    full_auto: dict[str, Any],
    decision: str = "values",
) -> TrancheItemRow:
    return TrancheItemRow(
        tranche_id="0123456789abcdef0123456789abcdef",
        index=2,
        path="Nat King Cole - Mona Lisa.mp3",
        current_path="Nat King Cole - Mona Lisa.mp3",
        inventory_record_id=None,
        decision=decision,
        pilot=True,
        batch=1,
        state="not_written",
        outcome=outcome,
        verification=None,
        unwritten_check=None,
        frozen_sha256=None,
        decision_document={
            "decision": decision,
            "values": values,
            "cover": {
                "provider_key": "discogs",
                "image_id": 1092514798,
                "image_url": "https://i.discogs.com/mona-lisa.jpeg",
                "sha256": cover_sha256,
            },
        },
        detail={"full_auto": full_auto},
        updated_at="2026-10-26T07:01:09+00:00",
    )


@pytest.fixture
def operations(tmp_path: Path) -> Any:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        yield TrancheOperations(service)
    finally:
        service.close()


def _verify(
    operations: TrancheOperations,
    monkeypatch: pytest.MonkeyPatch,
    path: Path,
    item: TrancheItemRow,
) -> tuple[dict[str, int], dict[str, Any]]:
    recorded: dict[str, Any] = {}
    monkeypatch.setattr(operations, "_current", lambda _item: path)
    monkeypatch.setattr(operations, "_items", lambda _tranche_id: [item])
    monkeypatch.setattr(
        operations,
        "_update_item",
        lambda _tranche_id, _index, **values: recorded.update(values),
    )
    counts = operations._step_pilot_verify(SimpleNamespace(tranche_id=item.tranche_id))
    return counts, recorded


MONA_LISA_FULL_AUTO = {
    "applied": False,
    "artwork_choice": "reviewed",
    "artwork_choice_already_embedded": True,
    "artwork_embedded": False,
    "outcome": "no_changes_plex_synchronized",
    "proposed": {
        "album": ALBUM,
        "album_artist": "Nat King Cole",
        "artist": "Nat King Cole",
        "date": "1950",
        "title": "Mona Lisa",
    },
}
VALUES = {"album": ALBUM, "album_artist": "Nat King Cole", "date": "1950"}


def test_a_decision_the_file_already_carries_out_passes_as_already_as_decided(
    operations: TrancheOperations, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    cover = _cover((180, 40, 40))
    path = _mona_lisa(tmp_path, cover)
    item = _item(
        outcome="no_changes_plex_synchronized",
        values=VALUES,
        cover_sha256=hashlib.sha256(cover).hexdigest(),
        full_auto=MONA_LISA_FULL_AUTO,
    )

    counts, recorded = _verify(operations, monkeypatch, path, item)

    assert counts == {"already_as_decided": 1}
    assert recorded["verification"] == "already_as_decided"
    assert recorded["detail"]["verification_problems"] == []
    # Plain no_changes and a partly synchronized Plex item are read back the same way.
    for outcome in ("no_changes", "no_changes_plex_partially_synchronized"):
        counts, _recorded = _verify(
            operations, monkeypatch, path, _item_with(item, outcome=outcome)
        )
        assert counts == {"already_as_decided": 1}


def _item_with(item: TrancheItemRow, **changes: Any) -> TrancheItemRow:
    values = {name: getattr(item, name) for name in TrancheItemRow.__dataclass_fields__}
    values.update(changes)
    return TrancheItemRow(**values)


def test_the_bytes_full_auto_found_embedded_count_as_the_decided_cover(
    operations: TrancheOperations, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # The pin's bytes were a smaller rendition; Full Auto found its full image embedded.
    cover = _cover((20, 90, 160))
    path = _mona_lisa(tmp_path, cover)
    item = _item(
        outcome="no_changes_plex_synchronized",
        values=VALUES,
        cover_sha256="0" * 64,
        full_auto={
            **MONA_LISA_FULL_AUTO,
            "artwork_choice_payload_sha256": hashlib.sha256(cover).hexdigest(),
        },
    )
    counts, _recorded = _verify(operations, monkeypatch, path, item)
    assert counts == {"already_as_decided": 1}


def test_a_real_mismatch_still_fails(
    operations: TrancheOperations, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    cover = _cover((180, 40, 40))
    path = _mona_lisa(tmp_path, cover)
    sha256 = hashlib.sha256(cover).hexdigest()
    # Another album than the file has.
    wrong_album = _item(
        outcome="no_changes_plex_synchronized",
        values={**VALUES, "album": "Mona Lisa"},
        cover_sha256=sha256,
        full_auto=MONA_LISA_FULL_AUTO,
    )
    counts, recorded = _verify(operations, monkeypatch, path, wrong_album)
    assert counts == {"failed": 1}
    assert any(
        problem.startswith("read_back_album")
        for problem in recorded["detail"]["verification_problems"]
    )
    # Another cover than the file has (and Full Auto named the bytes it compared).
    wrong_cover = _item(
        outcome="no_changes_plex_synchronized",
        values=VALUES,
        cover_sha256="1" * 64,
        full_auto={**MONA_LISA_FULL_AUTO, "artwork_choice_payload_sha256": "2" * 64},
    )
    counts, recorded = _verify(operations, monkeypatch, path, wrong_cover)
    assert counts == {"failed": 1}
    assert any(
        problem.startswith("read_back_cover")
        for problem in recorded["detail"]["verification_problems"]
    )
    # A decision that was not carried out for another reason still fails as before.
    refused = _item(
        outcome="write_refused",
        values=VALUES,
        cover_sha256=sha256,
        full_auto={**MONA_LISA_FULL_AUTO, "outcome": "write_refused"},
    )
    counts, recorded = _verify(operations, monkeypatch, path, refused)
    assert counts == {"failed": 1}
    assert recorded["detail"]["verification_problems"][0] == "decision_not_written: write_refused"
