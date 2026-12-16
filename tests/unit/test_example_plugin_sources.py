"""The example plugins' sources (0.8.62, phase 4): the SDK copies, the entry points, the layout.

Each example carries the SDK unchanged in ``src/beatneat_plugin``; its ``src/app.py`` is the
component's entry, which forwards the world's ``handle`` to the plugin. Nothing here builds or
runs a component (``tests/integration/test_example_plugins.py`` does).
"""

from __future__ import annotations

import importlib
import json
import sys

import pytest
from scripts.plugin_examples import EXAMPLES, NAMES, SDK, sdk_differences
from tests.plugin_native import fake_wit_world

from beatneat.domain.plugin_manifest import parse_manifest

MODULES = {
    "library-catalogue-source": "library_catalogue_source",
    "capital-letters-check": "capital_letters_check",
    "credits-index": "credits_index",
}


def test_every_example_carries_the_sdk_unchanged() -> None:
    assert SDK.name == "beatneat_plugin"
    assert (SDK.parent / "mp3c_plugin" / "__init__.py").is_file()
    assert sdk_differences() == []
    assert sorted(path.name for path in SDK.glob("*.py")) == ["__init__.py"]
    assert (
        set(NAMES)
        == set(MODULES)
        == {path.name for path in EXAMPLES.iterdir() if (path / "plugin.toml").is_file()}
    )


@pytest.mark.parametrize("name", sorted(MODULES))
def test_each_example_is_laid_out_as_a_template(name: str) -> None:
    folder = EXAMPLES / name
    for part in ("plugin.toml", "README.md", "CHANGELOG.md", "LICENSE.txt", "src/app.py"):
        assert (folder / part).is_file(), part
    assert list((folder / "tests").glob("test_*.py"))
    manifest = parse_manifest((folder / "plugin.toml").read_text(encoding="utf-8"))
    assert manifest.id == name and manifest.license == "MIT"
    assert manifest.world == "beatneat:plugin@1.0.0"
    for filename in ("plugin.toml", "LICENSE.txt"):
        assert "BeatNeat contributors" in (folder / filename).read_text(encoding="utf-8")
    assert "MIT License" in (folder / "LICENSE.txt").read_text(encoding="utf-8")
    for path in folder.rglob("*"):
        if path.is_file() and "__pycache__" not in path.parts:
            assert b"\r\n" not in path.read_bytes(), path


@pytest.mark.parametrize("name", sorted(MODULES))
def test_the_entry_point_forwards_handle_to_the_plugin(
    name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = EXAMPLES / name / "src"
    monkeypatch.setitem(sys.modules, "wit_world", fake_wit_world())
    monkeypatch.syspath_prepend(str(source))
    for module in [
        item for item in sys.modules if item in ("app", MODULES[name], "beatneat_plugin")
    ]:
        monkeypatch.delitem(sys.modules, module)
    monkeypatch.setattr(sys, "dont_write_bytecode", True)
    app = importlib.import_module("app")
    try:
        answer = json.loads(
            app.WitWorld().handle(
                json.dumps(
                    {
                        "type": "initialize",
                        "api": "1.0",
                        "plugin": {"id": name, "version": "1.0.0"},
                        "grants": {},
                    }
                )
            )
        )
        assert answer == {"type": "ready", "api": "1.0"}
    finally:
        for module in ("app", MODULES[name], "beatneat_plugin"):
            sys.modules.pop(module, None)
        for module in [item for item in sys.modules if item.startswith(f"{MODULES[name]}.")]:
            sys.modules.pop(module, None)
