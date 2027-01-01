"""The Apply confirmation says which year a new album folder gets when songs differ (0.9.2).

Every title, artist and folder here is invented."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from tests.naming_fixtures import YEAR_PATTERN, named_library

from beatneat.application.mutation_plan import deserialize_mutation_manifest
from beatneat.config import AppPaths, UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui import review_apply_controller, server_review_apply
from beatneat.ui.main_window import MainWindow
from beatneat.ui.write_confirmation import WriteConfirmationSpec

SAYS = '"Coastlines" gets the year 1973: 3 of 4 songs say 1973.'


@pytest.mark.parametrize(
    ("count", "policy"), [(1, "ask"), (2, "ask"), (1, "number"), (2, "number")]
)
def test_review_asks_about_the_same_free_names_on_desktop_and_server(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, count: int, policy: str
) -> None:
    settings = {
        "naming_template": "{title}.mp3",
        "tranche_filename_collisions": policy,
        "apply_changes_immediately": True,
    }
    with named_library(tmp_path, **settings) as library:
        paths = tuple(library.song(f"Song {i}.mp3", title="Sample") for i in range(count))
        occupied = library.root / "Sample.mp3"
        occupied.write_bytes(b"reserved")
        approvals = [(path, library.approve(path, date=None)) for path in paths]
        if count == 1:
            preview = library.service.preview_review_apply(*approvals[0])
        else:
            preview = library.service.preview_bulk_review_apply(
                [{"path": str(song), "candidate_id": candidate} for song, candidate in approvals]
            )
        manifests = tuple(
            deserialize_mutation_manifest(json.dumps(row, sort_keys=True, separators=(",", ":")))
            for row in preview["confirmation_manifests"]
        )
        server = server_review_apply._review_confirmation(
            preview, manifests, {}, keeping_current_cover=False
        )
        assert ("Use the new names shown here?" in server.problems) == (policy == "ask")
        assert {m.target_path.name for m in manifests} == {
            f"Sample ({i + 2}).mp3" for i in range(count)
        }
    window = MainWindow(
        create_session_factory(create_database(AppPaths.from_base(tmp_path / "app").database_path)),
        user_settings=UserSettings(
            backup_directory=str(tmp_path / "backups"), path_update_mode="standardized", **settings
        ),
    )
    qtbot.addWidget(window)
    shown: list[WriteConfirmationSpec] = []

    def decline(_parent: Any, spec: WriteConfirmationSpec, **_options: Any) -> bool:
        shown.append(spec)
        return False

    monkeypatch.setattr(review_apply_controller, "confirm_write", decline)
    if count == 1:
        window.review_apply_controller._prepare_review_file_apply(
            *approvals[0], locks=(False,) * 4, artwork=(None, False)
        )
    else:
        window.review_apply_controller.start_bulk_apply(paths, scope="selected")
    qtbot.waitUntil(
        lambda: window._file_preflight_thread is None and (bool(shown) or not paths[0].exists()),
        timeout=30000,
    )
    assert len(shown) == 1
    assert ("Use the new names shown here?" in shown[0].problems) == (policy == "ask")
    assert all(m.target_path.name in shown[0].plain_text() for m in manifests)
    assert occupied.read_bytes() == b"reserved" and all(path.is_file() for path in paths)
    window.close()


@pytest.mark.parametrize("count", (1, 3))
def test_the_confirmation_says_which_year_the_new_folder_gets(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, count: int
) -> None:
    with named_library(tmp_path) as library:
        songs = library.album("Incoming/rip", 4, years=["1973"] * 3 + ["2003"])
        approved = [(song, library.approve(song, date=None)) for song in songs[:count]]
        # The same lines for a desktop that hands its writes to the automation server.
        if count == 1:
            preview = library.service.preview_review_apply(*approved[0])
        else:
            preview = library.service.preview_bulk_review_apply(
                [{"path": str(song), "candidate_id": candidate} for song, candidate in approved]
            )
        manifests = tuple(
            deserialize_mutation_manifest(
                json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            )
            for manifest in preview["confirmation_manifests"]
        )
        server = server_review_apply._review_confirmation(
            preview, manifests, {}, keeping_current_cover=False
        )
        assert [line for line in server.problems if "gets the year" in line] == [SAYS]

    window = MainWindow(
        create_session_factory(create_database(AppPaths.from_base(tmp_path / "app").database_path)),
        user_settings=UserSettings(
            backup_directory=str(tmp_path / "backups"),
            path_update_mode="standardized",
            naming_template=YEAR_PATTERN,
            apply_changes_immediately=False,
        ),
    )
    qtbot.addWidget(window)
    shown: list[WriteConfirmationSpec] = []

    def decline(_parent: Any, spec: WriteConfirmationSpec, **_options: Any) -> bool:
        shown.append(spec)
        return False

    monkeypatch.setattr(review_apply_controller, "confirm_write", decline)
    paths = tuple(song for song, _candidate in approved)
    if count == 1:
        window.review_apply_controller._prepare_review_file_apply(
            *approved[0], locks=(False,) * 4, artwork=(None, False)
        )
    else:
        window.review_apply_controller.start_bulk_apply(paths, scope="selected")
    qtbot.waitUntil(
        lambda: (
            bool(shown)
            and window._file_preflight_thread is None
            and window._file_mutation_thread is None
        ),
        timeout=60_000,
    )
    assert [line for line in shown[0].problems if "gets the year" in line] == [SAYS]
    assert all(song.is_file() for song in paths)
    window.close()
