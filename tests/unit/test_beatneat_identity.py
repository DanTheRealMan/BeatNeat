"""Display names must never determine which history or server a desktop finds."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from beatneat import APP_NAME, __version__, platform_paths
from beatneat.automation.access import default_token_directory
from beatneat.cli import build_parser
from beatneat.installer.app import version_of
from beatneat.installer.environment import CommandResult, windows_locations


@pytest.mark.parametrize("existing", (False, True))
def test_brand_does_not_redirect_installation_data_or_discovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, existing: bool
) -> None:
    import beatneat

    def dirs(name: str, author: str, *, version: str) -> SimpleNamespace:
        folder = tmp_path / author / name / version
        return SimpleNamespace(
            user_data_dir=str(folder),
            user_cache_dir=str(folder / "cache"),
            user_log_dir=str(folder / "logs"),
        )

    def locations():
        return windows_locations(
            home=tmp_path,
            local=tmp_path,
            roaming=tmp_path,
            programs=tmp_path / "Programs",
            desktop=tmp_path,
            startup=tmp_path,
            temp=tmp_path,
        )

    monkeypatch.setattr(platform_paths, "PlatformDirs", dirs)
    monkeypatch.setattr(platform_paths, "_ADMITTED_PATHS", None)
    old, new = platform_paths.platform_data_families()
    if existing:
        old.data_dir.mkdir(parents=True)
    before = (locations(), platform_paths.AppPaths.from_platform(), default_token_directory())
    assert not platform_paths.DATA_CUTOVER_ENABLED
    assert APP_NAME == "BeatNeat"
    expected = old if existing else new
    assert before[0].default_install_root == tmp_path / "Programs" / "beatneat-app"
    assert before[0].app_data_dir == expected.data_dir
    assert before[1:] == (expected, expected.data_dir.parent)
    monkeypatch.setattr(beatneat, "APP_NAME", "A new display label")
    assert (
        locations(),
        platform_paths.AppPaths.from_platform(),
        default_token_directory(),
    ) == before
    assert not (new if existing else old).data_dir.exists()


def test_command_help_uses_the_new_name() -> None:
    parser = build_parser()
    assert parser.prog == "beatneat"
    assert "BeatNeat" in parser.format_help()


@pytest.mark.parametrize("name", ["BeatNeat", "MP3 Cleaner"])
def test_installer_recognizes_both_generations(name: str) -> None:
    result = CommandResult((), 0, f"{name} {__version__}\n", "")
    assert version_of(result) == __version__


def test_browser_uses_the_small_drawing_and_the_new_title() -> None:
    from beatneat.automation.browser_review.app import packaged_assets, render_shell

    assets = packaged_assets()
    icon = Path(__file__).resolve().parents[2] / "src/beatneat/assets/beatneat-icon-small.svg"
    assert assets["icon.svg"].data == icon.read_bytes()
    shell = render_shell(nonce=None, theme="system", assets=assets, mode="view")
    assert f"/review/assets/{assets['icon.svg'].name}" in shell
    assert "<title>Review · BeatNeat</title>" in shell
    assert "MP3 Cleaner" not in shell


def test_guide_and_about_retire_the_transition_label() -> None:
    root = Path(__file__).resolve().parents[2]
    for path in (root / "README.md", root / "src/beatneat/ui/about_dialog.py"):
        assert path.read_text(encoding="utf-8").count("Formerly MP3 Cleaner") == 0


def test_save_dialog_suggests_the_new_name() -> None:
    ui = Path(__file__).resolve().parents[2] / "src/beatneat/ui"
    for module, suffix in (
        ("library_page", "library.csv"),
        ("maintenance_controller", "crash-report.json"),
        ("maintenance_controller", "database-backup.sqlite3"),
        ("settings_form", "settings-profile.json"),
    ):
        assert f'"beatneat-{suffix}"' in (ui / f"{module}.py").read_text(encoding="utf-8")
