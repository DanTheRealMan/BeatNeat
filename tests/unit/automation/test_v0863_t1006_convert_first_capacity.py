"""T1006 finding 2 (Codex's 0.8.63 delta review): convert-first can exceed the recovery ceiling.

"Convert it first, then apply" for MPEG Layer II under .mp3 keeps the Layer II original in
recovery (the conversion's backup) and then backs up the larger Layer III file for the tag write.
The checks reserved only the original's size for the tag backup, so a write could leave more in
the recovery folder than its byte ceiling allows (Codex: 727,574 bytes under a 484,916-byte
ceiling). Codex's probe is kept as written; the others pin the rest of the fix:

* before converting, the Apply reserves its projected peak (the tag backup at the converted size,
  the original, the copy a put-back conversion parks) and is refused, nothing converted, when it
  would pass a limit: single and Bulk Apply;
* after converting, the rebuilt write is checked again with the real sizes and refused, the
  conversion put back, when it would pass a limit;
* each part of the reservation is settled against what stayed: the original and a kept backup
  stay counted, the room for a put-back copy goes back when none was made;
* the owner and the split of one reservation into parts.
"""

from __future__ import annotations

from contextlib import closing, suppress
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0861_repair_on_apply import _candidate, _library_service
from tests.unit.automation.test_v0863_audit_false_positives import _aac_m4a
from tests.unit.automation.test_v0863_layer2_convert_first import (
    CONVERT_FIRST,
    _execute,
    _layer,
    _song,
    needs_lame,
)

import beatneat.application.recovery_capacity as capacity
from beatneat.application.recovery_capacity import recovery_root_key
from beatneat.application.recovery_reservation import (
    CONVERSION,
    ROLLBACK,
    TAG,
    ApplyReservation,
)
from beatneat.application.write_readiness import WriteRefusedError
from beatneat.automation import convert_first_capacity


def _settings(ceiling: int, **changes: object) -> dict[str, object]:
    return {
        **CONVERT_FIRST,
        "backup_strategy": "full_file",
        "recovery_limit_mode": "disk_space",
        "recovery_max_bytes": ceiling,
        "recovery_min_free_percent": 0,
        **changes,
    }


def _kept(service: Any) -> int:
    root = Path(service._settings().backup_directory or "")
    return sum(path.stat().st_size for path in root.rglob("*") if path.is_file())


def _reserved_since(service: Any, order: int) -> tuple[int, int]:
    root = Path(service._settings().backup_directory or "")
    with capacity._USAGE_CACHE_LOCK:
        cached = capacity._USAGE_CACHE.get(recovery_root_key(root))
        entries = [] if cached is None else [e for e in cached.reservations if e[0] > order]
    return sum(e[1] for e in entries), sum(e[2] for e in entries)


@pytest.fixture(autouse=True)
def _fresh_cache() -> object:
    capacity.clear_recovery_usage_cache()
    yield
    capacity.clear_recovery_usage_cache()


@needs_lame
def test_convert_first_accounts_for_the_rebuilt_larger_tag_backup(tmp_path: Path) -> None:
    source = _song(tmp_path)
    ceiling = 2 * source.stat().st_size
    settings = {
        **CONVERT_FIRST,
        "backup_strategy": "full_file",
        "recovery_limit_mode": "disk_space",
        "recovery_max_bytes": ceiling,
        "recovery_min_free_percent": 0,
    }
    with closing(_library_service(tmp_path, **settings)) as service:
        candidate = _candidate(service, source, "Synthetic Ballad (approved)")
        with suppress(ValueError):
            _execute(service, source, candidate)
        root = Path(service._settings().backup_directory or "")
        bytes_kept = sum(path.stat().st_size for path in root.rglob("*") if path.is_file())
        assert bytes_kept <= ceiling


@needs_lame
def test_a_peak_that_would_pass_the_ceiling_is_refused_before_converting(tmp_path: Path) -> None:
    source = _song(tmp_path)
    original = source.read_bytes()
    with closing(_library_service(tmp_path, **_settings(2 * len(original)))) as service:
        candidate = _candidate(service, source, "Synthetic Ballad (approved)")
        with pytest.raises(ValueError, match="recovery disk-space limit would be exceeded"):
            _execute(service, source, candidate)
        # Nothing converted, nothing kept, nothing left reserved for it.
        assert source.read_bytes() == original and _layer(source) is not None
        assert _layer(source)[0] == 2  # type: ignore[index]
        assert _kept(service) == 0


