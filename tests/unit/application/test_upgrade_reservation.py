from pathlib import Path

import pytest

from beatneat.application.upgrade_reservation import (
    UPDATE_PENDING_MESSAGE,
    UpgradeReservationStore,
    desktop_update_pending,
)


def test_a_drained_server_leaves_a_persistent_reservation(tmp_path: Path) -> None:
    old_server = UpgradeReservationStore(tmp_path)
    assert not desktop_update_pending(tmp_path)
    reservation = old_server.publish("synthetic-server:old", kind="automation API server")

    replacement = UpgradeReservationStore(tmp_path)
    assert desktop_update_pending(tmp_path)
    assert replacement.current() == reservation
    with pytest.raises(RuntimeError, match="being updated"):
        replacement.publish("synthetic-server:new", kind="automation API server")
    assert replacement.current() == reservation


def test_a_later_reservation_cannot_be_cleared_by_an_earlier_owner(tmp_path: Path) -> None:
    store = UpgradeReservationStore(tmp_path)
    first = store.publish("synthetic-server:old", kind="automation API server")
    assert store.clear(first)
    second = store.publish("synthetic-server:new", kind="automation API server")
    assert not store.clear(first)
    assert store.current() == second
    assert desktop_update_pending(tmp_path)


@pytest.mark.parametrize("partial", [b"", b'{"schema":', b"x" * 2048])
def test_a_partial_or_oversize_reservation_keeps_desktop_waiting(
    tmp_path: Path, partial: bytes
) -> None:
    store = UpgradeReservationStore(tmp_path)
    record = store.publish("synthetic-server:old", kind="automation API server")
    store.path.write_bytes(partial)
    assert desktop_update_pending(tmp_path)
    assert store.current() is None
    assert not store.clear(record)
    with pytest.raises(RuntimeError, match="being updated") as caught:
        store.publish("synthetic-server:new", kind="automation API server")
    assert str(caught.value) == UPDATE_PENDING_MESSAGE


def test_a_reservation_at_an_unexpected_filesystem_object_fails_closed(tmp_path: Path) -> None:
    store = UpgradeReservationStore(tmp_path)
    store.path.mkdir()
    assert desktop_update_pending(tmp_path)
    assert store.current() is None
