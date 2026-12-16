"""0.7.98 part B: ``paths`` selects real album-written files.

Example: ``library.stale_frames.audit`` and ``library.stale_frames.rewrite.preview``
with ``paths`` (187 files, ``M:\\Music\\...``) returned count 0 /
scanned 0 / album_written_files_total 0 while their ``limit`` / ``offset`` pages worked: the paths
were resolved, and on Windows a mapped drive's path resolves to its UNC path
(``\\\\nas\\Media\\Music\\...``), which matched no Library path. The selection now
matches the inventory's spelling (absolute, normalized, a UNC spelling under a mapped drive turned
into the drive's), never a resolved path. Synthetic seed only.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from tests.unit.automation.test_v0796b_stale_frames_rewrite import _written_stale_copy

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.filesystem import path_identity

_WINDOWS = os.name == "nt"


def _unc(path: Path, share: str) -> str:
    """``C:\\Temp\\x.mp3`` spelled under a fake share mapped to the drive ``C:\\``."""

    return share + str(path)[3:]


def _fake_mapping(path: Path, share: str) -> tuple[tuple[str, str], ...]:
    return ((share.casefold(), str(path)[:3]),)


def test_paths_select_the_written_files_in_any_spelling(tmp_path: Path) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-frames-paths")
    service = AutomationService.open(seeded.app_paths)
    try:
        written = [
            _written_stale_copy(service, seeded, f"Too Legit {index}", original)
            for index, original in enumerate(("1990", "2001", "2004"))
        ]
        # A page of real paths: two of the three, spelled with a ".." segment (and, on Windows,
        # forward slashes and another case), as a JSON list from a report would carry them.
        named = [written[0], written[2]]
        spelled = [str(path.parent / ".." / path.parent.name / path.name) for path in named]
        if _WINDOWS:
            spelled = [text.replace("\\", "/").upper() for text in spelled]
        audit = service.invoke("library.stale_frames.audit", {"paths": spelled})
        preview = service.invoke("library.stale_frames.rewrite.preview", {"paths": spelled})
        paged = service.invoke("library.stale_frames.audit", {"limit": 2, "offset": 0})
        totals = service.invoke("library.track_totals.audit", {"paths": spelled})
    finally:
        service.close()

    assert audit["album_written_files_total"] == 2
    assert audit["scanned"] == 2 and audit["count"] == 2
    assert {Path(item["path"]).name for item in audit["items"]} == {"Synthetic Source.mp3"}
    assert preview["album_written_files_total"] == 2
    assert preview["count"] == 2 and preview["executable"] is True
    assert {os.path.normcase(item["path"]) for item in preview["items"]} == {
        os.path.normcase(str(path)) for path in named
    }
    assert len(preview["tranche_rows"]) == 2
    # The page still works as before.
    assert paged["album_written_files_total"] == 3 and paged["scanned"] == 2
    assert paged["next_offset"] == 2
    assert totals["read_only"] is True


@pytest.mark.skipif(not _WINDOWS, reason="mapped drives and UNC paths are Windows paths")
def test_a_mapped_drive_path_is_never_resolved_to_its_unc_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The real-world shape: ``Path.resolve()`` of a mapped drive's path gives its UNC path."""

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-frames-unc")
    service = AutomationService.open(seeded.app_paths)
    try:
        written = [
            _written_stale_copy(service, seeded, f"Never Say Never {index}", original)
            for index, original in enumerate(("1998", "2003"))
        ]
        share = "\\\\nas\\Media\\"
        real_resolve = Path.resolve

        def resolve_like_a_mapped_drive(self: Path, strict: bool = False) -> Path:
            resolved = real_resolve(self, strict=strict)
            if os.path.normcase(str(resolved)).startswith(os.path.normcase(str(tmp_path))):
                return Path(_unc(resolved, share))
            return resolved

        monkeypatch.setattr(Path, "resolve", resolve_like_a_mapped_drive)
        monkeypatch.setattr(
            path_identity, "mapped_drive_roots", lambda: _fake_mapping(written[0], share)
        )
        drive_spelling = [str(path) for path in written]
        unc_spelling = [_unc(path, share) for path in written]
        by_drive = service.invoke("library.stale_frames.rewrite.preview", {"paths": drive_spelling})
        by_unc = service.invoke("library.stale_frames.audit", {"paths": unc_spelling})
    finally:
        service.close()

    assert by_drive["album_written_files_total"] == 2 and by_drive["count"] == 2
    assert by_unc["album_written_files_total"] == 2 and by_unc["count"] == 2


def test_selection_keys_match_the_inventory_spelling() -> None:
    roots = (("\\\\nas\\music\\", "M:\\"),)
    keys = path_identity.selection_keys(
        ["\\\\NAS\\Music\\Main Library\\A.mp3", "M:/Main Library/../Main Library/B.mp3"], roots
    )
    if _WINDOWS:
        assert keys == {
            os.path.normcase("M:\\Main Library\\A.mp3"),
            os.path.normcase("M:\\Main Library\\B.mp3"),
        }
    else:
        assert len(keys) == 2
