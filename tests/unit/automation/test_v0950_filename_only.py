"""Full Auto names an approved song even when only its filename needs a change."""

from pathlib import Path

import pytest
from tests.naming_fixtures import YEAR_PATTERN, named_library
from tests.unit.automation.test_move_after_tags import _with_navidrome
from tests.unit.automation.test_v0930_release_folders import PATTERN, PLAIN, researched
from tests.unit.automation.test_v0950_full_auto_names import _run


@pytest.mark.parametrize("after_scan", [False, True])
def test_new_pattern_on_an_approved_song_without_a_tag_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, after_scan: bool
) -> None:
    with named_library(tmp_path, naming_template=PLAIN) as library:
        song = library.song("The Alders/Coastlines/01 - Song 1.mp3", title="Song 1", year="1969")
        researched(library, song, duration=0.7)

        library.service.update_settings({"naming_template": YEAR_PATTERN})
        if after_scan:
            _with_navidrome(library.service, library.root)
        before = song.read_bytes()
        preview = library.service.preview_filename_rename([song])
        (change,) = preview["changes"]
        target = Path(change["target"])
        assert target.parent.name == "Coastlines (1969)"
        plan, result = _run(library, [song], monkeypatch)
        (item,) = result["items"]
        assert item["outcome"] == "no_changes", plan["items"][0]["filename"]
        assert plan["items"][0]["filename"] == {"rename": False, "target_path": str(song)}
        assert "Rename would move Coastlines to Coastlines (1969)" in str(plan["album_years"])
        assert item["metadata_operation_id"] is None
        assert item["filename_operation_id"] is None
        assert not target.exists()
        assert library.service.preview_filename_rename([song])["changes"] == [change]
        assert song.read_bytes() == before


@pytest.mark.parametrize("after_scan", [False, True])
def test_path_only_plan_uses_the_approval_even_without_a_tag_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, after_scan: bool
) -> None:
    with named_library(tmp_path, naming_template=PATTERN) as library:
        song = library.song("Incoming/01 - Song 1.mp3", title="Song 1", year="1969")
        researched(library, song, duration=0.7)
        (change,) = library.service.preview_filename_rename([song])["changes"]
        target = Path(change["target"])
        assert target.parent.name == "Coastlines"
        target = target.parent.with_name("Coastlines (2012 remaster) [Live]") / target.name
        if after_scan:
            _with_navidrome(library.service, library.root)
        original = song.read_bytes()
        plan, result = _run(library, [song], monkeypatch)
        assert plan["items"][0]["filename"]["target_path"] == str(target)
        assert result["items"][0]["target_path"] == str(target)
        assert result["items"][0]["metadata_operation_id"] is None
        assert target.read_bytes() == original
        assert not library.service.preview_filename_rename([target])["changes"]
