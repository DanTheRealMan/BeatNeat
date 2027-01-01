"""The shared settings operation changes desktop questions only."""

import json
from contextlib import closing

import pytest

from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths


def test_desktop_questions_in_the_shared_operation_and_cli(tmp_path, monkeypatch, capsys):
    paths = AppPaths.from_base(tmp_path)
    field = "write_confirmation_policy"
    with closing(AutomationService.open(paths)) as service:
        assert service.invoke("settings.get")[field] == "current"
        for policy in ("significant", "approved"):
            service.invoke("settings.update", {"changes": {field: policy}})
            assert service.get_settings()[field] == policy
        with pytest.raises(ValueError):
            service.update_settings({field: "never"})
        assert service.get_settings()[field] == "approved"

    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    request = tmp_path / "changes.json"
    request.write_text(json.dumps({"changes": {field: "always"}}), encoding="utf-8")
    assert main(["automation", "call", "settings.update", "--input-file", str(request)]) == 0
    capsys.readouterr()
    with closing(AutomationService.open(paths)) as saved:
        assert saved.get_settings()[field] == "always"
