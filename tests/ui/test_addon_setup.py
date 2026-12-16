"""The setup shortcut opens the active guided installer or its trusted guide."""

from pathlib import Path

import pytest

from beatneat.installer.layout import InstallLayout, Manifest, Pointer
from beatneat.optional_addons import ADDON_SETUP_GUIDE
from beatneat.ui import addon_setup


@pytest.mark.parametrize("platform", ["win32", "linux", "darwin"])
def test_active_guided_setup_command_uses_its_own_environment(
    tmp_path: Path, platform: str
) -> None:
    layout = InstallLayout(tmp_path / "Cleaner 'Example'")
    active = "0.8.51-test"
    source = layout.version_dir(active) / "src" / "beatneat" / "ui" / "addon_setup.py"
    source.parent.mkdir(parents=True)
    source.touch()
    python = layout.venv_python(active, platform)
    python.parent.mkdir(parents=True)
    python.touch()
    layout.write_pointer(Pointer(active))
    layout.write_manifest(Manifest(root=str(layout.root), python=str(python), active=active))
    if platform == "darwin":
        launcher = layout.bin / "beatneat-addons.command"
        launcher.parent.mkdir(parents=True)
        launcher.touch()
        expected = ["/usr/bin/open", "-a", "Terminal", str(launcher)]
    else:
        expected = [
            str(python),
            "-I",
            "-m",
            "beatneat.installer.cli",
            "--root",
            str(layout.root),
            "modify",
        ]
    assert addon_setup.guided_addon_command(source, platform) == expected

    layout.write_manifest(
        Manifest(root=str(tmp_path / "untrusted"), python=str(python), active=active)
    )
    assert addon_setup.guided_addon_command(source, platform) is None
    layout.write_manifest(Manifest(root=str(layout.root), python=str(python), active=active))
    layout.write_pointer(Pointer("different-version"))
    assert addon_setup.guided_addon_command(source, platform) is None


def test_frozen_setup_opens_guided_installer_documentation(monkeypatch: pytest.MonkeyPatch) -> None:
    urls: list[str] = []

    class FakeDesktop:
        @staticmethod
        def openUrl(url) -> None:
            urls.append(url.toString())

    monkeypatch.setattr(addon_setup.sys, "frozen", True, raising=False)
    monkeypatch.setattr(
        addon_setup, "guided_addon_command", lambda *_args: pytest.fail("launched local setup")
    )
    monkeypatch.setattr(addon_setup, "QDesktopServices", FakeDesktop)
    addon_setup.open_addon_setup()
    assert urls == [ADDON_SETUP_GUIDE]
