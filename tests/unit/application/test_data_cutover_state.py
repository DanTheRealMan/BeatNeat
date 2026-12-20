from dataclasses import replace
from pathlib import Path

import pytest

from beatneat.application.data_cutover_state import (
    RESERVATION_KIND,
    CutoverBlocked,
    CutoverLayout,
    CutoverNeeded,
    CutoverPhase,
    CutoverReceipt,
    CutoverStore,
    DirectoryIdentity,
    SnapshotProof,
)
from beatneat.application.upgrade_reservation import UpgradeReservationStore
from beatneat.platform_paths import AppPaths

_GENERATION = "1" * 32


def _store(tmp_path: Path) -> CutoverStore:
    return CutoverStore(
        CutoverLayout(
            AppPaths.from_base(tmp_path / "legacy"),
            AppPaths.from_base(tmp_path / "new"),
        )
    )


def test_fresh_and_legacy_only_lookups_create_nothing(tmp_path: Path) -> None:
    store = _store(tmp_path)
    assert store.select() == store.layout.beatneat
    assert list(tmp_path.iterdir()) == []

    store.layout.legacy.data_dir.mkdir(parents=True)
    with pytest.raises(CutoverNeeded):
        store.select()
    assert not store.layout.beatneat.data_dir.exists()
    assert not store.path.exists()


def test_new_only_root_is_selected_without_creating_the_old_root(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.layout.beatneat.data_dir.mkdir(parents=True)
    assert store.select() == store.layout.beatneat
    assert not store.layout.legacy.data_dir.exists()


def test_two_roots_need_an_exact_completed_receipt(tmp_path: Path) -> None:
    store = _store(tmp_path)
    old, new = store.layout.legacy, store.layout.beatneat
    old.data_dir.mkdir(parents=True)
    new.data_dir.mkdir(parents=True)
    with pytest.raises(CutoverBlocked, match="Two data folders"):
        store.select()

    receipt = CutoverReceipt.planned(store.layout, _GENERATION)
    store.write(receipt)
    with pytest.raises(CutoverBlocked, match="Two data folders"):
        store.select()

    proof = SnapshotProof(
        revision="fixture_head", journal_counts={"events": 1}, size_bytes=99, sha256="0" * 64
    )
    reservation_store = UpgradeReservationStore(old.data_dir)
    fence = reservation_store.publish(receipt.reservation_holder, kind=RESERVATION_KIND)
    complete = replace(
        receipt,
        phase=CutoverPhase.READY,
        reservation_id=fence.identifier,
        source=proof,
        source_files={"database": (1, 1, 99, 1)},
        snapshot=proof,
        legacy_identity=DirectoryIdentity.observe(old.data_dir),
        published_identity=DirectoryIdentity.observe(new.data_dir),
        manifest_sha256="3" * 64,
    )
    store.write(complete)
    assert store.read() == complete
    assert store.select() == new
    assert reservation_store.clear(fence)
    with pytest.raises(CutoverBlocked, match="writer fence"):
        store.select()

    new.data_dir.rename(new.data_dir.with_name("displaced"))
    new.data_dir.mkdir()
    with pytest.raises(CutoverBlocked, match="recorded data folder"):
        store.select()


def test_a_malformed_receipt_cannot_select_a_new_or_old_root(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.path.parent.mkdir(parents=True)
    store.path.write_text('{"generation":"../other"}', encoding="utf-8")
    with pytest.raises(CutoverBlocked, match="receipt"):
        store.select()


def test_explicit_external_database_stays_with_both_families(tmp_path: Path) -> None:
    old = AppPaths.from_base(tmp_path / "old")
    new = AppPaths.from_base(tmp_path / "new")
    database = tmp_path / "configured" / "library.sqlite3"
    store = CutoverStore(CutoverLayout.with_database(old, new, database))
    assert store.layout.legacy.database_path == database
    assert store.select().database_path == database
    assert not database.parent.exists()
