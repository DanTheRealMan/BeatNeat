"""Worker overrides must never change the next test's automatic worker count."""

import pytest

from beatneat.application import parallel_work


def test_a_leaked_worker_setting_fails_and_resets_even_when_the_cap_hides_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tests.conftest import _restore_worker_limit

    monkeypatch.setenv(parallel_work.CAP_ENVIRONMENT, "1")
    parallel_work.configure_worker_processes(1)
    with pytest.raises(AssertionError, match="worker_processes"):
        _restore_worker_limit()
    assert parallel_work._configured == parallel_work.AUTOMATIC
