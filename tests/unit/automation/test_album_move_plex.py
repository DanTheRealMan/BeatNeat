"""Compare selected Rename and a whole-library album move on a synthetic Plex server."""

from __future__ import annotations

from pathlib import Path, PurePosixPath
from typing import Any

import pytest
from tests.naming_fixtures import named_library
from tests.unit.automation.plex_simulation import VirtualClock
from tests.unit.automation.test_v0745_plex_playlist_carry import Mapper
from tests.unit.automation.test_v0786_removed_folder_rescan import ScanningPlex
from tests.unit.automation.test_v0798a_duplicate_user_data import UserDataPlex
from tests.unit.automation.test_whole_rename import EXECUTE, ITEMS, _preview

from beatneat.application.plex_integration import PlexClient
from beatneat.automation import service as automation


class _Plex(ScanningPlex, UserDataPlex):
    """Realistic folder discovery plus user data. Each discovery makes fresh Plex items."""

    def _row(self, key: str, entry: int | None) -> dict[str, Any]:
        row = super()._row(key, entry)
        name = PurePosixPath(self.tracks[key]["path"]).name
        row.update(
            title=f"Song {int(name[:2])}",
            parentTitle="Coastlines",
            grandparentTitle="The Alders",
            originalTitle="The Alders",
        )
        return row

    def key_for(self, path: Path) -> str:
        (key,) = [k for k, track in self.tracks.items() if track["path"] == self.plex_path(path)]
        return key


@pytest.mark.parametrize("route", ["selected", "move", "move-new-folder"])
def test_rename_and_undo_scan_verify_and_carry_history(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, route: str
) -> None:
    with named_library(tmp_path, move_folder_rest=False) as library:
        service = library.service
        paths = library.album("Incoming/Coastlines", 2)
        if route != "move-new-folder":
            (library.root / "The Alders" / "Coastlines").mkdir(parents=True)
        plex = _Plex(library.root)
        original = [plex.index(path) for path in paths]
        for key, rating, plays in zip(original, (8.0, 6.0), (3, 2), strict=True):
            plex.set_user(key, userRating=rating, viewCount=plays, lastViewedAt=1792537644)
        plex.add_playlist("40", "My album", list(reversed(original)))
        client = PlexClient("https://plex.example.test", transport=plex)
        mapper = Mapper(library.root)
        monkeypatch.setattr(service, "_plex_client", lambda *_a, **_kw: client)
        monkeypatch.setattr(
            service, "_configured_plex", lambda **_kw: (service._settings(), client, mapper)
        )
        # Keep the library busy. A wait can only end early by proving convergence
        # for these exact songs. A virtual clock keeps the probes deterministic.
        monkeypatch.setattr(automation, "time", VirtualClock())
        monkeypatch.setattr(client, "library_is_scanning", lambda _library: True)
        service.update_settings(
            {
                "plex_enabled": True,
                "plex_sync_mode": "automatic",
                "plex_library_key": "1",
                "plex_windows_root": str(library.root),
                "plex_server_root": "/music",
                "plex_scan_end_on_activity": False,
            }
        )
        if route != "selected":
            # The batch reports totals. Keep the actual receipt of the one album it runs.
            receipts = []
            rename = service._rename_album

            def observe(*args, **kwargs):
                receipt = rename(*args, **kwargs)
                receipts.append(receipt)
                return receipt

            monkeypatch.setattr(service, "_rename_album", observe)
            plan = _preview(service)
            if plan["copy_albums"]:
                pytest.skip("The temporary volume cannot move files by handle.")
            run = service.invoke(EXECUTE, {"confirmation_id": plan["confirmation_id"]})
            assert run["result"]["completed_albums"] == 1, run
            rows = service.invoke(ITEMS, {"preview_id": plan["preview_id"]})["items"]
            assert len(rows) == 2 and {row["route"] for row in rows} == {"move"}
            (operation,) = {row["operation_id"] for row in rows}
            (receipt,) = receipts
            assert receipt["operation_id"] == operation
        else:
            receipt = library.rename(paths)
            operation = receipt["operation_id"]
            rows = receipt["changes"]
        targets = [Path(row["target"]) for row in sorted(rows, key=lambda row: row["source"])]

        def check(source: list[Path], destination: list[Path], report: dict[str, Any]) -> None:
            sync = report["plex_sync"]
            assert sync["status"] == "accepted", sync
            assert sync["scan_wait_converged_early_count"] == 1
            assert sync["scan_wait_probed_track_count"] >= len(paths)
            assert sync["attention_count"] == sync["failed_count"] == 0
            assert report["former_folder_rescan"]["status"] == "requested"
            # A move Undo removes empty folders it created. As with selected Rename,
            # Plex learns of a missing folder through its nearest existing parent.
            former = source[0].parent
            if route == "move-new-folder" and destination == paths:
                assert not former.exists()
                former = library.root
            assert plex.scans == [
                plex.plex_path(destination[0].parent),
                plex.plex_path(former).rstrip("/"),
            ]
            assert not plex.library_scans and not any(plex.listed(path) for path in source)
            keys = [plex.key_for(path) for path in destination]
            assert set(keys).isdisjoint(original)
            assert {
                (item["source_path"], item["rating_key"]) for item in sync["verification"]["items"]
            } == set(zip(map(str, destination), keys, strict=True))
            assert plex.keys("40") == list(reversed(keys))
            assert [plex.user[key]["userRating"] for key in keys] == [8.0, 6.0]
            assert [plex.user[key]["viewCount"] for key in keys] == [3, 2]
            assert sync["playlist_carry"]["counts"]["carried"] == 2
            assert sync["rename_user_data"]["counts"]["CARRIED"] == 2
            plex.scans.clear()

        check(paths, targets, receipt)
        service.preview_filename_undo(operation)
        assert not plex.scans
        undo = service.undo_filename_rename(operation)
        check(targets, paths, undo)
        summaries = [report.get("playlist_carry", {}) for report in (receipt, undo)]
        assert [summary.get("captured_count") for summary in summaries] == [2, 2]
        assert [summary["user_data"]["moved_count"] for summary in summaries] == [2, 2]
