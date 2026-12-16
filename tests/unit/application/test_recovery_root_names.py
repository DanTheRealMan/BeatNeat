from __future__ import annotations

import pytest

from beatneat.application.recovery_root_names import RecoveryRootName, resolve_recovery_roots

LEGACY, CURRENT = RecoveryRootName.LEGACY, RecoveryRootName.BEATNEAT


@pytest.mark.parametrize(
    ("old_folder", "old_receipt", "new_folder", "configured", "expected"),
    [
        (False, False, False, LEGACY, CURRENT),
        (False, False, True, LEGACY, CURRENT),
        (True, False, False, CURRENT, LEGACY),
        (False, True, False, CURRENT, LEGACY),
        (False, True, True, CURRENT, LEGACY),
        (True, True, True, LEGACY, LEGACY),
        (True, True, True, CURRENT, CURRENT),
    ],
)
def test_recovery_roots(
    old_folder: bool,
    old_receipt: bool,
    new_folder: bool,
    configured: RecoveryRootName,
    expected: RecoveryRootName,
) -> None:
    selection = resolve_recovery_roots(
        has_legacy_folder=old_folder,
        has_legacy_receipts=old_receipt,
        has_beatneat_folder=new_folder,
        configured_name=configured,
    )
    assert selection.write_name == expected
    assert set(selection.search_names) == {LEGACY, CURRENT}
    assert selection.search_names[0] == expected
