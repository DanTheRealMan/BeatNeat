"""Keep measurement diagnostics inside validated Library sources."""

from pathlib import Path

import pytest

from beatneat.automation import tempo_key_batch


def test_lock_diagnostic_refuses_a_non_file_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "place-holder.mp3"
    source.mkdir()

    def forbidden(_path: Path) -> bool:
        pytest.fail("The invalid source must not be opened to diagnose a lock.")

    monkeypatch.setattr(tempo_key_batch, "file_in_use", forbidden)
    assert tempo_key_batch.file_lock_kind(source) is None
