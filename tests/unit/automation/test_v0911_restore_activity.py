import pytest
from tests.unit.automation.test_v0798a_duplicate_user_data import _Library
from tests.unit.automation.test_v0910_restore_cut_short import _power_cut, _restore_row
from tests.unit.automation.test_v0910_restore_cut_short import library as library
from tests.unit.automation.test_v0910_restore_undo import _removed_ids, _restore, _undo

from beatneat.application.plex_integration import PlexClient
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.application.unfinished_carries import CARRY_UNFINISHED_TEXT
from beatneat.ui.activity_labels import entry_words


def test_activity_warns_before_a_second_undo_when_giving_ratings_back_stopped(
    library: _Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = library.service
    restored = _restore(service, _removed_ids(library.remove()))
    assert CARRY_UNFINISHED_TEXT not in _restore_row(service).detail
    with monkeypatch.context() as patch:
        patch.setattr(PlexClient, "scrobble_item", _power_cut)
        with pytest.raises(SystemExit):
            _undo(service, restored["restore_run_id"])
    recover_media_transactions(service.session_factory)
    assert library.removed.exists()
    row = _restore_row(service)
    assert CARRY_UNFINISHED_TEXT in row.detail
    assert CARRY_UNFINISHED_TEXT in entry_words(row)[1]