@needs_lame
def test_a_bulk_apply_that_converts_first_stays_under_the_ceiling(tmp_path: Path) -> None:
    song = _song(tmp_path)
    first = _aac_m4a(tmp_path / "Music" / "Synthetic Band - First Single.m4a")
    second = _aac_m4a(tmp_path / "Music" / "Synthetic Band - Second Single.m4a")
    # The tag backups as they are plus one more copy of the Layer II file: before 0.8.63 the
    # batch kept the original and the larger converted backup, past this.
    ceiling = 2 * song.stat().st_size + first.stat().st_size + second.stat().st_size
    with closing(_library_service(tmp_path, **_settings(ceiling))) as service:
        selections = [
            {"path": str(path), "candidate_id": _candidate(service, path, f"{name} (approved)")}
            for path, name in ((song, "Ballad"), (first, "First"), (second, "Second"))
        ]
        preview = service.preview_bulk_review_apply(selections)
        with suppress(ValueError):
            service.execute_bulk_review_apply(
                selections,
                confirmation_id=str(preview["confirmation_id"]),
                source_removal_confirmation_id=preview["source_removal_confirmation_id"],
            )
        assert _kept(service) <= ceiling


@needs_lame
def test_the_rebuilt_write_is_checked_again_and_the_conversion_put_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _song(tmp_path)
    original = source.read_bytes()
    # An estimate as small as the original lets the conversion start under this ceiling; the
    # real, larger converted file then does not fit with its backup and its put-back copy.
    monkeypatch.setattr(
        convert_first_capacity, "estimated_converted_bytes", lambda size, _plan: size
    )
    with closing(_library_service(tmp_path, **_settings(3 * len(original)))) as service:
        candidate = _candidate(service, source, "Synthetic Ballad (approved)")
        with pytest.raises(WriteRefusedError, match="After the conversion"):
            _execute(service, source, candidate)
        # The conversion was put back: the original bytes, Layer II again.
        assert source.read_bytes() == original
        assert _layer(source)[0] == 2  # type: ignore[index]


@needs_lame
@pytest.mark.parametrize(
    ("strategy", "tag_kept"), [("full_file", True), ("database_history", False)]
)
def test_each_part_is_settled_against_what_stayed(
    tmp_path: Path, strategy: str, tag_kept: bool
) -> None:
    source = _song(tmp_path)
    size = source.stat().st_size
    settings = _settings(10**12, backup_strategy=strategy)
    with closing(_library_service(tmp_path, **settings)) as service:
        candidate = _candidate(service, source, "Synthetic Ballad (approved)")
        preview = service.preview_review_apply(source, candidate)
        with capacity._USAGE_CACHE_LOCK:
            before = capacity._RESERVATION_ORDER[0]
        result = service.execute_review_apply(
            source,
            candidate,
            confirmation_id=str(preview["confirmation_id"]),
            source_removal_confirmation_id=preview["source_removal_confirmation_id"],
        )
        assert result["backup_retained"] is tag_kept
        converted = Path(str(result["target_path"])).stat().st_size
        assert converted > size
        files, kept = _reserved_since(service, before)
        # The original stays counted; the tag backup (of the converted file) while it stays; the
        # room for a put-back copy went back (none was made).
        assert (files, kept) == ((2, size + converted) if tag_kept else (1, size))


def test_one_reservation_split_into_parts_settles_each_on_its_own(tmp_path: Path) -> None:
    root = tmp_path / "recovery"
    root.mkdir()
    (root / "one.backup").write_bytes(b"x")
    capacity.measure_recovery_usage(root)
    owner = ApplyReservation()
    hold = owner.splitter(root, {TAG: (1, 100), CONVERSION: (1, 40), ROLLBACK: (1, 120)})
    order = capacity._reserve(root, 3, 260)
    assert order is not None
    hold(order)

    def reserved() -> list[tuple[int, int]]:
        with capacity._USAGE_CACHE_LOCK:
            cached = capacity._USAGE_CACHE[recovery_root_key(root)]
            return [(files, size) for _order, files, size in cached.reservations]

    assert reserved() == [(1, 100), (1, 40), (1, 120)]  # the same total, three parts
    assert [found for found, _ in owner.held(TAG)] == [root]
    owner.converting = owner.converted = True
    owner.writing = False  # the tag write never started
    owner.after_write_failed()
    # The original and the put-back copy stay counted; the tag backup was never made.
    assert reserved() == [(1, 40), (1, 120)]
    assert owner.ended and owner.held() == ()


def test_the_estimate_is_never_less_than_the_original_and_rounds_up() -> None:
    cbr = {"source_kbps": 160, "target_mode": "cbr", "target_kbps": 320}
    assert convert_first_capacity.estimated_converted_bytes(1_000, cbr) == 2_000 + 64 * 1024
    lower = {"source_kbps": 320, "target_mode": "cbr", "target_kbps": 128}
    assert convert_first_capacity.estimated_converted_bytes(1_000, lower) == 1_000 + 64 * 1024
    vbr = {"source_kbps": 160, "target_mode": "vbr", "target_kbps": None}
    assert convert_first_capacity.estimated_converted_bytes(1_000, vbr) == 2_000 + 64 * 1024
    need = convert_first_capacity.ConvertFirstNeed(1, 1_000, 3_000)
    assert need.planned(1, 1_000) == (3, 7_000)  # tag 3,000 + original 1,000 + put-back 3,000
    assert need.parts(1, 1_000) == {TAG: (1, 3_000), CONVERSION: (1, 1_000), ROLLBACK: (1, 3_000)}
