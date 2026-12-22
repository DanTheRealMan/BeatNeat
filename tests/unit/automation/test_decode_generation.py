"""A new full decode can have the same time, file identity and measurements as the old one."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from tests.unit.automation.test_v0864_glitch_recheck import library
from tests.unit.automation.test_v0864_stream_pass import _choose, _earlier, _row, _store

from beatneat.db import decode_verify_repository
from beatneat.db.decode_verify_repository import KEPT_MORE_CAUTIOUS, verification_key
from beatneat.domain.decode_verify import verdict

__all__ = ["library"]

_TICK = datetime(2026, 1, 1, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _same_tick() -> Iterator[None]:
    with patch.object(decode_verify_repository, "datetime", wraps=datetime) as clock:
        clock.now.return_value = _TICK
        yield


@pytest.mark.parametrize("change", ["identical", "pruned", "credit", "stream", "joined"])
def test_a_rejudge_skips_a_new_full_save_but_keeps_additions_to_the_original(
    library: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    service, _, files, _ = library
    fresh, original = files[:2]
    if change == "pruned":
        # A named Verify can check a file outside the Library. Prune removes its result.
        fresh = tmp_path / "outside.mp3"
        fresh.write_bytes(b"synthetic")
    store, writer = _store(service), _store(service)
    entries = [_earlier(path, decode_errors=1) for path in (fresh, original)]
    assert store.put_many(entries) == 2
    _choose(service, "strict")

    def save_after_read(*args: Any, **kwargs: Any) -> Any:
        # Both rows are already in the rejudge snapshot. Replace just the first one.
        monkeypatch.setattr(decode_verify_repository, "verdict", verdict)
        _choose(service, "standard")
        if change == "pruned":
            assert writer.prune() == 1
        assert writer.put_many(entries[:1]) == 1
        if change == "credit":
            writer.tag = "another-run"
            assert writer.credit(verification_key(path) for path in (fresh, original)) == 2
        elif change in {"stream", "joined"}:
            walks = [
                _earlier(
                    path,
                    decode_errors=1 if change == "stream" else 0,
                    stream_state="checked",
                    stream_frames=4_600,
                    crc_studied=True,
                )
                for path in (fresh, original)
            ]
            if change == "stream":
                assert writer.put_stream_checks(walks, _TICK.isoformat()) == 2
            else:
                # A less cautious decode contributes just its completed stream walk.
                assert writer.put_many(walks) == 0
        _choose(service, "strict")
        return verdict(*args, **kwargs)

    monkeypatch.setattr(decode_verify_repository, "verdict", save_after_read)
    assert store.rejudge("strict") == 1
    newer, kept = (_row(service, path) for path in (fresh, original))
    assert newer.verified_at == kept.verified_at == _TICK.isoformat()
    assert (newer.rules, newer.status) == ("standard", "attention")
    assert (kept.rules, kept.status) == ("strict", "damaged")
    if change == "credit":
        assert newer.credited == kept.credited == ("another-run",)
    elif change in {"stream", "joined"}:
        assert newer.measurement.stream_state == kept.measurement.stream_state == "checked"
    assert store.rejudge("strict") == 1
    assert _row(service, fresh).status == "damaged"
    assert store.rejudge("strict") == 0


def test_an_overlapping_clean_decode_cannot_clear_damage_saved_again(library: Any) -> None:
    service, _, files, _ = library
    path = files[0]
    key = verification_key(path)
    store = _store(service)
    damage = _earlier(path, decode_errors=9)
    assert store.put_many([damage]) == 1
    before = store.observe([key])[key]
    assert _store(service).put_many([damage]) == 1
    clean = _earlier(path)
    assert store.put_many([replace(clean, observed=before)]) == 0
    assert store.refused == {key: KEPT_MORE_CAUTIOUS}
    assert _row(service, path).status == "damaged"
    after = store.observe([key])[key]
    assert store.put_many([replace(clean, observed=after)]) == 1
    assert _row(service, path).status == "verified"


def test_only_a_committed_full_save_changes_the_observed_decode(library: Any) -> None:
    service, _, files, _ = library
    path = files[0]
    key = verification_key(path)
    store = _store(service)
    entry = _earlier(path, decode_errors=1)
    assert store.put_many([entry]) == 1
    before = store.observe([key])[key]
    original = _row(service, path).document()

    def fail_position(_session: Any, count: int) -> None:
        assert count == 1
        raise RuntimeError("position not saved")

    writer = _store(service)
    writer.after_save = fail_position
    with pytest.raises(RuntimeError, match="position not saved"):
        writer.put_many([entry])
    assert store.observe([key])[key] == before
    writer.after_save = None
    writer.tag = "another-run"
    assert writer.credit([key]) == 1
    assert store.observe([key])[key] == before
    assert writer.put_many([entry]) == 1
    assert store.observe([key])[key] != before
    assert _row(service, path).document() == original
