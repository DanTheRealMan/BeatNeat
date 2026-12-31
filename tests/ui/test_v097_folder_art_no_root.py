"""Folder artwork knows an empty Library by the error's kind, never by its wording (0.9.7).
0.9.9: nothing was checked then, so the check fails and says what to do."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
from typing import Any

import pytest

from beatneat.application.folder_art import NoLibraryRootError
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.ui.tool_adapters_folder_art import FolderArtworkTool


def _audit(service: AutomationService, folder: str = "") -> Any:
    return FolderArtworkTool().audit(
        service,
        lambda *_args: None,
        lambda: False,
        query={"folder": folder, "recursive": True},
    )


def test_a_library_without_roots_was_not_checked(tmp_path: Path) -> None:
    with closing(AutomationService.open(AppPaths.from_base(tmp_path / "app"))) as service:
        with pytest.raises(NoLibraryRootError):
            service.audit_folder_art(limit=5_000)
        with pytest.raises(ValueError, match="No library folder is saved"):
            _audit(service)


def test_only_the_missing_root_kind_means_an_empty_library(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with closing(AutomationService.open(AppPaths.from_base(tmp_path / "app"))) as service:

        def no_root(**_kwargs: object) -> object:
            raise NoLibraryRootError("Add a library folder first.")

        def other(**_kwargs: object) -> object:
            raise ValueError("No available library root is saved; add a scan root or pass roots.")

        (tmp_path / "Music").mkdir()
        monkeypatch.setattr(service, "audit_folder_art", no_root)
        with pytest.raises(ValueError, match="No library folder is saved"):
            _audit(service)
        with pytest.raises(NoLibraryRootError):
            _audit(service, str(tmp_path / "Music"))
        monkeypatch.setattr(service, "audit_folder_art", other)
        with pytest.raises(ValueError, match="No available library root"):
            _audit(service)
