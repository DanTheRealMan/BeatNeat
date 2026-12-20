"""0.8.61: the kept-copy chain walk reports progress, stops when asked and is read once.

The walk reads the rename, Apply and cover journals (about 87 s cold on the production snapshot
over the network share). It now reports "Reading past renames and cover writes" with done and
total, stops at its next step on Stop (nothing is recorded or marked stale), and a propose and the
preview after it share one walk while nothing the walk read changed. Synthetic fixtures only.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_duplicate_reaudit_kept_chain import _rename, _singles
from tests.unit.automation.test_v0761_duplicate_copies import _mp3, _scan
from tests.unit.automation.test_v0788b_duplicate_reaudit import _remove
from tests.unit.automation.test_v0788b_duplicate_reaudit import (
    library as library,
)

from beatneat.automation import duplicate_reaudit as module
from beatneat.automation.duplicate_reaudit import CHAIN_PHASE, DuplicateReaudit, ReauditStopped
from beatneat.automation.service import AutomationService
from beatneat.db.duplicate_swap_repository import SwapProposalStore


def _walks(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    calls: list[int] = []
    original = DuplicateReaudit._resolve_kept_paths

    def counted(self: DuplicateReaudit, *args: Any, **kwargs: Any) -> Any:
        calls.append(1)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(DuplicateReaudit, "_resolve_kept_paths", counted)
    return calls


def _renamed_history(service: AutomationService, music: Path) -> None:
    first, middle, last = _singles(service, music)
    _remove(service, [first, middle])
    moved, _operation = _rename(service, middle)
    _remove(service, [moved, last])


def test_a_propose_and_the_preview_after_it_walk_the_journals_once(library, monkeypatch):
    service, music = library
    _renamed_history(service, music)
    module.drop_chain_cache(service.session_factory)
    walks = _walks(monkeypatch)

    service.propose_duplicates_reaudit(require_analysis=False)
    service.preview_duplicates_reaudit(require_analysis=False)
    service.preview_duplicates_reaudit(require_analysis=False)
    assert len(walks) == 1

    # A changed library file moves the inventory counter: the walk runs again.
    _mp3(music / "Elsewhere" / "New.mp3", title="New", track=1)
    _scan(service, music)
    service.preview_duplicates_reaudit(require_analysis=False)
    assert len(walks) == 2

    # Any write by an execute forgets it, whatever it did.
    with pytest.raises(ValueError):
        service.execute_duplicates_reaudit(
            confirmation_id="0" * 64, require_analysis=False, synchronize_plex=False
        )
    service.preview_duplicates_reaudit(require_analysis=False)
    assert len(walks) == 3


def test_a_new_journal_entry_is_never_answered_from_memory(library, monkeypatch):
    service, music = library
    first, middle, last = _singles(service, music)
    _remove(service, [first, middle])
    module.drop_chain_cache(service.session_factory)
    walks = _walks(monkeypatch)
    service.preview_duplicates_reaudit(require_analysis=False)
    moved, _operation = _rename(service, middle)
    _remove(service, [moved, last])

    (item,) = DuplicateReaudit(service)._plan(
        run_ids=None, group_keys=None, limit=10, offset=0, require_analysis=False
    )["items"]
    assert len(walks) == 2
    assert item.kept_paths == [str(last)]


def test_the_chain_cache_keeps_at_most_two_resolutions() -> None:
    cache = module._ChainCache()
    for index in range(5):
        cache.put((index,), {})
    assert cache.get((0,)) is None and cache.get((3,)) == {} and cache.get((4,)) == {}


def test_propose_reports_the_walk_and_its_pages(library):
    service, music = library
    _renamed_history(service, music)
    module.drop_chain_cache(service.session_factory)
    seen: list[tuple[int, int, str]] = []

    service.propose_duplicates_reaudit(
        require_analysis=False, progress=lambda done, total, text: seen.append((done, total, text))
    )

    walk = [(done, total) for done, total, text in seen if text == CHAIN_PHASE]
    assert walk and walk[0][0] == 0 and walk[-1][0] == walk[-1][1] > 0
    assert all(0 <= done <= total for done, total in walk)
    assert seen[-1][2] != CHAIN_PHASE  # the pages report after the walk


@pytest.mark.parametrize("operation", ["propose", "execute", "preview"])
def test_stop_while_reading_past_renames_changes_nothing(library, operation):
    service, music = library
    _renamed_history(service, music)
    service.propose_duplicates_reaudit(require_analysis=False)
    store = SwapProposalStore(service.session_factory)
    before = store.counts()
    module.drop_chain_cache(service.session_factory)
    asked: list[int] = []

    def stop() -> bool:
        asked.append(1)
        return True

    if operation == "propose":
        result = service.propose_duplicates_reaudit(require_analysis=False, is_cancelled=stop)
        assert result["status"] == "stopped" and result["stop_reason"] == "cancelled"
        assert result["marked_stale"] == 0
    elif operation == "execute":
        result = service.execute_duplicates_reaudit(
            confirmation_id="0" * 64,
            require_analysis=False,
            synchronize_plex=False,
            is_cancelled=stop,
        )
        assert result["status"] == "stopped" and result["files_restored"] == 0
    else:
        with pytest.raises(ReauditStopped, match="nothing was written"):
            service.preview_duplicates_reaudit(require_analysis=False, is_cancelled=stop)
    assert asked and store.counts() == before
