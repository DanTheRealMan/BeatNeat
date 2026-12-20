from pathlib import Path
from types import SimpleNamespace

import pytest

from beatneat import platform_paths
from beatneat.application import recovery_copy_search
from beatneat.application.recovery_root_names import RecoveryRootName
from beatneat.ui import removal_recovery


@pytest.mark.parametrize("move_enabled", [False, True])
def test_fresh_recovery_suggestion_uses_new_name_and_respects_the_existing_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, move_enabled: bool
) -> None:
    library = tmp_path / "Library"
    library.mkdir()
    monkeypatch.setattr(removal_recovery, "volume_roots", lambda _: [tmp_path])
    monkeypatch.setattr(platform_paths, "DATA_CUTOVER_ENABLED", move_enabled)
    monkeypatch.setattr(platform_paths, "_HAS_RETAINED_ROOT", False)
    assert removal_recovery.suggest_recovery_folder([library], [library]) == (
        tmp_path / RecoveryRootName.BEATNEAT
    )
    (tmp_path / RecoveryRootName.LEGACY).mkdir()
    assert removal_recovery.suggest_recovery_folder([library], [library]) == (
        tmp_path / RecoveryRootName.LEGACY
    )


@pytest.mark.parametrize("move_enabled", [False, True])
def test_replacement_search_keeps_the_configured_path_and_adds_both_managed_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, move_enabled: bool
) -> None:
    library = tmp_path / "Library"
    configured = tmp_path / "Separate recovery"
    old = tmp_path / RecoveryRootName.LEGACY
    new = tmp_path / RecoveryRootName.BEATNEAT
    for path in (library, configured, old, new):
        path.mkdir()
    monkeypatch.setattr(platform_paths, "DATA_CUTOVER_ENABLED", move_enabled)
    monkeypatch.setattr(recovery_copy_search, "volume_roots", lambda _: [tmp_path], raising=False)
    settings = SimpleNamespace(
        backup_directory=str(configured), replacement_copy_search="library_and_recovery"
    )
    assert recovery_copy_search.search_folders(settings, [library]) == [
        (configured, "managed_recovery"),
        (old, "managed_recovery"),
        (new, "managed_recovery"),
    ]
